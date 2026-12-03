"""The scans: plain rules on candles, no AI. Nemotron (nemotron.py) only reads what these find.

A candle is {"t": unix seconds, "o", "h", "l", "c", "v"}.

intraday(sym, rows5)  5-minute candles of the last few sessions -> a pick for the latest session, or None
swing(sym, daily)     about a year of daily candles             -> a pick, or None

A pick has the side (LONG / SHORT), a score out of 100, the setup's name, entry, stop, two targets,
the risk in % of the entry, the numbers behind it (facts) and the reasons in words.
"""
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))
MIN_SCORE = 50


# ── Indicators ────────────────────────────────────────────────────────────────────────────────
def ema(values, n):
    """Exponential moving average, same length as values (seeded with the first value)."""
    out, k = [], 2 / (n + 1)
    for v in values:
        out.append(v if not out else out[-1] + k * (v - out[-1]))
    return out


def rsi(closes, n=14):
    """Wilder's RSI of the last close (50 when there are too few candles)."""
    if len(closes) <= n:
        return 50.0
    gains = losses = 0.0
    for a, b in zip(closes[:n], closes[1:n + 1]):
        d = b - a
        gains += max(d, 0)
        losses += max(-d, 0)
    g, l = gains / n, losses / n
    for a, b in zip(closes[n:], closes[n + 1:]):
        d = b - a
        g = (g * (n - 1) + max(d, 0)) / n
        l = (l * (n - 1) + max(-d, 0)) / n
    if l == 0:
        return 100.0 if g > 0 else 50.0
    return 100 - 100 / (1 + g / l)


def atr(rows, n=14):
    """Average true range over the last n candles."""
    if len(rows) < 2:
        return rows[0]["h"] - rows[0]["l"] if rows else 0.0
    trs = [max(r["h"] - r["l"], abs(r["h"] - p["c"]), abs(r["l"] - p["c"])) for p, r in zip(rows, rows[1:])]
    trs = trs[-n:]
    return sum(trs) / len(trs)


def vwap(rows):
    num = sum((r["h"] + r["l"] + r["c"]) / 3 * r["v"] for r in rows)
    vol = sum(r["v"] for r in rows)
    return num / vol if vol else rows[-1]["c"]


def day_of(t):
    return datetime.fromtimestamp(t, IST).date()


def tick(price):
    """Round to NSE's 5-paise tick."""
    return round(round(price / 0.05) * 0.05, 2)


def _plan(side, entry, stop, r1, r2):
    risk = abs(entry - stop)
    sign = 1 if side == "LONG" else -1
    return {"entry": tick(entry), "stop": tick(stop),
            "t1": tick(entry + sign * r1 * risk), "t2": tick(entry + sign * r2 * risk),
            "risk_pct": round(risk / entry * 100, 2)}


