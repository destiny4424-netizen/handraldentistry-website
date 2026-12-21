"""Test of a YouTube strategy: previous-day high / low breakouts on NIFTY, on 5-minute index candles.

Source: Booming Bulls, "My High Accuracy Gold Trading Strategy" (the NIFTY part, from 33:30). The video gives these rules
only by example; the exact numbers below are our reading of them, written down so they can be tested.

Levels: the previous session's high (PDH) and low (PDL), from its 5-minute candles.
"Buy higher, sell lower" (breakout trader). Long side below; the short side is the mirror at PDL.
  drive     Opening drive. The day opens above PDH and one of the first three candles (9:15-9:25) is strong:
            green, body at least 60% of its range, range at least the previous day's average candle, and it closes
            above everything earlier today. Buy its close.
  pullback  Touch, pull back, break ("never buy the first break directly"). The day opens below PDH. A candle reaches
            to within TOUCH points of PDH, then price pulls back at least PULLBACK points from the high since the touch,
            then a green candle closes above both PDH and that high. Buy its close.
  retest    After a 5-minute close above PDH, a later candle dips to within TOUCH points of PDH (or below it), and
            closes back above PDH, green. Buy its close.
Exits: stop 30 points (the video's NIFTY stop), target 60 points (1:2); also tested with a 45-point target (1:1.5).
  Checked on each later candle's high and low. If one candle reaches both, the stop is counted (the cautious reading).
  A candle that opens past the stop exits at its open. Anything open at 15:15 closes at the 15:15 price.
Day rules from the video: entries 9:15-14:30, one trade at a time, at most two trades a day (he stops after two stop
losses and takes "two chances a day").
Costs per NIFTY futures lot: ₹20 brokerage per order, STT 0.02% on the sell, exchange 0.00173%, SEBI fee, 18% GST,
0.002% stamp on the buy, and 1 point of slippage on each side.
Results are in index points and ₹ per lot of NIFTY futures. Option buying isn't modelled: if the signal has no edge on
the index, buying options on it (with time decay) won't add one.
"""
import gzip
import json
import math
import random
from datetime import date, datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))
OPEN, LAST_ENTRY, SQUARE_OFF = 9 * 60 + 15, 14 * 60 + 30, 15 * 60 + 10   # candle start minutes; 15:10 closes at 15:15
STOP, TARGETS = 30.0, (60.0, 45.0)
TOUCH, PULLBACK = 10.0, 15.0
MAX_TRADES = 2
WINDOW_DAYS = 85                         # Dhan's intraday candles: at most 90 days a request
SETUPS = ("drive", "pullback", "retest")
NAMES = {"drive": "Opening drive past PDH / PDL", "pullback": "Touch, pull back, break",
         "retest": "Retest of PDH / PDL", "all": "All three, as he'd trade them"}


# ── Data ──────────────────────────────────────────────────────────────────────────────────────
def request_body(sid, a, b, seg="IDX_I", inst="INDEX"):
    return {"securityId": str(sid), "exchangeSegment": seg, "instrument": inst, "interval": "5", "oi": False,
            "fromDate": f"{a:%Y-%m-%d} 09:15:00", "toDate": f"{b:%Y-%m-%d} 15:30:00"}


def parse(resp, vol=False):
    """[(epoch seconds, o, h, l, c)] from a /charts/intraday reply (arrays at the top or under data); with vol, each row
    also has the candle's volume (0 when Dhan sends none)."""
    d = resp.get("data", resp) if isinstance(resp, dict) else {}
    if not isinstance(d, dict) or not isinstance(d.get("close"), list):
        if isinstance(d, dict) and all(v in (None, [], {}) for v in d.values()):
            return []
        raise ValueError("Dhan's candle reply had no open/high/low/close arrays")
    ts = d.get("timestamp") or d.get("start_Time") or []
    out = []
    vs = d.get("volume") if isinstance(d.get("volume"), list) else []
    for n, (t, o, h, l, c) in enumerate(zip(ts, d["open"], d["high"], d["low"], d["close"])):
        if None in (t, o, h, l, c):
            continue
        t = int(t) // 1000 if int(t) > 1e12 else int(t)
        row = (t, float(o), float(h), float(l), float(c))
        if vol:
            v = vs[n] if n < len(vs) else 0
            row += (float(v or 0),)
        out.append(row)
    return out


