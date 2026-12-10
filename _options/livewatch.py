"""Live trade alerts: the backtest's own rules, run on today's bars as they close.

Every 5 minutes in market hours the server snapshots each index's option chain just after a 5-minute candle
closes. The snapshots make today's bars (minute of the candle, index price, a small chain of the strikes around
the money), exactly the shape the backtest replays. Running optionbacktest.replay_buys on the bars so far gives
today's trades: a trade whose exit is "day end" is still open; any other exit (stop, a reading, 15:15) is finished.
The owner's rule applies (open_target, reading): the stop stays where it was set, there is no target, and each candle
after entry is read (exitread.py): the trade exits as soon as the chart or the option writers turn against it.
Comparing with what was already announced gives the alerts:
    entry  a setup fired: which option to buy, at what price, and the fixed stop
    exit   it finished: why, at what price, the result per lot after costs
Live alerts and the Backtest tab use the same code, so the backtest describes what the alerts do.
Bars and announced alerts are saved per day, so a restart neither forgets the morning's walls nor repeats an alert.
"""
import json
import os
import threading
from datetime import date, datetime

import optionbacktest as bt
import exitread
import optionlab as ol

KEEP_STRIKES = 14                    # strikes kept each side of the money (the backtest data has 10)


def slim_chain(chain, spot, step):
    """Dhan's chain data -> {strike: {"CE": {c, oi, iv}, "PE": {...}}} for strikes near the money."""
    out = {}
    for k, row in ((chain or {}).get("oc") or {}).items():
        try:
            kf = float(k)
        except ValueError:
            continue
        if abs(kf - spot) > KEEP_STRIKES * step:
            continue
        side = {}
        for kind in ("ce", "pe"):
            o = (row or {}).get(kind) or {}
            c = o.get("last_price")
            if c:
                side[kind.upper()] = {"c": float(c), "oi": float(o.get("oi") or 0),
                                      "iv": float(o.get("implied_volatility") or 0) or None}
        if side:
            out[kf] = side
    return out


def hhmm(m):
    return f"{m // 60:02d}:{m % 60:02d}"


class Watcher:
    """Today's bars and announced trades for one index."""

    def __init__(self, name, store_dir=None, step=ol.STEP, blocked=None):
        """blocked(day) -> [(first, last)] candle minutes with no new entry (scheduled announcements)."""
        self.name, self.step, self.dir, self.blocked = name, step, store_dir, blocked
        self.lock = threading.Lock()
        self.day, self.bars, self.sent, self.trades, self.expiry = None, [], {}, [], None

    def _file(self, day):
        return os.path.join(self.dir, f"live-{self.name}-{day.isoformat()}.json") if self.dir else None

    def _load(self, day):
        self.day, self.bars, self.sent, self.trades, self.expiry = day, [], {}, [], None
        f = self._file(day)
        if f and os.path.exists(f):
            try:
                d = json.load(open(f))
                self.bars = [(m, s, {float(k): v for k, v in ch.items()}) for m, s, ch in d["bars"]]
                self.sent, self.trades, self.expiry = d.get("sent", {}), d.get("trades", []), d.get("expiry")
            except (OSError, ValueError, KeyError):
                pass

    def _save(self):
        f = self._file(self.day)
        if not f:
            return
        os.makedirs(self.dir, exist_ok=True)
        tmp = f + ".tmp"
        with open(tmp, "w") as fh:
            json.dump({"bars": [(m, s, {str(k): v for k, v in ch.items()}) for m, s, ch in self.bars],
                       "sent": self.sent, "trades": self.trades, "expiry": self.expiry}, fh)
        os.replace(tmp, f)

    def on_bar(self, day, minute, spot, chain, expiry, lot):
        """Add the bar of the candle that started at `minute` (closed 5 minutes later). Returns new alerts:
        [{"kind": "entry"/"exit", "title", "body", "trade"}]."""
        with self.lock:
            if self.day != day:
                self._load(day)
            if self.bars and minute <= self.bars[-1][0]:
                return []                                     # already have this candle
            self.expiry = self.expiry or expiry               # one expiry for the whole day, like the backtest
            self.bars.append((minute, round(float(spot), 2), chain))
            exp = date.fromisoformat(self.expiry)
            trades, _ = bt.replay_buys(day, self.bars, exp, lot, step=self.step, open_target=True, reading=True, calm=True, trend=True,
                                       blocked=self.blocked(day) if self.blocked else ())
            alerts = []
            for t in trades:
                key = f"{t['setup']}@{t['in']}"
                open_now = t["why"] == "day end"
                if key not in self.sent:
                    alerts.append(self._entry(t))
                    self.sent[key] = "entry"
                if not open_now and self.sent.get(key) != "exit":
                    alerts.append(self._exit(t))
                    self.sent[key] = "exit"
                t["open"] = open_now
            self.trades = trades
            self._save()
            return alerts

    def _label(self):
        return ol.display(self.name)

    def _entry(self, t):
        up = t["leg"].endswith("CE")
        name = ol.SETUP_NAMES[t["setup"]]
        return {"kind": "entry", "trade": t,
                "title": f"{self._label()} · {t['leg']} @ ₹{t['px_in']:.1f}",
                "body": f"{name}, {hhmm(t['m_in'] + 5)} close at {t['nifty_in']:,.0f}. "
                        f"Stop: a 5-min close {'below' if up else 'above'} {t['sl']:,} (fixed). Target open: held to the stop or 15:15. "
                        f"Risk about ₹{t['risk_lot']:,} a lot."}

    def _exit(self, t):
        word = dict({"stop": "stopped out", "target": "target hit", "time stop": "time stop", "15:15": "closed at 15:15",
                     "expiry time stop": "no move on expiry day"},
                    **{k: v.lower() for k, v in exitread.WORDS.items()})
        net = t["net"]
        return {"kind": "exit", "trade": t,
                "title": f"{self._label()} · {t['leg']}: {word.get(t['why'], t['why'])}",
                "body": f"Out at ₹{t['px_out']:.1f} ({self._label()} {t['nifty_out']:,.0f}) at {hhmm(t['m_out'] + 5)}. "
                        f"{'+' if net > 0 else '−'}₹{abs(net):,} a lot after costs "
                        f"(in {hhmm(t['m_in'] + 5)} at ₹{t['px_in']:.1f})." + (f" Why: {t['read']}." if t.get("read") else "")}

    def state(self, today=None):
        with self.lock:
            today = today or datetime.now(ol.IST).date()
            if self.day != today:
                self._load(today)
            return {"date": today.isoformat(), "bars": len(self.bars), "expiry": self.expiry,
                    "last": hhmm(self.bars[-1][0] + 5) if self.bars else None,
                    "spot": self.bars[-1][1] if self.bars else None, "trades": self.trades, "walls": self._walls()}

    def _walls(self):
        """Today's intraday walls (read from the 9:25 candle, like the backtest), once that candle is in."""
        at = next((b for b in self.bars if b[0] >= bt.LEVELS_AT), None)
        if not at or not self.expiry:
            return None
        lv = bt.levels(at[1], at[2], bt.t_years(self.day, at[0], date.fromisoformat(self.expiry)), self.step)
        return {"put": lv["dpw"], "call": lv["dcw"], "move": round(lv["day"])} if lv else None
