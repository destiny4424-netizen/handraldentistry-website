"""Odds check ("time machine"): before a trade, replay the rest of today's session thousands of times and count how
often the target is hit before the stop-loss. A simulation from the stock's own recent behaviour, not a prediction.

How a replay is built:
  - From the last ~20 sessions of 15-minute candles, every candle is kept as its moves relative to the previous close
    (open, high, low, close as ratios), filed under its time of day (09:15, 09:30, ...).
  - From the entry price, each remaining candle of the day is drawn at random from history at the same time of day
    (one slot either side too), scaled to today's volatility (today's candle ranges vs. the usual ones at those times,
    kept between 0.5x and 2x), and checked against the stop and the target.
  - A candle that reaches both counts as the stop (we can't know which came first: the cautious answer).
  - A replay that hits neither ends at the last candle (15:15), as an intraday trade would be squared off.
Standard library only; random with a fixed seed so the same question gives the same answer.
"""
import random
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))
FIRST, LAST = 9 * 60 + 15, 15 * 60 + 15         # first and last 15-minute candle of a session (minutes after midnight)
SLOTS = list(range(FIRST, LAST + 1, 15))        # 25 candles a day
MIN_DAYS = 5
FAN = 60                                        # paths kept for the picture


def _ist(t):
    return datetime.fromtimestamp(t, IST)


def _slot(t):
    d = _ist(t)
    m = d.hour * 60 + d.minute
    return SLOTS.index(m) if m in SLOTS else None


def library(bars, today):
    """Past sessions' candles as ratios to the previous close, by slot index; and the usual range per slot."""
    by_slot, rng = {i: [] for i in range(len(SLOTS))}, {i: [] for i in range(len(SLOTS))}
    prev, days = None, set()
    for b in bars:
        if prev is None or not prev["c"]:
            prev = b
            continue
        i, day = _slot(b["t"]), _ist(b["t"]).date()
        if i is not None and day != today:
            pc = prev["c"]
            by_slot[i].append((b["o"] / pc, b["h"] / pc, b["l"] / pc, b["c"] / pc))
            rng[i].append((b["h"] - b["l"]) / pc)
            days.add(day)
        prev = b
    avg = {i: (sum(v) / len(v) if v else None) for i, v in rng.items()}
    return by_slot, avg, len(days)


def vol_scale(bars, today, avg):
    """Today's candle ranges against the usual ones at the same times (1.0 if nothing to compare yet)."""
    r, prev = [], None
    for b in bars:
        if prev and _ist(b["t"]).date() == today and prev["c"]:
            i = _slot(b["t"])
            if i is not None and avg.get(i):
                r.append(((b["h"] - b["l"]) / prev["c"]) / avg[i])
        prev = b
    if not r:
        return 1.0
    return max(0.5, min(2.0, sum(r) / len(r)))


def next_slot(now):
    """Index of the next candle still to come today, and whether that's today (False: the next session from 09:15)."""
    m = now.hour * 60 + now.minute
    if now.weekday() >= 5 or m >= LAST + 15:
        return 0, False
    if m < FIRST:
        return 0, True
    return min(len(SLOTS) - 1, (m - FIRST) // 15 + 1 if m < LAST else len(SLOTS) - 1), True


def simulate(bars, side, entry, sl, tgt, now, n=10000, seed=7):
    side = 1 if str(side).upper() in ("BUY", "1", "LONG") else -1
    if not (entry > 0 and sl > 0 and tgt > 0):
        return {"error": "Fill in a stop-loss and a target first"}
    if (tgt - sl) * side <= 0:
        return {"error": "The target and stop-loss are the wrong way round for a " + ("buy" if side == 1 else "sell")}
    if (tgt - entry) * side <= 0:
        return {"error": f"The price ({entry:,.2f}) is already past the target"}
    if (entry - sl) * side <= 0:
        return {"error": f"The price ({entry:,.2f}) is already past the stop-loss"}
    today = now.date()
    by_slot, avg, days = library(bars, today)
    if days < MIN_DAYS:
        return {"error": f"Not enough history ({days} sessions of 15-minute candles; need {MIN_DAYS})"}
    start, same_day = next_slot(now)
    k = vol_scale(bars, today, avg) if same_day else 1.0
    pools = []
    for i in range(start, len(SLOTS)):
        # the 09:15 candle carries the overnight gap: never mixed with its neighbours
        pool = by_slot[0] if i == 0 else by_slot[i] + (by_slot[i - 1] if i > 1 else []) + by_slot.get(i + 1, [])
        pools.append(pool or [(1, 1, 1, 1)])
    risk = abs(entry - sl)
    rnd = random.Random(seed)
    win = loss = 0
    t_win, end_r, fan = [], [], []
    for p in range(n):
        px, path, res = entry, [entry], None
        for j, pool in enumerate(pools):
            o, h, l, c = rnd.choice(pool)
            hi, lo, cl = px * (1 + (h - 1) * k), px * (1 + (l - 1) * k), px * (1 + (c - 1) * k)
            hit_sl = lo <= sl if side == 1 else hi >= sl
            hit_tg = hi >= tgt if side == 1 else lo <= tgt
            if hit_sl:
                res, px = "stop", sl
            elif hit_tg:
                res, px = "target", tgt
            else:
                px = cl
            path.append(px)
            if res:
                break
        if res == "target":
            win += 1
            t_win.append(j + 1)
            end_r.append((tgt - entry) * side / risk)
        elif res == "stop":
            loss += 1
            end_r.append(-1.0)
        else:
            end_r.append((px - entry) * side / risk)
        if p < FAN:
            fan.append([round(x, 2) for x in path])
    t_win.sort()
    first = (SLOTS[start] if same_day else FIRST)
    return {
        "n": n, "target": round(100 * win / n, 1), "stop": round(100 * loss / n, 1),
        "open": round(100 * (n - win - loss) / n, 1), "avg_r": round(sum(end_r) / n, 2),
        "rr": round(abs(tgt - entry) / risk, 2),
        "median_min": t_win[len(t_win) // 2] * 15 if t_win else None,
        "candles": len(pools), "from": "%02d:%02d" % divmod(first, 60), "today": same_day,
        "vol": round(k, 2), "days": days, "fan": fan,
        "entry": entry, "sl": sl, "tgt": tgt, "side": "BUY" if side == 1 else "SELL",
    }