def windows(start, end):
    base = date(2020, 1, 1)                 # a fixed calendar, so finished windows are reused from the cache
    a = base + timedelta(days=((start - base).days // WINDOW_DAYS) * WINDOW_DAYS)
    while a <= end:
        yield a, a + timedelta(days=WINDOW_DAYS - 1)
        a += timedelta(days=WINDOW_DAYS)


def fetch(post, sid, sessions, today, cache_dir=None, progress=None, label="NIFTY", seg="IDX_I", inst="INDEX", vol=False):
    """{date: [(minute, o, h, l, c)]} for about `sessions` trading days before today (today excluded).
    An index by default; seg="NSE_EQ", inst="EQUITY" for a stock. With vol, each candle also carries its volume."""
    start = today - timedelta(days=int(sessions * 7 / 5) + 20)
    wins = list(windows(start, today))
    rows = []
    for i, (a, b) in enumerate(wins):
        if progress:
            progress(i, len(wins), f"{label} candles from {a:%d %b %Y}")
        kind = "idx" if seg == "IDX_I" else ("eqv" if vol else "eq")
        f = cache_dir / f"{kind}5_{sid}_{a.isoformat()}.json.gz" if cache_dir else None
        got = None
        if f and f.exists():
            try:
                got = [tuple(r) for r in json.loads(gzip.decompress(f.read_bytes()))]
            except (OSError, ValueError):
                got = None
        if got is None:
            got = parse(post(request_body(sid, max(a, start), min(b, today), seg, inst)), vol)
            if f and b < today - timedelta(days=1):
                cache_dir.mkdir(parents=True, exist_ok=True)
                f.write_bytes(gzip.compress(json.dumps(got).encode()))
        rows += got
    return assemble(rows, today)


def assemble(rows, today=None):
    days = {}
    for r in rows:
        dt = datetime.fromtimestamp(r[0], IST)
        m = dt.hour * 60 + dt.minute
        if m < OPEN or m > 15 * 60 + 25 or (today and dt.date() >= today):
            continue
        days.setdefault(dt.date(), {})[m] = (m,) + tuple(r[1:])
    return {d: [v[m] for m in sorted(v)] for d, v in sorted(days.items()) if len(v) >= 40}   # skip broken days


# ── Signals ───────────────────────────────────────────────────────────────────────────────────
def signals(bars, pdh, pdl, avg_range, only=None):
    """Entry candidates for one day: [(bar index, side +1/-1, setup)], in time order, at most one per setup and side."""
    out, seen = [], set()
    first_open = bars[0][1]
    for side, lvl in ((1, pdh), (-1, pdl)):
        f = lambda x: side * x                      # flip prices so the short side reads like the long side
        hi = lambda b: f(b[2]) if side > 0 else f(b[3])
        lo = lambda b: f(b[3]) if side > 0 else f(b[2])
        L = f(lvl)
        best = -math.inf                            # highest (flipped) high so far today
        touched, peak, pulled, broke = False, -math.inf, False, False
        for i, (m, o, h, l, c) in enumerate(bars):
            O, C, H, Lo = f(o), f(c), hi(bars[i]), lo(bars[i])
            rng, body = h - l, C - O
            if m <= LAST_ENTRY:
                # drive: opened past the level, one of the first three candles is strong
                if f(first_open) > L and i < 3 and ("drive", side) not in seen and body > 0 and rng > 0 \
                        and body >= 0.6 * rng and rng >= avg_range and C > best:
                    out.append((i, side, "drive"))
                    seen.add(("drive", side))
                # pullback: opened below, touched, pulled back, broke the high since the touch
                if f(first_open) < L and ("pullback", side) not in seen and i > 0:
                    if touched and pulled and body > 0 and C > max(L, peak):
                        out.append((i, side, "pullback"))
                        seen.add(("pullback", side))
                    elif touched:
                        if C <= peak - PULLBACK:
                            pulled = True
                    if not touched and H >= L - TOUCH and C <= L:
                        touched = True
                    if touched:
                        peak = max(peak, H)
                # retest: after a close beyond the level, a dip back to it that closes beyond it again
                if broke and ("retest", side) not in seen and Lo <= L + TOUCH and C > L and body > 0:
                    out.append((i, side, "retest"))
                    seen.add(("retest", side))
            if C > L:
                broke = True
            best = max(best, H)
    out = [s for s in out if only is None or s[2] == only]
    return sorted(out)


def replay_day(day, bars, pdh, pdl, avg_range, target, only=None):
    trades, nxt = [], 0
    for i, side, setup in signals(bars, pdh, pdl, avg_range, only):
        if len(trades) >= MAX_TRADES:
            break
        if i < nxt:
            continue                                # still in the previous trade
        entry = bars[i][4]
        sl, tp = entry - side * STOP, entry + side * target
        exit_px, why, j = None, None, i
        for j in range(i + 1, len(bars)):
            m, o, h, l, c = bars[j]
            if side * (o - sl) <= 0:
                exit_px, why = o, "stop (gap)"
            elif (l <= sl) if side > 0 else (h >= sl):
                exit_px, why = sl, "stop"
            elif (h >= tp) if side > 0 else (l <= tp):
                exit_px, why = tp, "target"
            elif m >= SQUARE_OFF:
                exit_px, why = c, "15:15"
            if why:
                break
        if why is None:
            if i + 1 >= len(bars):
                continue
            exit_px, why = bars[-1][4], "day end"
        pts = side * (exit_px - entry)
        trades.append({"date": day.isoformat(), "setup": setup, "side": "BUY" if side > 0 else "SELL",
                       "level": round(pdh if side > 0 else pdl, 1), "in": hm(bars[i][0] + 5), "out": hm(bars[j][0] + 5),
                       "entry": round(entry, 1), "exit": round(exit_px, 1), "why": why, "pts": round(pts, 1),
                       "r": round(pts / STOP, 2)})
        nxt = j + 1
    return trades


def hm(m):
    return f"{m // 60:02d}:{m % 60:02d}"


def costs(entry, exit_, lot):
    """₹ per round trip of one NIFTY futures lot."""
    buy, sell = entry * lot, exit_ * lot
    exch = 0.0000173 * (buy + sell)
    sebi = 0.000001 * (buy + sell)
    return 40 * 1.18 + 0.0002 * sell + exch * 1.18 + sebi * 1.18 + 0.00002 * buy + 2 * 1.0 * lot


# ── The run ───────────────────────────────────────────────────────────────────────────────────
def run(days, lot, sessions=500, progress=None):
    ds = sorted(days)
    pos = {d: i for i, d in enumerate(ds)}
    test = ds[-sessions:]
    results = {}
    for t_i, target in enumerate(TARGETS):
        by = {}
        for only in list(SETUPS) + ["all"]:
            trades = []
            for d in test:
                k = pos[d]
                if k == 0:
                    continue
                prev = days[ds[k - 1]]
                pdh, pdl = max(b[2] for b in prev), min(b[3] for b in prev)
                avg = sum(b[2] - b[3] for b in prev) / len(prev)
                trades += replay_day(d, days[d], pdh, pdl, avg, target, None if only == "all" else only)
            for t in trades:
                t["net"] = round(t["pts"] * lot - costs(t["entry"], t["exit"], lot))
            by[only] = trades
        results[f"1:{target / STOP:g}"] = by
        if progress:
            progress(t_i + 1, len(TARGETS), "Replaying")
    main = results["1:2"]
    rep = {"from": test[0].isoformat() if test else None, "to": test[-1].isoformat() if test else None,
           "sessions": len(test), "lot": lot, "stop": STOP,
           "rows": {k: [summary(v[s], s) for s in list(SETUPS) + ["all"]] for k, v in results.items()},
           "years": by_year(main["all"]),
           "trades": main["all"][-400:]}
    rep["verdict"] = verdict(rep)
    return rep


def summary(trades, key):
    nets = [t["net"] for t in trades]
    wins = [n for n in nets if n > 0]
    losses = [n for n in nets if n <= 0]
    eq = peak = dd = 0
    streak = worst_streak = 0
    curve = []
    for t in trades:
        eq += t["net"]
        peak = max(peak, eq)
        dd = min(dd, eq - peak)
        streak = streak + 1 if t["net"] <= 0 else 0
        worst_streak = max(worst_streak, streak)
        curve.append([t["date"], eq])
    n = len(trades)
    return {"key": key, "name": NAMES[key], "trades": n,
            "win_rate": round(len(wins) / n * 100, 1) if n else None,
            "targets": sum(t["why"] == "target" for t in trades), "stops": sum(t["why"].startswith("stop") for t in trades),
            "pts": round(sum(t["pts"] for t in trades)), "net": round(sum(nets)),
            "per_trade": round(sum(nets) / n) if n else 0,
            "avg_r": round(sum(t["r"] for t in trades) / n, 2) if n else None,
            "pf": round(sum(wins) / -sum(losses), 2) if losses and sum(losses) < 0 else None,
            "max_dd": round(dd), "losing_streak": worst_streak, "curve": curve[-500:]}


def by_year(trades):
    ys = {}
    for t in trades:
        y = ys.setdefault(t["date"][:4], {"year": t["date"][:4], "trades": 0, "wins": 0, "net": 0})
        y["trades"] += 1
        y["wins"] += t["net"] > 0
        y["net"] += t["net"]
    return [dict(y, win_rate=round(y["wins"] / y["trades"] * 100, 1)) for y in ys.values()]


def rs(x):
    return ("−" if x < 0 else "") + f"₹{abs(x):,.0f}"


def verdict(rep):
    a = rep["rows"]["1:2"][-1]
    b = rep["rows"]["1:1.5"][-1]
    if a["trades"] < 30:
        return [f"Only {a['trades']} trades: too few to judge. Test more sessions."]
    lines = [f"As he'd trade it (1:2): {a['trades']} trades, {a['win_rate']}% winners, net {rs(a['net'])} per lot after costs "
             f"({a['pts']:+,} points before costs), profit factor {a['pf']}, worst drop {rs(a['max_dd'])}, "
             f"{a['losing_streak']} losers in a row at worst.",
             f"With a 1:1.5 target: net {rs(b['net'])}, {b['win_rate']}% winners."]
    good = a["net"] > 0 and (a["pf"] or 0) >= 1.3 and a["trades"] >= 60
    yrs = rep["years"]
    steady = all(y["net"] > 0 for y in yrs if y["trades"] >= 20)
    if good and steady:
        lines.append("It made money after costs in every year with enough trades. Worth paper trading next, not real money yet.")
    elif a["net"] > 0:
        lines.append("Slightly profitable after costs, but not by a margin that survives real-world fills and bad luck "
                     "(profit factor under 1.3, or a losing year). Not worth trading as it is.")
    else:
        lines.append("It lost money after costs. The video's NIFTY rules have no edge on this data.")
    if a["trades"]:
        per = (a["pts"] * rep["lot"] - a["net"]) / a["trades"]
        lines.append(f"Costs and slippage come to about ₹{per:,.0f} a trade ({per / rep['lot']:.0f} points), against a "
                     f"{STOP:g}-point stop: {per / rep['lot'] / STOP:.0%} of the risk is gone before the market moves.")
    return lines


# ── Demo history (no Dhan keys) ───────────────────────────────────────────────────────────────
def demo_days(sessions=120, seed=5, spot=25000.0, wick=None, volume=False):
    """Made-up NIFTY 5-minute candles: a random walk, so the honest answer is 'no edge'."""
    rng = random.Random(seed)
    wick = 6 if wick is None else wick
    d, out = date.today() - timedelta(days=int(sessions * 7 / 5) + 10), {}
    while len(out) < sessions:
        d += timedelta(days=1)
        if d.weekday() >= 5:
            continue
        spot *= math.exp(rng.gauss(0, 0.004))
        bars, s = [], spot
        for j in range(75):
            o = s
            s *= math.exp(rng.gauss(0, 0.0011))
            h, l = max(o, s) + abs(rng.gauss(0, wick)), min(o, s) - abs(rng.gauss(0, wick))
            bar = (OPEN + 5 * j, round(o, 2), round(h, 2), round(l, 2), round(s, 2))
            if volume:                                    # a U-shaped day: busy at the open and the close
                bar += (round(rng.uniform(0.5, 1.5) * 20000 * (1.8 if j < 6 or j > 68 else 1)),)
            bars.append(bar)
        out[d] = bars
        spot = s
    return out
