"""The index day setup for NIFTY and BANK NIFTY: a noise-area breakout, held while the trend lasts.

Why this one. The owner asked for one setup built from what is known about intraday index trading, in place of the
earlier ones (the four option-wall setups, sell on rise / buy on dip and BTST). What the evidence says:
  * Intraday momentum in index futures is the best-documented effect. Zarattini, Aziz and Barbon, "Beat the Market:
    An Effective Intraday Momentum Strategy for S&P500 ETF (SPY)" (Swiss Finance Institute RP 24-97, 2024): a move out
    of the day's "noise area" tends to keep going; trailing the trade with the noise boundary and VWAP kept the winners
    and cut the losers. Gao, Han, Li and Zhou (Journal of Financial Economics 2018): the first half hour predicts the
    last half hour. A study of NIFTY 50 found the same for its first 20 minutes.
  * Opening range breakouts work with a stop and on "in play" days, but replications on indices found most of the
    gross edge eaten by costs (QuantConnect, MQL5, QuantInsti replications). Costs are therefore in every number here.
  * Order blocks and liquidity sweeps are taught widely (ICT/SMC, Wyckoff's spring and upthrust, Raschke's Turtle Soup)
    but have no published test showing an edge; one placebo test found order blocks no better than random levels.
    They are kept here only as variants to be tested against the core on the same data, never traded on faith.
  * Price action books (Brooks, Volman, Dalton's Market Profile) agree on one thing that matters here: trade with the
    trend on a trend day, don't fade it, and stay in while the trend holds. That is what the core does.

Core setup ("nab", traded live and on paper), on 5-minute index candles:
  noise    sigma(t) = the average of |close at time t / day's open - 1| over the previous 14 sessions
  area     upper = max(open, yesterday's close) x (1 + sigma(t)); lower = min(open, yesterday's close) x (1 - sigma(t))
  entry    checked on the candles that close at :00 and :30, from 10:00 to 14:30. A close above the upper boundary buys
           a call; a close below the lower boundary buys a put. One position at a time, at most MAX_TRADES a day.
  stop     fixed when the trade is taken: one noise width beyond the boundary, on any 5-minute close.
  exit     the trend is over: at a :00 / :30 close back below max(upper boundary, the day's average price) for a call
           (above min(lower boundary, average) for a put). The index has no volume, so the day's average typical price
           stands in for VWAP. No target: the trend decides. Anything open is closed at 15:15.
Variants (backtest only, to see if they add anything):
  every5  the core, with the trend exit checked on every 5-minute close instead of each half hour
  first30 the core, only in the direction of the first half hour (9:15-9:45), after Gao et al.
  sweep   liquidity sweep / failed break: a candle pokes past yesterday's high or low or the opening range (9:15-9:30)
          and closes back inside; trade back the other way, stop just past the wick, target 2R
  ob      order-block pullback: after a core break, wait for price to come back into the last opposite candle before
          the break and close back in the trend direction; stop just past that candle; same exits as the core
  t2r     the core with a fixed target: out when the index touches entry + 2 × the risk (the owner's open target, tested)
  be      the core, with the stop moved to the entry price once the index has been 1 × the risk in profit
Every backtest trade also records best_r: the most it was in profit on the way (from the candles' highs / lows),
in units of its risk, to show how many losers were up first and gave it back.
Results are per futures lot, after costs (videotest.costs); the live trade buys the at-the-money option.
"""
import json
import os
import threading
from datetime import date, datetime

import videotest

IST = videotest.IST
OPEN = 9 * 60 + 15
FIRST_CHECK = 9 * 60 + 55            # candle start minutes: this candle closes at 10:00
LAST_ENTRY = 14 * 60 + 25            # closes at 14:30
SQUARE_OFF = 15 * 60 + 10            # closes at 15:15
LOOKBACK = 14
MIN_HISTORY = 10
MAX_TRADES = 2
STOP_WIDTHS = 1.0                    # the stop: this many noise widths past the boundary
OR_BARS = 3                          # opening range 9:15-9:30
SWEEP_BUF = 0.0005                   # stop 0.05% past the wick
OB_BACK = 6
SETUP_KEY = "nab"
NAMES = {"nab": "Noise-area breakout (the setup)", "every5": "Same, trend exit on every 5-min close",
         "first30": "Same, only with the first half hour", "sweep": "Liquidity sweep (failed break)",
         "ob": "Order-block pullback after the break", "t2r": "Same, fixed target at 2× the risk",
         "be": "Same, stop to entry once 1× the risk in profit"}
