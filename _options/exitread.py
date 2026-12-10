"""Reading a trade after entry: get out when the chart or the option sellers say the move is over, instead of waiting
for 15:15. The fixed stop stays the safety net, and 15:15 the last resort.

read() is called once per closed candle (index options and BTST: 5-minute, stocks: 15-minute) with everything since
the entry candle. For a buy (side +1); a sell (side -1) is the mirror. The first rule that fires is the exit:

  higher low   once the trade has moved `ARM_R` (0.5) × its risk in its favour, a close below the last higher low
               (a candle that closed lower than the candles either side of it, after entry) -> the up-move's structure
               is broken ("higher low broken"; for a sell: "lower high broken")
  reversal     while in profit, one candle against the trade at least `REV_X` (2) × the average size of the candles
               before it -> a sharp reversal candle
  wall         price came within `buf` of the option wall in its way (call wall for a buy, put wall for a sell) and
               then closed back more than `buf` away from it -> rejected at the wall
  sellers      over the last `OI_N` (3) candles the option writers built against the trade: near the money, call OI
               added − put OI added (for a buy) is at least `OI_SHARE` (8%) of the open interest there, and price
               made no new best in those candles -> "call writers building" ("put writers building" for a sell)

closes: the underlying's closes, closes[0] = the entry candle's close. sizes: each candle's high − low (when there
are no highs and lows, the size of each close-to-close move is used). oi: [(call OI, put OI)] near the money, one per
close (or None). Returns {"why", "text"} or None.
"""
ARM_R = 0.5
REV_X = 2.0
OI_N = 3
OI_SHARE = 0.08

WORDS = {"higher low broken": "Trend broken", "lower high broken": "Trend broken", "reversal candle": "Sharp reversal",
         "rejected at the wall": "Rejected at the wall", "call writers building": "Sellers against it",
         "put writers building": "Sellers against it", "trend over": "Trend over"}


def _fmt(x):
    return f"{x:,.2f}" if abs(x) < 10000 else f"{x:,.0f}"


def read(closes, side, risk, oi=None, wall=None, buf=None, sizes=None, avg=None):
    """avg: the day's average price now, for a trade WITH the day's trend. Then the higher-low rule (which cuts a trend
    trade on every ordinary rally) is replaced by: out only on a close back across the day's average by more than
    `buf` ("trend over")."""
    n = len(closes)
    if n < 2 or not risk or risk <= 0:
        return None
    entry, last = closes[0], closes[-1]
    gain = [(c - entry) * side for c in closes]
    best = max(gain)
    # 1. structure: the trend's own line (with the trend), else the last higher low (lower high for a sell)
    if avg is not None:
        if (last - avg) * side < -(buf or 0):
            return {"why": "trend over", "text": f"closed {_fmt(last)}, back {'below' if side > 0 else 'above'} the day's average {_fmt(avg)}"}
    elif best >= ARM_R * risk:
        armed_at = next(i for i, g in enumerate(gain) if g >= ARM_R * risk)
        pivot = None
        for i in range(max(1, armed_at), n - 1):
            if (closes[i] - closes[i - 1]) * side < 0 and (closes[i + 1] - closes[i]) * side > 0:
                pivot = closes[i]                              # a swing low (high for a sell) of closes
        if pivot is not None and (last - pivot) * side < 0:
            why = "higher low broken" if side > 0 else "lower high broken"
            return {"why": why, "text": f"closed {_fmt(last)}, {'below the last higher low' if side > 0 else 'above the last lower high'} {_fmt(pivot)}"}
    # 2. a sharp candle against the trade while in profit
    if sizes is None:
        sizes = [0.0] + [abs(closes[i] - closes[i - 1]) for i in range(1, n)]
    prev = [s for s in sizes[max(0, n - 11):n - 1] if s > 0]
    move = (last - closes[-2]) * side
    if gain[-2] > 0 and prev and move < 0 and -move >= REV_X * (sum(prev) / len(prev)) and len(prev) >= 3:
        return {"why": "reversal candle", "text": f"a {_fmt(-move)}-point candle against it, {(-move) / (sum(prev) / len(prev)):.1f}× the usual size"}
    # 3. rejected at the wall in its way
    if wall and buf:
        came = any((wall - c) * side <= buf for c in closes[1:-1])
        if came and (wall - last) * side > buf and gain[-1] < best:
            kind = "call" if side > 0 else "put"
            return {"why": "rejected at the wall", "text": f"reached the {kind} wall {_fmt(wall)} and was pushed back to {_fmt(last)}"}
    # 4. the option writers building against it, with price stalling
    if oi and len(oi) >= OI_N + 1 and len(oi) == n and all(o is not None for o in oi[-OI_N - 1:]):
        (c0, p0), (c1, p1) = oi[-OI_N - 1], oi[-1]
        dc, dp = c1 - c0, p1 - p0
        against = (dc - dp) if side > 0 else (dp - dc)
        total = max(c1 + p1, 1.0)
        stalled = max(gain[-OI_N:]) < best or best <= 0
        if against >= OI_SHARE * total and stalled:
            who = "call" if side > 0 else "put"
            return {"why": f"{who} writers building",
                    "text": f"near the money, {'calls' if side > 0 else 'puts'} +{_k(dc if side > 0 else dp)} vs "
                            f"{'puts' if side > 0 else 'calls'} {_k(dp if side > 0 else dc, sign=True)} in the last {OI_N} candles, price stalling"}
    return None


def _k(x, sign=False):
    s = f"{abs(x) / 1e3:,.0f}k" if abs(x) >= 1e3 else f"{abs(x):,.0f}"
    return (("+" if x >= 0 else "−") + s) if sign else s


def near_oi(chain, strike, step, width=2):
    """(call OI, put OI) summed over `width` strikes either side of `strike` (fixed strikes, so a moving price doesn't
    change which strikes are counted). chain: {strike: {"CE": {"oi"}, "PE": {"oi"}}}."""
    if not chain:
        return None
    ce = pe = 0.0
    seen = False
    for i in range(-width, width + 1):
        row = chain.get(float(strike + i * step)) or chain.get(strike + i * step)
        if row:
            seen = True
            ce += float((row.get("CE") or {}).get("oi") or 0)
            pe += float((row.get("PE") or {}).get("oi") or 0)
    return (ce, pe) if seen else None
