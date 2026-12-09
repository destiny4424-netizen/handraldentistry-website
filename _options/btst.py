"""BTST / STBT: hold an index option overnight after a strong (weak) close that the option sellers back.

Decided on the 15:15 candle (it closes 15:20), using today's 5-minute bars (index price and a small option chain
per bar, exactly what the live watcher and the backtest have). Every check must pass for one direction:

  both    Trend day          today's range ≥ 0.6 × the day's expected move (from the 9:25 ATM IV): no chop
          Options not rich   ATM IV now ≤ realised volatility (20 days) + 1 point: the morning IV drop would eat the gap
          Calendar           not a Friday, not the day before a holiday: weekend decay is up to 3 days of theta
          Expiry             the option traded expires at least 5 days later: overnight decay ~11% or less (see the
                             table the owner was shown: expiry next day 30%, 5 days 11%, 8 days 7%)
  call    Strong close       in the top 20% of today's range, above the day's average price (TWAP of 5-min closes)
          Accepted higher    above today's call wall or yesterday's high (the call writers there were beaten)
          Sellers back it    last hour (14:15 → 15:15), near the money: put OI added − call OI added > 0, PCR rising
  put     the mirror (bottom 20%, below average, below put wall or yesterday's low, call writing, PCR falling)

Trade: one strike in the money (delta ~0.55) of an expiry ≥ 5 days away, bought at the 15:20 price.
Size: the premium lost if the index gaps one overnight standard deviation (0.6 × the day's move) against it.
Next day, the owner's rule for every trade: a fixed stop, no target, and the trade read after entry:
  - a 5-minute close more than half an overnight standard deviation back through yesterday's entry close -> sell
    ("stop"; a stop right on the entry close was hit by ordinary morning swings); this stop never moves
  - each 5-minute candle is read (exitread.py): a broken higher low (lower high), a sharp reversal candle or the
    option writers building against it -> sell on that candle
  - otherwise sold at 15:15 ("15:15"), like the intraday trades.
"""
import math

import events
import exitread
import optionbacktest as bt
import optionlab as ol

DECIDE = 15 * 60 + 15          # the 15:15 candle (closes 15:20)
OI_FROM = 14 * 60 + 15         # last-hour open interest change from the 14:15 candle
FIRST = 9 * 60 + 15            # next morning's first candle (closes 9:20)
TIME_EXIT = bt.SQUARE_OFF      # next day's 15:15, like the intraday trades (no target: winners run)
NEAR = 5                       # strikes each side of the money for the open-interest check
MIN_DAYS = 5                   # expiry at least this many calendar days away
IV_EDGE_MAX = 1.0              # ATM IV may be at most this many points above realised volatility
STOP_GAP = 0.5                 # the stop: half an overnight standard deviation beyond the entry close (not on it)
GAP_SHARE = 0.6                # one overnight standard deviation ≈ 0.6 × one trading day's
SETUPS = {"btst": "BTST: strong close (buy call)", "stbt": "STBT: weak close (buy put)"}


def day_sd(spot, iv):
    """One trading day's standard deviation in index points."""
    return spot * iv / 100 / math.sqrt(252)


def hhmm(m):
    return f"{m // 60:02d}:{m % 60:02d}"


def _atm_iv(chain, spot):
    if not chain:
        return None
    k = min(chain, key=lambda x: abs(x - spot))
    ivs = [v.get("iv") for v in chain[k].values() if v and v.get("iv")]
    return sum(ivs) / len(ivs) if ivs else None


def _oi(chain, kind, lo, hi):
    return sum(((chain.get(k) or {}).get(kind) or {}).get("oi", 0) or 0 for k in chain if lo <= k <= hi)


def oi_shift(then, now, spot, step):
    """Near-the-money open interest added in puts (at/below the money) and calls (at/above), and PCR then -> now."""
    atm = round(spot / step) * step
    lo, hi = atm - NEAR * step, atm + NEAR * step
    dpe = _oi(now, "PE", lo, atm) - _oi(then, "PE", lo, atm)
    dce = _oi(now, "CE", atm, hi) - _oi(then, "CE", atm, hi)

    def pcr(ch):
        c = _oi(ch, "CE", lo, hi)
        return _oi(ch, "PE", lo, hi) / c if c else None
    return dpe, dce, pcr(then), pcr(now)


