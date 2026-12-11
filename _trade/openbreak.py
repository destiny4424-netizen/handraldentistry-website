"""2-day-high opening breakout (owner, 11 Dec 2026: notes of SwingRadar's reel "Intraday Opening-Minutes Breakout").

From the video:
  - Rule 2: the 9:15 and the 9:20 five-minute candles BOTH close above the previous 2 days' high.
  - Bonus: the whole sector strong too ("sone pe suhaga").
  - Book half at 1:1 or 1:2, trail the rest with the 9 EMA ("one big winner covers many small losses").
Not in the video's frames (rules 1, 3, 4), filled in here and said so on the screen:
  - good-volume F&O stocks only (₹200 crore and 5 lakh shares a day on average over the earlier sessions)
  - sells: the mirror, both candles close below the previous 2 days' low
  - entry at the 9:20 candle's close (9:25); stop just past the opening low (high for sells) of the two candles,
    counted only on a 5-minute CLOSE (the owner's rule), at least 0.3% away; a stop wider than 2.5% of the price: skipped
  - half booked at T1 (2R; 1R shown in the backtest too), the rest out on a 5-minute close back across the 9 EMA
    (5-minute) after T1; if T1 never comes, the stop or 3:15
  - volume: the 9:15 candle against the usual 9:15 candle (10 sessions), shown, and tested in the backtest
Costs in every R: 0.05% of the price for the round trip (brokerage, STT, charges, slippage), in R.
"""
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))
T1_R = 2.0
MAX_RISK_PCT = 2.5
MIN_RISK_PCT = 0.3                     # a tiny opening range: the stop goes at least this far (a close-only stop needs room)
COST_PCT = 0.05
SECTOR_PCT = 0.5                       # the sector's average move from yesterday's close, the trade's way, by 9:25
VOL_X = 1.5                            # 9:15 candle volume vs the usual 9:15 candle
MIN_TURNOVER_CR, MIN_AVG_LAKH = 200, 5


def _d(t):
    return datetime.fromtimestamp(t, IST)


def _hm(t):
    return _d(t).strftime("%H:%M")


def sessions(bars):
    """{date: [candles]} in order, market hours only (9:15 to 3:30)."""
    out = {}
    for b in bars:
        if "09:15" <= _hm(b["t"]) < "15:30":
            out.setdefault(_d(b["t"]).date(), []).append(b)
    return out


def two_day(daily, d):
    """The previous two whole sessions before date d from daily candles: {hi2, lo2, pc, turnover_cr, avg_lakh, liquid}."""
    prev = [c for c in daily or [] if _d(c["t"]).date() < d]
    if len(prev) < 2:
        return None
    a, b = prev[-2], prev[-1]
    last = prev[-20:]
    t = sum(c["v"] * c["c"] for c in last) / len(last) / 1e7
    s = sum(c["v"] for c in last) / len(last) / 1e5
    return {"hi2": max(a["h"], b["h"]), "lo2": min(a["l"], b["l"]), "pc": b["c"], "turnover_cr": round(t),
            "avg_lakh": round(s, 1), "liquid": t >= MIN_TURNOVER_CR and s >= MIN_AVG_LAKH}


def ema(vals, n=9):
    out, k, e = [], 2 / (n + 1), None
    for v in vals:
        e = v if e is None else e + k * (v - e)
        out.append(e)
    return out


