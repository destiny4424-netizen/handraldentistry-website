#!/usr/bin/env bash
# Meridian Trade updater and watchdog. Installed as /usr/local/sbin/meridian-trade-update
# and run every 5 minutes by meridian-trade-update.timer.
#
# Each run:
#   1. Fetches the GitHub branch. If _trade/ changed, checks the new Python files,
#      switches to the new code and restarts the server. If the new version does not
#      come up healthy, it rolls back automatically.
#   2. Checks the server answers on /healthz and restarts it if it does not.
#
#   meridian-trade-update            normal run (what the timer does)
#   meridian-trade-update --install  (re)install units and scripts, enable, start
set -uo pipefail

main() {
  REPO=/opt/meridian-trade/repo
  DEPLOY="$REPO/_trade/deploy"
  STATE=/var/lib/meridian-trade
  BRANCH=$(cat /etc/meridian-trade/branch 2>/dev/null || echo main)
  PORT=3050                         # clinic 3030, Handral Books 3020, scanner 3040
  SITE=/etc/caddy/meridian-trade.caddy

  if [ "${1:-}" = "--install" ]; then
    ensure_packages
    sync_files
    fix_caddy
    systemctl enable meridian-trade.service meridian-trade-update.timer >/dev/null
    systemctl restart meridian-trade.service
    systemctl start meridian-trade-update.timer
    if healthy; then
      echo "Meridian Trade is running on 127.0.0.1:$PORT"
      return 0
    fi
    echo "Server did not answer on port $PORT. See: journalctl -u meridian-trade -n 50"
    return 1
  fi

  ensure_packages
  retire_gemini_scanner
  update_code
  fix_caddy
  keep_imports
  watchdog
}

# Phone notifications need python3-cryptography (added 22 Nov 2026). The app picks it up without a restart.
ensure_packages() {
  python3 -c 'import cryptography' 2>/dev/null && return 0
  log "Installing python3-cryptography (phone notifications)"
  DEBIAN_FRONTEND=noninteractive apt-get install -y -qq python3-cryptography >/dev/null 2>&1 \
    || log "Could not install python3-cryptography yet; will try again in 5 minutes."
}

log() { echo "$*"; }

# Owner, 23 Dec 2026: "completely delete the recent scanner made from Gemini AI". That scanner
# (dhan-scanner.service, /opt/dhan-live-scanner, port 8000) could make its own Dhan token with the PIN + TOTP, and
# Dhan keeps one token per account, so each one it made cancelled the desk's ("808 Authentication Failed").
# Stop it, remove its service and its folder (its .env held the PIN and TOTP key), then restart the desk so it
# logs in again cleanly. Does nothing once it's gone.
retire_gemini_scanner() {
  local unit=/etc/systemd/system/dhan-scanner.service dir=/opt/dhan-live-scanner
  [ -e "$unit" ] || [ -d "$dir" ] || systemctl list-unit-files dhan-scanner.service 2>/dev/null | grep -q dhan-scanner \
    || return 0
  log "Removing the Gemini scanner (dhan-scanner): it made its own Dhan tokens and cancelled the desk's."
  systemctl disable --now dhan-scanner.service >/dev/null 2>&1
  rm -f "$unit"
  systemctl daemon-reload
  systemctl reset-failed dhan-scanner.service >/dev/null 2>&1
  case "$dir" in /opt/dhan-live-scanner) rm -rf -- "$dir" ;; esac
  systemctl restart meridian-trade.service
  healthy && log "Gemini scanner removed; the desk restarted and logs in to Dhan again by itself."
}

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

# /healthz answers exactly "ok" (the clinic server answers JSON), so another
# program on the port never counts as Meridian Trade being up.
healthy() {
  local i
  for i in $(seq 1 60); do        # 60 s: a busy market morning can be slow (21 Dec 2026)
    [ "$(curl -fsS -m 3 "http://127.0.0.1:$PORT/healthz" 2>/dev/null)" = "ok" ] && return 0
    sleep 1
  done
  return 1
}

# The web address must point at this app's port.
fix_caddy() {
  [ -f "$SITE" ] || return 0
  grep -q "reverse_proxy 127.0.0.1:$PORT\$" "$SITE" && return 0
  cp "$SITE" "$SITE.bak"
  sed -i -E "s#reverse_proxy 127\.0\.0\.1:[0-9]+#reverse_proxy 127.0.0.1:$PORT#" "$SITE"
  if caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile >/dev/null 2>&1; then
    systemctl reload caddy && log "Web address now points at Meridian Trade on port $PORT."
  else
    mv "$SITE.bak" "$SITE"
    log "Could not switch the web address to port $PORT (Caddy config invalid); left it as it was."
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
  install -m 755 "$DEPLOY/update.sh" /usr/local/sbin/meridian-trade-update
  install -m 755 "$DEPLOY/web.sh" /usr/local/sbin/meridian-trade-web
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
  for f in $(git -C "$REPO" ls-tree -r --name-only "$1" -- _trade | grep '\.py$'); do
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

  if git -C "$REPO" diff --quiet "$old" "$new" -- _trade; then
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

  log "Updating Meridian Trade ${old:0:7} -> ${new:0:7}"
  git -C "$REPO" reset --quiet --hard "$new"
  sync_files
  systemctl restart meridian-trade.service
  if healthy; then
    log "Update to ${new:0:7} is running."
    rm -f "$STATE/.bad-version"
    return
  fi

  log "Version ${new:0:7} did not start; rolling back to ${old:0:7}."
  echo "$new" > "$STATE/.bad-version"
  git -C "$REPO" reset --quiet --hard "$old"
  sync_files
  systemctl restart meridian-trade.service
  healthy && log "Rolled back; ${old:0:7} is running again."
}

watchdog() {
  if systemctl is-active --quiet meridian-trade.service && healthy; then
    return
  fi
  log "Server not answering on port $PORT; restarting it."
  systemctl restart meridian-trade.service
  healthy || log "Still not answering. See: journalctl -u meridian-trade -n 50"
}

main "$@"; exit $?
