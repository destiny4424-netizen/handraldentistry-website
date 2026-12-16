"""Price alerts set on the chart (owner, 16 Dec 2026: "whenever I place alert at particular price it should alert me
by notification through app").

An alert is a price on one instrument. When it is set, the price is compared with the live price: above it, the
alert waits for the price to rise to it; below it, for the price to fall to it. The first live price at or past the
level sends one phone notification, and the alert is marked as sent (it stays in the list for two days, then goes).
Kept in price_alerts.json in the data folder.
"""
import json
import os
import threading
import time
import uuid

MAX_ACTIVE = 100
KEEP_SENT = 2 * 86400                                    # sent alerts stay visible this long
FRESH = 30                                               # a price older than this (seconds) is not used


def money(v):
    return f"₹{v:,.2f}"


class PriceAlerts:
    def __init__(self, data_dir, notify, now_fn=time.time):
        self.path = os.path.join(data_dir, "price_alerts.json")
        self.notify, self.now = notify, now_fn
        self.lock = threading.Lock()
        try:
            self.items = json.load(open(self.path))
            if not isinstance(self.items, list):
                self.items = []
        except (OSError, ValueError):
            self.items = []

    def save(self):
        tmp = self.path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(self.items, f)
        os.replace(tmp, self.path)

    def _prune(self):
        t = self.now()
        self.items = [a for a in self.items if not a.get("sent_at") or t - a["sent_at"] < KEEP_SENT]

    def list(self, key=None):
        with self.lock:
            self._prune()
            return [dict(a) for a in self.items if key is None or a["key"] == key]

    def active_keys(self):
        with self.lock:
            return sorted({a["key"] for a in self.items if not a.get("sent_at")})

    def add(self, key, name, price, ltp, note=""):
        """A new alert at `price`, with `ltp` the price now. Returns (alert, error)."""
        try:
            price, ltp = float(price), float(ltp or 0)
        except (TypeError, ValueError):
            return None, "Type a price."
        if not price > 0:
            return None, "Type a price above zero."
        if not ltp > 0:
            return None, "No live price for this yet, so the alert can't tell which way to watch. Try again in a moment."
        if abs(price - ltp) < 1e-9:
            return None, f"That is the price now ({money(ltp)}). Pick a price above or below it."
        with self.lock:
            self._prune()
            if sum(1 for a in self.items if not a.get("sent_at")) >= MAX_ACTIVE:
                return None, f"You already have {MAX_ACTIVE} alerts waiting. Remove some first."
            a = {"id": uuid.uuid4().hex[:10], "key": key, "name": name or key, "price": round(price, 2),
                 "dir": "above" if price > ltp else "below", "from": round(ltp, 2), "note": str(note or "")[:120],
                 "at": self.now(), "sent_at": None, "sent_px": None}
            self.items.append(a)
            self.save()
            return dict(a), ""

    def remove(self, aid):
        with self.lock:
            n = len(self.items)
            self.items = [a for a in self.items if a["id"] != aid]
            if len(self.items) != n:
                self.save()
                return True
            return False

    def check(self, quotes):
        """quotes: key -> {"ltp", "t"}. Sends the alerts whose price was reached; returns them."""
        t, hit = self.now(), []
        with self.lock:
            for a in self.items:
                if a.get("sent_at"):
                    continue
                q = quotes.get(a["key"]) or {}
                ltp = float(q.get("ltp") or 0)
                if not ltp or t - float(q.get("t") or 0) > FRESH:
                    continue
                if (a["dir"] == "above" and ltp >= a["price"]) or (a["dir"] == "below" and ltp <= a["price"]):
                    a["sent_at"], a["sent_px"] = t, round(ltp, 2)
                    hit.append(dict(a))
            if hit:
                self.save()
        for a in hit:
            word = "rose to" if a["dir"] == "above" else "fell to"
            body = f"{a['name']} {word} {money(a['price'])} (now {money(a['sent_px'])})." + (f"\n{a['note']}" if a["note"] else "")
            try:
                self.notify(a, f"🔔 {a['name']} {'≥' if a['dir'] == 'above' else '≤'} {money(a['price'])}", body)
            except Exception:
                pass
        return hit
