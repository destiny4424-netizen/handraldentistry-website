# Index Options Lab (NIFTY and BANK NIFTY options)

An app of its own, separate from Meridian (`_scanner/`), for index options:

- **NIFTY**: weekly expiry (every Tuesday since Sep 2025), strikes 50 apart.
- **BANK NIFTY**: monthly expiry only (last Tuesday of the month since Sep 2025; NSE dropped its weekly in Nov 2024),
  strikes 100 apart.

Switch between them at the top of the page. It never places orders.

## What it shows
- **Positions** (large print), **Stocks**, **Order flow**, **Paper account**, **Backtest**.
  The Live map and Trade plans tabs were removed at the owner's request (the old plans are no longer traded); their
  server data (`/api/lab`, `/api/quotes`, `/api/signals`, `/api/btst`) still exists for the Price lab and tests.
- **Backtest**
  - Replays those plans on Dhan's expired options (`/charts/rollingoption`: 5-minute candles of ATM−10 … ATM+10
    with OI, IV and spot; `expiryFlag` WEEK for NIFTY, MONTH for BANK NIFTY), over the last 200 sessions (20–400).
  - Results per lot after costs, with time-stop and hold-to-expiry variants.
  - The first run downloads about 500 requests per index (a few minutes); later runs only fetch new days.
- **Price lab, Strategy builder, The math:** Black-Scholes step by step, payoffs, and plain-English notes.

Probabilities are model probabilities (lognormal), not predictions.

## The index day setup (`daysetup.py`): the only index setup traded
The owner asked for one setup built from what is known about intraday index trading, replacing all the earlier ones.
Since this change the paper account and the phone alerts trade **only this setup** on NIFTY and BANK NIFTY. The four
option-wall setups, sell on rise / buy on dip and BTST / STBT entries are switched off (`LEGACY_INDEX = False` in
`server.py`); their code and tests stay, and an open BTST still
gets its morning exit. Stocks are unchanged.

**What the evidence says (and what it doesn't):**
- Intraday momentum in index futures is the best-documented effect: Zarattini, Aziz and Barbon, "Beat the Market: An
  Effective Intraday Momentum Strategy for S&P500 ETF (SPY)" (Swiss Finance Institute, 2024) — a move out of the day's
  "noise area" tends to continue; Gao, Han, Li and Zhou (Journal of Financial Economics, 2018) — the first half hour
  predicts the last; a NIFTY 50 study found the same for its first 20 minutes.
- Opening-range breakouts have a gross edge, but replications on indices lost most of it to costs; a 2026 study of 14
  signal families on micro Nasdaq futures found none survived costs. So costs are in every number here.
- Order blocks and liquidity sweeps (ICT / SMC, Wyckoff's spring and upthrust, Raschke's Turtle Soup) have no published
  test showing an edge; a placebo test found order blocks no better than random levels. They are tested here as
  variants, not traded on faith.
- The price-action books (Brooks, Volman, Dalton's Market Profile) agree: on a trend day trade with the trend and stay in
  while it holds. The setup does that.

**The rules** (5-minute index candles from Dhan):
- **Noise area:** σ(t) = the average move from the open to time t over the last 14 sessions. Upper boundary =
  max(open, yesterday's close) × (1 + σ); lower = min(open, yesterday's close) × (1 − σ).
- **Entry:** on the candles closing at 10:00, 10:30 … 14:30. A close above the upper boundary buys the at-the-money
  call, below the lower buys the put. The option is of the nearest expiry that isn't today. One position at a time,
  at most two a day.
- **Stop:** fixed at entry, one noise width past the boundary, on any 5-minute close.
- **Exit:** no target. Out when a half-hour close falls back inside the area or across the day's average price (the
  index has no volume, so the average typical price stands in for VWAP); else at 15:15.
- **Size:** the paper account's risk rules, with the loss per lot taken as half the index distance to the stop (an
  at-the-money option moves about half as much as the index) plus costs.

**Testing it:** Backtest tab → "The index day setup" → Run test (per index). It downloads the index's 5-minute candles
from Dhan (cached), replays the setup and four variants side by side (trend exit every 5 minutes; only with the first
half hour; liquidity sweep; order-block pullback), per futures lot after costs. The bar set **before** testing: 60+
trades, profit factor 1.3+, no losing year; then four weeks on the paper account before any real money. Demo data is a
random walk and correctly shows no edge.

**Target or no target?** The Backtest tab runs the setup two more ways on the same data: with a fixed target at 2 × the
risk (`t2r`), and with the stop moved to the entry price once the trade has been 1 × the risk in profit (`be`). Every
backtest trade shows how far it was in profit on the way ("best on the way", in units of its risk), and the verdict says how
many losers were 1 × the risk up first and gave it back. The paper accounts record the same for live trades: the best
option price seen at the 5-minute marks while the trade was open, shown on closed trades in Positions and the Paper tab.

