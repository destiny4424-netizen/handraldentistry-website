# Nemotron Scanner (F&O stocks, reviewed by NVIDIA Nemotron)

An app of its own, separate from Meridian (`_scanner/`). It scans every NSE F&O stock on Dhan data, then hands the
strongest picks to NVIDIA's **Nemotron** model, which reads them and says **Take**, **Watch** or **Skip** for each.
It never places orders.

## How it works
1. **The scan: fixed rules on Dhan candles (`scan.py`, no AI).**
   - **Intraday**, on 5-minute candles of the session, scored out of 100. It counts:
     - the side of VWAP; a pick must be on the right side of it;
     - the 9 EMA against the 21 EMA;
     - a break of the opening range (first 15 minutes);
     - the move on the day;
     - relative volume: today's volume so far against the same time on earlier days;
     - RSI;
     - where the price sits in the day's range.

     Entry is just past the last candle. The stop is behind the last 30 minutes' low (high for a short). It is
     sized from the stock's normal daily range: between 0.3 and 0.6 of the average high-low of earlier sessions,
     and never under 0.4% of the price. The targets are 1.5R and 2.5R.
   - **Swing**, on daily candles (about a year):
     - Trend: the 20 EMA against the 50 EMA, the 50 EMA against the 200 EMA, and the slope of the 20 EMA.
     - A trigger is required: a **20-day breakout or breakdown**, or a **pullback to the 20 EMA** that held. A trend
       with no trigger is not a pick.
     - Also counted: volume against the 20-day average, RSI, and how near the price is to the 52-week high or low.
     - Entry is just past today's high or low. The stop is behind the last 5 days (1 to 3 ATRs away). The targets are
       1.5R and 3R.
2. **The review: Nemotron (`nemotron.py`).**
   - The 10 best longs and 10 best shorts of each scan go to Nemotron in one request, as numbers only. These are the
     price, entry, stop, targets, risk %, VWAP/EMAs, RSI, ATR, relative volume and the 52-week range.
   - Nemotron is told to judge only from those numbers and not to invent news. It looks for conflicts such as
     overbought longs, late entries far from VWAP or the 20 EMA, thin volume, trades against the big trend and stops
     that are too wide.
   - It answers in JSON:
     - one line on the list as a whole;
     - for each pick: a verdict, a confidence from 1 to 5, why, and the main risk.
3. **When it runs.**
   - Intraday scans run every 15 minutes from 9:30 to 14:30, and the swing scan at 15:40 (Mon–Fri, IST).
   - **Scan now** runs a scan at any time. **Ask Nemotron again** re-reads the current list (at most every 2 minutes).
   - Saving a new key or model in Settings re-reads both lists at once.

A full intraday or swing scan of about 200 stocks takes about a minute, since Dhan allows a few requests a second.

## Keys
- **NVIDIA:**
  1. Make a free account at build.nvidia.com and open a Nemotron model.
  2. Click **Get API Key**.
  3. Paste the key in the app's **Settings**.

  The key is kept on the server (`settings.json`, readable only by the app) and never sent back to the page.
  Without a key, simple rules stand in for Nemotron, and the page says "demo rules".
- **Model:** "auto" by default. The app reads the models NVIDIA serves to your key and uses the newest Nemotron
  text model, preferring Super, then Ultra, Lightning and Nano. NVIDIA retires models: Nemotron 3 Super answered
  "410 Gone" from October 2026. When a model is retired or not served to the key (410 or 404), the app moves to the
  next one by itself and saves it in Settings. Any model id from build.nvidia.com can also be typed in.
- **Dhan:**
  - On the droplet it uses Meridian's keys (read-only), so the token Meridian renews every day carries over.
  - On a PC, paste the client id and token in Settings.
  - With no keys, it scans made-up demo candles.

**Anyone with the address can open the app (no sign-in), as with the other droplet apps.** Anyone with it can also
change or remove the NVIDIA key in Settings. They can't read the key.

## Run it
```bash
python3 server.py           # http://localhost:3090, demo candles until it has Dhan keys
python3 server.py --demo    # always demo candles
```
Only Python's standard library is needed.

Environment variables:
- `NEMO_PORT`, `NEMO_DATA_DIR`
- `NVIDIA_API_KEY`, `NEMO_MODEL`
- `NEMO_BASE_URL`: any OpenAI-style address, such as a self-hosted NIM
- `NEMO_ONLY=SBIN,TCS`: scan only those symbols

See the top of `server.py` for the rest.

## On the droplet
```bash
curl -fsSL https://raw.githubusercontent.com/destiny4424-netizen/handraldentistry-website/main/_nemotron/deploy/install.sh | sudo bash
```
- It runs as the service `nemotron-scanner` on port 3090, as the scanner's user, so it can read Meridian's keys.
- It installs new versions of `_nemotron/` from GitHub within 5 minutes, and rolls back by itself if one fails to start.
- It serves the app at `https://nemotron.handraldentistry.com` if that name points at the droplet. Otherwise it uses
  `https://nemotron.<ip>.sslip.io`.
- To see the address again: `cat /etc/nemotron-scanner/login.txt`.

## Tests
```bash
python3 -m unittest discover tests
```
The unit tests include a pretend NVIDIA API (`tests/fakenvidia.py`), so the real request and reply handling is tested.

The browser test runs in headless Chromium, against demo candles and the pretend NVIDIA API:
```bash
python3 tests/fakenvidia.py 3091 &
NEMO_BASE_URL=http://127.0.0.1:3091/v1 python3 server.py --demo &
node tests/e2e.js http://127.0.0.1:3090 --key good-key
```

This is a study tool, not advice. Nemotron sees only the scan's numbers and can be wrong.
