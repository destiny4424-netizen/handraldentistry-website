#!/usr/bin/env bash
# Handral Clinic updater and watchdog. Installed as /usr/local/sbin/handral-clinic-update
# and run every 5 minutes by handral-clinic-update.timer.
#
# Each run fetches GitHub; if _clinic/ changed it checks the new server.py, backs up
# the database, restarts on the new code and rolls back if it does not come up.
# Then it checks the server answers on /healthz and restarts it if not.
#
#   handral-clinic-update            normal run (what the timer does)
#   handral-clinic-update --install  (re)install units and scripts, enable, start
set -uo pipefail

main() {
  REPO=/opt/handral-clinic/repo
  DEPLOY="$REPO/_clinic/deploy"
  STATE=/var/lib/handral-clinic
  BRANCH=$(cat /etc/handral-clinic/branch 2>/dev/null || echo main)
  PORT=$( (. /etc/default/handral-clinic 2>/dev/null; echo "${CLINIC_PORT:-3030}") )

  if [ "${1:-}" = "--install" ]; then
    sync_files
    ensure_pkgs
    systemctl enable handral-clinic.service handral-clinic-update.timer \
      handral-clinic-backup.timer >/dev/null
    systemctl restart handral-clinic.service
    systemctl start handral-clinic-update.timer handral-clinic-backup.timer
    if healthy; then
      echo "Handral Clinic server is running on 127.0.0.1:$PORT"
      return 0
    fi
    echo "Server did not answer on port $PORT. See: journalctl -u handral-clinic -n 50"
    return 1
  fi

  ensure_pkgs
  update_code
  keep_imports
  watchdog
}

# Tools for Ortho Assess email reports (reading report PDFs, writing the report PDF) and Face ID sign-in.
# Checked every run; installed only when missing, and the next run tries again if apt is busy.
ensure_pkgs() {
  local p missing=""
  for p in poppler-utils python3-pil python3-reportlab python3-cryptography; do
    dpkg -s "$p" >/dev/null 2>&1 || missing="$missing $p"
  done
  [ -z "$missing" ] && return 0
  log "Installing$missing"
  export DEBIAN_FRONTEND=noninteractive
  apt-get install -y -qq $missing >/dev/null 2>&1 || { apt-get update -qq >/dev/null 2>&1; apt-get install -y -qq $missing >/dev/null 2>&1; } \
    || log "Could not install$missing yet; will try again."
  return 0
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

healthy() {
  local i
  for i in $(seq 1 20); do
    curl -fsS -m 3 "http://127.0.0.1:$PORT/healthz" >/dev/null 2>&1 && return 0
    sleep 1
  done
  return 1
}

sync_files() {
  local changed=0 f
  for f in "$DEPLOY"/*.service "$DEPLOY"/*.timer; do
    if ! cmp -s "$f" "/etc/systemd/system/$(basename "$f")"; then
      install -m 644 "$f" /etc/systemd/system/
      changed=1
    fi
  done
  install -m 755 "$DEPLOY/update.sh" /usr/local/sbin/handral-clinic-update
  install -m 755 "$DEPLOY/backup.sh" /usr/local/sbin/handral-clinic-backup
  install -m 755 "$DEPLOY/web.sh" /usr/local/sbin/handral-clinic-web
  [ "$changed" = 1 ] && systemctl daemon-reload
  return 0
}

fetch() {
  local i
  for i in 1 2 3; do
    git -C "$REPO" fetch --quiet origin "$BRANCH" && return 0
    sleep $((i * 5))
  done
  return 1
}

update_code() {
  fetch || { log "Could not reach GitHub; keeping the current version."; return; }
  local old new
  old=$(git -C "$REPO" rev-parse HEAD)
  new=$(git -C "$REPO" rev-parse "origin/$BRANCH")
  [ "$old" = "$new" ] && return

  if git -C "$REPO" diff --quiet "$old" "$new" -- _clinic; then
    git -C "$REPO" reset --quiet --hard "$new"
    return
  fi
  [ "$(cat "$STATE/.bad-version" 2>/dev/null)" = "$new" ] && return

  if ! git -C "$REPO" show "$new:_clinic/server.py" | python3 -c \
      "import ast, sys; ast.parse(sys.stdin.read())" 2>/dev/null; then
    log "New server.py (${new:0:7}) has a syntax error; not installing it."
    echo "$new" > "$STATE/.bad-version"
    return
  fi

  log "Updating Handral Clinic ${old:0:7} -> ${new:0:7}"
  /usr/local/sbin/handral-clinic-backup pre-update || { log "Backup failed; not updating."; return; }
  git -C "$REPO" reset --quiet --hard "$new"
  sync_files
  systemctl restart handral-clinic.service
  if healthy; then
    log "Update to ${new:0:7} is running."
    rm -f "$STATE/.bad-version"
    return
  fi
  log "Version ${new:0:7} did not start; rolling back to ${old:0:7}."
  echo "$new" > "$STATE/.bad-version"
  git -C "$REPO" reset --quiet --hard "$old"
  sync_files
  systemctl restart handral-clinic.service
  healthy && log "Rolled back; ${old:0:7} is running again."
}

watchdog() {
  systemctl is-active --quiet handral-clinic.service && healthy && return
  log "Server not answering on port $PORT; restarting it."
  systemctl restart handral-clinic.service
  healthy || log "Still not answering. See: journalctl -u handral-clinic -n 50"
}

main "$@"; exit $?
