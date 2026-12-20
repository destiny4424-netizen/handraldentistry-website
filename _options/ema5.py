"""The "5 EMA Short" from an Instagram reel (strategic.trader_, Dec 2026), tested on NIFTY and BANK NIFTY 5-minute candles.

What the reel says (its post description): two or more green candles above the 5 EMA, then a red candle; sell when the
red candle's low breaks, stop-loss at its high, at most 5 trades a day. Its backtest (182 F&O stocks, May 2024 - Jun 2026,
before brokerage) made +₹9,591 with these basic rules and +₹7,07,302 with "4 extra rules" it never names, winning 39% of
1,865 trades. The reel gives no target and no exit time, so these are the numbers used here:

    EMA      the 5-period EMA of 5-minute closes, carried on from day to day
    alert    a red candle (close < open) that closes above the EMA, right after two or more green candles whose lows were
             above the EMA (the whole candle above it)
    entry    sell when a later candle trades below the alert candle's low (filled at that low, or at the open if it opens
             below it), within the next ALERT_LIFE candles; a newer alert replaces an older one. Entries 9:20 to 14:55.
    stop     the alert candle's high
    target   2 × the risk (also tested at 3 ×, the classic "5 EMA" rule); a candle that reaches both counts as the stop,
             and so does an entry candle whose high reaches the stop
    exit     the stop, the target, or 15:15. One trade at a time, at most 5 a day.

Our filters (the reel's 4 rules are secret, so these are guesses, tested as separate rows, not the reel's rules):
    trend    only when the candle's close is below the day's average price so far (shorts on a falling day)
    trend+3  the same, with the 3 × target

Results per futures lot after costs (videotest.costs: brokerage, STT, exchange, GST, stamp and 1 point of slippage each
way), and as the reel sizes it: ₹2,000 risked a trade, after costs.
"""
import videotest

OPEN = 9 * 60 + 15
FIRST_ENTRY, LAST_ENTRY, SQUARE_OFF = 9 * 60 + 20, 14 * 60 + 55, 15 * 60 + 15
PERIOD = 5
GREENS = 2
ALERT_LIFE = 2
MAX_TRADES = 5
RISK_RS = 2000                       # the reel's sizing: ₹2,000 risked a trade
T1, T2 = 2.0, 3.0                    # the two targets tried, in multiples of the risk
VARIANTS = ("basic", "basic3", "trend", "trend3")


def variants():
    """{key: (trend filter, target multiple, name)} with the targets in force now."""
    return {"basic": (False, T1, f"The reel's basic rules, target {T1:g}× risk"),
            "basic3": (False, T2, f"Basic rules, target {T2:g}× risk"),
            "trend": (True, T1, f"Ours: only below the day's average, target {T1:g}×"),
            "trend3": (True, T2, f"Ours: below the day's average, target {T2:g}×")}
WHY = {"stop": "stopped out", "target": "target hit", "15:15": "closed at 15:15"}


def hm(m):
    return f"{m // 60:02d}:{m % 60:02d}"


def emas(days):
    """{date: [ema after each candle]}: one 5-period EMA over every close, day after day."""
    k, e, out = 2 / (PERIOD + 1), None, {}
    for d in sorted(days):
        row = []
        for b in days[d]:
            e = b[4] if e is None else e + k * (b[4] - e)
            row.append(e)
        out[d] = row
    return out


def replay_day(day, bars, ema, trend=False, mult=2.0):
    """Trades of one day: bars [(m, o, h, l, c)], ema[i] = the EMA after candle i."""
    trades, pos, alert, greens, tp = [], None, None, 0, 0.0
    for i, (m, o, h, l, c) in enumerate(bars):
        tp += (h + l + c) / 3
        avg = tp / (i + 1)
        if pos:                                       # the open trade first: stop, target, 15:15
            if h >= pos["stop"]:
                _close(trades, pos, m, pos["stop"], "stop")
                pos = None
            elif l <= pos["target"]:
                _close(trades, pos, m, pos["target"], "target")
                pos = None
            elif m >= SQUARE_OFF:
                _close(trades, pos, m, c, "15:15")
                pos = None
        elif alert and m - alert["m"] <= 5 * ALERT_LIFE and FIRST_ENTRY <= m <= LAST_ENTRY and len(trades) < MAX_TRADES \
                and l < alert["low"]:
            entry = min(o, alert["low"])
            risk = alert["high"] - entry
            if risk > 0:
                pos = {"date": day.isoformat(), "side": "Short", "m_in": m, "in": hm(m), "entry": round(entry, 2),
                       "stop": round(alert["high"], 2), "target": round(entry - mult * risk, 2), "risk": round(risk, 2)}
                alert = None
                if h >= pos["stop"]:                  # ran up to the stop in the same candle: counted as the stop
                    _close(trades, pos, m, pos["stop"], "stop")
                    pos = None
                elif m >= SQUARE_OFF:
                    _close(trades, pos, m, c, "15:15")
                    pos = None
        e = ema[i]
        if c < o and c > e and greens >= GREENS and (not trend or c < avg):
            alert = {"m": m, "high": h, "low": l}
        greens = greens + 1 if (c > o and l > e) else 0
    if pos:
        _close(trades, pos, bars[-1][0], bars[-1][4], "15:15")
    return trades


