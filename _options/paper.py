"""Paper trading: a pretend account that takes every live trade alert with fake money.

Entry alert -> buy that option at the alert's price; exit alert -> sell it at the exit price. Nothing goes to Dhan.
Risk rules (the owner's, the same in every book):
    capital  at most `deploy_pct` (50%) of equity is ever tied up in open positions (premium paid, or the full value
             of the shares: no leverage)
    day loss the day's loss limit is `day_loss_pct` (2%) of the equity at the start of the day. When the day's P&L
             (booked + open) reaches it, every open position is closed and nothing new is taken until tomorrow
    size     lots = the daily loss still available ÷ the trade's loss per lot at its stop (the available loss is the
             limit, less today's booked losses, less the stop-loss risk of trades already open), then capped by the
             capital rule and `max_lots`. A book made with slots=N (the stock books: 3) gives each trade at most 1/N of
             the daily loss and of the capital, so one trade can't use the whole day's allowance
    exits    the owner's rule for every trade: a fixed stop (never moved), no target and no reward:risk gate; the
             trade is read after entry (exitread.py) and closed when the chart or the option writers turn against it,
             else at its stop or the day's close. (`min_rr` is kept in old files, unused.)
Skipped trades are listed with the reason.
    costs    the backtest's: ₹20 an order + GST, 0.1% STT on the sell, exchange charges, stamp, 1 point of slippage,
             worked out on the whole quantity, so brokerage is charged once per order however many lots
    equity   cash + open positions at their latest option price (each 5-minute check)
Everything is kept in one JSON file, so the account survives restarts and updates.

The same class runs the stock books too:
    stock options   premium mode as above, any symbol (accept_all)
    option selling  margin mode, side -1: a sold option ties up its margin (trade's cap_lot) and is sized by the daily
                    loss at its stop and by a stress test (trade's lots_cap)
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

DEFAULTS = {"capital": 500000.0, "risk_pct": 1.0, "max_lots": 20, "indices": ["NIFTY", "BANKNIFTY"],
            "deploy_pct": 50.0, "day_loss_pct": 2.0, "min_rr": 0.0}
RULES = ("deploy_pct", "day_loss_pct", "min_rr")


def fees(px_in, px_out, qty):
    """₹ costs of one round trip of `qty` units (one buy order and one sell order)."""
    return bt.costs(px_in, px_out, qty)


def money(x):
    return f"{'+' if x >= 0 else '−'}₹{abs(x):,.0f}"


def action_text(last, prefix=""):
    """The plain line for a phone notification: 'BOUGHT 5 lots NIFTY 26000 CE @ ₹120.50'
    (prefix: the index name for index options; the leg already names the stock for stock options and shares)."""
    verb = {"buy": "BOUGHT", "sell": "SOLD", "short": "SOLD SHORT", "cover": "BOUGHT BACK"}[last["did"]]
    what = last["leg"].split(" ", 1)[1] if last["leg"].split(" ", 1)[0] in ("BUY", "SELL") else last["leg"]
    if prefix:
        what = f"{prefix} {what}"
    size = (f"{last['lots']} lot{'s' if last['lots'] > 1 else ''}" if last.get("lots") and last["qty"] != last["lots"]
            else f"{last['qty']:,} shares of")
    line = f"{verb} {size} {what} @ ₹{last['px']:,.2f}"
    return line + (f" · {money(last['pnl'])}" if "pnl" in last else "")


class Paper:
    def __init__(self, path, now=None, defaults=None, fee_fn=None, margin=False, leverage=1.0, accept_all=False,
                 unit="lot", slots=1):
        self.path = path
        self.slots = max(1, int(slots))                       # trades that can be open together: each gets 1/slots
        self.now = now or (lambda: datetime.now(ol.IST))
        self.lock = threading.Lock()
        self.defaults = dict(DEFAULTS, **(defaults or {}))
        self.fee_fn, self.margin, self.leverage, self.accept_all, self.unit = fee_fn or fees, margin, leverage, accept_all, unit
        self.last = None
        try:
            self.s = json.load(open(path))
        except (OSError, ValueError):
            self.s = None
        if not self.s:
            self.reset()
        elif any(k not in self.s for k in RULES):              # an account from before the risk rules: add them
            for k in RULES:
                self.s.setdefault(k, self.defaults[k])
            self._save()
        self.s["min_rr"] = 0.0                                 # open target everywhere: no reward:risk gate

    # ── account ──
    def reset(self, capital=None, risk_pct=None, max_lots=None, indices=None):
        """Start again with `capital`. risk_pct is kept for old callers; sizing now follows the daily loss rule."""
        old = getattr(self, "s", None) or {}
        cfg = {k: old.get(k, v) for k, v in self.defaults.items()}
        for k, v in (("capital", capital), ("max_lots", max_lots), ("indices", indices)):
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

    def settings(self, risk_pct=None, max_lots=None, indices=None, deploy_pct=None, day_loss_pct=None, min_rr=None):
        with self.lock:
            for k, v in (("deploy_pct", deploy_pct), ("day_loss_pct", day_loss_pct)):   # min_rr: no longer used
                if v is not None:
                    self.s[k] = float(v)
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

    def _today(self):
        return self.now().strftime("%Y-%m-%d")

    def _day(self):
        """Today's start equity and halt flag (made on the first use of a new day)."""
        d = self.s.get("day") or {}
        if d.get("date") != self._today():
            d = {"date": self._today(), "start": round(self.equity(), 2), "halted": False}
            self.s["day"] = d
        return d

    def _booked_today(self):
        t = self._today()
        return sum(c["pnl"] for c in self.s["closed"] if c.get("closed_on", c["date"]) == t)

    def _committed(self):
        return sum(p.get("risk_amt", 0) for p in self.s["open"].values())

    def _deployed(self):
        return sum(p["qty"] * p.get("cap_unit", p["px_in"]) for p in self.s["open"].values())

    def day_status(self):
        d = self._day()
        limit = d["start"] * self.s["day_loss_pct"] / 100
        booked = self._booked_today()
        open_pnl = sum(self._upnl(k, p) for k, p in self.s["open"].items())
        left = max(0.0, limit - max(0.0, -booked) - self._committed())
        cap = self.equity() * self.s["deploy_pct"] / 100
        return {"limit": round(limit), "booked": round(booked), "open_pnl": round(open_pnl), "day_pnl": round(booked + open_pnl),
                "committed": round(self._committed()), "left": round(left), "halted": d["halted"],
                "deployed": round(self._deployed()), "cap": round(cap)}

    def enforce_day_limit(self):
        """Close everything if today's P&L (booked + open) has reached the daily loss limit. Returns a line or None."""
        with self.lock:
            d = self._day()
            st = self.day_status()
            if d["halted"] or not self.s["open"] or st["day_pnl"] > -st["limit"]:
                return None
            n = len(self.s["open"])
            for k, p in list(self.s["open"].items()):
                self._sell(p["index"], {"px_out": self.s["marks"].get(k, p["px_in"]), "out": self.now().strftime("%H:%M"),
                                        "m_out": self.now().hour * 60 + self.now().minute - 5,
                                        "why": f"daily loss limit ({self.s['day_loss_pct']:g}%) hit"}, k)
            d["halted"] = True
            self._save()
            return (f"Daily loss limit hit: day P&L ₹{st['day_pnl']:,} against a limit of −₹{st['limit']:,}. "
                    f"Closed {n} position{'s' if n > 1 else ''}; no new trades today.")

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
            self.last = None                                  # what was actually done, for the short notification
            if alert["kind"] == "entry":
                return self._buy(name, t, k, lot)
            return self._sell(name, t, k)

    def _buy(self, name, t, k, lot):
        if (not self.accept_all and name not in self.s["indices"]) or k in self.s["open"]:
            return None
        one = "share" if self.unit == "share" else "lot"
        day = self._day()
        st = self.day_status()
        rr = t.get("rr")
        eq = self.equity()
        cap_room = eq * self.s["deploy_pct"] / 100 - self._deployed()
        if not self.margin:
            cap_room = min(cap_room, self.s["cash"])
        if self.slots > 1:                                    # a share of the day's risk and of the capital for each trade
            cap_room = min(cap_room, eq * self.s["deploy_pct"] / 100 / self.slots)
        risk_room = min(st["left"], st["limit"] / self.slots)
        by_risk = math.floor(risk_room / t["risk_lot"]) if t["risk_lot"] > 0 else 0
        per_lot = t.get("cap_lot") or t["px_in"] * lot           # a sold option ties up its margin, not its premium
        by_cap = math.floor(cap_room / per_lot) if per_lot > 0 and cap_room > 0 else 0
        lots = min(by_risk, by_cap, int(self.s["max_lots"]), int(t.get("lots_cap", 10 ** 6)))
        why = None
        if day["halted"]:
            why = "the daily loss limit was hit earlier today: no new trades until tomorrow"
        elif lots < 1 and t.get("lots_cap", 1) < 1:
            why = "one lot would lose more than the account's limit for a bad-day jump (stress test)"
        elif lots < 1:
            why = (f"no daily risk left (₹{st['left']:,} of the ₹{st['limit']:,} limit left; one {one} risks ₹{t['risk_lot']:,})"
                   if by_risk < 1 else f"the {self.s['deploy_pct']:g}% capital limit is used (₹{st['deployed']:,} of ₹{st['cap']:,} tied up)")
        if why:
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
                             "target": t["target"], "risk_lot": t["risk_lot"], "side": side,
                             "risk_amt": round(lots * t["risk_lot"], 2), "rr": rr}
        if t.get("cap_lot"):
            self.s["open"][k]["cap_unit"] = t["cap_lot"] / lot
        self.s["marks"][k] = t["px_in"]
        self.s["open"][k]["best"] = t["px_in"]                  # the best price seen while open (each 5-minute mark)
        self._save()
        self.last = {"did": "buy" if side > 0 else "short", "lots": lots, "qty": qty, "px": t["px_in"], "leg": t["leg"]}
        if self.unit == "share":
            return f"Paper account: {'bought' if side > 0 else 'sold short'} {qty:,} shares (₹{t['px_in'] * qty:,.0f})."
        if side < 0:
            return f"Paper account: sold {lots} lot{'s' if lots > 1 else ''} (₹{t['px_in'] * qty:,.0f} premium)."
        return f"Paper account: bought {lots} lot{'s' if lots > 1 else ''} (₹{t['px_in'] * qty:,.0f})."

    def _sell(self, name, t, k):
        p = self.s["open"].pop(k, None)
        self.s["marks"].pop(k, None)
        if not p:
            return None
        side = p.get("side", 1)
        gross = side * (t["px_out"] - p["px_in"]) * p["qty"]
        if "best" in p:                                       # the most it was up on the way (before costs)
            p["best"] = max(p["best"], t["px_out"]) if side > 0 else min(p["best"], t["px_out"])
            p["best_pnl"] = round(side * (p["best"] - p["px_in"]) * p["qty"])
        buy, sell = (p["px_in"], t["px_out"]) if side > 0 else (t["px_out"], p["px_in"])
        cost = self.fee_fn(buy, sell, p["qty"])
        if self.margin:
            self.s["cash"] += gross - cost
        else:
            self.s["cash"] += t["px_out"] * p["qty"] - cost
        pnl = round(gross - cost)
        self.s["closed"].insert(0, dict(p, px_out=t["px_out"], out=t["out"], m_out=t["m_out"],
                                        why=t["why"] + (f": {t['read']}" if t.get("read") else ""),
                                        gross=round(gross), costs=round(cost), pnl=pnl, closed_on=self._today()))
        del self.s["closed"][500:]
        self.s["curve"].append([self.now().strftime("%Y-%m-%d %H:%M"), round(self.equity(), 2)])
        del self.s["curve"][:-1000]
        self._save()
        self.last = {"did": "sell" if side > 0 else "cover", "lots": p["lots"], "qty": p["qty"], "px": t["px_out"],
                     "leg": p["leg"], "pnl": pnl}
        if self.unit == "share":
            return f"Paper account: closed {p['qty']:,} shares, {'+' if pnl >= 0 else '−'}₹{abs(pnl):,}."
        return (f"Paper account: {'sold' if side > 0 else 'bought back'} {p['lots']} lot{'s' if p['lots'] > 1 else ''}, "
                f"{'+' if pnl >= 0 else '−'}₹{abs(pnl):,}.")

    def mark(self, name, trades):
        """Latest option prices of open positions (an open live trade's px_out is its price now)."""
        with self.lock:
            changed = False
            for t in trades:
                k = self.key(name, t)
                if t.get("open") and k in self.s["open"]:
                    self.s["marks"][k] = t["px_out"]
                    p = self.s["open"][k]
                    if "best" in p:
                        p["best"] = max(p["best"], t["px_out"]) if p.get("side", 1) > 0 else min(p["best"], t["px_out"])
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
            today_pnl = sum(c["pnl"] for c in closed if c.get("closed_on", c["date"]) == today) + sum(
                self._upnl(k, p) for k, p in s["open"].items())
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
                    "deposits": s.get("deposits", []), "today": today, "day": self.day_status(),
                    "deploy_pct": s["deploy_pct"], "day_loss_pct": s["day_loss_pct"], "min_rr": s["min_rr"]}
