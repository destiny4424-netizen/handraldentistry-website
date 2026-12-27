"""Trades the desk has given (★ Best, intraday), followed to the end of the day, with a timed log.

Owner, 11 Dec 2026: "After trade is given if the trade is approaching towards stoploss it should make a full 5 min
candle close, not just touch and go" and "INDIGO appeared as intraday trade and after 5 min the trade disappeared
... keep a log with timing and all".

So:
  - once a trade has been shown in ★ Best it is GIVEN: it stays on the screen until it ends, even if the next
    minute's checks would no longer pick it (price ran past the entry, the score dipped, a scan dropped it). Why it
    left the fresh list is written in its log.
  - the stop counts only when a 5-minute candle CLOSES past it. A wick through the stop that closes back is logged
    ("touched the stop, closed back: still in") and the trade goes on. Same before the entry: a trade is cancelled
    only by a 5-minute close past its stop.
  - after target 1 the stop moves to cost (again on a 5-minute close); target 2 ends it; 3:15 closes what is open;
    a trade not triggered by 3:00 expires.
  - every step has its time: given (with sources, score, levels), entry, touches, T1, stop, off / back on the list.
"""
import json
import os
import threading
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))
BAR = 300                                   # the stop needs a 5-minute candle to close past it
NEAR = 0.25                                 # within a quarter of the risk of the stop: "near the stop"
NO_NEW_ENTRY = (15, 0)
SQUARE_OFF = (15, 15)
KEEP_DAYS = 120                                          # ★ Best's record (stratbt.best_record) builds from these
QUIET_UNTIL = (9, 45)       # the morning noise (owner, 12 Dec 2026; 9:45 from 27 Dec 2026): nothing is given before it
QUIET_HM = f"{QUIET_UNTIL[0]}:{QUIET_UNTIL[1]:02d}"
CHASE = 0.6                 # at 9:45 a held setup more than 0.6R past its entry is not chased
CLOSE_TO_STOP = 0.3         # nor one within 0.3R of its stop
DONE = ("SL hit", "Stopped at cost", "T2 hit", "Closed at 3:15", "Not triggered", "Cancelled")


def _hm(ts):
    return datetime.fromtimestamp(ts, IST).strftime("%H:%M")


def _px(x):
    return f"{x:,.2f}"


def quiet_cut(day):
    """9:45 of that day (a date) as a timestamp: the end of the morning noise."""
    return datetime(day.year, day.month, day.day, *QUIET_UNTIL, tzinfo=IST).timestamp()


def noisy(now):
    """True before 9:45: the morning noise, when no new trade is given."""
    return (now.hour, now.minute) < QUIET_UNTIL


def after_noise(side, entry, sl, t1, bars, given_at, now_ts, bar=BAR):
    """The morning-noise rule (owner, 12 Dec 2026: "the trade should be given after morning noise is gone or simply
    there will be more stoploss hits"). A setup confirmed before 9:45 is held; at 9:45 it is given only if it held:
    no candle closed past the stop, T1 wasn't reached, the price isn't more than 0.6R past the entry nor within 0.3R
    of the stop. Then the entry is the 9:45 price. bars: that day's closed candles (bar seconds long).
    None: confirmed at or after 9:45, nothing to do. Else {"state": "hold" / "skip" / "go", "why"}; "go" adds
    "entry" and "at" (9:45)."""
    day = datetime.fromtimestamp(given_at, IST).date()
    cut = quiet_cut(day)
    if given_at >= cut:
        return None
    s = 1 if side == "BUY" else -1
    risk = abs(entry - sl) or 1e-9
    held = f"confirmed {_hm(given_at)} in the morning noise"
    if now_ts < cut:
        return {"state": "hold", "why": f"{held}: given at {QUIET_HM} if it still holds then"}
    upto = [b for b in bars if b["t"] + bar > given_at and b["t"] + bar <= cut]
    for b in upto:
        if (b["c"] - sl) * s <= 0:
            return {"state": "skip", "why": f"{held}; a candle closed past the stop by {_hm(b['t'] + bar)}: the noise took it out"}
        if ((b["h"] if s == 1 else b["l"]) - t1) * s >= 0:
            return {"state": "skip", "why": f"{held}; it reached T1 by {_hm(b['t'] + bar)}, before the noise was over: missed"}
    p = upto[-1]["c"] if upto else entry
    if (p - entry) * s > CHASE * risk:
        return {"state": "skip", "why": f"{held}; at {QUIET_HM} it was already {(p - entry) * s / risk:.1f}R past the entry: not chased"}
    if (p - sl) * s < CLOSE_TO_STOP * risk:
        return {"state": "skip", "why": f"{held}; at {QUIET_HM} it was too close to the stop"}
    return {"state": "go", "entry": round(p, 2), "at": cut,
            "why": f"{held}; it held through the noise, so it is given at {QUIET_HM} from {_px(p)}"}


