"""NIFTY and BANK NIFTY: every setup the desk knows, on the owner's rules, each with its odds (owner, 11 Dec 2026:
"make a setup for nifty and bank nifty with all possible setup along with odds feature and u know the rules").

Setups, on the index's own candles (Dhan's 5-minute candles; 15-minute ones built from them):
  Levels: each must BREAK on a 15-minute close, be RETESTED and HOLD, then CONFIRM (the Retest tab's rule, retest.py):
    - opening range: the 9:15–9:30 candle's high and low (from 9:30)
    - yesterday's high, low and close; last week's high and low; daily swing highs and lows
    - CPR top and bottom (TC / BC) and pivots R1 / S1, from yesterday's high, low and close
    - golden / death cross of the 15-minute 50 and 200 EMA
  HTF-KLB: the owner's indicator on 15-minute candles (its own retest rule).
  BOS + FVG golden pocket (12 Dec 2026): 5-min break of structure, pullback to the 0.618-0.65 Fib where a fair value
    gap sits; stop past the FVG, target the leg's high (fvg_setups).
  Which setups fit today (day_type / fits): trend, range or normal day from 9:15 facts; a confirmed setup that
    doesn't fit the day is a skip (the backtest decides per setup and day once it has 10+ trades, else the rule).
  Liquidity sweep (12 Dec 2026): yesterday's high / low / 50% swept by a 15-minute candle that closes back, then a
    close past the sweep candle; targets the next of those levels (sweep_setups).
  Noise-area momentum: the Index Options Lab's day setup (daysetup.py): a 5-minute close at 9:45, 10:00, 10:15 … 14:30
    (owner, 27 Dec 2026: from 9:45 with the morning noise, every 15 minutes; was 10:00, 10:30 … 14:30)
    outside the day's noise area (the usual move from the open by that time, 14 sessions) — momentum, so no retest;
    stop one noise width back inside.

The rules every setup then follows:
  - entry at the confirming close; the setup's own stop; T1 its target, T2 half as far again
  - the stop counts only when a 5-minute candle CLOSES past it (given.follow); at T1 the stop goes to cost
  - no new trade after 3:00 PM; anything open is closed at 3:15
  - not chased: more than 0.6R past the entry is too late (as ★ Best)
  - two setups on opposite sides at once: neither is a trade
  - the odds: the rest of the session replayed 3,000 times on the index's 5-minute candles with the same close stop,
    graded good / ok / avoid against the trade's own break-even (odds.grade)
Verdicts: trade (confirmed, still on, odds good or ok: a new entry is fine) · running (on, but past T1 or too far
past the entry for a new entry; for those already in) · watch (broke or retesting) · done (ended today, with its
result) · skip (fake-out, ran away, after 3:00, odds say avoid, or the sides disagree).
Levels that confirm on the same candle the same way are one setup (their names joined: confluence).
"""
from datetime import datetime, timedelta, timezone

import given
import klb
import odds
import retest

IST = timezone(timedelta(hours=5, minutes=30))
INDICES = (("NIFTY", "NIFTY 50"), ("BANKNIFTY", "BANK NIFTY"))
CHASE = 0.6
NOISE_DAYS = 14
LATEST = (15, 0)


def _d(t):
    return datetime.fromtimestamp(t, IST)


def _hm(t):
    return _d(t).strftime("%H:%M")


def fifteen(bars5, now_ts):
    """Closed 15-minute candles (9:15 grid) from 5-minute ones."""
    out = {}
    for b in bars5:
        slot = b["t"] - (b["t"] - 9 * 3600 - 15 * 60 - 19800) % 900
        x = out.get(slot)
        if x is None:
            out[slot] = dict(b, t=slot, n=1)
        else:
            x["h"], x["l"], x["c"], x["v"], x["n"] = max(x["h"], b["h"]), min(x["l"], b["l"]), b["c"], x["v"] + b.get("v", 0), x["n"] + 1
    return [out[k] for k in sorted(out) if k + 900 <= now_ts]


