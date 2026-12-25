# Meridian · Market Desk (formerly OrderBlock Scanner)

**Running it in the cloud (recommended):** see "OrderBlock Scanner" in the repository's main
README. One command on the droplet, then it runs 24/7 and you open it from your iPhone anywhere.
The steps below are for running it on a Windows PC instead.

A live scanner that checks every NSE F&O stock for order blocks and liquidity using
your Dhan account, and ranks the strongest bullish and bearish setups.

- **Intraday (opens first):** the scans at 9:30, 9:45, 10:00 and 10:15 put all liquid F&O stocks through a
  series of filters. The best 5–6 trades are shown with **entry, stop-loss, target 1, target 2, R:R and
  risk %**, plus a stock option (call or put) with its own entry, SL and targets. From 10:30 the tab shows
  **Today's intraday list**: every stock given that morning, once each, to trade when its entry breaks. A flow chart
  shows how many stocks passed each filter, next to a sector strength table.
- **Market panel (top of Intraday):**
  - **NIFTY 50 and BANK NIFTY** each get a **Bullish / Bearish / Sideways** verdict with the reasons: above or below
    today's open and yesterday's close, the 20-EMA on 5-minute candles, and breaks of the first-15-minute range.
  - **India VIX** is shown against its own 20-day average. **Breadth** is how many F&O stocks are up vs down.
  - The **top 5 F&O gainers and losers** come with relative volume.
  - A one-line verdict says which side to favour.
  - Reminders: NIFTY weekly expiry day (from Dhan's contract list), the first 15 minutes, and no new entries after 3 PM.
  - The header shows NIFTY's direction on every tab.
  - Each pick card shows whether it is **with or against NIFTY**, above or below **VWAP**, its **relative volume**
    and its move **vs NIFTY** today.
- **Event risk (Market panel):** Fed (FOMC) and RBI policy days, the Budget, MCX crude oil, USD/INR and world
  headlines (war, sanctions, tariffs...) give a Low / Medium / High risk level. Picks are tagged when crude, the
  rupee, an RBI day or the company's quarterly results affect them, with the company's latest news.
- **Today's trades:** every intraday pick is **locked in the moment it first appears**, with its entry, stop and
  targets frozen. Later scans can bring new picks, but earlier ones never disappear. Each trade is followed
  on 5-minute candles:
  - Waiting for trigger → Triggered → T1 hit (half booked, stop moved to cost) → T2 hit, or SL hit
  - Not triggered by 3 PM, or closed at 3:15 PM
  - The result is in R (multiples of the risk), with a running total and win rate for the day
  - Saved on the server, so it survives restarts
- **Ranked lists:** the top 20 bullish and top 20 bearish stocks, strongest first.
- **Strength map:** how many stocks are choppy and how many are strong, on each side.
- **Chart:** recent candles with the order block zone, support, resistance and the liquidity level.
- **Pivots & trend (on every chart, tick box above the chart):** the pivot levels **P, R1–R5 and S1–S5** from the
  previous day's high, low and close (on daily charts: the previous week's), shown when they are near the price; a
  **trend line** (Supertrend, ATR 10 × 3) that is green under price in an uptrend and red over it in a downtrend; and a
  **Trend up / Trend down** marker on the candle where the trend turns. The line above the chart says which way the
  trend is, since when, and where the price is among the pivots ("between R1 and R2"). The tick box is remembered.
  Code: `pivots.py` (tests: `tests/test_pivots.py`).
- **HTF Key Level Breakouts (15 min):** a second tab lists stocks whose 15-minute candle has closed
  through a higher-timeframe level. The levels are the previous day high/low, the previous week high/low,
  and daily swing highs/lows from the last 60 days.
- **Auto-scan:** every 15 minutes from 9:30 to 14:00 for intraday breakouts (BTST worked out in each scan
  from 11:00), then 14:30 and 15:00 (IST, Mon–Fri), 20 seconds after the candle closes. After 14:00 the
  day's trades are followed every 5 minutes. The header shows the time of the next scan.
  Use **Scan now** to rescan straight away.