def _close(trades, t, m, px, why):
    t.update(m_out=m, out=hm(m + 5), exit=round(px, 2), why=why, pts=round(t["entry"] - px, 2))
    t["r"] = round(t["pts"] / t["risk"], 2) if t["risk"] else 0.0
    trades.append(t)


def run(days, lot, sessions=500, label="NIFTY", progress=None):
    ds = sorted(days)
    test = set(ds[-sessions:])
    em = emas(days)
    rows, all_trades = [], {}
    vs = variants()
    for vi, (key, (trend, mult, name)) in enumerate(vs.items()):
        trades = []
        for d in ds:
            if d not in test:
                continue
            trades += replay_day(d, days[d], em[d], trend, mult)
        for t in trades:
            cost = videotest.costs(t["entry"], t["exit"], lot)
            t["net"] = round(t["pts"] * lot - cost)
            t["net_r"] = round(t["net"] / (t["risk"] * lot), 3) if t["risk"] else 0.0   # R after costs
        all_trades[key] = trades
        rows.append(summary(trades, key, name))
        if progress:
            progress(vi + 1, len(vs), "Replaying")
    t0 = sorted(test)
    rep = {"index": label, "from": t0[0].isoformat() if t0 else None, "to": t0[-1].isoformat() if t0 else None,
           "sessions": len(t0), "lot": lot, "risk_rs": RISK_RS, "rows": rows, "years": videotest.by_year(all_trades["basic"]),
           "trades": all_trades["basic"][-400:]}
    rep["verdict"] = verdict(rep)
    return rep


def summary(trades, key, name):
    s = videotest.summary(trades, "all")
    s.update(key=key, name=name, targets=sum(t["why"] == "target" for t in trades),
             at_2000=round(sum(t["net_r"] for t in trades) * RISK_RS),
             risk_pts=round(sum(t["risk"] for t in trades) / len(trades), 1) if trades else None)
    return s


def verdict(rep):
    rows = {r["key"]: r for r in rep["rows"]}
    a = rows["basic"]
    rs = videotest.rs
    if a["trades"] < 30:
        return [f"Only {a['trades']} trades: too few to judge. Test more sessions."]
    lines = [f"The reel's basic rules on {rep['index']}: {a['trades']} trades, {a['win_rate']}% winners, net {rs(a['net'])} per "
             f"futures lot after costs, profit factor {a['pf']}, worst drop {rs(a['max_dd'])}, {a['losing_streak']} losers in a row."
             f" Sized like the reel (₹{RISK_RS:,} risked a trade): {rs(a['at_2000'])} after costs."]
    if a["trades"]:
        per = (a["pts"] * rep["lot"] - a["net"]) / a["trades"]
        lines.append(f"The average stop is only {a['risk_pts']} points, and costs with slippage take about "
                     f"{per / rep['lot']:.1f} points a trade: {per / rep['lot'] / (a['risk_pts'] or 1):.0%} of the risk before "
                     f"the market moves. Tight stops make this setup very sensitive to costs.")
    best = max(rep["rows"], key=lambda r: r["net"])
    good = best["net"] > 0 and (best["pf"] or 0) >= 1.3 and best["trades"] >= 60
    yrs_ok = all(y["net"] > 0 for y in rep["years"] if y["trades"] >= 20)
    if good and (best["key"] != "basic" or yrs_ok):
        lines.append(f"Best version: {best['name']} (net {rs(best['net'])}, profit factor {best['pf']}). Worth paper trading "
                     f"next, not real money yet.")
    elif best["net"] > 0:
        lines.append(f"Best version: {best['name']}, net {rs(best['net'])}, but its profit factor ({best['pf']}) is below 1.3: "
                     f"too thin to survive real fills. Not worth trading as it is.")
    else:
        lines.append("Every version lost money after costs on this data. The reel's result on stocks doesn't carry over to "
                     f"{rep['index']}; its secret 4 rules can't be tested.")
    return lines
