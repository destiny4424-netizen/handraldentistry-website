"""Paper trading: a pretend account that takes every live trade alert with fake money.

Entry alert -> buy that option at the alert's price; exit alert -> sell it at the exit price. Nothing goes to Dhan.
    size     lots = (equity × risk %) ÷ (planned risk per lot), at most what the cash pays for and `max_lots`;
             a trade whose one lot risks more than the budget is skipped (and listed as skipped)
    costs    the backtest's: ₹20 an order + GST, 0.1% STT on the sell, exchange charges, stamp, 1 point of slippage,
             worked out on the whole quantity, so brokerage is charged once per order however many lots
    equity   cash + open positions at their latest option price (each 5-minute check)
Everything is kept in one JSON file, so the account survives restarts and updates.

The same class runs the stock books too:
    stock options   premium mode as above, any symbol (accept_all)
    shares (MIS)    margin mode: nothing is paid at entry, P&L is settled at exit, shorts allowed (side -1), and the
                    position's value may be up to `leverage` × equity; intraday equity costs (stocks.equity_costs)
deposit() adds money without clearing the history.
"""
import json
import math
import os
import threading
from datetime import date, datetime

import optionbacktest as bt
import optionlab as ol

DEFAULTS = {"capital": 500000.0, "risk_pct": 1.0, "max_lots": 20, "indices": ["NIFTY", "BANKNIFTY"]}


def fees(px_in, px_out, qty):
    """₹ costs of one round trip of `qty` units (one buy order and one sell order)."""
    return bt.costs(px_in, px_out, qty)


