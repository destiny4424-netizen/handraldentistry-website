# Long Term Picks (Indian stocks, IPOs and mutual funds worth holding for years)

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
- **Funds tab (mutual funds)**: every open-ended **Direct plan, Growth option** fund (no ETFs, no IDCW), each compared
  only with its own category (index funds with funds on the same index) and scored out of 100 (`funds.py`):
  consistency 30 (how often its 3-year return, at each month-end of the last 5 years, beat the category's middle fund),
  returns 25 (3- and 5-year, ranked), risk 25 (worst fall, volatility, share of NIFTY's falling months taken),
  risk-adjusted 20 (Sharpe, Sortino at a 6.5% risk-free rate). Funds under 3 years old aren't scored. Flags: lagging
  (below the category's middle fund on 1-year return at each of the last 4 quarter-ends), falls more than the market.
  Lists: best in each category, consistent equity, equity that falls less, index, ELSS, hybrid, debt, all; a category
  filter; a report per fund (NAV vs NIFTY, rolling 3-year returns vs the category, key numbers, top peers). The search
  bar finds funds too. **My fund plan** (`fundplan.py`): SIP or lump sum, horizon and risk set the equity share
  (20–90%), split across large / flexi / mid / small cap (ELSS for tax saving, a Nifty 50 index fund if chosen) and
  debt categories by horizon; the top fund of each category with alternatives; lump sums move in by STP over 3–12
  months. **Fund holdings** (invested, units, SIP) show value, gain and what to do; **fund alerts** to the phone: a held
  or planned fund starts lagging (with the category's best fund to switch to), NIFTY falls 10 / 15 / 20% below its
  52-week high (top up), equity drifts more than 10 points from the plan (rebalance).
- **IPO tab**: open, closing-soon, upcoming and recently listed IPOs from NSE, with price band, lot and minimum
  amount, subscription by category and a verdict (`ipoadvice.py`). Two judgements: **listing demand** (QIB first, then
  the total, then the grey-market premium if entered) and **business quality** (sales and profit growth, ROE, debt,
  P/E vs listed peers, share of OFS; typed in from the RHP per phone). Verdicts: apply and hold long term, apply and
  sell half on listing, apply for listing gains only, apply for the long term on a quiet listing, skip, avoid, or wait
  for the last day's QIB numbers; SME IPOs listing gains only on strong demand. Retail allotment odds. After listing:
  exit on a close below the listing-day low or 10% under the issue price, book big gains in weak businesses, hold
  strong ones (price chart, link to the stock's scorecard). **I got shares** tracks an allotment; **Check any IPO**
  takes hand-entered numbers. Alerts (per phone): an IPO opening, the last-day verdict, and listing-day / exit alerts
  for its allotments.
- **How we pick** tab: the scorecard, the screens, how IPOs and funds are picked, and further criteria for handpicking, buying,
  holding and selling.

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
- **Mutual funds**: AMFI's daily NAV file (`www.amfiindia.com/spages/NAVAll.txt`) every 4 hours and late evening, each
  new NAV added to the stored history; each fund's full history once from mfapi.in (one fund a second, about half an
  hour for all, re-read monthly). "The market" for funds is the oldest Nifty 50 index fund's NAV (NIFTY with dividends).
  Expense ratio and fund size aren't in these files: the report says to check them. Demo: made-up funds (`demofunds.py`).
- **IPOs**: NSE's public IPO JSON (current and upcoming issues, subscription by category), every 30 minutes in market
  hours, after a browser-like visit for cookies. Listing is taken as 3 working days after the issue closes; listed
  IPOs get Dhan daily prices. Remembered for a year in `ipo/known.json`. NSE blocks many server addresses (the Data tab
  shows the error). Then the list is filled by **pasting from NSE**: copy NSE's Current / Upcoming Issues table on the
  phone and paste it into the IPO tab (`/api/ipo/paste`; pasting again updates, never doubles), and on an IPO's page paste
  its subscription table for the QIB / NII / retail numbers (the price band, lot and symbol are picked up too). IPOs pasted
  without their symbol are keyed by name and matched to their NSE symbol in Dhan's list once they trade. NSE's official AI
  service (mcp.nseindia.in) has no IPO data. **Check any IPO** works without any list. Demo: made-up IPOs (`demoipo.py`).
- Data is kept in `LT_DATA_DIR` (`/var/lib/long-term-picks` on the droplet): one small file per stock, one per fund in `mf/`.

Files: `fundamentals.py` (reads a Screener page, works out ratios and the F-score), `technicals.py` (trend), `signals.py` (buy and exit signals), `planner.py` (plans), `webpush.py` (alerts), `sectors.py` (sector list and matching),
`scoring.py` (criteria, red flags, verdicts, screens), `funds.py` (fund files, measures, category scoring),
`fundplan.py` (fund plans), `ipoadvice.py` (IPO rules), `ipo.py` (IPO data, alerts), `demoipo.py`, `mf.py` (fund data, lists, reports, fund alerts), `server.py` (data, crawlers, web), `demo.py`,
`demofunds.py`, `static/index.html`.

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
