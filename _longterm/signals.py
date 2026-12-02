"""Buy and exit signals for long-term holders, from daily closes (checked once a day after the close).

Buy signals (for good businesses only; the server checks the scorecard first):
  uptrend    closed above its 200-day average for the first time in a while, with that average not falling
  golden     the 50-day average crossed above the 200-day average
  breakout   closed at a new 52-week high on at least 1.5x its usual volume
  support    in an uptrend, the price dipped to its 50-day (or 200-day) average in the last few sessions and
             today closed above yesterday's high: the average held as support and buyers came back

Exit / caution signals:
  breakdown  closed more than 3% below its 200-day average (the long-term uptrend is broken)
  death      the 50-day average crossed below the 200-day average
  stretched  closed 50%+ above its 200-day average: consider booking part of the profit
For a holding the server adds a trailing stop (a fall of 15-25% from the highest close since buying, by
horizon) and a check that the business itself hasn't weakened (score or red flags).

These are rules, not predictions: they say the trend has turned or held, which is when a long-term buyer
adds with the market on their side, and when the reason to hold has changed.
"""

TEXT = {
    "uptrend": ("Uptrend started", "closed above its 200-day average (₹{dma200:,.0f}), which is no longer falling"),
    "golden": ("Golden cross", "its 50-day average crossed above the 200-day average: the medium-term trend turned up"),
    "breakout": ("Breakout", "closed at a new 52-week high (₹{close:,.0f}) on {vol:.1f}x its usual volume"),
    "support": ("Bounced off support", "dipped to its {level} (₹{lvl:,.0f}) and closed back above yesterday's high: "
                                       "the support held"),
    "breakdown": ("Trend broken", "closed {pct:.1f}% below its 200-day average (₹{dma200:,.0f}): the long-term uptrend is broken"),
    "death": ("Death cross", "its 50-day average crossed below the 200-day average: the trend is weakening"),
    "stretched": ("Stretched", "is {pct:.0f}% above its 200-day average: consider booking part of the profit"),
}
BUY = ("uptrend", "golden", "breakout", "support")
EXIT = ("breakdown", "death", "stretched")
TRAIL = {"1-3": 15, "3-5": 20, "5+": 25}                 # trailing stop (% below the highest close since buying)


def _sma(vals, n, end):
    """Average of vals[end-n+1 .. end], or None."""
    if end + 1 < n:
        return None
    return sum(vals[end - n + 1:end + 1]) / n


def detect(candles):
    """Signals on the last candle: [{"kind", "title", "text", "close", ...}]. Needs 260+ sessions."""
    c = [x for x in candles or [] if x.get("c")]
    if len(c) < 260:
        return []
    close = [float(x["c"]) for x in c]
    high = [float(x.get("h") or x["c"]) for x in c]
    low = [float(x.get("l") or x["c"]) for x in c]
    vol = [float(x.get("v") or 0) for x in c]
    i = len(c) - 1
    d200, d200y, d200m = _sma(close, 200, i), _sma(close, 200, i - 1), _sma(close, 200, i - 20)
    d50, d50y = _sma(close, 50, i), _sma(close, 50, i - 1)
    out = []

    def add(kind, **kw):
        title, text = TEXT[kind]
        out.append({"kind": kind, "side": "buy" if kind in BUY else "exit", "title": title, "text": text.format(**kw),
                    "close": round(close[i], 2), "t": c[i]["t"]})

    rising = d200 >= d200m * 0.995                       # flat or rising over a month
    if close[i] > d200 and close[i - 1] <= d200y and rising and max(close[i - 10:i]) <= _sma(close, 200, i - 1) * 1.01:
        add("uptrend", dma200=d200)
    if d50 > d200 and d50y <= d200y:
        add("golden")
    prev_high = max(high[i - 250:i])
    avg_vol = sum(vol[i - 50:i]) / 50 or 1
    if close[i] > prev_high and vol[i] >= 1.5 * avg_vol and max(close[i - 20:i]) <= prev_high:
        add("breakout", close=close[i], vol=vol[i] / avg_vol)
    if close[i] > d200 and d50 > d200 and rising:
        for name, n, avg in (("50-day average", 50, d50), ("200-day average", 200, d200)):
            touched = any(low[j] <= _sma(close, n, j) * 1.02 for j in range(i - 4, i))
            held = all(close[j] >= _sma(close, n, j) * 0.98 for j in range(i - 4, i + 1))
            if touched and held and close[i] > high[i - 1] and close[i] > avg:
                add("support", level=name, lvl=avg)
                break
    if close[i] < d200 * 0.97 and close[i - 1] >= d200y * 0.97:
        add("breakdown", pct=(1 - close[i] / d200) * 100, dma200=d200)
    if d50 < d200 and d50y >= d200y:
        add("death")
    if close[i] >= d200 * 1.5 and close[i - 1] < d200y * 1.5:
        add("stretched", pct=(close[i] / d200 - 1) * 100)
    return out


def holding_view(candles, buy_price, buy_t, horizon="3-5"):
    """How a holding stands: gain, highest close since buying, the trailing stop and whether it is hit."""
    c = [x for x in candles or [] if x.get("c")]
    if not c or not buy_price:
        return None
    since = [float(x["c"]) for x in c if x["t"] >= (buy_t or 0)] or [float(c[-1]["c"])]
    last = float(c[-1]["c"])
    peak = max(max(since), float(buy_price))
    trail = TRAIL.get(horizon, 20)
    stop = peak * (1 - trail / 100)
    prev_last = float(c[-2]["c"]) if len(c) > 1 else last
    return {"last": round(last, 2), "gain_pct": round((last / buy_price - 1) * 100, 1), "peak": round(peak, 2),
            "trail_pct": trail, "stop": round(stop, 2), "stop_hit": last < stop,
            "stop_hit_today": last < stop <= prev_last}