# ── Intraday (5-minute candles) ───────────────────────────────────────────────────────────────
def intraday(sym, rows):
    """Momentum with the day: VWAP, 9/21 EMA, the opening range (first 15 min), relative volume, RSI."""
    if len(rows) < 30:
        return None
    today = day_of(rows[-1]["t"])
    day = [r for r in rows if day_of(r["t"]) == today]
    before = [r for r in rows if day_of(r["t"]) < today]
    if len(day) < 3 or not before:
        return None                                    # needs the opening range and yesterday's close
    prev_close = before[-1]["c"]
    last = day[-1]
    c = last["c"]
    closes = [r["c"] for r in rows]
    e9, e21 = ema(closes, 9)[-1], ema(closes, 21)[-1]
    vw = vwap(day)
    orh, orl = max(r["h"] for r in day[:3]), min(r["l"] for r in day[:3])
    hi, lo = max(r["h"] for r in day), min(r["l"] for r in day)
    chg = (c / prev_close - 1) * 100
    r14 = rsi(closes[-60:])
    a = atr(rows[-30:])
    # Relative volume: today's volume so far against the same number of candles on earlier days.
    n = len(day)
    past = {}
    for r in before:
        past.setdefault(day_of(r["t"]), []).append(r["v"])
    same_time = [sum(v[:n]) for v in past.values() if len(v) >= n]
    rvol = sum(r["v"] for r in day) / (sum(same_time) / len(same_time)) if same_time and sum(same_time) else 1.0
    pos = (c - lo) / (hi - lo) if hi > lo else 0.5     # where the close sits in today's range

    def score(up):
        s, why = 0, []
        sgn = 1 if up else -1
        if sgn * (c - vw) > 0:
            s += 20; why.append(f"{'above' if up else 'below'} VWAP {vw:.1f}")
        if sgn * (e9 - e21) > 0:
            s += 15; why.append(f"9 EMA {'over' if up else 'under'} 21 EMA")
        if (up and c > orh) or (not up and c < orl):
            s += 20; why.append(f"broke the opening range {'high' if up else 'low'} {orh if up else orl:.1f}")
        if sgn * chg > 0.5:
            s += 10; why.append(f"{chg:+.1f}% on the day")
        if rvol >= 1.5:
            s += 15 + (5 if rvol >= 2 else 0); why.append(f"volume {rvol:.1f}× normal")
        if (up and 55 <= r14 <= 75) or (not up and 25 <= r14 <= 45):
            s += 10; why.append(f"RSI {r14:.0f}")
        if (up and pos >= 0.75) or (not up and pos <= 0.25):
            s += 5; why.append(f"closing near the day's {'high' if up else 'low'}")
        return s, why

    (ls, lw), (ss, sw) = score(True), score(False)
    up = ls >= ss
    s, why = (ls, lw) if up else (ss, sw)
    if s < MIN_SCORE + 10 or (c - vw) * (1 if up else -1) <= 0:
        return None                                    # intraday trades only go with VWAP
    # The stop is sized from the stock's normal daily range (the average high-low of earlier sessions), not
    # from 5-minute candles: those put it inside ordinary back-and-forth. It sits behind the last 30 minutes'
    # low (high for a short), but between 0.3 and 0.6 of the daily range away, and never under 0.4% of the price.
    ranges = {}
    for r in before:
        d = day_of(r["t"])
        h0, l0 = ranges.get(d, (r["h"], r["l"]))
        ranges[d] = (max(h0, r["h"]), min(l0, r["l"]))
    datr = sum(h0 - l0 for h0, l0 in ranges.values()) / len(ranges)
    recent = day[-6:]
    if up:
        entry = max(last["h"], c) + 0.05
        swing_risk = entry - min(r["l"] for r in recent)
        setup = "ORB breakout" if c > orh else "VWAP trend"
    else:
        entry = min(last["l"], c) - 0.05
        swing_risk = max(r["h"] for r in recent) - entry
        setup = "ORB breakdown" if c < orl else "VWAP trend"
    floor = max(0.3 * datr, 0.004 * entry)
    risk = min(max(swing_risk, floor), max(0.6 * datr, floor))
    stop = entry - risk if up else entry + risk
    pick = {"sym": sym, "mode": "intraday", "side": "LONG" if up else "SHORT", "score": min(s, 100),
            "setup": setup, "close": round(c, 2), "chg": round(chg, 2), "reasons": why,
            "facts": {"vwap": round(vw, 2), "ema9": round(e9, 2), "ema21": round(e21, 2),
                      "or_high": round(orh, 2), "or_low": round(orl, 2), "day_high": round(hi, 2),
                      "day_low": round(lo, 2), "prev_close": round(prev_close, 2), "rsi": round(r14, 1),
                      "rvol": round(rvol, 2), "atr5m": round(a, 2), "daily_range_avg": round(datr, 2),
                      "range_left": round(max(datr - (hi - lo), 0), 2)},
            "time": datetime.fromtimestamp(last["t"], IST).strftime("%H:%M")}
    pick.update(_plan(pick["side"], entry, stop, 1.5, 2.5))
    return pick