def bars5(mins, now_ts):
    """1-minute candles -> closed 5-minute candles on the 9:15 grid, and the one still forming (or None)."""
    out = {}
    for c in mins:
        slot = c["t"] - (c["t"] - 9 * 3600 - 15 * 60 - 19800) % BAR      # IST 9:15 grid
        x = out.get(slot)
        if x is None:
            out[slot] = dict(c, t=slot)
        else:
            x["h"], x["l"], x["c"], x["v"] = max(x["h"], c["h"]), min(x["l"], c["l"]), c["c"], x["v"] + c.get("v", 0)
    rows = [out[k] for k in sorted(out)]
    closed = [b for b in rows if b["t"] + BAR <= now_ts]
    forming = next((b for b in rows if b["t"] + BAR > now_ts), None)
    return closed, forming


def follow(tr, closed, forming, ltp, now_ts):
    """The trade's state from the 5-minute candles that closed after it was given: {status, events, ...}.
    Pure: the same candles always give the same answer, so it is simply worked out again each minute."""
    s = 1 if tr["side"] == "BUY" else -1
    entry, sl0, t1, t2 = tr["entry"], tr["sl"], tr["t1"], tr.get("t2") or tr["t1"]
    risk = abs(entry - sl0) or 1e-9
    r_of = lambda p: round((p - entry) * s / risk, 2)
    st = {"status": "Waiting for entry", "in_at": None, "t1_at": None, "exit_at": None, "exit": None, "r": None,
          "stop": sl0, "events": [], "note": ""}
    ev = st["events"]
    if tr.get("in_given"):                                # already past the entry when it was given
        st.update(status="In the trade", in_at=tr["in_given"])
    stop = sl0
    past = lambda p, lv: (p - lv) * s <= 0                # p at or beyond the stop's side of level lv
    for b in closed:
        end = b["t"] + BAR
        if end <= tr["given_at"]:
            continue
        lo_side = b["l"] if s == 1 else b["h"]            # the wick toward the stop
        hi_side = b["h"] if s == 1 else b["l"]            # the wick toward the targets
        if not st["in_at"]:
            if past(b["c"], sl0):
                st.update(status="Cancelled: a 5-min candle closed past the stop before entry", exit_at=end)
                ev.append([end, f"5-min candle {_hm(b['t'])}–{_hm(end)} closed at {_px(b['c'])}, past the stop "
                                f"{_px(sl0)}, before the entry: cancelled"])
                break
            if (hi_side - entry) * s >= 0:
                st.update(status="In the trade", in_at=end)
                ev.append([end, f"Entry {_px(entry)} reached in the {_hm(b['t'])}–{_hm(end)} candle"])
            elif tuple(int(x) for x in _hm(b["t"]).split(":")) >= NO_NEW_ENTRY:
                st.update(status="Not triggered by 3:00", exit_at=end)
                ev.append([end, "Entry not reached by 3:00: expired"])
                break
            else:
                if past(lo_side, sl0):
                    ev.append([end, f"Touched the stop {_px(sl0)} before entry ({_hm(b['t'])} candle), "
                                    f"closed back at {_px(b['c'])}: still on"])
                continue
        # in the trade
        if past(b["c"], stop):
            if st["t1_at"]:
                st.update(status="Stopped at cost after T1", exit_at=end, exit=b["c"],
                          r=round((r_of(t1) + r_of(b["c"])) / 2, 2))
            else:
                st.update(status="SL hit", exit_at=end, exit=b["c"], r=r_of(b["c"]))
            ev.append([end, f"5-min candle {_hm(b['t'])}–{_hm(end)} CLOSED at {_px(b['c'])}, past the stop "
                            f"{_px(stop)}: {st['status']} ({st['r']:+.2f}R)"])
            break
        if past(lo_side, stop):
            ev.append([end, f"Touched the stop {_px(stop)} ({'low' if s == 1 else 'high'} {_px(lo_side)}, "
                            f"{_hm(b['t'])} candle) but closed back at {_px(b['c'])}: still in the trade"])
        if not st["t1_at"] and (hi_side - t1) * s >= 0:
            st.update(t1_at=end, status="T1 hit · stop at cost")
            stop = entry
            ev.append([end, f"T1 {_px(t1)} hit ({_hm(b['t'])} candle): book half, stop moved to cost {_px(entry)}"])
        if st["t1_at"] and (hi_side - t2) * s >= 0:
            st.update(status="T2 hit", exit_at=end, exit=t2, r=round((r_of(t1) + r_of(t2)) / 2, 2))
            ev.append([end, f"T2 {_px(t2)} hit ({_hm(b['t'])} candle): done ({st['r']:+.2f}R)"])
            break
        if tuple(int(x) for x in _hm(b["t"]).split(":")) >= SQUARE_OFF:
            r = r_of(b["c"]) if not st["t1_at"] else round((r_of(t1) + r_of(b["c"])) / 2, 2)
            st.update(status="Closed at 3:15", exit_at=end, exit=b["c"], r=r)
            ev.append([end, f"Closed at 3:15 at {_px(b['c'])} ({r:+.2f}R)"])
            break
    st["stop"] = stop
    if not st["exit_at"]:                                 # what the live price says, in plain words
        p = ltp or (forming or {}).get("c")
        closes = _hm(forming["t"] + BAR) if forming else None
        if p and st["in_at"] and past(p, stop):
            st["note"] = (f"Price {_px(p)} is past the stop {_px(stop)}: out only if the 5-min candle closes there"
                          + (f" at {closes}" if closes else ""))
        elif p and st["in_at"] and (p - stop) * s <= NEAR * risk:
            st["note"] = f"Near the stop {_px(stop)} (price {_px(p)}): out only on a 5-min close past it"
        elif p and not st["in_at"] and past(p, sl0):
            st["note"] = f"Price {_px(p)} is past the stop before entry: cancelled only on a 5-min close there"
    return st


