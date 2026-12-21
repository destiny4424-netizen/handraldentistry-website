"""HTF-KLB intraday bot: the owner's stock-selection setup (20 Dec 2026), the only setup the auto-trader takes.

The owner's words: "after 10-12 min of market opening ... if nifty is 0.5% positive go for top gainers and vice versa
that too only with good liquidity stocks of fno, then go for sector search which has highest gains or loss, then go
for particular stock which is about to cross green line or already crossed for long trade and vice versa, the next
5 min candle has to be ... green or red depending upon the trade to be taken, stoploss will be last candle's low or
high depending upon the direction of trade, target will be 1:2 and if target reaches 1:1 shift stoploss cost to cost".
The owner's answers: paper first (live only after typing LIVE after the close), one lot of the stock's ATM call (long)
or put (short), at most 2 trades a day, and while NIFTY is inside ±0.5% keep checking until it leaves that band.

How it reads that:
  * From 9:25 every tick looks at NIFTY's change from yesterday's close: +0.5% or more -> longs, -0.5% or less ->
    shorts, in between -> wait (and check again).
  * After each 5-minute candle: the leading sector (highest average % of its F&O stocks for longs, lowest for shorts),
    then the top gainers (losers) with good volume in that sector; the second sector too when the first has none.
  * For each, 5-minute candles of its futures (the owner's choice for the scans) with the HTF-KLB lines: green =
    the previous hourly candle's high, red = its low (klb.py's automatic HTF for a 5-minute chart).
  * The setup candle closes at most NEAR below the green line ("about to cross") or above it with the crossing at most
    FRESH candles old ("already crossed"); the next candle must be wholly clear of the line (owner, 22 Dec 2026: "it means
    green or red line": its low above the green line, whatever its colour): buy then, stop at that
    candle's low, target 2R, stop to cost at 1R, out at 15:15. Shorts are the mirror (red line, red candle, high).
  * Stop, cost and target are watched on the stock's futures price; the trade itself is 1 lot of the ATM option.
"""
import json
import os
import threading
import time
import traceback
from datetime import datetime, timedelta, timezone

import klb

IST = timezone(timedelta(hours=5, minutes=30))
START = (9, 25)              # 10 minutes after the open
LAST_ENTRY = (14, 30)        # no new trades after this
SQUARE_OFF = (15, 15)
NIFTY_MOVE = 0.5             # % from yesterday's close that sets the day's side
NEAR = 0.3                   # % below the green line (above the red) that counts as "about to cross"
FRESH = 3                    # candles above the line before the setup candle that still count as "just crossed"
MIN_RISK, MAX_RISK = 0.1, 1.5   # % of price: a stop closer or further than this isn't taken
MAX_TRADES = 2
CANDIDATES = 6               # stocks checked after each candle
HTF = "60"


def r2(x):
    return round(float(x), 2)


def ist(ts):
    return datetime.fromtimestamp(int(ts), IST)


def lines(bars):
    """For each bar: (green, red) = the high and low of the hourly candle before the one it is in."""
    out, prev, cur, k_cur = [], None, None, None
    for b in bars:
        k = klb.bucket(b["t"], HTF)
        if k != k_cur:
            prev, cur, k_cur = cur, [b["h"], b["l"]], k
        else:
            cur[0], cur[1] = max(cur[0], b["h"]), min(cur[1], b["l"])
        out.append((prev[0], prev[1]) if prev else (None, None))
    return out


def find_entry(bars, side, lv=None, i=None):
    """The newest closed 5-minute candle (or candle i, with lines(bars) given as lv) as the confirmation candle.
    -> signal dict, or (None, why)."""
    i = len(bars) - 1 if i is None else i
    if i < 2:
        return None, "not enough candles yet"
    day = ist(bars[i]["t"]).date()
    if ist(bars[i - 1]["t"]).date() != day:
        return None, "waiting for the day's second candle"
    lv = lv or lines(bars)
    c, p = bars[i], bars[i - 1]
    if lv[i - 1][0] is None:
        return None, "no hourly candle yet"
    long = side == "long"
    line_p = lv[i - 1][0] if long else lv[i - 1][1]
    line_c = lv[i][0] if long else lv[i][1]

    def beyond(b, ln):
        return b["c"] > ln if long else b["c"] < ln

    # the setup candle: about to cross, or crossed in the last FRESH candles
    if beyond(p, line_p):
        run = 0
        j = i - 1
        while j >= 0 and ist(bars[j]["t"]).date() == day and beyond(bars[j], line_p):
            run += 1
            j -= 1
        if run > FRESH:
            return None, f"crossed the {'green' if long else 'red'} line {run} candles ago (too late)"
    else:
        gap = 100 * ((line_p - p["c"]) if long else (p["c"] - line_p)) / line_p
        if gap > NEAR:
            return None, f"{gap:.2f}% from the {'green' if long else 'red'} line"
    # the confirmation candle
    if long and not c["l"] > line_c:
        return None, "next candle didn't stay wholly above the green line"
    if not long and not c["h"] < line_c:
        return None, "next candle didn't stay wholly below the red line"
    entry = c["c"]
    stop = c["l"] if long else c["h"]
    risk = abs(entry - stop)
    rp = 100 * risk / entry
    if rp < MIN_RISK:
        return None, f"stop only {rp:.2f}% away"
    if rp > MAX_RISK:
        return None, f"stop {rp:.2f}% away (more than {MAX_RISK}%)"
    return {"side": side, "line": r2(line_c), "entry": r2(entry), "stop": r2(stop), "risk": r2(risk),
            "candle": ist(c["t"]).strftime("%H:%M"), "setup": ist(p["t"]).strftime("%H:%M")}, ""