def signal(sym, today, lv, usual915=None, t1_r=T1_R):
    """The setup on today's 5-minute candles (only the 9:15 and 9:20 ones are needed), or None.
    lv: two_day() (the previous two sessions' high, low and close). Returns entry, stop, T1 and the checks."""
    if len(today) < 2 or not lv:
        return None
    c1, c2 = today[0], today[1]
    if (_hm(c1["t"]), _hm(c2["t"])) != ("09:15", "09:20"):
        return None
    hi2, lo2 = lv["hi2"], lv["lo2"]
    if c1["c"] > hi2 and c2["c"] > hi2:
        side, level = 1, hi2
    elif c1["c"] < lo2 and c2["c"] < lo2:
        side, level = -1, lo2
    else:
        return None
    entry = c2["c"]
    ext = min(c1["l"], c2["l"]) if side == 1 else max(c1["h"], c2["h"])
    sl = ext - side * 0.0005 * entry                          # just past the opening low / high
    if abs(entry - sl) < MIN_RISK_PCT / 100 * entry:
        sl = entry - side * MIN_RISK_PCT / 100 * entry
    risk = abs(entry - sl)
    out = {"sym": sym, "side": "BUY" if side == 1 else "SELL", "level": round(level, 2), "entry": round(entry, 2),
           "sl": round(sl, 2), "t1": round(entry + side * t1_r * risk, 2), "risk_pct": round(100 * risk / entry, 2),
           "t": c2["t"] + 300, "vol_x": round(c1["v"] / usual915, 1) if usual915 else None,
           "prev_close": lv["pc"], "pct": round(100 * (entry / lv["pc"] - 1), 2)}
    out["vol_ok"] = out["vol_x"] is not None and out["vol_x"] >= VOL_X
    if out["risk_pct"] > MAX_RISK_PCT:
        out["skip"] = f"stop {out['risk_pct']}% away (more than {MAX_RISK_PCT}%)"
    return out


def follow(sig, today, now_ts=None, t1_r=None):
    """The trade on today's closed 5-minute candles after 9:25: {status, r (after costs), events}.
    Half at T1, the rest trailed on the 9 EMA; the stop only on a 5-minute close; out at 3:15."""
    s = 1 if sig["side"] == "BUY" else -1
    entry, sl = sig["entry"], sig["sl"]
    risk = abs(entry - sl) or 1e-9
    t1 = entry + s * (t1_r or T1_R) * risk if t1_r else sig["t1"]
    cost_r = COST_PCT / 100 * entry / risk
    R = lambda p: (p - entry) * s / risk
    closes = [b["c"] for b in today]
    e9 = ema(closes)
    st = {"status": "In the trade", "r": None, "t1_at": None, "events": [], "exit": None}
    half = None
    for i, b in enumerate(today):
        end = b["t"] + 300
        if b["t"] < sig["t"] or (now_ts and end > now_ts):
            continue
        hm = _hm(b["t"])
        if half is None:
            if (b["c"] - sl) * s <= 0:
                st.update(status="SL hit", exit=b["c"], r=round(R(b["c"]) - cost_r, 2))
                st["events"].append([end, f"5-min close {b['c']:,.2f} past the stop {sl:,.2f}: out ({st['r']:+.2f}R)"])
                break
            if ((b["h"] if s == 1 else b["l"]) - t1) * s >= 0:
                half = R(t1)
                st.update(status="T1 hit · rest trailing on the 9 EMA", t1_at=end)
                st["events"].append([end, f"T1 {t1:,.2f} hit: half booked (+{half:.1f}R), the rest trails on the 9 EMA"])
        elif st["t1_at"] != end:
            if (b["c"] - e9[i]) * s < 0:
                rest = R(b["c"])
                st.update(status="Trailed out on the 9 EMA", exit=b["c"], r=round((half + rest) / 2 - cost_r, 2))
                st["events"].append([end, f"5-min close {b['c']:,.2f} back across the 9 EMA {e9[i]:,.2f}: rest out "
                                          f"({rest:+.2f}R), trade {st['r']:+.2f}R"])
                break
        if hm >= "15:15":
            p = b["c"]
            r = R(p) if half is None else (half + R(p)) / 2
            st.update(status="Closed at 3:15", exit=p, r=round(r - cost_r, 2))
            st["events"].append([end, f"Closed at 3:15 at {p:,.2f} ({st['r']:+.2f}R)"])
            break
    if st["r"] is None and today:                              # still open: what it's worth now
        p = today[-1]["c"]
        st["now_r"] = round((R(p) if half is None else (half + R(p)) / 2) - cost_r, 2)
    return st


def sector_moves(firsts, sector_of):
    """{sector: average % move from yesterday's close at 9:25} from {sym: (prev_close, 9:20 close)}."""
    by = {}
    for sym, (pc, c) in firsts.items():
        if pc:
            by.setdefault(sector_of(sym), []).append(100 * (c / pc - 1))
    return {k: sum(v) / len(v) for k, v in by.items() if len(v) >= 2}