## Option selling (`optionsell.py`): short strangle on range days
A second index paper account, **Option selling** (Paper account tab → Option selling; ₹10 lakh to start), sells options
with the rules below. Positions shows its legs as SELL; the phone says `SOLD SHORT 1 lot NIFTY 26300 CE @ ₹40.00` and
`BOUGHT BACK … · +₹1,350`.
- **Why it can work:** options usually price in a bigger move than the index then makes (IV above realised volatility).
  **How it goes wrong:** many small wins, then a day that runs through the stops. The rules pick the days, cut the
  losing side early and size for the bad day.
- **When:** not on expiry day, RBI or Budget days; only when the at-the-money IV is above the last 20 days' realised
  volatility; the open within one normal day's move of yesterday's close; and at 9:45 the index still inside the day's
  noise area (`daysetup.py`).
- **Entry (9:45 close):** sell one call and one put of the nearest expiry, each the first strike out with delta 0.17 or
  less and at least the rest of the day's 1σ move away.
- **Exits:** a leg is bought back when its premium closes at 2× the sale price, or when the index closes outside the
  noise area on its side (a trend day: the day setup's buy is the seller's exit); both legs if together they have lost
  the whole credit; the rest at 15:15. Never overnight. Stop exits are charged 5% extra in the backtest (a fast market).
- **Size:** margin, estimated at 10% of the contract value a lot, counts as capital in use (75% allowed); each leg gets
  half the daily loss allowance at its stop; and lots are capped so that a jump of 3 normal days' moves through both legs
  costs at most 10% of the account (else it is skipped as too big for the stress test).
- **Backtest:** Backtest tab → "Option selling". It replays the setup on Dhan's expired options (the same download as
  the main backtest) beside the common 9:20 straddle (25% stop per leg), the setup without the breakout exit, and the
  setup hedged with options 4 strikes further out. Per lot after costs, counted per day: worst day, worst week, worst
  ten days, by quarter, stops that filled past their price, and why days were skipped. Bar set before testing: 60+ days,
  profit factor 1.3+, worst day per lot inside the daily loss limit, no losing quarter. 5-minute candles hide spikes
  inside the candle, so real stops will fill worse than this.

## Editing and deleting backtest strategies (`btconfig.py`)
Every strategy in the Backtest tab has **✎ Edit** and **🗑 Delete**:
- **Edit** opens its main numbers (stops, targets, entry times, trades a day …; each strategy's list is in `btconfig.py`, with
  limits). Saved on the server (`settings.json`, `bt_params`) and used from the next run; results show "Run with your edits".
  **Back to the original** clears them. Edits change backtests only: an edited run loads a private copy of the strategy's
  module, so the live alerts and paper accounts keep the rules as written.
- **Delete** removes the strategy from the tab and deletes its saved results and edits (`bt_hidden`). Deleting the day setup
  or option selling doesn't stop their live alerts or paper trades. **Deleted strategies** at the bottom of the tab restores it.