def pick(snap, side):
    """The leading sector's top movers with good volume (the second sector when the first has none).
    snap: {"sectors": [{name, pct}], "gainers"/"losers": [{sym, pct, sector, good}]} -> (sector, rows)."""
    long = side == "long"
    secs = [s for s in (snap.get("sectors") or []) if (s["pct"] > 0 if long else s["pct"] < 0)]
    secs = sorted(secs, key=lambda s: -s["pct"] if long else s["pct"])
    movers = [r for r in (snap.get("gainers") if long else snap.get("losers")) or []
              if r.get("good") is not False and (r["pct"] > 0 if long else r["pct"] < 0)]
    for s in secs[:2]:
        rows = [r for r in movers if r.get("sector") == s["name"]]
        if rows:
            return s, rows[:CANDIDATES]
    return (secs[0] if secs else None), []


def follow(bars, side, entry, stop, step=300):
    """A trade from its entry candle on: the candles after it (same day). Stop first when a candle touches both.
    step: the candles' length in seconds. -> (exit price, why, time, moved to cost)."""
    long = side == "long"
    risk = abs(entry - stop)
    t1 = entry + risk if long else entry - risk
    tgt = entry + 2 * risk if long else entry - 2 * risk
    sl, cost = stop, False
    for b in bars:
        hm = ist(b["t"] + step)
        if (b["l"] <= sl) if long else (b["h"] >= sl):
            return sl, ("stop at cost" if cost else "stop"), hm.strftime("%H:%M"), cost
        if (b["h"] >= tgt) if long else (b["l"] <= tgt):
            return tgt, "target 1:2", hm.strftime("%H:%M"), cost
        if not cost and ((b["h"] >= t1) if long else (b["l"] <= t1)):
            cost, sl = True, entry
        if (hm.hour, hm.minute) >= SQUARE_OFF:
            return b["c"], "15:15 square-off", hm.strftime("%H:%M"), cost
    if bars:
        return bars[-1]["c"], "day's last candle", ist(bars[-1]["t"] + step).strftime("%H:%M"), cost
    return entry, "no candles after the entry", "", cost


FEE_PCT = 0.0472                 # a side, as the HTF-KLB indicator counts it (the Screener's R is after it)
STATUS = {"target 1:2": "TARGET", "stop": "STOPPED", "stop at cost": "COST", "15:15 square-off": "SQUARED OFF",
          "day's last candle": "OPEN", "no candles after the entry": "OPEN"}


def screen(bars, step=900):
    """The same rules for the Screener's HTF-KLB list (owner, 22 Dec 2026: "go for 1 hour in both bot and screener",
    and the bot's plan): every stock, every day in the candles, on its own (no NIFTY / sector gate: the list shows
    those as checks). Shaped like klb.compute(): {"crosses", "trades"}.
      crosses  every candle closing past the green (red) line it opened inside, with why it isn't a trade yet, plus
               each confirmation candle as a "signal" (i = that candle)
      trades   one a side a stock a day, entries up to 14:30: entry, stop0 / stop (at cost after 1:1), tgt (1:2), rr,
               r (after costs; None while open), status TARGET / STOPPED / COST / SQUARED OFF / OPEN"""
    lv = lines(bars)
    crosses, trades, done = [], [], set()
    last_day = ist(bars[-1]["t"]).date() if bars else None
    for i, b in enumerate(bars):
        g, r_ = lv[i]
        if g is None:
            continue
        d = ist(b["t"]).date()
        for side, dr, ln in (("long", 1, g), ("short", -1, r_)):
            if (dr == 1 and b["c"] > ln >= b["o"]) or (dr == -1 and b["c"] < ln <= b["o"]):
                nxt = find_entry(bars, side, lv, i + 1)[1] if i + 1 < len(bars) and ist(bars[i + 1]["t"]).date() == d else ""
                crosses.append({"i": i, "t": b["t"], "dir": dr, "level": ln, "close": b["c"],
                                "why": (nxt if nxt else "waiting for the next candle to stay clear of the line")
                                if (d, dr) not in done else "already traded this side today"})
            if (d, dr) in done or (ist(b["t"] + step).hour, ist(b["t"] + step).minute) > LAST_ENTRY:
                continue
            sig, _why = find_entry(bars, side, lv, i)
            if not sig:
                continue
            done.add((d, dr))
            after = [x for x in bars[i + 1:] if ist(x["t"]).date() == d]
            ex, how, _at, cost = follow(after, side, sig["entry"], sig["stop"], step)
            risk = sig["risk"] or 1e-9
            fee_r = 2 * FEE_PCT / 100 * sig["entry"] / risk
            st = STATUS.get(how, how)
            if st == "OPEN" and d != last_day:
                st = "SQUARED OFF"                       # a past day whose candles stop early
            tr = {"i": i, "t": b["t"], "dir": dr, "entry": sig["entry"], "stop0": sig["stop"],
                  "stop": sig["entry"] if cost else sig["stop"], "tgt": r2(sig["entry"] + dr * 2 * risk), "risk": risk,
                  "rr": 2.0, "level": sig["line"], "status": st,
                  "r": None if st == "OPEN" else round((ex - sig["entry"]) * dr / risk - fee_r, 2)}
            trades.append(tr)
            crosses.append({"i": i, "t": b["t"], "dir": dr, "level": sig["line"], "close": b["c"], "why": "signal"})
    crosses.sort(key=lambda x: (x["i"], x["why"] != "signal"))
    return {"crosses": crosses, "trades": trades, "htf": HTF}


