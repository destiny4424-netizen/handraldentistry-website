"""Liquidity sweep + order flow: a trade alert with entry, stop-loss and target on the index futures.

The idea (from the order-flow / "smart money" playbooks): stops pile up just past obvious levels: yesterday's
high and low, the opening range (9:15 to 9:30) and the day's swing highs and lows. Price is often pushed through such
a level to set those stops off, and when nobody follows through it snaps back. The footprint shows who was behind
the snap-back.

Long (the short is the mirror image), on a closed 5-minute candle of the near-month future, 9:30 to 14:30:
    sweep     the candle's low trades at least PIERCE points below a level nobody has broken today, and the candle
              closes back above it, in the top half of its range
    flow      buyers won the candle: delta > 0, and either delta is at least 10% of the candle's volume or there is
              a buy imbalance (▲) in the lower half of the candle (sellers absorbed at the low)
    entry     the candle's close
    stop      BUFFER points under the sweep's low (never closer than MIN_RISK, and no trade if wider than MAX_RISK)
    target    entry + 2 × the risk (2R)
    exit      the first 1-minute candle that touches the stop or the target (both in one minute: counted as the stop),
              else 15:15. At most 2 trades a day for each index, one at a time.

Prices here are the FUTURES' (what the order-flow tab shows), not the index's. The option bought on paper is the
at-the-money call (long) or put (short) of the index, and its own stop and target are estimated with a delta of 0.5.

UNTESTED: Dhan keeps no history of the order flow, so this can't be backtested. Its record is the paper account.
"""
import json
import os
import threading
from datetime import datetime
from pathlib import Path

SETUP_KEY = "osw"
START, LAST, SQUARE_OFF = 9 * 60 + 30, 14 * 60 + 25, 15 * 60 + 15   # 5-min candles starting 9:30 .. 14:25 (close 14:30)
OR_END = 9 * 60 + 30                    # the opening range: candles before 9:30
RR = 2.0                                # target = 2R
MAX_TRADES = 2
DELTA_SHARE = 0.10
DELTA_OPT = 0.5                         # an at-the-money option moves about half as much as the future
SPEC = {"NIFTY": {"pierce": 3, "buffer": 5, "min_risk": 10, "max_risk": 50},
        "BANKNIFTY": {"pierce": 8, "buffer": 12, "min_risk": 25, "max_risk": 120}}
NAMES = {"pdh": "yesterday's high", "pdl": "yesterday's low", "orh": "the opening-range high",
         "orl": "the opening-range low", "sh": "a swing high", "sl": "a swing low"}
WHY = {"stop": "stopped out", "target": "target hit", "15:15": "closed at 15:15"}


def hhmm(m):
    return f"{m // 60:02d}:{m % 60:02d}"


def prev_levels(folder, name, day):
    """Yesterday's futures high and low from the order-flow files the server keeps (ten days), or None."""
    folder = Path(folder) if folder else None
    if not folder or not folder.exists():
        return None
    pre = f"{name}-"
    for f in sorted(folder.glob(pre + "*.json"), reverse=True):
        if f.stem[len(pre):] >= str(day):
            continue
        try:
            bars = json.loads(f.read_text()).get("bars") or {}
        except (OSError, ValueError):
            continue
        if bars:
            return {"high": max(b["h"] for b in bars.values()), "low": min(b["l"] for b in bars.values())}
    return None


def _flow_ok(c, side):
    """The footprint agrees: buyers (side 1) or sellers (side −1) won the sweep candle."""
    vol, d = c.get("vol") or 0, c.get("delta") or 0
    if vol <= 0 or side * d <= 0:
        return False
    if abs(d) >= DELTA_SHARE * vol:
        return True
    mid = (c["h"] + c["l"]) / 2
    rows = c.get("rows") or []
    if side > 0:
        return any(r.get("bi") and r["p"] <= mid for r in rows)
    return any(r.get("si") and r["p"] >= mid for r in rows)


def _swing(c5, j):
    """Candle j is a swing high (1) / low (−1) / both / neither: beyond the two candles each side."""
    if j < 2 or j + 2 >= len(c5):
        return False, False
    near = c5[j - 2:j] + c5[j + 1:j + 3]
    return all(c5[j]["h"] > x["h"] for x in near), all(c5[j]["l"] < x["l"] for x in near)


