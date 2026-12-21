"""HTF-KLB Day: the owner's way of picking and trading HTF-KLB stocks (owner, 21 Dec 2026).

The owner's rules:
  1. 10-12 minutes after the open, look at NIFTY: 0.5% or more up -> a buying day, look at the top gainers;
     0.5% or more down -> a selling day, the top losers. Good-liquidity F&O stocks only.
  2. Then the sector with the biggest gain (loss, on a selling day).
  3. Then the stock in it that is about to cross the green line (HTF high), or has just crossed it; red line
     (HTF low) for sells.
  4. The next 5-minute candle must be clear of the line (wholly above the green line for a buy, wholly below the red
     line for a sell). Entry at that candle's close.
  5. Stop: that candle's low (high, for sells). Target: 1:2. At 1:1 the stop moves to cost.

How the desk does each step (the parts the owner didn't spell out are marked "added"):
  - "10-12 minutes after the open": the price at 9:25, the close of the 9:20 five-minute candle (the desk looks at
    9:27, once Dhan has that candle). NIFTY is the index against yesterday's close. Between -0.5% and +0.5%: no
    trades that day. The picks are made once, at 9:25, and kept for the day.
  - Good liquidity: the desk's own rule, ₹200 crore and 5 lakh shares traded a day on average.
  - Prices are each stock's nearest futures (like the rest of the Screener), against the futures' own last close.
  - Top gainers: the 15 good-liquidity F&O stocks up the most at 9:25 (losers on a selling day).
  - Sector: each sector's average move at 9:25 over its good-liquidity F&O stocks (2 or more). The strongest sector
    that has a stock among the top 15 is taken, and its stocks in the top 15 are the ones watched.
  - The green / red line: the HTF-KLB lines on the 15-minute chart, the high / low of the last completed 4-hour
    candle (9:15-13:15 and 13:15-15:30). Before 1:15 PM that is yesterday's 1:15-3:30 candle.
  - "Crossed": a 5-minute candle that touched the line (or was below it) and closed above it. The next candle must
    stay wholly above the line (its low above the green line). If it touches the line again it counts as a new
    crossing and the candle after it is checked. A close back below the line starts again.
  - Added: entries only from the 9:25 close to 2:30 PM; one trade a stock a day; a stop closer than 0.1% of the price
    (costs would eat it) is skipped. The stop and the target count when price touches them; a candle that touches
    both counts as the stop. The 1:1 move to cost applies from the next candle. Still open at 3:15: out at 3:15.
  - Costs: 0.05% of the price a round trip, taken off every result in R.
"""
from datetime import datetime, timedelta, timezone

import klb

IST = timezone(timedelta(hours=5, minutes=30))
BIAS_PCT = 0.5                 # NIFTY's move by 9:25 for a buying (selling) day
TOP = 15                       # top gainers / losers
SECTOR_MIN_N = 2               # a sector needs this many good-liquidity F&O stocks to be judged
PICK_HM = "09:25"              # the picks: prices at this time (the close of the 9:20 candle)
LAST_ENTRY = "14:30"           # added: no new entries after this
EXIT_HM = "15:15"              # added: still open -> out
TGT_R, BE_R = 2.0, 1.0         # target 1:2; at 1:1 the stop moves to cost
MIN_RISK_PCT = 0.1             # added: a stop closer than this is skipped
COST_PCT = 0.05


def _d(t):
    return datetime.fromtimestamp(t, IST)


def _hm(t):
    return _d(t).strftime("%H:%M")


def day_bias(nifty_pct, bias=BIAS_PCT):
    """'BUY', 'SELL' or None (NIFTY between -0.5% and +0.5%)."""
    if nifty_pct is None:
        return None
    return "BUY" if nifty_pct >= bias else "SELL" if nifty_pct <= -bias else None


