#!/usr/bin/env bash
# Index Options Lab updater and watchdog. Installed as /usr/local/sbin/index-options-update
# and run every 5 minutes by index-options-update.timer.
#
# Each run:
#   1. Fetches the GitHub branch. If _options/ changed, checks the new Python files,
#      switches to the new code and restarts the server. If the new version does not
#      come up healthy, it rolls back automatically.
#   2. Checks the server answers on /healthz and restarts it if it does not.
#
#   index-options-update            normal run (what the timer does)
#   index-options-update --install  (re)install units and scripts, enable, start
set -uo pipefail

main() {
  REPO=/opt/index-options/repo
  DEPLOY="$REPO/_options/deploy"
  STATE=/var/lib/index-options
  BRANCH=$(cat /etc/index-options/branch 2>/dev/null || echo main)
  PORT=3070                         # clinic 3030, Books 3020, scanner 3040, trading desks 3050/3051
  SITE=/etc/caddy/index-options.caddy

  if [ "${1:-}" = "--install" ]; then
    ensure_packages
    share_claude_key
    sync_files
    fix_caddy
    systemctl enable index-options.service index-options-update.timer >/dev/null
    systemctl restart index-options.service
    systemctl start index-options-update.timer
    if healthy; then
      echo "Index Options Lab is running on 127.0.0.1:$PORT"
      return 0
    fi
    echo "Server did not answer on port $PORT. See: journalctl -u index-options -n 50"
    return 1
  fi

  ensure_packages
  share_claude_key
  update_code
  fix_caddy
  keep_imports
  watchdog
}

# Phone notifications need python3-cryptography (added for trade alerts). The app picks it up without a restart.
# Reading strategy PDFs needs the anthropic package: kept in its own folder (/opt/index-options/venv), which the
# app adds to its search path when a PDF is read, so no restart is needed either.
ensure_packages() {
  if ! python3 -c 'import cryptography' 2>/dev/null; then
    log "Installing python3-cryptography (phone notifications)"
    DEBIAN_FRONTEND=noninteractive apt-get install -y -qq python3-cryptography >/dev/null 2>&1 \
      || log "Could not install python3-cryptography yet; will try again in 5 minutes."
  fi
  local venv=/opt/index-options/venv out
  [ -x "$venv/bin/python" ] && "$venv/bin/python" -c 'import anthropic' 2>/dev/null && return 0
  # Video Notes' folder already has it; the app uses that one until its own is ready.
  log "Installing the Claude package (reading strategy PDFs)"
  python3 -c 'import ensurepip' 2>/dev/null \
    || DEBIAN_FRONTEND=noninteractive apt-get install -y -qq python3-venv >/dev/null 2>&1
  # A folder left half-made (no pip, e.g. made before python3-venv was installed) is made again.
  [ -x "$venv/bin/pip" ] || { rm -rf "$venv"; python3 -m venv "$venv" >/dev/null 2>&1; }
  if [ -x "$venv/bin/pip" ] && out=$("$venv/bin/pip" install --quiet anthropic 2>&1); then
    chmod -R a+rX "$venv"
    log "Claude package installed."
  else
    log "Could not install the Claude package yet; will try again in 5 minutes. ${out:-python3 -m venv failed}" | tail -c 400
  fi
}

# Video Notes' Claude key, for reading strategy PDFs here too. Its settings are readable only by its own user, so this
# (root) copies the key into the app's data folder (readable only by the app), and keeps the copy in step: a new key
# there is picked up within 5 minutes, and a removed one is removed here. The key is never printed.
share_claude_key() {
  local out="$STATE/claude-key.shared" key
  key=$(python3 - <<'PY' 2>/dev/null
import json, re
k = ""
try:
    k = json.load(open("/var/lib/video-notes/settings.json")).get("anthropic_key") or ""
except Exception:
    pass
if not k:
    try:
        for line in open("/etc/default/video-notes"):
            m = re.match(r"\s*(?:export\s+)?ANTHROPIC_API_KEY=[\"']?([^\"'\s]+)", line)
            if m:
                k = m.group(1)
    except Exception:
        pass
print(k.strip())
PY
)
  if [ -z "$key" ]; then
    rm -f "$out"
    return 0
  fi
  [ -f "$out" ] && [ "$(cat "$out")" = "$key" ] && return 0
  [ -d "$STATE" ] || return 0
  ( umask 077; printf '%s' "$key" > "$out.tmp" ) && chown scanner:scanner "$out.tmp" 2>/dev/null
  mv -f "$out.tmp" "$out" && log "Video Notes' Claude key shared with the Options Lab."
}

log() { echo "$*"; }

