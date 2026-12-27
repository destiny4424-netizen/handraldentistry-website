# Handral Trading Desk

(Called Meridian Trade until 22 Nov 2026. On the droplet it is still installed under that name: the
`meridian-trade` service, `/var/lib/meridian-trade`, `/etc/meridian-trade`, so nothing needs reinstalling.)

A personal trading app on your own Dhan account. It runs on the droplet and you open it on your iPhone or PC.
It places **real orders**. It needs nothing but Python 3: no packages, no build step.

## What it does
- **Watchlists:** as many lists as you like, with live prices. Indices are shown with their exchange.
- **Search everything Dhan lists:**
  - NSE and BSE stocks, and indices
  - Stock and index futures and options, MCX and currency
  - Examples: `sbin`, `reliance fut`, `nifty 26000 ce`, `banknifty 58000 pe`
- **Instrument page:** price and change, open, high, low and previous close, volume, OI, circuit limits,
  5-level market depth, and candles (1, 5, 15 and 60 minutes, or daily).
- **Option chain** for every index and stock with options:
  - expiries, spot, PCR and lot size
  - OI and change in OI, IV and delta, LTP with % change
  - ITM strikes are shaded and the ATM strike is marked. Tap a price to trade it.
  - The option prices shown come from the live price feed (every 1–2 seconds), so they move like the watchlist;
    Dhan's option chain (1 request every 3 seconds) still gives the strikes, spot and ATM, every 5 seconds
- **Order ticket:**
  - Buy or sell, as Limit or Market
  - Intraday, Delivery (CNC), MTF, or Carry forward (NRML) for F&O
  - Quantity in lots
  - IOC, after-market orders, and slicing for very large quantities
  - **Stop-loss, target and trailing jump, all optional.** Fill in a stop-loss or a target and the order goes as a
    Dhan Super Order with those legs; leave them empty and it's a plain order
- **Confirm screen before every order:**
  - quantity, price, order value
  - margin needed and money available (Dhan's margin calculator)
  - estimated charges, today's P&L so far
  - for a super order, the money at risk to the stop and the profit and R at the target
- **Orders:** open, executed and all. You can modify or cancel open orders, change a super order's target and
  stop legs, and see Dhan's reason for each rejection.
- **Positions:**
  - live P&L, with Exit (opens a closing ticket), Add and Convert (intraday ↔ delivery/NRML)
  - each open position has a big box with its LTP and P&L in large type, green or red, updated with every price tick, and how far price has moved for or against you (on a laptop it sits on the right of the card; on a phone, under the name)
  - **Exit all** closes every position at market and cancels open orders; you type `EXIT ALL` to confirm
- **Stocks you trade join the watchlist by themselves**, at the top: a stock you buy or sell, or the stock under a
  stock future / option you trade, from this app (within seconds) or Dhan's own app (read from Dhan's trade book
  every 2 minutes in market hours). Index, commodity and currency trades aren't added. A stock you take off the
  list isn't put back the same day. The list holds 100 stocks; past that the bottom ones drop off.
- **Menu:** Watchlist, Quick, Positions, Orders, Screener, Account. **Insights** and the **Auto-trader** open from the
  two buttons at the top of Account ("← Account" goes back).
- **Account:** funds, holdings with P&L, Dhan login, the static IP to set on Dhan, and the order log.

## Screener (the Meridian scanner's picks)
The **Screener** tab shows the picks of the Meridian scanner (`_scanner/`, the orderblock-scanner service on the
same droplet), compactly:
- **Intraday:** today's picks, locked in when each first appears, with **entry, stop-loss and exit** (target 1 /
  target 2) and where each stands (waiting, triggered, T1 hit, SL hit, or the result in R).
- **Swing:** today's swing setups (from 11:00; final list at 3 PM) and the swing trades still running.
- **Performance & backtest:** this month's live results next to the scanner's latest backtest (trades, win rate,
  average and total R, profit factor, max drawdown). **Run backtest** starts a new one on the scanner.