def scan(c5, c1, prev, spec):
    """c5: today's closed 5-minute flow candles (orderflow candle dicts), c1: the 1-minute ones; prev: yesterday's
    {"high", "low"} or None. Returns the day's sweep trades, oldest first:
    {in, m_in, side, entry, stop, target, risk, level, kind, delta, vol, why (open/stop/target/15:15), out, m_out, exit}."""
    levels = []                                       # [kind, price, side it's swept from, active from index i]
    if prev:
        levels += [["pdh", prev["high"], -1, 0], ["pdl", prev["low"], 1, 0]]
    orc = [c for c in c5 if c["t"] < OR_END]
    trades, busy_until = [], None
    for i, c in enumerate(c5):
        if c["t"] == OR_END and orc:                   # the opening range is known once 9:30 starts
            levels += [["orh", max(x["h"] for x in orc), -1, i], ["orl", min(x["l"] for x in orc), 1, i]]
        if i >= 4:                                     # a swing two candles back is confirmed now
            hi, lo = _swing(c5, i - 2)
            if hi:
                levels.append(["sh", c5[i - 2]["h"], -1, i])
            if lo:
                levels.append(["sl", c5[i - 2]["l"], 1, i])
        free = busy_until is None or busy_until <= c["t"]       # the last trade was out before this candle began
        can = START <= c["t"] <= LAST and len(trades) < MAX_TRADES and free
        hit = None
        for lv in levels:
            kind, px, side, frm = lv
            if frm > i:
                continue
            took = c["l"] <= px - spec["pierce"] if side > 0 else c["h"] >= px + spec["pierce"]
            if not took:
                continue
            back = c["c"] > px if side > 0 else c["c"] < px
            rng = c["h"] - c["l"]
            top = rng > 0 and ((c["c"] - c["l"]) if side > 0 else (c["h"] - c["c"])) >= rng / 2
            if can and hit is None and back and top and _flow_ok(c, side):
                hit = lv
        swept = [lv for lv in levels if (c["l"] < lv[1] if lv[2] > 0 else c["h"] > lv[1]) and lv[3] <= i]
        levels = [lv for lv in levels if lv not in swept]  # a level counts once: broken is gone
        if not hit:
            continue
        kind, px, side, _ = hit
        entry = c["c"]
        stop = (c["l"] - spec["buffer"]) if side > 0 else (c["h"] + spec["buffer"])
        risk = abs(entry - stop)
        if risk > spec["max_risk"]:
            continue
        if risk < spec["min_risk"]:
            risk = spec["min_risk"]
            stop = entry - side * risk
        t = {"in": hhmm(c["t"] + 5), "m_in": c["t"] + 5, "side": side, "entry": round(entry, 2), "stop": round(stop, 2),
             "target": round(entry + side * RR * risk, 2), "risk": round(risk, 2), "level": round(px, 2), "kind": kind,
             "delta": c["delta"], "vol": c["vol"], "why": "open", "out": None, "m_out": None, "exit": None}
        _manage(t, c1)
        trades.append(t)
        busy_until = t["m_out"] if t["m_out"] is not None else 10 ** 6
    return trades


def _manage(t, c1):
    """Walk the 1-minute candles after the entry: stop, target or 15:15."""
    side = t["side"]
    for c in c1:
        if c["t"] < t["m_in"]:
            continue
        if c["t"] >= SQUARE_OFF:
            t.update(why="15:15", m_out=SQUARE_OFF, out=hhmm(SQUARE_OFF), exit=c["o"])
            return
        stop = c["l"] <= t["stop"] if side > 0 else c["h"] >= t["stop"]
        tgt = c["h"] >= t["target"] if side > 0 else c["l"] <= t["target"]
        if stop or tgt:
            why = "stop" if stop else "target"
            t.update(why=why, m_out=c["t"] + 1, out=hhmm(c["t"] + 1), exit=t[why])
            return


def option_levels(px, t):
    """The option's rough stop and target from the future's (an at-the-money option: about half the move)."""
    return max(0.05, round(px - DELTA_OPT * t["risk"], 1)), round(px + DELTA_OPT * RR * t["risk"], 1)


def strike_for(spot, step):
    return int(round(spot / step) * step)