def _chk(name, ok, detail):
    return {"name": name, "ok": bool(ok), "detail": detail}


def evaluate(bars, prev, lv, expiry_days, rv, weekday, next_gap_days=None, step=ol.STEP, event=None):
    """The BTST / STBT checklist on today's bars so far. bars: [(minute, index, chain)]; prev: yesterday's
    {"high", "low", "close"} (or None); lv: optionbacktest.levels() of the 9:25 candle; expiry_days: calendar days
    to the expiry that would be traded; rv: realised volatility in % (or None); weekday: 0 = Monday;
    next_gap_days: calendar days to the next trading day (None if not known; 1 = tomorrow, Friday -> Monday = 3);
    event: a scheduled event before the next morning's exit (events.overnight_risk), which blocks both directions."""
    if not bars or not lv:
        return None
    m, s, ch = bars[-1]
    closes = [b[1] for b in bars]
    hi, lo = max(closes), min(closes)
    rng = hi - lo
    twap = sum(closes) / len(closes)
    sd = day_sd(bars[0][1], lv["iv"])
    then = next((b for b in bars if b[0] >= OI_FROM), None)
    if then and then[0] < m:
        dpe, dce, p0, p1 = oi_shift(then[2], ch, s, step)
    else:
        dpe = dce = p0 = p1 = None
    iv_now = _atm_iv(ch, s) or lv["iv"]
    edge = iv_now - rv if rv else None
    loc = (s - lo) / rng if rng else 0.5
    holiday = next_gap_days is not None and next_gap_days > 1 and weekday != 4
    common = [
        _chk("Trend day", rng >= 0.6 * sd, f"range {rng:,.0f} pts, needs {0.6 * sd:,.0f} (0.6 × the day's move)"),
        _chk("Options not expensive", edge is None or edge <= IV_EDGE_MAX,
             f"ATM IV {iv_now:.1f}% vs realised {rv:.1f}%" if rv else "realised volatility not known yet: not checked"),
        _chk("Not a Friday or the day before a holiday", weekday != 4 and not holiday,
             "Friday: weekend decay" if weekday == 4 else "next trading day is after a holiday" if holiday else "next trading day is tomorrow"),
        _chk("Expiry at least 5 days away", expiry_days is not None and expiry_days >= MIN_DAYS,
             f"{expiry_days} days" if expiry_days is not None else "no expiry far enough"),
        _chk("No big event overnight", not event, event or "no RBI, Budget or Fed decision before tomorrow's exit"),
    ]
    oi_txt = (f"put OI {dpe / 1e5:+,.1f}L, call OI {dce / 1e5:+,.1f}L, PCR {p0:.2f} → {p1:.2f}"
              if dpe is not None and p0 and p1 else "from the 14:15 candle")
    prev_hi = prev and prev.get("high")
    prev_lo = prev and prev.get("low")
    bull = [
        _chk("Close in the top 20% of the day", loc >= 0.8, f"{loc * 100:.0f}% of today's range"),
        _chk("Above the day's average price", s > twap, f"{s:,.0f} vs {twap:,.0f}"),
        _chk("Above today's call wall or yesterday's high", s > lv["dcw"] or (prev_hi and s > prev_hi),
             f"call wall {lv['dcw']:,.0f}" + (f", yesterday's high {prev_hi:,.0f}" if prev_hi else "")),
        _chk("Sellers back it (last hour)", dpe is not None and p0 and p1 and dpe - dce > 0 and p1 > p0, oi_txt),
    ]
    bear = [
        _chk("Close in the bottom 20% of the day", loc <= 0.2, f"{loc * 100:.0f}% of today's range"),
        _chk("Below the day's average price", s < twap, f"{s:,.0f} vs {twap:,.0f}"),
        _chk("Below today's put wall or yesterday's low", s < lv["dpw"] or (prev_lo and s < prev_lo),
             f"put wall {lv['dpw']:,.0f}" + (f", yesterday's low {prev_lo:,.0f}" if prev_lo else "")),
        _chk("Sellers back it (last hour)", dce is not None and p0 and p1 and dce - dpe > 0 and p1 < p0, oi_txt),
    ]
    ok_c = all(c["ok"] for c in common)
    signal = "CE" if ok_c and all(c["ok"] for c in bull) else "PE" if ok_c and all(c["ok"] for c in bear) else None
    return {"minute": m, "at": hhmm(m + 5), "spot": round(s, 2), "final": m >= DECIDE, "signal": signal,
            "common": common, "bull": bull, "bear": bear, "iv": round(iv_now, 2), "sd": round(sd, 1),
            "range": round(rng, 1), "expiry_days": expiry_days}