def day_levels(bars15, today):
    """Opening range, yesterday's close, CPR and pivots: the levels htf_levels doesn't have."""
    prev = [b for b in bars15 if _d(b["t"]).date() < today]
    td = [b for b in bars15 if _d(b["t"]).date() == today]
    out = {}
    if prev:
        last = _d(prev[-1]["t"]).date()
        y = [b for b in prev if _d(b["t"]).date() == last]
        H, L, C = max(b["h"] for b in y), min(b["l"] for b in y), y[-1]["c"]
        P, BC = (H + L + C) / 3, (H + L) / 2
        TC = 2 * P - BC
        TC, BC = max(TC, BC), min(TC, BC)
        out.update(pdc=C, tc=TC, bc=BC, pivot=P, r1=2 * P - L, s1=2 * P - H, pdh=H, pdl=L)
    if td:
        out.update(orh=td[0]["h"], orl=td[0]["l"], open=td[0]["o"])
    return out


def extra_levels(lv):
    names = (("orh", "Opening range high"), ("orl", "Opening range low"), ("pdc", "Yesterday's close"),
             ("tc", "CPR top"), ("bc", "CPR bottom"), ("r1", "Pivot R1"), ("s1", "Pivot S1"))
    return [{"name": n, "price": round(lv[k], 2), "weight": 3, "hits": 1} for k, n in names if lv.get(k)]


def noise_setup(bars5, today):
    """The noise-area momentum signals of today (at most one each way), with the area's boundaries."""
    by_day = {}
    for b in bars5:
        by_day.setdefault(_d(b["t"]).date(), []).append(b)
    days = sorted(d for d in by_day if d < today)[-NOISE_DAYS:]
    td = by_day.get(today) or []
    if len(days) < 5 or not td:
        return [], None
    def moves(bs):
        o = bs[0]["o"]
        return {_hm(b["t"] + 300): abs(b["c"] / o - 1) for b in bs}
    hist = [moves(by_day[d]) for d in days]
    pc = by_day[days[-1]][-1]["c"]
    o = td[0]["o"]
    out, area = [], None
    for b in td:
        hm = _hm(b["t"] + 300)
        vals = [h[hm] for h in hist if hm in h]
        if not vals:
            continue
        sig = sum(vals) / len(vals)
        up, dn = max(o, pc) * (1 + sig), min(o, pc) * (1 - sig)
        area = {"up": round(up, 2), "dn": round(dn, 2), "at": hm}
        if not (hm[3:] in ("00", "15", "30", "45") and NOISE_FIRST <= hm <= "14:30"):   # every 15 min from 9:45
            continue
        for side, ok, bound in ((1, b["c"] > up, up), (-1, b["c"] < dn, dn)):
            if ok and not any(x["dir"] == side for x in out):
                w = sig * bound
                entry, sl = b["c"], bound - side * w
                risk = abs(entry - sl)
                if risk <= 0:
                    continue
                out.append({"kind": "noise", "name": "Noise-area momentum", "dir": side, "level": round(bound, 2),
                            "status": "confirmed", "confirm_t": b["t"] - 600, "end_t": b["t"] + 300,
                            "entry": round(entry, 2), "sl": round(sl, 2), "tgt": round(entry + side * 1.5 * risk, 2),
                            "rr": 1.5})
    return out, area


NOISE_FIRST = "09:45"                                     # its first check, when the morning noise ends; then every 15 min


SWEEP_WAIT = 4                                           # 15-minute candles a sweep has to follow through (1 hour)


