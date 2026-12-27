"""Best setups: one short list of the best intraday and swing trades, from every scan the desk has, after every check.

The owner wants the screen plain (stock, live price, entry, stop-loss, targets for the stock and its option) but every
factor weighed before a trade is shown. So the checks below decide and rank; none of them is displayed.

Sources (intraday): Meridian's intraday picks, HTF-KLB signals (the owner's indicator), Retest ✓ confirmations.
Sources (swing): Meridian's swing setups.

Dropped outright:
  - the stock is in NSE's F&O ban today (no fresh F&O positions allowed)
  - results inside the trade's time (an intraday trade on results day, a swing trade before results)
  - two scans disagree on the side
  - intraday: price already through the stop, or already more than 0.6R past the entry (chasing)
  - intraday: fewer than 2 of 3 timeframes (daily, 1 hour, 15 min) agree with the side
  - intraday: the odds check (2,000 replays of the rest of the day, open trades closed at 15:15) averages a loss
Scored (on top of the source's own 0-100 score):
  - more scans agreeing (+10 each), all 3 timeframes agreeing (+8)
  - the stock's sector moving the trade's way (+6) or against it (-10); the stock leading its sector (+4)
  - CPR: price on the trade's side of yesterday's central pivot range (+5, against -8), a narrow CPR (+4: trend days)
  - gap: a gap the trade's way that is holding (+5), a gap against it (-5)
  - news: a bad headline against a buy (-10), a good one for it (+3), a good one against a sell (-6)
  - news radar (catalyst.py: order wins, results, upgrades, SEBI action... on every F&O stock): its score
    (-10 to +10) the trade's way is added, against it taken off (a big order helps a buy, hurts a sell)
  - event flags (RBI day, crude, rupee): -4 each headwind, +2 each tailwind; against NIFTY: -8
  - HTF-KLB: its score band losing over the last sessions (-10)
  - the odds check's average result (+20 per R, up to +10)
  - an option wall (the biggest call OI above a buy, put OI below a sell) before target 1 (-6)
Shown: score 60 or more, best first, at most 8 intraday and 6 swing.
"""
import re
from datetime import datetime, timedelta, timezone

import odds

IST = timezone(timedelta(hours=5, minutes=30))
MIN_SCORE = 60
MAX_INTRADAY, MAX_SWING = 8, 6
FINISHED = re.compile(r"SL|T2|Not triggered|Cancel|closed|exit", re.I)


def _date(t):
    return datetime.fromtimestamp(t, IST).date()


def _ema(vals, n):
    if not vals:
        return None
    k, e = 2 / (n + 1), vals[0]
    for v in vals[1:]:
        e = v * k + e * (1 - k)
    return e


def sessions(bars):
    """[(day, [bars])] in order."""
    out = []
    for b in bars:
        d = _date(b["t"])
        if not out or out[-1][0] != d:
            out.append((d, []))
        out[-1][1].append(b)
    return out


def timeframes(bars, side):
    """How many of daily, 1-hour and 15-minute agree with the side (close beyond its moving average)."""
    if len(bars) < 30:
        return None
    ok = 0
    closes = [b["c"] for b in bars]
    ok += (closes[-1] - _ema(closes[-60:], 20)) * side > 0                  # 15 minutes: 20 EMA
    hours = [bars[i + 3]["c"] if i + 3 < len(bars) else bars[-1]["c"] for i in range(0, len(bars), 4)]
    ok += (hours[-1] - _ema(hours[-60:], 20)) * side > 0                     # 1 hour: 20 EMA
    days = [s[-1]["c"] for _d, s in sessions(bars)]
    ref = sum(days[-11:-1]) / len(days[-11:-1]) if len(days) > 2 else days[0]
    ok += (days[-1] - ref) * side > 0                                         # daily: last 10 sessions' average
    return ok