def pct_at(bars, day, hm=PICK_HM):
    """The move from the previous session's last close to the close of the candle that ends at hm on day (5-minute
    candles, oldest first). -> (pct, prev close, price) or None."""
    prev = [b for b in bars if _d(b["t"]).date() < day and "09:15" <= _hm(b["t"]) < "15:30"]
    upto = [b for b in bars if _d(b["t"]).date() == day and "09:15" <= _hm(b["t"]) and _hm(b["t"] + 300) <= hm]
    if not prev or not upto:
        return None
    pc, px = prev[-1]["c"], upto[-1]["c"]
    return (100 * (px / pc - 1), pc, px) if pc else None


def select(moves, liquid, nifty_pct, sector_of, top=TOP, bias=BIAS_PCT):
    """The day's picks from the 9:25 prices. moves {sym: % from the last close}, liquid {sym: bool}.
    -> {side, nifty_pct, list (the top gainers / losers), sectors (strongest the day's way first), sector, picks}."""
    side = day_bias(nifty_pct, bias)
    out = {"side": side, "nifty_pct": round(nifty_pct, 2) if nifty_pct is not None else None,
           "list": [], "sectors": [], "sector": None, "picks": []}
    if not side:
        return out
    s = 1 if side == "BUY" else -1
    good = {k: v for k, v in moves.items() if liquid.get(k) and v is not None}
    ranked = sorted(good, key=lambda k: -good[k] * s)
    lst = [k for k in ranked if good[k] * s > 0][:top]
    out["list"] = [{"sym": k, "pct": round(good[k], 2), "sector": sector_of(k), "rank": n + 1} for n, k in enumerate(lst)]
    by = {}
    for k, v in good.items():
        sec = sector_of(k)
        if sec != "Others":
            by.setdefault(sec, []).append(v)
    secs = sorted(({"name": k, "pct": round(sum(v) / len(v), 2), "n": len(v)} for k, v in by.items() if len(v) >= SECTOR_MIN_N),
                  key=lambda x: -x["pct"] * s)
    out["sectors"] = secs
    for sec in secs:
        if sec["pct"] * s <= 0:
            break
        picks = [x for x in out["list"] if x["sector"] == sec["name"]]
        if picks:
            out["sector"], out["picks"] = sec, picks
            break
    return out


def lines(bars):
    """For each candle: the green (high) and red (low) line in force, from the last completed 4-hour candle before it
    (the HTF-KLB buckets: 9:15-13:15, 13:15-15:30). -> [(green, red) or None]."""
    out, cur, prev = [], None, None
    hi = lo = None
    for b in bars:
        k = klb.bucket(b["t"], "240")
        if k != cur:
            if cur is not None:
                prev = (hi, lo)
            cur, hi, lo = k, b["h"], b["l"]
        else:
            hi, lo = max(hi, b["h"]), min(lo, b["l"])
        out.append(prev)
    return out


