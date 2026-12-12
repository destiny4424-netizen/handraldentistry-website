"""A backtest for every screener strategy (owner, 11 Dec 2026: "keep [a backtest] button on all strategies so that we
can improvise"). Intraday and Swing have the scanner's own backtest and 2D High has openbreak.backtest; this module
does the rest, each on its own rules, replayed session by session on candles the desk already has or fetches once:

  Retest ✓   every good-volume F&O stock's 15-minute candles (the scanner's copy, about 20 days): each session
             replayed with retest.scan (break -> retest -> confirm), each confirmed setup traded from its entry
  HTF-KLB    the owner's indicator (klb.compute) on the same candles with the saved settings, and again with the
             retest switch flipped, so the two can be compared
  Index      NIFTY and BANK NIFTY, about 60 sessions of 5-minute candles: indexsetup.analyse run at 3:30 of each
             past session; every setup that confirmed and ended counts with the result the screen showed
  News       every story the desk has kept (an archive from 11 Dec 2026; before that only 3 days were kept), traded
             the News tab's way on the first session after it: big or medium news, the plan's level, only after its
             retest holds
  ★ Best     not replayed (it is a pick of the other lists): the record of the trades it actually gave (given.py)

The trade, the same for all (unless the strategy has its own exits, as HTF-KLB does): entry at the confirming close,
out when a candle CLOSES past the stop (the owner's rule), at the target when a candle touches it, else at 3:15.
Every result is in R (1R = the stop's distance) after 0.05% of the price for costs. Each table also splits the
trades into the first and second half of the period: an edge that shows in only one half may be luck.
"""
import re
from datetime import datetime, timedelta, timezone

import klb
import newsplan
import openbreak
import retest

IST = timezone(timedelta(hours=5, minutes=30))
COST_PCT = 0.05


def _d(t):
    return datetime.fromtimestamp(int(t), IST)


def _day(t):
    return _d(t).date()


def _hm(t):
    return _d(t).strftime("%H:%M")


def play(side, entry, sl, tgt, after):
    """(r after costs, status) for a trade entered at `entry`; after = the session's candles after the entry."""
    s = 1 if side in ("BUY", 1) else -1
    risk = abs(entry - sl)
    if risk <= 0 or not after:
        return None, None
    cost = COST_PCT / 100 * entry / risk
    R = lambda p: (p - entry) * s / risk
    for b in after:
        if _hm(b["t"]) >= "15:15":
            return round(R(b["c"]) - cost, 2), "Closed at 3:15"
        if (b["c"] - sl) * s <= 0:
            return round(R(b["c"]) - cost, 2), "SL hit"
        if ((b["h"] if s == 1 else b["l"]) - tgt) * s >= 0:
            return round(R(tgt) - cost, 2), "Target hit"
    return round(R(after[-1]["c"]) - cost, 2), "Closed at the day's last candle"


def _st(rows):
    rs = [t["r"] for t in rows if t.get("r") is not None]
    if not rs:
        return {"n": 0}
    win, loss = sum(r for r in rs if r > 0), -sum(r for r in rs if r < 0)
    return {"n": len(rs), "win_pct": round(100 * sum(1 for r in rs if r > 0) / len(rs)),
            "tgt_pct": round(100 * sum(1 for t in rows if t.get("hit", t.get("status") == "Target hit")) / len(rows)),
            "avg_r": round(sum(rs) / len(rs), 2), "total_r": round(sum(rs), 1),
            "pf": round(win / loss, 2) if loss else None}