def day_context(bars):
    """Today's open and move, yesterday's close, the CPR from yesterday."""
    ss = sessions(bars)
    if len(ss) < 2:
        return None
    (_d0, y), (_d1, t) = ss[-2], ss[-1]
    h, l, c = max(b["h"] for b in y), min(b["l"] for b in y), y[-1]["c"]
    p = (h + l + c) / 3
    bc = (h + l) / 2
    tc = 2 * p - bc
    lo, hi = min(bc, tc), max(bc, tc)
    return {"prev": c, "open": t[0]["o"], "last": t[-1]["c"], "pct": 100 * (t[-1]["c"] - c) / c,
            "cpr_lo": lo, "cpr_hi": hi, "cpr_w": 100 * (hi - lo) / p}


def _t2(entry, t1):
    return round(t1 + 0.5 * (t1 - entry), 2)


WHY = {"through the stop": "price at or past the stop right now", "chasing": "price already more than 0.6R past the entry",
       "timeframes disagree": "fewer than 2 of 3 timeframes agree", "odds": "the odds check turned to a loss",
       "results": "results inside the trade's time", "ban": "in the F&O ban", "bad plan": "levels don't make sense"}


def candidates(view, klb, retest_rows, news_trades=(), why=None):
    """Intraday and swing candidates from every source, as {(sym, side): candidate}. why: {"SYM|SIDE": reason} for
    intraday rows a scan still lists but that can't be candidates (for the given trades' log)."""
    intra, swing = {}, {}
    why = {} if why is None else why

    def add(book, c):
        k = (c["sym"], c["side"])
        if k in book:
            b = book[k]
            b["src"].append(c["src"][0])
            b["base"] = max(b["base"], c["base"])
            if not b.get("opt") and c.get("opt"):
                b["opt"] = c["opt"]
            for f in ("flags", "news"):
                b[f] = b.get(f) or c.get(f) or []
            if c.get("klb_band_weak"):
                b["klb_band_weak"] = True
        else:
            book[k] = c

    v = view or {}
    if v.get("ok") and not v.get("rows_old"):
        for r in (v.get("intraday") or {}).get("rows") or []:
            if r.get("r") is not None or FINISHED.search(r.get("status") or "") or not r.get("entry"):
                if r.get("sym") and r.get("side"):
                    why[f"{r['sym']}|{r['side']}"] = f"Meridian's intraday scan marked it \"{r.get('status') or 'done'}\""
                continue
            add(intra, dict(r, src=["meridian"], base=r.get("score") or 50))
    for r in (v.get("swing") or {}).get("rows") or [] if v.get("ok") else []:
        if r.get("entry"):
            add(swing, dict(r, src=["meridian"], base=r.get("score") or 60))
    for r in retest_rows or []:
        if r.get("status") == "confirmed" and r.get("entry"):
            add(intra, {"sym": r["sym"], "key": r.get("key"), "side": r["side"], "entry": r["entry"], "sl": r["sl"],
                        "t1": r["tgt"], "t2": _t2(r["entry"], r["tgt"]), "src": ["retest"], "base": 70})
    for n in news_trades or []:                                   # a stock in the news, big enough, at its levels
        p = n.get("levels")
        if n.get("verdict") == "trade" and p:                    # only once its break and retest held
            add(intra, {"sym": n["sym"], "key": n.get("key"), "side": n["side"], "entry": p["entry"], "sl": p["sl"],
                        "t1": p["t1"], "t2": p["t2"], "src": ["news"], "base": 75 if n.get("size") == "big" else 65,
                        "opt": n.get("opt")})
    weak = []                                                     # HTF-KLB score bands losing lately (1R vs -1R)
    try:
        from movers import BANDS
        for (name, lo, hi), t in zip(BANDS, (klb or {}).get("track") or []):
            if (t.get("n") or 0) >= 10 and (t.get("pct") or 0) < 45:
                weak.append((lo, hi))
    except ImportError:
        pass
    for r in (klb or {}).get("rows") or []:
        if r.get("signal") and r.get("entry") and not r.get("chased") and r.get("pick"):   # pick: one of the day's best 4 a side (movers.pick_klb)
            r = dict(r, band_weak=any(lo <= (r.get("score") or 0) < hi for lo, hi in weak))
            add(intra, {"sym": r["sym"], "key": r.get("key"), "side": r["side"], "entry": r["entry"], "sl": r["sl"],
                        "t1": r["tgt"], "t2": _t2(r["entry"], r["tgt"]), "src": ["klb"], "base": r.get("score") or 0,
                        "klb_band_weak": r.get("band_weak", False)})
    for book in (intra, swing):                                   # two scans on opposite sides: no trade
        syms = {}
        for sym, side in book:
            syms.setdefault(sym, set()).add(side)
        for sym, sides in syms.items():
            if len(sides) > 1:
                for side in sides:
                    book.pop((sym, side))
                    why[f"{sym}|{side}"] = "two scans now disagree on the side"
    return intra, swing


