#!/usr/bin/env bash
# One-time setup of Video Notes on an Ubuntu/Debian droplet. Safe to run again.
#
#   curl -fsSL https://raw.githubusercontent.com/destiny4424-netizen/handraldentistry-website/main/_video/deploy/install.sh | sudo bash
#
# What it does:
#   - installs python3, git and curl
#   - checks out this repository to /opt/video-notes/repo
#   - runs the app as a systemd service that starts on boot and restarts on crash
#   - checks GitHub every 5 minutes and installs new versions of _video/ by itself
#   - serves it at a secure https:// address (no sign-in; see web.sh), next to
#     any other sites Caddy already serves (such as Handral Books)
#   - installs ffmpeg, and yt-dlp, anthropic and faster-whisper in /opt/video-notes/venv
# The Claude key entered in the app's Settings, the notes and their pictures are kept in /var/lib/video-notes.
set -euo pipefail

main() {
  [ "$(id -u)" = 0 ] || { echo "Please run with sudo."; exit 1; }

  REPO_URL=${VIDEO_REPO_URL:-https://github.com/destiny4424-netizen/handraldentistry-website.git}
  BRANCH=${VIDEO_BRANCH:-main}
  REPO=/opt/video-notes/repo
  DATA=/var/lib/video-notes

  step "Installing packages"
  export DEBIAN_FRONTEND=noninteractive
  apt-get update -qq
  apt-get install -y -qq git python3 python3-venv curl ca-certificates ffmpeg >/dev/null

  step "Creating the data folder (the app runs as its own system user)"
  id video-notes >/dev/null 2>&1 || useradd --system --home-dir "$DATA" --shell /usr/sbin/nologin video-notes
  install -d -o video-notes -g video-notes -m 750 "$DATA"
  install -d -m 755 /etc/video-notes
  echo "$BRANCH" > /etc/video-notes/branch

  step "Getting the code from GitHub ($BRANCH)"
  if [ -d "$REPO/.git" ]; then
    git -C "$REPO" remote set-url origin "$REPO_URL"
    git -C "$REPO" fetch --quiet origin "$BRANCH"
    git -C "$REPO" checkout --quiet -B "$BRANCH" "origin/$BRANCH"
    git -C "$REPO" reset --quiet --hard "origin/$BRANCH"
  else
    install -d -m 755 /opt/video-notes
    git clone --quiet --branch "$BRANCH" "$REPO_URL" "$REPO"
  fi

  step "Choosing the web address"
  bash "$REPO/_video/deploy/web.sh" --prepare

  step "Installing yt-dlp, the Claude library and speech-to-text (a few minutes the first time)"
  bash "$REPO/_video/deploy/update.sh" --packages

  step "Installing and starting the service"
  bash "$REPO/_video/deploy/update.sh" --install

  step "Setting up the secure web address"
  local web_ok=1
  bash "$REPO/_video/deploy/web.sh" || web_ok=0

  cat <<EOF

Done. Video Notes (paste a video link, get written notes with pictures) now runs on this server:
  - starts on boot and restarts itself if it ever stops
  - installs new versions pushed to GitHub ($BRANCH, _video/) within 5 minutes,
    and rolls back by itself if a new version fails to start; keeps yt-dlp up to date every day
  - uses the Claude key saved in the clinic app, if there is one; otherwise paste a Claude API key
    (console.anthropic.com) in the app's Settings (⚙︎) for the written notes. Until then you get the
    pictures with the transcript only.

Useful only if something looks wrong:
  systemctl status video-notes
  journalctl -u video-notes -u video-notes-update -n 50
EOF
  echo
  echo "Open this on your iPhone (Safari) or PC (no password needed):"
  echo "------------------------------------------------------------"
  cat /etc/video-notes/login.txt
  echo "------------------------------------------------------------"
  echo "To see the address again: cat /etc/video-notes/login.txt"
  [ "$web_ok" = 1 ] || echo "(The https address is not answering yet; see the message above.)"
}

step() { echo "==> $*"; }

main "$@"; exit $?