def plan(kind, spot, iv, expiry_days, lot, step=ol.STEP, px=None, sd=None):
    """The option to buy at the close and its risk on a one-standard-deviation overnight gap against it."""
    k = bt._strike_for(spot, kind, step)
    t = max(expiry_days, 0.5) / ol.YEAR
    t1 = max(expiry_days - 1, 0.25) / ol.YEAR
    px = px or ol.price(spot, k, t, iv, kind)
    gap = GAP_SHARE * (sd or day_sd(spot, iv))
    worse = ol.price(spot - gap if kind == "CE" else spot + gap, k, t1, iv, kind)
    risk = max(px - worse, 0.05 * px)
    return {"kind": kind, "strike": k, "px_in": round(px, 2), "index_in": round(spot, 2),
            "risk_pts": round(risk, 2), "risk_lot": round(risk * lot), "iv": iv, "gap": round(gap, 2),
            "stop": round(spot - STOP_GAP * gap if kind == "CE" else spot + STOP_GAP * gap, 1)}


def stop_level(pos):
    """The fixed stop in index points: half an overnight standard deviation beyond the entry close (older positions,
    saved before this rule, get the same from 0.3% of the index)."""
    if pos.get("stop") is not None:
        return pos["stop"]
    gap = pos.get("gap") or 0.003 * pos["index_in"]
    return round(pos["index_in"] - STOP_GAP * gap if pos["kind"] == "CE" else pos["index_in"] + STOP_GAP * gap, 1)


def exit_check(pos, minute, spot, px, first, closes=None, oi=None):
    """Next day's rules: the fixed stop; then the trade is read on every 5-minute candle (exitread.py: higher low
    broken, sharp reversal, call/put writers building); else out at 15:15. pos: plan() output. closes: the index's
    closes from the entry close (closes[0]) to now; oi: near-the-money (call, put) OI for each. A reading's
    explanation is left in pos["read"]. first: kept for callers."""
    up = pos["kind"] == "CE"
    st = stop_level(pos)
    if (spot < st) if up else (spot > st):
        return "stop"
    if minute >= TIME_EXIT:
        return "15:15"
    if closes and len(closes) >= 2:
        risk = pos.get("gap") or 0.003 * pos["index_in"]     # one overnight standard deviation: the trade's room
        r = exitread.read(closes, 1 if up else -1, risk, oi=oi)
        if r:
            pos["read"] = r["text"]
            return r["why"]
    return None


def record(pos, day_in, day_out, m_out, spot_out, px_out, why, lot):
    """One finished BTST / STBT trade, in the same shape as the intraday trades (alerts, paper account, tables).
    Minutes are candle starts, like the intraday trades: m_in 15:15 is the candle that closes 15:20."""
    gross = (px_out - pos["px_in"]) * lot
    net = gross - bt.costs(pos["px_in"], px_out, lot)
    return {"date": day_in, "out_date": day_out, "setup": "btst" if pos["kind"] == "CE" else "stbt",
            "leg": f"BUY {int(pos['strike'])} {pos['kind']}", "in": hhmm(DECIDE), "m_in": DECIDE,
            "out": hhmm(m_out), "m_out": m_out, "nifty_in": pos["index_in"], "nifty_out": round(spot_out, 1),
            "px_in": pos["px_in"], "px_out": round(px_out, 2), "sl": round(stop_level(pos)), "target": None,
            "why": why, "net": round(net), "r": round((px_out - pos["px_in"]) / pos["risk_pts"], 2),
            "risk_lot": pos["risk_lot"], "expiry": pos.get("expiry"), **({"read": pos["read"]} if pos.get("read") else {})}


