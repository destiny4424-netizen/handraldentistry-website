"""Pivot levels and a trend line for the stock chart.

- Pivot levels: classic floor pivots P, R1-R5 and S1-S5. On intraday candles they come from the previous
  trading day's high, low and close; on daily candles from the previous week's.
- Trend line: a Supertrend (ATR 10, multiplier 3). It sits under price in an uptrend and over price in a
  downtrend, and the candle that closes through it is where the trend turns.

A candle is a dict: {"t": epoch seconds, "o", "h", "l", "c", "v"}.
"""
from analysis import atr, _day

TREND_ATR = 10
TREND_MULT = 3.0
ORDER = ["S5", "S4", "S3", "S2", "S1", "P", "R1", "R2", "R3", "R4", "R5"]


def floor_pivots(h, l, c):
    """Classic floor pivots from one period's high, low and close."""
    p = (h + l + c) / 3
    rng = h - l
    r3, s3 = h + 2 * (p - l), l - 2 * (h - p)
    lv = {"P": p, "R1": 2 * p - l, "S1": 2 * p - h, "R2": p + rng, "S2": p - rng, "R3": r3, "S3": s3,
          "R4": r3 + rng, "S4": s3 - rng, "R5": r3 + 2 * rng, "S5": s3 - 2 * rng}
    return [{"name": n, "price": round(lv[n], 2)} for n in ORDER]


def _week(t):
    d = _day(t)
    return (d + 3) // 7                 # 1 Jan 1970 was a Thursday: weeks start on Monday


def is_intraday(candles):
    return len(candles) >= 2 and _day(candles[-1]["t"]) == _day(candles[-2]["t"])


def pivot_levels(candles):
    """(basis, levels): basis is "Day" (intraday candles) or "Week" (daily candles); levels from the
    previous period. (None, []) when there is no previous period."""
    if len(candles) < 2:
        return None, []
    intraday = is_intraday(candles)
    period = _day if intraday else _week
    now = period(candles[-1]["t"])
    prev = [c for c in candles if period(c["t"]) < now]
    if not prev:
        return None, []
    last = period(prev[-1]["t"])
    span = [c for c in prev if period(c["t"]) == last]
    h, l, c = max(k["h"] for k in span), min(k["l"] for k in span), span[-1]["c"]
    return ("Day" if intraday else "Week"), floor_pivots(h, l, c)


def supertrend(candles, n=TREND_ATR, mult=TREND_MULT):
    """Per candle from index n-1: {"t", "v" (the line), "up" (True in an uptrend)}."""
    if len(candles) < n + 1:
        return []
    a = atr(candles, n)
    out, upper, lower, up = [], None, None, True
    for i in range(n - 1, len(candles)):
        k = candles[i]
        mid = (k["h"] + k["l"]) / 2
        bu, bl = mid + mult * a[i], mid - mult * a[i]
        prev_c = candles[i - 1]["c"]
        if upper is None:
            upper, lower, up = bu, bl, k["c"] >= mid
        else:
            upper = bu if bu < upper or prev_c > upper else upper
            lower = bl if bl > lower or prev_c < lower else lower
            if up and k["c"] < lower:
                up = False
            elif not up and k["c"] > upper:
                up = True
        out.append({"t": k["t"], "v": round(lower if up else upper, 2), "up": up})
    return out


def where(price, levels):
    """Where the price sits among the pivot levels, e.g. "between R1 and R2" or "above R5"."""
    if not levels:
        return ""
    lv = sorted(levels, key=lambda x: x["price"])
    if price < lv[0]["price"]:
        return f"below {lv[0]['name']}"
    for a, b in zip(lv, lv[1:]):
        if a["price"] <= price < b["price"]:
            return f"between {a['name']} and {b['name']}"
    return f"above {lv[-1]['name']}"


def indicator(candles, since=None):
    """Pivots and trend for a chart. `candles` is the full history (the pivots need the previous
    period); `since` is the time of the first candle shown, so only the visible part is sent."""
    if not candles:
        return None
    basis, levels = pivot_levels(candles)
    full = supertrend(candles)
    flips = [{"t": b["t"], "up": b["up"], "price": b["v"]} for a, b in zip(full, full[1:]) if a["up"] != b["up"]]
    state = None
    if full:
        state = {"up": full[-1]["up"], "line": full[-1]["v"], "since": flips[-1]["t"] if flips else full[0]["t"]}
    st = full
    if since is not None:
        st = [x for x in full if x["t"] >= since]
        flips = [f for f in flips if f["t"] >= since]
    price = candles[-1]["c"]
    return {"basis": basis, "pivots": levels, "where": where(price, levels),
            "trend": st, "flips": flips, "state": state}