- **When the scanner stops scanning:** if its last scan failed, it's still scanning, or (in market hours) it hasn't
  scanned for 25 minutes, a box at the top shows the scanner's own message and the problems from its health report
  (Dhan token, last scan, stocks that couldn't be fetched), with **Scan now**. Picks from an earlier day are labelled.
- **★ Best (Screener, opens first; `best.py`, `GET /api/best`):** one short list of the best intraday and swing
  trades from every scan (Meridian's intraday and swing picks, HTF-KLB signals, Retest ✓ confirmations), with every
  check applied behind the scenes and only the plain result on screen (owner: "just stock name, live price, entry,
  stop-loss and targets both in equity and stock option", large type, no news or events shown). Each card: stock,
  BUY/SELL, live price; Stock entry / SL / T1 / T2; the option (Meridian's plan, else a near-the-money call/put
  priced from the live chain) with its entry / SL / T1 / T2, lot and live price; Buy/Sell stock and Buy option
  buttons that open the ticket with SL and target filled. Dropped: F&O ban (NSE's daily list), results inside the
  trade, scans disagreeing on the side, price through the stop or 0.6R past the entry, fewer than 2 of 3 timeframes
  (daily, 1 h, 15 m) agreeing, an odds check (2,000 replays) averaging a loss. Scored: scans agreeing, all
  timeframes agreeing, sector with/against, leading its sector, CPR side and width, gap holding or against, news
  tone, event flags, against NIFTY, a losing HTF-KLB score band, the odds result, an option wall before T1. Shown:
  score 60+, at most 8 intraday (9:15–15:15 only) and 6 swing, refreshed every minute in market hours. News and
  event lines are gone from all Screener lists and the stock check (still weighed in Best).
- **Odds check (order ticket, `odds.py`, `GET /api/odds`):** before a trade, the rest of the session replayed 10,000
  times from the stock's own 15-minute candles of the last ~20 sessions: each remaining candle drawn at random from
  the same time of day (±1 slot; the 09:15 gap candle never mixed), scaled to today's swings (0.5×–2×), checked
  against the stop and the target (a candle touching both counts as the stop; neither by 15:15 = squared off). Shows
  target first / stop first / neither, the win rate the R:R needs to pay, the average R, the usual time to target and
  60 of the paths. Opens by itself for screener plans; any ticket with an SL and target has the 🎲 button. After the
  close it replays the next session. A simulation, not a prediction. (Idea from a "Time Machine" in an Instagram
  reel; that repo has no such tool, so this is our own.)
- **Sector rotation (Screener, top of HTF-KLB and Retest ✓):** each sector's average move from yesterday's close (its
  F&O stocks, at least 2), strongest and weakest three, and the best setup in each: a BUY in the 3 strongest, a SELL
  in the 3 weakest (a confirmed retest first, then an HTF-KLB score of 50+, then a retest in progress). New score check
  "Sector" (10 points): the stock's sector moving the trade's way by 0.3% or more, as of that candle (so the track
  record has no look-ahead); VWAP now 7, before 2 PM 3. Retest rows say "sector ✓" or "against", and with-sector ones
  list first.
- **Retest ✓ (Screener):** breakouts of key levels and golden / death crosses, counted only once a retest held
  (`retest.py`; owner: "most of them go above the level for a minute and come back"). On closed 15-minute candles of
  every good-volume F&O stock: (1) a candle **closes** through the level (a wick doesn't count); (2) within 8 candles
  price comes back to it (within 0.15 × ATR) and no candle closes back through it; (3) a candle closes beyond that
  retest candle's high (low). Then: ✅ **confirmed**, a phone alert (once a stock a day), entry = that close, stop just
  past the retest (0.1 × ATR), target = the next level if 1.5–3R away, else 2R. A close back through the level (more
  than 0.15 × ATR) is a ❌ **fake-out**; no retest within 2 hours is "ran away" (not chased). After a fake-out, a later
  clean break counts again. Levels: yesterday's / last week's high and low and the daily swing highs / lows (the
  scanner's `breakout.htf_levels`, on daily candles built from the 15-minute ones). Golden cross: the 15-minute 50 EMA
  crossing the 200 EMA after being clearly the other side (0.25 × ATR within 25 candles; tangled averages in a flat
  stock don't count), confirmed the same way with the 50 EMA as the level that must hold. The 15-minute candles are
  now read for 20 days (for the 200 EMA): same number of Dhan requests. Tests: `tests/test_retest.py`.
- **News, deals and upcoming events** on every pick (Intraday, Swing, HTF-KLB), the stock check and every stock's
  chart sheet ("News & events"), with the scanner's own helpers (`news.py` → `_scanner/events.py`): headlines from
  Google News for the last 7 days, tagged good / bad / results / **deal** (block or bulk deal, stake, order win,
  takeover, merger, buyback, QIP, rights issue, open offer…), and the company's upcoming corporate events in the next
  30 days from NSE's event calendar (results, dividend, bonus, split, fund raising…). A list row shows the next
  event, the scanner's warning flags (results soon, RBI day, crude / rupee) and the top headline (a deal first).
  Cached 30 minutes a stock; a source that can't be reached just leaves it empty. `--demo` shows a "(demo)" sample.
- **Options on Intraday and Swing picks:** tap a pick for its chart (15m intraday, Day swing) with the option chain
  and news; **Trade stock** opens the stock ticket as before; the scanner's **option plan** (strike, CE/PE, entry,
  SL, T1, lot) is shown on the pick, and **Buy <option>** opens that contract's ticket with its SL and T1 filled in.
- **Check a stock:** type any NSE stock at the top and press **Check**. It runs the scanner's own rules
  (`_scanner/intraday.py`, `_scanner/swing.py`) on that stock right away, with the desk's Dhan connection:
  - **Intraday:** if a key level broke today, the scanner's entry, stop-loss and targets, and which of its 5 checks
    pass (all 5 = a scanner pick). If none broke, the nearest level above and below with entry (the level), stop
    (0.6 × the 15-minute ATR) and targets (next levels, or 1.5R / 3R). Before 9:15 it plans today from yesterday.
  - **Swing:** the scanner's daily-chart setup if there is one today.
  - **Trade** opens the ticket with that side, stop-loss and target 1 filled in. Answers are kept for 30 seconds.
- Tap a pick to open the ticket with its side, stop-loss and target 1 filled in. The price stays at the LTP: the
  entry is a trigger ("buy above"), so check that price has crossed it before sending.

**One Dhan token:** the scanner uses this app's Dhan token. The desk renews it as before and hands each new one
to the scanner (`POST /api/keys/shared`, checked every 5 minutes and right after a renewal or a new token); the scanner
then doesn't renew it itself. Account → Dhan login shows "Screener ✓ Uses this token".

How it connects: the desk signs in to the scanner on `127.0.0.1:3040` with the scanner's own password. The desk's
systemd unit loads `/etc/default/orderblock-scanner`, so the password (`OBS_PASSWORD`) arrives with nothing to copy.
Picks are re-read every 20 seconds, performance and backtest every 5 minutes (every 20 seconds while a backtest runs).
`MT_SCANNER_URL` changes the address. `--demo` starts the real scanner in its demo mode on port 3041.

## Live prices
Prices come from **Dhan's live market feed**: one WebSocket connection (`wss://api-feed.dhan.co`) that Dhan pushes
prices down about every second, for everything on screen (watchlist, indices, positions, the open instrument and the
options shown under its chart). It needs the Dhan Data API subscription.

- Only the **price** is taken from the stream. Volume, OI, depth, circuits and the previous close come from Dhan's
  REST quotes, asked every 10 seconds while the stream is up.
- Those quotes also **cross-check** the stream: if most prices differ by more than 3% (and ₹1) twice in a row,
  the stream is dropped for an hour.
- If the stream isn't connected, goes quiet, or is dropped, the app goes back to asking Dhan once a second, as
  before. Nothing else changes.
- Account → Dhan login shows which one is in use ("Live stream from Dhan" or "Asked every second", with the reason).
- `MT_STREAM=0` switches the stream off; `MT_DHAN_FEED` changes its address.

## Charts
- **HTF Key Level Breakout (HTF-KLB):** the owner's own TradingView indicator (Pine Script v6), ported line by line
  to `static/htfklb.js` and drawn on every chart (the **HTF-KLB** button turns it on and off; on by default):
  - key levels = the previous **completed** higher-timeframe candle's high / low (no repainting). The higher timeframe
    follows the script's pairing: 5m chart → 1h, 15m → 4h, 1h → Day (1m → 15m, Day → Week), or pick one in ⚙.
  - a long when a decisive candle (body > 0.8 × ATR) opens at or under the level + 0.1 × ATR and closes above it
    (shorts mirrored), once per level; optional retest. Entry at that close, stop 1.5 × ATR, target = the higher
    timeframe's ATR; refused when the stop is under 1 × ATR or R:R is outside 7–9 (the script's defaults). Trail,
    max 60 bars, 3-bar cooldown; fees (0.0472% a side) come off the R.
  - the chart shows the HTF high / low lines, entries ("LONG 1:7.4") and exits ("TP +7.2R", "SL −1.1R"), the open
    trade's Entry / SL / TP lines, and the script's Position / Entry / SL / TP table with this chart's results.
    **Trade** opens the ticket with that side, SL and TP filled in. ⚙ has every input of the script.
  - closed candles only, like the script's alerts. ATR is Wilder's (TradingView's `ta.atr`). The target needs 14+
    higher-timeframe candles on the chart: the panel says so when there are fewer.
  - tested on made-up candles in `tests/klb.test.js` (run by `tests/test_klb.py`).
- **HTF-KLB on every F&O stock (Screener → HTF-KLB 15m):** the 15-minute candles the Market lists already read
  every 15 minutes (now 12 days of them, enough for the 4-hour ATR) also go through the indicator's server copy
  (`klb.py`, checked trade for trade against the chart's `static/htfklb.js` in `tests/test_klb.py`). No extra Dhan
  requests. The list shows today's **crossings**: a 15-minute close beyond the previous 4-hour candle's high (green)
  or low (red). Each is either a **signal** (all the rules pass: entry, SL, TP, R:R and how it's doing) or says why
  not (body too small, R:R outside the band, stop too tight, level already fired…). "Signals only" filters it.
  Tap one to open that stock on the 15m chart. A new signal on the candle that just closed sends a phone alert
  (Account → Notifications → "HTF-KLB signals"). ⚙ on any chart saves the inputs on the server, so the chart and
  the scan always use the same ones; changing them re-checks the same candles at once.
  - **Since 22 Dec 2026 (owner: "go for 1 hour in both bot and screener"):** the list uses the **1-hour** lines and
    the HTF-KLB bot's rules (`klbauto.screen`, the bot's own `find_entry` and `follow`) instead of the indicator's
    plan: a candle about to cross the line (within 0.3%) or just past it (3 candles at most), then the next candle
    wholly clear of the line (its low above the green line); entry at its close, SL its low (high), target 1:2, SL to
    cost at 1:1, out at 3:15; a stop under 0.1% or over 1.5% away is skipped; entries until 2:30 PM, one a side a
    stock a day; R after 0.0472% costs a side. (With 1-hour lines the indicator's plan, target 1× the hourly ATR with
    R:R 7–9, would refuse every crossing: about 1:1.3.) Everything below (volume, once a day, score, track record,
    alerts) is unchanged; 1R in the track record is now the trade's own stop. The ⚙ inputs only change the chart's
    HTF-KLB panel now, and the list sets the chart's higher timeframe to 1h.
  - **Good volume only:** a stock is listed only if, from its own 15-minute candles (the earlier sessions in the
    12 days), it trades ₹200 crore and 5 lakh shares a day on average and today is at 0.8× its usual pace for the
    time of day or more (the Market's "good volume" rule; the header says how many were left out).
  - **Once a stock a day** (owner: a stock given at 9:30 isn't given again): its first signal of the day, or before
    one, its first crossing. One alert a stock a day.
  - **Ranked best-first by a quality score (0–100)** (owner: too many junk stocks, too many going the wrong way):
    HTF-KLB signal 20, breakout volume 20 (1× → 3× the usual), VWAP 12, with NIFTY 15, **daily trend** 15 (price vs
    its last-5-session average close), **strong close** 10 (top / bottom 40% of the candle), before 2 PM 8; a check
    that can't be told counts half. Only 50+ shows unless **Show all**; a chased signal is marked and ranked lower.
  - **Track record:** every past session in the 12 days of candles is replayed the same way (each stock's row that
    day), and the header shows how each score band did: how often price went 1R (1.5 × the 15-minute ATR) in favour
    before 1R against, the same day. If the higher bands don't win more often, the score isn't helping.
  - **Intraday checks** on every row (✓ / ✗): breakout candle volume 1.5× the usual for that time of day; close on
    the right side of the day's VWAP; with NIFTY's direction (NIFTY then vs its open; one extra request a scan);
    before 2 PM; and for signals, price not already 1R past the entry. A signal passing all of them is
    **★ Strong**; strong ones sort first and the alert marks them. The indicator's own rules are unchanged.
- **The chart on every instrument** uses TradingView's open-source **Lightweight Charts** v4.2.3 (Apache 2.0; an
  unmodified copy in `static/vendor/` with its licence and NOTICE, the same file the scanner uses). Candles from Dhan
  (1, 5, 15 or 60 minutes, or daily) with volume. Pinch or scroll to zoom, drag to go back in time, crosshair for
  prices. Times in IST. With no live quote (e.g. after the close), the header shows the last traded price.
- **Under the chart:** the options of the stock or index (or of the underlying, for a future or an option): the ATM
  strike with 2 in-the-money and 2 out-of-the-money strikes, calls on the left and puts on the right. Each has a
  **Buy** button that opens that option's order ticket. Up to 3 expiries, refreshed every 5 seconds. Market depth and
  the Open/High/Low boxes were removed to keep the screen simple. (An "Open in TradingView" link was tried and
  removed: on the iPhone it opened the website, not the app.)
- **Option chain sources:** Dhan's option chain is asked with the index's segment; for a stock, NSE_EQ first and then
  NSE_FNO, as the scanner does. The segment that works is remembered. If Dhan's chain still has nothing, the chain is
  built from the options' own quotes (one request), so stocks always show prices and Buy buttons ("prices from each
  option's own quote" under the table).
- **Option chain** (on the stock's or index's screen): by default the ATM strike with 2 in-the-money and 2
  out-of-the-money strikes on each side, with Buy buttons. "ATM ±2" switches to all strikes, and the choice is
  remembered on the phone.

## Market lists (in the Watchlist tab)
There are no separate Market or Options tabs any more: the Watchlist tab has everything. It shows the index cards and
breadth at the top, then one row of chips, with your watchlists first and then the market lists below. Tap any stock
to open it and trade. The full option chain is on each stock's or index's own screen, under the chart, with an
"ATM ±2 / All strikes" switch.

The market lists cover the liquid F&O stocks (about 200, those with futures).
- **Indices** (NIFTY, BANK NIFTY, SENSEX) and **breadth** (how many are up or down).
- **Top gainers / top losers:** 15 each by % change today, with volume against usual.
- **15-min breakouts:** the first 15-minute candle (9:15–9:30) is the range. A later 15-minute candle closing above
  its high (or below its low) is a breakout (breakdown), and so is a close through yesterday's high or low. Each
  shows the time, how far beyond the level, and the candle's volume against the day's average. Newest first.
  Re-checked 20 seconds after every 15-minute candle closes; outside market hours it shows the last session.
- **Volume shockers:** today's volume against the 20-day average, adjusted for how much of the session has gone
  (2× or more).
- **52-week high / low:** new ones today, and stocks within 2% of one.
- **OI build-up:** current-month futures, price and open interest against yesterday: long build-up, short
  build-up, short covering, long unwinding.
- **Sectors:** the average % change of each sector's F&O stocks (the scanner's sector list).

**"F&O · good volume only"** (on by default, for the market lists and the watchlists):
- **Good volume** is the scanner's liquidity rule: over the last 20 sessions the stock traded on average at least
  ₹200 crore and 5 lakh shares a day, and today it has traded at least 0.8× its usual volume for this time of day.
  "Change" edits the three numbers (saved in settings.json as `liquidity`).
- **Market tab:** gainers, losers, breakouts, volume shockers and 52-week lists show only stocks that pass. Rows show
  their ₹ crore a day. Switch the filter off to see every F&O stock.
- **Watchlist:** stocks that aren't F&O, or are thin today, are hidden, with "N hidden · Show all". Indices, futures
  and options are always shown. Rows are tagged F&O, with today's volume against usual ("1.4× vol"). Search marks
  F&O stocks too.

Prices come in one request per kind, refreshed every 20 seconds while the tab is open. The 15-minute candles take
about a minute for all stocks. Yesterday's futures OI is read once a day. The daily candles (20-day volume, 52-week)
are the auto-trader's, downloaded each morning. `movers.py`.

## MCX (commodities)
On MCX, Dhan counts the quantity in **lots**, and a price is quoted for a smaller unit than the lot. For example,
SILVER100 is priced per 10 g but a lot is 100 g, so a ₹1 move is ₹10 per lot. `mcx.py` has the contract sizes:
GOLD, GOLDM, GOLDGUINEA, GOLDPETAL, GOLDTEN, SILVER, SILVERM, SILVERMIC, SILVER100, CRUDEOIL(M), NATURALGAS,
NATGASMINI, COPPER, ZINC(MINI), LEAD(MINI), ALUMINIUM, ALUMINI.
- **Positions:** Dhan's API sends the open P&L of an MCX position per unit, while its app shows it in rupees.
  SILVER100 came through 10 times too small. Open MCX P&L is now multiplied before it is shown, or used for the loss
  limit and the alerts. It is checked against the live price, so the multiplier is never applied twice. Closed MCX
  P&L already comes in rupees.
- **Order ticket:** the quantity is in lots ("1 lot of 100 g (price per 10 g) · ₹10 per ₹1 move"). The value, the
  money at risk and the Rules-mode sizing all include the contract size.
- **Unknown contracts:** an MCX contract that isn't in the table can't be ordered from the app.
- **Insights:** MCX round trips are in rupees too.

## Phone notifications and the PIN lock (Account, at the top)
**Notifications** reach the phone even when the app is closed. They use Web Push: iPhone (iOS 16.4+) only in the
home-screen app, so first Safari → Share → Add to Home Screen, open the app from that icon, then Account → Turn on
notifications. Checked every 30 seconds:
- **Orders:** an order filled (a stop-loss or target leg says so) or was rejected, with Dhan's reason.
- **P&L:** today's P&L crosses another loss step (every ₹5,000 by default), and the daily loss limit.
- **Auto-trader:** it buys, sells, stops itself, or has a problem.
- **Rules:** an order waiting for confirmation is sent, or dropped.
- **Routine:** 9 AM "plan your day" and 3:45 PM "journal time" (only if the journal isn't written), weekdays.

Each kind can be switched off, and the loss step changed. "Send a test" checks the phone. The last alerts and a
delivery log are shown in the panel.

How it works:
- Messages are encrypted for the phone (RFC 8291) and signed with the server's own VAPID key (RFC 8292), made on
  first use and kept in settings.json.
- Subscriptions are kept in `push.json`, and the alert state in `alerts.json`.
- It needs `python3-cryptography`: the installer and the updater install it. Without it the app works as before and
  the panel says notifications aren't available yet.

**PIN lock:**
- A 4–8 digit PIN is asked when the app opens, and again after 5 minutes in the background. The server checks it
  too: without a PIN token (valid 8 hours) every API call is refused, not just hidden.
- 5 wrong PINs lock it for 15 minutes. "Forgot PIN?" clears it with the sign-in password.

## Rules mode (removed)
**Removed from the app on 25 Nov 2026 at the owner's request.** The server switches it off when it starts, drops any
order still waiting for a reaction, and the settings call can no longer switch it on. Orders are no longer checked
against levels, and a stop-loss is optional. The journal (Account) still works. The old behaviour is kept below for
reference; `rules.py` still holds it.

Every manual order that **opened** a position had to follow four rules; closing a position was never blocked.

1. **Level first.** The ticket lists the key levels of the stock, or of the underlying for futures and options:
   - yesterday's high and low, and last week's high and low
   - daily swing highs and lows
   - imbalance zones (FVG, inverse FVG, BPR, gap, from the scanner's `swing.py`)

   Levels within 0.15 ATR of each other are merged ("Yesterday's low +2"). You pick the one you're trading. Only
   levels within 0.3 of a daily ATR of the price can be picked. **No level near the price, no trade.**
2. **Wait for the reaction** (on by default). The order waits at the server, and nothing goes to Dhan, until a closed
   15-minute candle of the underlying touches the level and closes back beyond it in the trade's direction:
   - for a buy, a green candle closing above a support level
   - for a sell, a red candle closing below a resistance level

   Then it is sent at market, with its stop. It is resized if needed, so the risk still stays within 1%. If the stop
   trades first, or nothing confirms by 3 PM, it is dropped. Waiting orders are listed under Orders and can be
   cancelled.
3. **Risk before the click.** A stop-loss is required. The quantity is worked out from it: 1% of capital (₹1,500
   of ₹1.5 lakh) at risk, in whole lots. You can trade less, never more. Entries are Limit or Market, sent as a
   Super order with the stop. The "trades a day" limit (Account → Safety, default 5) is enforced too.
4. **Same routine every day.**
   - **The plan card at the top of the Watchlist:**
     - trades left and loss limit left
     - yesterday's "fix tomorrow" note
     - the auto-trader's setups
     - orders waiting for confirmation
     - which watchlist stocks are at a level right now
   - **After 3:30 PM, a two-minute journal:**
     - the day's trades, each marked with its level, its stop, whether it waited for confirmation, or "placed
       outside this app"
     - did you follow your rules (yes / partly / no), what went well, one thing to fix tomorrow, and how you felt
   - The journal builds a streak of days. Kept in `rules.json` in the data folder.

## Auto-trader: HTF-KLB intraday (the only setup, from 22 Dec 2026)
`klbauto.py`. The owner's setup, and the only one the auto-trader takes (the swing bot below takes no new trades;
setting `only_klb` false brings it back). Its card is at the top of the Auto tab.

- **When:** from 9:25 (10 minutes after the open), NIFTY's change from yesterday's close. +0.5% or more → longs on the
  top gainers; −0.5% or less → shorts on the top losers; in between it keeps checking every tick.
- **Which stock:** good-volume F&O stocks only (the Market tab's liquidity rule). The sector with the highest average
  gain (lowest, for shorts), then that sector's stocks among the top gainers (losers); the next sector when it has none.
- **The line:** HTF-KLB on 5-minute candles of the stock's futures: green = the previous hourly candle's high,
  red = its low.
- **Entry:** the setup candle closes at most 0.3% below the green line ("about to cross"), or above it with at most
  3 candles above ("already crossed"). The next 5-minute candle must stay wholly clear of the line: its low above
  the green line, whatever its colour (owner, 22 Dec 2026: "it means green or red line"). Shorts are the
  mirror (the red line, the candle wholly below it).
- **Trade:** 1 lot of the stock's ATM call (put for shorts), on the nearest expiry at least 2 days away.
- **Exits:** stop = that candle's low (high); target 1:2; at 1:1 the stop moves to cost; everything out at 15:15.
  All are read on the futures price every ~20 s.
- **Limits:** at most 2 trades a day, never the same stock twice, none after 14:30. A stop closer than 0.1% or
  further than 1.5% isn't taken.
- **Paper first:** starts on its own, on paper, with live option prices; nothing is sent to Dhan. Live needs
  **Go live**, after 3:30 PM, typing LIVE (never on the demo). Live orders go through the desk's own order path
  (daily loss limit applies; option "market" orders are sent as limits 3% past the price). Hands off doesn't block them.
- **Day-wise backtest:** pick a day (or the last 1/5/10/20 sessions). It fetches 5-minute candles of every F&O
  stock and NIFTY and replays the exact rules candle by candle. Each day shows NIFTY's side and when, the leading
  sector, and every trade: setup and entry candles, line, entry, stop, target, exit, R, and the option result as an
  estimate (half the stock's points × lot, less ₹40). A candle touching both stop and target counts as the stop.
  The result is kept in `klbauto-backtest.json`.
- **Phone alerts** (kind `klbbot`, owner 22 Dec 2026: "give alert after these parameters meet"), on paper and live alike:
  - when a trade is taken: the option and lot, NIFTY, the sector, the candle and line, entry, SL, 1:2 target, and the 1:1 price;
  - when a setup met every rule but wasn't taken (no option, no price, already past the stop);
  - at 1:1 (stop to cost), and when it's out (why, R on the stock, rupees after costs).
  - The alerts come from the bot's own scan, so the bot must be running (not paused); taps open the Auto tab.
- State: `klbauto.json` in the data folder. Tests: `tests/test_klbauto.py`.

## Auto-trader (the Auto tab): the old swing bot
Folded away under "Old swing bot" on the Auto tab: it takes no new trades while HTF-KLB is the only setup, but still
looks after any positions it has open.

It trades for you, within hard limits. It is built for ₹1.5 lakh of capital, the top one or two setups only,
and MTF.

**The setup** is the scanner's Swing rule set (`_scanner/swing.py`, imported as is):
- a daily-chart uptrend
- price back in an imbalance zone (FVG, inverse FVG, BPR or gap) and holding it
- a price-action trigger: a hammer, a bullish engulfing or a strong close

The bot only buys, because MTF can't be sold short.

**Each trading day:**
- **3:10 PM:** it scores every liquid F&O stock on today's forming daily candle and keeps only the best 1–2 that
  reach the minimum score. The backtest chooses that score. A setup stays valid for 3 sessions.
- **9:16 AM:** it places a buy stop-limit order on MTF, just above the trigger day's high. It doesn't chase: if the
  stock opened more than half the risk above the entry, it waits.
- **When a buy fills:** a stop-loss for the whole position goes to Dhan at once, as a **Forever (GTT)** order. It
  stays at the exchange even if the server is down. If Dhan refuses the GTT, a day stop-loss order is used instead
  and placed again every morning.
- **Every 20 seconds while the market is open:**
  - At T1, half is sold and the stop moves to cost. At T2, the rest is sold.
  - After 10 sessions, anything left is sold at 3:15 PM.
  - Before it sells, it cancels the stop and checks whether the stop had already filled, so a position is never
    sold twice.
  - If you sell a bot position yourself, the bot notices and books it.

**Size and limits:**
- 1% of capital is at risk per trade: shares = risk ÷ distance to the stop.
- Each position is at most 1× capital, and all positions together at most 2×. That's where MTF's margin is used.
  The leverage doesn't change the risk: the stop does.
- At most 2 open positions.
- After a drawdown of 8% of capital, the bot stops itself.
- **Settings and mode are locked while the market is open (9:15–3:30).** Pause and Close all always work.
- **Hands off** (on by default): while the bot is on, manual orders in this app can only close positions. Pausing
  mid-day doesn't lift it until the close.

**Edge check (backtest):**
- Once a week (Saturday), and at the very start, it downloads about 2 years of daily candles for every liquid F&O
  stock. It replays the bot exactly: same entries, stop first when a day touches both stop and target, 0.25%
  delivery costs plus MTF interest (0.04% a day).
- It tries minimum scores 0–70 on the earlier two thirds of the days and picks the best by ₹ a day. Then it checks
  that pick on the last third, which wasn't used to choose. The pick passes only if all of these hold:
  - the later days made money
  - at least 20 trades on the later days
  - a profit factor of 1.15 or more on the later days
  - the later days' profit per trade is clearly above zero (t-stat ≥ 1.65)
  - most of the other scores also made money on the later days
- On 10 sets of pure random prices (no edge exists), it rejected all 10.

**Paper first:** the bot starts in PAPER mode: live prices, no orders. **Go live** unlocks only when:
- the edge check has passed
- 10 paper sessions are done
- you type `LIVE`, after the close

If a later weekly backtest shows no edge, the bot goes back to paper once it has no open positions.

The bot's state and log are in `autotrader.json` in the data folder. Its daily candles are in
`daily-history.json`.

## Trailing the stop-loss (Positions)
Every open position shows its working stop-loss: a pending SL / SL-M order on the closing side, or a Super order's
stop-loss leg.
- **Each − / + tap moves the stop at Dhan by itself.** There is no Move button.
- Quick taps are combined: the app waits ¾ of a second after the last tap and sends the final level once. The
  exchange limits how many times one order can be modified, so 100 → 103 in three taps is one change.
- "✓ at Dhan ₹…" confirms each change. If Dhan refuses one, the screen goes back to the stop Dhan still has and says
  so.
- **"step"** changes the size of a tap. It starts at about 0.2% of the price (₹0.05 to ₹500).
- An SL-limit order keeps the same gap to its limit price.
- The line above shows what the stop means in rupees: "₹X at risk" or "locks ₹X profit", and how far it is from the
  price (with the contract size for MCX).
- **No stop:** a position without one says so. − / + choose a level, then **Add stop** (one tap, since it places a new
  order) puts a stop on the whole position: an SL-M for stocks and futures, a **stop-limit for options**.
- **Options: stop-limit, not stop-market** (owner's choice, after an option stop filled at market). Once the trigger
  trades, the order becomes a limit 1% past it (at least 2 ticks), e.g. trigger ₹1,003 → sells down to ₹992.95, so a
  sudden spike can't fill it far away. If price jumps straight through the limit it may not fill: watch fast falls.
  An older option SL-M becomes a stop-limit the next time it's moved. The card shows "limit, sells down to ₹X".
- **Options start further away:** a new stop on an option starts 5% from the price (1% for stocks), and its −/+
  step is about 0.5% of the price (0.2% for stocks): options move too fast for a 1% stop placed by hand.
- **When the price ran past the stop** before it reached Dhan, the refusal comes with the price now and a safe stop
  (3% the right side of it for options, 0.5% for stocks); **Place at ₹X** sends that one.
- **No stop without a live price:** the stop's side is checked against the price from the live feed (under 15 s old)
  or, failing that, a fresh quote from Dhan; with neither, the stop isn't sent.
- **Safety:** a tap that would move the stop past the price (it would fill at once) is refused on the phone, and the
  server refuses such a stop too.

## Safety checks (before anything reaches Dhan)
- The instrument, side, product, order type and quantity must make sense. F&O quantity must be a whole number of
  lots. Prices are rounded to the tick. A stop-loss trigger must be on the right side of its price. A super order
  needs the target and stop on the right sides of the entry. The price must be inside today's circuit limits.
- **Double-tap guard:** the same order sent again within 4 seconds is refused.
- **Largest single order** (default ₹10 lakh): a bigger order needs an extra "I'm sure" tick.
- **Daily loss limit** (off until you set it): once today's P&L (booked plus open) is past it, only orders that
  close a position go through.
- **Warnings** on the confirm screen:
  - market orders on options
  - a limit price far from the last price
  - a big number of lots
  - a super order without a stop
  - not enough funds
- **Dhan kill switch** button: stops all trading on the account for the rest of the day. You type `STOP` to confirm.
- **Order log:** every order sent, failed, modified or cancelled is written to `orders-log.jsonl` in the data
  folder and shown under Account.

## Insights (your own trading)
Every 2 minutes in market hours the app reads today's trades from Dhan. Once a day it imports your trade history
(the last year at first), with Dhan's real charges. Until the history has a day's charges, they are estimated.
Fills are kept in `trades.db`.

- **Trades:** fills are grouped into round trips, from flat back to flat, per instrument and product. Each round
  trip shows its P&L after charges, how long it was held, and whether you added to a losing position.
- **Numbers:**
  - net P&L, win rate, average win and loss, profit factor, expectancy
  - charges, worst drawdown, and a P&L curve
- **Breakdowns:** by what you trade (e.g. index options bought or sold, stocks intraday or delivery), the time you
  entered, the weekday, how long you held, long vs short, and best and worst symbols.
- **Habits, with what they cost you:**
  - too many trades in a day
  - jumping back in within 15 minutes of a loss
  - bigger size after a loss
  - holding losers longer than winners
  - small wins with big losses
  - a few big losses doing most of the damage
  - averaging down
  - the first 15 minutes, and intraday entries after 2:30
  - options on expiry day
  - charges eating the profit
  - your best and worst kind of trade
- **Today's report card:** the day's trades, P&L and charges, and the day's rule breaks.

## Running it on the droplet
```
curl -fsSL https://raw.githubusercontent.com/destiny4424-netizen/handraldentistry-website/main/_trade/deploy/install.sh | sudo bash
```
At the end it prints the address (`https://trade.<droplet-ip>.sslip.io`, or `trade.handraldentistry.com` if a DNS
**A** record `trade` points at the droplet), the password, and the droplet's IP.

1. **Static IP (needed for orders):** SEBI's rules make Dhan accept API orders only from a static IP you register.
   On web.dhan.co → My Profile → **Access DhanHQ APIs**, set the static IP to the droplet's IP that the installer
   printed.
2. Open the address, sign in, go to **Account → Dhan login**, and paste your Client ID and access token (from the
   same Dhan page). The app renews the token by itself before it expires, so you paste it only once. Prices,
   charts and the option chain need Dhan's **Data API** plan, which the scanner already uses.
3. **Start with one small order** (e.g. 1 share at a limit price) and check it in Dhan's own app. This app was
   tested against a simulated Dhan built from Dhan's official Python library (dhanhq 2.3), not against your live
   account.

It keeps itself up to date like the scanner: every 5 minutes it checks GitHub, installs a new `_trade/`, and rolls
back if the new version doesn't start.
- Address and password: `sudo cat /etc/meridian-trade/login.txt`
- New password: `curl -fsSL .../_trade/deploy/install.sh | sudo TRADE_NEW_PASSWORD=1 bash`
- If something looks wrong: `journalctl -u meridian-trade -u meridian-trade-update -n 50`

Your data (Dhan token, settings, trades, order log) stays in `/var/lib/meridian-trade` on the droplet. None of it is
in this repository.

**Dhan tokens:** if you generate a new access token on web.dhan.co, older tokens may stop working. If the scanner
then shows a token error, paste the new token there too.

## Zerodha desk (stand-alone, for a Zerodha account)
The same desk can run for a **Zerodha** account (e.g. a family member's), completely separate from the Dhan desk:
its own copy of the code, its own system user, data, password, web address and updater, and **no link to the Dhan
desk, its token, or the Meridian scanner** (its Screener tab is hidden). It can run on its own droplet or next to the
other apps on this one; nothing of one can read the other's data. It is the same code with `MT_BROKER=zerodha`:
`kite.py` talks to Zerodha's **Kite Connect** API and hands the rest of the app the same shapes `dhan.py` does, so the
watchlist, ticket, positions, stop-loss buttons, Quick, Insights, alerts and the auto-trader work the same. The app
says "Zerodha" everywhere and shows a **Zerodha** tag next to the name.

**Install** (on its own droplet, or on this one; it doesn't need the Dhan desk):
```
curl -fsSL https://raw.githubusercontent.com/destiny4424-netizen/handraldentistry-website/main/_trade/deploy/install-zerodha.sh | sudo bash
```
It installs to `/opt/handral-zerodha` (code), `/var/lib/handral-zerodha` (data, user `zerodha`), service
`handral-zerodha` on port 3051 and its own updater `handral-zerodha-update.timer`, and prints the address
(`https://zerodha.<droplet-ip>.sslip.io`, or `ZERODHA_DOMAIN=...`), the password, and the Kite Connect steps:
1. On **developers.kite.trade** (logged in as the account holder) create a **Kite Connect** app (Zerodha charges a
   monthly fee for it). Redirect URL: `https://<the address>/kite/callback`. Static IP: the IP of the droplet it
   runs on (SEBI's rules: Zerodha accepts API orders only from the registered IP).
2. In the desk: **Account → Zerodha login**, paste the app's **API key** and **API secret**, Save.
3. Tap **Log in with Zerodha**: Zerodha's own login page (password + TOTP go to Zerodha, never to this app), then back
   to the desk. **Zerodha ends every login at 6 AM**, so this is once each trading morning; until then the banner
   says "Not logged in to Zerodha". (Dhan's token renews itself; Zerodha's can't.)

What differs from the Dhan desk:
- **Super orders** (stop-loss / target / trailing from the ticket): Zerodha has none, so the desk runs them. The entry
  goes as a normal order; once it fills, the stop-loss goes in at Zerodha as a real SL order (options: stop-limit,
  as on Dhan). The target is watched every 2 seconds: when the price reaches it, the stop order is changed into a
  LIMIT at the target, so only one exit order ever sits at Zerodha. Trailing moves the stop by the jump each time
  price moves that much your way. If the position is closed some other way (e.g. in Kite), the stop is cancelled so
  it can't open a new position. **The target needs the desk running** (it does, on the droplet); the stop-loss is
  at Zerodha from the moment the entry fills.
- **Option chain:** Zerodha has no chain API; the chain is built from the options' own quotes (prices, OI, bid/ask;
  no IV or greeks).
- **Kill switch:** not in Zerodha's API. Account shows where it is in Kite. **Exit all** works (the desk cancels open
  orders, then closes each position at market).
- **Insights:** Kite Connect has no trade history API, so Insights fills up from the first day the desk is used.
- **Live prices:** Zerodha's WebSocket ticker (`kitestream.py`), with the same fallback to asking every second.
- **Market orders** carry `market_protection=-1` (Zerodha's own protection); if Zerodha ever refuses the field, the
  desk stops sending it.
- **Screener:** none (it would need the Meridian scanner, which belongs to the Dhan setup). Setting `MT_SCANNER_URL`
  on purpose would bring it back.

Its data stays in `/var/lib/handral-zerodha` (settings with the Kite keys and the day's login, order log, trades).
- Address and password: `sudo cat /etc/handral-zerodha/login.txt`
- If something looks wrong: `journalctl -u handral-zerodha -u handral-zerodha-update -n 50`
- Its updater (`deploy/zerodha/`) and the Dhan desk's (`deploy/update.sh`) don't know about each other.

## Demo and tests
```
python3 trade.py --demo          # pretend Dhan account on http://127.0.0.1:3050, nothing real is touched
python3 -m unittest discover tests
node tests/e2e.js http://127.0.0.1:3050      # with the demo running; drives the app in headless Chromium

MT_BROKER=zerodha MT_PORT=3060 MT_DATA_DIR=/tmp/kite-demo python3 trade.py --demo   # the Zerodha desk, pretend Zerodha
node tests/e2e_kite.js http://127.0.0.1:3060
```
`mockkite.py` is the pretend Zerodha: Kite Connect's paths, fields and answers in front of the same pretend market
(`tests/test_kite.py` checks the adapter, the super orders, the instrument list, the login and the ticker against it).
In the demo the market-hours lock on Rules settings is off, so everything can be tried at any time.
`mockdhan.py` is the pretend Dhan:
- prices move at random
- orders fill like on an exchange, and super orders get target and stop legs
- about 50 days of made-up trade history, so Insights has something to show

The unit tests check the exact request bodies the app sends to Dhan, the order checks, the loss limit, and the
insights maths.

## Files
- `trade.py`: web server, order checks, live price feed, insights sync
- `screener.py`: the Screener tab's link to the Meridian scanner (sign-in, picks, performance, backtest)
- `stream.py`: Dhan's live market feed (WebSocket): subscriptions, the binary price packets, reconnects
- `wsclient.py`: a small WebSocket client (standard library only)
- `dhan.py`: Dhan v2 REST client (orders, super orders, portfolio, funds, quotes, option chain, charts)
- `kite.py`: Zerodha Kite Connect client in Dhan's shapes, with the desk's own super orders (Zerodha desk)
- `kitestream.py`: Zerodha's live ticker; `mockkite.py`: the pretend Zerodha
- `instruments.py`: Dhan's scrip master (and Zerodha's instrument list), search, option-chain lookups
- `insights.py`: round trips, statistics, habits
- `autotrader.py`: the auto-trader (swing on MTF), its backtest and edge check
- `rules.py`: Rules mode: key levels, the order checks, confirmation, plan and journal
- `mcx.py`: MCX contract sizes; fixes the open MCX P&L Dhan sends per unit
- `movers.py`: the Market tab (gainers, losers, breakouts, volume, 52-week, OI, sectors)
- `webpush.py`: Web Push (VAPID + aes128gcm); `alerts.py`: what gets notified; `static/sw.js`: the service worker
- `static/`: the app (HTML, CSS, JavaScript)
- `deploy/`: droplet installer, updater, web address (Caddy) and systemd units; `install-zerodha.sh` and
  `deploy/zerodha/` (service, updater) for the stand-alone Zerodha desk

## Web addresses: self-repair and phone alert (5 Dec 2026)

Every app's 5-minute updater (`deploy/update.sh` in each app folder) now checks that Caddy's main file
`/etc/caddy/Caddyfile` still imports every `/etc/caddy/*.caddy` file. If something rewrote the main file and
dropped lines (as happened on 5 Dec when another site was added), it puts the missing `import` lines back,
checks the result with `caddy validate`, and reloads Caddy; if the result isn't valid it restores the file
and leaves it alone. A lock stops two updaters doing it at once. Tested in `tests/test_keep_imports.py`.

The Dhan desk (`webwatch.py`) asks the web server on the droplet for each app's address every 5 minutes.
After two misses in a row it sends one phone notification ("… is not opening") and another when it's back.
It doesn't run in demo or on the Zerodha desk.

## Retest: Scan now (8 Dec 2026)

The Retest ✓ tab scans by itself every 15 minutes, on closed candles. **↻ Scan now** checks right away, in
between: it fetches today's 1-minute candles for the good-volume F&O stocks (one request each), builds the
15-minute candles from them, takes in any candle that closed since the last scan (the usual list and alerts),
and checks the candle still forming as if it closed now. What that candle shows — breaking out now,
retesting now, confirming now (with entry, stop and target), failing now — is listed on its own under
"This candle (closes HH:MM)". It isn't final until that candle closes. A confirmation there sends a phone
alert, "Retest confirming now" (once a stock a day, marked not final); the usual "Retest confirmed" alert
follows when the candle closes that way.

## Sector surge alert (8 Dec 2026)

After each 15-minute scan, `surge.py` looks for a whole group of F&O stocks moving strongly together:
the average move from yesterday's close at least 1.5% either way, at least 70% of the group's stocks moving
that way (at least 3 stocks), and today's volume so far at least 1.5× the usual by this time of day.
Groups are the scanner's sectors plus themes that cut across them (Defence, Railways, PSU Banks), so a
defence rally is seen even when the rest of Capital Goods is quiet; a sector carried only by a surging
theme's stocks isn't sent twice. One phone alert per group and direction a day ("Sector surge: Defence
+3.4%") with its three leaders; the Retest tab's sector box shows the same, and a leader opens its chart.
It's the "sector" kind in Account → Notifications, on unless switched off.

## News radar (8 Dec 2026)

`catalyst.py` reads the news on every F&O stock and sorts each story into what moves a stock: order wins
(with the size in crore; ₹1,000 cr or "largest/mega" is a big order), strong or weak results, guidance
raised or cut, upgrades and downgrades, buybacks, bonus/split, approvals, promoter buying or selling, SEBI /
probe / fraud, USFDA warning letters, plant shutdowns, top exits, fund raising. Each type has a weight; a
stock's **news score** (−10 to +10) adds the strongest story of each type (so ten outlets repeating one order
count once), full for a day and half for the two days after.

- Sources: NSE's corporate announcements (the companies' own filings, e.g. "Bagging/Receiving of
  orders/contracts", with the filing summary) every 10 minutes, and Google News for each F&O stock every
  3 hours, one stock every 2 s outside market hours and every 5 s in them. A headline counts for a stock only
  if it names it (symbol or the distinctive part of its name). Only the Dhan desk reads the news; it keeps
  three days in `newsradar.json`.
- ★ Best adds the score to a setup the trade's way and takes it off a setup against it (±10 at most).
- Screener → **📰 News**: the stocks in the news, strongest score either way first, with live price and the
  stories (type, amount, age, source, headline linking to it); tap for the chart.
- Phone alerts ("news" kind): a story weighing 6 or more either way (big order, results, SEBI…) when it's
  found, once; nothing between 10 PM and 7 AM; and at 8:45 AM on weekdays a summary of the stocks in the news.

### News: is it big, and at what levels (9 Dec 2026)

- Sorting fixes: an order counts for a stock only when the stock is the one that won it, named before the verb
  ("Tata Projects wins POWERGRID contract" is not POWERGRID's order); "upgrade" counts only as a broker /
  rating upgrade (not "project to upgrade the grid"); a bank's customer fraud case or a borrower fraud it
  reports isn't the bank's own fraud. Stored stories are sorted again when the rules change (`RULES_V`).
- `newsplan.py`, for each stock with a news score of 5 or more either way:
  - size: an order, deal, buyback or project against the company's market value (NSE: shares × price, read
    once a day): 3%+ big, 1–3% medium, under 1% too small; a story without an amount goes by its weight.
  - levels, the news' way (buy for good news, sell for bad): before the open, yesterday's high (low); from
    9:30 the first 15-minute candle's breakout, stop at its other side (0.6–1.5 ATR), T1 1.5R, T2 the next
    key level 2–4R away or 2.5R; status waiting / triggered / ran away (pullback only) / failed / done.
  - verdict: ✅ trade (big), ⚠️ trade on the breakout only (medium), ⏳ wait (ran away), ⛔ no trade
    (too small, or the price says the news isn't holding).
- The News card shows the verdict, why, the stock and option levels and Buy/Sell buttons. A ✅ or ⚠️ plan
  that's waiting or triggered also goes to ★ Best as a candidate (source "news"), where every other check
  still applies.

### News: alert only after the retest (9 Dec 2026)

- No phone alert for the news itself any more, and no 8:45 AM summary (the "news" alert kind is gone).
- A news stock big or medium enough to matter is watched with the Retest tab's rules (`newsplan.retest_watch`,
  same `retest.follow`): level = the first 15-minute candle's high (low for bad news); a 15-minute close past
  it, a pull back to the level that holds, then a confirming close. A fake-out doesn't end the watch; a later
  break is followed again.
- News card: 👀 watching for the retest (no levels yet), ✅ retest held: trade (entry, stop-loss, targets,
  option and Buy/Sell buttons), ⛔ no trade (too small, fake-out at the close, or ran away).
- Only a ✅ stock goes to ★ Best, and it sends one "Retest confirmed (news)" alert (kind "retest") that day.

### Tapping an alert opens that trade (10 Dec 2026)

- Each alert's link names what it's about: `/#retest/SBIN`, `/#news/SBIN`, `/#klb/SBIN`, `/#sector/Defence`,
  `/#orders/<order id>`; quick-order alerts open Quick. Built by `trade.alert_url`.
- The app (`route` / `applyFocus` in `app.js`) opens that list, loads it fresh, scrolls to the stock's card
  (the confirmed one first), the sector's surge, or the order (Orders switches to "All") and highlights it.
- If the app is already open, the service worker hands it the link (`postMessage`) instead of reloading.

## ★ Best: given trades stay, stop on a 5-minute close, log (11 Dec 2026)

`given.py`. A trade shown in ★ Best intraday is **given**: it's remembered for the day (`given.json` in the data folder,
15 days kept) and followed to its end, even when the next minute's checks would no longer pick it (price ran past the
entry, the score dipped, a scan dropped it). Before this, Best was rebuilt every minute and such a trade just vanished.

- Every minute the desk reads each open given trade's 1-minute candles from Dhan and builds 5-minute candles.
- The stop counts only when a **5-minute candle closes** past it (out at that close). A wick through that closes
  back is logged ("touched the stop … closed back: still in"). Before the entry, too, only a close cancels.
  A live price past the stop shows "out only if the 5-min candle closes there at HH:MM".
- T1: book half, stop to cost (again on a close). T2 ends it, 3:15 closes it, no entry by 3:00 expires it.
- The card shows "📌 Given 10:05 · In the trade · …"; ended trades move to "Done today" with their result in R.
- **📜 Log** (or tap a status line): every step with its time: given (levels, score, sources, price), entry,
  stop touches, T1, the closing candle, off / back on the list and why (`best.build` returns `why` per stock).
  `GET /api/best/log?day=YYYY-MM-DD`.
- The scanner's own intraday picks (`_scanner/trades.py`) use the same rule: a 5-minute close past the stop.

## Odds graded, on 5-minute closes; 📈 Index setups (11 Dec 2026)

**Odds** (`odds.py`):
- The ticket's odds now replay **5-minute** candles (about 20 sessions), and the stop counts only on a 5-minute close.
  Out at that close, so the average loss can be a little over 1R; the result shows it. With too little 5-minute
  history it falls back to the 15-minute replay. ★ Best's own check is unchanged (15-minute, touch).
- `odds.grade()`: break-even = the target-first % at which wins pay for losses (avg loss / (R:R + avg loss)).
  - ✅ good: 10+ points above break-even and +0.15R a trade on average
  - ⚠️ ok, trade smaller: 3–10 points above it
  - ⛔ avoid: under 3 points above it, or the average trade loses
  - a trade where half the replays reach neither level by 3:15 is at best ok (slow)
  - the ticket shows the grade with the scale, e.g. "avoid below 36% · ok 36–43% · good from 43% · break-even 33% at 1:2"

**📈 Index** (Screener → Index; `indexsetup.py`, `GET /api/index`), NIFTY and BANK NIFTY, every minute in market hours:
- **Setups:**
  - levels that must break on a 15-min close, be retested and hold, then confirm (`retest.scan` with extra levels):
    opening range high (buys) / low (sells), yesterday's high / low / close, last week's high / low, daily swings,
    CPR top / bottom, pivots R1 / S1, and 50/200 EMA crosses
  - HTF-KLB on the index
  - the Options Lab's noise-area momentum
  - levels that confirm on the same candle are one setup (confluence)
- **Rules:**
  - the stop counts only on a 5-min close (`given.follow`); T1 moves it to cost
  - no new trade after 3:00; out at 3:15
  - not chased past 0.6R
  - setups on both sides at once: no trade
- **Odds:** 3,000 replays on the index's 5-min candles, graded. "avoid" makes the setup a skip.
- **Verdicts:** ✅ trade · 🏃 running (past T1 or too far past the entry: for those already in) · 👀 watch ·
  🏁 done (with R) · ⛔ skip (folded away).
- **Option:** the at-the-money CE / PE of the nearest expiry with 2+ days left (NIFTY weekly, BANK NIFTY monthly).
  Its levels are the index distance × the option's delta (0.5 if Dhan gives none). There's a Buy button on a trade.
- **Phone alert** (kind "index", on by default) when a setup becomes a trade, once per setup a day; tapping it opens
  Index.
- The Screener's seven segments sit in two rows (4 + 3).
- (11 Dec, later) Each trade / running / done setup says whether a phone alert was sent ("📲 Alert sent 12:31") or
  why not:
  - the desk wasn't watching yet
  - it confirmed before the desk started that day
  - it never passed every check while live
  Alerts sent and the time the desk started watching each day are kept in `index_alerts.json` (10 days). Outside a
  session (weekend, holiday, before 9:15) the screen shows the last session, replayed and marked "market closed"; no
  alerts are sent for it.

## ⏰ 2D High: the opening-minutes breakout (11 Dec 2026)

From the owner's notes of SwingRadar's reel ("Intraday Opening-Minutes Breakout"), as a screener segment (`openbreak.py`):

- **The setup (from the video):** the 9:15 and the 9:20 five-minute candles both close above the previous 2 days' high.
  A strong sector is a bonus. Book half at 1:1 to 1:2 and trail the rest on the 9 EMA.
- **Filled in (the video's rules 1, 3 and 4 weren't visible):**
  - Good-volume F&O stocks only (₹200 crore and 5 lakh shares a day).
  - Sells are the mirror: both candles close below the 2-day low.
  - Entry at the 9:20 close.
  - The stop is just past the opening low (or high for sells) and at least 0.3% away. It counts only on a 5-minute close.
  - A stop wider than 2.5% means the trade is skipped.
  - Half is booked at T1 = 2R. The rest exits on a 5-minute close back across the 9 EMA, or at 3:15.
- **Tags:** "sector strong" means the sector's F&O stocks average 0.5% the same way by 9:25. "Volume" compares the 9:15 candle with the usual 9:15 candle.
- **Odds:** the rest of the day replayed 3,000 times on the stock's 5-minute candles, with the close-only stop (`odds.grade`).
- **Alerts:**
  - The scan runs at 9:26, then every minute while trades are on.
  - Alert kind `opening` taps open `/#open/<SYM>`.
  - Each row says whether an alert was sent, or why not.
  - On weekends and before the open, the screen shows the last session.
- **Backtest:**
  - The **Run the backtest** button replays about 30 sessions of every good-volume F&O stock's 5-minute candles.
  - It reports trades, T1-hit %, won %, average R after costs (0.05% a trade) and profit factor.
  - Variants: T1 at 2R and 1R, sector strong, volume strong, both, buys and sells.
  - The result is kept in `openbreak_bt.json` in the data folder.
- **API:** `GET /api/openbreak` (`?now=1` rescans) and `POST /api/openbreak/backtest`.

### After the first real backtest (11 Dec 2026)

The owner's first real run covered 236 stocks over 32 sessions:
- **All signals:** −0.15R a trade, PF 0.82.
- **Sector strong + 9:15 volume strong:** +0.44R, PF 1.7, over 80 trades.
- **Sells:** −0.56R.
- **T1 at 2R:** reached only 20% of the time.

So the desk now follows the backtest (`openbreak.choose`):
- **Trades and alerts:** only signals with the sector **and** the 9:15 volume strong count as a Trade and send an alert. The rest are listed under "Filters not met", with no alert.
- **T1:** set at 1R or 2R, whichever did better on those trades (once there are 20 or more), otherwise 2R.
- **Buys and sells:** a side whose filtered trades lost money (20 or more trades) sends no alert.

The table shows each row at both T1s. It also splits the filtered trades into the first and second half of the period, so you can see whether the edge held in both.

Fix: a 2R trade whose day ran out of candles before 3:15 used to be left out (76 of 397). It now counts, closed at the last candle.

## A backtest on every strategy (11 Dec 2026)

The owner asked to "keep [a backtest] button on all strategies so that we can improvise". Intraday and Swing already had the scanner's backtest, and ⏰ 2D High has its own. Every other tab now ends with a backtest card (`stratbt.py`; `GET /api/bt/<name>`, `POST /api/bt/<name>` to run; results saved as `bt_<name>.json` in the data folder):

- **Retest ✓:** every good-volume F&O stock's 15-minute candles (the scanner's copy, about 20 days), replayed session by session with `retest.scan`.
  - Results are grouped by level (PDH, PDL, PWH…, crosses), buys/sells, and entry before or after noon.
- **HTF-KLB:** the Screener list's own trades (since 22 Dec 2026: 1-hour lines and the HTF-KLB bot's rules, `klbauto.screen`).
  - An extra row trades every first close past the green or red line each day (1.5 ATR stop on a close, 2R target), to compare.
- **📈 Index:** about 60 sessions of NIFTY and BANK NIFTY 5-minute candles. `indexsetup.analyse` runs at 3:30 of each past session, and every setup that confirmed and ended is counted.
  - Results are grouped by index, setup, confluence, odds grade and side.
- **📰 News:** every story the desk kept, traded the News tab's way on the first session after it (big or medium news, plan level, only after its retest holds).
  - Stories are now archived for 120 days (`news_archive.json`). Before this, only 3 days were kept, so this backtest grows with time.
- **★ Best:** nothing to replay, because it picks from the other lists. Instead it shows the record of the trades it actually gave (`given.json`, now kept 120 days).
  - Results are grouped by source scan, score and side.

**Shared exit rules:** unless a strategy has its own exits (HTF-KLB does), every trade is entered at the confirming close. It exits:
- when a candle closes past the stop;
- at the target when a candle touches it;
- otherwise at 3:15.

**What each table shows:** results are in R after 0.05% costs, with win %, average R and profit factor. The trades are also split into the first and second half of the period, so you can tell an edge from luck.

## Index: the liquidity sweep of yesterday's high, low and 50% (12 Dec 2026)

This setup comes from the owner's notes of Shubham Pundir's reel "Daily candle strategy". The reel shows yesterday's high, 50% and low and a sell setup confirmed by a 15-minute liquidity sweep, but not its exact rules. It is added to the 📈 Index screen with the usual rules for this method (`indexsetup.sweep_setups`):

- **Sell sweep:** a 15-minute candle that opened below PDH (or below the 50%, coming up from the lower half), went above it and closed back below it.
  - It is confirmed when a candle within the next hour closes below the sweep candle's low. The entry is at that close.
  - The stop is 0.1 ATR above the sweep's high.
  - T1 is the next level down that is at least 1R away (the 50%, then PDL). T2 is the level after that.
- **Buy sweep:** the mirror, at PDL and at the 50% coming down from the upper half.
- **When it doesn't count:**
  - A close back past the sweep's high (low for buys) means the sweep failed.
  - No follow-through within the hour means it expired.
  - If the next level is under 1R away, there is no trade.
- **Index rules:** these apply as for every setup: the stop counts only on a 5-minute close, odds, alerts, ATM option, no new trade after 3:00.
- **Backtest:** the Index backtest has a "Liquidity sweeps" row for it.

## Index: BOS + FVG golden pocket, and which setups fit the day (12 Dec 2026)

This setup comes from the owner's notes of Faizan Khan's reel "80-second FVG strategy" (`indexsetup.fvg_setups`, 5-minute candles):

1. **Break of structure (BOS):** a candle closes above the last swing high (below the last swing low for sells). Swing points use 2 candles each side, and yesterday's swings count.
2. **Fibonacci:** drawn from the leg's swing low to its high. The high keeps running until the pullback starts.
3. **Golden pocket:** a fair value gap inside the leg (candle 1's high below candle 3's low) must overlap the 0.618–0.65 retracement.

**The trade:**
- Entry at the 0.618 level when price pulls back to it.
- Stop 0.1 ATR past the FVG, counted on a 5-minute close.
- Target the leg's high, which must be at least 1.5R away.
- If a candle closes past the FVG (or past 0.786 when there is no FVG) before the fill, the setup is off.

**Which setups fit the day** (owner: "make sure which setup will fit on that day to trade"; `day_type` and `fits`). At 9:15 each index's day is classed using only what is known then:
- **Trend day likely:** yesterday's CPR is in the narrowest 30% of the last 20 sessions, or the index opened outside yesterday's range.
- **Range day likely:** the CPR is in the widest 30% and the gap is under 0.3%.
- **Normal day:** everything else.

Until the backtest has enough trades, a rule decides:
- On trend days, breakouts and momentum setups fit (level breakouts, crosses, noise momentum, HTF-KLB, BOS + FVG).
- On range days, reversals fit (liquidity sweeps).
- On normal days, every setup fits.

Once the Index backtest has 10 or more trades of a setup on that kind of day, its average result decides instead. The backtest card shows a "which setup fits which day" table.

A confirmed setup that doesn't fit the day becomes a skip, with the reason. The screen shows each day's type, its reasons, and which setups fit. Alerts carry the fit line. Every new index setup just needs a kind in `KIND_NAME` and `FAMILY` to go through the same check.

## Morning noise: nothing given before 10:00, and option entry, stoploss and target in every alert (12 Dec 2026)

**27 Dec 2026: the morning noise now ends at 9:45** (owner: "cut morning noise to 9.45 am ... let scanner provide trade
from 9.45 not 10"). `given.QUIET_UNTIL = (9, 45)`; everything below that says 10:00 now happens at 9:45: setups,
stock alerts, ★ Best and Meridian picks are held before 9:45 and given at 9:45 only if they held, from the 9:45 price.
The index noise-area momentum setup now checks from 9:45 (`indexsetup.NOISE_FIRST`) every 15 minutes: 9:45, 10:00,
10:15 … 14:30 (owner, 27 Dec 2026; was 10:00, 10:30 … 14:30).

The owner: "whichever setup fits on that particular day for index option buying I need an alert with trade details like
entry, stoploss and target, make sure that the trade should be given after morning noise is gone or simply there will
be more stoploss hits, same applies for stock options too".

- **The rule** (`given.after_noise`, `given.QUIET_UNTIL = (10, 0)`): nothing is given before 10:00. A setup that
  confirms earlier is held; at 10:00 it is given only if it held through the noise: no candle closed past its stop,
  T1 wasn't reached, the price isn't more than 0.6R past the entry (`given.CHASE`) nor within 0.3R of the stop
  (`given.CLOSE_TO_STOP`). Then the entry is the 10:00 price (same stop and targets); a setup confirming after 10:00
  is untouched. Change the time in `given.QUIET_UNTIL`.
- **📈 Index:** a setup confirmed before 10:00 shows as Watch ("given at 10:00 if it still holds"), then is given at
  10:00 (its row says it held through the noise) or skipped with the reason. The Index backtest goes through the same
  code, so its results include the rule. Only setups that fit the day are a Trade, and only those alert. The alert
  starts with the option to buy: `BUY NIFTY … CE · Entry ~ · Stoploss · Target (book half) · then T2`, then the index
  levels (stop on a 5-minute close), the odds and why it fits today.
- **⏰ 2D High:** the 9:25 signal is held to 10:00 (`openbreak.wait_noise`), then given from the 10:00 price with T1
  the same number of R away, or shown under "Did not hold through the morning noise". The backtest does the same and
  adds a row "Sector + vol, at 9:25 (no 10:00 wait)" to compare, with how many signals held.
- **Retest ✓ and HTF-KLB stock alerts:** held before 10:00 (`trade.noise_hold`), checked at 10:00 on the 15-minute
  candles (`trade.noise_release`) and sent only if they held, from the 10:00 price. Every stock alert (these, News
  and 2D High) now carries the option line `BUY <option> · Entry ~ · Stoploss · Target`.
- **📰 News retest alerts:** none before 10:00; at 10:00 the ones that confirmed earlier and held are sent.
- **★ Best:** before 10:00 the list is shown but nothing is given (a banner says so); at 10:00 the ones still on the
  list are given and logged.

Tests: `tests/test_noise.py`, `tests/test_openbreak.py` (MorningNoise), and the e2e checks.

## Odds, improved (14 Dec 2026)

The owner sent a ticket's odds (UNIONBANK: "Avoid", target first 22.1% vs 40% break-even, yet "Average +0.07R")
and said "This odds feature, improvise it".

- **After costs** (`odds.COST_PCT` 0.05% of the price a round trip, shown in R): the average is shown after costs
  and the grade goes by it ("the average trade loses after costs"). The replays that reach neither by 3:15 now say
  where they end on average, so the average and the target-first share no longer seem to disagree.
- **Other targets on the same replays** (`odds.other_targets`): each replay now runs to its stop or 3:15, so one set of
  replays answers 1R, 1.5R, 2R, 3R and your own target: first %, average after costs, grade. The best one is starred
  and a **Use** button puts it in the ticket and checks again; if none pays: "skip it, or wait for a better entry".
  All replays draw their candles up front, so touch and close stops (and every target) are compared on the same paths.
- **Real record**: a ticket opened from Retest ✓, HTF-KLB, News, ★ Best or 2D High shows what that setup did in
  its own backtest (`trade.setup_record`: the row for its level, e.g. "Swing L", else its side, else All), with a
  warning when it lost money. The replays only know the stock's moves, not the setup.
- **No stock alert when the odds say avoid** (`trade.odds_gate`): Retest ✓, HTF-KLB and News alerts are checked on
  5-minute candles first (Index and 2D High already were); the rest carry an odds line, and a better target when one pays more.

## Changing an order: checked before Dhan sees it (15 Dec 2026)

The owner: "Basic Validation Failed" from Dhan whenever they changed an order (an M&M put, switched to Market) or
trailed the stop-loss.

- `trade.modify_plan` checks a change first and says what's wrong in plain words: the order is no longer open, the
  quantity isn't a whole number of lots or is under what's filled, a Limit/SL with no price, an SL with no trigger,
  a buy stop-limit priced under its trigger (sell: over), a trigger already on the wrong side of the price.
- **Options: no bare Market change.** Market on an option goes as a limit 3% past the price (`MARKET_GAP`), which
  fills like market but never far away (the same rule the desk uses for option stops). The toast says so.
- **A triggered stop can't be moved:** once a stop-limit has triggered and waits to fill at its limit, Dhan doesn't
  allow moving its trigger. The − / + buttons and Modify now say so and point to Exit instead of sending it.
- A change Dhan still rejects is logged with exactly what was sent (`order_modify_failed` in the audit log), so the
  cause can be read from the droplet.

## No super orders: a plain entry, then the stop-loss and target as their own orders (15 Dec 2026)

The owner: new orders with a stop-loss didn't go through ("make sure that only to keep limit order not super order"),
and a stop placed at 82 with the price at 83 couldn't be moved to 84 when the price went to 85, nor back down after
the + button (super order stop-loss legs).

- The ticket never sends a super order now: the entry goes as a plain Limit (or Market) order. Its stop-loss and
  target are kept by the desk (`quick.Watcher`, the same one Quick trades use, now for buys and sells): once the
  entry fills, the stop-loss goes in as its own stop-limit order (limit 5% past the trigger), and once it has filled
  completely, the target as a limit order. When one fills, the desk cancels the other; a part fill shrinks the other;
  if the position is closed another way, both are cancelled (checked every 10 seconds). The Trailing jump box is gone.
- The stop is a normal stop order, so Positions' − / + move it either way, as long as it stays on the right side of
  the price. Super orders placed before this still show and move as before.

## Exit all positions removed (16 Dec 2026)

The owner: "I don't need this option". The Positions tab no longer has the "Exit all positions" button, and the
desk no longer answers `/api/exit-all`. Close positions one at a time from Positions.

## Price alerts on the chart (16 Dec 2026)

Owner: "whenever I place alert at particular price it should alert me by notification through app".

- Open any chart and tap **🔔 Price alert**. The box opens at the price now; type a price or tap the chart at the
  price you want, add a note if you like, and tap **Set alert**.
- Above the price now, the alert waits for the price to rise to it; below, to fall to it. The first live price at or
  past it sends one phone notification ("🔔 SBIN ≥ ₹810.00"); tapping it opens that chart.
- Waiting alerts show as a dashed orange line on the chart and in a list under it (✕ removes one). Every alert, on
  every instrument, is also listed in Account → Notifications. Sent alerts stay listed (greyed) for two days.
- The server keeps the prices of instruments with a waiting alert coming in and checks them every 2 seconds, so
  alerts work with the app closed. Turn notifications on in Account → Notifications; "Price alerts you set on a
  chart" there switches them off. Up to 100 waiting alerts. Kept in `price_alerts.json` in the data folder
  (`pricealert.py`).

## Trade updates every 5 minutes (17 Dec 2026)

Owner: "Whenever I take trade … send me price updates of the stock or index option taken through notifications every
5 min of different sound … the buy price current price and current pnl".

- The desk reads your open positions from the broker (Dhan or Zerodha) every 30 seconds, so any trade you take is known,
  whether placed from the desk, the broker's app or the auto-trader.
- While a trade is open, every 5 minutes on the clock (9:20, 9:25 …) the phone gets one notification, e.g.
  "NIFTY 23 DEC 24500 CALL: ₹937.50" with "Bought 75 @ ₹82.50 · now ₹95.00 · P&L ₹937.50 (+15.2%)". With several
  open trades, one line each and the total; the day's P&L with closed trades is added when it differs.
- Market hours only (9:15–3:30; MCX until 11:30 PM), weekdays. The first update comes at the next 5-minute mark after
  the trade opens (the fill alert covers the moment itself).
- Each update replaces the last one on the phone instead of piling up, and still sounds. On Android it buzzes in its
  own pattern (short-short-long). A web app can't choose its own notification sound: the sound is the one the phone
  uses for this app's notifications (Android lets you change it in the notification settings for the site; iPhone uses
  its standard sound and doesn't take a buzz pattern).
- Account → Notifications: "Trade updates" switch, "Trade updates every (minutes)" (1–60, default 5) and
  "Send one now". Updates aren't kept in the Last alerts list (they'd fill it).

## Automatic Dhan login with PIN + TOTP (21 Dec 2026)

**One token per account (23 Dec 2026):** at 9:22 the desk showed "808 Authentication Failed" again. A second app on the
droplet, the Gemini-made scanner (`dhan-scanner.service`, `/opt/dhan-live-scanner`), could make its own token with
the PIN + TOTP, and each token it made cancelled the desk's. At the owner's request, the updater
(`retire_gemini_scanner` in `deploy/update.sh`) stops it and removes its service and folder (its `.env` held the PIN and
TOTP key), then restarts the desk. It does nothing once the scanner is gone. Only this desk should log in to Dhan; the
OrderBlock scanner borrows its token.

25 Dec 2026: on the droplet that scanner wasn't installed as `dhan-scanner`, so the updater now finds it by its files
(a folder with `token_manager.py` that calls `generateAccessToken`, next to `index_scanner.py` or `scanner.py`, under
`/opt`, `/root`, `/home`, `/srv`, `/var/www` or `/usr/local`; this desk's checkouts are skipped). It removes every
systemd unit that names the folder, running processes started from it, its cron lines and pm2 entries, then the
folder itself. What it removed is written to `/var/lib/meridian-trade/gemini-removed.txt` and shown under Account →
Dhan login. If something else keeps cancelling the token (3 times in 2 hours), the desk logs in again each time and
sends one alert a day: "Another app is using your Dhan login".

Owner, Monday 9:02: the desk showed "Dhan rejected the access token … 808 Authentication Failed" and had no prices.
Renewing only works while a token is still valid, and Dhan can stop accepting a token at any time (for example when
a new one is made on web.dhan.co). Chosen fix: the desk logs in again by itself.

- Account → Dhan login → **Automatic login**: enter the Dhan PIN and the authenticator's **TOTP setup key**, then tap
  "Turn on & log in now". The desk logs in once to check them, and saves them only if Dhan accepts.
- The setup key is the text that Dhan shows with the QR code when TOTP is set up. Add it to the authenticator app as
  usual and paste the same key here.
- How the desk gets a new token: Dhan's `POST https://auth.dhan.co/app/generateAccessToken` with the client ID, PIN
  and the current 6-digit code. The desk works the code out from the setup key (`dhan.totp`, RFC 6238). The new token
  lasts 24 hours.
- When it logs in by itself:
  - **Straight away**, when Dhan rejects the token: any call that gets DH-901 wakes the token check.
  - When the token has run out.
  - In the token's last hour. Dhan doesn't renew tokens made this way ("Renewal of token not allowed for this token
    type", owner 22 Dec 2026), so with automatic login on the desk doesn't try to renew; it logs in again instead.
    With it off, a token that can't be renewed is asked once, and Account says until when it works.
  - At the 8:45-9:10 check, when the token would run out before 3:45 PM: a fresh one then, not mid-session.
  - When there's no token at all.
  - Also, every weekday between 8:45 and 9:10, the desk asks Dhan once whether the token still works, so this
    happens before the market opens.
- After each new login, the screener (Meridian) gets the new token straight away, and the live price stream
  reconnects with it.
- Safety:
  - At most one try every 2 minutes, and never twice with the same 6-digit code.
  - If Dhan refuses the PIN or code, the desk stops trying until they are saved again, because repeated wrong PINs
    can lock the account. It sends a phone alert (Notifications → "Dhan login problems").
  - Without automatic login, the desk sends one alert per token when Dhan stops accepting it.
- Where they're kept: the PIN and key (`dhan_pin`, `dhan_totp`) live only in `settings.json` on the server (mode 600,
  not in git). They are never sent back to the app or written to the order log; Dhan's error text has the PIN masked.
  "Turn off" deletes them.
- Account screen: opening it could start two loads, and the later one redrew over whatever was being typed. Now only
  the latest load draws, and text typed in the login boxes is kept across a redraw.
- Fixed: the 2D High alert step crashed on a stock whose candles couldn't be read (`KeyError: 'verdict'`).
- Demo: the pretend Dhan accepts PIN `1234` with setup key `JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP`. `POST /mock/reject`
  makes it refuse every token handed out so far.

## Meridian intraday picks as app alerts (19 Dec 2026)

Owner: INDIGO showed "Triggered" on the Intraday list and no alert came. They chose: alerts in this app, and an
alert when the entry triggers too.

- Every minute in market hours the desk reads Meridian's Intraday list (Screener → Intraday) and sends:
  - **Meridian pick: INDIGO ▲ BUY** when a pick is given: entry, SL, T1/T2, "take it only when the price crosses the
    entry", the option to buy (entry, SL, T1, lot), the scanner's score and "against NIFTY" if so;
  - **Meridian triggered: INDIGO ▲ BUY** when its entry is crossed, with the same levels and option.
- Each once a day per stock and side, remembered across restarts. A pick that has already finished (stop, target,
  cancelled, closed) is not sent. Weekdays 9:15–3:30 only, and nothing before 10:00 (morning noise): a pick still
  open at 10:00 is sent then.
- Tapping it opens Screener → Intraday on that stock, highlighted.
- Account → Notifications: "Meridian intraday picks" switch (on).
- Meridian's own phone alerts (ntfy) now also go out at the pick and the trigger again, plus "✅ Retest done" when the
  entry is retested and holds. Its "Only after a proper retest" setting is now off unless turned on (see `_scanner`).
- Only on the Dhan desk with the scanner linked; the Zerodha desk has no scanner.

## Scans on stock and index futures (18 Dec 2026)

Owner: "use index futures and stock futures instead of equity and index itself".

- **Stock scans** (HTF-KLB, Retest, sector surges, Scan now, News levels, the 2-day-high opening breakout, ★ Best) read
  each F&O stock's nearest futures contract (expiry today or later): 15- and 1-minute candles, previous-day high/low
  from the futures' own sessions. A stock without futures falls back to the stock. The "with NIFTY" check reads NIFTY
  futures. Rows carry the futures' key, so a row's chart, live price, odds, follow-up and **Trade** button are the
  futures (a futures ticket: one lot is a big position).
- **Index setups** (NIFTY / BANK NIFTY) and their backtest read the index futures; the cards say "NIFTY 50 futures".
  Index option levels use distances (risk and moves × delta), so they're unchanged.
- **Stock options from futures levels:** `best_option(..., key)` measures from the futures' price and picks strikes at
  the entry less the futures' premium over the stock.
- **Meridian rows:** intraday rows get the futures key (`scan_key`); swing rows keep the stock (`swing_key_of=stock_key`),
  as Meridian's swing list stays on the stock (see `_scanner/README.md`).
- Still on the stock / index: the Market tab snapshot (gainers, losers, 52-week highs; the OI build-up now uses the
  futures' own price change), the auto-trader and the ticket you open from the watchlist.

Swing rows from Meridian (19 Dec 2026) carry the futures contract they were picked on (`fut_id`): `swing_key` gives
that contract's key (often next month's near expiry), else the stock for trades picked before.

## HTF-KLB: the day's best 4 a side (27 Dec 2026)

Owner: "HTF KLB trades should be only 3-4 best trades per day on either side".

- A day's HTF-KLB **picks** are at most 4 buys and 4 sells (`movers.KLB_PER_SIDE`). Signals are taken in the order
  they come, and each must:
  - score 60 or more (`KLB_PICK_MIN`)
  - not already be 1R past its entry when it comes
- A pick keeps its place for the day. A later, better signal doesn't push it out, because that trade may already be
  taken.
- Only picks ring the phone and go to ★ Best.
- The HTF-KLB list shows the picks ("Pick 2/4"). **All signals** shows everything as before.
- The HTF-KLB bot keeps its own limit of 2 trades a day.