def summary(trades, groups, extra=None):
    """{"rows": [{"name", n, win_pct, avg_r, pf...}], "halves": [first, second], "trades": newest 300, "from", "to"}.
    groups: [(name, predicate)] after "All"; a row with no trades is left out."""
    trades = [t for t in trades if t.get("r") is not None]
    rows = [dict(_st(trades), name="All")]
    for name, f in groups:
        sub = [t for t in trades if f(t)]
        if sub:
            rows.append(dict(_st(sub), name=name))
    days = sorted({t["day"] for t in trades})
    mid = days[len(days) // 2] if days else ""
    halves = [_st([t for t in trades if t["day"] < mid]), _st([t for t in trades if t["day"] >= mid])]
    out = {"rows": rows, "halves": halves, "days": len(days), "from": days[0] if days else None,
           "to": days[-1] if days else None, "trades": sorted(trades, key=lambda t: (t["day"], t.get("at", "")))[-300:]}
    out.update(extra or {})
    return out


def by_name(trades, key, top=6):
    """Groups for the most common values of trades' `key` (e.g. the setup's name)."""
    n = {}
    for t in trades:
        n[t.get(key)] = n.get(t.get(key), 0) + 1
    return [(str(v), (lambda t, v=v: t.get(key) == v)) for v, _c in sorted(n.items(), key=lambda x: -x[1])[:top] if v]


def _sides():
    return [("Buys", lambda t: t["side"] == "BUY"), ("Sells", lambda t: t["side"] == "SELL"),
            ("Entry before 12:00", lambda t: t.get("at", "") < "12:00"), ("Entry 12:00 or later", lambda t: t.get("at", "") >= "12:00")]


def _liquid(daily, d):
    lv = openbreak.two_day(daily, d) if daily else None
    return lv is None or lv["liquid"]            # no daily history: the scanner's list is F&O already


def _upto(bars):
    """{date: index just past that session's last candle} and the session dates, oldest first."""
    ends, days = {}, []
    for i, b in enumerate(bars):
        d = _day(b["t"])
        if d not in ends:
            days.append(d)
        ends[d] = i + 1
    return ends, days


def level_group(name):
    """'Yesterday's high' / 'Swing high (3 Dec)' -> a short group name for the table."""
    name = re.sub(r"\s*\(.*?\)", "", str(name or "")).strip()
    return re.sub(r"\s+[\d,.]+$", "", name) or "Level"


# ---- Retest ✓ ------------------------------------------------------------------------------------------------
def retest_bt(c15, daily, job=lambda s: None):
    """c15: {sym: closed 15-minute candles}; daily: {sym: daily candles} (good volume)."""
    trades = []
    for k, (sym, bars) in enumerate(c15.items()):
        job(f"{sym} ({k + 1}/{len(c15)})")
        ends, days = _upto(bars)
        for d in days[2:]:
            if not _liquid(daily.get(sym), d):
                continue
            upto = bars[:ends[d]]
            for e in retest.scan(upto):
                if e["status"] != "confirmed":
                    continue
                after = [b for b in upto if b["t"] > e["confirm_t"] and _day(b["t"]) == d]
                side = "BUY" if e["dir"] == 1 else "SELL"
                r, st = play(side, e["entry"], e["sl"], e["tgt"], after)
                trades.append({"day": d.isoformat(), "sym": sym, "side": side, "name": e["name"], "kind": e["kind"],
                               "group": "Golden / death cross" if e["kind"] == "cross" else level_group(e["name"]),
                               "at": _hm(e["confirm_t"] + 900), "entry": e["entry"], "sl": e["sl"], "tgt": e["tgt"],
                               "rr": e["rr"], "r": r, "status": st})
    groups = by_name(trades, "group") + _sides()
    return summary(trades, groups, {"stocks": len(c15)})


# ---- HTF-KLB -------------------------------------------------------------------------------------------------
def klb_bt(c15, daily, opts, job=lambda s: None):
    """The indicator's own trades (its stop, target, trail and time-out) with the saved settings, and with the retest
    switch the other way."""
    o = klb.clean_opts(opts or {})
    o["htf"] = "240" if o.get("htf", "auto") == "auto" else o["htf"]
    alt = dict(o, useRetest=not o.get("useRetest"))
    mine, other, cross = [], [], []
    for k, (sym, bars) in enumerate(c15.items()):
        job(f"{sym} ({k + 1}/{len(c15)})")
        if not bars or not _liquid(daily.get(sym), _day(bars[-1]["t"])):
            continue
        A, firsts = klb.atr(bars), set()
        for x in klb.compute(bars, 15, o)["crosses"]:          # every close past the green / red line, first a day
            d = _day(x["t"])
            if (d, x["dir"]) in firsts or not A[x["i"]] or _hm(x["t"]) >= "15:00":
                continue
            firsts.add((d, x["dir"]))
            side, e = ("BUY" if x["dir"] == 1 else "SELL"), x["close"]
            sl = e - x["dir"] * o.get("stopATR", 1.5) * A[x["i"]]
            tgt = e + x["dir"] * 2 * abs(e - sl)
            r, st = play(side, e, sl, tgt, [b for b in bars[x["i"] + 1:] if _day(b["t"]) == d])
            cross.append({"day": d.isoformat(), "sym": sym, "side": side, "r": r, "status": st, "at": _hm(x["t"] + 900)})
        for opt, out in ((o, mine), (alt, other)):
            for tr in klb.compute(bars, 15, opt)["trades"]:
                if tr.get("r") is None:
                    continue
                out.append({"day": _day(tr["t"]).isoformat(), "sym": sym, "side": "BUY" if tr["dir"] == 1 else "SELL",
                            "at": _hm(tr["t"] + 900), "entry": round(tr["entry"], 2), "sl": round(tr["stop0"], 2),
                            "tgt": round(tr["tgt"], 2), "r": round(tr["r"], 2),
                            "status": "Target hit" if tr.get("status") == "TARGET" else str(tr.get("status", "")).capitalize()})
    flip = "with" if alt["useRetest"] else "without"
    res = summary(mine, _sides(), {"stocks": len(c15), "retest": bool(o.get("useRetest"))})
    alt_sum = _st(other)
    res["rows"].insert(1, dict(alt_sum, name=f"Same, {flip} the retest switch"))
    res["rows"].insert(2, dict(_st(cross), name="Every line cross (first a day), stop 1.5 ATR on a close, target 2R"))
    res["rows"][0]["name"] = "Signals, your settings"
    every = sorted({t["day"] for t in mine + cross})
    res.update(crosses=len(cross), days=len(every), **{"from": every[0] if every else None, "to": every[-1] if every else None})
    if not mine:
        res["trades"] = sorted([t for t in cross if t["r"] is not None], key=lambda t: (t["day"], t["at"]))[-300:]
    return res


# ---- Index ---------------------------------------------------------------------------------------------------
def index_bt(bars_by_ul, analyse, job=lambda s: None):
    """bars_by_ul: {(sym, name): 5-minute candles}; analyse = indexsetup.analyse."""
    trades = []
    for (sym, name), bars in bars_by_ul.items():
        bars = [b for b in bars if "09:15" <= _hm(b["t"]) < "15:30"]
        ends, days = _upto(bars)
        start = 15 if len(days) > 20 else 2              # the noise area needs 14 sessions before (fewer: no noise setup)
        for k, d in enumerate(days[start:]):
            job(f"{name} {d.isoformat()} ({k + 1}/{len(days) - start})")
            now = datetime(d.year, d.month, d.day, 15, 30, tzinfo=IST)
            try:
                v = analyse(sym, bars[:ends[d]], now, None, odds_n=500)
            except Exception:
                continue
            for r in v.get("rows") or []:
                if r.get("verdict") == "done" and r.get("r") is not None:
                    g = ((r.get("odds") or {}).get("grade") or {}).get("word")
                    trades.append({"day": d.isoformat(), "sym": name, "side": r["side"], "name": r["name"],
                                   "group": level_group(str(r["name"]).split(" + ")[0]), "confluence": " + " in str(r["name"]),
                                   "at": r.get("at") or "", "entry": r.get("entry"), "sl": r.get("sl"), "tgt": r.get("t1"),
                                   "r": r["r"], "status": r.get("state") or "", "grade": g, "setup": r.get("setup"),
                                   "daytype": (v.get("daytype") or {}).get("type") or "normal"})
    groups = ([(n, (lambda t, n=n: t["sym"] == n)) for _s, n in bars_by_ul] + by_name(trades, "group")
              + [("On trend days", lambda t: t["daytype"] == "trend"), ("On range days", lambda t: t["daytype"] == "range"),
                 ("On normal days", lambda t: t["daytype"] == "normal"),
                 ("BOS + FVG golden pocket", lambda t: t.get("setup") == "fvg"),
                 ("Liquidity sweeps (yesterday's high / low / 50%)", lambda t: "Sweep of" in str(t["name"])),
                 ("Two levels at once (confluence)", lambda t: t["confluence"]),
                 ("Odds: good", lambda t: t["grade"] == "good"), ("Odds: ok", lambda t: t["grade"] == "ok")] + _sides())
    fit = {}                                            # {day type: {setup kind: stats}}: which setup fits which day
    for t in trades:
        if t.get("r") is not None and t.get("setup"):
            fit.setdefault(t["daytype"], {}).setdefault(t["setup"], []).append(t)
    return summary(trades, groups, {"fit": {d: {k: _st(v) for k, v in ks.items()} for d, ks in fit.items()}})


# ---- News ----------------------------------------------------------------------------------------------------
def trade_day(ts, days):
    """The session a story trades on: its own day if it came before 3 PM on a session day, else the next one."""
    d0 = _day(ts)
    late = _hm(ts) >= "15:00"
    return next((d for d in days if d > d0 or (d == d0 and not late)), None)


def news_bt(stories, c15, mcap_of, job=lambda s: None):
    """stories: [{sym, ts, type, label, w, cr, title}]; c15: {sym: 15-minute candles}; mcap_of(sym): crore or None."""
    trades, seen = [], set()
    for k, s in enumerate(sorted(stories, key=lambda x: x["ts"])):
        bars = c15.get(s["sym"])
        if not bars or not s.get("w"):
            continue
        job(f"{s['sym']} ({k + 1}/{len(stories)})")
        ends, days = _upto(bars)
        d = trade_day(s["ts"], days)
        if not d or (s["sym"], d) in seen:
            continue
        word, _txt = newsplan.size(s, s["w"], mcap_of(s["sym"]))
        if word == "small":
            continue
        seen.add((s["sym"], d))
        side = "BUY" if s["w"] > 0 else "SELL"
        upto = bars[:ends[d]]
        now = datetime(d.year, d.month, d.day, 15, 30, tzinfo=IST)
        p = newsplan.plan(side, upto, now)
        if not p:
            continue
        w = newsplan.retest_watch(side, upto, now, p["entry"])
        if w.get("status") != "confirmed":
            continue
        after = [b for b in upto if b["t"] > w["confirm_t"] and _day(b["t"]) == d]
        r, st = play(side, w["entry"], w["sl"], w["tgt"], after)
        trades.append({"day": d.isoformat(), "sym": s["sym"], "side": side, "size": word, "type": s.get("label") or s.get("type"),
                       "title": (s.get("title") or "")[:90], "at": _hm(w["confirm_t"] + 900), "entry": w["entry"],
                       "sl": w["sl"], "tgt": w["tgt"], "r": r, "status": st})
    groups = [("Big news", lambda t: t["size"] == "big"), ("Medium news", lambda t: t["size"] == "medium"),
              ("Good news (buys)", lambda t: t["side"] == "BUY"), ("Bad news (sells)", lambda t: t["side"] == "SELL")] + by_name(trades, "type", 5)
    return summary(trades, groups, {"stories": len(stories)})


# ---- ★ Best: the trades it gave --------------------------------------------------------------------------------
def best_record(days):
    """days: given.json's {day: [trades]}: every given trade that ended with a result."""
    trades = []
    for d, rows in days.items():
        for t in rows:
            if t.get("r") is None:
                continue
            at = _hm(t["given_at"]) if t.get("given_at") else ""
            trades.append({"day": d, "sym": t["sym"], "side": t["side"], "at": at, "entry": t["entry"], "sl": t["sl"],
                           "tgt": t.get("t1"), "r": t["r"], "status": t.get("status") or "", "src": ", ".join(t.get("src") or []), "hit": bool(t.get("t1_at")),
                           "score": t.get("score")})
    srcs = sorted({x for t in trades for x in t["src"].split(", ") if x})
    groups = ([(f"From {x}", (lambda t, x=x: x in t["src"].split(", "))) for x in srcs]
              + [("Score 70+", lambda t: (t.get("score") or 0) >= 70), ("Score under 70", lambda t: (t.get("score") or 0) < 70)]
              + _sides())
    return summary(trades, groups, {"record": True})