def _results(c):
    return any(isinstance(f, dict) and (f.get("results") or re.search(r"result", f.get("text") or "", re.I))
               for f in c.get("flags") or [])


def _common(c, side, sc):
    """Event flags, news and NIFTY, shared by intraday and swing."""
    for f in c.get("flags") or []:
        if isinstance(f, dict) and not f.get("results"):
            sc += 2 if f.get("ok") else -4 if f.get("ok") is False else 0
    for n in c.get("news") or []:
        tone = (n or {}).get("tone")
        if tone == "bad":
            sc += -10 if side == 1 else 2
        elif tone == "good":
            sc += 3 if side == 1 else -6
    if c.get("nifty") == "against":
        sc -= 8
    sc += max(-10, min(10, (c.get("radar") or 0) * side))   # the news radar's score, the trade's way or against it
    return sc


def judge_intraday(c, bars, sectors, ltp, now, odds_n=2000):
    """(score, None) or (None, reason it was dropped)."""
    side = 1 if c["side"] == "BUY" else -1
    entry, sl, t1 = c["entry"], c["sl"], c["t1"]
    risk = abs(entry - sl)
    if not risk or (t1 - entry) * side <= 0:
        return None, "bad plan"
    if _results(c):
        return None, "results"
    px = ltp or (bars[-1]["c"] if bars else None)
    if px:
        if (px - sl) * side <= 0:
            return None, "through the stop"
        if (px - entry) * side > 0.6 * risk:
            return None, "chasing"
    sc = c["base"] + 10 * (len(set(c["src"])) - 1)
    tf = timeframes(bars, side) if bars else None
    if tf is not None:
        if tf < 2:
            return None, "timeframes disagree"
        sc += 8 if tf == 3 else 0
    ctx = day_context(bars) if bars else None
    sec = sectors.get(c.get("sector") or "") if sectors else None
    if sec:
        sc += 6 if sec["pct"] * side >= 0.3 else -10 if sec["pct"] * side <= -0.3 else 0
        if ctx and (ctx["pct"] - sec["pct"]) * side > 0.3:
            sc += 4
    if ctx:
        p = px or ctx["last"]
        if (side == 1 and p > ctx["cpr_hi"]) or (side == -1 and p < ctx["cpr_lo"]):
            sc += 5
        elif (side == 1 and p < ctx["cpr_lo"]) or (side == -1 and p > ctx["cpr_hi"]):
            sc -= 8
        if ctx["cpr_w"] < 0.25:
            sc += 4
        gap = 100 * (ctx["open"] - ctx["prev"]) / ctx["prev"]
        if gap * side >= 0.5 and (p - ctx["open"]) * side >= 0:
            sc += 5
        elif gap * side <= -0.5:
            sc -= 5
    if c.get("klb_band_weak"):
        sc -= 10
    sc = _common(c, side, sc)
    if bars and len(bars) > 100:
        o = odds.simulate(bars, c["side"], px or entry, sl, t1, now, n=odds_n)
        if not o.get("error"):                             # the average result of all replays, closed at 15:15 if open
            if o["avg_r"] < -0.05:
                return None, "odds"
            sc += max(0, min(10, o["avg_r"] * 20))
            c["odds"] = o["avg_r"]
    return round(sc), None


