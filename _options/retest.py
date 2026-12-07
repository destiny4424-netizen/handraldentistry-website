"""(A copy of _trade/retest.py, the trading desk's Retest tab, with the scanner's key levels built in.)

Breakouts confirmed by a retest, on 15-minute candles (owner: "most of them just go above the level for a minute
and come back"). Nothing counts until all three steps happen, in order, on CLOSED 15-minute candles:

  1. break     a candle closes beyond the level (a wick through it doesn't count)
  2. retest    within the next 8 candles (2 hours) price comes back to the level (within 0.15 × ATR) and no candle
               closes back through it
  3. confirm   a later candle closes beyond the retest candle's high (low, for a sell)

  -> entry = that close, stop = just beyond the retest's extreme (0.1 × ATR past it, and past the level),
     target = the next level if it's at least 1.5R away and no more than 3R, else 2R.

A close back through the level (by more than 0.15 × ATR) before confirmation is a FAKE-OUT. No retest within
8 candles: the move ran away without one (not taken; chasing is how fake-outs hurt).

Levels: yesterday's and last week's high / low and the daily swing highs / lows (the Meridian scanner's
htf_levels below), from daily candles built out of the 15-minute ones.

Golden cross (death cross for sells): the 15-minute 50 EMA crossing the 200 EMA today, after being clearly on the
other side (by 0.25 × ATR or more within the last 25 candles, so a flat stock's tangled averages don't count),
confirmed the same way with the 50 EMA as the level that must hold (a close beyond the 200 EMA the other way is the
fake-out).
"""
from datetime import date, timedelta

LEVEL_WEIGHT = {"PWH": 5, "PWL": 5, "PDH": 4, "PDL": 4, "Swing H": 3, "Swing L": 3}


def _day(t):
    return (t + 19800) // 86400        # IST calendar day


def htf_levels(daily, session_day):
    """Key levels from daily candles before `session_day` (IST day number): a copy of the scanner's own
    (_scanner/breakout.py), so the Options Lab stands alone."""
    days = [d for d in daily if _day(d["t"]) < session_day]
    if not days:
        return []
    levels = [("PDH", days[-1]["h"]), ("PDL", days[-1]["l"])]

    week = lambda d: (date(1970, 1, 1) + timedelta(days=_day(d["t"]))).isocalendar()[:2]
    this_week = (date(1970, 1, 1) + timedelta(days=session_day)).isocalendar()[:2]
    earlier = [d for d in days if week(d) < this_week]
    if earlier:
        last_week = [d for d in earlier if week(d) == week(earlier[-1])]
        levels += [("PWH", max(d["h"] for d in last_week)), ("PWL", min(d["l"] for d in last_week))]

    recent, k = days[-60:], 2
    for i in range(k, len(recent) - k):
        win = recent[i - k:i + k + 1]
        if recent[i]["h"] == max(d["h"] for d in win):
            levels.append(("Swing H", recent[i]["h"]))
        if recent[i]["l"] == min(d["l"] for d in win):
            levels.append(("Swing L", recent[i]["l"]))

    merged = []                                         # levels closer than 0.2%: one level, the most important name
    for name, price in sorted(levels, key=lambda l: l[1]):
        w = LEVEL_WEIGHT[name]
        if merged and abs(price - merged[-1]["price"]) / merged[-1]["price"] < 0.002:
            m = merged[-1]
            m["hits"] += 1
            if w > m["weight"]:
                m.update(name=name, price=price, weight=w)
        else:
            merged.append({"name": name, "price": price, "weight": w, "hits": 1})
    for m in merged:
        m["weight"] += min(2, m["hits"] - 1)
    return merged


WAIT = 8                                                 # candles allowed for the retest (2 hours)
TOL, STOP_PAD = 0.15, 0.10                               # × ATR


def atr(bars, n=14):
    out, prev = [None] * len(bars), None
    tr = [b["h"] - b["l"] if i == 0 else max(b["h"] - b["l"], abs(b["h"] - bars[i - 1]["c"]), abs(b["l"] - bars[i - 1]["c"]))
          for i, b in enumerate(bars)]
    s = 0.0
    for i, v in enumerate(tr):
        if prev is None:
            s += v
            if i == n - 1:
                prev = s / n
            else:
                continue
        else:
            prev = (v + (n - 1) * prev) / n
        out[i] = prev
    return out


def ema(vals, n):
    out, k, e = [None] * len(vals), 2 / (n + 1), None
    for i, v in enumerate(vals):
        if e is None:
            if i == n - 1:
                e = sum(vals[:n]) / n
            else:
                continue
        else:
            e = v * k + e * (1 - k)
        out[i] = e
    return out


def daily_from(c15):
    days, out = {}, []
    for c in c15:
        d = _day(c["t"])
        if d not in days:
            days[d] = {"t": c["t"], "o": c["o"], "h": c["h"], "l": c["l"], "c": c["c"], "v": c.get("v", 0)}
            out.append(days[d])
        else:
            x = days[d]
            x["h"], x["l"], x["c"], x["v"] = max(x["h"], c["h"]), min(x["l"], c["l"]), c["c"], x["v"] + c.get("v", 0)
    return out


