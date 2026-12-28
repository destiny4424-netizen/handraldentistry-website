# Working on this repository

## Pull requests
The owner has said Claude may merge its own pull requests into `main` without asking first.
For each change: make it, test it (for `photos/`, `clinic/` and `ortho/`, load the page in headless Chromium
and check it works), push the branch, open the pull request, merge it, then tell the owner
in plain words what changed. Don't merge a change that failed its tests or that you couldn't test;
say what's wrong instead.

## Patient data
This repository is public and `main` is published on handraldentistry.com by GitHub Pages.
Never commit patient photos, records, names or anything taken from the owner's Gmail.
The Clinic Photos app (`photos/`) keeps photos only on the phone; Ortho Assess (its own repository) keeps records in the browser and, when the doctor signs in to ☁️ sync, in `ortho.db` on the droplet (per login; served by `_clinic/server.py` under `/api/ortho/`).

## Layout
- `index.html` — public patient website
- `logo.svg` — the clinic logo (redrawn from the owner's picture), used by every page; `icon-180.png`, `icon-192.png` and `logo-512.png` are made from it
- `clinic/` — staff clinic management app
- `_clinic/` — clinic server on the droplet (records for `clinic/`, Ortho Assess sync, and `assistant.py`, the WhatsApp &
  Instagram patient assistant). Test with `cd _clinic && python3 -m unittest discover tests` and, from the repository root,
  `node _clinic/tests/e2e_assistant.js`, `node _clinic/tests/e2e_register.js`, `node _clinic/tests/e2e_calendar.js`, `node _clinic/tests/e2e_webbook.js` (website booking and phone notifications: `webbook.py`, `push.py`, `clinic/sw.js`) and `node _clinic/tests/e2e_faceid.js` (start everything themselves; headless Chromium). Never commit Meta or Claude keys.
- `lab/` — Handral Lab, stand-alone tracker for cases sent to dental labs. No login (the owner's choice); records stay in the browser of
  one device, so never put real records on an open server address. `/api/lab/` in `_clinic/server.py` (`lab.db`) only holds the cases from before,
  to copy in. Test with `node _clinic/tests/e2e_labapp.js` from the repository root.
- `photos/` — Clinic Photos, the iPhone photo organiser (single HTML file, no build step)
- `ortho/` — redirect to Ortho Assess (destiny4424-netizen/ortho-assess); its cases sync through `_clinic/server.py`
- `_books/` — bookkeeping app that runs on the droplet (not published; see README; its Tally view is `/tally`). Test with
  `python3 -m unittest discover tests` and, with a demo server running (see README), `node tests/e2e_tally.js`
  and (sign-in, Face ID) `node tests/e2e_login.js`. Never commit the sign-in password.
- `_scanner/` — OrderBlock Scanner, F&O scanner on Dhan data that runs on the droplet (not published; see README)
- `_options/` — Index Options Lab, NIFTY weekly / BANK NIFTY monthly options lab and backtest on Dhan data; runs on the droplet
  as `index-options` (port 3070, not published; see its README). Test with `python3 -m unittest discover tests` and,
  with `python3 server.py --demo` running, load it in headless Chromium.
- `_longterm/` — Long Term Picks, long-term stock and mutual-fund picker (fundamentals from Screener.in, prices from Dhan,
  fund NAVs from AMFI/mfapi.in; scorecard, red flags, screens, stock and fund search, IPO apply/hold/exit advice from NSE data, plans and alerts); runs on the droplet as `long-term-picks` (port 3080, not published; see its README).
  Test with `python3 -m unittest discover tests` and, with `python3 server.py --demo` running, `node tests/e2e.js`
  (headless Chromium).
- `_nemotron/` — Nemotron Scanner, F&O intraday and swing scans on Dhan data, with the top picks reviewed by NVIDIA Nemotron
  (Take / Watch / Skip); runs on the droplet as `nemotron-scanner` (port 3090, not published; see its README).
  Test with `python3 -m unittest discover tests` and, with `python3 tests/fakenvidia.py 3091` and
  `NEMO_BASE_URL=http://127.0.0.1:3091/v1 python3 server.py --demo` running, `node tests/e2e.js http://127.0.0.1:3090 --key good-key`.
  Never commit the NVIDIA API key.
- `_trade/` — Handral Trading Desk (installed on the droplet as `meridian-trade`), trading app that places real orders on the owner's Dhan account; runs on the droplet
  (not published). Test with `python3 -m unittest discover tests` and, with `python3 trade.py --demo` running,
  `node tests/e2e.js` (pretend Dhan, headless Chromium). Never commit the Dhan token, trades or the order log.
  The same code also runs as a stand-alone desk on a Zerodha account (`MT_BROKER=zerodha`, service `handral-zerodha`,
  port 3051, own checkout/user/updater in `deploy/zerodha/`, no link to the Dhan desk or the scanner; `kite.py`,
  `kitestream.py`, `mockkite.py`). Test it too: `tests/test_kite.py` runs with the unit tests,
  and with `MT_BROKER=zerodha MT_PORT=3060 python3 trade.py --demo` running, `node tests/e2e_kite.js`.
  Never commit the Kite API key/secret or access token.
- `_video/` — Video Notes: paste any video link (YouTube, Instagram, any website; any language) and get written notes
  with pictures from the video, written by Claude; runs on the droplet as `video-notes` (port 3100, not published; see its README).
  Test with `python3 -m unittest discover tests` (needs ffmpeg, yt-dlp, anthropic) and, with `tests/testvideo.py 3102`,
  `tests/fakeclaude.py 3101` and `VN_ALLOW_LOCAL=1 VN_BASE_URL=http://127.0.0.1:3101 python3 server.py` running,
  `node tests/e2e.js` (headless Chromium). Never commit the Claude API key or cookies.