# ── Backtest ──────────────────────────────────────────────────────────────────────────────────
def run(days, lot, step=ol.STEP, cycle="WEEK", sessions=200):
    """Replay BTST / STBT over the backtest's days. The expired-options data holds only the nearest expiry, so
    nights when that expiry is under 5 days away can't be tested (counted in `expiry_blocked`)."""
    trading = sorted(days)
    use = set(trading[-sessions:])
    closes = {d: days[d][-1][1] for d in trading if days[d]}
    trades, nights, qualified, blocked, no_data = [], 0, 0, 0, 0
    for i, d in enumerate(trading):
        if d not in use or i == 0 or i + 1 >= len(trading):
            continue
        bars = [b for b in days[d] if b[0] <= DECIDE]
        if not bars or bars[-1][0] != DECIDE:
            no_data += 1
            continue
        exp = bt.expiry_for(d, trading, cycle)
        at = next((b for b in bars if b[0] >= bt.LEVELS_AT), None)
        lv = bt.levels(at[1], at[2], bt.t_years(d, at[0], exp), step) if at else None
        if not lv:
            no_data += 1
            continue
        nights += 1
        pc = [b[1] for b in days[trading[i - 1]]]
        prev = {"high": max(pc), "low": min(pc), "close": pc[-1]} if pc else None
        rv = ol.realised_vol([closes[x] for x in trading[max(0, i - 21):i] if x in closes] + [bars[-1][1]])
        d2 = trading[i + 1]
        gap = (d2 - d).days
        next_gap = 1 if gap == 1 or (d.weekday() == 4 and gap == 3) else gap
        edays = (exp - d).days
        ev = evaluate(bars, prev, lv, edays, rv, d.weekday(), next_gap, step, events.overnight_risk(d, d2))
        if not ev["signal"]:
            others = [c for c in ev["common"] if c["name"] != "Expiry at least 5 days away"]
            if edays < MIN_DAYS and all(c["ok"] for c in others) and (all(c["ok"] for c in ev["bull"]) or all(c["ok"] for c in ev["bear"])):
                blocked += 1
            continue
        qualified += 1
        kind = ev["signal"]
        m, s, ch = bars[-1]
        k = bt._strike_for(s, kind, step)
        pos = plan(kind, s, ev["iv"], edays, lot, step, px=bt._px(ch, k, kind), sd=ev["sd"])
        pos["expiry"] = exp.isoformat()
        out = None
        morning = [b for b in days[d2] if b[0] >= FIRST]
        closes, oi = [s], [exitread.near_oi(ch, pos["strike"], step)]
        for j, (m2, s2, ch2) in enumerate(morning):
            px2 = bt._px(ch2, pos["strike"], kind) or ol.price(s2, pos["strike"], bt.t_years(d2, m2, exp), pos["iv"], kind)
            closes.append(s2)
            oi.append(exitread.near_oi(ch2, pos["strike"], step))
            why = exit_check(pos, m2, s2, px2, j == 0, closes, oi)
            if why:
                out = record(pos, d.isoformat(), d2.isoformat(), m2, s2, px2, why, lot)
                break
        if out is None and morning:
            m2, s2, ch2 = morning[-1]
            px2 = bt._px(ch2, pos["strike"], kind) or ol.price(s2, pos["strike"], bt.t_years(d2, m2, exp), pos["iv"], kind)
            out = record(pos, d.isoformat(), d2.isoformat(), m2, s2, px2, "15:15", lot)
        if out:
            trades.append(out)
    return {"rows": bt.summarise(trades, ("btst", "stbt")), "trades": trades[-200:], "nights": nights,
            "qualified": qualified, "expiry_blocked": blocked, "no_data": no_data}