def usual_first(ss, ds):
    """The usual 9:15 candle volume over the sessions ds (dates in ss)."""
    v = [ss[x][0]["v"] for x in ds if ss.get(x) and _hm(ss[x][0]["t"]) == "09:15"]
    return sum(v) / len(v) if v else None


def backtest(bars_by_sym, daily_by_sym, sector_of, days=None):
    """Every signal of every past session in the data, followed to the end of its day. bars_by_sym: {sym: 5-minute
    candles over several weeks}; daily_by_sym: {sym: daily candles} (2-day levels and good volume).
    Returns {"trades": [...], "stats": {...}} (variants: T1 at 1R and 2R, sector strong, volume strong, buys, sells)."""
    by_sym = {sym: sessions(b) for sym, b in bars_by_sym.items()}
    all_days = sorted({d for s in by_sym.values() for d in s if len(s[d]) >= 70})
    if days:
        all_days = all_days[-days:]
    trades = []
    for d in all_days:
        firsts, sigs = {}, []
        for sym, ss in by_sym.items():
            today = ss.get(d) or []
            lv = two_day(daily_by_sym.get(sym), d)
            if len(today) < 2 or not lv:
                continue
            firsts[sym] = (lv["pc"], today[1]["c"])
            if not lv["liquid"]:
                continue
            ds = sorted(x for x in ss if x < d)[-10:]
            sg = signal(sym, today, lv, usual_first(ss, ds))
            if sg and not sg.get("skip"):
                sigs.append((sg, today))
        sec = sector_moves(firsts, sector_of)
        for sg, today in sigs:
            s = 1 if sg["side"] == "BUY" else -1
            sp = sec.get(sector_of(sg["sym"]))
            r2 = follow(sg, today)
            r1 = follow(sg, today, t1_r=1.0)
            trades.append({"day": d.isoformat(), "sym": sg["sym"], "side": sg["side"], "entry": sg["entry"], "sl": sg["sl"],
                           "risk_pct": sg["risk_pct"], "vol_ok": sg["vol_ok"],
                           "sector_ok": sp is not None and sp * s >= SECTOR_PCT,
                           "r": r2["r"], "status": r2["status"], "t1": bool(r2["t1_at"]), "r_1r": r1["r"], "t1_1r": bool(r1["t1_at"])})
    return {"trades": trades, "stats": stats(trades), "days": len(all_days),
            "from": all_days[0].isoformat() if all_days else None, "to": all_days[-1].isoformat() if all_days else None}


def _st(rows, key="r", hit="t1"):
    rs = [t[key] for t in rows if t.get(key) is not None]
    if not rs:
        return {"n": 0}
    win, loss = sum(r for r in rs if r > 0), -sum(r for r in rs if r < 0)
    return {"n": len(rs), "t1_pct": round(100 * sum(1 for t in rows if t.get(hit)) / len(rows)),
            "win_pct": round(100 * sum(1 for r in rs if r > 0) / len(rs)), "avg_r": round(sum(rs) / len(rs), 2),
            "total_r": round(sum(rs), 1), "pf": round(win / loss, 2) if loss else None,
            "best": round(max(rs), 2), "worst": round(min(rs), 2)}


def stats(trades):
    return {
        "All, T1 2R": _st(trades),
        "All, T1 1R": _st(trades, "r_1r", "t1_1r"),
        "Sector strong": _st([t for t in trades if t["sector_ok"]]),
        "Volume strong": _st([t for t in trades if t["vol_ok"]]),
        "Sector + vol": _st([t for t in trades if t["sector_ok"] and t["vol_ok"]]),
        "Buys": _st([t for t in trades if t["side"] == "BUY"]),
        "Sells": _st([t for t in trades if t["side"] == "SELL"]),
    }


def daily_from(bars5):
    """Daily candles from 5-minute ones (when the desk has no daily history for a stock)."""
    return [{"t": v[0]["t"], "o": v[0]["o"], "h": max(b["h"] for b in v), "l": min(b["l"] for b in v), "c": v[-1]["c"],
             "v": sum(b["v"] for b in v)} for _d0, v in sorted(sessions(bars5).items())]