def judge_swing(c, bars):
    side = 1 if c["side"] == "BUY" else -1
    if _results(c):
        return None, "results"
    sc = c["base"]
    if bars:
        days = [s[-1]["c"] for _d, s in sessions(bars)]
        if len(days) > 10:
            sc += 5 if (days[-1] - sum(days[-11:-1]) / 10) * side > 0 else -10
    return round(_common(c, side, sc)), None


def build(view, klb, retest_rows, c15, sectors_table, ban, ltp_of, now, option_for=None, sector_of=None, news_of=None,
          news_trades=()):
    """{"intraday": [...], "swing": [...], "at", "checked", "dropped": {reason: n},
    "why": {"SYM|SIDE": why an intraday candidate isn't shown}, "src": {"SYM|SIDE": [scans]}}."""
    why = {}
    intra, swing = candidates(view, klb, retest_rows, news_trades, why)
    market = now.weekday() < 5 and (9, 15) <= (now.hour, now.minute) < (15, 15)
    if not market:                                    # intraday trades only while there is a session left to trade
        intra = {}
    bars_of = {sym: cl for sym, (_k, cl) in (c15 or {}).items()}
    sectors = {x["name"]: x for x in sectors_table or []}
    dropped, out = {}, {"intraday": [], "swing": []}
    for style, book in (("intraday", intra), ("swing", swing)):
        for c in book.values():
            if c["sym"] in ban:
                dropped["ban"] = dropped.get("ban", 0) + 1
                why[f"{c['sym']}|{c['side']}"] = WHY["ban"]
                continue
            if sector_of and not c.get("sector"):
                c["sector"] = sector_of(c["sym"])
            if news_of:
                c["radar"] = news_of(c["sym"]) or 0
            bars = bars_of.get(c["sym"]) or []
            if style == "intraday":
                sc, why_ = judge_intraday(c, bars, sectors, ltp_of(c.get("key")), now)
            else:
                sc, why_ = judge_swing(c, bars)
            if why_:
                dropped[why_] = dropped.get(why_, 0) + 1
                if style == "intraday":
                    why[f"{c['sym']}|{c['side']}"] = WHY.get(why_, why_)
                continue
            c["score"] = sc
            out[style].append(c)
    for style, top in (("intraday", MAX_INTRADAY), ("swing", MAX_SWING)):
        ranked = sorted(out[style], key=lambda c: -c["score"])
        rows = [c for c in ranked if c["score"] >= MIN_SCORE][:top]
        if style == "intraday":
            for c in ranked:
                if c not in rows:
                    why[f"{c['sym']}|{c['side']}"] = (f"score {c['score']} is under {MIN_SCORE}" if c["score"] < MIN_SCORE
                                                      else f"not in the top {top} now (score {c['score']})")
            src = {f"{c['sym']}|{c['side']}": sorted(set(c["src"])) for c in rows}
        for c in rows:
            if not c.get("opt") and option_for:
                o = option_for(c["sym"], c["side"], c)
                if o:
                    c["opt"] = o
                    w = o.pop("wall", None)
                    if w and (w - c["entry"]) * (1 if c["side"] == "BUY" else -1) > 0 and \
                            (w - c["t1"]) * (1 if c["side"] == "BUY" else -1) < 0:
                        c["score"] -= 6
        rows.sort(key=lambda c: -c["score"])
        out[style] = [show(c) for c in rows]
    out.update(at=now.strftime("%H:%M"), checked=len(intra) + len(swing), dropped=dropped, market=market, why=why,
               src=src if market else {})
    return out


def show(c):
    """Only what the screen shows (plus the score, used for order, not displayed)."""
    o = c.get("opt") or None
    if o:
        o = {k: o.get(k) for k in ("label", "key", "entry", "sl", "t1", "t2", "lot")}
    return {"sym": c["sym"], "key": c.get("key"), "side": c["side"], "entry": c["entry"], "sl": c["sl"],
            "t1": c["t1"], "t2": c.get("t2") or c["t1"], "opt": o, "score": c["score"]}