def finished(tr):
    return any(str(tr.get("status") or "").startswith(d) for d in DONE)


class Book:
    """Today's given trades on disk (a few days kept), each with its log."""

    def __init__(self, path, now_fn):
        self.path, self.now = str(path), now_fn
        self.lock = threading.Lock()
        try:
            with open(self.path) as f:
                self.s = json.load(f)
        except (OSError, ValueError):
            self.s = {}
        self.s.setdefault("days", {})

    def save(self):
        days = self.s["days"]
        for d in sorted(days)[:-KEEP_DAYS]:
            days.pop(d)
        tmp = self.path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(self.s, f)
        os.replace(tmp, self.path)

    def today(self):
        return self.s["days"].setdefault(self.now().strftime("%Y-%m-%d"), [])

    @staticmethod
    def _log(tr, ts, text):
        tr["log"].append([int(ts), text])

    def sync(self, shown, why=None, ltp_of=None):
        """The list just built: give new trades, note the ones that left it (and why) or came back."""
        why = why or {}
        with self.lock:
            day, ts = self.today(), int(self.now().timestamp())
            changed = False
            keys = set()
            for r in shown:
                k = f"{r['sym']}|{r['side']}"
                keys.add(k)
                open_ = next((t for t in day if t["k"] == k and not finished(t)), None)
                if open_:
                    if not open_.get("listed"):
                        open_["listed"] = True
                        self._log(open_, ts, "Back on the Best list")
                        changed = True
                    continue
                if any(t["k"] == k and t["entry"] == r["entry"] and t["sl"] == r["sl"] for t in day):
                    continue                              # the same trade ended today: not given twice
                s = 1 if r["side"] == "BUY" else -1
                ltp = ltp_of(r.get("key")) if ltp_of else None
                tr = {"k": k, "sym": r["sym"], "key": r.get("key"), "side": r["side"], "entry": r["entry"],
                      "sl": r["sl"], "t1": r["t1"], "t2": r.get("t2") or r["t1"], "opt": r.get("opt"),
                      "src": r.get("src") or [], "score": r.get("score"), "given_at": ts, "listed": True,
                      "in_given": ts if ltp and (ltp - r["entry"]) * s >= 0 else None,
                      "status": "Waiting for entry", "log": [], "track": []}
                self._log(tr, ts, f"Given: {r['side']} {r['sym']} · entry {_px(r['entry'])} · SL {_px(r['sl'])} · "
                                  f"T1 {_px(r['t1'])} · T2 {_px(tr['t2'])}"
                                  + (f" · score {r['score']}" if r.get("score") is not None else "")
                                  + (f" · from {', '.join(tr['src'])}" if tr["src"] else "")
                                  + (f" · price {_px(ltp)}" + (" (already past the entry)" if tr["in_given"] else "")
                                     if ltp else ""))
                if r.get("opt") and r["opt"].get("label"):
                    o = r["opt"]
                    self._log(tr, ts, f"Option {o['label']}: entry {_px(o['entry'])} · SL {_px(o['sl'])} · "
                                      f"T1 {_px(o['t1'])}")
                day.append(tr)
                changed = True
            for t in day:
                if t.get("listed") and t["k"] not in keys:
                    t["listed"] = False
                    if not finished(t):
                        self._log(t, ts, f"Off the Best list: {why.get(t['k']) or 'no scan lists it any more'}. "
                                         f"Still followed to its stop or target.")
                    changed = True
            if changed:
                self.save()

    def open_keys(self):
        return [t["key"] for t in self.today() if not finished(t) and t.get("key")]

    def update(self, mins_of, ltp_of, now_ts=None):
        """Work out each open trade's state from its 1-minute candles (mins_of(trade) -> list or None)."""
        now_ts = now_ts or self.now().timestamp()
        with self.lock:
            changed = False
            for t in self.today():
                if finished(t):
                    continue
                mins = mins_of(t)
                if mins is None:
                    continue
                closed, forming = bars5(mins, now_ts)
                st = follow(t, closed, forming, ltp_of(t.get("key")) if ltp_of else None, now_ts)
                before = (t.get("status"), len(t.get("track") or []))
                t.update(status=st["status"], in_at=st["in_at"], t1_at=st["t1_at"],
                         exit_at=st["exit_at"], exit=st["exit"], r=st["r"], stop_now=st["stop"], note=st["note"],
                         track=st["events"])
                changed |= before != (t["status"], len(t["track"]))
            if changed:
                self.save()

    def view(self, day=None):
        """Today's (or a day's) given trades, newest first, each with its whole log in time order."""
        day = day or self.now().strftime("%Y-%m-%d")
        rows = []
        for t in self.s["days"].get(day, []):
            log = sorted(t["log"] + (t.get("track") or []), key=lambda e: e[0])
            rows.append({k: t.get(k) for k in ("sym", "key", "side", "entry", "sl", "t1", "t2", "opt", "src", "score",
                                                "status", "listed", "note", "r", "exit", "stop_now")}
                        | {"given": _hm(t["given_at"]), "done": finished(t),
                           "log": [{"at": _hm(ts), "text": x} for ts, x in log]})
        rows.sort(key=lambda r: r["given"], reverse=True)
        return {"day": day, "days": sorted(self.s["days"], reverse=True), "rows": rows}
