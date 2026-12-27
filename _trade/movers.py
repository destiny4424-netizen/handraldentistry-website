"""The Market tab: what's moving among the liquid F&O stocks (about 200, the ones with futures).

  indices       NIFTY, BANK NIFTY, SENSEX
  breadth       how many F&O stocks are up, down or flat today
  gainers       top 15 by % change today            losers   bottom 15
  volume        volume shockers: today's volume against the 20-day average, adjusted for how much of the
                session has gone (2× or more)
  52-week       new 52-week highs and lows today, and stocks within 2% of them
  breakouts     15-minute opening-range breakouts: the first 15-minute candle (9:15-9:30) sets the range; a
                later 15-minute candle closing above its high (or below its low) is a breakout. Also closes
                beyond yesterday's high/low. With the time, how far beyond, and the candle's volume
  OI buildup    current-month futures: price and open interest against yesterday
                (long build-up, short build-up, short covering, long unwinding)
  sectors       average % change of each sector's F&O stocks

Prices come in one request per kind (Dhan quotes, up to 1,000 instruments). The 15-minute candles are read
every 15 minutes, 20 seconds after each candle closes (about a minute for all stocks); yesterday's futures OI
once a day.
"""
import math
import threading
import time
import traceback
from datetime import datetime, timedelta, timezone

from picks import sector_of                               # the scanner's sector list
import klb                                                 # the owner's HTF Key Level Breakout indicator
import klbauto                                             # the owner's HTF-KLB trade rules (the bot's, 1-hour lines)
import retest                                              # breakouts / golden crosses confirmed by a retest
import surge                                               # whole groups of stocks moving together on heavy volume

IST = timezone(timedelta(hours=5, minutes=30))
INDICES = ["NIFTY", "BANKNIFTY", "SENSEX"]        # the cards above the watchlist (owner: no FIN NIFTY, MIDCAP, VIX)
# "Good volume", the scanner's own liquidity rule: on average at least ₹200 crore and 5 lakh shares traded a day
# (last 20 sessions), and today at least 0.8x the usual volume for this time of day.
LIQ_DEFAULTS = {"min_turnover_cr": 200, "min_avg_lakh": 5, "min_rvol": 0.8}


def liquidity(daily, vol_today, frac, cfg):
    """turnover_cr, avg_lakh, rvol and good (None when there is no daily history to judge by)."""
    d = (daily or [])[-20:]
    if not d:
        return {"turnover_cr": None, "avg_lakh": None, "rvol": None, "liquid": None, "good": None}
    avg_v = sum(c["v"] for c in d) / len(d)
    turnover = sum(c["v"] * c["c"] for c in d) / len(d) / 1e7
    rvol = (vol_today / (avg_v * frac)) if avg_v and vol_today else None
    liquid = turnover >= cfg["min_turnover_cr"] and avg_v >= cfg["min_avg_lakh"] * 1e5
    good = liquid and (rvol is None or rvol >= cfg["min_rvol"])          # no volume yet (pre-open): judged on history
    return {"turnover_cr": round(turnover), "avg_lakh": round(avg_v / 1e5, 1), "rvol": round(rvol, 2) if rvol else None,
            "liquid": liquid, "good": good}
TOP = 15


def _rows(d):
    ks = ("timestamp", "open", "high", "low", "close", "volume")
    if not isinstance(d, dict) or not all(isinstance(d.get(k), list) for k in ks):
        return []
    oi = d.get("open_interest") if isinstance(d.get("open_interest"), list) else None
    out = [{"t": int(t), "o": float(o), "h": float(h), "l": float(l), "c": float(c), "v": float(v)}
           for t, o, h, l, c, v in zip(*(d[k] for k in ks))]
    if oi and len(oi) == len(out):
        for r, x in zip(out, oi):
            r["oi"] = float(x or 0)
    return out


def _date(t):
    return datetime.fromtimestamp(int(t), IST).strftime("%Y-%m-%d")


def fifteen(mins, t):
    """Today's 1-minute candles -> (closed 15-minute candles, [the one still forming] or []), on the 9:15 grid."""
    day = t.strftime("%Y-%m-%d")
    open_ts = int(t.replace(hour=9, minute=15, second=0, microsecond=0).timestamp())
    out = {}
    for c in mins:
        if _date(c["t"]) != day or not open_ts <= c["t"] < open_ts + 375 * 60:
            continue
        slot = open_ts + (c["t"] - open_ts) // 900 * 900
        x = out.get(slot)
        if x is None:
            out[slot] = dict(c, t=slot)
        else:
            x["h"], x["l"], x["c"], x["v"] = max(x["h"], c["h"]), min(x["l"], c["l"]), c["c"], x["v"] + c["v"]
    bars = [out[k] for k in sorted(out)]
    now_ts = t.timestamp()
    done = [c for c in bars if c["t"] + 900 <= now_ts - 15]
    form = [c for c in bars if c["t"] + 900 > now_ts - 15][-1:]
    return done, form


def buildup(pct, oi_pct):
    if oi_pct is None or abs(oi_pct) < 0.5 or abs(pct) < 0.2:
        return None
    if pct > 0:
        return "Long build-up" if oi_pct > 0 else "Short covering"
    return "Short build-up" if oi_pct > 0 else "Long unwinding"