def replay_day(day, data, nifty, good_fn=lambda sym, day, vol, frac: None, lots=None):
    """One session of the setup on past candles. data: sym -> (sector, 5-minute bars oldest first, several days);
    nifty: NIFTY's 5-minute bars. good_fn: is the stock's volume good by then (None = no history, kept).
    -> {day, nifty_open, side, sector, scans, trades}."""
    import bisect
    lots = lots or {}

    def split(bars):
        today = [b for b in bars if ist(b["t"]).strftime("%Y-%m-%d") == day]
        before = [b for b in bars if ist(b["t"]).strftime("%Y-%m-%d") < day]
        return before, today

    nb, nt = split(nifty)
    out = {"day": day, "side": None, "nifty": None, "sector": None, "trades": [], "notes": []}
    if not nt or not nb:
        out["notes"].append("No NIFTY candles for this day (holiday, or too far back)." if not nt else
                            "No NIFTY candles before this day.")
        return out
    nprev = nb[-1]["c"]
    stocks = {}
    for sym, (sec, bars) in data.items():
        before, today = split(bars)
        if today and before:
            stocks[sym] = (sec, before[-1]["c"], today, bars, [b["t"] for b in bars])
    traded, open_ = set(), []
    first_side = None
    for nbar in nt:
        ce = nbar["t"] + 300
        hm = ist(ce)
        if not (START <= (hm.hour, hm.minute) < LAST_ENTRY):
            continue
        npct = 100 * (nbar["c"] - nprev) / nprev
        side = "long" if npct >= NIFTY_MOVE else "short" if npct <= -NIFTY_MOVE else None
        if side and not first_side:
            first_side = side
            out["side"], out["nifty"], out["side_at"] = side, r2(npct), hm.strftime("%H:%M")
        if not side or len(out["trades"]) >= MAX_TRADES:
            continue
        frac = max(0.05, min(1.0, ((hm.hour * 60 + hm.minute) - 555) / 375))
        rows, secs = [], {}
        for sym, (sec, prev, today, bars, ts) in stocks.items():
            done = [b for b in today if b["t"] + 300 <= ce]
            if not done:
                continue
            pct = 100 * (done[-1]["c"] - prev) / prev
            vol = sum(b.get("v", 0) for b in done)
            rows.append({"sym": sym, "pct": round(pct, 2), "sector": sec, "good": good_fn(sym, day, vol, frac)})
            if sec != "Others":
                secs.setdefault(sec, []).append(pct)
        good = sorted([r for r in rows if r["good"] is not False], key=lambda r: -r["pct"])
        snap = {"sectors": [{"name": k, "pct": round(sum(v) / len(v), 2)} for k, v in secs.items()],
                "gainers": good[:15], "losers": good[::-1][:15]}
        sec, cands = pick(snap, side)
        for r in cands:
            if len(out["trades"]) >= MAX_TRADES:
                break
            if r["sym"] in traded:
                continue
            _, _, _, bars, ts = stocks[r["sym"]]
            k = bisect.bisect_right(ts, ce - 300)            # candles closed by ce
            sig, why = find_entry(bars[:k], side)
            if not sig:
                continue
            traded.add(r["sym"])
            ex, how, at, cost = follow(bars[k:], side, sig["entry"], sig["stop"])
            risk = abs(sig["entry"] - sig["stop"])
            moved = (ex - sig["entry"]) if side == "long" else (sig["entry"] - ex)
            lot = lots.get(r["sym"]) or 0
            est = 0.5 * moved * lot                                       # an ATM option moves about half as much
            out["trades"].append(dict(sig, sym=r["sym"], sector=sec["name"] if sec else "", sector_pct=sec["pct"] if sec else None,
                                      stock_pct=r["pct"], nifty=r2(npct), at=hm.strftime("%H:%M"), exit=r2(ex), why=how,
                                      exit_at=at, cost=cost, r=round(moved / risk, 2) if risk else 0,
                                      points=r2(moved), lot=lot, option_est=r2(est - (40 if lot else 0)),
                                      option=("CE" if side == "long" else "PE")))
            out["sector"] = out["sector"] or ({"name": sec["name"], "pct": sec["pct"]} if sec else None)
    if not first_side:
        last = 100 * (nt[-1]["c"] - nprev) / nprev
        out["nifty"] = r2(last)
        out["notes"].append(f"NIFTY never moved ±{NIFTY_MOVE}% between 9:25 and 2:30: no trades.")
    elif not out["trades"]:
        out["notes"].append("No stock in the leading sector gave the entry.")
    return out