- **Gold & Silver (MCX, positional):** a tab for long futures held 3–4 months. Every 30 minutes while MCX is
  open it reads about 2 years of daily candles of the near GOLD and SILVER futures and gives each metal a verdict:
  - **BUY**: uptrend (price and the 50-day average above the 200-day) and price is near the 50-day average, or a
    fresh breakout to a 60-day high from a tight base. **BUY ON DIP**: uptrend but stretched; a limit-buy zone is shown.
    **WAIT**: above the 200-day but the 50-day hasn't crossed it. **AVOID**: downtrend.
  - A score out of 100 from 8 checks: trend, slope of both averages, 20-week EMA, 3-month return, weekly RSI, stretch.
  - Entry, stop-loss (under the 50-day average or the 20-day low, 1.5–4 ATR away), targets at 2R and 3R, and a
    trailing rule (20-week EMA on weekly closes).
  - Risk and value per lot for GOLD, GOLDM, GOLDGUINEA, GOLDPETAL, SILVER, SILVERM and SILVERMIC; enter your capital
    and risk % to see how many lots fit.
  - The gold/silver ratio (which metal is cheaper), the USD/INR trend, and which expiry to buy with the date to roll
    it (7 days before expiry, ahead of MCX's delivery period).
- **Breakout alerts:** turn on **🔔 Breakout alerts** and allow notifications. Each new breakout then
  pops up on your screen with a beep, and its card flashes.


**Layout (simple, the default):** five tabs.
- **Intraday:** breakout picks.
- **Swing:** stock swing setups and Results breakouts.
- **Trades:** today's trades, swing trades and Took it.
- **Market:** mood, Outlook, broad market, sectors, FII/DII, options.
- **Stats:** your trades first, then performance and the daily backtests.

**Settings → Display → Show advanced tools** brings back Order Blocks, the raw 15-minute breakouts list,
Gold & Silver, Bank Nifty options, Expiry CAS, the scan funnel and extra market charts, and the backtest /
compare / journal tools. While they are hidden, the Bank Nifty and CAS alerts are muted, and the Gold & Silver
and CAS jobs don't use Dhan requests.
## Options Lab (moved)

The NIFTY / BANK NIFTY options lab is now its own app in `_options/` (see its README).

## Setup (Windows)
Unzip the folder and double-click **start.bat**. It does the rest:
1. If Python isn't installed, it installs it, which takes a few minutes the first time.
2. If your Dhan keys aren't saved yet, it opens Notepad. Type your Client ID after
   `DHAN_CLIENT_ID=` and paste your access token after `DHAN_ACCESS_TOKEN=`
   (web.dhan.co → My Profile → Access DhanHQ APIs). Save and close Notepad.
3. It starts the scanner and opens the dashboard in your browser. Keep the black window open
   while you use it.

The first real scan takes about a minute, because Dhan allows 5 data requests a second and
there are about 200 stocks.

**Notes**
- The dashboard uses Dhan's historical-candle (Data) API, which needs Dhan's **Data API**
  subscription. Without it, the dashboard shows Dhan's error.
- An access token generated on web.dhan.co lasts **24 hours**, but the scanner **renews it by
  itself** (Dhan's RenewToken) when less than 4 hours are left, so you paste it only once. If the
  scanner was off long enough for the token to expire, paste a new one in Settings.
- Your keys stay in `.env` on your computer. They are only sent to api.dhan.co. Don't share that
  file or upload it anywhere.

## News helpers used by the trading desk
`events.stock_news(name, symbol, n, days)` also tags a headline **deal** (block or bulk deal, stake, order win,
takeover, merger, buyback, QIP, rights issue, open offer…). `events.event_calendar(days=30)` gives every stock's
upcoming corporate events (results, dividend, bonus, split, fund raising…) from the same NSE event calendar request as
`results_calendar`. The trading desk's Screener shows both on each pick.

## Keeping the scans coming (watchdog)
The owner saw the scans stop for over an hour in market hours. Now:
- the scan loop never stops: an error in one round is logged (Settings → Health) and the next round goes on;
- a watchdog checks every minute in market hours: if the scanning thread has died it starts a new one; if no scan
  has finished for 25 minutes (and none is running) it starts one; if none has finished for 45 minutes it restarts
  the scanner (systemd brings it back in seconds; trades and settings are on disk);
- NSE's dummy F&O test stocks (011NSETEST …) are no longer scanned, so they don't show as "could not be fetched".
Test: `cd _scanner && python3 -m unittest discover tests`.

## One Dhan token with the trading desk
On the droplet, the trading desk (`_trade/`) hands the scanner its own Dhan token: whenever the scanner's differs
(checked every 5 minutes, and right after the desk renews it or gets a new one), through `POST /api/keys/shared`.
A token handed over this way is **not renewed by the scanner**: the desk renews it and hands over the new one, so the
two never renew the same token (which could cancel the other's copy). Settings → Health says "the trading desk's
token, renewed by the desk". A token pasted in Settings is used until the desk's next check puts its own back.

## Saved settings
Your Dhan Client ID, access token and phone PIN are saved in
`%APPDATA%\OrderBlockScanner\settings.json`, outside the app folder. Deleting the folder or unzipping a new
version doesn't lose them. To change them, click **Settings** on the dashboard (on the PC).

## Opening it on your iPhone
1. On the PC, click **Settings** → tick **Allow my phone to open the scanner** → choose a PIN → **Save phone settings**.
   The first time, Windows Firewall may ask about Python. Click **Allow**.
2. **At home:** with the iPhone on the same Wi-Fi, open Safari and go to the **Home Wi-Fi** address shown
   in Settings, for example `http://192.168.1.5:8000`. Enter the PIN.
3. **From anywhere (mobile data):** install the free **Tailscale** app on the PC and on the iPhone, and
   sign in to both with the same account. A `100.x.x.x` address appears in Settings. Use it in Safari.
   Tailscale is private: only your own devices can reach it.
4. In Safari tap **Share → Add to Home Screen** to get an OrderBlock app icon.
5. The PC has to be **on, awake and running the scanner**. To keep it running:
   - Double-click **autostart.bat** once, and the scanner starts by itself whenever you log in to Windows.
     Run it again to turn this off.
   - In Windows Settings → System → Power, set **Sleep** to **Never** when the PC is plugged in.

The phone can view everything and press Scan now. Keys and settings can only be changed on the PC.
After 5 wrong PINs, that device is locked out for 10 minutes.

## How a stock is scored
1. **Swing highs and lows** are found on 5-minute candles from the last 5 days.
2. **Order blocks:** when price closes above the last swing high, the lowest candle before the
   breakout becomes a **bullish order block**. When price closes below the last swing low, the
   highest candle before the breakdown becomes a **bearish order block**.
3. **Mitigation:** a zone is dropped once price closes through it.
4. **Score (0–100):** each live zone gets a score:
   - 30 points for the size of the move away from it, measured in ATR
   - 25 points for how close price is to the zone now
   - 15 points if price hasn't come back to test it yet
   - 15 points for volume during the move
   - 15 points for the day's % change in the same direction

   Each stock is listed on its stronger side.
5. **Levels:**
   - Support and resistance are the nearest swing points.
   - Liquidity is the next swing point beyond them, where stop-losses usually sit. If there isn't one, it is the previous day's low (for bullish) or high (for bearish).

## Opening Range Breakout (switched off)
The owner chose key-level breakouts only, so the ORB below is not used live or in Compare rules. `orb.py` is kept for reference.

### How it worked
This follows Zarattini, Barbon & Aziz, "A Profitable Day Trading Strategy For The U.S. Equity Market"
(2023–24), the best-documented published intraday setup, adapted to NSE (`orb.py`). The paper reports a
Sharpe ratio of 2.81 on US stocks, 2016–2023.
- **Opening range:** the first 5 minutes (9:15–9:20) or the first 15 minutes (9:15–9:30).
- **In play:** the opening range traded at least as much as usual. "Usual" is the average of the same
  minutes over the last 14 sessions. The most in play come first, up to the risk engine's open-trade limit.
- **Direction:** the colour of the opening range. Green → buy above its high; red → sell below its low;
  a doji → no trade.
- **Stop:** 10% of the 14-day daily ATR (the paper's rule), or the other side of the range.
- **Exit:** the stop or 3:15 PM. There is no target, so winners run all day (`exit_rule: "eod"` in Today's trades).
- **Live:** chosen on the 9:20 scan (5-min) or the 9:30 scan (15-min), and not after 10:00.

The four ORB variants sit in Compare rules next to the breakout variants.

## Compare rules
**Performance → Compare rule variants** runs about 10 small rule changes on the same ~3 months of history and
shows each one's trades, win rate, average R, profit factor and worst drawdown. Examples:
- only in NIFTY's direction
- breakout volume 2× or more
- skip 9:15-candle breakouts
- targets 2R/4R
- BTST buys only

The history is downloaded once a day and kept (`history.pkl` in the settings folder), so re-runs don't
download again.

**Earlier / Later:** the last third of the days is kept aside. A variant earns the ⭐ only if it is best on
the earlier days, still positive on the later days, and has enough trades. That guards against rules that
just happen to fit the past.

**₹ after costs:** every variant is also judged in ₹. Each trade is sized for your capital and risk
(risk engine), then costs are taken off: intraday 0.06% and BTST delivery 0.25% of the position (brokerage,
STT, exchange fees, GST, stamp duty, slippage). The ⭐ is judged in ₹ a day, because R alone flatters tight stops.

**Auto-pick:** you asked Claude to decide, so after each comparison the ⭐ variants are switched on
automatically, for intraday and BTST separately. A variant you pick with **Use** stays until you tap
**Let Claude pick**. If no BTST variant makes money after costs, BTST is marked paper only.

**Use** switches the live scanner (and later backtests) to that variant from the next scan. It is stored in
settings.json as `rules` / `rules_names`. "Current rules" goes back to the defaults.

## Scanner health
**Scanner health** (in the footer, or under More on the phone; also `GET /api/health`) checks:
- the server and the version it runs
- the Dhan token
- the last scan: when, how long it took, and whether one is overdue during market hours
- how many liquid stocks were analysed and which ones failed
- the setup in use and today's picks
- trade tracking
- the NIFTY GEX, crude/USD-INR, news and NSE results sources
- the risk engine
- the last rule comparison

It also lists the last problems the scanner logged. Each line is ✓ ok, ⚠ worth a look, or ✗ needs fixing.

## NIFTY gamma (GEX)
The Market panel shows NIFTY's dealer gamma exposure, read from the nearest-expiry option chain
(`gex.py`, refreshed every 5 minutes).

**Assumption:** dealers are long calls and short puts, so call gamma counts + and put gamma counts −.

**What it shows:**
- **Regime:**
  - Positive gamma: dealers dampen moves. Expect a range day, so be choosy and book profits sooner.
  - Negative gamma: dealers add to moves. Expect a trend day, where breakouts work better.
- **Gamma flip:** the NIFTY level where total dealer gamma changes sign. It is found by recomputing
  total gamma at NIFTY levels ±5% away, using each option's implied volatility.
- **Call wall / put wall:** the strikes above / below NIFTY with the most call / put gamma.
- **Chart:** a bar chart of net GEX by strike.

The regime is information only, not a filter yet. Past option chains aren't available, so it can't be
backtested. Instead, every intraday and BTST trade records the day's regime, and the Learning journal
groups trades by it. After a few weeks it shows whether "trend day" readings really do better.

## Risk engine
Set in Settings → Risk engine. The defaults are for a ₹1,50,000 account:
- **Risk a trade:** 1% of capital (₹1,500). Each pick shows its size: shares = risk ÷ distance to the stop.
  - Intraday position value is capped at 2× capital (intraday margin); BTST at 1×, because it is held overnight.
  - The option is sized in lots the same way. If 1 lot risks more than ₹1,500, the card says to trade the
    stock instead.
- **Daily loss limit:** 3% of capital (−3R). Once today's closed + open trades reach it, no new intraday
  trades are taken for the day.
- **At most 3 intraday trades open at a time, and at most 5 new intraday trades a day.**
- **At most 2 BTST/STBT trades a night:** the best 2 are taken, the rest are shown as backups.

Picks the risk engine blocks are listed ("Not taken"), but they don't go into Today's trades or Performance.
The bar above the Intraday list shows today's result, open trades, trades taken, and OK / FULL / STOPPED.
The backtest applies the same rules.

## Score breakdown
Each pick's score (out of 100) is shown in parts.
- **Intraday:**
  - Volume /25 (breakout candle vs usual for that time)
  - Candle /20 (close near the high, real body)
  - Structure /15 (fresh breakout, retest, also beyond last week's high/low)
  - Trend /25 (VWAP, Supertrend, sector, NIFTY)
  - RVOL+OI /15
- **BTST:**
  - Close /25
  - Volume /25
  - Breakout /20 (20-day high/low)
  - Trend /15
  - OI /15

## Learning journal
Performance → Learning journal groups the finished trades (backtest or live, whichever has more) by how each
trade looked when it was given. For intraday these are:
- breakout volume
- time of breakout
- buy/sell
- with/against NIFTY
- retest
- gap
- score
- sector

For BTST they are:
- side
- 20-day breakout
- the day's move
- volume
- score
- sector

For each group it compares win rate and average R. Clear differences (groups of 8+ trades, 0.3R+ apart) become
plain insights. A group that loses money becomes a suggestion. Suggestions are advice only: rules change when
you ask for it.

## Backtest
**Performance → Run backtest** replays the intraday and BTST rules over the last 60 sessions:
- **Data:** about 3 months of 5-minute candles for every liquid F&O stock, downloaded from Dhan in 30-day
  pieces (around 10 minutes; slower during market hours so the live scanner isn't held up).
- **Intraday:** for each day it rebuilds what each 15-minute scan (9:30–14:00) would have seen, using
  closed candles only. It runs the same `intraday.build()`, locks the picks like Today's trades, and
  follows them on that day's 5-minute candles: trigger, T1/T2, stop, momentum review, 3:15 close.
  - An entry only counts from the moment the pick was given.
  - If price had already jumped past the entry at that moment, the fill is at the next candle's open.
- **BTST:** picked at 3:00 PM with the same rules, bought at the 3:20 price, and followed into the next
  session (target, stop or 11:00).
- **Not replayed:** futures OI, news/events and option prices; today's liquid-stock list is used throughout.
- **Results:** in R, before brokerage and slippage, saved in `backtest.json` in the settings folder.
- **Sanity check:** on random-walk data the intraday rules come out near breakeven (as they should), so
  the replay isn't seeing the future.

## Starting the performance record afresh
`PERF_RESET` in `app.py` names the current record. When it changes, the next start moves every
recorded trade (`trades-*.json`, `btst.json`) to `old-trades/<name>/` in the settings folder. Performance
and Today's trades then start from zero. The files are kept there, not deleted, in case they are ever wanted.
The last reset was on 28 Oct 2026, when intraday switched to PDH/PDL breakouts.

## How intraday picks are chosen
Intraday is one setup only: a **15-minute breakout of a key level on volume**. The key levels are
yesterday's high/low (PDH/PDL), last week's high/low (PWH/PWL) and daily swing highs/lows from the last 60 days.
A level counts only if today crossed it, meaning price was on the other side of it at yesterday's close.
Order blocks have their own tab and are not mixed in. Scans run every 15 minutes from 9:30 to 14:00,
20 seconds after each candle closes, over every liquid F&O stock.
1. **Broke a key level:** a 15-minute candle closed above a key level (or below one). If a later candle
   closes back through the level, that breakout has failed. A fresh break after that counts again.
2. **Volume 1.5×+:** the breakout candle traded at least 1.5× the usual volume for that time of day
   (the average of the same 15 minutes on the previous sessions).
3. **Strong candle:** it closed in the top 40% of its range (bottom 40% for a sell) with a real body.
   A gap open beyond the level also counts.
4. **Holding:** no 15-minute close back through the level since, and price is no more than 1R past the
   entry. If it ran further, it waits on the Watchlist for a retest.
5. **Trend agrees:** price is on the right side of VWAP, and the 15-minute Supertrend agrees.
6. **Intraday picks:** the best 6, ranked by:
   - breakout volume (counts the most)
   - candle strength and how fresh the breakout is
   - a retest of the level that held
   - also clearing last week's high/low
   - relative volume for the day
   - sector and NIFTY direction
   - futures OI (build-up adds, the opposite subtracts)
- **Entry:** above the breakout candle's high (below its low for a sell). After a retest, entry is on the
  retest candle.
- **Stop-loss:** just beyond the broken level, which should now act as support (resistance). It is never
  tighter than 0.6 or wider than 2 ATR of the 15-minute candles.
- **Targets:** the next higher-timeframe level (last week's high, swing highs), or 1.5R and 3R.
- **Today's breakouts list:** every pick is locked in once (each stock once, newest first) and followed until 3:15:
  - waiting for trigger, then triggered
  - T1 (half booked, stop to cost), then T2
  - SL, or exited when momentum fades
- **Watchlist:** stocks within 0.5% of yesterday's high/low on good volume, and breakouts that are extended
  or not yet backed by VWAP/Supertrend.

## Market Pulse (the Pulse tab)
`pulse.py`: the whole market's mood before a trade. It updates every 10 minutes in market hours and hourly otherwise.

**Sources (each optional):**
- **NSE allIndices:** every index today: Nifty 50 / Next 50 / 500, Midcap 150/100, Smallcap 250/100,
  Microcap 250, and 20 sector indices, with advances/declines, 30-day change and P/E.
- **Dhan daily candles of those indices:** trend against the 20/50/200-day averages, 1-week, 1-month and
  3-month change, and distance from the 52-week high.
- **NSE FII/DII cash:** provisional, after the close. It is kept day by day in `pulse.json`.
- **NSE participant-wise open interest:** FII long % in index futures, and net index calls and puts, for the
  last 10 sessions.
- **The NIFTY option chain:** PCR, call/put walls, max pain.
- **India VIX.**
- **Mid-cap breadth:** % above the 50-day average, and new 52-week highs/lows.

**Mood (−100 to +100):**
- Trend 20 · breadth 20 · FII cash 15 · FII index futures 15 · PCR 10 · VIX 10 · risk appetite (small caps
  vs NIFTY) 10.
- The label and advice go from Risk-on to Risk-off.
- Sectors are shown as heat tiles with rotation (Leading / Weakening / Improving / Lagging).
- Every trade records the mood when it was given, and the Learning journal groups results by it.

## Outlook: tomorrow and next week (Pulse tab)
`outlook.py`. These are odds, not certainties.

**How it works:**
- It finds the 60 most similar past days of NIFTY. Similarity is measured on: the day's move in ATRs, where it
  closed in its range, the range width, the 5-day move, the trend against the 20/50-day averages, and the streak.
- It counts what happened the next day:
  - direction: up / down / flat (less than 0.3%)
  - type: trend continuation / reversal / sideways
  - opening: gap up / gap down / flat (0.25%)
  - typical move
- Small, shown nudges come from the mood, FII cash, FII futures long % and VIX.
- The same is done on weekly bars (the 30 most similar weeks) for next week, with that week's events and expiries.

**Honesty checks:**
- A walk-forward test on the last 250 days (80 weeks) is shown against "always guess the most common answer".
- Every live forecast is saved in `pulse.json` and graded the next day; the track record is shown.
- Gaps depend mostly on overnight global markets, which the scanner can't read, so the opening odds are the
  weakest part.

## Results breakouts (mid caps) — Swing tab
`earnings.py`. It catches mid-cap stocks that broke their 52-week high after their quarterly results. Two
well-documented effects point the same way:
- **post-earnings drift:** prices keep moving after a strong result (Bernard & Thomas)
- **the 52-week-high effect** (George & Hwang)

Both are stronger in mid caps.

**Universe and data:**
- **Universe:** Nifty Midcap 150, downloaded weekly from Nifty Indices / NSE. If that fails, the F&O stocks
  are used and the panel says so.
- **Results dates:** NSE's corporate event calendar for the last 40 days. If NSE can't be reached, a
  big-volume day (2.5× the 50-day average, a 3%+ move) stands in, and the pick says so.

**Rules (long only, delivery):**
1. Results in the last 15 sessions.
2. A close above the previous 52-week high on or after the results day, in the last 10 sessions.
3. Still above the old high, and within 8% of the high since.
4. Above a rising 50-day EMA.
5. More than 3 ATR above the 20-day EMA, or a stop more than 8% away, goes on the watchlist.

**Plan:**
- Buy above the 3-day high, within 5 sessions.
- Stop under the 5-day low.
- T1 at 2R: book half and move the stop to cost.
- T2 at 4R.
- Out after 25 sessions.

**Score (out of 100):** fresh breakout 20, results reaction 20, volume 20, trend + strength vs NIFTY 20,
tightness 20.

**Backtest (once a day):**
- Rule variants replayed on about 3 years of daily data for the whole list:
  - current rules
  - not stretched (2 ATR)
  - strong results (+4% day)
  - volume 2x+
  - targets 3R / 6R
  - strong results + volume
- Each trade is followed exactly like a live one.
- Results are in R after 0.25% delivery costs.
- Past results dates come from NSE's event calendar, fetched in 90-day pieces; a big-volume day stands in where
  NSE has none.
- The ⭐ variant (best total, both halves of the history positive, 20+ trades) is used live.
- Caveat: today's index list is used for the whole history, so stocks that left it are missing.

**Running and tracking:**
- Scanned at start and every market day at 16:05 on daily candles.
- The day's list is locked into `results.json`, at most 3 open (Settings).
- Phone alerts: kind "Results breakouts".

## Bank Nifty options (monthly expiry) — top of the Swing tab
`bnf.py`. Bank Nifty has one expiry a month, so a swing trade can use an option with 3+ weeks to go.
Option buyers lose to time decay and to paying too much for volatility, and win on quick moves. So the setup
only buys when a move is likely soon and options are not expensive:

1. **Direction (daily):**
   - the trend is up: HH/HL or a fresh BOS/CHoCH
   - the 20-day EMA is above the 50-day EMA, and price is above the 50-day EMA

   Mirror image for puts.
2. **Trigger, one of two:**
   - **FVG pullback:** back into a FVG / IFVG / BPR / gap, with a hammer, engulfing or strong-close candle
   - **Squeeze:** an inside day or NR7, with the Bollinger bands at their tightest 25% of the last 120 days
3. **Volatility:**
   - India VIX must be 22 or lower
   - extra points when VIX is low for its last 4 months, and when the ATM IV isn't above Bank Nifty's 20-day HV
4. **Option chain:**
   - PCR and today's OI change (who is writing)
   - the call wall (most call OI above) must be more than 1R away; T1 moves to just before it when it is closer
   - put wall for puts; max pain is shown
5. **Futures OI over 5 sessions:** short build-up rules calls out (long build-up rules puts out).
6. **Big banks:** HDFC Bank and ICICI Bank (counted 3×), SBI, Kotak and Axis. At least 40% of that weight
   must be on the trade's side of the 20-day EMA.

**The option:**
- the monthly expiry with more than 15 days left (else next month's)
- the strike with delta nearest 0.6 (ATM or one ITM)

**Plan:**
- Bank Nifty levels: entry above the trigger day's high within 2 sessions, then stop, T1 (book half, stop to cost) and T2.
- Exit after 6 sessions.
- No trade if the stop would cost more than 40% of the premium.
- The card also shows time decay a day, the risk of one lot as % of capital, and a debit-spread alternative.

**Tracking and backtest:**
- The 3 PM pick is locked into `bnf.json`.
- Once a day the rule variants are backtested on ~2 years of Bank Nifty and VIX daily data. Option R is
  estimated from index R minus time decay and costs.
- The ⭐ variant (best total, both halves positive, 10+ trades) is used live. Without one, the card says "paper first".

## Expiry CAS (closing-auction trade, Pulse tab)
`cas.py`. On a NIFTY or SENSEX expiry day, between 3:08 and 3:42 PM, the scanner connects to Dhan's
**CAS Live Feed** (WebSocket, request code 23; needs the Data API plan). It reads the **indicative index
close** packet, and reads the expiring option chain every ~3 seconds.

**What it shows:** every strike's settlement value at that close (call: close − strike; put: strike − close;
never below 0), against its bid and ask.
- **BUY:** cheaper than its settlement value.
- **SELL:** priced above it, for example an OTM option still bid that settles at 0. Sell what you hold.
- The edge is after STT (0.125% of the settlement value on exercise, 0.1% on a sale), exchange charges and
  brokerage.
- Until the auction ends, a safety band (the larger of 0.04% and the last minute's range) is applied, and lots
  are limited by your risk per trade.
- Once the close stops moving after 3:35 it is treated as final.
- Phone alerts (kind "Expiry CAS") go out for edges of ₹300 or more a lot, plus one alert when the auction close
  is in.
- No orders are placed.

**Implementation:** SENSEX (BSE) expiry, lot size and index id come from the scrip master's BSE rows. The
WebSocket client uses only the standard library.

**Past expiries (`bhav.py`):** once a day after 5 PM, the scanner reads the NSE F&O bhavcopy (UDiFF,
`nsearchives.nseindia.com/content/fo/...`) and BSE's (`bseindia.com/download/Bhavcopy/Derivative/...`) for every
NIFTY (Tuesday) and SENSEX (Thursday) expiry since the auction began on 3 Aug 2026. A holiday moves the expiry
to the day before.
- For each expiry it compares every expiring option's **last traded price** with its **final settlement price**,
  after charges, and shows the best trade and the top 3.
- This is an upper bound on what the CAS trade offered: the last trade may have been a small lot.
- Each file is read once (`bhav_cas.json`).
- An exchange whose files can't be downloaded is skipped after 6 failures, and the panel says so.

**From 7 Dec 2026:** under SEBI's revised CAS rules, expiring contracts stop at 3:30 PM and settle on the
last-30-minute average. The auction no longer sets the settlement price, so the screen switches off after
6 Dec 2026.

## Discipline guard (your real trades)
`discipline.py`. **TOOK IT?** (or **✓ Took option / ✓ Took stock** on an alert) records what you actually
traded: the option or the stock, your entry, **your stop**, the quantity, and whether the stop order is placed
in Dhan. The dialog shows what the trade risks against your rule (1% of capital) and the maximum lots.

Every 2 minutes in market hours the guard reads the live price of what you hold (the option from Dhan's option
chain, or the stock) and sends:
- **⚠ Place your stop-loss:** 2 minutes after marking a trade without an SL order.
- **🔴 EXIT NOW:** when your stop is hit (the option's own price, or the stock plan stopping out). It repeats
  every 5 minutes with the growing cost until you tap **✓ I exited**.
- **⏱ 2:30 PM / 3:10 PM:** intraday trades that aren't working, and square-off.

**Circuit breakers on your real results:**
- 2 losing trades or −3% in a day: **done for the day.** New-trade alerts stop; your open trades are still
  watched.
- −6% in a week: **half size** (risk per trade halved).
- −10% in a month: **paper only.**

**Stats → Your trades** shows the **hope tax** (how much more than planned the losers cost because they were
held past the stop) and how often a stop order was placed. The scanner never places or blocks orders itself.

## Problem alerts
Every 5 minutes a watchdog checks for problems. When alerts are on, each problem sends one urgent notification,
and a "back to normal" one when it is fixed. It checks for:
- an expired Dhan token, or one about to expire that couldn't be renewed
- a failing scan
- no finished scan for 30 minutes between 9:50 and 3:30 on market days

## Took it: your real results
Every trade row (Today's trades, Swing trades, Bank Nifty trades) has a **TOOK IT?** button. Enter your entry
price, your exit price (leave it empty while open) and the quantity. For Bank Nifty, enter the option prices.

Stats → **Your trades** shows:
- your result in R (against the planned risk) and in ₹
- the scanner's result on the same trades
- what the triggered trades you skipped made on paper

## Live option prices (Bank Nifty)
For open Bank Nifty trades, every 5 minutes the option's real price is read from Dhan's option chain. The scanner
records the option price at the entry, at T1 and at the exit (within the 5-minute check), and shows the
option's ₹ a lot and R next to the trade.

## Bank Nifty entry timing
No entry before the 9:30 candle closes: today's candle for the trade starts at 9:30. If Bank Nifty opens more
than half the stop distance past the entry, the trade is skipped and an alert says so. The backtest applies the
gap rule too.

## Minimum intraday score
Settings → Intraday → **Minimum score for intraday picks** (a slider, 0–90; 0 = all). Breakouts scoring below
it are not shown, not tracked in Performance and not alerted. The Intraday tab lists the ones left out.
It applies from the next scan; picks already given today stay.

## Phone alerts (intraday, swing, Bank Nifty options)
`notify.py` sends alerts for intraday picks, swing stock picks and Bank Nifty option trades. Each kind can be
switched on or off in Settings. For Bank Nifty, it sends alerts at these points:
- the 3 PM Bank Nifty setup, with the option, its levels and the risk of a lot
- the entry triggering (urgent)
- T1, T2 or the stop (urgent)
- the time exit, or "not triggered"

Each stage is sent once.

**Retest alert.** For intraday, swing, Bank Nifty and
results trades, `retest.py` watches the entry level L (R = entry to stop). For a buy (a sell is the mirror image):
1. **Break:** a candle closes above L. A wick through it doesn't count.
2. **Retest:** a later candle comes back to L (its low within 0.2 R, at least 0.1% of the price, above L).
3. **Hold:** a green candle closes back above L and within 0.6 R of it.

Then one **✅ Retest done · Buy now near X** alert goes out, with the Took buttons. After that you get that trade's
T1, stop and exit alerts. This alert is sent on top of the pick and trigger alerts (since 19 Dec 2026; the owner
missed INDIGO, which triggered without a retest). **Only after a proper retest** (Settings → Phone alerts, off by
default) turns the pick and trigger alerts off, so only the retest alert is sent; with that switch on, a trade gets
no alerts at all if any of these happen first:
- it runs to T1 without a retest
- a candle closes back below L by more than the band
- it touches the stop
- time runs out: 14:45 for intraday; 5 sessions for swing, 4 for Bank Nifty, 8 for results
- the hold was found more than 15 minutes late (intraday) or on an earlier day (daily)

Which candles it uses:
- Intraday: the 5-minute candles.
- Swing, Bank Nifty and results: daily closes. Today's candle counts from 15:20, so a swing or Bank Nifty retest alert can come
  at 15:20–15:30. Results trades are checked after 16:05, so their alert says to buy at the next open, only if it
  opens above L.

Trades you marked as taken, and trades given before this rule existed, keep all their alerts. A tag on each trade row shows
where its retest stands. **✓ Took it** on a retest alert marks the stock at the retest price. The books' own results
(R, win rate) still use the original entry.

**Intraday:**
- the new pick, with its size
- entry, T1, target, stop
- "momentum slowing" (target cut to T1) and momentum exits
- the 3:15 square-off
- "cancelled" when the stop breaks before the entry

**Swing (stocks):**
- the 3 PM pick, with its zone and size
- entry, T1, T2, stop, the 10-session time exit, or not triggered

Every alert is sent at normal priority, so it has no priority arrows. Each one shows:
- **a price bar** `SL ▕──┃──●───◆────▏ T2`: ┃ is the entry, ◆ is T1 and ● is the price now
- **buttons:**
  - **✓ Took it** marks the trade as yours at the planned price and size, so you can correct it later with TOOK
    in Meridian. The button is signed, so it works without signing in, and only for that trade.
  - **TradingView** opens the chart.
  - **Open Meridian** opens the scanner.

**Recommended: ntfy** (free push notifications, no account):
1. Install the ntfy app.
2. Tap **+** and subscribe to the topic shown in Settings → Phone alerts. The scanner makes a long random topic
   name; anyone who knows it can read the alerts, so keep it private.
3. Save, then use **Send test message** to check.

**Second choice: WhatsApp via CallMeBot.** It is free but often slow to answer.

The topic, number and key are kept only in the settings file on the server. Open trades are checked every
5 minutes, so an alert arrives within about 5 minutes of a level being hit.

## How Swing trades are chosen (replaced BTST)
Swing setups come from the daily chart (`swing.py`) and are held for up to 10 sessions. They are worked out in
every scan from 11:00 on today's forming daily candle, and the 3:00 PM list is locked in. Shown for a buy; a
sell is the mirror image, traded through futures or a put.

1. **Trend (price action):**
   - daily structure is up (higher highs and higher lows), or a fresh bullish break of structure (BOS) or
     change of character (CHoCH)
   - the close is above the 50-day EMA
2. **An imbalance zone to buy from.** These Fair Value Gap types count, each from the last 60 sessions:
   - **FVG:** candle 1's high below candle 3's low. Fresh (untouched) or partly filled.
   - **Inverse FVG (IFVG):** a bearish FVG that price closed through. It flips to support.
   - **BPR (balanced price range):** where a bullish and a bearish FVG overlap.
   - **Gap:** a true gap between two days (today's low above yesterday's high), until it is filled.

   Price must have come back into the zone today or yesterday and closed beyond its middle (the CE, 50%).
   A zone in the "discount" half of the latest swing range scores higher (the "premium" half for sells).
3. **Price-action trigger at the zone:** a hammer / pin bar, a bullish engulfing, or a strong close.
4. **Futures OI over 5 sessions:**
   - long build-up scores best, and short covering is fine
   - short build-up against the trade rules it out
5. **Participation:** the trigger day's volume against its 20-day average, and strength against NIFTY over 20 days.

**The plan:**
- **Entry:** buy above the trigger day's high, valid for 3 sessions.
- **Stop:** below the zone and the trigger low.
- **T1:** the nearest swing high or opposing zone, at least 1.5R away; otherwise 2R.
- **T2:** the next one, or 3.5R.
- **Managing the trade:**
  - after T1, half is booked and the stop moves to cost
  - anything still open after 10 sessions is closed

**Score (out of 100):** structure 25, FVG zone 25, price action 20, OI 15, volume + relative strength 15.

**Limits:**
- Stocks with results inside the holding window are left out.
- The risk engine keeps at most 3 swing trades open, each sized at 1% risk and at most 1× capital (delivery).

**In the backtest:**
- Swing is replayed at 3:20 PM each day and followed on daily candles.
- Futures OI history isn't available there, so it is scored as "no data".
- Costs are delivery costs: 0.25% of the position.

**Compare rules variants:**
- longs only
- fresh zones only
- needs a BOS/CHoCH
- trigger-day volume 1.2× or more
- discount zones only
- targets 2R/4R
- score 65 or more

## How an HTF key level breakout is found
1. **Key levels** come from daily candles:
   - PDH/PDL: previous day high and low
   - PWH/PWL: previous week high and low
   - Daily swing highs and lows from the last 60 days

   Levels within 0.2% of each other are merged and count as a stronger level.
2. **Breakout:** in today's session, a **closed** 15-minute candle closes above a level when the candle
   before it closed below. A breakdown is the same in reverse. To count, the candle must also:
   - close in its top 40% (bottom 40% for a breakdown)
   - trade at least 1.2× the average volume of the last 20 candles
3. **Status:**
   - **New:** it happened on the candle that just closed.
   - **Holding:** price is still on the right side of the level.
   - **Retest:** price came back to the level and held.

   If a later candle closes back through the level, the breakout counts as failed and is removed.
4. **Score (0–100):**
   - 30 points for volume
   - 20 points for the size of the candle's body
   - 20 points for the level's importance (weekly > daily > swing, plus a bonus for merged levels)
   - 15 points for how recent it is
   - 15 points for how far price has run from the level (less is better)
   - +5 points for a retest
5. **Stop** is the far end of the breakout candle. **Target** is the next key level.

The 15-minute candles are built from the same 5-minute data, so the only extra Dhan calls are the daily
candles. Those are fetched once a day per stock, which makes the first scan of the day take about twice as long.

This is a tool for finding charts to look at. It is not trading advice.

### Stop on a 5-minute close (11 Dec 2026)

Intraday picks (`trades.py`, also used by the backtest) are stopped only when a 5-minute candle closes past the
stop, and out at that close; a touch that closes back no longer counts. Before the entry, likewise, only a close
past the stop cancels a pick. Results from before this date were worked out with touches.

## Intraday scan on futures (18 Dec 2026)

Owner: "use index futures and stock futures instead of equity and index itself".

- Each F&O stock's intraday candles (order blocks, 15-minute breakouts, ORB opening volumes), its daily levels
  (PDH/PDL, key levels, relative volume) and the prices of intraday trades come from its current-month futures
  (`FUTURES`). NIFTY and BANK NIFTY 5-minute candles (market trend) come from their futures (`NIFTY_FUT`, `BNF_FUT`).
- Intraday option plans: `option_plan(..., on_fut=True)` measures from the futures' price and picks strikes at the
  entry less the futures' premium over the stock.
- Still on the stock / index, because one futures contract only trades ~3 months and these need more history:
  the liquidity filter (the stock's own volume), the swing (BTST) list (the stock's daily candles; today's candle is
  built from the futures moved down by the premium, `swing_day`), the backtest, results and the Bank Nifty daily
  strategy. India VIX stays the index.

## Swing list on futures (19 Dec 2026)

Owner: "use futures for the swing list too".

- The swing (BTST) list works out its zones and levels on the futures contract it would hold: the soonest contract
  with more than 15 days to expiry (`SWING_ROLL_DAYS`; a swing trade runs up to 10 sessions), so in the last two
  weeks before expiry it's next month's. Its daily chart is that contract's own sessions, continued back with the
  stock's moved up by the premium on their first common day (`stitch`), as swing needs 60+ sessions. Today's candle
  comes from the nearest futures' 5-minute candles (moved by the gap when the swing contract is next month's).
- Each pick (and its trade in the book) carries `fut_id` / `fut_exp`; it's followed on that contract. Swing trades
  picked before this change are still followed on the stock (`cash_day`). The option plan uses the futures' price.
- The NIFTY strength check uses NIFTY futures the same way. The Bank Nifty daily strategy keeps the BANK NIFTY
  index's own 5-minute candles (`BANKNIFTY_IDX`): its long history is the index.
- `retest.py` (entry retest alerts) is now `entryretest.py`: the trading desk loads modules from this folder and has
  its own `retest.py`, and the two clashed (desk Index, HTF-KLB and News showed "module 'retest' has no attribute ...").

## Restarts and the "Scanner problem" alarm (18 Dec 2026)

Owner's phone, 18 Dec: "🚨 Scanner problem · No scan has finished today during market hours" at 11:19 and 12:08,
each time followed by "back to normal".

- **What was happening.** Every update restarts the scanner. With futures, its first scan has to fetch 400+ daily
  candle sets again, which took about 15 minutes. The alarm checked 5 minutes after the start, saw no scan yet and
  went off.
- **Fixes:**
  - **The alarm waits 30 minutes from the start** when there's been no scan yet. The text then gives the start time.
  - **Today's daily candles are kept on disk** (`daily-cache.pkl` in the data folder, today's only). A restart reuses
    them, so its first scan is about as fast as any other.
  - **The scan watchdog runs again.** It restarts the scanning thread, or the scanner if scans stop for 45 minutes.
    A second function with the same name had replaced it, so it never ran, and the alert watchdog ran twice.
  - **Every start is noted in `runs.json`** with how the run before it ended:
    - `stopped`: an update or `systemctl restart`, through SIGTERM
    - `watchdog`
    - nothing: it crashed or was killed, often the droplet running out of memory
  - **Scanner health** lists today's restarts.
  - **An alert goes out** when, in market hours, the scanner comes back after a crash.

## Holidays (25 Dec 2026)

Owner, Christmas morning: "Today market is closed how u are giving trades". The scanner only knew weekends. On a
holiday it scanned at the usual times, took the last session's (24 Dec) candles for today's and locked picks. The
Trading Desk then relayed them as "Meridian pick" alerts.

- `NSE_HOLIDAYS` lists fixed-date holidays (25 Dec 2026; 26 Jan, Good Friday 26 Mar and 14 Apr 2027). Festival dates
  move each year, so they aren't guessed. Instead, `traded_today()` asks Dhan for NIFTY's 5-minute candles from 9:25:
  - no candle from today means the market is closed
  - until 10:00 it checks again every 10 minutes, in case Dhan's first candles are late
  - if Dhan doesn't answer, the day counts as open
- `market_open()` is false on such a day: no scheduled scans, no swing or Bank Nifty lock-in and no trade tracking.
  A scan that still runs (at start, or Scan now) locks no intraday picks, so the Desk gets nothing to relay.
