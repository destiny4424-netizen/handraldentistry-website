"""Price-based (technical) checks for a long-term holding, from daily candles.

For an investor the chart answers two questions, not "where will it be tomorrow":
  1. Is the market agreeing with the business? A stock above a rising 200-day average, near its 52-week high
     and stronger than NIFTY is being bought by others too (momentum is one of the most persistent effects in
     stock returns: Jegadeesh & Titman 1993; the 52-week-high effect: George & Hwang 2004).
  2. Is now a sensible time to add? Far above the 200-day average, or with RSI very high, the price is stretched
     and buying in parts or waiting for a pullback is usually better.

candles: list of {"t": unix seconds, "o", "h", "l", "c", "v"}, oldest first.
"""
import math

DAYS_YEAR = 248                                       # NSE trading sessions in a year (about)


def sma(vals, n):
    return sum(vals[-n:]) / n if len(vals) >= n else None


def rsi(closes, n=14):
    """Wilder's RSI of the last close."""
    if len(closes) <= n:
        return None
    gains = [max(b - a, 0) for a, b in zip(closes, closes[1:])]
    losses = [max(a - b, 0) for a, b in zip(closes, closes[1:])]
    ag, al = sum(gains[:n]) / n, sum(losses[:n]) / n
    for g, l in zip(gains[n:], losses[n:]):
        ag, al = (ag * (n - 1) + g) / n, (al * (n - 1) + l) / n
    if al == 0:
        return 100.0
    return 100 - 100 / (1 + ag / al)


def weekly(candles):
    """Daily candles -> weekly closes (last close of each ISO week)."""
    import datetime as _dt
    out, key = [], None
    for c in candles:
        k = _dt.datetime.fromtimestamp(c["t"] + 19800, _dt.timezone.utc).isocalendar()[:2]
        if k != key:
            out.append(c["c"])
            key = k
        else:
            out[-1] = c["c"]
    return out


def max_drawdown(closes):
    peak, worst = None, 0.0
    for c in closes:
        peak = c if peak is None or c > peak else peak
        worst = min(worst, c / peak - 1)
    return worst * 100


def ret(closes, n):
    return (closes[-1] / closes[-1 - n] - 1) * 100 if len(closes) > n and closes[-1 - n] > 0 else None


def analyse(candles, index_closes=None):
    """The technical picture of a stock, or None with fewer than 60 sessions of data."""
    candles = [c for c in candles or [] if c.get("c")]
    if len(candles) < 60:
        return None
    closes = [float(c["c"]) for c in candles]
    last = closes[-1]
    year = candles[-DAYS_YEAR:]
    hi52 = max(float(c.get("h") or c["c"]) for c in year)
    lo52 = min(float(c.get("l") or c["c"]) for c in year)
    d50, d200 = sma(closes, 50), sma(closes, 200)
    d200_prev = sma(closes[:-21], 200) if len(closes) >= 221 else None
    w = weekly(candles)
    w30 = sma(w, 30)
    rets = [math.log(b / a) for a, b in zip(closes[-DAYS_YEAR:], closes[-DAYS_YEAR + 1:]) if a > 0 and b > 0]
    vol = (sum(r * r for r in rets) / len(rets) - (sum(rets) / len(rets)) ** 2) ** 0.5 * math.sqrt(DAYS_YEAR) * 100 \
        if len(rets) > 20 else None
    value = [float(c["c"]) * float(c.get("v") or 0) for c in candles[-60:]]
    out = {
        "price": round(last, 2), "sessions": len(closes), "as_of": candles[-1]["t"],
        "dma50": round(d50, 2) if d50 else None, "dma200": round(d200, 2) if d200 else None,
        "dma200_rising": (d200 > d200_prev) if d200 and d200_prev else None,
        "above_200": (last > d200) if d200 else None,
        "golden": (d50 > d200) if d50 and d200 else None,
        "from_200_pct": round((last / d200 - 1) * 100, 1) if d200 else None,
        "high52": round(hi52, 2), "low52": round(lo52, 2),
        "from_high_pct": round((last / hi52 - 1) * 100, 1),
        "above_low_pct": round((last / lo52 - 1) * 100, 1) if lo52 > 0 else None,
        "rsi": round(rsi(closes), 1) if rsi(closes) is not None else None,
        "rsi_weekly": round(rsi(w), 1) if rsi(w) is not None else None,
        "above_30w": (w[-1] > w30) if w30 else None,
        "ret_3m": ret(closes, 62), "ret_6m": ret(closes, 124), "ret_1y": ret(closes, DAYS_YEAR),
        "cagr_3y": None, "volatility": round(vol, 1) if vol else None,
        "drawdown_3y": round(max_drawdown(closes[-3 * DAYS_YEAR:]), 1),
        "traded_value_cr": round(sum(value) / len(value) / 1e7, 2) if value else None,
        "rs_1y": None,
    }
    if len(closes) > 3 * DAYS_YEAR - 5:
        first = closes[-min(len(closes), 3 * DAYS_YEAR)]
        out["cagr_3y"] = round(((last / first) ** (1 / 3) - 1) * 100, 1) if first > 0 else None
    for k in ("ret_3m", "ret_6m", "ret_1y"):
        out[k] = round(out[k], 1) if out[k] is not None else None
    if index_closes and len(index_closes) > DAYS_YEAR and out["ret_1y"] is not None:
        out["index_ret_1y"] = round(ret(index_closes, DAYS_YEAR), 1)
        out["rs_1y"] = round(out["ret_1y"] - out["index_ret_1y"], 1)
    # Where adding is sensible: between the 200-day and 50-day averages when the trend is up.
    if d50 and d200:
        lo, hi = sorted((d50, d200))
        out["zone"] = [round(lo, 2), round(max(hi, lo * 1.03), 2)]
    return out


def chart(candles, n=750):
    """Weekly points for the price chart (date, close, 50-day, 200-day) over about 3 years."""
    candles = [c for c in candles or [] if c.get("c")][-(n + 200):]
    closes = [float(c["c"]) for c in candles]
    pts = []
    for i in range(max(0, len(candles) - n), len(candles), 5):
        j = min(i, len(candles) - 1)
        pts.append([candles[j]["t"], round(closes[j], 2),
                    round(sum(closes[j - 49:j + 1]) / 50, 2) if j >= 49 else None,
                    round(sum(closes[j - 199:j + 1]) / 200, 2) if j >= 199 else None])
    if candles and (not pts or pts[-1][0] != candles[-1]["t"]):
        j = len(candles) - 1
        pts.append([candles[j]["t"], round(closes[j], 2), round(sma(closes, 50), 2) if j >= 49 else None,
                    round(sma(closes, 200), 2) if j >= 199 else None])
    return pts
