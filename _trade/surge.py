"""Sector surge (8 Dec 2026): a whole group of F&O stocks moving strongly together on heavy volume.

Groups are the scanner's sectors plus a few themes that cut across them (defence, railways, PSU banks), so a
defence rally is seen even when the rest of Capital Goods is quiet. From the same 15-minute candles as the
other scans, after each one closes:

  move      the group's average move from yesterday's close, at least 1.5% either way
  breadth   at least 70% of its stocks moving that way (and at least 3 stocks)
  volume    today's volume so far at least 1.5x the usual by this time of day (average of the last 5 sessions)

One alert per group and direction a day, naming the leaders (biggest movers on good volume).
"""
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))
MIN_PCT, MIN_BREADTH, MIN_RVOL, MIN_N, DAYS = 1.5, 0.7, 1.5, 3, 5
THEMES = {
    "Defence": "HAL BEL BDL MAZDOCK COCHINSHIP DATAPATTNS BEML SOLARINDS BHARATFORG ASTRAMICRO PARAS GRSE MTARTECH",
    "Railways": "RVNL IRFC IRCON RAILTEL TITAGARH RITES IRCTC CONCOR JWL BEML",
    "PSU Banks": "SBIN BANKBARODA PNB CANBK UNIONBANK BANKINDIA INDIANB IOB UCOBANK CENTRALBK MAHABANK",
}


def _day(t):
    return datetime.fromtimestamp(int(t), IST).strftime("%Y-%m-%d")


def stock_today(closed):
    """{pct, rvol, last} for the last session in `closed` (15-minute candles), or None."""
    by = {}
    for c in closed:
        by.setdefault(_day(c["t"]), []).append(c)
    days = sorted(by)
    if len(days) < 2:
        return None
    today, prev = by[days[-1]], by[days[-2]]
    pc = prev[-1]["c"]
    if not pc:
        return None
    k = len(today)                                     # the same number of candles into each earlier session
    usual = [sum(c["v"] for c in by[d][:k]) for d in days[-1 - DAYS:-1] if len(by[d]) >= k]
    base = sum(usual) / len(usual) if usual else 0
    vol = sum(c["v"] for c in today)
    return {"pct": round(100 * (today[-1]["c"] - pc) / pc, 2), "rvol": round(vol / base, 2) if base else None,
            "last": today[-1]["c"], "day": days[-1]}


def groups(symbols, sector_of):
    out = {}
    for s in symbols:
        sec = sector_of(s)
        if sec and sec != "Others":
            out.setdefault(sec, []).append(s)
    for name, names in THEMES.items():
        mine = [s for s in names.split() if s in symbols]
        if mine:
            out[name] = mine
    return out


def find(c15, sector_of):
    """Every group surging now: [{group, side, pct, n, with, rvol, leaders: [{sym, key, pct, rvol, last}], day}]."""
    st = {sym: dict(x, key=k) for sym, (k, closed) in c15.items() if (x := stock_today(closed))}
    if not st:
        return []
    day = max(x["day"] for x in st.values())
    st = {s: x for s, x in st.items() if x["day"] == day}
    out = []
    for name, syms in groups(set(st), sector_of).items():
        rows = [dict(st[s], sym=s) for s in syms]
        if len(rows) < MIN_N:
            continue
        pct = sum(r["pct"] for r in rows) / len(rows)
        side = 1 if pct > 0 else -1
        agree = sum(1 for r in rows if r["pct"] * side > 0)
        vols = [r["rvol"] for r in rows if r["rvol"]]
        rvol = sum(vols) / len(vols) if vols else 0
        if abs(pct) < MIN_PCT or agree < MIN_BREADTH * len(rows) or rvol < MIN_RVOL:
            continue
        lead = sorted((r for r in rows if r["pct"] * side > 0), key=lambda r: -r["pct"] * side)[:3]
        out.append({"group": name, "side": "BUY" if side == 1 else "SELL", "pct": round(pct, 2), "n": len(rows),
                    "with": agree, "rvol": round(rvol, 2), "day": day,
                    "leaders": [{k: r[k] for k in ("sym", "key", "pct", "rvol", "last")} for r in lead]})
    themed = {(x["sym"], g["side"]) for g in out if g["group"] in THEMES for x in g["leaders"]}
    out = [g for g in out if g["group"] in THEMES or not all((x["sym"], g["side"]) in themed for x in g["leaders"])]
    out.sort(key=lambda g: -abs(g["pct"]))                 # a sector carried only by a surging theme's stocks: once
    return out