# Every app's web address must stay in Caddy's main file. On 5 Dec 2026 a hand-made site replaced
# /etc/caddy/Caddyfile and cut 8 apps' addresses off for hours. Each run puts back any missing
# "import /etc/caddy/<app>.caddy" line, for every app, not only this one (any updater repairs all).
# One at a time (lock), and nothing is reloaded unless Caddy says the result is valid.
keep_imports() {
  local dir=${CADDY_DIR:-/etc/caddy}
  local main_cf="$dir/Caddyfile"
  [ -f "$main_cf" ] && command -v caddy >/dev/null 2>&1 || return 0
  (
    flock -w 30 9 || exit 0
    added=""
    for f in "$dir"/*.caddy; do
      [ -f "$f" ] || continue
      grep -qF "import $f" "$main_cf" || added="$added $f"
    done
    [ -n "$added" ] || exit 0
    cp "$main_cf" "$main_cf.before-repair"
    for f in $added; do printf '\nimport %s\n' "$f" >> "$main_cf"; done
    if caddy validate --config "$main_cf" --adapter caddyfile >/dev/null 2>&1; then
      systemctl reload caddy && log "Web addresses put back in Caddy:$added"
    else
      cp "$main_cf.before-repair" "$main_cf"
      log "Web addresses missing from Caddy ($added) but adding them is not valid; left it as it was."
    fi
  ) 9>"${CADDY_LOCK:-/run/lock/handral-caddy.lock}"
}

# The app's /healthz answers exactly "ok" (the clinic server answers JSON), so another
# program on the port never counts as the app being up.
healthy() {
  local i
  for i in $(seq 1 20); do
    [ "$(curl -fsS -m 3 "http://127.0.0.1:$PORT/healthz" 2>/dev/null)" = "ok" ] && return 0
    sleep 1
  done
  return 1
}

# The web address must point at the app's port (kept in step if the port ever changes).
fix_caddy() {
  [ -f "$SITE" ] || return 0
  # Strategy PDFs (up to 15 MB, sent as text) need uploads up to 25 MB; the address used to allow only 1 MB.
  grep -q "reverse_proxy 127.0.0.1:$PORT\$" "$SITE" && ! grep -qE "max_size 1MB" "$SITE" && return 0
  cp "$SITE" "$SITE.bak"
  sed -i -E "s#reverse_proxy 127\.0\.0\.1:[0-9]+#reverse_proxy 127.0.0.1:$PORT#; s#max_size 1MB#max_size 25MB#" "$SITE"
  if caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile >/dev/null 2>&1; then
    systemctl reload caddy && log "Web address updated (port $PORT, uploads up to 25 MB)."
  else
    mv "$SITE.bak" "$SITE"
    log "Could not update the web address (Caddy config invalid); left it as it was."
  fi
}

# Copy units and helper scripts from the checkout into place if they changed.
sync_files() {
  local changed=0 f
  for f in "$DEPLOY"/*.service "$DEPLOY"/*.timer; do
    if ! cmp -s "$f" "/etc/systemd/system/$(basename "$f")"; then
      install -m 644 "$f" /etc/systemd/system/
      changed=1
    fi
  done
  install -m 755 "$DEPLOY/update.sh" /usr/local/sbin/index-options-update
  install -m 755 "$DEPLOY/web.sh" /usr/local/sbin/index-options-web
  if [ "$changed" = 1 ]; then
    systemctl daemon-reload
  fi
}

fetch() {
  local i
  for i in 1 2 3; do
    git -C "$REPO" fetch --quiet origin "$BRANCH" && return 0
    sleep $((i * 5))
  done
  return 1
}

# Every Python file of the new version must at least parse.
new_code_ok() {
  local f
  for f in $(git -C "$REPO" ls-tree -r --name-only "$1" -- _options | grep '\.py$'); do
    if ! git -C "$REPO" show "$1:$f" | python3 -c "import ast, sys; ast.parse(sys.stdin.read())" 2>/dev/null; then
      log "New $f (${1:0:7}) has a syntax error; not installing it."
      return 1
    fi
  done
  return 0
}

update_code() {
  if ! fetch; then
    log "Could not reach GitHub; keeping the current version."
    return
  fi
  local old new
  old=$(git -C "$REPO" rev-parse HEAD)
  new=$(git -C "$REPO" rev-parse "origin/$BRANCH")
  [ "$old" = "$new" ] && return

  if git -C "$REPO" diff --quiet "$old" "$new" -- _options; then
    # Only other parts of the repository changed; keep the checkout in step, no restart.
    git -C "$REPO" reset --quiet --hard "$new"
    return
  fi
  if [ "$(cat "$STATE/.bad-version" 2>/dev/null)" = "$new" ]; then
    return  # Already tried this version and it failed; wait for a newer one.
  fi
  if ! new_code_ok "$new"; then
    echo "$new" > "$STATE/.bad-version"
    return
  fi

  log "Updating Index Options Lab ${old:0:7} -> ${new:0:7}"
  git -C "$REPO" reset --quiet --hard "$new"
  sync_files
  systemctl restart index-options.service
  if healthy; then
    log "Update to ${new:0:7} is running."
    rm -f "$STATE/.bad-version"
    return
  fi

  log "Version ${new:0:7} did not start; rolling back to ${old:0:7}."
  echo "$new" > "$STATE/.bad-version"
  git -C "$REPO" reset --quiet --hard "$old"
  sync_files
  systemctl restart index-options.service
  healthy && log "Rolled back; ${old:0:7} is running again."
}

watchdog() {
  if systemctl is-active --quiet index-options.service && healthy; then
    return
  fi
  log "Server not answering on port $PORT; restarting it."
  systemctl restart index-options.service
  healthy || log "Still not answering. See: journalctl -u index-options -n 50"
}

main "$@"; exit $?
