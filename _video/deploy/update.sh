#!/usr/bin/env bash
# Video Notes updater and watchdog. Installed as /usr/local/sbin/video-notes-update
# and run every 5 minutes by video-notes-update.timer.
#
# Each run:
#   1. Fetches the GitHub branch. If _video/ changed, checks the new Python files,
#      switches to the new code and restarts the server. If the new version does not
#      come up healthy, it rolls back automatically.
#   2. Checks the server answers on /healthz and restarts it if it does not.
#
#   video-notes-update            normal run (what the timer does)
#   video-notes-update --install  (re)install units and scripts, enable, start
set -uo pipefail

main() {
  REPO=/opt/video-notes/repo
  DEPLOY="$REPO/_video/deploy"
  STATE=/var/lib/video-notes
  BRANCH=$(cat /etc/video-notes/branch 2>/dev/null || echo main)
  PORT=3100                         # clinic 3030, Books 3020, scanner 3040, trading desks 3050/3051, options 3070, long term 3080, nemotron 3090
  SITE=/etc/caddy/video-notes.caddy

  VENV=/opt/video-notes/venv
  if [ "${1:-}" = "--packages" ]; then
    packages force
    return $?
  fi
  if [ "${1:-}" = "--install" ]; then
    packages
    borrow_clinic_key
    sync_files
    fix_caddy
    systemctl enable video-notes.service video-notes-update.timer >/dev/null
    systemctl restart video-notes.service
    systemctl start video-notes-update.timer
    if healthy; then
      echo "Video Notes is running on 127.0.0.1:$PORT"
      return 0
    fi
    echo "Server did not answer on port $PORT. See: journalctl -u video-notes -n 50"
    return 1
  fi

  update_code
  packages
  borrow_clinic_key
  fix_caddy
  keep_imports
  watchdog
}

log() { echo "$*"; }

# The Claude key: if Video Notes has none yet and the clinic app on this droplet has one saved (Settings there),
# use that one, so it doesn't have to be pasted twice. Done once: after that the key is managed in Video Notes'
# own Settings (removing it there is not undone). Only the one setting is read from the clinic's database.
borrow_clinic_key() {
  local db=${CLINIC_DB:-/var/lib/handral-clinic/clinic.db} mark="$STATE/.clinic-key-checked"
  [ -f "$db" ] && [ ! -e "$mark" ] && [ -d "$STATE" ] || return 0
  python3 - "$db" "$STATE/settings.json" <<'PY' || return 0
import json, os, sqlite3, sys
db, path = sys.argv[1], sys.argv[2]
try:
    s = json.load(open(path))
except (OSError, ValueError):
    s = {}
if s.get("anthropic_key"):
    sys.exit(0)                                     # already has its own key: nothing to do
try:
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=10)
    row = con.execute("SELECT v FROM meta WHERE k='anthropic_key'").fetchone()
    con.close()
except sqlite3.Error:
    sys.exit(1)                                     # try again next time
if not row or not str(row[0]).startswith("sk-ant-"):
    sys.exit(1)                                     # the clinic has no key (yet)
s["anthropic_key"] = row[0]
tmp = path + ".tmp"
with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
    json.dump(s, f, indent=1)
os.replace(tmp, path)
print("Using the Claude key saved in the clinic app.")
PY
  chown video-notes:video-notes "$STATE/settings.json" 2>/dev/null
  touch "$mark"
}

# The Python packages, in their own folder. Installed again when requirements.txt changes, and yt-dlp is
# brought up to date once a day (sites such as YouTube change often, and old versions stop working).
packages() {
  local req="$REPO/_video/requirements.txt" stamp="$VENV/.installed" day="$VENV/.yt-dlp-day"
  [ -x "$VENV/bin/python" ] || python3 -m venv "$VENV" || { log "Could not make $VENV (apt install python3-venv)."; return 1; }
  if [ "${1:-}" = force ] || ! cmp -s "$req" "$stamp"; then
    "$VENV/bin/pip" install --quiet --upgrade pip >/dev/null 2>&1
    if "$VENV/bin/pip" install --quiet --upgrade -r "$req"; then
      cp "$req" "$stamp"
      date +%F > "$day"
      log "Python packages installed."
      [ "${1:-}" = force ] || systemctl try-restart video-notes.service
    else
      log "Installing the Python packages failed; will try again in 5 minutes."
      return 1
    fi
  elif [ "$(cat "$day" 2>/dev/null)" != "$(date +%F)" ]; then
    if "$VENV/bin/pip" install --quiet --upgrade yt-dlp; then
      date +%F > "$day"
      # A newer yt-dlp is used from the next video on; the running server picks it up at its next restart.
      systemctl try-restart video-notes.service
    fi
  fi
  return 0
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
  grep -q "reverse_proxy 127.0.0.1:$PORT\$" "$SITE" && return 0
  cp "$SITE" "$SITE.bak"
  sed -i -E "s#reverse_proxy 127\.0\.0\.1:[0-9]+#reverse_proxy 127.0.0.1:$PORT#" "$SITE"
  if caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile >/dev/null 2>&1; then
    systemctl reload caddy && log "Web address now points at the app on port $PORT."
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
  install -m 755 "$DEPLOY/update.sh" /usr/local/sbin/video-notes-update
  install -m 755 "$DEPLOY/web.sh" /usr/local/sbin/video-notes-web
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
  for f in $(git -C "$REPO" ls-tree -r --name-only "$1" -- _video | grep '\.py$'); do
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

  if git -C "$REPO" diff --quiet "$old" "$new" -- _video; then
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

  log "Updating Video Notes ${old:0:7} -> ${new:0:7}"
  git -C "$REPO" reset --quiet --hard "$new"
  sync_files
  systemctl restart video-notes.service
  if healthy; then
    log "Update to ${new:0:7} is running."
    rm -f "$STATE/.bad-version"
    return
  fi

  log "Version ${new:0:7} did not start; rolling back to ${old:0:7}."
  echo "$new" > "$STATE/.bad-version"
  git -C "$REPO" reset --quiet --hard "$old"
  sync_files
  systemctl restart video-notes.service
  healthy && log "Rolled back; ${old:0:7} is running again."
}

watchdog() {
  if systemctl is-active --quiet video-notes.service && healthy; then
    return
  fi
  log "Server not answering on port $PORT; restarting it."
  systemctl restart video-notes.service
  healthy || log "Still not answering. See: journalctl -u video-notes -n 50"
}

main "$@"; exit $?