# ── Swing (daily candles) ─────────────────────────────────────────────────────────────────────
def swing(sym, rows):
    """Trend plus a trigger: a 20-day breakout on volume, or a pullback to the 20 EMA in a trend."""
    if len(rows) < 60:
        return None
    closes = [r["c"] for r in rows]
    last, prev = rows[-1], rows[-21:-1]
    c = last["c"]
    e20, e50 = ema(closes, 20), ema(closes, 50)
    e200 = ema(closes, 200)[-1] if len(closes) >= 200 else None
    r14 = rsi(closes)
    a = atr(rows)
    hi20, lo20 = max(r["h"] for r in prev), min(r["l"] for r in prev)
    vol20 = sum(r["v"] for r in prev) / len(prev)
    vr = last["v"] / vol20 if vol20 else 1.0
    year = rows[-250:]
    hi52, lo52 = max(r["h"] for r in year), min(r["l"] for r in year)
    ret3m = (c / closes[-64] - 1) * 100 if len(closes) > 64 else 0.0

    def score(up):
        sgn = 1 if up else -1
        s, why, setup = 0, [], None
        trend = sgn * (c - e50[-1]) > 0 and sgn * (e20[-1] - e50[-1]) > 0
        if trend:
            s += 20; why.append(f"20 EMA {'above' if up else 'below'} 50 EMA, price {'above' if up else 'below'} both")
        if e200 and sgn * (e50[-1] - e200) > 0:
            s += 10; why.append(f"50 EMA {'above' if up else 'below'} 200 EMA")
        if sgn * (e20[-1] - e20[-6]) > 0:
            s += 5; why.append(f"20 EMA {'rising' if up else 'falling'}")
        if (up and c > hi20) or (not up and c < lo20):
            setup = "20-day breakout" if up else "20-day breakdown"
            s += 30; why.append(f"closed {'above' if up else 'below'} the 20-day {'high' if up else 'low'} "
                                f"{hi20 if up else lo20:.1f}")
        elif trend and (last["l"] <= e20[-1] + 0.5 * a if up else last["h"] >= e20[-1] - 0.5 * a) \
                and sgn * (c - e20[-1]) > 0:
            setup = "Pullback to 20 EMA"
            s += 25; why.append(f"pulled back to the 20 EMA {e20[-1]:.1f} and held")
        if vr >= 1.5:
            s += 15; why.append(f"volume {vr:.1f}× the 20-day average")
        if (up and 50 <= r14 <= 70) or (not up and 30 <= r14 <= 50):
            s += 10; why.append(f"RSI {r14:.0f}")
        if (up and c >= 0.9 * hi52) or (not up and c <= 1.1 * lo52):
            s += 10; why.append(f"within 10% of the 52-week {'high' if up else 'low'}")
        return s, why, setup

    (ls, lw, lset), (ss, sw, sset) = score(True), score(False)
    up = ls >= ss
    s, why, setup = (ls, lw, lset) if up else (ss, sw, sset)
    if not setup or s < MIN_SCORE:
        return None                                    # trend alone is not a trade: it needs a trigger
    swing5 = rows[-5:]
    if up:
        entry = last["h"] + 0.05
        stop = min(r["l"] for r in swing5)
        stop = min(max(stop, entry - 3 * a), entry - a)
    else:
        entry = last["l"] - 0.05
        stop = max(r["h"] for r in swing5)
        stop = max(min(stop, entry + 3 * a), entry + a)
    pick = {"sym": sym, "mode": "swing", "side": "LONG" if up else "SHORT", "score": min(s, 100),
            "setup": setup, "close": round(c, 2), "chg": round((c / rows[-2]["c"] - 1) * 100, 2),
            "reasons": why,
            "facts": {"ema20": round(e20[-1], 2), "ema50": round(e50[-1], 2),
                      "ema200": round(e200, 2) if e200 else None, "rsi": round(r14, 1), "atr": round(a, 2),
                      "high20": round(hi20, 2), "low20": round(lo20, 2), "vol_ratio": round(vr, 2),
                      "high52w": round(hi52, 2), "low52w": round(lo52, 2), "ret3m": round(ret3m, 1)},
            "time": datetime.fromtimestamp(last["t"], IST).strftime("%d %b")}
    pick.update(_plan(pick["side"], entry, stop, 1.5, 3))
    return pick


def rank(picks, per_side=10):
    """The strongest longs and shorts, best first."""
    out = []
    for side in ("LONG", "SHORT"):
        out += sorted((p for p in picks if p and p["side"] == side), key=lambda p: (-p["score"], p["sym"]))[:per_side]
    return out