def sweep_setups(bars15, today, lv):
    """Yesterday's candle 50% level and a 15-minute liquidity sweep (owner, 12 Dec 2026: Shubham Pundir's reel
    "Daily candle strategy"; the reel shows yesterday's High, 50% and Low and a sell setup confirmed by a 15-minute
    liquidity sweep, but not the exact rules, so these are the usual ones for this method):
      - the levels: yesterday's high (PDH), low (PDL) and its 50% ((PDH + PDL) / 2)
      - SELL sweep: a 15-minute candle that opened below PDH (or below the 50%, coming up from the lower half), went
        above it and CLOSED back below it: the stops above were taken, no buyers stayed. Confirmed when a candle
        within the next hour closes below the sweep candle's low. Entry that close; stop just above the sweep's high
        (0.1 ATR); T1 the next level down at least 1R away (the 50%, then PDL), T2 the one after
      - BUY sweep: the mirror at PDL and at the 50% coming down from the upper half
      - a close back above the sweep's high first: the sweep failed; no follow-through within the hour: expired
    The Index rules then apply as for every setup (stop on a 5-min close, odds, no trade after 3:00...)."""
    if not lv.get("pdh") or not lv.get("pdl"):
        return []
    H, L = lv["pdh"], lv["pdl"]
    M = (H + L) / 2
    idx = [i for i, b in enumerate(bars15) if _d(b["t"]).date() == today]
    if not idx:
        return []
    A = retest.atr(bars15)
    plans = ((-1, H, "PDH", [M, L]), (-1, M, "yesterday's 50%", [L]), (1, L, "PDL", [M, H]), (1, M, "yesterday's 50%", [H]))
    out = []
    for side, X, nm, ahead in plans:
        name = f"Sweep of {nm} ({'sell' if side == -1 else 'buy'})"
        k = next((i for i in idx if (bars15[i]["o"] - X) * side > 0 and (bars15[i]["c"] - X) * side > 0
                  and ((bars15[i]["h"] if side == -1 else bars15[i]["l"]) - X) * side < 0), None)
        if k is None:
            continue
        sw = bars15[k]
        ev = {"kind": "sweep", "name": name, "dir": side, "level": round(X, 2), "break_t": sw["t"], "status": "swept",
              "why": f"swept {nm} {X:,.2f} at {_hm(sw['t'] + 900)}: waiting for a 15-min close "
                     f"{'below' if side == -1 else 'above'} the sweep candle's {'low' if side == -1 else 'high'}"}
        ext = sw["h"] if side == -1 else sw["l"]
        trig = sw["l"] if side == -1 else sw["h"]
        for j in [i for i in idx if i > k][:SWEEP_WAIT]:
            b = bars15[j]
            ext = max(ext, b["h"]) if side == -1 else min(ext, b["l"])
            if (b["c"] - (sw["h"] if side == -1 else sw["l"])) * side < 0:
                ev.update(status="fake-out", why=f"closed {'above' if side == -1 else 'below'} the sweep's "
                                                 f"{'high' if side == -1 else 'low'}: the sweep failed")
                break
            if (b["c"] - trig) * side > 0:
                a = A[j] or abs(b["h"] - b["l"]) or 1e-9
                entry, sl = b["c"], ext - side * 0.1 * a
                risk = abs(entry - sl)
                tg = [p for p in ahead if (p - entry) * side >= risk]
                if risk <= 0 or not tg:
                    ev.update(status="ran away", why=f"swept {nm}, but the next level is under 1R away: no room")
                    break
                t1 = tg[0]
                rest = [p for p in ahead if (p - t1) * side > 0]
                ev.update(status="confirmed", confirm_t=b["t"], end_t=b["t"] + 900, entry=round(entry, 2), sl=round(sl, 2),
                          tgt=round(t1, 2), t2=round(rest[0], 2) if rest else None, rr=round(abs(t1 - entry) / risk, 2))
                break
        else:
            if len([i for i in idx if i > k]) >= SWEEP_WAIT:
                ev.update(status="ran away", why=f"swept {nm}, no follow-through within the hour")
        out.append(ev)
    return out


GOLD = (0.618, 0.65)                                     # the golden pocket (the reel keeps only these two Fib levels)


def pivots(bars, k=2):
    """Swing highs and lows: a candle's high (low) above (below) the k candles each side. [(i, "h"|"l", price)]."""
    out = []
    for i in range(k, len(bars) - k):
        hs, ls = [bars[j]["h"] for j in range(i - k, i + k + 1) if j != i], [bars[j]["l"] for j in range(i - k, i + k + 1) if j != i]
        if bars[i]["h"] > max(hs):
            out.append((i, "h", bars[i]["h"]))
        if bars[i]["l"] < min(ls):
            out.append((i, "l", bars[i]["l"]))
    return out


