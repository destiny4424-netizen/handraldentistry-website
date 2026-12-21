"""What to tell the phone, checked every 30 seconds.

  orders    an order filled, or was rejected (with Dhan's reason); a stop-loss filling shows up here too
  pnl       today's P&L crosses another loss step (every ₹5,000 by default), and the daily loss limit
  bot       the auto-trader buys, sells, stops itself or has a problem
  rules     an order waiting for confirmation is sent, expires or is dropped
  routine   9:00 AM the day's plan, 3:45 PM the journal (if not written yet), on weekdays
  klb, retest, sector   from the 15-minute scan of every F&O stock (movers.py)
  price     a price alert set on a chart is reached (pricealert.py)
  updates   every 5 minutes (setting) while a trade is open: buy price, price now, P&L; buzzes differently
  meridian  a new Meridian intraday pick, and when its entry triggers (Dhan desk with the scanner only)
  login     the Dhan token stopped working, or the automatic login (PIN + TOTP) failed

Everything sent is also kept in a list shown in the app (Account → Notifications).
"""
import json
from urllib.parse import quote
from datetime import timedelta
import os
import threading
import traceback

KINDS = {"orders": "Orders filled or rejected", "pnl": "Loss steps and the daily loss limit",
         "bot": "Auto-trader trades and problems", "rules": "Orders waiting for confirmation",
         "routine": "9 AM plan and 3:45 PM journal reminders", "klb": "HTF-KLB signals (15m, all F&O stocks)",
         "retest": "Breakouts / golden crosses confirmed by a retest (15m), and stocks in the news after their retest holds",
         "sector": "Sector surges: a whole group (e.g. defence) moving together on heavy volume",
         "index": "NIFTY / BANK NIFTY setups confirmed with good or ok odds",
         "klbday": "HTF-KLB Day: NIFTY 0.5%+ at 9:25, the strongest sector's top gainers (losers), a 5-min candle clear of the "
                   "green (red) line: entry, SL, 1:2 target, and when 1:1 is reached (stop to cost)",
         "opening": "2-day-high opening breakouts at 9:25 (the 9:15 and 9:20 candles past the previous 2 days' high or low)",
         "price": "Price alerts you set on a chart (🔔)",
         "updates": "Trade updates: buy price, price now and P&L of each open trade, every few minutes",
         "meridian": "Meridian intraday picks: each new pick, and when its entry triggers (entry, SL, targets, option)",
         "login": "Dhan login problems: the token stopped working, or the automatic login failed"}
DEFAULTS = {"kinds": list(KINDS), "loss_step": 5000, "update_every": 5}
UPDATE_BUZZ = [120, 80, 120, 80, 400]                    # trade updates buzz differently from the other alerts


def rs(v):
    s = "−" if v < 0 else ""
    v = abs(v)
    return f"{s}₹{v:,.2f}"