VARIANTS = ("nab", "every5", "first30", "sweep", "ob", "t2r", "be")
WHY = {"stop": "stopped out", "trend": "trend over", "15:15": "closed at 15:15", "target": "target hit"}


def hhmm(m):
    return f"{m // 60:02d}:{m % 60:02d}"


def half_hour(m):
    return (m + 5) % 30 == 0


# ── The noise area ────────────────────────────────────────────────────────────────────────────
def noise(history):
    """{candle minute: sigma} from up to LOOKBACK earlier days of [(m, o, h, l, c)]."""
    acc = {}
    for bars in history[-LOOKBACK:]:
        o = bars[0][1]
        for m, _, _, _, c in bars:
            acc.setdefault(m, []).append(abs(c / o - 1))
    return {m: sum(v) / len(v) for m, v in acc.items() if len(v) >= MIN_HISTORY}


def area(bars, prev_close, sig):
    """[(m, upper, lower, average)] for today's candles so far."""
    o = bars[0][1]
    hi_ref, lo_ref = max(o, prev_close), min(o, prev_close)
    out, tp = [], 0.0
    for i, (m, _, h, l, c) in enumerate(bars):
        tp += (h + l + c) / 3
        s = sig.get(m)
        out.append((m, hi_ref * (1 + s) if s else None, lo_ref * (1 - s) if s else None, tp / (i + 1)))
    return out


# ── Replaying a day ───────────────────────────────────────────────────────────────────────────
def _trade(setup, side, b, entry, stop, target=None, level=None):
    return {"setup": setup, "side": side, "m_in": b[0], "in": hhmm(b[0] + 5), "entry": round(entry, 2),
            "stop": round(stop, 2), "target": round(target, 2) if target else None, "level": round(level, 2) if level else None,
            "risk0": round(abs(entry - stop), 2), "best": round(entry, 2)}


def _close(t, b, px, why):
    t.update(m_out=b[0], out=hhmm(b[0] + 5), exit=round(px, 2), why=why)
    t["pts"] = round((t["exit"] - t["entry"]) * t["side"], 2)
    risk = t.get("risk0") or abs(t["entry"] - t["stop"])
    t["r"] = round(t["pts"] / risk, 2) if risk else 0.0
    best = max(t.get("best", t["entry"]) * t["side"], t["exit"] * t["side"]) * t["side"]
    t["best_r"] = round((best - t["entry"]) * t["side"] / risk, 2) if risk else 0.0
    return t


def replay_day(bars, history, prev_close, setup="nab"):
    """Trades on one day's candles [(m, o, h, l, c)], given earlier days and yesterday's close.
    A trade still running at the last candle has why 'open' (live)."""
    sig = noise(history)
    if not bars or not sig or not prev_close:
        return []
    if setup == "sweep":
        return _sweep(bars, history[-1] if history else None, prev_close)
    ar = area(bars, prev_close, sig)
    first30 = None
    if setup == "first30":
        at = next((b for b in bars if b[0] == 9 * 60 + 40), None)
        first30 = (1 if at[4] > bars[0][1] else -1) if at else 0
    trades, pos, ob = [], None, None
    for i, b in enumerate(bars):
        m, o, h, l, c = b
        _, up, lo, avg = ar[i]
        if pos:
            fav = h if pos["side"] > 0 else l                   # the best price this candle
            if (c - pos["stop"]) * pos["side"] <= 0:
                trades.append(_close(pos, b, c, "stop"))
                pos = None
            elif pos["target"] and (fav - pos["target"]) * pos["side"] >= 0:
                pos["best"] = fav
                trades.append(_close(pos, b, pos["target"], "target"))
                pos = None
            elif m >= SQUARE_OFF:
                trades.append(_close(pos, b, c, "15:15"))
                pos = None
            elif up is not None and (half_hour(m) or setup == "every5"):
                line = max(up, avg) if pos["side"] > 0 else min(lo, avg)
                if (c - line) * pos["side"] < 0:
                    trades.append(_close(pos, b, c, "trend"))
                    pos = None
            if pos:
                if (fav - pos["best"]) * pos["side"] > 0:
                    pos["best"] = round(fav, 2)
                if setup == "be" and (pos["best"] - pos["entry"]) * pos["side"] >= pos["risk0"] \
                        and (pos["entry"] - pos["stop"]) * pos["side"] > 0:
                    pos["stop"] = pos["entry"]                  # from the next candle: a close back at the entry is out
            continue
        if len(trades) >= MAX_TRADES or m > LAST_ENTRY or up is None:
            continue
        if setup == "ob" and ob:                              # waiting for the return to the order block
            zl, zh, side = ob
            if side > 0 and l <= zh and c > zl and c > o and c > avg:
                pos = _trade("ob", 1, b, c, zl * (1 - SWEEP_BUF), level=zh)
            elif side < 0 and h >= zl and c < zh and c < o and c < avg:
                pos = _trade("ob", -1, b, c, zh * (1 + SWEEP_BUF), level=zl)
            if pos:
                ob = None
                continue
        if m < FIRST_CHECK or not half_hour(m):
            continue
        side = 1 if c > up else -1 if c < lo else 0
        if not side or (first30 is not None and side != first30):
            continue
        width = bars[0][1] * sig[m]
        if setup == "ob":
            if ob and ob[2] == side:
                continue
            j = next((k for k in range(i, max(i - OB_BACK, 0) - 1, -1) if (bars[k][4] - bars[k][1]) * side < 0), None)
            ob = (bars[j][3], bars[j][2], side) if j is not None else None
            continue
        bound = up if side > 0 else lo
        stop = bound - side * width * STOP_WIDTHS
        pos = _trade(setup, side, b, c, stop, target=c + side * 2 * abs(c - stop) if setup == "t2r" else None, level=bound)
    if pos:
        pos.update(m_out=None, out=None, exit=None, why="open", pts=None, r=None)
        trades.append(pos)
    return trades


