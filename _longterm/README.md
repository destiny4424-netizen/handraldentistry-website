# Long Term Picks (Indian stocks worth holding for years)

An app of its own, separate from the Trading Desk (`_trade/`), the Options Lab (`_options/`) and Meridian (`_scanner/`).
It looks for stocks to buy and hold for years, not for trades. It never places orders.

## What it does
- **Scores every NSE stock out of 100** on what a long-term investor checks:

  | Group | Points | Checks |
  |---|---|---|
  | Quality | 30 | ROCE (ROE and return on assets for banks/NBFCs), 5-year ROE, profit turning into cash, margins, no loss years, Piotroski F-score |
  | Growth | 25 | 5-year sales and profit growth, how steadily profit grew over 10 years, growth in the last 12 months and latest quarter |
  | Strength | 20 | debt/equity, interest cover, promoter stake and selling, pledged shares, FII + DII buying |
  | Value | 10 | PEG, P/E |
  | Trend | 15 | above a rising 200-day average, 50 above 200, near the 52-week high, beating NIFTY, not stretched |

  Each check shows its value, the rule and why it matters. Missing data is left out, never counted as a pass, and the
  page says how much of the scorecard could be checked.
- **Red flags** shown separately: pledging over 20%, promoters selling, heavy debt, weak interest cover, profit not
  turning into cash, customers paying slower, losses, tiny or illiquid stocks, falling knives, P/E over 100.
- **A verdict**: Strong long-term candidate · Good business, wait for a better entry · Watchlist · Check the red flag ·
  Avoid for now, plus **how to buy** (in parts; the zone between the 50- and 200-day averages; wait if stretched).
- **Ready-made screens**: Top picks, Coffee Can (sales +10% and ROCE 15% every year for 10 years), Quality at a fair
  price, Magic Formula (Greenblatt), Debt-free growers, Dividend compounders, Quality in an uptrend, Great business
  wait for price, and a ★ watchlist. Filters: **Large / Mid / Small / Micro cap** (SEBI ranks: 1–100, 101–250, 251–500, beyond; by market cap until most stocks are read), **sector** (a fixed list of 22: Banks, Financial services, IT, Healthcare & Pharma, Telecom, Energy, Power, Metals & Mining, Auto, FMCG, Chemicals, Cement, Realty, Construction, Capital goods & defence, Consumer durables, Retail, Media, Textiles, Logistics, Paper & others, Other; each stock is sorted in by `sectors.py` from its NSE industry on Screener, else its name; remembered on the device) and red flags; every column sorts.
- **Search bar**: type a symbol or company name for the full report: scorecard, every check, charts (price with 50/200-day
  averages, 12 years of sales and profit, ROCE by year, promoter holding by quarter), key numbers, Screener's own notes,
  and a **handpicking checklist** (moat, pricing power, management, related parties, capital allocation, disruption,
  valuation vs its own history, position size) ticked and saved on the device.
- **Interact tab**: tell it the money to invest, how long (1–3 / 3–5 / 5+ years), how much risk (low / medium / high)
  and, if you like, the sectors. It suggests a plan (`planner.py`):
  - stocks with score 55+, no serious red flag; ranking re-weighted for the horizon (short leans on trend and value,
    long on quality and growth); size mix by risk (low 70% large / 30% mid; medium 50 / 30 / 20 small; high 30 / 35 / 35);
    5–15 stocks by amount, no sector over a quarter, each affordable;
  - how much in each and how many shares, bought in 2 / 3 / 4 monthly parts; the first part now if the trend is up,
    else wait for a buy signal; exit on a 15 / 20 / 25% trailing stop, a close well below the 200-day average, or the
    business weakening.
  - **I bought this** (on a suggestion or any report) tracks a holding: gain, trailing stop and what to do now.
- **Signals and phone alerts** (`signals.py`), checked each evening once the day's prices are in:
  buy — uptrend started (close above a 200-day average that's no longer falling), golden cross, breakout to a 52-week
  high on 1.5x volume, bounce off support (dipped to the 50- or 200-day average, closed back above yesterday's high);
  exit — trend broken (3% under the 200-day), death cross, stretched (50% above the 200-day: book part), trailing stop
  hit, business weakened. Each phone gets alerts only for its own plan, ★ watchlist and holdings (and, if ticked, up to
  3 of the day's best buy signals across the market); never the same alert twice. Each browser has a random device id;
  the server keeps that device's plan, ★ list, holdings and push subscription in `devices.json` (no names). On iPhone,
  alerts need the app added to the Home Screen (iOS 16.4+). Notifications use `webpush.py` (a copy of the Options Lab's)
  and python3-cryptography, which the installer and updater install.
- **How we pick** tab: the scorecard, the screens, and further criteria for handpicking, buying, holding and selling.

## Where the data comes from
- **The list**: every NSE equity (series EQ) in Dhan's instrument list, refreshed daily.
- **Fundamentals**: each company's Screener.in page (consolidated accounts when reported, else standalone). The server
  reads one page every 6 seconds in the background (slower after Screener says "too many requests"), oldest first, and re-reads each stock weekly; the first full pass
  over ~2,000 stocks takes several hours and the screens fill in as it goes. A searched stock is read at once, ahead of the background reader. If Screener
  answers "too many requests" the background reader pauses (10 minutes, doubling up to 2 hours) while searches wait at most 2 minutes; meanwhile a search shows the price checks only. Screener is a third-party website: its pages can change, and heavy
  automated reading may be against its terms, so the gap is kept slow (`LT_FUND_GAP`).
- **Prices**: Dhan daily candles (about 3 years) for every stock with fundamentals, refreshed once a day after 16:00 IST,
  and NIFTY for relative strength. Dhan keys: this app's own (Data tab, PC only) or Meridian's (read-only, as the
  Options Lab does). No keys: demo data with made-up companies.
- Data is kept in `LT_DATA_DIR` (`/var/lib/long-term-picks` on the droplet): one small file per stock.

Files: `fundamentals.py` (reads a Screener page, works out ratios and the F-score), `technicals.py` (trend), `signals.py` (buy and exit signals), `planner.py` (plans), `webpush.py` (alerts), `sectors.py` (sector list and matching),
`scoring.py` (criteria, red flags, verdicts, screens), `server.py` (data, crawlers, web), `demo.py`, `static/index.html`.

## Run it
```bash
cd _longterm
python3 server.py --demo          # http://localhost:3080, made-up companies
python3 server.py                 # live, with Dhan keys
```

## On the droplet
```bash
curl -fsSL https://raw.githubusercontent.com/destiny4424-netizen/handraldentistry-website/main/_longterm/deploy/install.sh | sudo bash
```
Runs as `long-term-picks` on port 3080 (as the scanner's user, to read Meridian's Dhan keys), served by Caddy at
`stocks.handraldentistry.com` if that points at the droplet, else `stocks.<ip>.sslip.io`. No sign-in (like the
Options Lab). Updates from GitHub every 5 minutes and rolls back a version that fails to start.
Add it to the iPhone home screen from Safari: Share → Add to Home Screen.

## Tests
```bash
cd _longterm
python3 -m unittest discover tests
python3 server.py --demo & node tests/e2e.js http://127.0.0.1:3080
```

This is a research tool, not investment advice. Numbers can be late or wrong; read the annual report before investing.