class Alerts:
    def __init__(self, data_dir, push, now_fn):
        self.path = os.path.join(data_dir, "alerts.json")
        self.push, self.now = push, now_fn
        self.lock = threading.Lock()
        try:
            self.s = json.load(open(self.path))
        except (OSError, ValueError):
            self.s = {}
        for k, v in (("settings", {}), ("seen_orders", {}), ("history", []), ("day", {}), ("seen_bot", []),
                     ("seen_rules", [])):
            self.s.setdefault(k, v)
        st = self.s["settings"]
        if "kinds" in st and "known" not in st:        # saved before 8 Dec 2026: retest alerts (2 Dec) weren't
            st["known"] = ["orders", "pnl", "bot", "rules", "routine", "klb"]   # in the list yet: they were silently off
        self.primed = False

    def cfg(self):
        """The saved choices; a kind of alert added after they were saved is on until it's switched off."""
        c = dict(DEFAULTS, **self.s["settings"])
        known = c.pop("known", list(KINDS))
        c["kinds"] = [k for k in KINDS if k in c["kinds"] or k not in known]
        return c

    def update_settings(self, b):
        c = {}
        if "kinds" in b:
            c["kinds"] = [k for k in b["kinds"] if k in KINDS]
            c["known"] = list(KINDS)                     # every kind there is now was shown and chosen
        if b.get("update_every") not in (None, ""):
            v = int(float(b["update_every"]))
            if not 1 <= v <= 60:
                return "Trade updates: every 1 to 60 minutes."
            c["update_every"] = v
        if b.get("loss_step") not in (None, ""):
            v = float(b["loss_step"])
            if not 500 <= v <= 1e7:
                return "The loss step must be between ₹500 and ₹1 crore."
            c["loss_step"] = v
        self.s["settings"].update(c)
        self.save()
        return ""

    def save(self):
        with self.lock:
            tmp = self.path + ".tmp"
            with open(tmp, "w") as f:
                json.dump(self.s, f)
            os.replace(tmp, self.path)

    def notify(self, kind, title, body, url="/", tag=None, extra=None, keep=True):
        if kind not in self.cfg()["kinds"] and kind != "test":
            return
        if keep:
            self.s["history"].insert(0, {"at": self.now().strftime("%d %b %H:%M"), "kind": kind, "title": title, "body": body})
            del self.s["history"][100:]
        self.push.send(title, body, tag=tag or f"{kind}-{title}", url=url, extra=extra)

    # -- trade updates (owner, 17 Dec 2026: "send me price updates of the stock or index option taken through
    # notifications every 5 min of different sound ... the buy price current price and current pnl") ------------
    @staticmethod
    def in_hours(row, t):
        m = t.hour * 60 + t.minute
        if row.get("seg") == "MCX_COMM":
            return 9 * 60 <= m < 23 * 60 + 30
        return 9 * 60 + 15 <= m < 15 * 60 + 30

    @staticmethod
    def update_text(rows, day_pnl=None):
        """rows: open trades {name, qty, avg, ltp, pnl}. Returns (title, body)."""
        def one(r):
            side = "Bought" if r["qty"] > 0 else "Sold"
            pct = (r["ltp"] - r["avg"]) / r["avg"] * 100 * (1 if r["qty"] > 0 else -1) if r["avg"] else 0
            return f"{side} {abs(r['qty'])} @ {rs(r['avg'])} · now {rs(r['ltp'])} · P&L {rs(r['pnl'])} ({pct:+.1f}%)"
        tot = sum(r["pnl"] for r in rows)
        if len(rows) == 1:
            title = f"{rows[0]['name']}: {rs(rows[0]['pnl'])}"
        else:
            title = f"{len(rows)} open trades: {rs(tot)}"
        lines = [one(r) if len(rows) == 1 else f"{r['name']}: {one(r)}" for r in rows]
        if day_pnl is not None and abs(day_pnl - tot) >= 1:
            lines.append(f"Day P&L (with closed trades): {rs(day_pnl)}")
        return title, "\n".join(lines)

    def send_update(self, rows, day_pnl=None):
        title, body = self.update_text(rows, day_pnl)
        self.notify("updates", title, body, "/#positions", tag="trade-update",
                    extra={"vibrate": UPDATE_BUZZ, "renotify": True}, keep=False)
        return title, body

    def check_updates(self, rows, day_pnl=None):
        """Every `update_every` minutes (on the clock: 9:20, 9:25 ...) while a trade is open in market hours."""
        t = self.now()
        rows = [r for r in rows if self.in_hours(r, t)] if t.weekday() < 5 else []
        d = self.s["day"]
        if not rows:
            d.pop("upd", None)
            return None
        every = int(self.cfg()["update_every"])
        slot = f"{t.strftime('%Y-%m-%d')}|{(t.hour * 60 + t.minute) // every}"
        if "upd" not in d:                                 # a trade just opened: the fill alert covers now; next slot
            d["upd"] = slot
            return None
        if d["upd"] == slot:
            return None
        d["upd"] = slot
        return self.send_update(rows, day_pnl)

    # -- Meridian intraday picks (owner, 19 Dec 2026: INDIGO triggered on the scanner's Intraday list and no alert came;
    # "Trading Desk app" + "Alert on trigger too") --------------------------------------------------------------
    @staticmethod
    def pick_stage(status):
        st = str(status or "")
        if st == "Triggered":
            return "trig"
        if st.startswith("Waiting") or st == "Setup":
            return "new"
        return "done"                                      # stopped, target hit, cancelled, closed: too late to alert

    @staticmethod
    def pick_text(r, stage):
        """(title, body) of one Meridian pick's alert."""
        def p(v):
            return f"{v:,.2f}" if isinstance(v, (int, float)) else "—"
        arrow = "▲ BUY" if r.get("side") == "BUY" else "▼ SELL"
        t = f"T1 {p(r.get('t1'))}" + (f" · T2 {p(r.get('t2'))}" if r.get("t2") and r.get("t2") != r.get("t1") else "")
        if stage == "trig":
            title = f"Meridian triggered: {r['sym']} {arrow}"
            lines = [f"Entry {p(r.get('entry'))} crossed · SL {p(r.get('sl'))} · {t}"]
        else:
            title = f"Meridian pick: {r['sym']} {arrow}"
            lines = [f"Entry {p(r.get('entry'))} · SL {p(r.get('sl'))} · {t}",
                     f"Take it only when the price {'crosses above' if r.get('side') == 'BUY' else 'breaks below'} the entry."]
        o = r.get("opt") or {}
        if o.get("label") and o.get("entry"):
            lines.append(f"Option: BUY {o['label']} · Entry ~{p(o.get('entry'))} · SL {p(o.get('sl'))} · T1 {p(o.get('t1'))}"
                         + (f" · lot {o['lot']}" if o.get("lot") else ""))
        extra = [f"Score {int(r['score'])}" if isinstance(r.get("score"), (int, float)) else "",
                 "against NIFTY" if r.get("nifty") == "against" else ""]
        if any(extra):
            lines.append(" · ".join(x for x in extra if x))
        return title, "\n".join(lines)

    def check_meridian(self, view, noisy=False):
        """One alert when Meridian gives an intraday pick and one when its entry triggers; each once a day.
        Market hours on weekdays only, and nothing before 10:00 (the morning noise): a pick still open at 10:00 is
        sent then. Returns the alerts sent [(title, body)]."""
        t = self.now()
        rows = ((view or {}).get("intraday") or {}).get("rows") or []
        if (not (view or {}).get("ok") or view.get("rows_old") or t.weekday() >= 5 or noisy
                or not (9 * 60 + 15 <= t.hour * 60 + t.minute < 15 * 60 + 30)):
            return []
        day = t.strftime("%Y-%m-%d")
        m = self.s.setdefault("meridian", {})
        if m.get("day") != day:
            m.clear()
            m.update(day=day, seen={})
        seen, out = m["seen"], []
        for r in rows:
            if not r.get("sym"):
                continue
            k = f"{r['sym']}|{r.get('side')}"
            stage, prev = self.pick_stage(r.get("status")), seen.get(k)
            if stage == "done":
                seen.setdefault(k, "done")
                continue
            if prev == stage or prev in ("trig", "done"):
                continue
            seen[k] = stage
            title, body = self.pick_text(r, stage)
            self.notify("meridian", title, body, "/#intraday/" + quote(r["sym"], safe=""), tag=f"meridian-{k}")
            out.append((title, body))
        if out:
            self.save()
        return out

    # -- checks -----------------------------------------------------------------------------------
    def check_orders(self, orders, names):
        # Remembered across midnight (owner, 12 Dec 2026: at 12:01 AM every order of the day was sent again: the list
        # used to be cleared at midnight while Dhan still shows the day's order book overnight). {oid: [status, day]},
        # kept 3 days; and an order last updated on an earlier day never alerts.
        day = self.now().strftime("%Y-%m-%d")
        seen = self.s["seen_orders"]
        old_day = seen.pop("_day", None)
        for k in list(seen):
            if not isinstance(seen[k], list):               # saved before 12 Dec 2026: "TRADED" -> ["TRADED", its day]
                seen[k] = [seen[k], old_day or day]
            elif seen[k][1] < (self.now() - timedelta(days=3)).strftime("%Y-%m-%d"):
                seen.pop(k)
        for o in orders:
            oid = str(o.get("orderId") or "")
            st = o.get("orderStatus")
            if not oid or st not in ("TRADED", "REJECTED") or (seen.get(oid) or [None])[0] == st:
                continue
            first = not self.primed
            seen[oid] = [st, day]
            when = str(o.get("updateTime") or o.get("exchangeTime") or o.get("createTime") or "")[:10]
            if first or (len(when) == 10 and when[:2] == "20" and when < day):   # before the app started, or an old day
                continue
            name = names.get(oid) or o.get("tradingSymbol") or "Order"
            side = o.get("transactionType", "")
            qty = int(o.get("filledQty") or o.get("quantity") or 0)
            if st == "TRADED":
                leg = o.get("legName") or ""
                what = "Stop-loss hit" if leg == "STOP_LOSS_LEG" else "Target hit" if leg == "TARGET_LEG" else "Filled"
                self.notify("orders", f"{what}: {side} {name}",
                            f"{qty:,} @ ₹{float(o.get('averageTradedPrice') or o.get('price') or 0):,.2f}", f"/#orders/{oid}")
            else:
                self.notify("orders", f"Rejected: {side} {name}",
                            (o.get("omsErrorDescription") or "Dhan rejected the order.")[:160], f"/#orders/{oid}")

    def check_pnl(self, pnl, loss_limit):
        day = self.now().strftime("%Y-%m-%d")
        d = self.s["day"]
        if d.get("day") != day:
            d.clear()
            d.update(day=day, step=0, limit=False)
        step = self.cfg()["loss_step"]
        n = int(-pnl // step) if pnl < 0 else 0
        if n > d["step"]:
            d["step"] = n
            self.notify("pnl", f"Today's P&L {rs(pnl)}",
                        f"Down more than {rs(n * step).lstrip('−')} today. Stick to your stops; no new trades to win it back.",
                        "/#positions")
        if loss_limit and pnl <= -loss_limit and not d["limit"]:
            d["limit"] = True
            self.notify("pnl", "Daily loss limit reached",
                        f"{rs(pnl)} today. Only orders that close a position are allowed until tomorrow.", "/#positions")

    def check_log(self, kind, entries, key, words):
        """New lines in the bot's or the rules' log (newest first)."""
        seen = self.s[key]
        fresh = [e for e in entries if f"{e.get('at')}|{e.get('msg')}" not in seen]
        for e in reversed(fresh):
            seen.append(f"{e.get('at')}|{e.get('msg')}")
            if self.primed and any(w in e.get("msg", "") for w in words):
                title = ("Auto-trader" if kind == "bot" else "Rules: " + str(e.get("sym") or "order"))
                self.notify(kind, title, e["msg"][:180], "/#auto" if kind == "bot" else "/#orders")
        del seen[:-300]

    def check_routine(self, journal_done):
        t = self.now()
        if t.weekday() >= 5:
            return
        day = t.strftime("%Y-%m-%d")
        d = self.s["day"]
        if (9, 0) <= (t.hour, t.minute) < (9, 15) and d.get("plan") != day:
            d["plan"] = day
            self.notify("routine", "Plan your day", "Open the plan card: levels, trades left, yesterday's note. "
                                                    "No level, no trade.", "/#watch")
        if (15, 45) <= (t.hour, t.minute) < (18, 0) and d.get("journal") != day and not journal_done:
            d["journal"] = day
            self.notify("routine", "Journal time", "Two minutes: did you follow your rules today?", "/#journal")

    def tick(self, orders=None, names=None, pnl=None, loss_limit=0, bot_log=None, rules_log=None, journal_done=True,
             trades=None):
        try:
            if orders is not None:
                self.check_orders(orders, names or {})
            if pnl is not None and self.primed:
                self.check_pnl(pnl, loss_limit)
            if bot_log is not None:
                self.check_log("bot", bot_log, "seen_bot", ("BOUGHT", "SOLD", "STOPPED", "COULD NOT", "FAILED", "Problem"))
            if rules_log is not None:
                self.check_log("rules", rules_log, "seen_rules", ("Order sent", "not taken", "failed", "Not taken"))
            if self.primed:
                self.check_routine(journal_done)
            if trades is not None and self.primed:
                self.check_updates(trades, pnl)
            self.primed = True
        except Exception:
            traceback.print_exc()
        self.save()