def _sweep(bars, prev_bars, prev_close):
    """Failed breaks of yesterday's high / low and of the opening range."""
    trades, pos, used = [], None, set()
    pdh, pdl = (max(b[2] for b in prev_bars), min(b[3] for b in prev_bars)) if prev_bars else (None, None)
    orh = max(b[2] for b in bars[:OR_BARS]) if len(bars) >= OR_BARS else None
    orl = min(b[3] for b in bars[:OR_BARS]) if len(bars) >= OR_BARS else None
    for i, b in enumerate(bars):
        m, o, h, l, c = b
        if pos:
            if (c - pos["stop"]) * pos["side"] <= 0:
                trades.append(_close(pos, b, c, "stop"))
                pos = None
            elif (h if pos["side"] > 0 else l) * pos["side"] >= pos["target"] * pos["side"]:
                trades.append(_close(pos, b, pos["target"], "target"))
                pos = None
            elif m >= SQUARE_OFF:
                trades.append(_close(pos, b, c, "15:15"))
                pos = None
            continue
        if i < OR_BARS or len(trades) >= MAX_TRADES or m > LAST_ENTRY:
            continue
        for name, lvl, side in (("pdh", pdh, -1), ("orh", orh, -1), ("pdl", pdl, 1), ("orl", orl, 1)):
            if lvl is None or name in used:
                continue
            if side < 0 and h > lvl and c < lvl and c < o:
                stop = h * (1 + SWEEP_BUF)
            elif side > 0 and l < lvl and c > lvl and c > o:
                stop = l * (1 - SWEEP_BUF)
            else:
                continue
            used.add(name)
            pos = _trade("sweep", side, b, c, stop, c + side * 2 * abs(c - stop), level=lvl)
            break
    if pos:
        pos.update(m_out=None, out=None, exit=None, why="open", pts=None, r=None)
        trades.append(pos)
    return trades


# ── Backtest ──────────────────────────────────────────────────────────────────────────────────
def run(days, lot, sessions=500, label="NIFTY", progress=None):
    """days {date: [(m, o, h, l, c)]} -> report of every variant, per futures lot after costs."""
    ds = sorted(days)
    at = {d: i for i, d in enumerate(ds)}
    test = [d for d in ds[-sessions:] if at[d] >= MIN_HISTORY]
    rows, all_trades = [], {}
    for vi, v in enumerate(VARIANTS):
        trades = []
        for d in test:
            k = at[d]
            hist = [days[x] for x in ds[max(0, k - LOOKBACK):k]]
            for t in replay_day(days[d], hist, days[ds[k - 1]][-1][4], v):
                if t["why"] == "open":
                    continue
                t["date"] = d.isoformat()
                t["net"] = round(t["pts"] * lot - videotest.costs(t["entry"], t["exit"], lot))
                trades.append(t)
        all_trades[v] = trades
        rows.append(summary(trades, v))
        if progress:
            progress(vi + 1, len(VARIANTS), "Replaying")
    rep = {"index": label, "from": test[0].isoformat() if test else None, "to": test[-1].isoformat() if test else None,
           "sessions": len(test), "lot": lot, "rows": rows, "years": videotest.by_year(all_trades["nab"]),
           "trades": [dict(t, side="Long" if t["side"] > 0 else "Short") for t in all_trades["nab"][-400:]]}
    rep["verdict"] = verdict(rep)
    return rep


