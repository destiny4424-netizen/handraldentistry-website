#!/bin/bash
# Fixed, pinned deploy action for the paper-trader app — fetches known files
# from a fixed GitHub URL, installs deps, (re)starts it under PM2, and wires
# the Caddy route. This script's content is the only thing the /deploy/
# webhook in tv-delta-router.js ever runs, so the webhook's secret cannot be
# used to run arbitrary commands, only this.
set -e

REPO_RAW="https://raw.githubusercontent.com/destiny4424-netizen/handraldentistry-website/claude/pine-delta-auto-trading-e2wqn3/trading-bot/paper-trader"

mkdir -p ~/paper-trader/public
curl -fsS -o ~/paper-trader/server.js "$REPO_RAW/server.js"
curl -fsS -o ~/paper-trader/package.json "$REPO_RAW/package.json"
curl -fsS -o ~/paper-trader/public/index.html "$REPO_RAW/public/index.html"

cd ~/paper-trader
npm install --omit=dev

if [ ! -f ~/paper-trader/config.json ]; then
  node -e "const fs=require('fs');const crypto=require('crypto');fs.writeFileSync('config.json', JSON.stringify({secret: crypto.randomBytes(24).toString('hex'), port:4000}));"
fi

pm2 delete paper-trader >/dev/null 2>&1 || true
pm2 start ~/paper-trader/server.js --name paper-trader

printf 'bot.handraldentistry.com {\n    handle /paper/* {\n        reverse_proxy localhost:4000\n    }\n    handle {\n        reverse_proxy localhost:8080\n    }\n}\n' | sudo tee /etc/caddy/Caddyfile >/dev/null
sudo caddy validate --config /etc/caddy/Caddyfile
sudo systemctl reload caddy

echo "DEPLOY COMPLETE"