def fvg_setups(bars5, today):
    """Break of Structure + Fibonacci golden pocket + Fair Value Gap, on 5-minute candles (owner, 12 Dec 2026:
    Faizan Khan's reel "80-second FVG strategy"):
      1. BOS: a 5-min candle closes above the last swing high (a buy; below the last swing low for a sell), today
      2. Fib from the leg's swing low (the lowest low since that swing high) to its high (the highest high after the
         break, until the pullback starts); the golden pocket is its 0.618-0.65 retracement
      3. a Fair Value Gap inside the leg (candle 1's high below candle 3's low) that overlaps the pocket
      -> entry when price pulls back to the 0.618 level; stop just below the FVG (0.1 ATR); target the leg's high,
         at least 1.5R away (the reel shows 1:5). "No entry without a BOS."
    Off if a candle closes below the FVG (or the 0.786 level) before the pullback fills."""
    if len(bars5) < 30:
        return []
    start = next((i for i, b in enumerate(bars5) if _d(b["t"]).date() == today), None)
    if start is None:
        return []
    bars5 = bars5[max(0, start - 75):]                   # yesterday's swings count as structure too
    start = next(i for i, b in enumerate(bars5) if _d(b["t"]).date() == today)
    A = retest.atr(bars5)
    pv = pivots(bars5)
    out = []
    for side in (1, -1):
        kind_hi = "h" if side == 1 else "l"
        j, found = start + 3, 0
        while j < len(bars5) and found < 2:
            known = [p for p in pv if p[1] == kind_hi and p[0] + 2 <= j - 1]
            if not known:
                j += 1
                continue
            pi, _k, level = known[-1]
            b, prev = bars5[j], bars5[j - 1]
            if not ((b["c"] - level) * side > 0 and (prev["c"] - level) * side <= 0):
                j += 1
                continue
            seg = bars5[pi:j + 1]                         # the leg starts at its extreme since that swing
            lo = min(x["l"] for x in seg) if side == 1 else max(x["h"] for x in seg)
            lo_i = pi + min(range(len(seg)), key=lambda q: seg[q]["l"] * side)
            hi, hi_i = (b["h"] if side == 1 else b["l"]), j
            a = A[j] or abs(b["h"] - b["l"]) or 1e-9
            ev = {"kind": "fvg", "name": "BOS + FVG golden pocket", "dir": side, "level": round(level, 2), "break_t": b["t"],
                  "status": "bos", "why": f"BOS {'up' if side == 1 else 'down'} at {_hm(b['t'] + 300)} "
                                          f"(closed {'above' if side == 1 else 'below'} the swing {level:,.2f}): no FVG in the golden pocket yet"}
            k = j + 1
            while k < len(bars5):
                x = bars5[k]
                rng = abs(hi - lo)
                f618, f65, f786 = (hi - side * GOLD[0] * rng, hi - side * GOLD[1] * rng, hi - side * 0.786 * rng)
                gaps = []
                for q in range(lo_i, hi_i - 1):           # FVGs inside the leg, the trade's way
                    c1, c3 = bars5[q], bars5[q + 2]
                    if side == 1 and c1["h"] < c3["l"]:
                        gaps.append((c1["h"], c3["l"]))
                    if side == -1 and c1["l"] > c3["h"]:
                        gaps.append((c1["l"], c3["h"]))
                pz_lo, pz_hi = min(f618, f65), max(f618, f65)
                fvg = next((g for g in gaps if min(g) <= pz_hi and max(g) >= pz_lo), None)
                if fvg:
                    far = min(fvg) if side == 1 else max(fvg)                     # the FVG's far edge
                    sl = far - side * 0.1 * a
                    ev.update(status="waiting", why=f"BOS {'up' if side == 1 else 'down'} at {_hm(b['t'] + 300)}: waiting for a pullback to "
                              f"{f618:,.2f} (0.618) in the FVG {min(fvg):,.2f}–{max(fvg):,.2f}; stop {sl:,.2f}, target {hi:,.2f}")
                    if ((x["l"] if side == 1 else x["h"]) - f618) * side <= 0 and _d(x["t"]).date() == today:
                        entry = min(f618, x["o"]) if side == 1 else max(f618, x["o"])
                        risk, reward = abs(entry - sl), abs(hi - entry)
                        if risk > 0 and reward >= 1.5 * risk and (x["c"] - sl) * side > 0:
                            ev.update(status="confirmed", confirm_t=x["t"] - 600, end_t=x["t"] + 300, entry=round(entry, 2),
                                      sl=round(sl, 2), tgt=round(hi, 2), t2=round(hi, 2), rr=round(reward / risk, 2), why=None)
                        else:
                            ev.update(status="fake-out", why="pulled back into the pocket, but the target is under 1.5R away "
                                                             "or it closed past the FVG: no trade")
                        break
                if (x["c"] - (sl if fvg else f786)) * side < 0:
                    ev.update(status="fake-out", why=f"closed past the {'FVG' if fvg else '0.786 level'} before the pullback filled: off")
                    break
                if ((x["h"] if side == 1 else x["l"]) - hi) * side > 0:
                    hi, hi_i = (x["h"] if side == 1 else x["l"]), k                # the leg is still running
                k += 1
            if ev["status"] != "bos":
                out.append(ev)
                found += 1
            j = k + 1
    return out


