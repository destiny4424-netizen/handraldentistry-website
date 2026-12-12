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
  - volume: the 9:15 candle against the usual 9:15 candle (10 sessions)
Since the first real backtest (11 Dec 2026, see choose()): a Trade (and its alert) needs the sector strong AND the 9:15
volume 1.5× the usual; T1 is 1R or 2R by the backtest; a side whose filtered trades lost doesn't alert.
Costs in every R: 0.05% of the price for the round trip (brokerage, STT, charges, slippage), in R.
"""
from datetime import datetime, timedelta, timezone

import given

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


def follow(sig, today, now_ts=None, t1_r=None, final=False):
    """The trade on today's closed 5-minute candles after 9:25: {status, r (after costs), events}.
    Half at T1, the rest trailed on the 9 EMA; the stop only on a 5-minute close; out at 3:15.
    final: a past day (backtest): if the candles stop before 3:15, out at the last one."""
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
        if final:
            st.update(status="Closed at the day's last candle", exit=p, r=st["now_r"])
    return st


def wait_noise(sig, today, now_ts=None):
    """The morning-noise rule (given.after_noise): the 9:25 signal is held to 10:00 and given then only if it held,
    from the 10:00 price, with T1 the same number of R away. Returns (signal to follow or None, state, why):
    state "go" (given at 10:00), "hold" (before 10:00) or "skip"."""
    s = 1 if sig["side"] == "BUY" else -1
    risk0 = abs(sig["entry"] - sig["sl"]) or 1e-9
    closed = [b for b in today if now_ts is None or b["t"] + 300 <= now_ts]
    n = given.after_noise(sig["side"], sig["entry"], sig["sl"], sig["t1"], closed, sig["t"],
                          now_ts if now_ts is not None else float("inf"))
    if n is None:
        return sig, "go", ""
    if n["state"] != "go":
        return None, n["state"], n["why"]
    entry = n["entry"]
    risk = abs(entry - sig["sl"])
    t1 = entry + s * (sig["t1"] - sig["entry"]) * s / risk0 * risk
    return dict(sig, entry=entry, t1=round(t1, 2), t=int(n["at"]), entry_925=sig["entry"],
                risk_pct=round(100 * risk / entry, 2)), "go", n["why"]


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
            e2 = follow(sg, today, t1_r=2.0, final=True)         # at 9:25, no wait: only to compare
            w, _state, why = wait_noise(sg, today)
            row = {"day": d.isoformat(), "sym": sg["sym"], "side": sg["side"], "entry": sg["entry"], "sl": sg["sl"],
                   "risk_pct": sg["risk_pct"], "vol_ok": sg["vol_ok"], "sector_ok": sp is not None and sp * s >= SECTOR_PCT,
                   "r_925": e2["r"], "t1_925": bool(e2["t1_at"]), "r": None, "status": why, "t1": False,
                   "r_1r": None, "t1_1r": False, "noise": why}
            if w:
                r2 = follow(w, today, t1_r=2.0, final=True)
                r1 = follow(w, today, t1_r=1.0, final=True)
                row.update(entry=w["entry"], r=r2["r"], status=r2["status"], t1=bool(r2["t1_at"]),
                           r_1r=r1["r"], t1_1r=bool(r1["t1_at"]))
            trades.append(row)
    early = trades
    trades = [t for t in trades if t["r"] is not None]          # the ones the morning noise let through
    filt = [t for t in trades if t["sector_ok"] and t["vol_ok"]]
    mid = all_days[len(all_days) // 2].isoformat() if all_days else ""
    halves = [dict(_st(h), r1=_st(h, "r_1r", "t1_1r"), days=sorted({t["day"] for t in h})[:1] + sorted({t["day"] for t in h})[-1:])
              for h in ([t for t in filt if t["day"] < mid], [t for t in filt if t["day"] >= mid])]
    return {"trades": trades, "stats": stats(trades, early), "days": len(all_days), "halves": halves,
            "noise": {"signals": len(early), "kept": len(trades)},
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


FILTERED = "Sector + vol"
MIN_N = 20                                     # trades a backtest row needs before the desk goes by it


NO_WAIT = "Sector + vol, at 9:25 (no 10:00 wait)"


def stats(trades, early=None):
    """Each row: the 2R result, and the same trades with T1 at 1R under "r1". early: every signal, with what it
    made taken at 9:25 without waiting out the morning noise (r_925), for one row to compare."""
    f = [t for t in trades if t["sector_ok"] and t["vol_ok"]]
    rows = (("All", trades), ("Volume strong", [t for t in trades if t["vol_ok"]]),
            ("Sector strong", [t for t in trades if t["sector_ok"]]), (FILTERED, f),
            (FILTERED + ", buys", [t for t in f if t["side"] == "BUY"]),
            (FILTERED + ", sells", [t for t in f if t["side"] == "SELL"]),
            ("All buys", [t for t in trades if t["side"] == "BUY"]), ("All sells", [t for t in trades if t["side"] == "SELL"]))
    out = {k: dict(_st(v), r1=_st(v, "r_1r", "t1_1r")) for k, v in rows}
    if early:
        out[NO_WAIT] = _st([t for t in early if t["sector_ok"] and t["vol_ok"]], "r_925", "t1_925")
    return out


def choose(bt):
    """What the desk goes by, from the last backtest (owner, 11 Dec 2026: "Anything to be changed in setup", after
    the first real run: the whole list lost, sector + volume made money, sells lost, T1 at 2R was rarely hit):
      - only trades with a strong sector AND strong 9:15 volume are a Trade (alert); the rest are shown, no alert
      - T1 at 1R or 2R: whichever did better on those trades (20+ of them), else 2R
      - buys / sells: a side whose filtered trades lost money (20+ of them) doesn't alert"""
    st = (bt or {}).get("stats") or {}
    f = st.get(FILTERED) or {}
    t1 = 2.0
    if f.get("n", 0) >= MIN_N and "r1" in f and f["r1"].get("avg_r", -99) > f.get("avg_r", -99):
        t1 = 1.0
    sides = {}
    for side, name in (("BUY", FILTERED + ", buys"), ("SELL", FILTERED + ", sells")):
        x = st.get(name) or {}
        x = x.get("r1") or {} if t1 == 1.0 else x
        sides[side] = None if x.get("n", 0) < MIN_N else {"ok": x["avg_r"] > 0, "avg_r": x["avg_r"], "n": x["n"]}
    return {"t1_r": t1, "sides": sides, "from_bt": f.get("n", 0) >= MIN_N and "r1" in f}


def weak(sig, sector_ok, rule):
    """Why a signal is not a Trade under the desk's rule (None if it is)."""
    if not sector_ok and not sig.get("vol_ok"):
        return "sector not strong the same way, and the 9:15 volume under 1.5× the usual"
    if not sector_ok:
        return "sector not strong the same way (0.5%+ by 9:25)"
    if not sig.get("vol_ok"):
        return "9:15 volume under 1.5× the usual"
    sd = (rule or {}).get("sides", {}).get(sig["side"])
    if sd and not sd["ok"]:
        return f"the backtest's {sig['side'].lower()}s with sector + volume lost ({sd['avg_r']:+.2f}R a trade over {sd['n']})"
    return None


def daily_from(bars5):
    """Daily candles from 5-minute ones (when the desk has no daily history for a stock)."""
    return [{"t": v[0]["t"], "o": v[0]["o"], "h": max(b["h"] for b in v), "l": min(b["l"] for b in v), "c": v[-1]["c"],
             "v": sum(b["v"] for b in v)} for _d0, v in sorted(sessions(bars5).items())]