class Paper:
    def __init__(self, path, now=None, defaults=None, fee_fn=None, margin=False, leverage=1.0, accept_all=False,
                 unit="lot"):
        self.path = path
        self.now = now or (lambda: datetime.now(ol.IST))
        self.lock = threading.Lock()
        self.defaults = dict(DEFAULTS, **(defaults or {}))
        self.fee_fn, self.margin, self.leverage, self.accept_all, self.unit = fee_fn or fees, margin, leverage, accept_all, unit
        try:
            self.s = json.load(open(path))
        except (OSError, ValueError):
            self.s = None
        if not self.s:
            self.reset()

    # ── account ──
    def reset(self, capital=None, risk_pct=None, max_lots=None, indices=None):
        old = getattr(self, "s", None) or {}
        cfg = {k: old.get(k, v) for k, v in self.defaults.items()}
        for k, v in (("capital", capital), ("risk_pct", risk_pct), ("max_lots", max_lots), ("indices", indices)):
            if v is not None:
                cfg[k] = v
        self.s = dict(cfg, cash=float(cfg["capital"]), started=self.now().strftime("%d %b %Y %H:%M"),
                      open={}, closed=[], skipped=[], curve=[[self.now().strftime("%Y-%m-%d %H:%M"), float(cfg["capital"])]],
                      marks={}, deposits=[])
        self._save()

    def deposit(self, amount, note="Added"):
        """Add pretend money: cash and the starting capital both go up, so returns stay honest."""
        with self.lock:
            amount = float(amount)
            self.s["cash"] += amount
            self.s["capital"] += amount
            self.s.setdefault("deposits", []).append({"at": self.now().strftime("%d %b %Y %H:%M"), "amount": amount, "note": note})
            self.s["curve"].append([self.now().strftime("%Y-%m-%d %H:%M"), round(self.equity(), 2)])
            self._save()

    def settings(self, risk_pct=None, max_lots=None, indices=None):
        with self.lock:
            if risk_pct is not None:
                self.s["risk_pct"] = float(risk_pct)
            if max_lots is not None:
                self.s["max_lots"] = int(max_lots)
            if indices is not None:
                self.s["indices"] = list(indices)
            self._save()

    def _save(self):
        tmp = self.path + ".tmp"
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        with open(tmp, "w") as f:
            json.dump(self.s, f)
        os.replace(tmp, self.path)

    def _upnl(self, k, p):
        return p.get("side", 1) * (self.s["marks"].get(k, p["px_in"]) - p["px_in"]) * p["qty"]

    def _open_value(self):
        if self.margin:                                       # nothing was paid: only the open profit or loss counts
            return sum(self._upnl(k, p) for k, p in self.s["open"].items())
        return sum(p["qty"] * self.s["marks"].get(k, p["px_in"]) for k, p in self.s["open"].items())

    def equity(self):
        return self.s["cash"] + self._open_value()

    # ── trades ──
    @staticmethod
    def key(name, t):
        return f"{name}|{t['date']}|{t['setup']}|{t['in']}"

    def on_alert(self, name, alert, lot):
        """Act on one live alert. Returns a short line for the notification, or None."""
        t, k = alert["trade"], self.key(name, alert["trade"])
        with self.lock:
            if alert["kind"] == "entry":
                return self._buy(name, t, k, lot)
            return self._sell(name, t, k)

    def _buy(self, name, t, k, lot):
        if (not self.accept_all and name not in self.s["indices"]) or k in self.s["open"]:
            return None
        eq = self.equity()
        budget = eq * self.s["risk_pct"] / 100
        by_risk = math.floor(budget / t["risk_lot"]) if t["risk_lot"] > 0 else 0
        room = eq * self.leverage - sum(p["qty"] * p["px_in"] for p in self.s["open"].values()) if self.margin else self.s["cash"]
        by_cash = math.floor(room / (t["px_in"] * lot)) if t["px_in"] > 0 else 0
        lots = min(by_risk, by_cash, int(self.s["max_lots"]))
        if lots < 1:
            one = "share" if self.unit == "share" else "lot"
            why = (f"one {one} risks ₹{t['risk_lot']:,}, more than {self.s['risk_pct']}% of equity (₹{budget:,.0f})"
                   if by_risk < 1 else f"not enough {'margin' if self.margin else 'cash'} for one {one}")
            self.s["skipped"].insert(0, {"date": t["date"], "index": name, "leg": t["leg"], "setup": t["setup"],
                                         "at": self.now().strftime("%H:%M"), "why": why})
            del self.s["skipped"][30:]
            self._save()
            return f"Paper account skipped it: {why}."
        qty = lots * lot
        side = t.get("side", 1)
        if not self.margin:
            self.s["cash"] -= t["px_in"] * qty
        self.s["open"][k] = {"index": name, "date": t["date"], "setup": t["setup"], "leg": t["leg"], "lots": lots, "lot": lot,
                             "qty": qty, "px_in": t["px_in"], "in": t["in"], "m_in": t["m_in"], "sl": t["sl"],
                             "target": t["target"], "risk_lot": t["risk_lot"], "side": side}
        self.s["marks"][k] = t["px_in"]
        self._save()
        if self.unit == "share":
            return f"Paper account: {'bought' if side > 0 else 'sold short'} {qty:,} shares (₹{t['px_in'] * qty:,.0f})."
        return f"Paper account: bought {lots} lot{'s' if lots > 1 else ''} (₹{t['px_in'] * qty:,.0f})."

    def _sell(self, name, t, k):
        p = self.s["open"].pop(k, None)
        self.s["marks"].pop(k, None)
        if not p:
            return None
        side = p.get("side", 1)
        gross = side * (t["px_out"] - p["px_in"]) * p["qty"]
        buy, sell = (p["px_in"], t["px_out"]) if side > 0 else (t["px_out"], p["px_in"])
        cost = self.fee_fn(buy, sell, p["qty"])
        if self.margin:
            self.s["cash"] += gross - cost
        else:
            self.s["cash"] += t["px_out"] * p["qty"] - cost
        pnl = round(gross - cost)
        self.s["closed"].insert(0, dict(p, px_out=t["px_out"], out=t["out"], m_out=t["m_out"], why=t["why"],
                                        gross=round(gross), costs=round(cost), pnl=pnl))
        del self.s["closed"][500:]
        self.s["curve"].append([self.now().strftime("%Y-%m-%d %H:%M"), round(self.equity(), 2)])
        del self.s["curve"][:-1000]
        self._save()
        if self.unit == "share":
            return f"Paper account: closed {p['qty']:,} shares, {'+' if pnl >= 0 else '−'}₹{abs(pnl):,}."
        return f"Paper account: sold {p['lots']} lot{'s' if p['lots'] > 1 else ''}, {'+' if pnl >= 0 else '−'}₹{abs(pnl):,}."

    def mark(self, name, trades):
        """Latest option prices of open positions (an open live trade's px_out is its price now)."""
        with self.lock:
            changed = False
            for t in trades:
                k = self.key(name, t)
                if t.get("open") and k in self.s["open"]:
                    self.s["marks"][k] = t["px_out"]
                    changed = True
            if changed:
                self._save()

    def close_stale(self, today):
        """A position from an earlier day that never got its exit (server down at 15:15): close it at its last mark."""
        with self.lock:
            for k, p in list(self.s["open"].items()):
                overnight = p["setup"] in ("btst", "stbt")         # held overnight on purpose; its exit comes next morning
                if overnight and (date.fromisoformat(today) - date.fromisoformat(p["date"])).days <= 4:
                    continue
                if p["date"] < today:
                    px = self.s["marks"].get(k, p["px_in"])
                    self._sell(p["index"], {"px_out": px, "out": "15:15", "m_out": 15 * 60 + 15,
                                            "why": "closed next day (no exit seen)"}, k)

    # ── report ──
    def report(self):
        with self.lock:
            s = self.s
            eq = self.equity()
            today = self.now().strftime("%Y-%m-%d")
            closed = s["closed"]
            wins = [c for c in closed if c["pnl"] > 0]
            today_pnl = sum(c["pnl"] for c in closed if c["date"] == today) + sum(
                self._upnl(k, p) for k, p in s["open"].items() if p["date"] == today)
            opens = [dict(p, key=k, now=s["marks"].get(k, p["px_in"]), upnl=round(self._upnl(k, p))) for k, p in s["open"].items()]
            by = {}
            for c in closed:
                b = by.setdefault(c["index"], {"trades": 0, "pnl": 0})
                b["trades"] += 1
                b["pnl"] += c["pnl"]
            return {"capital": s["capital"], "cash": round(s["cash"], 2), "equity": round(eq, 2),
                    "pnl": round(eq - s["capital"]), "ret_pct": round((eq / s["capital"] - 1) * 100, 2),
                    "today_pnl": round(today_pnl), "risk_pct": s["risk_pct"], "max_lots": s["max_lots"],
                    "indices": s["indices"], "started": s["started"], "open": opens, "closed": closed[:200],
                    "skipped": s["skipped"][:15], "trades": len(closed), "wins": len(wins),
                    "win_rate": round(len(wins) / len(closed) * 100, 1) if closed else None,
                    "costs": round(sum(c["costs"] for c in closed)), "by_index": by, "curve": s["curve"][-400:],
                    "deposits": s.get("deposits", []), "today": today}