# ---- which setups fit today (owner, 12 Dec 2026: "make sure which setup will fit on that day to trade") ----------
KIND_NAME = {"level": "Level breakout + retest", "cross": "50/200 EMA cross", "noise": "Noise-area momentum", "klb": "HTF-KLB",
             "sweep": "Liquidity sweep", "fvg": "BOS + FVG golden pocket"}
FAMILY = {"level": "trend", "cross": "trend", "noise": "trend", "klb": "trend", "fvg": "trend", "sweep": "reversal"}
DAY_NAME = {"trend": "Trend day likely", "range": "Range day likely", "normal": "Normal day"}
FIT_MIN_N = 10                                           # backtest trades of a setup on a kind of day before they decide


def day_type(bars15, today, lv):
    """What kind of day it is, from what's known at 9:15 (no hindsight): yesterday's CPR width against the last 20
    sessions' (narrow: price tends to trend; wide: to range), the gap, and whether it opened outside yesterday's range.
    {"type": "trend"|"range"|"normal", "why": [...], "cpr_pct", "rank", "gap_pct"}."""
    by = {}
    for b in bars15:
        by.setdefault(_d(b["t"]).date(), []).append(b)
    days = sorted(d for d in by if d < today)
    if len(days) < 2 or not lv.get("tc") or not lv.get("open"):
        return {"type": "normal", "why": ["not enough history to judge"]}
    hist = []
    for d in days[-21:-1]:
        x = by[d]
        H, L, C = max(b["h"] for b in x), min(b["l"] for b in x), x[-1]["c"]
        P, BC = (H + L + C) / 3, (H + L) / 2
        hist.append(abs(2 * P - BC - BC) / C * 100)
    w = abs(lv["tc"] - lv["bc"]) / lv["pdc"] * 100
    rank = sum(1 for h in hist if h < w) / len(hist) if hist else 0.5
    gap = (lv["open"] / lv["pdc"] - 1) * 100
    outside = lv["open"] > lv["pdh"] or lv["open"] < lv["pdl"]
    why = [f"CPR {w:.2f}% wide ({'narrow' if rank <= 0.3 else 'wide' if rank >= 0.7 else 'middling'}: "
           f"narrower than {round(100 * (1 - rank))}% of the last {len(hist)} sessions)" if hist else f"CPR {w:.2f}% wide",
           f"opened {gap:+.2f}% from yesterday's close" + (", outside yesterday's range" if outside else ", inside yesterday's range")]
    if outside or (hist and rank <= 0.3):
        t = "trend"
    elif hist and rank >= 0.7 and abs(gap) < 0.3:
        t = "range"
    else:
        t = "normal"
    return {"type": t, "why": why, "cpr_pct": round(w, 3), "rank": round(rank, 2), "gap_pct": round(gap, 2), "outside": outside}


def fits(kind, dt, table=None):
    """Does this kind of setup fit today's kind of day? The Index backtest decides once it has FIT_MIN_N trades of it on
    such days; until then the rule: trend days favour breakouts / momentum, range days favour reversals (sweeps)."""
    t = dt.get("type", "normal")
    x = ((table or {}).get(t) or {}).get(kind) or {}
    if x.get("n", 0) >= FIT_MIN_N:
        ok = x["avg_r"] > 0
        return {"ok": ok, "src": "backtest", "why": f"on {DAY_NAME[t].lower().replace(' likely', 's')} the backtest has "
                                                       f"{x['avg_r']:+.2f}R a trade over {x['n']}"}
    fam = FAMILY.get(kind, "trend")
    ok = t == "normal" or (t == "trend") == (fam == "trend")
    word = {"trend": "breakouts and momentum", "reversal": "reversals (sweeps)"}[fam]
    return {"ok": ok, "src": "rule", "why": (f"{word} suit a {DAY_NAME[t].lower()}" if ok else
                                             f"{word} don't suit a {DAY_NAME[t].lower()}") + " (rule until the backtest has "
                                            f"{FIT_MIN_N}+ trades)"}


def klb_setups(bars15, today):
    try:
        res = klb.compute(bars15, 15)
    except Exception:
        return []
    out = []
    for tr in res.get("trades") or []:
        if _d(tr["t"]).date() != today:
            continue
        out.append({"kind": "klb", "name": "HTF-KLB", "dir": tr["dir"], "level": round(tr.get("level") or tr["entry"], 2),
                    "status": "confirmed", "confirm_t": tr["t"], "end_t": tr["t"] + 900, "entry": round(tr["entry"], 2),
                    "sl": round(tr["stop0"], 2), "tgt": round(tr["tgt"], 2), "rr": round(tr["rr"], 2)})
    return out