def summary(trades, key):
    s = videotest.summary(trades, "all")
    s.update(key=key, name=NAMES[key], trend_exits=sum(t["why"] == "trend" for t in trades))
    return s


def passes(r):
    return r["trades"] >= 60 and r["net"] > 0 and (r["pf"] or 0) >= 1.3


def verdict(rep):
    rows = {r["key"]: r for r in rep["rows"]}
    a = rows["nab"]
    if a["trades"] < 30:
        return [f"Only {a['trades']} trades: too few to judge. Test more sessions."]
    rs = videotest.rs
    lines = [f"The setup: {a['trades']} trades, {a['win_rate']}% winners, net {rs(a['net'])} per futures lot after costs, "
             f"profit factor {a['pf']}, worst drop {rs(a['max_dd'])}, {a['losing_streak']} losers in a row at worst."]
    yrs = [y for y in rep["years"] if y["trades"] >= 20]
    steady = all(y["net"] > 0 for y in yrs)
    if passes(a) and steady:
        lines.append("It passes the bar set before testing (60+ trades, profit factor 1.3+ after costs, no losing year). "
                     "Next: four weeks on the paper account before any real money.")
    elif a["net"] > 0:
        lines.append("Profitable after costs but below the bar set before testing (profit factor 1.3, no losing year). "
                     "Paper only; don't trade it for real on this evidence.")
    else:
        lines.append("It lost money after costs on this data. Don't trade it for real; the paper account will show more.")
    tr = rep.get("trades") or []
    losers = [t for t in tr if t.get("net", 0) < 0 and t.get("best_r") is not None]
    if losers:
        up1 = sum(t["best_r"] >= 1 for t in losers)
        lines.append(f"Of the setup's {len(losers)} losing trades shown, {up1} ({round(100 * up1 / len(losers))}%) were at least "
                     f"1× their risk in profit first and gave it back. Compare the two lines below (fixed 2× target, stop to entry).")
    for k in ("every5", "first30", "sweep", "ob", "t2r", "be"):
        r = rows[k]
        better = r["net"] > a["net"] and (r["pf"] or 0) > (a["pf"] or 0)
        lines.append(f"{NAMES[k]}: {r['trades']} trades, net {rs(r['net'])}, profit factor {r['pf']}"
                     + (" — better than the setup on this data." if better else "."))
    return lines


# ── Live ──────────────────────────────────────────────────────────────────────────────────────
def group(rows, now_ts=None):
    """[(epoch, o, h, l, c)] -> {date: [(m, o, h, l, c)]}, only candles closed by now_ts."""
    days = {}
    for t, o, h, l, c in rows:
        if now_ts is not None and t + 300 > now_ts:
            continue
        dt = datetime.fromtimestamp(t, IST)
        m = dt.hour * 60 + dt.minute
        if OPEN <= m <= 15 * 60 + 25:
            days.setdefault(dt.date(), {})[m] = (m, o, h, l, c)
    return {d: [v[m] for m in sorted(v)] for d, v in sorted(days.items())}


def split(days, today):
    """(earlier full days, yesterday's close, today's candles)."""
    before = [days[d] for d in sorted(days) if d < today and len(days[d]) >= 40]
    return before, (before[-1][-1][4] if before else None), days.get(today, [])


def strike_for(x, step):
    return int(round(x / step) * step)


