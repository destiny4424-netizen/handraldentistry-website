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

5-minute mode (step=5, stop_close=True; the ticket and the index setups, owner's rule of 11 Dec 2026): the same
replay on 5-minute candles, and the stop counts only when a replayed candle CLOSES past it (out at that close, so a
loss can be a little more than 1R); a wick through that closes back goes on. Replays end at 15:15.

grade(): how good the odds are for the trade's own risk:reward (owner, 11 Dec 2026: "if target first is how much
percentage is good to trade, at what percentage to avoid"). Break-even = the target-first share at which wins pay for
losses (1:2 needs 33%, 1:1 needs 50%); good from 10 points above it with +0.15R a trade on average; avoid below
3 points above it, or when the average trade loses.
"""
import random
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))
FIRST, LAST = 9 * 60 + 15, 15 * 60 + 15         # first and last 15-minute candle of a session (minutes after midnight)
SLOTS = list(range(FIRST, LAST + 1, 15))        # 25 candles a day
GOOD_EDGE, OK_EDGE, GOOD_AVG = 10, 3, 0.15      # grade(): points above break-even, and average R a trade


def slots_for(step):
    """Candle start times of a session: 15-minute candles to 15:15 (as before), 5-minute ones to 15:10 (square-off)."""
    return SLOTS if step == 15 else list(range(FIRST, LAST, step))
MIN_DAYS = 5
FAN = 60                                        # paths kept for the picture


def _ist(t):
    return datetime.fromtimestamp(t, IST)


def _slot(t, slots=SLOTS):
    d = _ist(t)
    m = d.hour * 60 + d.minute
    return slots.index(m) if m in slots else None


def library(bars, today, slots=SLOTS):
    """Past sessions' candles as ratios to the previous close, by slot index; and the usual range per slot."""
    by_slot, rng = {i: [] for i in range(len(slots))}, {i: [] for i in range(len(slots))}
    prev, days = None, set()
    for b in bars:
        if prev is None or not prev["c"]:
            prev = b
            continue
        i, day = _slot(b["t"], slots), _ist(b["t"]).date()
        if i is not None and day != today:
            pc = prev["c"]
            by_slot[i].append((b["o"] / pc, b["h"] / pc, b["l"] / pc, b["c"] / pc))
            rng[i].append((b["h"] - b["l"]) / pc)
            days.add(day)
        prev = b
    avg = {i: (sum(v) / len(v) if v else None) for i, v in rng.items()}
    return by_slot, avg, len(days)


def vol_scale(bars, today, avg, slots=SLOTS):
    """Today's candle ranges against the usual ones at the same times (1.0 if nothing to compare yet)."""
    r, prev = [], None
    for b in bars:
        if prev and _ist(b["t"]).date() == today and prev["c"]:
            i = _slot(b["t"], slots)
            if i is not None and avg.get(i):
                r.append(((b["h"] - b["l"]) / prev["c"]) / avg[i])
        prev = b
    if not r:
        return 1.0
    return max(0.5, min(2.0, sum(r) / len(r)))


def next_slot(now, step=15):
    """Index of the next candle still to come today, and whether that's today (False: the next session from 09:15)."""
    slots = slots_for(step)
    m = now.hour * 60 + now.minute
    end = LAST + 15 if step == 15 else LAST
    if now.weekday() >= 5 or m >= end:
        return 0, False
    if m < FIRST:
        return 0, True
    if step != 15:
        return min(len(slots) - 1, (m - FIRST) // step + 1), True
    return min(len(SLOTS) - 1, (m - FIRST) // 15 + 1 if m < LAST else len(SLOTS) - 1), True


def grade(o):
    """{"word": good / ok / avoid, "need", "good_from", "avoid_below", "why"} for a simulate() result."""
    if not o or o.get("error"):
        return None
    loss = o.get("loss_r") or 1.0                       # the average loss in R when the stop comes first
    need = 100 * loss / (o["rr"] + loss)                 # target-first share that breaks even
    good_from, avoid_below = need + GOOD_EDGE, need + OK_EDGE
    tp, avg = o["target"], o.get("avg_net", o["avg_r"])
    if avg <= 0 or tp < avoid_below:
        word = "avoid"
        why = (("the average trade loses after costs" if "avg_net" in o else "the average trade loses") if avg <= 0 else
               f"target first {tp}% is below break-even ({need:.0f}%)" if tp < need else
               f"target first {tp}% is too close to break-even ({need:.0f}%)")
    elif tp >= good_from and avg >= GOOD_AVG:
        word, why = "good", f"target first {tp}%, {tp - need:.0f} points above break-even"
    else:
        word, why = "ok", f"target first {tp}%: a small edge only, trade smaller"
    if word != "avoid" and o.get("open", 0) >= 50:
        word, why = "ok", f"{o['open']}% of the replays reach neither by 3:15: a slow trade"
    return {"word": word, "need": round(need), "good_from": round(good_from), "avoid_below": round(avoid_below), "why": why}


COST_PCT = 0.05                                  # brokerage, taxes and slippage of a round trip, % of the price
TRY_R = (1.0, 1.5, 2.0, 3.0)                     # other targets checked on the same replays


def _score(paths, tr, cost_r):
    """Target tr R away on the replays: target / stop / neither shares, average R (and after costs), the
    average loss and the average result of the ones that reach neither by 3:15."""
    n = len(paths) or 1
    win = loss = 0
    end_r, loss_r, open_r, at = [], [], [], []
    for fav, stop_r, last_r in paths:
        j = next((i for i, f in enumerate(fav) if f >= tr - 1e-9), None)
        if j is not None:
            win += 1
            end_r.append(tr)
            at.append(j + 1)
        elif stop_r is not None:
            loss += 1
            end_r.append(stop_r)
            loss_r.append(-stop_r)
        else:
            end_r.append(last_r)
            open_r.append(last_r)
    at.sort()
    avg = sum(end_r) / n
    return {"target": round(100 * win / n, 1), "stop": round(100 * loss / n, 1),
            "open": round(100 * (n - win - loss) / n, 1), "avg_r": round(avg, 2), "avg_net": round(avg - cost_r, 2),
            "loss_r": round(sum(loss_r) / len(loss_r), 2) if loss_r else 1.0,
            "open_r": round(sum(open_r) / len(open_r), 2) if open_r else None,
            "median_at": at[len(at) // 2] if at else None}


def other_targets(paths, out, entry, side, risk, cost_r):
    """The same replays with the target at 1R, 1.5R, 2R and 3R (and the one asked): which target pays best.
    [{r, price, target, avg_net, grade, mine, best}]."""
    rows = []
    for tr in sorted(set(TRY_R) | {round(out["rr"], 2)}):
        x = _score(paths, tr, cost_r)
        x.update(rr=tr)
        rows.append({"r": tr, "price": round(entry + side * tr * risk, 2), "target": x["target"], "stop": x["stop"],
                     "avg_net": x["avg_net"], "grade": (grade(x) or {}).get("word"), "mine": abs(tr - out["rr"]) < 0.01})
    top = max(rows, key=lambda r: r["avg_net"])
    top["best"] = True
    return rows


def simulate(bars, side, entry, sl, tgt, now, n=10000, seed=7, step=15, stop_close=False):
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
    slots = slots_for(step)
    by_slot, avg, days = library(bars, today, slots)
    if days < MIN_DAYS:
        return {"error": f"Not enough history ({days} sessions of {step}-minute candles; need {MIN_DAYS})"}
    start, same_day = next_slot(now, step)
    k = vol_scale(bars, today, avg, slots) if same_day else 1.0
    pools = []
    for i in range(start, len(slots)):
        # the 09:15 candle carries the overnight gap: never mixed with its neighbours
        pool = by_slot[0] if i == 0 else by_slot[i] + (by_slot[i - 1] if i > 1 else []) + by_slot.get(i + 1, [])
        pools.append(pool or [(1, 1, 1, 1)])
    risk = abs(entry - sl)
    rnd = random.Random(seed)
    # Each replay runs to its stop or to 3:15 (not only to the target), keeping how far it went the trade's way before
    # the stop: one set of replays then answers any target (other_targets), the same way as the main one.
    paths = []                                       # per replay: (best move the trade's way so far, per candle before
    fan = []                                         # the stop), R at the stop (None if not stopped), R at the last candle
    for p in range(n):
        px, path, fav, fav_at, stop_r, main_at = entry, [entry], [], None, None, None
        best = 0.0
        draws = [rnd.choice(pool) for pool in pools]     # all drawn first: every replay uses the same random numbers
        for j, (o, h, l, c) in enumerate(draws):
            hi, lo, cl = px * (1 + (h - 1) * k), px * (1 + (l - 1) * k), px * (1 + (c - 1) * k)
            if stop_close:                               # only a close past the stop counts; out at that close
                hit_sl = cl <= sl if side == 1 else cl >= sl
            else:
                hit_sl = lo <= sl if side == 1 else hi >= sl
            if hit_sl:
                stop_r = ((cl if stop_close else sl) - entry) * side / risk
                if main_at is None and p < FAN:
                    path.append(cl if stop_close else sl)
                break
            best = max(best, ((hi if side == 1 else lo) - entry) * side / risk)
            fav.append(best)
            px = cl
            if main_at is None:
                if (hi >= tgt if side == 1 else lo <= tgt):
                    main_at = j + 1
                    if p < FAN:
                        path.append(tgt)
                elif p < FAN:
                    path.append(px)
        if p < FAN:
            fan.append([round(x, 2) for x in path])
        paths.append((fav, stop_r, (px - entry) * side / risk))
    first = (slots[start] if same_day else FIRST)
    cost_r = COST_PCT / 100 * entry / risk
    main = _score(paths, abs(tgt - entry) / risk, cost_r)
    out = dict(main, n=n, rr=round(abs(tgt - entry) / risk, 2), step=step, stop_close=stop_close,
               candles=len(pools), **{"from": "%02d:%02d" % divmod(first, 60)}, today=same_day,
               vol=round(k, 2), days=days, fan=fan, entry=entry, sl=sl, tgt=tgt, side="BUY" if side == 1 else "SELL",
               cost_r=round(cost_r, 2))
    out["median_min"] = main["median_at"] * step if main["median_at"] else None
    out["grade"] = grade(out)
    out["targets"] = other_targets(paths, out, entry, side, risk, cost_r)
    out["grade"] = grade(out)
    return out