def opening_range_breaks(candles, pdh=None, pdl=None):
    """Breakouts in one day's 15-minute candles (oldest first, all from the same day).
    The first candle is the opening range. Returns the first break up and the first break down."""
    if len(candles) < 2:
        return []
    orc = candles[0]
    avg_v = sum(c["v"] for c in candles) / len(candles) or 1
    out, done = [], set()
    for c in candles[1:]:
        t = datetime.fromtimestamp(c["t"], IST).strftime("%H:%M")
        tests = [("up", "15-min range high", orc["h"], c["c"] > orc["h"]),
                 ("down", "15-min range low", orc["l"], c["c"] < orc["l"])]
        if pdh:
            tests.append(("up", "Yesterday's high", pdh, c["c"] > pdh and c["o"] <= pdh))
        if pdl:
            tests.append(("down", "Yesterday's low", pdl, c["c"] < pdl and c["o"] >= pdl))
        for side, name, level, hit in tests:
            if hit and (side, name) not in done:
                done.add((side, name))
                out.append({"side": side, "level_name": name, "level": round(level, 2), "at": t,
                            "close": round(c["c"], 2), "beyond_pct": round(100 * (c["c"] - level) / level, 2),
                            "vol_x": round(c["v"] / avg_v, 1)})
    return out


def c15_liquidity(closed, day, cfg):
    """"Good volume" from the 15-minute candles alone (the earlier sessions in them, up to 12 days): average shares
    and rupees traded a day, and today's volume against the usual pace for this time of day. The same rule as
    LIQ_DEFAULTS (₹200 crore, 5 lakh shares, 0.8× today)."""
    by = {}
    for c in closed:
        by.setdefault(_date(c["t"]), []).append(c)
    prev = [v for d, v in by.items() if d < day and len(v) >= 10]           # whole sessions only
    today = by.get(day) or []
    if len(prev) < 3 or not today:
        return {"good": False, "rvol": None, "turnover_cr": None, "avg_lakh": None}
    avg_v = sum(sum(c["v"] for c in v) for v in prev) / len(prev)
    turnover = sum(sum(c["v"] * c["c"] for c in v) for v in prev) / len(prev) / 1e7
    # the same slots in earlier sessions: how much is usually traded by now
    slots = {_slot(c) for c in today}
    usual = sum(sum(c["v"] for c in v if _slot(c) in slots) for v in prev) / len(prev)
    rvol = sum(c["v"] for c in today) / usual if usual else None
    good = turnover >= cfg["min_turnover_cr"] and avg_v >= cfg["min_avg_lakh"] * 1e5 and (rvol or 0) >= cfg["min_rvol"]
    return {"good": good, "rvol": round(rvol, 2) if rvol else None, "turnover_cr": round(turnover), "avg_lakh": round(avg_v / 1e5, 1)}


def _slot(c):
    return ((c["t"] + 19800) % 86400 - 33300) // 900          # 15-minute slot of the session (0 = 9:15)


class SectorClock:
    """Each sector's average move from the previous session's close, AS OF a given candle time (so the track record
    of past sessions sees only what was known then). From the 15-minute candles of every stock in the scan."""

    def __init__(self, c15):
        self.stocks = {}                                # symbol -> {day: [(t, close), …]}, {day: previous close}
        for sym, (_k, closed) in c15.items():
            by = {}
            for c in closed:
                by.setdefault(_date(c["t"]), []).append((c["t"], c["c"]))
            days = sorted(by)
            prev = {d: by[days[n - 1]][-1][1] for n, d in enumerate(days) if n}
            self.stocks[sym] = (by, prev)
        self.cache = {}

    def at(self, t):
        """{sector: {"pct", "n", "up"}} as of candle time t (that candle's close)."""
        if t in self.cache:
            return self.cache[t]
        d = _date(t)
        agg = {}
        for sym, (by, prev) in self.stocks.items():
            bars, pc = by.get(d), prev.get(d)
            if not bars or not pc:
                continue
            px = None
            for bt, c in bars:
                if bt > t:
                    break
                px = c
            if px is None:
                continue
            sec = sector_of(sym)
            if sec == "Others":
                continue
            agg.setdefault(sec, []).append(100 * (px - pc) / pc)
        out = {sec: {"pct": round(sum(v) / len(v), 2), "n": len(v), "up": sum(1 for x in v if x > 0)}
               for sec, v in agg.items() if len(v) >= 2}
        self.cache[t] = out
        return out


SECTOR_MIN = 0.3                                        # % a sector must be moving the trade's way