class Desk:
    """Today's setup trades for one index as options: which option was bought, the alerts already sent."""

    def __init__(self, name, store_dir, step):
        self.name, self.step, self.dir = name, step, store_dir
        self.lock = threading.Lock()
        self.day, self.legs, self.trades = None, {}, []

    def _file(self, day):
        return os.path.join(self.dir, f"day-{self.name}-{day.isoformat()}.json") if self.dir else None

    def _load(self, day):
        self.day, self.legs, self.trades = day, {}, []
        f = self._file(day)
        if f and os.path.exists(f):
            try:
                with open(f) as fh:
                    d = json.load(fh)
                self.legs, self.trades = d.get("legs", {}), d.get("trades", [])
            except (OSError, ValueError):
                pass

    def _save(self):
        f = self._file(self.day)
        if f:
            os.makedirs(self.dir, exist_ok=True)
            with open(f + ".tmp", "w") as fh:
                json.dump({"legs": self.legs, "trades": self.trades}, fh)
            os.replace(f + ".tmp", f)

    def on_candle(self, day, history, prev_close, bars, expiry, lot, quote, label, costs):
        """quote(expiry, strike, kind) -> option price or None; costs(entry, exit, lot) -> ₹.
        Returns (alerts, open trades for the paper marks)."""
        with self.lock:
            if self.day != day:
                self._load(day)
            idx = replay_day(bars, history, prev_close, SETUP_KEY)
            alerts, out = [], []
            for x in idx:
                key = x["in"]
                leg = self.legs.get(key)
                if leg is None:
                    if x["why"] != "open" or not expiry or bars[-1][0] - x["m_in"] > 10:
                        continue                              # finished or long gone before we saw it (a restart): not chased
                    kind = "CE" if x["side"] > 0 else "PE"
                    k = strike_for(x["entry"], self.step)
                    px = quote(expiry, k, kind)
                    if not px:
                        continue                              # no price this candle: tried again on the next one
                    risk = round(abs(x["entry"] - x["stop"]) * 0.5 * lot + costs(px, px, lot))
                    leg = self.legs[key] = {"strike": k, "kind": kind, "expiry": expiry, "px_in": round(px, 2),
                                            "risk_lot": risk, "sent": "entry"}
                    t = self._t(day, x, leg)
                    alerts.append(self._entry(t, x, leg, label))
                t = self._t(day, x, leg)
                if x["why"] == "open":
                    px = quote(leg["expiry"], leg["strike"], leg["kind"])
                    if px:
                        out.append(dict(t, open=True, px_out=round(px, 2)))
                elif leg.get("sent") != "exit":
                    px = quote(leg["expiry"], leg["strike"], leg["kind"])
                    if not px:
                        continue                              # no price this candle: sold on the next one
                    t.update(px_out=round(px, 2), out=x["out"], m_out=x["m_out"], why=x["why"], nifty_out=x["exit"],
                             net=round((px - leg["px_in"]) * lot - costs(leg["px_in"], px, lot)),
                             read=_reason(x, label))
                    leg["sent"] = "exit"
                    alerts.append(self._exit(t, leg, label))
            self.trades = [dict(x, leg=self.legs[x["in"]]) for x in idx if x["in"] in self.legs]
            self._save()
            return alerts, out

    def _t(self, day, x, leg):
        return {"date": day.isoformat(), "setup": SETUP_KEY, "in": x["in"], "m_in": x["m_in"],
                "leg": f"BUY {leg['strike']} {leg['kind']}", "px_in": leg["px_in"], "sl": round(x["stop"]),
                "target": None, "risk_lot": leg["risk_lot"], "nifty_in": x["entry"], "side": 1}

    @staticmethod
    def _entry(t, x, leg, label):
        up = x["side"] > 0
        exp = datetime.strptime(leg["expiry"], "%Y-%m-%d").strftime("%d %b")
        return {"kind": "entry", "trade": t,
                "title": f"{label} · {t['leg']} @ ₹{t['px_in']:.1f}",
                "body": f"Noise-area breakout: the {t['in']} close at {x['entry']:,.0f} is {'above' if up else 'below'} the day's "
                        f"noise boundary ({x['level']:,.0f}). Option expiry {exp}. Fixed stop: a 5-min close "
                        f"{'below' if up else 'above'} {t['sl']:,}. Target open: held while the trend lasts, out by 15:15. "
                        f"Risk about ₹{t['risk_lot']:,} a lot."}

    @staticmethod
    def _exit(t, leg, label):
        net = t["net"]
        return {"kind": "exit", "trade": t,
                "title": f"{label} · {t['leg']}: {WHY.get(t['why'], t['why'])}",
                "body": f"Out at ₹{t['px_out']:.1f} ({label} {t['nifty_out']:,.0f}) at {t['out']}. "
                        f"{'+' if net > 0 else '−'}₹{abs(net):,} a lot after costs (in {t['in']} at ₹{t['px_in']:.1f}). "
                        f"Why: {t['read']}."}

    def state(self, today):
        with self.lock:
            if self.day != today:
                self._load(today)
            return {"date": today.isoformat(), "trades": list(self.trades)}


def _reason(x, label):
    if x["why"] == "stop":
        return f"{label} closed past the fixed stop {x['stop']:,.0f}"
    if x["why"] == "trend":
        return "back inside the noise area or across the day's average"
    return "15:15, no position held overnight"