def follow(bars, i, side, level_at, hold_at, a, levels_beyond, kind, name):
    """From the breakout candle i: the retest, the confirmation or the fake-out. level_at(j) = the level that must
    hold at candle j (fixed for key levels, the 50 EMA for a cross); hold_at(j) = the line a close may not cross."""
    d = _day(bars[i]["t"])
    tol = TOL * a
    ev = {"kind": kind, "name": name, "dir": side, "level": round(level_at(i), 2), "break_i": i, "break_t": bars[i]["t"],
          "status": "waiting", "retest_i": None, "confirm_i": None}
    rt = None                                           # the retest candle
    for j in range(i + 1, len(bars)):
        b = bars[j]
        if _day(b["t"]) != d:
            break
        lv, hold = level_at(j), hold_at(j)
        if (b["c"] - hold) * side < -tol:               # closed back through: a fake-out
            ev.update(status="fake-out", fail_i=j, fail_t=b["t"])
            return ev
        if rt is None:
            touched = (b["l"] <= lv + tol) if side == 1 else (b["h"] >= lv - tol)
            if touched:
                rt = j
                ev.update(status="retesting", retest_i=j, retest_t=b["t"])
            elif j - i >= WAIT:
                ev.update(status="ran away")            # no pullback within 2 hours: not chased
                return ev
            continue
        trigger = bars[rt]["h"] if side == 1 else bars[rt]["l"]
        if (b["c"] - trigger) * side > 0:               # resumption: confirmed
            ext = min(x["l"] for x in bars[rt:j + 1]) if side == 1 else max(x["h"] for x in bars[rt:j + 1])
            stop = (min(ext, lv) - STOP_PAD * a) if side == 1 else (max(ext, lv) + STOP_PAD * a)
            entry = b["c"]
            risk = abs(entry - stop)
            if risk <= 0:
                return ev
            ahead = sorted((p for p in levels_beyond if (p - entry) * side >= 1.5 * risk and (p - entry) * side <= 3 * risk),
                           key=lambda p: (p - entry) * side)
            tgt = ahead[0] if ahead else entry + side * 2 * risk
            ev.update(status="confirmed", confirm_i=j, confirm_t=b["t"], entry=round(entry, 2), sl=round(stop, 2),
                      tgt=round(tgt, 2), rr=round(abs(tgt - entry) / risk, 2))
            return ev
        if (b["l"] <= lv + tol) if side == 1 else (b["h"] >= lv - tol):
            rt = j                                      # tested again: confirm from this latest test
            ev["retest_i"], ev["retest_t"] = rt, bars[rt]["t"]
    return ev


def scan(bars):
    """Today's (the last session's) breakouts of key levels and golden / death crosses, each followed through
    break -> retest -> confirm (or fake-out). bars: closed 15-minute candles, oldest first, several sessions."""
    if len(bars) < 30:
        return []
    d = _day(bars[-1]["t"])
    first = next(k for k, b in enumerate(bars) if _day(b["t"]) == d)
    if first == 0:
        return []
    A = atr(bars)
    levels = htf_levels(daily_from(bars), d)
    prices = [lv["price"] for lv in levels]
    out = []
    for lv in levels:
        L = lv["price"]
        for side in (1, -1):
            i = first
            while i < len(bars):
                prev, b = bars[i - 1], bars[i]
                if (b["c"] - L) * side > 0 and (prev["c"] - L) * side <= 0:   # this candle closed through it
                    a = A[i] or abs(b["h"] - b["l"]) or 1e-9
                    ev = follow(bars, i, side, lambda j, L=L: L, lambda j, L=L: L, a,
                                [p for p in prices if (p - L) * side > 0], "level", lv["name"])
                    out.append(ev)
                    if ev["status"] != "fake-out":
                        break                           # one live breakout of each level each way
                    i = ev["fail_i"]                    # after a fake-out, a later clean break counts again
                i += 1
    closes = [b["c"] for b in bars]
    e50, e200 = ema(closes, 50), ema(closes, 200)
    for i in range(max(first, 1), len(bars)):
        if None in (e50[i], e200[i], e50[i - 1], e200[i - 1]):
            continue
        for side in (1, -1):
            if (e50[i] - e200[i]) * side > 0 and (e50[i - 1] - e200[i - 1]) * side <= 0:
                a = A[i] or 1e-9
                before = [(e200[k] - e50[k]) * side for k in range(max(0, i - 25), i) if e50[k] is not None and e200[k] is not None]
                if not before or max(before) < 0.25 * a:
                    continue                            # the averages were tangled (a flat stock): not a real cross
                out.append(follow(bars, i, side, lambda j: e50[j], lambda j: e200[j], a, prices, "cross",
                                  "Golden cross (50/200 EMA)" if side == 1 else "Death cross (50/200 EMA)"))
    for ev in out:
        for k in ("break_i", "retest_i", "confirm_i", "fail_i"):
            ev.pop(k, None)
    return out


RANK = {"confirmed": 0, "retesting": 1, "waiting": 2, "fake-out": 3, "ran away": 4}


def best(events):
    """The one event to show for a stock: the most advanced (confirmed first), then the latest."""
    if not events:
        return None
    return sorted(events, key=lambda e: (RANK[e["status"]], -(e.get("confirm_t") or e.get("retest_t") or e["break_t"])))[0]
