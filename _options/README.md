# Index Options Lab (NIFTY and BANK NIFTY options)

An app of its own, separate from Meridian (`_scanner/`), for index options:

- **NIFTY**: weekly expiry (every Tuesday since Sep 2025), strikes 50 apart.
- **BANK NIFTY**: monthly expiry only (last Tuesday of the month since Sep 2025; NSE dropped its weekly in Nov 2024),
  strikes 100 apart.

Switch between them at the top of the page. It never places orders.

## What it shows
- **Live map**
  - Where the option sellers sit: walls, max pain, PCR, and open interest by strike with today's change.
  - Where the money went today (OI change × premium, sorted into writing, buying, covering and unwinding).
  - Today's expected move and the move to expiry.
  - IV vs realised volatility (the sellers' edge), dealer gamma, and an option chain with greeks.
- **Trade plans**
  - Intraday option buys with a small stop just behind a wall. They use only the walls inside today's
    expected move, and no target is further than that move.
  - Each plan shows the chance the index reaches it today.
  - Hedged sells (iron condor, bull put spread, bear call spread) at the walls to expiry.
- **Backtest**
  - Replays those plans on Dhan's expired options (`/charts/rollingoption`: 5-minute candles of ATM−10 … ATM+10
    with OI, IV and spot; `expiryFlag` WEEK for NIFTY, MONTH for BANK NIFTY), over the last 200 sessions (20–400).
  - Results per lot after costs, with time-stop and hold-to-expiry variants.
  - The first run downloads about 500 requests per index (a few minutes); later runs only fetch new days.
- **Price lab, Strategy builder, The math:** Black-Scholes step by step, payoffs, and plain-English notes.

Probabilities are model probabilities (lognormal), not predictions.

## Files
- `server.py`: web server (standard library only), Dhan calls, caching, sign-in, backtest jobs.
- `optionlab.py`: pricing, greeks, IV, probabilities, walls, money flow, plans (strike step and index are parameters).
- `optionbacktest.py`: fetch, cache and replay of the expired-options candles.
- `gex.py`: dealer gamma (a copy of `_scanner/gex.py`'s analysis, so this app stands alone).
- `static/index.html`: the page.
- `deploy/`: droplet install, updater, web address.

## Dhan keys
1. Keys pasted in the app (⚙ Settings) are used first.
2. Otherwise Meridian's saved keys (`/var/lib/orderblock-scanner/settings.json`) are used, read-only. The service runs as
   the scanner's system user to read them, and Meridian's daily token renewal carries over.
3. No keys at all: demo data.

## On the droplet
```bash
curl -fsSL https://raw.githubusercontent.com/destiny4424-netizen/handraldentistry-website/main/_options/deploy/install.sh | sudo bash
```
- **What it sets up:**
  - Runs as `index-options` on `127.0.0.1:3070`; Caddy serves it over https.
  - Address: `options.handraldentistry.com` if that name points at the droplet, else `options.<ip>.sslip.io`.
  - Updates itself from GitHub (`_options/`) every 5 minutes and rolls back a version that fails to start.
- **Address and password:** `sudo cat /etc/index-options/login.txt`.
- **New password:** `curl -fsSL .../_options/deploy/install.sh | sudo OPTIONS_NEW_PASSWORD=1 bash`.
- **Logs:** `journalctl -u index-options -u index-options-update -n 50`.

## Running it locally
```bash
cd _options
python3 server.py            # http://localhost:3070 (demo data without keys; Meridian's keys if found)
python3 server.py --demo     # always demo data
python3 -m unittest discover tests
```
Settings, saved backtests and downloaded history live in `OPT_DATA_DIR` (default `~/.index-options`).