def intraday_checks(closed, cross, trade, nifty15, live=True, sector=None):
    """What else a 15-minute breakout trade should have (shown as ✓ / ✗ on each row; None = can't tell):
      volume       the breakout candle traded 1.5× the usual for that time of day (earlier sessions)
      VWAP         buys close above the day's VWAP, sells below
      NIFTY        NIFTY is moving the same way today (its price then vs its open)
      daily trend  price on the right side of its average close of the last 5 sessions
      strong close the breakout candle closed in its top (bottom, for sells) 40%
      time         before 2 PM: late breakouts have little day left to reach the target
      sector       the stock's sector is moving the trade's way today (avg 0.3% or more), at that time
      not chased   price now is within 1R of the entry (live signals only)"""
    i, side = cross["i"], cross["dir"]
    b = closed[i]
    d = _date(b["t"])
    earlier = [c for c in closed if _date(c["t"]) < d and _slot(c) == _slot(b)]
    usual = sum(c["v"] for c in earlier) / len(earlier) if earlier else 0
    vol_x = b["v"] / usual if usual else None
    upto = [c for c in closed[:i + 1] if _date(c["t"]) == d]
    pv = sum(c["v"] for c in upto)
    vwap = sum((c["h"] + c["l"] + c["c"]) / 3 * c["v"] for c in upto) / pv if pv else None
    n_day = [c for c in nifty15 or [] if _date(c["t"]) == d and c["t"] <= b["t"]]
    n_move = (n_day[-1]["c"] - n_day[0]["o"]) if n_day else None
    closes = {}
    for c in closed:                                    # each earlier session's last close
        if _date(c["t"]) < d:
            closes[_date(c["t"])] = c["c"]
    prev = [closes[k] for k in sorted(closes)][-5:]
    avg5 = sum(prev) / len(prev) if len(prev) >= 3 else None
    rng = b["h"] - b["l"]
    pos = ((b["c"] - b["l"]) if side == 1 else (b["h"] - b["c"])) / rng if rng > 0 else None
    end = datetime.fromtimestamp(b["t"] + 900, IST).strftime("%H:%M")
    out = [
        {"name": f"Volume {math.floor(vol_x * 10) / 10:.1f}×" if vol_x else "Volume", "ok": (vol_x >= 1.5) if vol_x else None,
         "k": "vol", "x": vol_x},
        {"name": "VWAP", "ok": ((b["c"] - vwap) * side >= 0) if vwap else None, "k": "vwap"},
        {"name": "With NIFTY", "ok": (n_move * side >= 0) if n_move is not None else None, "k": "nifty"},
        {"name": "Daily trend", "ok": ((b["c"] - avg5) * side > 0) if avg5 else None, "k": "trend"},
        {"name": "Strong close", "ok": (pos >= 0.6) if pos is not None else None, "k": "close"},
        {"name": "Before 2 PM", "ok": end <= "14:00", "k": "time"},
        {"name": f"Sector {sector['pct']:+.1f}%" if sector else "Sector", "k": "sector",
         "ok": (sector["pct"] * side >= SECTOR_MIN) if sector else None},
    ]
    if trade and live:
        last = closed[-1]["c"]
        out.append({"name": "Not chased", "ok": (last - trade["entry"]) * side <= trade["risk"], "k": "chase"})
    return out


# The quality score (0-100) that ranks the HTF-KLB list. Weights: what decides whether a 15-minute breakout follows
# through. An unknown check (None) counts half. "Not chased" isn't in the score (it changes as price moves);
# a chased signal is marked instead. The list shows how each score band actually did over the past sessions.
# Owner, 27 Dec 2026: "HTF KLB trades should be only 3-4 best trades per day on either side". At most KLB_PER_SIDE
# signals a side a day become picks: in the order they come, each scoring KLB_PICK_MIN or more and not already chased.
# A pick stays a pick for the day; only picks ring the phone and reach the Best list.
KLB_PER_SIDE, KLB_PICK_MIN = 4, 60
SCORE_W = {"signal": 20, "vol": 20, "vwap": 7, "nifty": 15, "trend": 15, "close": 10, "time": 3, "sector": 10}   # 100 in all
BANDS = [("70+", 70, 101), ("50–69", 50, 70), ("under 50", 0, 50)]


def klb_score(checks, signal):
    sc = SCORE_W["signal"] if signal else 0
    for x in checks:
        w = SCORE_W.get(x.get("k"))
        if not w:
            continue
        if x["k"] == "vol":                             # volume: 1× -> 0, 3× or more -> full
            v = x.get("x")
            sc += w / 2 if v is None else w * max(0.0, min(1.0, (v - 1.0) / 2.0))
        elif x["ok"] is None:
            sc += w / 2
        elif x["ok"]:
            sc += w
    return int(round(sc))


def first_touch(closed, i, side, risk):
    """After the crossing candle, the same session: did price go 1R in favour before 1R against? True / False /
    None (neither by the close). A candle touching both counts as a loss."""
    d = _date(closed[i]["t"])
    entry = closed[i]["c"]
    for c in closed[i + 1:]:
        if _date(c["t"]) != d:
            break
        lose = c["l"] <= entry - risk if side == 1 else c["h"] >= entry + risk
        win = c["h"] >= entry + risk if side == 1 else c["l"] <= entry - risk
        if lose:
            return False
        if win:
            return True
    return None


