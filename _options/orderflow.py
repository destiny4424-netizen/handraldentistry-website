"""Order flow and footprint for the NIFTY and BANK NIFTY near-month futures, from Dhan's live feed.

What Dhan sends: about once a second, a "full" packet for each instrument: last price, the day's total volume,
total pending buy and sell quantity, and the best 5 bids and offers. It does NOT send every trade. So the footprint
here is an approximation, built like this:

  * volume traded since the last packet = today's volume now − today's volume in the last packet;
  * it is all put at the last traded price (in a busy second several prices trade: they get lumped together);
  * buyer or seller: a trade at or above the last packet's best offer = a buyer lifted the offer (aggressive buy);
    at or below the best bid = a seller hit the bid (aggressive sell); in between, whichever side of the middle it is,
    and exactly in the middle, the tick rule (up from the last price = buy, down = sell, unchanged = as last time).

From that, per candle: buy and sell volume at each price row, delta (buy − sell), cumulative delta through the day,
the point of control (the row with most volume), and imbalances: a row where buyers took ≥ 3× what sellers hit one
row lower (or sellers ≥ 3× what buyers took one row higher). Three or more such rows in a row = a stacked imbalance.
The order book adds depth pressure: bid quantity vs offer quantity in the top 5 levels and in the whole book.

Live only: Dhan keeps no history of this, so it can't be backtested; it starts filling when the feed connects.
"""
import json
import math
import os
import random
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

IST = timezone(timedelta(hours=5, minutes=30))
OPEN, CLOSE = 9 * 60 + 15, 15 * 60 + 30
BASE = 1.0                                         # stored rows: 1 point; the page groups them into bigger rows
RATIO = 3.0                                        # imbalance: one side ≥ 3× the other (diagonally)
MIN_IMB = 2                                        # ... and at least this many lots on the bigger side (rows are in lots)
TFS = (1, 3, 5, 15)
ROWS = {"NIFTY": {1: 2, 3: 5, 5: 5, 15: 10}, "BANKNIFTY": {1: 5, 3: 10, 5: 10, 15: 20}}


def session_open(now):
    """The feed is worth having open: weekdays, 9:00 to 15:35."""
    m = now.hour * 60 + now.minute
    return now.weekday() < 5 and 9 * 60 <= m <= 15 * 60 + 35


def _row(price, size):
    return math.floor(price / size + 1e-9) * size


