#!/usr/bin/env bash
# One-time setup of Index Options Lab on an Ubuntu/Debian droplet. Safe to run again.
#
#   curl -fsSL https://raw.githubusercontent.com/destiny4424-netizen/handraldentistry-website/main/_options/deploy/install.sh | sudo bash
#
# What it does:
#   - installs python3, python3-cryptography (phone notifications), git and curl
#   - checks out this repository to /opt/index-options/repo
#   - runs the app as a systemd service that starts on boot and restarts on crash
#   - checks GitHub every 5 minutes and installs new versions of _options/ by itself
#   - serves it at a secure https:// address with a password (see web.sh), next to
#     any other sites Caddy already serves (such as Handral Books)
# It uses Meridian's Dhan keys (read-only, as the scanner's system user) when Meridian is installed
# here; keys entered in the app's Settings are kept in /var/lib/index-options.
set -euo pipefail

main() {
  [ "$(id -u)" = 0 ] || { echo "Please run with sudo."; exit 1; }

  REPO_URL=${OPTIONS_REPO_URL:-https://github.com/destiny4424-netizen/handraldentistry-website.git}
  BRANCH=${OPTIONS_BRANCH:-main}
  REPO=/opt/index-options/repo
  DATA=/var/lib/index-options

  step "Installing packages"
  export DEBIAN_FRONTEND=noninteractive
  apt-get update -qq
  apt-get install -y -qq git python3 python3-cryptography curl ca-certificates >/dev/null

  step "Creating the data folder (the app runs as the scanner's system user)"
  id scanner >/dev/null 2>&1 || useradd --system --home-dir "$DATA" --shell /usr/sbin/nologin scanner
  install -d -o scanner -g scanner -m 750 "$DATA"
  install -d -m 755 /etc/index-options
  echo "$BRANCH" > /etc/index-options/branch

  step "Getting the code from GitHub ($BRANCH)"
  if [ -d "$REPO/.git" ]; then
    git -C "$REPO" remote set-url origin "$REPO_URL"
    git -C "$REPO" fetch --quiet origin "$BRANCH"
    git -C "$REPO" checkout --quiet -B "$BRANCH" "origin/$BRANCH"
    git -C "$REPO" reset --quiet --hard "origin/$BRANCH"
  else
    install -d -m 755 /opt/index-options
    git clone --quiet --branch "$BRANCH" "$REPO_URL" "$REPO"
  fi

  step "Choosing the web address and password"
  bash "$REPO/_options/deploy/web.sh" --prepare

  step "Installing and starting the service"
  bash "$REPO/_options/deploy/update.sh" --install

  step "Setting up the secure web address"
  local web_ok=1
  bash "$REPO/_options/deploy/web.sh" || web_ok=0

  cat <<EOF

Done. Index Options Lab (NIFTY weekly and BANK NIFTY monthly options) now runs on this server:
  - starts on boot and restarts itself if it ever stops
  - installs new versions pushed to GitHub ($BRANCH, _options/) within 5 minutes,
    and rolls back by itself if a new version fails to start
  - uses Meridian's Dhan keys if Meridian is installed here (its daily token renewal carries over);
    otherwise paste Dhan keys in the app (Settings). Until then it shows demo data.

Useful only if something looks wrong:
  systemctl status index-options
  journalctl -u index-options -u index-options-update -n 50
EOF
  echo
  echo "Open this on your iPhone (Safari) or PC and sign in with the password:"
  echo "------------------------------------------------------------"
  cat /etc/index-options/login.txt
  echo "------------------------------------------------------------"
  echo "To see the address and password again: sudo cat /etc/index-options/login.txt"
  [ "$web_ok" = 1 ] || echo "(The https address is not answering yet; see the message above.)"
}

step() { echo "==> $*"; }

main "$@"; exit $?