class Movers:
    def __init__(self, dhan, instruments, now_fn, daily_fn, liq_fn=lambda: {}, quotes=None,
                 klb_opts_fn=lambda: {}, on_klb=lambda rows: None, on_retest=lambda rows: None,
                 on_surge=lambda rows: None):
        """daily_fn(): {symbol: daily candles (oldest first, completed days)} - the auto-trader's cache.
        liq_fn(): saved changes to LIQ_DEFAULTS."""
        self.D, self.INST, self.now, self.daily_fn, self.liq_fn = dhan, instruments, now_fn, daily_fn, liq_fn
        self.quotes = quotes if quotes is not None else {}       # the app's live quotes (a fallback for index cards)
        self.snap, self.snap_at = None, 0
        self.breaks, self.breaks_at, self.breaks_day = [], None, ""
        self.prev_oi, self.prev_oi_day = {}, ""
        self.lock = threading.Lock()
        self.job = ""
        self.klb_opts_fn, self.on_klb, self.on_retest = klb_opts_fn, on_klb, on_retest
        self.on_surge, self.surge_seen = on_surge, set()   # surges already alerted (group, side, day)
        self.retest = {"rows": [], "at": None, "day": ""}
        self.sectors = {"table": [], "picks": [], "at": None}
        self.retest_seen = set()                        # confirmations already alerted (symbol, day)
        self.c15 = {}                                   # symbol -> (key, closed 15-minute candles) from the last scan
        self.klb = {"rows": [], "at": None, "day": "", "stocks": 0}
        self.klb_seen = set()                           # stocks already alerted today (symbol, day)
        self.klb_picks = {"day": None, "BUY": [], "SELL": []}   # today's HTF-KLB picks a side, in the order given
        self.nifty15 = []                               # NIFTY's 15-minute candles, for the "with NIFTY" check
        self.scan_lock = threading.Lock()               # one candle scan at a time (the 15-minute one or "Scan now")
        self.live = {"rows": [], "at": None, "closes": None, "day": ""}   # Retest "Scan now": the candle still forming
        self.live_seen = set()                          # "confirming now" alerts already sent (symbol, day)

    def universe(self):
        out = {}
        today = self.now().strftime("%Y-%m-%d")
        for ul, futs in self.INST.futs.items():
            k = self.INST.under.get(ul)
            if not (k and k.startswith("NSE_EQ:")):
                continue
            fut = next((fk for exp, fk in futs if exp >= today), None)
            out[ul] = (k, fut)
        return out

    def src(self, sym, k, fk):
        """The contract the scans read for a stock (owner, 18 Dec 2026: "use index futures and stock futures instead of
        equity and index itself"): its nearest futures, else the stock when it has none. -> (key, seg, kind)."""
        for key in (fk, k):
            it = self.INST.get(key) if key else None
            if it:
                return key, it["seg"], it["kind"]
        return k, "NSE_EQ", "EQUITY"

    def nifty_src(self):
        """NIFTY's nearest futures for the "with NIFTY" check, else the index."""
        today = self.now().strftime("%Y-%m-%d")
        fk = next((k for exp, k in self.INST.futs.get("NIFTY", []) if exp >= today), None)
        return self.src("NIFTY", self.INST.under.get("NIFTY"), fk)

    def liq_cfg(self):
        return dict(LIQ_DEFAULTS, **(self.liq_fn() or {}))

    def fno_stocks(self):
        return {ul for ul in self.INST.futs if (self.INST.under.get(ul) or "").startswith("NSE_EQ:")}

    def liquidity_for(self, keys, quotes):
        """For watchlist rows: is it F&O, and is its volume good? Indices and F&O contracts always count."""
        daily = self.daily_fn() or {}
        fno = self.fno_stocks()
        cfg, frac = self.liq_cfg(), self.session_fraction()
        out = {}
        for k in keys:
            it = self.INST.get(k)
            if not it:
                continue
            if it["kind"] == "INDEX":
                out[k] = {"exempt": True, "good": True, "fno": False}
            elif it["kind"] != "EQUITY":
                out[k] = {"exempt": True, "good": True, "fno": True}
            else:
                is_fno = it["sym"] in fno
                vol = float((quotes.get(k) or {}).get("vol") or 0)
                lq = liquidity(daily.get(it["sym"]), vol, frac, cfg)
                lq["fno"] = is_fno
                lq["good"] = is_fno and lq["good"] is not False      # not F&O: never; no history yet: kept
                out[k] = lq
        return out

    def session_fraction(self):
        t = self.now()
        if t.weekday() >= 5:
            return 1.0
        m = (t.hour * 60 + t.minute) - (9 * 60 + 15)
        return 1.0 if m >= 375 or m < 0 else max(0.05, m / 375)

    # -- snapshot (gainers, losers, volume, 52-week, OI, sectors) -------------------------------------
    def snapshot(self, max_age=15):
        with self.lock:
            if self.snap and time.time() - self.snap_at < max_age:
                return self.snap
            try:
                self.snap = self._build()
                self.snap_at = time.time()
            except Exception as e:
                traceback.print_exc()
                if not self.snap:
                    return {"error": f"Couldn't read the market: {e}"}
            return self.snap

    def _build(self):
        uni = self.universe()
        eq = self.D.quote({"NSE_EQ": [k.split(":")[1] for k, _ in uni.values()]}, "quote")
        futs = [f.split(":")[1] for _, f in uni.values() if f]
        fq = self.D.quote({"NSE_FNO": futs}, "quote") if futs else {}
        idx_keys = [(n, self.INST.under.get(n)) for n in INDICES if self.INST.under.get(n)]
        iq = self.D.quote({"IDX_I": [k.split(":")[1] for _, k in idx_keys]}, "ohlc") if idx_keys else {}
        daily = self.daily_fn() or {}
        frac = self.session_fraction()
        cfg = self.liq_cfg()
        rows = []
        for sym, (k, fk) in uni.items():
            q = eq.get(tuple(k.split(":")))
            if not q or not q.get("last_price"):
                continue
            ltp = float(q["last_price"])
            o = q.get("ohlc") or {}
            prev = float(o.get("close") or 0)
            chg = float(q["net_change"]) if q.get("net_change") not in (None, "") else (ltp - prev if prev else 0)
            base = prev or (ltp - chg)
            pct = 100 * chg / base if base else 0
            vol = float(q.get("volume") or 0)
            d = daily.get(sym) or []
            lq = liquidity(d, vol, frac, cfg)
            rvol = lq["rvol"]
            yr = d[-250:]
            hi52 = max((c["h"] for c in yr), default=None)
            lo52 = min((c["l"] for c in yr), default=None)
            day_hi = max(float(o.get("high") or ltp), ltp)
            day_lo = min(float(o.get("low") or ltp), ltp)
            oi = oi_pct = None
            fpct = pct
            if fk:
                f = fq.get(tuple(fk.split(":"))) or {}
                oi = float(f.get("oi") or 0) or None
                p = self.prev_oi.get(fk)
                if oi and p:
                    oi_pct = round(100 * (oi - p) / p, 2)
                fl, fprev = float(f.get("last_price") or 0), float((f.get("ohlc") or {}).get("close") or 0)
                if fl and fprev:                           # build-up: the futures' own price change with its OI
                    fpct = 100 * (fl - fprev) / fprev
            rows.append({"sym": sym, "key": k, "fut": fk, "sector": sector_of(sym), "ltp": round(ltp, 2),
                         "pct": round(pct, 2), "chg": round(chg, 2), "vol": vol,
                         "rvol": round(rvol, 2) if rvol else None,
                         "hi52": round(hi52, 2) if hi52 else None, "lo52": round(lo52, 2) if lo52 else None,
                         "new_high": bool(hi52 and day_hi >= hi52), "new_low": bool(lo52 and day_lo <= lo52),
                         "from_high_pct": round(100 * (ltp - hi52) / hi52, 2) if hi52 else None,
                         "from_low_pct": round(100 * (ltp - lo52) / lo52, 2) if lo52 else None,
                         "oi": oi, "oi_pct": oi_pct, "buildup": buildup(fpct, oi_pct),
                         "turnover_cr": lq["turnover_cr"], "good": lq["good"]})
        by_pct = sorted(rows, key=lambda r: -r["pct"])
        good = [r for r in rows if r["good"] is not False]           # unknown (no history yet) stays in
        good_syms = {r["sym"] for r in good}
        by_pct_good = [r for r in by_pct if r["good"] is not False]
        highs = sorted([r for r in rows if r["from_high_pct"] is not None and (r["new_high"] or r["from_high_pct"] >= -2)],
                       key=lambda r: -(r["from_high_pct"] or -99))
        lows = sorted([r for r in rows if r["from_low_pct"] is not None and (r["new_low"] or r["from_low_pct"] <= 2)],
                      key=lambda r: r["from_low_pct"] or 99)
        sectors = {}
        for r in rows:
            sectors.setdefault(r["sector"], []).append(r["pct"])
        idx = []
        for n, k in idx_keys:
            q = iq.get(tuple(k.split(":"))) or {}
            ltp = float(q.get("last_price") or 0)
            prev = float((q.get("ohlc") or {}).get("close") or 0)
            if not ltp:                                    # after the close Dhan can send 0: use what we know
                ltp = float((self.quotes.get(k) or {}).get("ltp") or 0) or prev
            if not ltp:
                continue
            idx.append({"name": n, "key": k, "ltp": round(ltp, 2), "chg": round(ltp - prev, 2) if prev else None,
                        "pct": round(100 * (ltp - prev) / prev, 2) if prev and ltp else None})
        build = {}
        for r in rows:
            if r["buildup"]:
                build.setdefault(r["buildup"], []).append(r)
        for v in build.values():
            v.sort(key=lambda r: -abs(r["oi_pct"] or 0))
        return {
            "at": self.now().strftime("%H:%M:%S"), "count": len(rows), "indices": idx,
            "breadth": {"up": sum(1 for r in rows if r["pct"] > 0.05), "down": sum(1 for r in rows if r["pct"] < -0.05),
                        "flat": sum(1 for r in rows if -0.05 <= r["pct"] <= 0.05)},
            "gainers": by_pct_good[:TOP], "losers": by_pct_good[::-1][:TOP],
            "gainers_all": by_pct[:TOP], "losers_all": by_pct[::-1][:TOP],
            "volume": sorted([r for r in rows if (r["rvol"] or 0) >= 2 and r["good"] is not False], key=lambda r: -r["rvol"])[:TOP],
            "volume_all": sorted([r for r in rows if (r["rvol"] or 0) >= 2], key=lambda r: -r["rvol"])[:TOP],
            "highs": [r for r in highs if r["sym"] in good_syms][:TOP], "highs_all": highs[:TOP],
            "lows": [r for r in lows if r["sym"] in good_syms][:TOP], "lows_all": lows[:TOP],
            "buildup": {k: v[:10] for k, v in build.items()},
            "sectors": sorted([{"name": s, "pct": round(sum(v) / len(v), 2), "n": len(v),
                                "up": sum(1 for x in v if x > 0)} for s, v in sectors.items() if s != "Others"],
                              key=lambda s: -s["pct"]),
            "breakouts": [b for b in self.breaks if b["sym"] in good_syms], "breakouts_all": self.breaks,
            "breakouts_at": self.breaks_at,
            "liq": cfg, "good_count": len(good), "low_volume": sorted(r["sym"] for r in rows if r["good"] is False),
            "daily_ready": bool(daily), "oi_ready": bool(self.prev_oi), "job": self.job,
        }

    # -- background: 15-minute breakouts and yesterday's OI --------------------------------------------
    def load_prev_oi(self):
        day = self.now().strftime("%Y-%m-%d")
        if self.prev_oi_day == day and self.prev_oi:
            return
        frm = (self.now() - timedelta(days=10)).strftime("%Y-%m-%d")
        out = {}
        uni = self.universe()
        for i, (sym, (_, fk)) in enumerate(uni.items()):
            if not fk:
                continue
            self.job = f"Yesterday's futures OI {i + 1}/{len(uni)}"
            try:
                d = self.D.call("POST", "/charts/historical", {
                    "securityId": fk.split(":")[1], "exchangeSegment": "NSE_FNO", "instrument": "FUTSTK",
                    "expiryCode": 0, "oi": True, "fromDate": frm, "toDate": day})
            except Exception:
                continue
            done = [c for c in _rows(d) if _date(c["t"]) < day and c.get("oi")]
            if done:
                out[fk] = done[-1]["oi"]
        self.prev_oi, self.prev_oi_day = out, day
        self.job = ""
        self.snap_at = 0

    def scan_breakouts(self):
        t = self.now()
        daily = self.daily_fn() or {}
        found = []
        uni = self.universe()
        nk, nseg, nkind = self.nifty_src() if self.INST and self.INST.under.get("NIFTY") else (None, None, None)
        if nk:                                          # one more request: NIFTY's direction for the checks (futures)
            try:
                self.nifty15 = [c for c in _rows(self.D.intraday(nk.split(":")[1], nseg, nkind, "15",
                                                                 (t - timedelta(days=12)).strftime("%Y-%m-%d 09:15:00"),
                                                                 t.strftime("%Y-%m-%d %H:%M:%S"))) if c["t"] + 900 <= t.timestamp() - 15]
            except Exception:
                self.nifty15 = []
        for i, (sym, (k0, fk)) in enumerate(uni.items()):
            self.job = f"15-minute candles {i + 1}/{len(uni)}"
            k, seg, kind = self.src(sym, k0, fk)          # the stock's futures
            try:
                rows = _rows(self.D.intraday(k.split(":")[1], seg, kind, "15",     # 20 days: 4h ATR, 200 EMA
                                             (t - timedelta(days=20)).strftime("%Y-%m-%d 09:15:00"),
                                             t.strftime("%Y-%m-%d %H:%M:%S")))
            except Exception:
                continue
            closed = [c for c in rows if c["t"] + 900 <= t.timestamp() - 15]
            if not closed:
                continue
            self.c15[sym] = (k, closed)
            last_day = _date(closed[-1]["t"])                    # today, or the last session before it
            day = [c for c in closed if _date(c["t"]) == last_day]
            if k == k0:                                    # no futures: the stock's own daily history
                d = [c for c in daily.get(sym) or [] if _date(c["t"]) < last_day]
                pdh, pdl = (d[-1]["h"], d[-1]["l"]) if d else (None, None)
            else:                                          # futures: the previous session from its own candles
                prev = [c for c in closed if _date(c["t"]) < last_day]
                pd_ = [c for c in prev if _date(c["t"]) == _date(prev[-1]["t"])] if prev else []
                pdh, pdl = (max(c["h"] for c in pd_), min(c["l"] for c in pd_)) if pd_ else (None, None)
            for b in opening_range_breaks(day, pdh, pdl):
                found.append(dict(b, sym=sym, key=k, sector=sector_of(sym), day=last_day))
        found.sort(key=lambda b: (b["at"], -abs(b["beyond_pct"])), reverse=True)
        self.breaks, self.breaks_at = found, t.strftime("%H:%M")
        self.breaks_day = t.strftime("%Y-%m-%d")
        try:
            self.run_klb(alert=True)
        except Exception:
            traceback.print_exc()
        self.job = ""
        self.snap_at = 0

    # -- the owner's HTF Key Level Breakout on every F&O stock (15-minute chart, 1-hour key levels, the bot's rules) ----
    def run_klb(self, alert=False):
        """Today's HTF-KLB list, one row per stock (owner: a stock given at 9:30 isn't given again), good-volume
        stocks only. A stock's row is its first signal of the day or, before one, its first crossing of the green
        (1h high) or red (1h low) line. Each row carries the intraday checks for a 15-minute trade.
        Owner, 22 Dec 2026: 1-hour lines, and the bot's rules (klbauto.screen): the candle after the setup stays wholly
        clear of the line, stop at its low (high), target 1:2, stop to cost at 1:1."""
        opts = klb.clean_opts(self.klb_opts_fn() or {})
        opts["htf"] = "60"                                # owner, 22 Dec 2026: 1-hour lines
        cfg = self.liq_cfg()
        rows, day, thin, past = [], "", [], []
        rt_rows = []
        clock = SectorClock(self.c15)
        sec_at = lambda sym, t: clock.at(t).get(sector_of(sym))
        for sym, (k, closed) in list(self.c15.items()):
            d = _date(closed[-1]["t"])
            liq = c15_liquidity(closed, d, cfg)
            if not liq["good"]:
                thin.append(sym)
                continue
            ev = retest.best(retest.scan(closed))         # break -> retest -> confirm (or fake-out) today
            if ev:
                sx = sec_at(sym, ev.get("confirm_t") or ev["break_t"])
                ev["with_sector"] = None if not sx else sx["pct"] * ev["dir"] >= SECTOR_MIN
                rt_rows.append(dict(ev, sym=sym, key=k, side="BUY" if ev["dir"] == 1 else "SELL", day=d, rvol=liq["rvol"],
                                    sector=sector_of(sym), at=datetime.fromtimestamp((ev.get("confirm_t") or ev.get("fail_t") or
                                                                                      ev.get("retest_t") or ev["break_t"]) + 900, IST).strftime("%H:%M"),
                                    broke=datetime.fromtimestamp(ev["break_t"] + 900, IST).strftime("%H:%M")))
            res = klbauto.screen(closed)
            by_i = {tr["i"]: tr for tr in res["trades"]}
            # the track record: each earlier session's row for this stock, scored the same way, and what happened next
            atr15 = klb.atr(closed)
            by_day = {}
            for x in res["crosses"]:
                xd = _date(x["t"])
                if xd != d:
                    by_day.setdefault(xd, []).append(x)
            for xs in by_day.values():
                x = next((y for y in xs if y["why"] == "signal"), xs[0])
                tx = by_i.get(x["i"]) if x["why"] == "signal" else None
                a = tx["risk"] if tx else (1.5 * atr15[x["i"]] if atr15[x["i"]] else None)   # 1R: the trade's stop
                if not a:
                    continue
                won = first_touch(closed, x["i"], x["dir"], a)
                if won is not None:
                    past.append((klb_score(intraday_checks(closed, x, None, self.nifty15, live=False,
                                                           sector=sec_at(sym, x["t"])), x["why"] == "signal"), won))
            today = [c for c in res["crosses"] if _date(c["t"]) == d]
            if not today:
                continue
            c = next((x for x in today if x["why"] == "signal"), today[0])          # one row per stock a day
            tr = by_i.get(c["i"]) if c["why"] == "signal" else None
            row = {"sym": sym, "key": k, "side": "BUY" if c["dir"] == 1 else "SELL", "t": c["t"],
                   "at": datetime.fromtimestamp(c["t"] + 900, IST).strftime("%H:%M"), "level": round(c["level"], 2),
                   "close": round(c["close"], 2), "why": c["why"], "sector": sector_of(sym), "day": d,
                   "rvol": liq["rvol"], "turnover_cr": liq["turnover_cr"]}
            if tr:
                row.update(signal=True, entry=round(tr["entry"], 2), sl=round(tr["stop"], 2), tgt=round(tr["tgt"], 2),
                           rr=round(tr["rr"], 2), status=tr.get("status") or "OPEN",
                           r=round(tr["r"], 2) if tr.get("r") is not None else None)
            row["checks"] = intraday_checks(closed, c, tr, self.nifty15, sector=sec_at(sym, c["t"]))
            row["score"] = klb_score(row["checks"], bool(tr))
            row["chased"] = any(x.get("k") == "chase" and x["ok"] is False for x in row["checks"])
            row["strong"] = bool(tr) and all(x["ok"] for x in row["checks"] if x["ok"] is not None)
            for x in row["checks"]:
                x.pop("x", None)
            rows.append(row)
            day = max(day, d)
        rows = [r for r in rows if r["day"] == day]
        rows.sort(key=lambda r: (r["score"] - (15 if r.get("chased") else 0), r["t"]), reverse=True)   # best first
        self.pick_klb(rows, day)
        track = []
        for name, lo, hi in BANDS:
            got = [w for sc, w in past if lo <= sc < hi]
            track.append({"band": name, "n": len(got), "won": sum(got),
                          "pct": round(100 * sum(got) / len(got)) if got else None})
        self.klb = {"rows": rows, "at": self.now().strftime("%H:%M"), "day": day, "stocks": len(self.c15),
                    "thin": len(thin), "opts": dict(klb.DEFAULTS, **dict(opts, htf="60")), "liq": cfg, "track": track,
                    "rules": "bot", "picks": {"BUY": len(self.klb_picks.get("BUY") or []), "SELL": len(self.klb_picks.get("SELL") or []),
                                              "max": KLB_PER_SIDE, "min_score": KLB_PICK_MIN},
                    "sessions": max((len({_date(c["t"]) for c in cl}) - 1 for _k, cl in self.c15.values()), default=0)}
        rt_day = max((r["day"] for r in rt_rows), default="")
        rt_rows = [r for r in rt_rows if r["day"] == rt_day]
        rt_rows.sort(key=lambda r: (retest.RANK[r["status"]], not r.get("with_sector"),
                                    -(r.get("confirm_t") or r.get("retest_t") or r["break_t"])))
        # sector rotation: today's sectors strongest first, and the best setup in the 3 strongest (buys) and 3 weakest (sells)
        last_t = max((cl[-1]["t"] for _k, cl in self.c15.values() if cl), default=0)
        table = sorted(({"name": k, **v} for k, v in clock.at(last_t).items()), key=lambda x: -x["pct"])
        picks = []
        for sec, side in [(x, "BUY") for x in table[:3] if x["pct"] > 0] + [(x, "SELL") for x in table[::-1][:3] if x["pct"] < 0]:
            cand = ([("retest", r) for r in rt_rows if r["sector"] == sec["name"] and r["side"] == side and r["status"] == "confirmed"] +
                    [("klb", r) for r in rows if r["sector"] == sec["name"] and r["side"] == side and r["score"] >= 50] +
                    [("retest", r) for r in rt_rows if r["sector"] == sec["name"] and r["side"] == side and r["status"] in ("retesting", "waiting")])
            if cand:
                src, r = cand[0]
                picks.append({"sector": sec["name"], "pct": sec["pct"], "side": side, "src": src, "sym": r["sym"], "key": r["key"],
                              "what": (f"{r['name']} {r['level']:,.2f}: {r['status']}" if src == "retest" else
                                       f"HTF-KLB score {r['score']}" + (" · signal" if r.get("signal") else "")),
                              "entry": r.get("entry"), "sl": r.get("sl"), "tgt": r.get("tgt")})
            else:
                picks.append({"sector": sec["name"], "pct": sec["pct"], "side": side, "src": None})
        try:
            surges = surge.find(self.c15, sector_of)
        except Exception:
            traceback.print_exc()
            surges = []
        self.sectors = {"table": table, "picks": picks, "surges": surges, "at": self.now().strftime("%H:%M")}
        if alert:
            new = [g for g in surges if (g["group"], g["side"], g["day"]) not in self.surge_seen]
            for g in surges:
                self.surge_seen.add((g["group"], g["side"], g["day"]))   # once a group and direction a day
            if new:
                self.on_surge(new)
        self.retest = {"rows": rt_rows, "at": self.now().strftime("%H:%M"), "day": rt_day,
                       "counts": {s: sum(1 for r in rt_rows if r["status"] == s) for s in retest.RANK}}
        if alert:
            fresh = self.now().timestamp() - 20 * 60
            new = [r for r in rt_rows if r["status"] == "confirmed" and r["confirm_t"] + 900 >= fresh
                   and (r["sym"], r["day"]) not in self.retest_seen]
            for r in rt_rows:
                if r["status"] == "confirmed":
                    self.retest_seen.add((r["sym"], r["day"]))   # once a stock a day
            if new:
                self.on_retest(new)
        if alert:
            fresh = self.now().timestamp() - 20 * 60     # only the candle that just closed: no backlog after a restart
            new = [r for r in rows if r.get("pick") and r["t"] + 900 >= fresh and (r["sym"], r["day"]) not in self.klb_seen]
            for r in rows:
                if r.get("signal"):
                    self.klb_seen.add((r["sym"], r["day"]))   # once a stock a day
            if new:
                self.on_klb(new)
        return self.klb

    def pick_klb(self, rows, day):
        """Mark today's best HTF-KLB signals: at most KLB_PER_SIDE a side, in the order they came (a later, better
        one can't take an earlier pick's place), each scoring KLB_PICK_MIN+ and not chased when it came. Sets
        row["pick"] = its number on its side (1-4)."""
        p = self.klb_picks
        if p.get("day") != day:
            p.clear()
            p.update(day=day, BUY=[], SELL=[])
        fresh = self.now().timestamp() - 20 * 60
        for r in sorted((r for r in rows if r.get("signal")), key=lambda r: (r["t"], -r["score"])):
            got = p.setdefault(r["side"], [])
            if r["sym"] in got or len(got) >= KLB_PER_SIDE or r["score"] < KLB_PICK_MIN:
                continue
            if r.get("chased") and r["t"] + 900 >= fresh:      # chased is about now: it counts only for a new signal
                continue
            got.append(r["sym"])
        for r in rows:
            got = p.get(r["side"]) or []
            if r.get("signal") and r["sym"] in got:
                r["pick"] = got.index(r["sym"]) + 1
            else:
                r.pop("pick", None)

    # -- Retest "Scan now": today's candles fetched afresh, the one still forming included ---------------------
    def scan_now(self):
        """Between the 15-minute scans: refetch today's candles for the good-volume stocks, take in any candle that
        closed since the last scan (alerts as usual), and check the candle still forming as if it closed now.
        What only the forming candle shows is kept apart in self.live: it's final only when that candle closes."""
        if not self.scan_lock.acquire(blocking=False):
            return False
        try:
            t = self.now()
            cfg = self.liq_cfg()
            today = t.strftime("%Y-%m-%d")
            syms = [(sym, k, closed) for sym, (k, closed) in list(self.c15.items())
                    if c15_liquidity(closed, _date(closed[-1]["t"]), cfg)["good"]]
            live, forming_t = [], None
            for i, (sym, k, closed) in enumerate(syms):
                self.job = f"Scan now: today's candles {i + 1}/{len(syms)}"
                try:                                     # 1-minute candles: the forming 15 minutes are in them for sure
                    it = (self.INST.get(k) if self.INST else None) or {"seg": "NSE_EQ", "kind": "EQUITY"}
                    mins = _rows(self.D.intraday(k.split(":")[1], it["seg"], it["kind"], "1",
                                                 today + " 09:15:00", t.strftime("%Y-%m-%d %H:%M:%S")))
                except Exception:
                    continue
                done, form = fifteen(mins, t)
                if not done and not form:
                    continue
                if done:                                 # the closed candles: yesterday's and older stay, today's afresh
                    closed = [c for c in closed if _date(c["t"]) != today] + done
                    self.c15[sym] = (k, closed)
                if not form:
                    continue
                f = form[0]
                forming_t = f["t"]
                ev = retest.best([e for e in retest.scan(closed + [f])
                                  if f["t"] in (e.get("confirm_t"), e.get("retest_t"), e.get("fail_t"), e["break_t"])])
                if not ev:
                    continue
                at_close = datetime.fromtimestamp(f["t"] + 900, IST).strftime("%H:%M")
                live.append(dict(ev, sym=sym, key=k, side="BUY" if ev["dir"] == 1 else "SELL", day=today,
                                 sector=sector_of(sym), live=True, at=t.strftime("%H:%M"), closes=at_close, ltp=f["c"],
                                 broke=datetime.fromtimestamp(ev["break_t"] + 900, IST).strftime("%H:%M")))
            live.sort(key=lambda r: (retest.RANK[r["status"]], r["sym"]))
            self.live = {"rows": live, "at": t.strftime("%H:%M"), "day": today,
                         "closes": datetime.fromtimestamp(forming_t + 900, IST).strftime("%H:%M") if forming_t else None}
            try:
                self.run_klb(alert=True)                 # candles that closed since the last scan: the usual list and alerts
            except Exception:
                traceback.print_exc()
            new = [r for r in live if r["status"] == "confirmed" and (r["sym"], today) not in self.live_seen
                   and (r["sym"], today) not in self.retest_seen]     # already confirmed on a closed candle: alerted then
            for r in new:
                self.live_seen.add((r["sym"], today))    # once a stock a day; the closed-candle alert still follows
            try:
                if new:
                    self.on_retest(new)
            except Exception:
                traceback.print_exc()
            self.snap_at = 0
            return True
        finally:
            self.job = ""
            self.scan_lock.release()

    def loop(self, ready):
        """Background thread: OI once a day, breakouts every 15 minutes in market hours (and once at start)."""
        last_slot = None
        time.sleep(20)
        while True:
            try:
                if ready():
                    t = self.now()
                    if not self.prev_oi or (t.hour, t.minute) >= (8, 30):
                        self.load_prev_oi()              # once a day (it keeps the day it loaded)
                    slot = (t.strftime("%Y-%m-%d"), (t.hour * 60 + t.minute - 15) // 15)
                    market = t.weekday() < 5 and (9, 30) <= (t.hour, t.minute) <= (15, 45)
                    if (last_slot is None) or (market and slot != last_slot and t.second >= 20):
                        last_slot = slot
                        with self.scan_lock:
                            self.scan_breakouts()
            except Exception:
                traceback.print_exc()
                self.job = ""
            time.sleep(20)