def plan(bars, day, side, start_ts, now_ts=None):
    """The stock's trade today on its 5-minute candles. side 'BUY' (green line) or 'SELL' (red line).
    start_ts: entries only on candles closing at or after this (9:25). now_ts: only candles closed by then.
    -> {state, line, entry, sl, tgt, be_at, r, now_r, crossed_at, events, last}."""
    s = 1 if side == "BUY" else -1
    lv = lines(bars)
    idx = [i for i, b in enumerate(bars) if _d(b["t"]).date() == day and "09:15" <= _hm(b["t"]) < "15:30"
           and (now_ts is None or b["t"] + 300 <= now_ts)]
    st = {"state": "watch", "line": None, "entry": None, "sl": None, "tgt": None, "be_at": None, "r": None,
          "now_r": None, "crossed_at": None, "events": [], "last": None, "trade_t": None}
    ev = lambda t, x: st["events"].append([t, x])
    crossed = False
    tr = None
    for i in idx:
        b = bars[i]
        end = b["t"] + 300
        st["last"] = b["c"]
        if not lv[i]:
            continue
        L = lv[i][0] if s == 1 else lv[i][1]
        st["line"] = round(L, 2)
        if tr is None:
            if st["state"] in ("done", "skip"):
                continue
            clear = (b["l"] > L) if s == 1 else (b["h"] < L)
            touched = (b["l"] <= L) if s == 1 else (b["h"] >= L)
            beyond = (b["c"] > L) if s == 1 else (b["c"] < L)
            if crossed and clear and end >= start_ts:
                if _hm(end) > LAST_ENTRY:
                    st["state"] = "late"
                    ev(end, f"Clear candle at {_hm(end)}, after {LAST_ENTRY}: no new trade")
                    crossed = False
                    continue
                entry, sl = b["c"], (b["l"] if s == 1 else b["h"])
                risk = abs(entry - sl)
                if risk < MIN_RISK_PCT / 100 * entry:
                    ev(end, f"Clear candle, but its {'low' if s == 1 else 'high'} {sl:,.2f} is under {MIN_RISK_PCT}% away: skipped")
                    crossed = False
                    continue
                tr = {"entry": entry, "sl": sl, "risk": risk, "tgt": entry + s * TGT_R * risk, "be": entry + s * BE_R * risk}
                st.update(state="trade", entry=round(entry, 2), sl=round(sl, 2), tgt=round(tr["tgt"], 2), trade_t=end,
                          sl0=round(sl, 2), risk_pct=round(100 * risk / entry, 2))
                ev(end, f"5-min candle wholly {'above the green' if s == 1 else 'below the red'} line {L:,.2f}: "
                        f"{'buy' if s == 1 else 'sell'} {entry:,.2f}, SL {sl:,.2f}, target {tr['tgt']:,.2f} (1:2)")
                continue
            if touched and beyond:
                if not crossed:
                    st["crossed_at"] = _hm(end)
                crossed = True
                st["state"] = "crossed"
            else:                                   # closed back across, or a clear candle that came too early
                crossed = False
                st["state"] = "watch"
            continue
        # in the trade
        cost_r = COST_PCT / 100 * tr["entry"] / tr["risk"]
        R = lambda p: (p - tr["entry"]) * s / tr["risk"]
        stop_hit = (b["l"] <= tr["sl"]) if s == 1 else (b["h"] >= tr["sl"])
        tgt_hit = (b["h"] >= tr["tgt"]) if s == 1 else (b["l"] <= tr["tgt"])
        if stop_hit:
            at_cost = st["be_at"] is not None
            st.update(state="done", r=round(R(tr["sl"]) - cost_r, 2), exit=round(tr["sl"], 2),
                      result="Stopped at cost" if at_cost else "Stopped")
            ev(end, f"{'Stop at cost' if at_cost else 'Stop'} {tr['sl']:,.2f} hit ({st['r']:+.2f}R)")
            break
        if tgt_hit:
            st.update(state="done", r=round(TGT_R - cost_r, 2), exit=round(tr["tgt"], 2), result="Target hit")
            ev(end, f"Target {tr['tgt']:,.2f} hit ({st['r']:+.2f}R)")
            break
        if st["be_at"] is None and ((b["h"] >= tr["be"]) if s == 1 else (b["l"] <= tr["be"])):
            tr["sl"] = tr["entry"]
            st.update(be_at=_hm(end), sl=round(tr["entry"], 2), state="cost")
            ev(end, f"1:1 reached ({tr['be']:,.2f}): stop moved to cost {tr['entry']:,.2f}")
        if _hm(b["t"]) >= EXIT_HM:
            st.update(state="done", r=round(R(b["c"]) - cost_r, 2), exit=round(b["c"], 2), result="Closed at 3:15")
            ev(end, f"Closed at 3:15 at {b['c']:,.2f} ({st['r']:+.2f}R)")
            break
        st["now_r"] = round(R(b["c"]) - cost_r, 2)
    if st["state"] == "done":
        st["now_r"] = None
    elif tr and st["last"] is not None:
        st["now_r"] = round((st["last"] - tr["entry"]) * s / tr["risk"] - COST_PCT / 100 * tr["entry"] / tr["risk"], 2)
    if st["line"] and st["last"]:
        st["away_pct"] = round(100 * (st["last"] - st["line"]) / st["line"], 2)
    return st