def option_costs(buy, sell):
    """Rough charges for a bought option, in rupees: brokerage 20 a side, STT 0.1% of the sale, exchange and the rest."""
    return 40 + 0.001 * sell + 0.0006 * (buy + sell)


class KlbAuto:
    def __init__(self, data_dir, dhan, instruments, quotes, now_fn, movers, audit=lambda *a, **k: None, demo=False,
                 place_fn=None, net_fn=None, notify_fn=None):
        self.path = os.path.join(data_dir, "klbauto.json")
        self.D, self.INST, self.QUOTES, self.now, self.M = dhan, instruments, quotes, now_fn, movers
        self.audit, self.demo, self.place_fn, self.net_fn = audit, demo, place_fn, net_fn
        self.notify_fn = notify_fn               # phone alerts (owner, 22 Dec 2026: "give alert after these parameters meet")
        self.lock = threading.RLock()
        self.s = self._load()
        self.bt_path = os.path.join(data_dir, "klbauto-backtest.json")
        self.job = {"running": False, "msg": ""}
        try:
            self.bt = json.load(open(self.bt_path))
        except (OSError, ValueError):
            self.bt = None

    # -- state
    def _load(self):
        try:
            s = json.load(open(self.path))
        except (OSError, ValueError):
            s = {}
        s.setdefault("mode", "paper")
        s.setdefault("armed", True)          # owner: start (on paper) from the next session
        for k in ("positions", "closed", "log"):
            s.setdefault(k, [])
        s.setdefault("today", {})
        return s

    def save(self):
        with self.lock:
            tmp = self.path + ".tmp"
            with open(tmp, "w") as f:
                json.dump(self.s, f, indent=1)
            os.replace(tmp, self.path)

    def log(self, msg, kind="info"):
        self.s["log"].insert(0, {"at": self.now().strftime("%d %b %H:%M"), "msg": msg, "kind": kind})
        del self.s["log"][300:]
        self.audit("klb_" + kind, msg=msg, mode=self.s["mode"])

    def alert(self, title, lines, sym):
        """A phone alert (kind klbbot). Never lets an alert problem stop the bot."""
        if not self.notify_fn:
            return
        try:
            self.notify_fn(title, "\n".join(x for x in lines if x), sym)
        except Exception:
            traceback.print_exc()

    def setup_lines(self, sym, sig, sec):
        long = sig["side"] == "long"
        td = self.day_state()
        return [f"NIFTY {td.get('nifty'):+.2f}% · {sec['name']} {'leading' if long else 'weakest'} sector {sec['pct']:+.2f}%"
                if sec and td.get("nifty") is not None else "",
                f"{sig['candle']} candle wholly {'above the green' if long else 'below the red'} line {sig['line']:,.2f}"
                f" (setup candle {sig['setup']})"]

    @staticmethod
    def market_open(t):
        return t.weekday() < 5 and (9, 15) <= (t.hour, t.minute) < (15, 30)

    def day_state(self):
        d = self.now().strftime("%Y-%m-%d")
        if self.s["today"].get("day") != d:
            self.s["today"] = {"day": d, "side": None, "nifty": None, "trades": 0, "syms": [], "slot": None,
                               "watch": [], "sector": None, "checked": None}
        return self.s["today"]

    # -- controls
    def arm(self, on):
        with self.lock:
            self.s["armed"] = bool(on)
            self.log("HTF-KLB bot started" if on else "HTF-KLB bot paused: no new trades (open ones are still watched)")
            self.save()
        return ""

    def set_mode(self, mode, confirm=""):
        if mode not in ("paper", "live"):
            return "Unknown mode"
        if mode == "live":
            if self.market_open(self.now()):
                return "Switch to live after the close."
            if self.demo:
                return "Not on the demo account."
            if confirm != "LIVE":
                return "Type LIVE to confirm."
        with self.lock:
            if self.s["positions"] and mode != self.s["mode"]:
                return "Wait until the bot's open trades are closed."
            self.s["mode"] = mode
            self.log(f"HTF-KLB mode: {mode.upper()}", "warn" if mode == "live" else "info")
            self.save()
        return ""

    def close_all(self, reason="closed from the app"):
        with self.lock:
            for p in list(self.s["positions"]):
                self._exit(p, reason)
            self.s["armed"] = False
            self.save()
        return ""

    def watch_keys(self):
        return [k for p in self.s["positions"] for k in (p["src"], p["opt"])]

    # -- data
    def ltp(self, key):
        q = self.QUOTES.get(key)
        if q and time.time() - q.get("t", 0) < 30 and q.get("ltp"):
            return float(q["ltp"])
        seg, sid = key.split(":")
        try:
            got = self.D.quote({seg: [sid]}, "ltp")
        except Exception:
            return None
        v = got.get((seg, sid)) or {}
        return float(v.get("last_price") or 0) or None

    def nifty_pct(self, snap):
        for x in (snap or {}).get("indices") or []:
            if x.get("name") == "NIFTY" and x.get("pct") is not None:
                return float(x["pct"])
        return None

    def candles(self, sym, k, fk):
        key, seg, kind = self.M.src(sym, k, fk)
        t = self.now()
        d = self.D.intraday(key.split(":")[1], seg, kind, "5", (t - timedelta(days=6)).strftime("%Y-%m-%d 09:15:00"),
                            t.strftime("%Y-%m-%d %H:%M:%S"))
        rows = _rows(d)
        return key, [c for c in rows if c["t"] + 300 <= t.timestamp() - 5]

    def candidates(self, snap, side):
        return pick(snap, side)

    def option_for(self, sym, side, spot):
        exps = self.INST.chain_info(sym, self.now()) if hasattr(self.INST, "chain_info") else []
        today = self.now().date()
        exps = [e for e in exps if (datetime.strptime(e, "%Y-%m-%d").date() - today).days >= 2] or exps
        if not exps:
            return None
        chain = self.INST.chain_keys(sym, exps[0])
        typ = "CE" if side == "long" else "PE"
        strikes = sorted({s for (s, o) in chain if o == typ}, key=lambda s: abs(s - spot))
        if not strikes:
            return None
        key = chain[(strikes[0], typ)]
        it = self.INST.get(key) or {}
        return {"key": key, "strike": strikes[0], "type": typ, "expiry": exps[0], "lot": int(it.get("lot") or 1),
                "name": it.get("name") or f"{sym} {strikes[0]:g} {typ}"}

    # -- the day
    def tick(self):
        """Called every ~20 s with the auto-trader."""
        t = self.now()
        hm = (t.hour, t.minute)
        try:
            with self.lock:
                if self.s["positions"]:
                    self.monitor()
                if t.weekday() >= 5 or not self.s["armed"]:
                    return
                if START <= hm < LAST_ENTRY:
                    self.scan()
        except Exception as e:
            traceback.print_exc()
            self.log(f"Problem: {e}", "error")
        finally:
            self.save()

    def scan(self):
        td = self.day_state()
        t = self.now()
        snap = self.M.snapshot(max_age=30) if self.M else None
        pct = self.nifty_pct(snap)
        if pct is None:
            return
        td["nifty"] = r2(pct)
        side = "long" if pct >= NIFTY_MOVE else "short" if pct <= -NIFTY_MOVE else None
        if side != td["side"]:
            if side:
                self.log(f"NIFTY {pct:+.2f}%: looking for {'longs (top gainers)' if side == 'long' else 'shorts (top losers)'}.")
            elif td["side"]:
                self.log(f"NIFTY back to {pct:+.2f}% (inside ±{NIFTY_MOVE}%): no new trades until it leaves that band.")
            td["side"] = side
        if not side:
            return
        if td["trades"] >= MAX_TRADES:
            return
        slot = (t.hour * 60 + t.minute) // 5                 # once per 5-minute candle, a few seconds after it closes
        if td["slot"] == slot or t.second < 5 and t.minute % 5 == 0:
            return
        td["slot"] = slot
        sec, rows = self.candidates(snap, side)
        td["sector"] = {"name": sec["name"], "pct": sec["pct"]} if sec else None
        watch = []
        uni = self.M.universe()
        for r in rows:
            if td["trades"] >= MAX_TRADES:
                break
            sym = r["sym"]
            if sym in td["syms"] or any(p["sym"] == sym for p in self.s["positions"]):
                watch.append({"sym": sym, "pct": r["pct"], "why": "already traded today"})
                continue
            k, fk = uni.get(sym, (r.get("key"), r.get("fut")))
            try:
                src, bars = self.candles(sym, k, fk)
            except Exception as e:
                watch.append({"sym": sym, "pct": r["pct"], "why": f"no candles ({e})"})
                continue
            sig, why = find_entry(bars, side)
            if not sig:
                watch.append({"sym": sym, "pct": r["pct"], "why": why})
                continue
            watch.append({"sym": sym, "pct": r["pct"], "why": f"entry at {sig['candle']} candle"})
            self.enter(sym, k, src, sig, sec)
        td["watch"] = watch
        td["checked"] = t.strftime("%H:%M")

    def enter(self, sym, k, src, sig, sec):
        td = self.day_state()
        spot = self.ltp(k) or sig["entry"]
        o = self.option_for(sym, sig["side"], spot)
        skipped = lambda why: self.alert(f"HTF-KLB {sym}: setup met, not taken", self.setup_lines(sym, sig, sec) + [
            f"Entry {sig['entry']:,.2f} · SL {sig['stop']:,.2f} · Target {sig['entry'] + 2 * (sig['entry'] - sig['stop']):,.2f} (1:2)",
            f"Not taken: {why}"], sym)
        if not o:
            self.log(f"{sym}: setup at {sig['entry']}, but no {('call' if sig['side'] == 'long' else 'put')} options found.", "warn")
            skipped(f"no {'call' if sig['side'] == 'long' else 'put'} options found")
            return
        prem = self.ltp(o["key"])
        if not prem:
            self.log(f"{sym}: setup, but no price for {o['name']}; skipped.", "warn")
            skipped(f"no price for {o['name']}")
            return
        now_px = self.ltp(src) or sig["entry"]
        long = sig["side"] == "long"
        entry = now_px
        risk = (entry - sig["stop"]) if long else (sig["stop"] - entry)
        if risk <= 0:
            self.log(f"{sym}: price {now_px} is already past the stop {sig['stop']}; skipped.")
            skipped(f"price {now_px:,.2f} is already past the stop")
            return
        p = {"sym": sym, "side": sig["side"], "src": src, "opt": o["key"], "opt_name": o["name"], "lot": o["lot"],
             "qty": o["lot"], "strike": o["strike"], "expiry": o["expiry"], "line": sig["line"],
             "entry": r2(entry), "sl": sig["stop"], "first_sl": sig["stop"], "risk": r2(risk),
             "t1": r2(entry + risk if long else entry - risk), "target": r2(entry + 2 * risk if long else entry - 2 * risk),
             "cost": False, "prem_in": r2(prem), "ltp": r2(entry), "prem": r2(prem), "mode": self.s["mode"],
             "opened": self.now().strftime("%Y-%m-%d %H:%M"), "candle": sig["candle"],
             "sector": sec["name"] if sec else "", "order": None, "status": "open"}
        if p["mode"] == "live":
            code, r = self.place_fn({"key": o["key"], "side": "BUY", "product": "INTRADAY", "type": "MARKET",
                                     "qty": o["lot"], "bot": "klb"})
            oid = _oid(r) if code == 200 else None
            if not oid:
                self.log(f"{sym}: Dhan refused the buy of {o['name']}: {r.get('error') or r}", "error")
                return
            p["order"] = oid
            p["status"] = "buying"
        td["trades"] += 1
        td["syms"].append(sym)
        self.s["positions"].append(p)
        self.log(f"{'LIVE' if p['mode'] == 'live' else 'Paper'} BUY {o['name']} ×{o['lot']} @ ₹{prem:,.2f}: {sym} "
                 f"{'long' if long else 'short'} at {entry:,.2f} ({sig['candle']} candle wholly {'above' if long else 'below'} "
                 f"the {'green' if long else 'red'} line {sig['line']:,.2f}), stop {sig['stop']:,.2f}, target {p['target']:,.2f}.")
        self.alert(f"{'▲ LONG' if long else '▼ SHORT'} {sym} · HTF-KLB ({'LIVE' if p['mode'] == 'live' else 'paper'})",
                   [f"BUY {o['name']} ×{o['lot']} · ~₹{prem:,.2f}"] + self.setup_lines(sym, sig, sec) + [
                    f"Entry {entry:,.2f} · SL {sig['stop']:,.2f} (candle {'low' if long else 'high'}) · Target {p['target']:,.2f} (1:2)",
                    f"At 1:1 ({p['t1']:,.2f}) the stop moves to cost"], sym)

    def monitor(self):
        t = self.now()
        late = (t.hour, t.minute) >= SQUARE_OFF or not self.market_open(t)
        for p in list(self.s["positions"]):
            if p["mode"] == "live" and p["status"] == "buying":
                self._check_fill(p)
                if p not in self.s["positions"] or p["status"] == "buying":
                    continue
            prem = self.ltp(p["opt"])
            if prem:
                p["prem"] = r2(prem)
            px = self.ltp(p["src"])
            if late:
                self._exit(p, "15:15 square-off")
                continue
            if not px:
                continue
            p["ltp"] = r2(px)
            long = p["side"] == "long"
            if (px <= p["sl"]) if long else (px >= p["sl"]):
                self._exit(p, "stop at cost" if p["cost"] else "stop")
            elif (px >= p["target"]) if long else (px <= p["target"]):
                self._exit(p, "target 1:2")
            elif not p["cost"] and ((px >= p["t1"]) if long else (px <= p["t1"])):
                p["cost"] = True
                p["sl"] = p["entry"]
                self.log(f"{p['sym']}: 1:1 reached at {px:,.2f}. Stop moved to cost {p['entry']:,.2f}.")
                self.alert(f"HTF-KLB {p['sym']}: 1:1 reached, stop to cost",
                           [f"{p['sym']} {px:,.2f} · stop now {p['entry']:,.2f} (cost) · target {p['target']:,.2f}",
                            f"{p['opt_name']} ~₹{p.get('prem') or p['prem_in']:,.2f}"], p["sym"])

    def _check_fill(self, p):
        try:
            o = self.D.order(p["order"])
        except Exception:
            return
        st = o.get("orderStatus")
        if st == "TRADED":
            p["prem_in"] = r2(float(o.get("averageTradedPrice") or p["prem_in"]))
            p["status"] = "open"
            self.log(f"LIVE bought {p['opt_name']} ×{p['qty']} @ ₹{p['prem_in']:,.2f} (order #{p['order']}).")
        elif st in ("REJECTED", "CANCELLED", "EXPIRED"):
            self.s["positions"].remove(p)
            self.log(f"{p['sym']}: the buy of {p['opt_name']} was {st.lower()}"
                     f"{(' (' + o['omsErrorDescription'] + ')') if o.get('omsErrorDescription') else ''}.", "warn")

    def _exit(self, p, why):
        prem = self.ltp(p["opt"]) or p.get("prem") or p["prem_in"]
        if p["mode"] == "live":
            if p["status"] == "buying":
                try:
                    self.D.cancel_order(p["order"])
                except Exception:
                    pass
                self.s["positions"].remove(p)
                self.log(f"{p['sym']}: buy order cancelled ({why}).", "warn")
                return
            held = self.net_fn(p["opt"]) if self.net_fn else p["qty"]
            if held <= 0:
                why += " (already closed outside the bot)"
            else:
                code, r = self.place_fn({"key": p["opt"], "side": "SELL", "product": "INTRADAY", "type": "MARKET",
                                         "qty": min(held, p["qty"]), "bot": "klb"})
                if code != 200:
                    self.log(f"{p['sym']}: Dhan refused the sell of {p['opt_name']}: {r.get('error') or r}. "
                             f"Sell it by hand.", "error")
                    return
                p["exit_order"] = _oid(r)
        gross = (prem - p["prem_in"]) * p["qty"]
        costs = option_costs(p["prem_in"] * p["qty"], prem * p["qty"])
        long = p["side"] == "long"
        exit_px = p.get("ltp") or p["entry"]
        moved = (exit_px - p["entry"]) if long else (p["entry"] - exit_px)
        t = {k: p[k] for k in ("sym", "side", "opt_name", "qty", "entry", "first_sl", "target", "prem_in", "mode",
                                "opened", "sector", "line")}
        t.update(exit=r2(exit_px), prem_out=r2(prem), why=why, closed=self.now().strftime("%Y-%m-%d %H:%M"),
                 gross=r2(gross), costs=r2(costs), net=r2(gross - costs), r=round(moved / p["risk"], 2) if p["risk"] else 0)
        self.s["closed"].insert(0, t)
        del self.s["closed"][500:]
        self.s["positions"].remove(p)
        self.log(f"{'LIVE' if p['mode'] == 'live' else 'Paper'} SELL {p['opt_name']} ×{p['qty']} @ ₹{prem:,.2f} ({why}): "
                 f"{'+' if t['net'] >= 0 else '−'}₹{abs(t['net']):,.0f} after costs, {t['r']}R on the stock.",
                 "info" if t["net"] >= 0 else "warn")
        self.alert(f"HTF-KLB {p['sym']}: out, {why}",
                   [f"{'LIVE' if p['mode'] == 'live' else 'Paper'} SELL {p['opt_name']} ×{p['qty']} @ ₹{prem:,.2f}",
                    f"{p['sym']} {exit_px:,.2f} · {t['r']:+}R on the stock · "
                    f"{'+' if t['net'] >= 0 else '−'}₹{abs(t['net']):,.0f} after costs"], p["sym"])

    # -- day-wise backtest
    def sessions(self, day=None, last=None):
        t = self.now()
        if day:
            try:
                d = datetime.strptime(day, "%Y-%m-%d").date()
            except ValueError:
                return None, "Pick a date."
            if d > t.date():
                return None, "That day hasn't happened yet."
            if d.weekday() >= 5:
                return None, "That's a weekend: the market was closed."
            if (t.date() - d).days > 85:
                return None, "Pick a day in the last 85 days (Dhan keeps 5-minute candles in 90-day windows)."
            return [d.strftime("%Y-%m-%d")], ""
        n = max(1, min(20, int(last or 5)))
        d = t.date() if (t.hour, t.minute) >= (15, 30) else t.date() - timedelta(days=1)
        out = []
        while len(out) < n:
            if d.weekday() < 5:
                out.append(d.strftime("%Y-%m-%d"))
            d -= timedelta(days=1)
        return out[::-1], ""

    def start_backtest(self, day=None, last=None):
        if self.job["running"]:
            return "The backtest is already running."
        days, err = self.sessions(day, last)
        if err:
            return err
        self.job = {"running": True, "msg": "starting"}
        threading.Thread(target=self.run_backtest, args=(days,), daemon=True).start()
        return ""

    def run_backtest(self, days):
        try:
            from movers import liquidity
            from picks import sector_of
            first = datetime.strptime(days[0], "%Y-%m-%d")
            frm = (first - timedelta(days=7)).strftime("%Y-%m-%d 09:15:00")
            to = days[-1] + " 15:30:00"
            nk = self.INST.under.get("NIFTY")
            if not nk:
                raise ValueError("NIFTY isn't in the instrument list yet")
            self.job["msg"] = "NIFTY candles"
            nifty = _rows(self.D.intraday(nk.split(":")[1], "IDX_I", "INDEX", "5", frm, to))
            uni = self.M.universe()
            daily = self.M.daily_fn() or {}
            cfg = self.M.liq_cfg()
            data, lots = {}, {}
            for i, (sym, (k, fk)) in enumerate(sorted(uni.items())):
                self.job["msg"] = f"5-minute candles {i + 1}/{len(uni)}"
                key, seg, kind = self.M.src(sym, k, fk)
                try:
                    bars = _rows(self.D.intraday(key.split(":")[1], seg, kind, "5", frm, to))
                except Exception:
                    continue
                if bars:
                    data[sym] = (sector_of(sym), bars)
                    lots[sym] = int((self.INST.get(fk) or {}).get("lot") or 0) if fk else 0

            def good(sym, day, vol, frac):
                d = [c for c in daily.get(sym) or [] if ist(c["t"]).strftime("%Y-%m-%d") < day]
                return liquidity(d, vol, frac, cfg)["good"] if d else None

            res = []
            for j, d in enumerate(days):
                self.job["msg"] = f"replaying {d} ({j + 1}/{len(days)})"
                res.append(replay_day(d, data, nifty, good, lots))
            trades = [x for r in res for x in r["trades"]]
            wins = sum(1 for x in trades if x["r"] > 0)
            self.bt = {"days": res[::-1], "ran_at": self.now().strftime("%d %b %H:%M"), "stocks": len(data),
                       "summary": {"days": len(res), "trades": len(trades), "won": wins,
                                   "r": round(sum(x["r"] for x in trades), 2),
                                   "option_est": r2(sum(x["option_est"] for x in trades))}}
            with open(self.bt_path, "w") as f:
                json.dump(self.bt, f)
            self.job = {"running": False, "msg": ""}
        except Exception as e:
            traceback.print_exc()
            self.job = {"running": False, "msg": f"Backtest failed: {e}"}

    def view(self):
        td = self.day_state()
        closed = [t for t in self.s["closed"] if t["mode"] == self.s["mode"]]
        wins = sum(1 for t in closed if t["net"] > 0)
        return {"mode": self.s["mode"], "armed": self.s["armed"], "today": td, "positions": self.s["positions"],
                "closed": self.s["closed"][:40], "log": self.s["log"][:60], "demo": self.demo,
                "backtest": self.bt, "job": self.job,
                "locked": self.market_open(self.now()),
                "summary": {"trades": len(closed), "net": r2(sum(t["net"] for t in closed)),
                            "win_rate": round(100 * wins / len(closed), 1) if closed else 0},
                "rules": {"start": "%d:%02d" % START, "last_entry": "%d:%02d" % LAST_ENTRY, "nifty": NIFTY_MOVE,
                          "near": NEAR, "fresh": FRESH, "max_trades": MAX_TRADES, "square_off": "%d:%02d" % SQUARE_OFF}}


def _oid(r):
    if not isinstance(r, dict):
        return None
    if r.get("orderId"):
        return str(r["orderId"])
    for x in r.get("orders") or []:
        if isinstance(x, dict) and x.get("orderId"):
            return str(x["orderId"])
    return None


def _rows(d):
    ks = ("timestamp", "open", "high", "low", "close")
    if not isinstance(d, dict) or not all(isinstance(d.get(k), list) for k in ks):
        return []
    return [{"t": int(t), "o": float(o), "h": float(h), "l": float(l), "c": float(c)}
            for t, o, h, l, c in zip(*(d[k] for k in ks))]