def analyse(sym, bars5, now, ltp=None, odds_n=3000, fit=None):
    """Every setup of one index today: {"sym", "levels", "area", "rows": [...]} (rows best first)."""
    now_ts = now.timestamp()
    today = now.date()
    sess = lambda t: (9, 15) <= (_d(t).hour, _d(t).minute) < (15, 30) and _d(t).weekday() < 5
    bars5 = [b for b in bars5 if sess(b["t"]) and b["t"] <= now_ts]
    is_live = True
    if bars5 and not any(_d(b["t"]).date() == today for b in bars5):   # weekend, holiday, before 9:15: the last session
        today = _d(bars5[-1]["t"]).date()
        now = datetime(today.year, today.month, today.day, 15, 30, tzinfo=IST)
        now_ts, is_live, ltp = now.timestamp(), False, None
    closed5 = [b for b in bars5 if b["t"] + 300 <= now_ts]
    t5 = [b for b in bars5 if _d(b["t"]).date() == today]
    t5_closed = [b for b in t5 if b["t"] + 300 <= now_ts]
    forming = next((b for b in t5 if b["t"] + 300 > now_ts), None)
    px = ltp or (forming or (t5_closed[-1] if t5_closed else {})).get("c")
    b15 = fifteen(bars5, now_ts)
    lv = day_levels(b15, today)
    dt = day_type(b15, today, lv)
    evs = []
    if any(_d(b["t"]).date() == today for b in b15):
        evs += [dict(e, end_t=(e.get("confirm_t") or e.get("retest_t") or e["break_t"]) + 900)
                for e in retest.scan(b15, extra_levels(lv))]
        evs += klb_setups(b15, today)
        evs += sweep_setups(b15, today, lv)
    noise, area = noise_setup(closed5, today)
    evs += noise
    evs += fvg_setups(closed5, today)
    one_way = {"Opening range high": 1, "Opening range low": -1}   # the range's high is for buys, its low for sells
    evs = [e for e in evs if one_way.get(e["name"], e["dir"]) == e["dir"]]
    merged, seen = [], {}
    for e in evs:                                            # same side, same confirming candle: one setup
        if e["status"] == "confirmed":
            k = (e["dir"], e["end_t"], e["kind"] == "noise")
        else:
            k = (e["dir"], e["name"], e["status"] in ("fake-out", "ran away"))
        if k in seen:
            m = seen[k]
            if e["status"] == "confirmed" and e["name"] not in m["name"]:
                m["name"] += " + " + e["name"]
            elif e["status"] != "confirmed":
                seen[k].update(e)                            # a level's latest state
            continue
        seen[k] = dict(e)
        merged.append(seen[k])
    took = {(e["dir"], n) for e in merged if e["status"] == "confirmed" for n in e["name"].split(" + ")}
    merged = [e for e in merged if e["status"] == "confirmed" or (e["dir"], e["name"]) not in took]
    rows = []
    for e in merged:
        side = "BUY" if e["dir"] == 1 else "SELL"
        r = {"sym": sym, "setup": e["kind"], "name": e["name"], "side": side, "level": e.get("level"),
             "status": e["status"], "broke": _hm(e["break_t"] + 900) if e.get("break_t") else None,
             "retested": _hm(e["retest_t"] + 900) if e.get("retest_t") else None}
        if e["status"] != "confirmed":
            late = (now.hour, now.minute) >= LATEST
            r["verdict"] = "watch" if e["status"] in ("waiting", "retesting", "swept") and not late else "skip"
            r["fit"] = fits(e["kind"], dt, fit)
            r["why"] = e.get("why") or {"waiting": "broke: waiting for the retest", "retesting": "retesting the level now: waiting to confirm",
                        "fake-out": "fake-out: closed back through the level", "ran away": "ran away without a retest: not chased"
                        }.get(e["status"], e["status"]) + (" (after 3:00 PM: no new trade today)" if late else "")
            rows.append(r)
            continue
        entry, sl, t1 = e["entry"], e["sl"], e["tgt"]
        t2 = e.get("t2") or round(t1 + 0.5 * (t1 - entry), 2)
        given_at = e["end_t"]
        s = 1 if side == "BUY" else -1
        r.update(entry=entry, sl=sl, t1=t1, t2=t2, at=_hm(given_at), fit=fits(e["kind"], dt, fit))
        held = given.after_noise(side, entry, sl, t1, t5_closed, given_at, now_ts)   # the morning noise: held to 9:45
        if held:
            if held["state"] != "go":
                r.update(verdict="watch" if held["state"] == "hold" else "skip", why=held["why"])
                rows.append(r)
                continue
            entry, given_at = held["entry"], held["at"]
            r.update(entry=entry, at=_hm(given_at), noise=held["why"])
        tr = {"side": side, "entry": entry, "sl": sl, "t1": t1, "t2": t2, "given_at": given_at, "in_given": given_at}
        st = given.follow(tr, t5_closed, forming, ltp, now_ts)
        r.update(state=st["status"], note=st["note"], r=st["r"], stop_now=st["stop"],
                 log=[{"at": _hm(t), "text": x} for t, x in st["events"]])
        if given.finished(st):
            r.update(verdict="done", why=st["status"])
            rows.append(r)
            continue
        risk = abs(entry - sl)
        if tuple(int(x) for x in r["at"].split(":")) > LATEST:
            r.update(verdict="skip", why="confirmed after 3:00 PM: too late for a new trade")
        elif st["t1_at"]:
            r.update(verdict="running", why=f"T1 hit, stop at cost {st['stop']:,.2f}: hold for T2 (not a new entry)")
        elif px and (px - entry) * s > CHASE * risk:
            r.update(verdict="running", why=f"already {(px - entry) * s / risk:.1f}R past the entry: too late to enter; "
                                            f"if in, stop {st['stop']:,.2f} on a 5-min close")
        else:
            tgt = t1
            o = odds.simulate(closed5, side, px or entry, st["stop"], tgt, now, n=odds_n, step=5, stop_close=True) \
                if px and (px - st["stop"]) * s > 0 and (tgt - px) * s > 0 else {"error": "price is past a level"}
            if o.get("error"):
                r.update(verdict="skip" if "past" in o["error"] else "trade", why=o["error"])
            else:
                g = o["grade"]
                r["odds"] = {k: o[k] for k in ("target", "stop", "open", "avg_r", "rr", "loss_r", "days", "n")} | {"grade": g}
                r.update(verdict="skip" if g["word"] == "avoid" else "trade",
                         why=("odds say avoid: " if g["word"] == "avoid" else "") + g["why"])
        if r["verdict"] == "trade" and not r["fit"]["ok"]:
            r.update(verdict="skip", why=f"doesn't fit today ({DAY_NAME[dt['type']].lower()}): {r['fit']['why']}")
        rows.append(r)
    live = [r for r in rows if r["verdict"] == "trade"]
    if {r["side"] for r in live} == {"BUY", "SELL"}:            # setups pulling both ways: no trade
        for r in live:
            r.update(verdict="skip", why="setups on both sides at once: no trade")
    order = {"trade": 0, "running": 1, "watch": 2, "done": 3, "skip": 4}
    rows.sort(key=lambda r: (order[r["verdict"]], -((r.get("odds") or {}).get("target") or 0), r.get("at") or r.get("broke") or ""))
    return {"sym": sym, "price": round(px, 2) if px else None, "levels": {k: round(v, 2) for k, v in lv.items()},
            "area": area, "rows": rows, "at": now.strftime("%H:%M"), "day": today.isoformat(), "live": is_live,
            "daytype": dict(dt, name=DAY_NAME[dt["type"]], fits=[{"kind": k, "name": n, **fits(k, dt, fit)} for k, n in KIND_NAME.items()])}


def option_levels(side, r, opt, delta=None):
    """The option's entry, stop and targets from the index levels: index distance × delta (0.5 at the money)."""
    d = abs(delta or 0.5) or 0.5
    p = opt.get("ask") or opt.get("ltp")
    if not p:
        return None
    risk, move1, move2 = abs(r["entry"] - r["sl"]), abs(r["t1"] - r["entry"]), abs(r["t2"] - r["entry"])
    rnd = lambda x: round(round(x / 0.05) * 0.05, 2)
    return {"entry": rnd(p), "sl": rnd(max(0.05, p - d * risk)), "t1": rnd(p + d * move1), "t2": rnd(p + d * move2),
            "delta": round(d, 2)}