## YouTube strategy test (`videotest.py`)
At the bottom of the Backtest tab. It tests the NIFTY rules from Booming Bulls' video "My High Accuracy Gold Trading Strategy"
(the part from 33:30) on NIFTY's 5-minute index candles from Dhan (`/charts/intraday`, 85 days a request, kept in
`history/NIFTY-index`). The video gives the rules only by example; these are the exact numbers used:
- **Levels:** yesterday's high (PDH) and low (PDL). Buy above PDH, sell below PDL ("buy higher, sell lower").
- **Opening drive:** the day opens past the level and one of the first three candles is strong (body ≥ 60% of the range,
  range ≥ yesterday's average candle, a new high of the day). Enter on its close.
- **Touch, pull back, break:** the day opens on the near side; a candle comes within 10 points of the level, price pulls
  back 15 points from the high since then, and a candle closes past both the level and that high.
- **Retest:** after a close past the level, a candle comes back to within 10 points of it and closes past it again.
- **Exits:** stop 30 points, target 60 (1:2), also tested at 45 (1:1.5); a candle that reaches both counts as the stop.
  At most two trades a day, one at a time, entries until 14:30, out by 15:15.
- **Results** per NIFTY futures lot after costs (₹20 an order, 0.02% STT on the sell, exchange, SEBI, GST, stamp, and
  1 point of slippage each way), by entry, by year, with the longest losing run. Option buying isn't modelled.

## Instagram strategy test: the "5 EMA Short" (`ema5.py`)
At the bottom of the Backtest tab, for the index chosen at the top. From strategic.trader_'s reel (182 F&O stocks, May 2024 –
Jun 2026: +₹9,591 with the basic rules, +₹7,07,302 with "4 extra rules" it doesn't name, 39% winners). Tested on the index's
own 5-minute candles from Dhan (the same cache as the day setup):
- **Alert:** two or more green candles fully above the 5 EMA (carried on from day to day), then a red candle closing above it.
- **Entry:** sell when one of the next two candles trades below the alert candle's low (at that low, or at the open on a gap).
  Entries 9:20 to 14:55, one trade at a time, at most 5 a day.
- **Stop-loss** the alert candle's high; **target** 2 × the risk (the reel gives none; 3 × also tested); out by 15:15. A
  candle that reaches both, or an entry candle that reaches the stop, counts as the stop.
- Two more rows are our own guess at a filter (shorts only when the close is under the day's average price), not the
  reel's secret rules.
- **Results** per futures lot after costs, and sized like the reel (₹2,000 risked a trade, after costs).

## My strategies (`custom.py`, `pdfread.py`): build your own, or let Claude read a PDF
At the top of the Backtest tab, switch from **Built-in strategies** to **My strategies**.
- **＋ New strategy** opens the builder:
  - **Candle size** 5, 10, 15, 30 or 60 minutes (made from the index's 5-minute candles), and **trades**: buy only, sell
    only, or both. With both, the rules are written for the buy and sells use the mirror image (above ↔ below, high ↔ low,
    green ↔ red, crosses up ↔ down, RSI 60 ↔ 40).
  - **Entry rules**, all of which must hold on the closed signal candle (up to 12), picked from four groups:
    - **Moving averages** (EMA or SMA): price vs an average (close, or the whole candle); one crossing another (on this
      candle or within the last N); averages lined up (e.g. 9 > 21 > 50); an average rising / falling.
    - **Levels:** breakout of the previous day's high / low / close, the previous week's high / low, classic pivots
      (P, R1, R2, S1, S2) and the CPR (top / bottom) from the previous day, the opening range (any number of minutes),
      the day's high / low so far, or the last N candles' high / low (a fresh break, or already past it, with a buffer);
      **Fibonacci** retracement (0.236 to 0.786, or the 0.5–0.618 golden zone) of the previous day's range, the day's
      range so far or the last N candles' swing (the leg must run the right way), bouncing off it or holding past it;
      **VWAP** (closes above / below, crosses it, or touches it and closes back); gap up / down at the open.
    - **Indicators:** RSI; MACD (line vs signal, crossing it, vs zero, crossing zero, histogram rising); Supertrend (up /
      down, or just flipped); Bollinger Bands (close outside a band, touch a band and close back inside, past the
      middle band, squeeze); Stochastic (%K vs a level, or crossing %D, optionally from below 20 / above 80); ADX (above /
      below a value, with +DI vs −DI); volume spike (× the average of the last N candles).
    - **Patterns:** candlesticks (engulfing, hammer / pin bar / shooting star, morning / evening star, piercing line /
      dark cloud, three soldiers / crows, inside bar breakout, marubozu, tweezer bottom / top, doji); chart patterns
      (double bottom / top with a close past the neckline, range (box) breakout, triangle breakout, flag breakout,
      higher highs and higher lows); candle colour and body size; N candles of one colour in a row.
    Chart patterns use confirmed swing points (two candles each side). The index has no volume, so there VWAP is the
    day's average typical price and volume rules are skipped (the verdict says so); on stocks both use Dhan's volume.
  - **Entry** at the signal candle's close, or when one of the next N candles breaks its high (low for a sell); the time
    window for signals.
  - **Stop-loss** in points, % of price, × ATR 14, past the signal candle, past the last N candles' swing, or past an EMA
    (with a buffer); trades whose risk is under / over a size can be skipped.
  - **Target** × risk, points, % or none; stop to entry once some R up; a trailing exit (a close back across an EMA, a stop
    that follows the previous candle, or Supertrend (10, 3) turning against the trade); square-off time; trades a day (one at a time).
- **📄 From a PDF:** choose a PDF (up to 15 MB) and/or describe the setup in words, then **Read with Claude**. Claude reads the
  text, charts and tables and answers with the setup in the builder's blocks, a short summary, what it had to assume, and
  what can't be tested on the index (volume, open interest, news, stock picking). Its answer is checked, then opens in the
  builder to review before saving. Usually 1-3 minutes.
  - **Claude key (🔑):** an API key from console.anthropic.com, saved on the server (never shown again); otherwise
    **the same key as Video Notes**: the updater copies Video Notes' key into this app's data folder
    (`claude-key.shared`, readable only by the app) and keeps it in step every 5 minutes; else `ANTHROPIC_API_KEY`. Anyone with the app's address
    can use the saved key to read PDFs (not see it).
  - The updater installs the `anthropic` package in `/opt/index-options/venv` by itself. Until that is ready (or if it
    fails), the app uses the copy Video Notes already has in `/opt/video-notes/venv`. If neither works, the message
    says why.
- **🎬 From Video Notes** (same panel, `GET /api/videonotes`, `POST /api/custom/read {video}`): pick a video's notes or a
  playlist's guide from the Video Notes app and Claude reads them like a PDF, with no PDF or copying. The server reads
  them from Video Notes on the same droplet (`OPT_VIDEO_NOTES`, default `http://127.0.0.1:3100`). A playlist sends its guide
  followed by each video's notes (up to 150,000 characters). If the notes teach more than one setup, Claude takes the one
  taught most fully and names the others under "can't be tested". The **📈 Backtest** button in Video Notes opens this
  app at `/?tab=bt&video=job:<id>` (or `playlist:<id>`), which goes to My strategies and starts the reading by itself.
  The strategy's source shows "Video Notes: <title>".
- Each strategy card: **Run** on the index chosen at the top, **✎ Edit** (saving changed rules clears the old results),
  **⧉ Copy**, **🗑 Delete**. Results per futures lot after costs (brokerage, STT, charges, 1 point of slippage each way):
  buys and sells apart, equity curve, by year, every trade with its best point on the way. A candle that reaches both the stop
  and the target counts as the stop. Indicators carry on from day to day.
- **On stocks (intraday shares):** each card also runs the same rules on up to 10 NSE stocks (`POST /api/custom
  {action: "run_stocks", id, symbols: "RELIANCE, TCS", capital, sessions}`), on each stock's own 5-minute candles from Dhan
  (`NSE_EQ`, cached in `history/<SYMBOL>-eq/`). Every trade buys (or shorts) as many shares as the ₹ amount a trade buys,
  with the Stocks tab's MIS costs (`stocks.equity_costs`). The result shows all trades, buys and sells, each stock apart,
  the curve, by year and every trade with its stock and shares. It is kept apart from the index result. The last stocks
  and amount are remembered. Symbols are checked against Dhan's instrument list (a few well-known names in demo mode).
  Sizes in points (stop, buffer, target, risk limits) mean ₹ a share on a stock, so the verdict warns when a strategy
  uses them: % or × ATR suit a list of stocks better.
- Saved in `strategies.json` in the data folder; results in `custom-<id>-<index>.json`. Tests only: no orders, no alerts.

## Phone app and trade alerts
- **Install it like the Trading Desk:** on iPhone, open the app's address in Safari, tap Share → **Add to Home Screen**.
  The gold bell-curve icon then sits beside the Handral Desk icon. The app opens full-screen from it.
- **Turn on alerts** in the home-screen app: 🔔 → **Turn on alerts**, allow notifications, then choose NIFTY, BANK NIFTY or
  both. Notifications reach the phone even when the app is closed. On iPhone this needs iOS 16.4 or later and only works
  from the home-screen icon, not from Safari.
- **When alerts come:** just after each 5-minute candle closes (9:20 … 15:30, Mon–Fri), the server reads both option
  chains and the index candles and runs the index day setup on them (`daysetup.py`). The phone only hears what the paper
  accounts actually did, in plain words, with no reasoning:
  - **Entry:** `BOUGHT 5 lots NIFTY 26000 CE @ ₹120.50`, then `Stop NIFTY 25,940 (fixed) · Target open`.
  - **Exit:** `SOLD 5 lots NIFTY 26000 CE @ ₹150.00 · +₹11,050`, then why (stopped out, trend over, closed at 15:15).
  - **Stocks:** the option and the shares bought or sold and the fixed stop, then the total at the exit.
  - **Daily loss limit:** `Index options: daily loss limit hit` · everything closed, no new trades today.
  - A signal the paper account doesn't take (no risk left, capital in use, …) sends nothing. It is still kept, with its
    reasons, in the server's alert history.
  - Each trade is announced once, even if the server restarts. Tapping a notification opens the Paper account tab.
- **Today's trades** of the index day setup are listed on the Backtest tab's day-setup panel.
- **Limits:**
  - Alerts follow the plan as written: no time stop and no partial booking.
  - The walls are read from the 9:25 candle, so the app must be running from the open.
  - On a holiday the price doesn't move, so nothing fires.

## BTST / STBT (overnight)
A sixth setup, in `btst.py`, replayed in the Backtest tab (no longer traded live):
- **Buy a call (BTST)** after a strong close, or **a put (STBT)** after a weak one, at the 15:20 price, when every check on
  the 15:15 candle passes:
  - **Both directions:**
    - a trend day (range ≥ 0.6 × the day's expected move);
    - options not expensive (ATM IV ≤ realised volatility + 1);
    - not a Friday or the day before a holiday;
    - an expiry at least 5 days away.
  - **Call:**
    - close in the top 20% of the day and above the day's average price;
    - above today's call wall or yesterday's high;
    - in the last hour, near-the-money put open interest added more than call open interest, and PCR rising.
  - **Put:** the mirror.
- **The option:** one strike in the money, or at the money when the index closes exactly on a strike, of the nearest expiry
  at least 5 days away (NIFTY on Monday: next week's; BANK NIFTY in the final week: next month's). Why 5 days: holding
  overnight costs about 30% of an ATM premium with one day left, 11% with five, 7% with eight, and up to 23% over a weekend.
- **Size:** the premium lost if the index gaps one overnight standard deviation against the trade.
- **Next day:** sold at once on a 5-minute close more than half an overnight standard deviation back through the
  entry close (the fixed stop), or when the reading
  of next day's candles says the move is over (see Exits below), otherwise at 15:15.
- **Alerts and paper account:** an entry alert at about 15:20 and an exit alert the next day. The paper account takes both,
  and its stale-position rule leaves overnight trades alone.
- **The checklist:** shown live from the 14:15 candle ("if it closed now") and final at 15:20.
- **Saved:** the open position is kept in `btst.json`, so a restart doesn't lose it.
- **Backtest limit:** the expired-options data holds only the nearest expiry, so nights when it is under 5 days away can't
  be tested. They are counted and shown.

## Risk rules (every paper account)
The owner's rules, in `paper.py`, for the index options, shares and stock options accounts alike. Each can be changed
per account (Paper account and Stocks tabs).
- **Capital:** at most 75% of the account's equity (50% until Dec 2026, raised at the owner's request) is tied up in open positions: the premium paid for options, the full
  value for shares. There is no intraday leverage.
- **Daily loss:** the day's limit is 2% of the equity at the start of the day. When the day's P&L (booked + open, at
  live prices, checked every 30 seconds in market hours and after every 5-minute candle) reaches it:
  - every open position in that account is closed;
  - nothing new is taken until the next day;
  - an alert says so.
- **Size:** quantity = the daily loss still available ÷ the trade's loss per lot (per share) at its stop, then capped by
  the capital rule. Available = the limit, less today's booked losses, less the stop-loss risk of trades already open.
  So a single stop-out can use the whole day's limit, and a second trade only gets what is left.
- **Exits: fixed stop, no target, the trade read after entry (every trade, every segment).** The stop is set at entry
  and never moved. There is no target and no reward:risk rule. Instead each new candle after entry is read
  (`exitread.py`) and the trade is closed on the first sign that the move is over, without waiting for 15:15:
  - **Higher low broken** (lower high for a sell): once the trade is half its risk in profit, a close below the last
    swing low of the closes since entry.
  - **Sharp reversal candle:** while in profit, one candle against the trade at least 2× the usual candle size.
  - **Rejected at the wall:** price reached the option wall in its way (call wall for a buy, put wall for a sell) and
    closed back more than the buffer away from it.
  - **Option writers building against it:** over the last 3 candles, near-the-money call OI added minus put OI added
    (for a buy; the mirror for a sell) is at least 8% of the OI there, while price makes no new best.
  - Otherwise the fixed stop, and 15:15 as the last resort.

  Where it runs:
  - **Index options:** on every 5-minute candle and its option chain (`replay_buys(open_target=True, reading=True)`), so
    the live alerts and the backtest use the same code. The Backtest tab shows this "read after entry" rule first, next to
    "open target to 15:15", the old planned target and the 20-minute time stop, so you can compare them on real data.
  - **Stocks (shares and stock options):** on every new 15-minute candle of the stock, with the stock's option chain
    (walls and near-the-money OI); the stop and 15:15 are checked on live prices every 30 seconds.
  - **BTST/STBT:** on next day's 5-minute candles and chain (no wall rule); stop = a close back through the entry close.
  - The exit notification says why, e.g. `Trend broken: closed 26,105, below the last higher low 26,120`.
- **The day's trend (index options, the live rule; `day_trend` in `optionbacktest.py`):** the four wall setups used to
  fire in both directions, so on a trending day the one against the trend (e.g. a call bought off the put wall on a
  falling day) was stopped out, and the trade with the trend was sold on its first rally. Now:
  - **Trend:** down = the day's average price (TWAP of 5-minute closes from 9:15) is falling over the last 30 minutes,
    the day has closed below its opening range (the 9:20–9:45 closes), and price hasn't taken back the opening range's
    high. Up is the mirror. Anything else is a range day, where all four setups run as before.
  - **No setup against the trend:** on a down day no calls are bought; on an up day no puts.
  - **Sell on rise / buy on dip** (`replay_pullbacks`): on a down day, a rally of at least one buffer that reaches the
    day's average, then a close that turns back down below the average (and, with the volatility guard, a second close
    that keeps going) -> buy a put. Stop one buffer above the rally's high. At most two a side a day. Up days: the mirror
    with calls.
  - **A trade with the trend is not sold into a rally:** instead of the "lower high broken" rule it is closed only on a
    close back across the day's average by more than a buffer ("trend over"), a sharp reversal candle, the option
    writers building against it, its fixed stop or 15:15.
  - The Backtest tab shows "With the trend + sell on rise (live rule)" first, next to "No trend filter".
- **Volatility guard (entries and stops):** entering on the first touch with a tight stop got stopped out by ordinary
  swings when the market was jumpy, so:
  - **Index options** (`calm_entry` in `optionbacktest.py`): no entry on a candle closing before 9:50; a trigger needs a
    second 5-minute close still beyond the entry level (the entry is that close); "noise" = the average 5-minute move of
    the last 30 minutes, "normal" = the day's expected move per 5-minute candle; at 2.5× normal or more nothing new is
    taken; the stop is at least 2.5 × the noise from the entry (the wall's stop if that is further).
  - **Stocks** (`calm_stop` in `stocks.py`): no entry when the last hour's 15-minute candles average 2× the stock's
    usual ATR or more; the stop is at least 1 × ATR(14) from the entry (the retest's stop if that is further).
  - **BTST/STBT:** the stop is half an overnight standard deviation beyond the entry close, not on it.
  - Sizing is from the stop, so a wider stop means fewer lots (shares) and the same rupee risk.
  - The Backtest tab shows "Volatility guard + read (live rule)" first, next to "Read, no guard", so the two can be
    compared on real data.
- **Expiry day** (NIFTY every Tuesday, BANK NIFTY the last Tuesday of the month; a holiday moves it a day earlier):
  - **Index options:** the option bought is the one expiring that afternoon. It loses value every hour and swings hard,
    so on that day new entries stop at the 13:30 close (not 14:35), and a trade that hasn't moved one buffer its way
    within 20 minutes is closed ("no move on expiry day") instead of sitting there decaying. The fixed stop, the
    reading after entry and 15:15 still apply. The Backtest tab reports the live rule on expiry days and on other days
    separately, so you can see whether expiry days pay.
  - **Stock options:** an option that expires that day is never bought; the shares trade still goes ahead.
  - **BTST/STBT:** already never holds an expiry under 5 days away overnight.
- **Skipped trades** are listed with the reason. "Today's risk" on each account shows the loss limit, the day's P&L, the
  risk in open trades, what's left, and the capital in use.

## Positions tab (like Dhan's)
The app opens on **Positions**: everything the paper accounts hold or did today, in one place.
- **Today's P&L** at the top: the total, open and booked, trades closed and won, and one box per account (index options,
  shares, stock options) with its P&L and its daily loss limit (or "stopped for today").
- **Open / Closed / Not taken**, one list each:
  - **Open:** each position on one row: name, BUY/SELL, quantity, account, time in, P&L, live price, then average, stop
    (target shows "open"). Tapping a row opens the tab its trade plan is on.
  - **Closed:** today's closed trades with buy and sell prices, P&L and why (stop, 15:15, …).
  - **Not taken:** today's signals the accounts skipped, with the reason.
- The header pill ("● 2 open · +₹21,158") opens Positions from any tab. Notifications open it too.
- `GET /api/positions` gives all of it every 10 seconds, with live prices (`quotes()` for index options, `stock_quote()`
  for shares and stock options). It lists every open position in every book, including any the stock engine lost track
  of, so nothing can sit open unseen.

## Intraday stocks (shares and stock options)
`stocks.py`, on the **Stocks** tab.
- **Candidates:** Meridian's intraday breakout picks. The Options Lab reads `trades-YYYY-MM-DD.json` in Meridian's data
  folder (read-only; same system user).
- **Entry: the trading desk's retest setup, not Meridian's trigger.** `retest.py` is a copy of the desk's Retest tab
  (`_trade/retest.py`, with the scanner's key levels built in; the desk's own tests run on it). It runs on the stock's
  15-minute candles, read from Dhan once per candle for the picked stocks only:
  1. **break:** a candle closes beyond the key level (a wick doesn't count);
  2. **retest:** within 2 hours price comes back to the level, and no candle closes back through it;
  3. **confirm:** a later candle closes beyond the retest candle's high (low, for a sell).

  A close back through the level is a fake-out; no pullback within 2 hours means it ran away (not chased). A confirmation
  is traded only if seen within 15 minutes of its candle closing, and none after 14:45. The Stocks tab shows each pick's
  retest state.
- **Checklist,** on the retest's entry and stop; every check must pass:
  - **Market:** NIFTY's trend agrees (or is sideways with the stock at least 0.5% stronger or weaker than NIFTY), and
    the stock is stronger than NIFTY for a buy, weaker for a sell.
  - **Stock:** the right side of VWAP; volume at least 1.5× usual; Meridian score at least 60.
  - **News and events:** no results within 3 days and no RBI, crude or rupee headwind; no big-event caution; no
    headline against the trade.
  - **The stock's option chain:** the biggest call wall (put wall for a sell) isn't between entry and the 1.5R point (room to run),
    and today's near-the-money OI change isn't leaning against it.
  - **Book:** at most 3 open trades and 2 in one sector; no new trade after 2 losses in a day.
- **Managed by the Options Lab itself,** on live prices every 30 seconds (Meridian's exits are not used, because the
  entry and stop are different): a fixed stop just past the retest's low (high), never moved; no target; each new
  15-minute candle is read and the trade closed when the move looks over (see Exits); else 15:15.
  Anything an earlier day left open is closed at its last price on the
  next day's first check.
- **Two paper books, ₹10,00,000 each, so shares and options can be compared:**
  - **Shares (intraday MIS):**
    - Entry at the live price when the retest confirms.
    - Sized by the risk rules below (no leverage); shorts for sells. Each of the 3 trade slots gets a third of the day's
      loss limit and of the 50% capital, so the first trade can't use the whole day's allowance and block the rest.
    - Costs: brokerage, STT, exchange and SEBI charges, GST, stamp duty and 0.02% slippage each side
      (`stocks.equity_costs`).
  - **Stock options:** the option Meridian chose from the stock's chain, bought at the live price, sized by the risk
    rules (also a third each), and sold in full at the live price together with the shares.
- **Alerts:** an entry and an exit alert for each trade ("Stocks" in the 🔔 alert settings).
- **Live prices:** from one market-feed request every 30 seconds in market hours, with security ids from Dhan's
  instrument list.
- **Add money:** every paper account can take more pretend money without losing its history. The index account was
  topped up once by ₹5,00,000 to ₹10,00,000.
- **No backtest:** these checks depend on news and option-chain history that isn't stored, so they can't be
  backtested. Meridian's own backtest covers its breakout rules.

## Scheduled events (RBI, Budget, Fed)
`events.py` reads the event dates from Meridian's `_scanner/events.py`: one calendar for both apps. It parses the date lists
as text and falls back to its own copy. A new year's dates added there reach the Options Lab on its next restart.
- **RBI policy day:** no new intraday entries on the candles closing 9:50–10:35 (the decision is at 10:00). Exits and stops
  still work.
- **Budget day:** no new intraday entries during the speech, 10:50–13:05.
- **BTST/STBT:** not bought when RBI or the Budget is the next morning, or a US Fed decision lands tonight India time
  (11:30 PM IST, 12:30 AM in US winter). The checklist shows this as "No big event overnight".
- **Banner:** today's event, the paused minutes, whether BTST is off tonight, and what's coming in the next 10 days.
- **Backtest:** past event days are replayed with the same rules.

## Order flow (footprint of the futures)

The **Order flow** tab draws the NIFTY and BANK NIFTY near-month futures as one chart (1, 3, 5 or 15-minute candles),
with the flow drawn on it rather than written out:
- each candle, with a bar at every price row beside it: green for lots bought at the offer, red for lots sold at the bid;
- each candle's point of control (gold outline) and imbalances (▲ buyers, ▼ sellers, one side ≥ 3× the other);
- a warning (⚠) on a new day high made on selling, or a new low made on buying;
- delta (buy − sell) bars and the cumulative delta (CVD) line under the price;
- the day's volume profile and 70% value area on the right-hand price axis, and the last price;
- the live 5-level order book as bars, with bid/offer pressure.
Tap or hover a candle for its numbers.

**How it is worked out.** Dhan's feed does not send every trade. About once a second it sends the last price, the
day's volume and the 5-level book. The volume traded since the last packet is placed at the last price. It counts as a
buy if it traded at or above the previous best offer, and as a sell at or below the previous best bid. In between, it
goes to the nearer side; failing that, the tick rule decides. This is a close approximation of a true footprint, not
an exact one. It is also **live only**: Dhan keeps no history of it, so it cannot be backtested. It is for reading
the market, not a trade rule yet.

**The feed.** The server opens one extra connection to Dhan's live feed (Dhan allows 5 per account; Meridian and the
desk use some of them). It is open only from 9:00 to 15:35 on weekdays, subscribed in full mode to the two futures.
The futures ids come from Dhan's instrument list (`FUTIDX`, nearest expiry). Today's footprint is saved every 30 s
under `OPT_DATA_DIR/orderflow/`, so a restart in the day carries on; the last ten days are kept. To switch the feed
off, set `OPT_ORDERFLOW=0`. With no keys, or `--demo`, a made-up session is shown instead. Code: `orderflow.py`;
the feed is `stream.py` and `wsclient.py`, copied from `_trade`.

## Liquidity sweep alert (`flowsweep.py`): order flow, with entry, stop-loss and target

On the **Order flow** tab, above the chart, and as a phone alert. Read on the near-month **futures** (the chart's prices):

- **Levels where stops sit:** yesterday's futures high and low (from yesterday's saved order-flow file), the opening range
  (9:15–9:30) and the day's swing highs and lows (a 5-minute high or low beyond the two candles each side). A level counts
  once: when it's broken it's gone.
- **Long** (short is the mirror image), on a closed 5-minute candle from 9:30 to 14:30: its low runs at least 3 points
  (BANK NIFTY 8) under such a level and it closes back above it, in the top half of its range; and the footprint shows
  buyers won: delta > 0 and either at least 10% of the candle's volume or a ▲ buy imbalance in the candle's lower half.
- **Entry** the candle's close. **Stop-loss** 5 points (BANK NIFTY 12) past the wick; at least 10 points of risk (25), and
  no trade when the risk is over 50 (120). **Target** 2 × the risk. Out at the first 1-minute candle that touches the stop
  or the target (both in one minute: the stop), else 15:15. At most 2 a day for each index, one at a time.
- **Paper and phone:** the option-buying paper account buys the at-the-money call (long) or put (short) of the next
  expiry that isn't today; the phone alert gives the futures' entry, stop-loss and target and the option's price with a
  rough stop and target (a delta of 0.5). The chart draws E / SL / T lines from the entry to the exit. Setup key `osw`.
- **Untested:** Dhan keeps no order-flow history, so it can't be backtested. Its record is the paper account. The demo
  session has one sweep planted at 9:30 to show how it looks.

## Paper trading account
The **Paper account** tab is a pretend account that takes every live trade alert, for NIFTY and BANK NIFTY, with fake money.
Nothing is sent to Dhan.
- **Trades:** on an entry alert it buys the option at that 5-minute close's real price; on the exit alert it sells.
  The notification says what the account did ("Paper account: bought 2 lots (₹23,450)").
- **Size:** risk % of current equity ÷ the trade's planned risk per lot. Never more than the cash or "max lots". A trade
  whose single lot risks more than the budget is skipped and listed as skipped.
- **Costs:** the backtest's, on the whole quantity: ₹20 an order + GST, 0.1% STT on the sell, exchange charges, stamp duty,
  1 point of slippage.
- **What it shows:** equity, total and today's P&L, cash, open positions marked to the latest price, every closed trade
  with its costs, and an equity curve.
- **Settings:** risk %, max lots, which indices to trade, and reset with any starting money (default ₹5,00,000, 1% a trade,
  20 lots).
- **Storage:** kept in `OPT_DATA_DIR/paper.json`, so it survives restarts and updates. A position whose exit was missed (server
  down at 15:15) is closed at its last price the next morning.

## Files
- `server.py`: web server (standard library only), Dhan calls, caching, backtest jobs, alerts, paper account.
- `optionlab.py`: pricing, greeks, IV, probabilities, walls, money flow, plans (strike step and index are parameters).
- `optionbacktest.py`: fetch, cache and replay of the expired-options candles.
- `events.py`: RBI / Budget / Fed dates (from Meridian's calendar) and what they pause.
- `optionsell.py`: option selling (short strangle on range days), its backtest and the live desk for the selling account.
- `daysetup.py`: the index day setup (noise-area breakout), its variants and backtest, and the live desk that trades it.
- `btst.py`: the BTST / STBT overnight setup (checklist, sizing, morning exits, backtest).
- `stocks.py`: intraday stocks (Meridian's picks, the retest entry, the checklist, trade management, both books).
- `exitread.py`: reads an open trade on each candle (structure, reversal candle, walls, option writers' OI).
- `retest.py`: the trading desk's break → retest → confirm setup (a copy of `_trade/retest.py`).
- `paper.py`: the paper trading accounts (index options, shares, stock options).
- `livewatch.py`: live trade alerts (today's bars → the backtest's rules → entry/exit alerts).
- `webpush.py`: phone notifications (a copy of `_trade/webpush.py`; needs python3-cryptography, which the installer adds).
- `btconfig.py`: the Backtest tab's editable numbers per strategy, and the private module copy an edited run uses.
- `ema5.py`: the "5 EMA Short" from an Instagram reel, as a backtest on index candles.
- `custom.py`: My strategies (the builder's rules, the engine and its backtest); `pdfread.py`: Claude reading a strategy PDF.
- `flowsweep.py`: the liquidity-sweep alert on the order flow (levels, rules, entry / stop-loss / 2R target, live desk).
- `orderflow.py`: order flow / footprint (classification, candles, imbalances, profile, demo day); `stream.py`, `wsclient.py`: Dhan's live feed (copies from `_trade`).
- `gex.py`: dealer gamma (a copy of `_scanner/gex.py`'s analysis, so this app stands alone).
- `static/index.html`: the page; `static/manifest.webmanifest`, `static/sw.js`, `static/icon.*`: the home-screen app.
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
- **Address:** `cat /etc/index-options/login.txt`.
- **No sign-in:** anyone with the address can open the app (the owner's choice). Because the address is open, the Dhan keys
  can't be changed from it: on the droplet it always uses Meridian's keys.
- **Logs:** `journalctl -u index-options -u index-options-update -n 50`.

## Running it locally
```bash
cd _options
python3 server.py            # http://localhost:3070 (demo data without keys; Meridian's keys if found)
python3 server.py --demo     # always demo data
python3 -m unittest discover tests
```
Settings, saved backtests and downloaded history live in `OPT_DATA_DIR` (default `~/.index-options`).