class Desk:
    """Today's sweep trades for one index as options bought: the strike chosen, the alerts already sent."""

    def __init__(self, name, store_dir, step):
        self.name, self.step, self.dir = name, step, store_dir
        self.lock = threading.Lock()
        self.day, self.legs, self.trades = None, {}, []

    def _file(self, day):
        return os.path.join(self.dir, f"sweep-{self.name}-{day.isoformat()}.json") if self.dir else None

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

    def on_candle(self, day, trades, now, spot, expiry, lot, quote, label, costs):
        """trades: scan()'s for today; now: the minute the latest 5-min candle closed; spot: the index now;
        quote(expiry, strike, kind) -> option price or None; costs(entry, exit, lot) -> ₹.
        Returns (alerts, open trades for the paper marks)."""
        with self.lock:
            if self.day != day:
                self._load(day)
            alerts, out = [], []
            for x in trades:
                key = x["in"]
                leg = self.legs.get(key)
                if leg is None:
                    if x["why"] != "open" or not expiry or not spot or now - x["m_in"] > 10:
                        continue                          # over, or long gone before we saw it (a restart): not chased
                    kind = "CE" if x["side"] > 0 else "PE"
                    k = strike_for(spot, self.step)
                    px = quote(expiry, k, kind)
                    if not px:
                        continue                          # no price this candle: tried again on the next one
                    sl, tg = option_levels(px, x)
                    risk = round(DELTA_OPT * x["risk"] * lot + costs(px, px, lot))
                    leg = self.legs[key] = {"strike": k, "kind": kind, "expiry": expiry, "px_in": round(px, 2),
                                            "opt_sl": sl, "opt_target": tg, "risk_lot": risk, "sent": "entry"}
                    alerts.append(self._entry(self._t(day, x, leg), x, leg, label))
                t = self._t(day, x, leg)
                if x["why"] == "open":
                    px = quote(leg["expiry"], leg["strike"], leg["kind"])
                    if px:
                        out.append(dict(t, open=True, px_out=round(px, 2)))
                elif leg.get("sent") != "exit":
                    px = quote(leg["expiry"], leg["strike"], leg["kind"])
                    if not px:
                        continue                          # no price this candle: sold on the next one
                    t.update(px_out=round(px, 2), out=x["out"], m_out=x["m_out"], why=x["why"], fut_out=x["exit"],
                             net=round((px - leg["px_in"]) * lot - costs(leg["px_in"], px, lot)), read=_reason(x))
                    leg["sent"] = "exit"
                    alerts.append(self._exit(t, leg, label))
            self.trades = [dict(x, leg=self.legs[x["in"]]) for x in trades if x["in"] in self.legs]
            self._save()
            return alerts, out

    def _t(self, day, x, leg):
        return {"date": day.isoformat(), "setup": SETUP_KEY, "in": x["in"], "m_in": x["m_in"],
                "leg": f"BUY {leg['strike']} {leg['kind']}", "px_in": leg["px_in"], "sl": round(x["stop"]),
                "target": round(x["target"]), "risk_lot": leg["risk_lot"], "fut_in": x["entry"], "side": 1}

    @staticmethod
    def _entry(t, x, leg, label):
        up = x["side"] > 0
        exp = datetime.strptime(leg["expiry"], "%Y-%m-%d").strftime("%d %b")
        fut = f"{label} fut"
        push = (f"{'LONG' if up else 'SHORT'} {fut} {x['entry']:,.0f} · SL {x['stop']:,.0f} · Target {x['target']:,.0f} (2R). "
                f"Option ₹{leg['px_in']:.1f} · SL ~₹{leg['opt_sl']:.1f} · Target ~₹{leg['opt_target']:.1f}")
        return {"kind": "entry", "trade": t, "push": push,
                "title": f"{label} · Liquidity sweep {'long' if up else 'short'} · {t['leg']} @ ₹{t['px_in']:.1f}",
                "body": f"The {hhmm(x['m_in'] - 5)} candle ran {'under' if up else 'over'} {NAMES[x['kind']]} "
                        f"({x['level']:,.0f}) and closed back {'above' if up else 'below'} it at {x['entry']:,.0f}, with "
                        f"{'buyers' if up else 'sellers'} in control (delta {x['delta']:+,} lots of {x['vol']:,}). "
                        f"Futures: entry {x['entry']:,.0f}, stop-loss {x['stop']:,.0f}, target {x['target']:,.0f} "
                        f"({x['risk']:,.0f} points risked for {RR * x['risk']:,.0f}). Option ({exp} expiry): entry "
                        f"₹{leg['px_in']:.1f}, stop about ₹{leg['opt_sl']:.1f}, target about ₹{leg['opt_target']:.1f}. "
                        f"Out by 15:15 if neither is hit. Risk about ₹{t['risk_lot']:,} a lot. Untested setup: order flow "
                        f"has no history to backtest."}

    @staticmethod
    def _exit(t, leg, label):
        net = t["net"]
        return {"kind": "exit", "trade": t,
                "title": f"{label} · Liquidity sweep {t['leg']}: {WHY.get(t['why'], t['why'])}",
                "body": f"Out at ₹{t['px_out']:.1f} ({label} fut {t['fut_out']:,.0f}) at {t['out']}. "
                        f"{'+' if net > 0 else '−'}₹{abs(net):,} a lot after costs (in {t['in']} at ₹{t['px_in']:.1f}). "
                        f"Why: {t['read']}."}

    def state(self, today):
        with self.lock:
            if self.day != today:
                self._load(today)
            return {"date": today.isoformat(), "trades": list(self.trades)}


def _reason(x):
    if x["why"] == "stop":
        return f"the future touched the stop-loss {x['stop']:,.0f}"
    if x["why"] == "target":
        return f"the future reached the 2R target {x['target']:,.0f}"
    return "15:15, no position held overnight"