class Flow:
    """One instrument's order flow for today. on_tick() takes each packet; view() gives the page its candles."""

    def __init__(self, name, lot, folder=None, save_every=30):
        self.name, self.lot = name, lot
        self.folder = Path(folder) if folder else None
        self.save_every = save_every
        self.lock = threading.Lock()
        self.day = None
        self._reset(None)

    def _reset(self, day):
        self.day = day
        self.bars = {}                             # minute of the day -> {o,h,l,c,lv:{row:[sell,buy]},bp,ap,n}
        self.prev = None                           # last packet: vol, ltp, bid, ask
        self.side = 0
        self.book = None                           # latest book: bids, asks, tbq, tsq, at
        self.packets = 0
        self.unclassified = 0
        self.last_save = 0.0
        self.expiry = None

    # -- feed
    def on_tick(self, f, ts):
        """One packet: f has ltp, vol, bids, asks, tbq, tsq (stream.parse's full packet); ts = epoch seconds."""
        now = datetime.fromtimestamp(ts, IST)
        day, m = now.date().isoformat(), now.hour * 60 + now.minute
        with self.lock:
            if day != self.day:
                self._reset(day)
                self._load()
            self.packets += 1
            bids, asks = f.get("bids") or [], f.get("asks") or []
            bid = next((b[0] for b in bids if b[1] > 0 and b[0] > 0), None)
            ask = next((a[0] for a in asks if a[1] > 0 and a[0] > 0), None)
            if bids or asks:
                self.book = {"bids": bids, "asks": asks, "tbq": f.get("tbq") or 0, "tsq": f.get("tsq") or 0, "at": ts}
            ltp, vol = f.get("ltp"), f.get("vol")
            if not ltp or vol is None or not (OPEN <= m < CLOSE):
                if ltp and vol is not None:
                    self.prev = {"vol": vol, "ltp": ltp, "bid": bid, "ask": ask}
                return
            b = self.bars.get(m)
            if b is None:
                b = self.bars[m] = {"o": ltp, "h": ltp, "l": ltp, "c": ltp, "lv": {}, "bp": 0.0, "n": 0}
            b["h"], b["l"], b["c"] = max(b["h"], ltp), min(b["l"], ltp), ltp
            if bids or asks:                       # book pressure: share of top-5 quantity on the bid
                bq, aq = sum(x[1] for x in bids), sum(x[1] for x in asks)
                if bq + aq:
                    b["bp"] += bq / (bq + aq)
                    b["n"] += 1
            p = self.prev
            self.prev = {"vol": vol, "ltp": ltp, "bid": bid, "ask": ask}
            if p is None:
                return
            dv = vol - p["vol"]
            if dv <= 0:
                return
            side = classify(ltp, p["ltp"], p["bid"], p["ask"], self.side)
            row = str(_row(ltp, BASE))
            cell = b["lv"].setdefault(row, [0, 0])
            if side > 0:
                cell[1] += dv
            elif side < 0:
                cell[0] += dv
            else:                                  # nothing to go on: half each
                self.unclassified += dv
                cell[0] += dv / 2
                cell[1] += dv / 2
            if side:
                self.side = side
            if self.folder and ts - self.last_save >= self.save_every:
                self.last_save = ts
                self._save()

    # -- storage (today only; a restart in the day carries on)
    def _file(self):
        return self.folder / f"{self.name}-{self.day}.json" if self.folder and self.day else None

    def _save(self):
        p = self._file()
        if not p:
            return
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix(".tmp")
            tmp.write_text(json.dumps({"bars": self.bars, "packets": self.packets, "unclassified": self.unclassified}))
            os.replace(tmp, p)
            for old in sorted(p.parent.glob(f"{self.name}-*.json"))[:-10]:   # keep ten days
                old.unlink()
        except OSError:
            pass

    def _load(self):
        p = self._file()
        try:
            d = json.loads(p.read_text()) if p else {}
        except (OSError, ValueError):
            return
        self.bars = {int(k): v for k, v in (d.get("bars") or {}).items()}
        self.packets, self.unclassified = d.get("packets", 0), d.get("unclassified", 0)

    def save(self):
        with self.lock:
            self._save()

    # -- the page
    def view(self, tf=5, row=None, last=None):
        tf = tf if tf in TFS else 5
        row = row or ROWS.get(self.name, ROWS["NIFTY"])[tf]
        with self.lock:
            mins = sorted(self.bars.items())
            book = json.loads(json.dumps(self.book)) if self.book else None
            packets, unc = self.packets, self.unclassified
        groups = {}
        for m, b in mins:
            groups.setdefault(OPEN + (m - OPEN) // tf * tf, []).append(b)
        candles, cvd = [], 0.0
        for start, bs in sorted(groups.items()):
            c = candle(start, tf, bs, row, self.lot)
            cvd += c["delta"]
            c["cvd"] = round(cvd)
            candles.append(c)
        mark_divergence(candles)
        total_buy = sum(c["buy"] for c in candles)
        total_sell = sum(c["sell"] for c in candles)
        out = {"index": self.name, "day": self.day, "tf": tf, "row": row, "lot": self.lot,
               "candles": candles[-last:] if last else candles, "count": len(candles),
               "buy": round(total_buy), "sell": round(total_sell), "delta": round(total_buy - total_sell),
               "packets": packets, "unclassified": round(unc / self.lot), "book": book_view(book, self.lot),
               "profile": profile(mins, row, self.lot)}
        out["reading"] = reading(out, candles)
        return out


def classify(price, last, bid, ask, side):
    """+1 a buyer lifted the offer, −1 a seller hit the bid, 0 can't tell."""
    if bid and ask and ask >= bid:
        if price >= ask:
            return 1
        if price <= bid:
            return -1
        mid = (bid + ask) / 2
        if price > mid:
            return 1
        if price < mid:
            return -1
    if last:
        if price > last:
            return 1
        if price < last:
            return -1
    return side


def candle(start, tf, bars, row, unit=1):
    """One footprint candle from its 1-minute bars; volumes in lots (unit = lot size)."""
    lv = {}
    for b in bars:
        for k, (s, by) in b["lv"].items():
            r = _row(float(k), row)
            c = lv.setdefault(r, [0.0, 0.0])
            c[0] += s
            c[1] += by
    c = {"t": start, "at": f"{start // 60:02d}:{start % 60:02d}", "tf": tf,
         "o": bars[0]["o"], "h": max(b["h"] for b in bars), "l": min(b["l"] for b in bars), "c": bars[-1]["c"]}
    lo, hi = _row(c["l"], row), _row(c["h"], row)
    rows = []
    r = hi
    while r >= lo - 1e-9:                          # every row between the low and the high, top down
        s, by = lv.get(round(r, 2), [0.0, 0.0])
        rows.append({"p": round(r, 2), "sell": round(s / unit), "buy": round(by / unit)})
        r -= row
    for k in lv:                                   # trades lumped at a price outside the candle's range (rare)
        if not (lo - 1e-9 <= k <= hi + 1e-9):
            s, by = lv[k]
            rows.append({"p": round(k, 2), "sell": round(s / unit), "buy": round(by / unit)})
    rows.sort(key=lambda x: -x["p"])
    buy, sell = sum(x["buy"] for x in rows), sum(x["sell"] for x in rows)
    c.update(buy=buy, sell=sell, vol=buy + sell, delta=buy - sell, rows=rows)
    if rows and c["vol"]:
        poc = max(rows, key=lambda x: x["buy"] + x["sell"])
        c["poc"] = poc["p"]
    else:
        c["poc"] = None
    mark_imbalances(rows)
    c["stacked"] = stacked(rows)
    n = sum(b["n"] for b in bars)
    c["bidpct"] = round(100 * sum(b["bp"] for b in bars) / n) if n else None
    return c


def mark_imbalances(rows):
    """rows top down. A buy imbalance at row i: buyers there ≥ 3× sellers one row lower (offers lifted against
    bids hit). A sell imbalance: sellers ≥ 3× buyers one row higher."""
    for i, r in enumerate(rows):
        below = rows[i + 1]["sell"] if i + 1 < len(rows) else None
        above = rows[i - 1]["buy"] if i > 0 else None
        r["bi"] = below is not None and r["buy"] >= MIN_IMB and r["buy"] >= RATIO * max(below, 1)
        r["si"] = above is not None and r["sell"] >= MIN_IMB and r["sell"] >= RATIO * max(above, 1)


def stacked(rows, n=3):
    """Runs of ≥ 3 imbalances on the same side: [{"side": "buy"/"sell", "from": low price, "to": high price}]."""
    out = []
    for key, side in (("bi", "buy"), ("si", "sell")):
        run = []
        for r in rows + [None]:
            if r is not None and r[key]:
                run.append(r["p"])
                continue
            if len(run) >= n:
                out.append({"side": side, "from": min(run), "to": max(run)})
            run = []
    return out


def mark_divergence(candles):
    """A candle that makes a new high for the day on negative delta (buyers not behind it, sellers absorbing),
    or a new low on positive delta."""
    hi = lo = None
    for c in candles:
        c["div"] = None
        if hi is not None and c["h"] > hi and c["delta"] < 0 and c["c"] < c["h"]:
            c["div"] = "high on selling"
        elif lo is not None and c["l"] < lo and c["delta"] > 0 and c["c"] > c["l"]:
            c["div"] = "low on buying"
        hi = c["h"] if hi is None else max(hi, c["h"])
        lo = c["l"] if lo is None else min(lo, c["l"])


def profile(mins, row, unit=1):
    """The day's volume at each price row (buy, sell), top down, with the point of control and the 70% value area."""
    lv = {}
    for _, b in mins:
        for k, (s, by) in b["lv"].items():
            c = lv.setdefault(_row(float(k), row), [0.0, 0.0])
            c[0] += s
            c[1] += by
    if not lv:
        return {"rows": [], "poc": None, "vah": None, "val": None}
    keys = sorted(lv)
    tot = {k: lv[k][0] + lv[k][1] for k in keys}
    poc = max(keys, key=lambda k: tot[k])
    i = j = keys.index(poc)
    have, want = tot[poc], 0.7 * sum(tot.values())
    while have < want and (i > 0 or j < len(keys) - 1):
        up = tot[keys[j + 1]] if j < len(keys) - 1 else -1
        dn = tot[keys[i - 1]] if i > 0 else -1
        if up >= dn:
            j += 1
            have += up
        else:
            i -= 1
            have += dn
    return {"rows": [{"p": round(k, 2), "sell": round(lv[k][0] / unit), "buy": round(lv[k][1] / unit)} for k in reversed(keys)],
            "poc": round(poc, 2), "val": round(keys[i], 2), "vah": round(keys[j], 2)}


def book_view(book, unit=1):
    if not book:
        return None
    bids = [[p, round(q / unit), o] for p, q, o in book["bids"]]
    asks = [[p, round(q / unit), o] for p, q, o in book["asks"]]
    bq, aq = sum(x[1] for x in bids), sum(x[1] for x in asks)
    tb, ts = round(book["tbq"] / unit), round(book["tsq"] / unit)
    return {"bids": bids, "asks": asks, "top_bid": bq, "top_ask": aq,
            "top_pct": round(100 * bq / (bq + aq)) if bq + aq else None,
            "tbq": tb, "tsq": ts, "all_pct": round(100 * tb / (tb + ts)) if tb + ts else None,
            "at": datetime.fromtimestamp(book["at"], IST).strftime("%H:%M:%S")}


def reading(v, candles):
    """A few plain sentences on what the flow says. Display only: not a trade signal."""
    if not candles:
        return ["Nothing yet: the footprint fills from the live feed after 9:15."]
    out = []
    last = candles[-1]
    day_up = candles[-1]["c"] >= candles[0]["o"]
    cvd = candles[-1]["cvd"]
    if day_up and cvd > 0:
        out.append("Price up and buyers have been the aggressors on balance (cumulative delta positive): buying is behind the move.")
    elif not day_up and cvd < 0:
        out.append("Price down and sellers have been the aggressors on balance (cumulative delta negative): selling is behind the move.")
    elif day_up:
        out.append("Price up but cumulative delta is negative: the rise came on passive buying or short covering, and sellers keep hitting bids. Treat the rally with care.")
    else:
        out.append("Price down but cumulative delta is positive: buyers keep lifting offers into the fall. Watch for the fall to stall.")
    recent = candles[-3:]
    d3 = sum(c["delta"] for c in recent)
    if len(recent) == 3 and d3 and abs(d3) > 0.25 * sum(c["vol"] for c in recent):
        out.append(f"Last {3 * last['tf']} minutes: {'buyers' if d3 > 0 else 'sellers'} clearly in control (delta {d3:+,}).")
    for c in candles[-3:]:
        if c["div"]:
            out.append(f"{c['at']} candle: new day {'high' if 'high' in c['div'] else 'low'} on "
                       f"{'negative' if 'high' in c['div'] else 'positive'} delta: the other side absorbed it.")
        for s in c["stacked"]:
            out.append(f"{c['at']} candle: stacked {s['side']} imbalance {s['from']:g}–{s['to']:g}; "
                       f"it often acts as {'support' if s['side'] == 'buy' else 'resistance'} on a retest.")
    b = v.get("book")
    if b and b["top_pct"] is not None:
        if b["top_pct"] >= 60:
            out.append(f"Order book: {b['top_pct']}% of the top-5 quantity is on the bid (more waiting to buy).")
        elif b["top_pct"] <= 40:
            out.append(f"Order book: {100 - b['top_pct']}% of the top-5 quantity is on the offer (more waiting to sell).")
    pr = v.get("profile") or {}
    if pr.get("poc") is not None:
        where = "above" if last["c"] > pr["vah"] else "below" if last["c"] < pr["val"] else "inside"
        out.append(f"Day's point of control {pr['poc']:g}; price is {where} the value area ({pr['val']:g}–{pr['vah']:g}).")
    return out


# -- demo: a made-up day fed through the same code, so the page and the maths can be checked without Dhan
def demo_flow(name, lot, spot, until=None, seed=7, sweep=False):
    """A Flow filled with a pretend session from 9:15 to `until` (minute of day; default 15:30), one packet a
    second: a random walk with trend spells, where buyers lift offers more in up spells. sweep=True plants a
    liquidity sweep in the 9:30 candle: sold under the opening range's low, then bought back above it."""
    rnd = random.Random(seed + (1 if name == "BANKNIFTY" else 0))
    f = Flow(name, lot)
    day = datetime(2026, 12, 4, tzinfo=IST)
    tick = 0.05
    step = 0.6 if name == "NIFTY" else 1.6
    spread = 0.5 if name == "NIFTY" else 1.2
    px, vol, drift, end = spot, 0, 0.0, until or CLOSE
    or_low, plan = None, None
    for s in range((end - OPEN) * 60):
        if s % 600 == 0:
            drift = rnd.choice((-1, -0.5, 0, 0.5, 1)) * step * 0.12
        up = rnd.random() < 0.5 + drift / step
        mv = rnd.random() * step
        px = round(round((px + (mv if up else -mv)) / tick) * tick, 2)
        trade_up = rnd.random() < 0.5 + 2 * drift / step
        size = rnd.choice((0, 1, 1, 2, 2, 3, 5, 8))
        if s < 15 * 60:
            or_low = px if or_low is None else min(or_low, px)
        elif sweep and s < 20 * 60:                # the planted sweep: 90 s down through the low, then bought back
            if plan is None:
                dip = 6 if name == "NIFTY" else 15
                plan = (px, or_low - dip, or_low + max(12 if name == "NIFTY" else 30, 0.55 * (px - or_low)))
            a, low, back = plan
            k = s - 15 * 60
            px = round(round((a + (low - a) * k / 90 if k < 90 else low + (back - low) * (k - 90) / 209) / tick) * tick, 2)
            trade_up = k >= 90
            size = size if k < 90 else size * 3
        bid, ask = round(px - spread / 2, 2), round(px + spread / 2, 2)
        trade = ask if trade_up else bid
        vol += lot * size
        bq = [lot * rnd.randint(1, 30) for _ in range(5)]
        aq = [lot * rnd.randint(1, 30) for _ in range(5)]
        if drift > 0:
            bq = [q * 2 for q in bq]
        elif drift < 0:
            aq = [q * 2 for q in aq]
        ts = (day + timedelta(minutes=OPEN, seconds=s)).timestamp()
        f.on_tick({"ltp": trade, "vol": vol, "tbq": sum(bq) * 40, "tsq": sum(aq) * 40,
                   "bids": [[round(bid - i * tick * 2, 2), bq[i], 3] for i in range(5)],
                   "asks": [[round(ask + i * tick * 2, 2), aq[i], 3] for i in range(5)]}, ts)
        px = trade
    return f
