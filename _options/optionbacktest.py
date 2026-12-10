"""Backtest of the NIFTY Options Lab setups over past trading days, on real option prices.

Data: Dhan's "expired options" API (POST /charts/rollingoption). For the nearest weekly expiry it returns
5-minute candles of the strikes ATM-10 ... ATM+10 (calls and puts) with each candle's strike, open interest,
IV and NIFTY spot. Rebuilt into one small option chain per 5-minute bar, that is enough to:
  - find each morning's call wall / put wall / max pain from open interest at 9:30, exactly like the live page
    (only the 21 strikes around ATM are available, about ±500 points: plenty for a weekly);
  - trade the four wall setups bar by bar on NIFTY's 5-minute closes, buying the same strike the live plan
    would and pricing entry and exit from that strike's real candles;
  - sell the three hedged spreads each morning and follow them to expiry.

Rules replayed (same functions as the live plans, optionlab.buy_setups / spread_legs). The buys use the
intraday walls (biggest OI within one day's expected move of NIFTY at 9:30) and targets no further than
that move; the spreads use the weekly walls (biggest OI anywhere in the window).
  Buys, from 9:30 to 14:30, at most one trade per setup per day, closed by 15:15:
    bounce     NIFTY closes inside the put-wall zone (wall ± buffer), then closes back above wall + buffer -> buy CE
    reject     mirror at the call wall -> buy PE
    breakout   a 5-min close above call wall + buffer (crossing from below) -> buy CE
    breakdown  a 5-min close below put wall - buffer (crossing from above) -> buy PE
    Exit on a 5-min close past the stop level, at the target, or at 15:15.
    "open target" variant: the stop never moves and there is no target; out on the stop or at 15:15.
    "read" variant (what the live alerts and paper accounts use): open target, and each candle after entry is read
    (exitread.py); out on the first sign the move is over, else the fixed stop or 15:15.
    "time stop" variant: also exit after 20 minutes if NIFTY hasn't moved one buffer in your favour.
  Spreads, sold at 9:30 every day for the nearest expiry, held to expiry; exit early on a 5-min close past
    the sold strike, or when 65% of the credit is in hand. Settled at intrinsic value on expiry.

Results are per 1 lot, after brokerage, STT, exchange charges, GST, stamp duty and 1 point of slippage.
Not modelled: partial bookings, queueing for fills, gaps between bars, lot-size changes (today's lot is used).
"""
import gzip
import json
import math
import random
from datetime import date, datetime, timedelta, timezone

import events
import exitread
import optionlab as ol

IST = timezone(timedelta(hours=5, minutes=30))
LABELS = ["ATM"] + [f"ATM{'+' if i > 0 else '-'}{abs(i)}" for i in range(-10, 11) if i]
FIELDS = ["open", "high", "low", "close", "iv", "volume", "strike", "oi", "spot"]
CHUNK_DAYS = 25                        # days per request (kept under Dhan's 30-day limit)
LEVELS_AT = 9 * 60 + 25                # walls read from the 9:25 candle (closed 9:30): first 15 minutes done
LAST_ENTRY = 14 * 60 + 30
# Expiry day (the option bought expires this afternoon; the live rule, calm=True): it loses value every hour and swings
# hard, so new entries stop earlier and a trade that doesn't move must not sit there decaying.
EXPIRY_LAST = 13 * 60 + 25     # last entry on the candle closing 13:30 (not 14:35)
EXPIRY_IDLE = 20               # minutes: out if the index hasn't moved one buffer its way by then ("expiry time stop")
SQUARE_OFF = 15 * 60 + 15


# ── Fetching ──────────────────────────────────────────────────────────────────────────────────
NEAREST = 1     # rollingoption counts expiries from 1 (1 = nearest); it refuses 0 with "expiryCode is required"


# Dhan doesn't say which field it dislikes ("Missing required fields, bad values"), and its own library's example differs
# from the obvious request in the instrument name and the types of interval and securityId. So the first request of a run
# tries these forms in turn, keeps the first one Dhan accepts and remembers it (format.json next to the downloads).
VARIANTS = [
    {"instrument": "OPTIDX", "interval": str, "securityId": int},
    {"instrument": "OPTIDX", "interval": int, "securityId": int},
    {"instrument": "OPTIDX", "interval": str, "securityId": str},
    {"instrument": "INDEX", "interval": int, "securityId": int},      # as in Dhan's Python library example
    {"instrument": "INDEX", "interval": str, "securityId": int},
    {"instrument": "INDEX", "interval": str, "securityId": str},
]


def request_body(sid, label, kind, start, end, interval=5, cycle="WEEK", variant=0):
    """cycle: "WEEK" (NIFTY) or "MONTH" (BANK NIFTY); expiryCode NEAREST = the nearest expiry of that cycle."""
    v = VARIANTS[variant]
    return {"exchangeSegment": "NSE_FNO", "interval": v["interval"](interval), "securityId": v["securityId"](sid),
            "instrument": v["instrument"], "expiryFlag": cycle, "expiryCode": NEAREST, "strike": label,
            "drvOptionType": "CALL" if kind == "CE" else "PUT", "requiredData": FIELDS,
            "fromDate": start.isoformat(), "toDate": end.isoformat()}


def find_variant(post, sid, window, cycle, cache_dir=None):
    """The request form Dhan accepts: the remembered one, else try each with one ATM call request.
    Raises RefusedError listing every form and Dhan's answer if none is accepted."""
    f = cache_dir / "format.json" if cache_dir else None
    if f and f.exists():
        try:
            return int(json.loads(f.read_text())["variant"])
        except (OSError, ValueError, KeyError):
            pass
    tried = []
    for i in range(len(VARIANTS)):
        try:
            parse_rolling(post(request_body(sid, "ATM", "CE", window[0], window[1], cycle=cycle, variant=i)))
        except FormatError:
            raise
        except Exception as e:                             # noqa: BLE001
            if getattr(e, "fatal", False):
                raise
            v = VARIANTS[i]
            tried.append(f"[{v['instrument']}, interval as {v['interval'].__name__}, securityId as {v['securityId'].__name__}] {e}")
            continue
        if f:
            cache_dir.mkdir(parents=True, exist_ok=True)
            f.write_text(json.dumps({"variant": i, "body": {k: (v.__name__ if callable(v) else v) for k, v in VARIANTS[i].items()}}))
        return i
    raise RefusedError("Dhan refused every request form tried: " + " | ".join(tried))


class FormatError(ValueError):
    pass


class RefusedError(ValueError):
    """Dhan refused every request so far: stop instead of sending hundreds more that will fail the same way."""


GIVE_UP_AFTER = 6               # refusals in a row, with nothing received yet, before stopping


def parse_rolling(resp):
    """Candles from one rollingoption reply, as [{t, c, oi, iv, k, spot}]. Accepts the arrays at data,
    data.ce / data.pe (any case) or data.call / data.put. Raises FormatError if the reply has none."""
    d = resp.get("data", resp) if isinstance(resp, dict) else None
    if not isinstance(d, dict):
        raise FormatError(f"reply has no data object (got {type(d).__name__})")
    block = None
    for key, val in d.items():
        if isinstance(val, dict) and key.lower() in ("ce", "pe", "call", "put") and isinstance(val.get("close"), list):
            block = val
            break
    if block is None and isinstance(d.get("close"), list):
        block = d
    if block is None:
        if all(v in (None, {}, []) for v in d.values()):
            return []                                     # no candles in this window (holidays, far back)
        raise FormatError("couldn't find candle arrays; keys were " + ", ".join(
            f"{k}:{type(v).__name__}" + (f"[{','.join(list(v)[:12])}]" if isinstance(v, dict) else "") for k, v in d.items()))
    ts = block.get("timestamp") or block.get("start_Time") or block.get("time") or []
    n = len(block["close"])
    col = lambda name: block.get(name) if isinstance(block.get(name), list) and len(block[name]) == n else [None] * n
    out = []
    for t, c, oi, iv, k, sp in zip(ts, block["close"], col("oi"), col("iv"), col("strike"), col("spot")):
        if t is None or c is None or k is None or sp is None:
            continue
        t = int(t)
        if t > 1e12:
            t //= 1000
        iv = float(iv) if iv is not None else None
        if iv is not None and 0 < iv < 1.5:               # a fraction, not a percentage
            iv *= 100
        out.append({"t": t, "c": float(c), "oi": float(oi or 0), "iv": iv, "k": float(k), "spot": float(sp)})
    return out


def chunks(start, end):
    """Date windows aligned to a fixed calendar, so cached windows are reused on later runs."""
    base = date(2020, 1, 1)
    d = base + timedelta(days=((start - base).days // CHUNK_DAYS) * CHUNK_DAYS)
    while d <= end:
        yield d, d + timedelta(days=CHUNK_DAYS - 1)
        d += timedelta(days=CHUNK_DAYS)


def fetch(post, sid, sessions, today, cache_dir=None, progress=None, cycle="WEEK", failed=None):
    """All candles for about `sessions` trading days before today. post(body) -> Dhan reply.
    Complete windows are cached as gzipped JSON in cache_dir. Returns the list of candle rows tagged with kind.
    A strike Dhan refuses (e.g. one it doesn't keep that far from ATM) is skipped and listed in `failed`;
    errors marked fatal (token, subscription) stop the run."""
    start = today - timedelta(days=int(sessions * 7 / 5) + 12)
    wins = list(chunks(start, today))
    jobs = [(w, label, kind) for w in wins for label in LABELS for kind in ("CE", "PE")]
    rows, ok, refused = [], 0, 0
    variant = None                                         # found on the first download (none needed if all cached)
    for i, ((a, b), label, kind) in enumerate(jobs):
        if progress:
            progress(i, len(jobs), f"{a:%d %b %Y}: {label} {kind}")
        f = cache_dir / f"{a.isoformat()}_{label}_{kind}.json.gz" if cache_dir else None
        got = None
        if f and f.exists():
            try:
                got = json.loads(gzip.decompress(f.read_bytes()))
            except (OSError, ValueError):
                got = None
        if got is None:
            if variant is None:
                done = [w for w in wins if w[1] < today - timedelta(days=1)] or wins
                last = done[-1]
                variant = find_variant(post, sid, (last[0], min(last[1], today)), cycle, cache_dir)
            try:
                got = parse_rolling(post(request_body(sid, label, kind, a, min(b, today), cycle=cycle, variant=variant)))
            except FormatError:
                raise
            except Exception as e:                         # noqa: BLE001 - one strike, not the whole run
                if getattr(e, "fatal", False):
                    raise
                if failed is not None:
                    failed.append(f"{a:%d %b %Y} {label} {kind}: {e}")
                refused += 1
                if not ok and refused >= GIVE_UP_AFTER:
                    if cache_dir and (cache_dir / "format.json").exists():
                        (cache_dir / "format.json").unlink()     # the remembered form stopped working: probe next run
                    raise RefusedError(f"Dhan refused the first {refused} requests, e.g. {a:%d %b %Y} {label} {kind}: {e}") from None
                continue
            if f and b < today - timedelta(days=1):    # finished windows never change
                cache_dir.mkdir(parents=True, exist_ok=True)
                f.write_bytes(gzip.compress(json.dumps(got).encode()))
        ok += 1
        for r in got:
            r["kind"] = kind
        rows.extend(got)
    return rows


# ── Rebuilding the chain bar by bar ───────────────────────────────────────────────────────────
def assemble(rows):
    """{date: [(minute of day, spot, {strike: {"CE": {c, oi, iv}, "PE": {...}}})]} in time order."""
    bars = {}
    for r in rows:
        dt = datetime.fromtimestamp(r["t"], IST)
        m = dt.hour * 60 + dt.minute
        if m < 9 * 60 + 15 or m > 15 * 60 + 25:
            continue
        b = bars.setdefault(dt.date(), {}).setdefault(m, {"spot": r["spot"], "chain": {}})
        b["chain"].setdefault(r["k"], {})[r["kind"]] = {"c": r["c"], "oi": r["oi"], "iv": r["iv"]}
    return {d: [(m, v["spot"], v["chain"]) for m, v in sorted(ms.items())] for d, ms in sorted(bars.items())}


def expiry_for(d, trading_days, cycle="WEEK"):
    """Nearest expiry for a session: NIFTY weekly, or BANK NIFTY monthly (the last such weekday of the month).
    Expiry day is Tuesday from Sep 2025 (Thursday before), moved to the trading day before when it falls on
    a holiday (as seen in the data)."""
    e = ol.calendar_expiry(d, cycle)
    if trading_days and e <= trading_days[-1]:
        while e not in trading_days and e > d:
            e -= timedelta(days=1)
    return e


def levels(spot, chain, t_years, step=ol.STEP):
    """Walls, max pain and expected move from one bar's chain (the strikes Dhan returned)."""
    ks = sorted(chain)
    ce = {k: (chain[k].get("CE") or {}).get("oi", 0) for k in ks}
    pe = {k: (chain[k].get("PE") or {}).get("oi", 0) for k in ks}
    above, below = [k for k in ks if k >= spot], [k for k in ks if k <= spot]
    if not above or not below or not any(ce.values()) or not any(pe.values()):
        return None
    cws = sorted(above, key=lambda k: -ce[k])[:3]
    pws = sorted(below, key=lambda k: -pe[k])[:3]
    pain = min(ks, key=lambda x: sum(ce[k] * max(0, x - k) + pe[k] * max(0, k - x) for k in ks))
    atm = min(ks, key=lambda k: abs(k - spot))
    ivs = [v for v in ((chain[atm].get("CE") or {}).get("iv"), (chain[atm].get("PE") or {}).get("iv")) if v]
    iv = sum(ivs) / len(ivs) if ivs else 12.0
    # intraday walls: inside the move NIFTY can make in the rest of the session (from 9:30: 6 hours)
    day = ol.day_move(spot, iv, 6.0, t_years)
    nw = ol.near_walls([(k, ce[k], pe[k]) for k in ks], spot, day, step)
    if not nw:
        return None
    return {"cw": cws[0], "pw": pws[0], "cws": cws, "pws": pws, "pain": pain, "iv": iv,
            "move": spot * iv / 100 * math.sqrt(t_years), "day": day,
            "dcw": nw[0], "dpw": nw[1], "dcws": nw[2], "dpws": nw[3]}


def t_years(day, minute, expiry):
    end = datetime.combine(expiry, datetime.min.time()).replace(hour=15, minute=30)
    now = datetime.combine(day, datetime.min.time()) + timedelta(minutes=minute + 5)
    return max((end - now).total_seconds(), 900) / (ol.YEAR * 86400)


def costs(entry, exit_, lot, legs=1):
    """₹ per round trip per lot: ₹20 brokerage per order, 0.1% STT on the sell side, 0.035% exchange
    charges, 18% GST on brokerage + exchange, 0.003% stamp on the buy side, and 1 point of slippage."""
    buy, sell = entry * lot, exit_ * lot
    exch = 0.00035 * (buy + sell)
    return round(legs * 40 * 1.18 + 0.001 * sell + exch * 1.18 + 0.00003 * buy + legs * 1.0 * lot, 2)


# ── Replaying the buys ────────────────────────────────────────────────────────────────────────
def _px(chain, k, kind):
    o = (chain.get(k) or {}).get(kind)
    return o["c"] if o and o.get("c") else None


def _strike_for(entry_x, kind, step=ol.STEP):
    k = round(entry_x / step) * step
    if kind == "CE" and k > entry_x:
        k -= step
    if kind == "PE" and k < entry_x:
        k += step
    return k


def replay_buys(day, bars, expiry, lot, time_stop=False, step=ol.STEP, blocked=(), open_target=False, reading=False,
                calm=False, trend=False):
    """Trades of the four wall setups on one day. trend (the live rule): the day's trend (day_trend) blocks the wall
    setups that fight it, a trade with the trend is only given up on a close back across the day's average, and the
    trend's own pullback setup runs too (replay_pullbacks: sell on rise / buy on dip). calm (the live rule): the volatility guard (see calm_entry). open_target: the stop stays where it was set and there is no target.
    reading (with open_target: the owner's live rule): after entry each 5-minute candle is read (exitread.py: higher low
    broken, sharp reversal candle, rejected at the wall, option writers building against it) and the trade exits on
    the first sign, else at its fixed stop or 15:15. blocked: [(first, last)] candle minutes with no new entry
    (events.entry_block: RBI policy, Budget speech); exits and stops still run."""
    at = next((i for i, b in enumerate(bars) if b[0] >= LEVELS_AT), None)
    if at is None:
        return [], None
    m0, s0, ch0 = bars[at]
    lv = levels(s0, ch0, t_years(day, m0, expiry), step)
    if not lv:
        return [], None
    setups = ol.buy_setups(s0, lv["dcw"], lv["dpw"], lv["pain"], lv["move"], lv["dcws"], lv["dpws"], reach=lv["day"],
                           step=step)
    trades = []
    allc = [b[1] for b in bars]                               # every close from 9:15: the day's trend and average
    for key, L in setups.items():
        up = L["kind"] == "CE"
        wall = lv["dpw"] if key in ("bounce", "breakdown") else lv["dcw"]
        armed, pos, waiting = False, None, False
        zero = calm and expiry == day                         # expiry day: the option expires this afternoon
        last_entry = EXPIRY_LAST if zero else LAST_ENTRY
        prev = s0
        hist = [s0]
        for j, (m, s, ch) in enumerate(bars[at + 1:], at + 1):
            hist.append(s)
            tr = day_trend(allc[:j + 1]) if trend else None
            against = tr == ("down" if up else "up")          # this setup would fight the day's trend
            if pos is None:
                if m > last_entry:
                    break
                sl = L["sl"]
                if waiting:                                   # calm: the candle after the trigger must hold beyond entry
                    waiting = False
                    held = (s > L["entry"]) if up else (s < L["entry"])
                    if any(lo <= m <= hi for lo, hi in blocked):
                        held = False                          # the confirming candle is inside an announcement window
                    g = calm_entry(hist, s, L, lv, m) if held and not against else None
                    if g and g["ok"]:
                        pos = _open(day, m, s, ch, L, g["sl"], lv, expiry, step, up)
                        if pos is None:
                            break
                        pos["with"] = tr == ("up" if up else "down")
                    prev = s
                    continue
                fire = False
                if key == "bounce":
                    if wall - L["buf"] <= s <= wall + L["buf"]:
                        armed = True
                    elif s < wall - L["buf"]:
                        armed = False
                    elif armed and s > L["entry"]:
                        fire = True
                elif key == "reject":
                    if wall - L["buf"] <= s <= wall + L["buf"]:
                        armed = True
                    elif s > wall + L["buf"]:
                        armed = False
                    elif armed and s < L["entry"]:
                        fire = True
                elif key == "breakout":
                    fire = prev <= L["entry"] < s
                else:
                    fire = prev >= L["entry"] > s
                prev = s
                if fire and any(lo <= m <= hi for lo, hi in blocked):
                    fire = False                              # a scheduled announcement: no new entry now
                if fire and against:
                    fire = False                              # e.g. buying calls off the put wall on a falling day
                if fire and calm:
                    waiting = m >= EARLIEST - 5               # the confirming candle closes 9:45 at the earliest
                    continue
                if fire:
                    pos = _open(day, m, s, ch, L, sl, lv, expiry, step, up)
                    if pos is None:
                        break
                continue
            px = _px(ch, pos["k"], L["kind"])
            if px is None:                                    # strike drifted out of Dhan's ±10 window
                px = ol.price(s, pos["k"], t_years(day, m, expiry), pos["iv"], L["kind"])
            pos["last"] = px
            pos["closes"].append(s)
            pos["oi"].append(exitread.near_oi(ch, pos["k"], step))
            why = None
            if (s < pos["sl"]) if up else (s > pos["sl"]):
                why = "stop"
            elif not open_target and ((s >= L["target"]) if up else (s <= L["target"])):
                why = "target"
            elif reading and m < SQUARE_OFF and (r := read_trade(pos, L, lv, up,
                                                                  avg=_avg(allc[:j + 1]) if pos.get("with") else None)):
                why, pos["read"] = r["why"], r["text"]
            elif time_stop and m - pos["m"] >= 20 and ((s - pos["s"]) if up else (pos["s"] - s)) < L["buf"]:
                why = "time stop"
            elif zero and m - pos["m"] >= EXPIRY_IDLE and ((s - pos["s"]) if up else (pos["s"] - s)) < L["buf"]:
                why = "expiry time stop"
            elif m >= SQUARE_OFF:
                why = "15:15"
            if why:
                trades.append(_close(day, key, L, lv, pos, m, s, px, why, lot))
                pos = None
                break
        if pos:                                               # data ended before 15:15
            trades.append(_close(day, key, L, lv, pos, bars[-1][0], bars[-1][1], pos["last"], "day end", lot))
    if trend:
        trades += replay_pullbacks(day, bars, expiry, lot, at, lv, step, blocked, calm, reading)
    for t in trades:
        t["expiry_day"] = expiry == day
        if open_target:
            t["target"] = None                                # no target: held to the stop or 15:15
    return trades, lv


def _close(day, key, L, lv, pos, m, s, px, why, lot):
    gross = (px - pos["px"]) * lot
    net = gross - costs(pos["px"], px, lot)
    return {"date": day.isoformat(), "setup": key, "leg": f"BUY {int(pos['k'])} {L['kind']}",
            "in": f"{pos['m'] // 60:02d}:{pos['m'] % 60:02d}", "out": f"{m // 60:02d}:{m % 60:02d}",
            "nifty_in": round(pos["s"], 1), "nifty_out": round(s, 1), "px_in": round(pos["px"], 2), "px_out": round(px, 2),
            "sl": round(pos["sl"]), "target": round(L["target"]) if L.get("target") is not None else None, "wall_c": lv["dcw"], "wall_p": lv["dpw"],
            "why": why, "net": round(net), "r": round((px - pos["px"]) / pos["risk"], 2), "mins": m - pos["m"],
            "risk_lot": round(pos["risk"] * lot), "m_in": pos["m"], "m_out": m, **({"read": pos["read"]} if pos.get("read") else {})}


def read_trade(pos, L, lv, up, avg=None):
    """exitread.read() on an open index trade: closes and near-the-money OI since entry; the wall still ahead of it.
    avg: the day's average now, for a trade with the day's trend (exits on a close back across it, not on a rally)."""
    side = 1 if up else -1
    wall = lv["dcw"] if up else lv["dpw"]
    if wall is None or (wall - pos["s"]) * side <= L["buf"]:
        wall = None                                           # already through it: nothing in the way
    return exitread.read(pos["closes"], side, abs(pos["s"] - pos["sl"]), oi=pos["oi"], wall=wall, buf=L["buf"], avg=avg)


# ── The day's trend, and its pullback setup (trend=True: the live rule) ──
OPEN_BARS = 6                 # the opening range: the first six 5-minute closes (9:20 … 9:45)
PULL_MAX = 2                  # at most two pullback trades a day in the trend's direction


def _avg(closes):
    return sum(closes) / len(closes)


def day_trend(closes):
    """"down", "up" or None (a range day), from the 5-minute closes since 9:15:
    down = the day's average (TWAP of closes) is falling over the last 30 minutes, the day has closed below its
    opening range, and price hasn't taken back the opening range's high. Up is the mirror."""
    if len(closes) <= OPEN_BARS + 1:
        return None
    avg, avg_then = _avg(closes), _avg(closes[:-6] or closes[:1])
    hi, lo = max(closes[:OPEN_BARS]), min(closes[:OPEN_BARS])
    later, last = closes[OPEN_BARS:], closes[-1]
    if avg < avg_then and min(later) < lo and last < hi:
        return "down"
    if avg > avg_then and max(later) > hi and last > lo:
        return "up"
    return None


def replay_pullbacks(day, bars, expiry, lot, at, lv, step, blocked=(), calm=True, reading=True):
    """Sell on rise (a down day) and buy on dip (an up day), on 5-minute closes:
      1. the day's trend is set (day_trend)
      2. a pullback against it of at least one buffer, reaching the day's average (within a buffer)
      3. a close that turns back with the trend, back on the trend's side of the average -> trigger (with calm: the next
         close must keep going) -> buy the put (call) at that close
      stop: one buffer past the pullback's extreme (the volatility guard can only move it further); exits: the fixed stop,
      a close back across the day's average (trend over), a sharp reversal, the option writers, expiry-day idle, 15:15.
    A pullback that runs more than two buffers past the average resets. At most PULL_MAX trades a side a day."""
    allc = [b[1] for b in bars]
    buf = ol.buffer_pts(lv["day"], step)
    zero = calm and expiry == day
    last_entry = EXPIRY_LAST if zero else LAST_ENTRY
    out = []
    for d, kind, key in ((-1, "PE", "sor"), (1, "CE", "bod")):
        want = "down" if d < 0 else "up"
        ext = peak = trig = None
        armed, n, pos = False, 0, None
        L = {"kind": kind, "target": None, "buf": buf}
        for j in range(at + 1, len(bars)):
            m, s, ch = bars[j]
            avg = _avg(allc[:j + 1])
            y, ya = -d * s, -d * avg                          # y rises on a pullback, falls with the trend
            if pos is not None:
                px = _px(ch, pos["k"], kind) or ol.price(s, pos["k"], t_years(day, m, expiry), pos["iv"], kind)
                pos["last"] = px
                pos["closes"].append(s)
                pos["oi"].append(exitread.near_oi(ch, pos["k"], step))
                why = None
                if (s < pos["sl"]) if d > 0 else (s > pos["sl"]):
                    why = "stop"
                elif reading and m < SQUARE_OFF and (r := read_trade(pos, L, {"dcw": None, "dpw": None}, d > 0, avg=avg)):
                    why, pos["read"] = r["why"], r["text"]
                elif zero and m - pos["m"] >= EXPIRY_IDLE and (s - pos["s"]) * d < buf:
                    why = "expiry time stop"
                elif m >= SQUARE_OFF:
                    why = "15:15"
                if why:
                    out.append(_close(day, key, L, lv, pos, m, s, px, why, lot))
                    pos, ext, armed, n = None, None, False, n + 1
                continue
            if n >= PULL_MAX or m > last_entry:
                if m > last_entry:
                    break
                continue
            if trig is not None:                              # calm: the candle after the trigger must keep going
                go = y <= trig["y"] and not any(lo <= m <= hi for lo, hi in blocked)
                g = calm_entry(allc[:j + 1], s, dict(L, sl=trig["sl"]), lv, m) if go else None
                trig = None
                if g and g["ok"]:
                    pos = _open(day, m, s, ch, L, g["sl"], lv, expiry, step, d > 0)
                    if pos is None:
                        break
                continue
            if day_trend(allc[:j + 1]) != want:
                ext, armed = None, False
                continue
            if ext is None or y < ext:
                ext, peak, armed = y, y, False                # a new extreme with the trend: wait for a pullback
                continue
            peak = max(peak, y)
            if peak - ya > 2 * buf:
                ext, armed = y, False                         # pulled back too far past the average: start again
                continue
            if peak - ext >= buf and peak >= ya - buf:
                armed = True                                  # a real pullback that reached the day's average
            prev_y = -d * allc[j - 1]
            if armed and y < prev_y and y <= peak - 0.4 * buf and y < ya:
                if any(lo <= m <= hi for lo, hi in blocked):
                    continue
                sl = -d * (peak + buf)                        # one buffer past the pullback's extreme
                if calm:
                    if m >= EARLIEST - 5:
                        trig = {"y": y, "sl": sl}
                else:
                    pos = _open(day, m, s, ch, L, sl, lv, expiry, step, d > 0)
                    if pos is None:
                        break
                armed = False
        if pos:
            out.append(_close(day, key, L, lv, pos, bars[-1][0], bars[-1][1], pos["last"], "day end", lot))
    return out


# ── The volatility guard (calm=True: the live rule) ──
EARLIEST = 9 * 60 + 45        # no entry on a candle closing before 9:50: the opening swings settle first
NOISE_N = 6                   # the last 6 five-minute closes (30 minutes) measure how jumpy NIFTY is now
STOP_NOISE = 2.5              # the stop is at least 2.5 × that noise from the entry
WILD = 2.5                    # noise ≥ 2.5 × normal for the day: no new entry at all


def noise(hist, n=NOISE_N):
    """Average size of the last n close-to-close moves."""
    d = [abs(hist[i] - hist[i - 1]) for i in range(max(1, len(hist) - n), len(hist))]
    return sum(d) / len(d) if d else 0.0


def calm_entry(hist, s, L, lv, m):
    """The guard on a confirmed trigger: {"ok", "sl", "ratio", "why"}.
    - entries only from the candle closing 9:50 (the open's swings are not a signal)
    - the trigger needs a second 5-minute close beyond the entry level (the caller checks that)
    - normal noise = the day's expected move (lv["day"], 6 hours) per 5-minute candle; when the last 30 minutes move
      2.5× that or more, nothing new is taken
    - the stop goes no nearer than 2.5 × the current noise (the wall's stop if that is further); the paper account
      sizes on the stop, so a wider stop means fewer lots and the same rupee risk"""
    if m < EARLIEST:
        return {"ok": False, "why": "the first 30 minutes are too jumpy to trust a signal"}
    nz = noise(hist)
    normal = 0.8 * lv["day"] / math.sqrt(72) if lv.get("day") else None
    ratio = nz / normal if normal else 1.0
    if ratio >= WILD:
        return {"ok": False, "ratio": round(ratio, 2), "why": f"too volatile: NIFTY moving {ratio:.1f}× its normal 5-minute swing"}
    up = L["kind"] == "CE"
    sl = L["sl"]
    far = STOP_NOISE * nz
    if abs(s - sl) < far:
        sl = s - far if up else s + far
    return {"ok": True, "sl": round(sl, 1), "ratio": round(ratio, 2)}


def _open(day, m, s, ch, L, sl, lv, expiry, step, up):
    """Buy the option at this candle's close, with the stop at index level `sl`."""
    k = _strike_for(s, L["kind"], step)
    px = _px(ch, k, L["kind"])
    if px is None:
        return None
    iv = (ch[k][L["kind"]].get("iv") or lv["iv"])
    ty = t_years(day, m, expiry)
    sl_px = ol.price(sl, k, max(ty - 1.5 / (ol.YEAR * 24), 1e-5), iv, L["kind"])
    return {"m": m, "s": s, "k": k, "px": px, "risk": max(px - sl_px, 0.5), "iv": iv, "last": px, "sl": sl,
            "closes": [s], "oi": [exitread.near_oi(ch, k, step)]}


# ── Replaying the spreads ─────────────────────────────────────────────────────────────────────
def replay_spreads(days, day, expiry, lv, lot, take=0.65, manage=True, step=ol.STEP):
    """Sell the three hedged spreads at the 9:25 bar of `day`, follow them to expiry. manage=False holds every
    spread to expiry (no early exit), the purest test of the sellers' edge."""
    bars = days[day]
    at = next((i for i, b in enumerate(bars) if b[0] >= LEVELS_AT), None)
    if at is None or not lv:
        return []
    m0, s0, ch0 = bars[at]
    legs, _, _ = ol.spread_legs(s0, lv["cw"], lv["pw"], lv["move"], lambda k, kind: _px(ch0, k, kind), step)
    path = [(d, m, s, ch) for d in sorted(days) if day <= d <= expiry for (m, s, ch) in days[d]
            if (d, m) > (day, m0)]
    out = []
    for key, L in legs.items():
        prices = [_px(ch0, k, kind) for _, k, kind in L]
        if any(p is None for p in prices):
            continue                                          # a wing was outside Dhan's ±10 strikes window
        credit = sum(-q * p for (q, _, _), p in zip(L, prices))
        if credit <= 0:
            continue
        ivs = [(ch0[k][kind].get("iv") or lv["iv"]) for _, k, kind in L]
        shorts = [(k, kind) for q, k, kind in L if q < 0]
        value, why, end = credit, None, None
        for d, m, s, ch in path:
            ty = t_years(d, m, expiry)
            now = [(_px(ch, k, kind) if _px(ch, k, kind) is not None else ol.price(s, k, ty, iv, kind))
                   for (_, k, kind), iv in zip(L, ivs)]
            value = sum(-q * p for (q, _, _), p in zip(L, now))   # what it costs to buy the spread back
            if manage and any((s > k) if kind == "CE" else (s < k) for k, kind in shorts):
                why = "past sold strike"
            elif manage and value <= (1 - take) * credit:
                why = f"{int(take * 100)}% of credit"
            elif d == expiry and m >= 15 * 60 + 25:
                why = "expiry"
            if why:
                end = (d, m, s)
                break
        if not why:
            if not path or path[-1][0] < expiry:
                continue                                      # expiry not in the data yet: still open
            d, m, s, _ = path[-1]
            end, why = (d, m, s), "expiry"
        if why == "expiry":                                  # settle at intrinsic value
            value = sum(-q * (max(0.0, end[2] - k) if kind == "CE" else max(0.0, k - end[2])) for q, k, kind in L)
        wing = ol.wing_pts(lv["move"], step)
        max_loss = wing - credit
        pnl = (credit - value) * lot
        cost = sum(costs(p, p, lot) for p in prices)       # every leg opened and closed (or settled)
        out.append({"date": day.isoformat(), "setup": key, "legs": " / ".join(f"{'B' if q > 0 else 'S'} {int(k)} {kind}" for q, k, kind in L),
                    "expiry": expiry.isoformat(), "credit": round(credit, 1), "exit_value": round(value, 1),
                    "out": f"{end[0]:%d %b} {end[1] // 60:02d}:{end[1] % 60:02d}", "nifty_in": round(s0, 1),
                    "nifty_out": round(end[2], 1), "why": why, "net": round(pnl - cost),
                    "r": round((credit - value) / max_loss, 2) if max_loss > 0 else 0})
    return out


# ── The whole run ─────────────────────────────────────────────────────────────────────────────
def run(days, lot, sessions=200, progress=None, step=ol.STEP, cycle="WEEK"):
    """days: assemble() output. Returns the report shown on the Backtest tab."""
    all_days = sorted(days)[-sessions:]
    trading = sorted(days)
    buys = {"base": [], "time": [], "open": [], "read": [], "calm": [], "trend": []}
    spreads, held = [], []
    skipped = 0
    for i, d in enumerate(all_days):
        if progress:
            progress(i, len(all_days), f"Replaying {d:%d %b %Y}")
        exp = expiry_for(d, trading, cycle)
        blocked = events.entry_block(d)
        tb, lv = replay_buys(d, days[d], exp, lot, step=step, blocked=blocked)
        if lv is None:
            skipped += 1
            continue
        buys["base"] += tb
        buys["time"] += replay_buys(d, days[d], exp, lot, time_stop=True, step=step, blocked=blocked)[0]
        buys["open"] += replay_buys(d, days[d], exp, lot, step=step, blocked=blocked, open_target=True)[0]
        buys["read"] += replay_buys(d, days[d], exp, lot, step=step, blocked=blocked, open_target=True, reading=True)[0]
        buys["calm"] += replay_buys(d, days[d], exp, lot, step=step, blocked=blocked, open_target=True, reading=True,
                                    calm=True)[0]
        buys["trend"] += replay_buys(d, days[d], exp, lot, step=step, blocked=blocked, open_target=True, reading=True,
                                     calm=True, trend=True)[0]
        spreads += replay_spreads(days, d, exp, lv, lot, step=step)
        held += replay_spreads(days, d, exp, lv, lot, manage=False, step=step)
    rep = {"from": all_days[0].isoformat() if all_days else None, "to": all_days[-1].isoformat() if all_days else None,
           "sessions": len(all_days), "skipped": skipped, "lot": lot,
           "buys": {v: summarise(buys[v], ("bounce", "reject", "breakout", "breakdown") + (("sor", "bod") if v == "trend" else ()))
                    for v in buys},
           "spreads": summarise(spreads, ("condor", "bullput", "bearcall")),
           "spreads_hold": summarise(held, ("condor", "bullput", "bearcall")),
           "trades": sorted(buys["base"] + spreads, key=lambda t: (t["date"], t.get("in", "")))[-600:],
           "trades_time": buys["time"][-400:], "trades_open": buys["open"][-400:],
           "trades_read": buys["read"][-400:],
           "trades_calm": buys["calm"][-400:],
           "trades_trend": buys["trend"][-400:]}
    import btst                                            # BTST / STBT: the overnight setup, same days
    rep["btst"] = btst.run(days, lot, step, cycle, sessions)
    calm = buys["trend"]
    rep["expiry_split"] = {"expiry": summarise([t for t in calm if t.get("expiry_day")], ()),
                           "other": summarise([t for t in calm if not t.get("expiry_day")], ())}
    rep["verdict"] = verdict(rep)
    return rep


def summarise(trades, keys):
    rows = []
    for key in list(keys) + ["all"]:
        t = [x for x in trades if key == "all" or x["setup"] == key]
        nets = [x["net"] for x in t]
        wins = [n for n in nets if n > 0]
        losses = [n for n in nets if n <= 0]
        eq, peak, dd, curve = 0, 0, 0, []
        for x in sorted(t, key=lambda x: x["date"]):
            eq += x["net"]
            peak = max(peak, eq)
            dd = min(dd, eq - peak)
            curve.append([x["date"], eq])
        rows.append({"key": key, "name": ol.SETUP_NAMES.get(key, "All together"), "trades": len(t),
                     "win_rate": round(len(wins) / len(t) * 100, 1) if t else None,
                     "avg_win": round(sum(wins) / len(wins)) if wins else 0,
                     "avg_loss": round(sum(losses) / len(losses)) if losses else 0,
                     "net": round(sum(nets)), "per_trade": round(sum(nets) / len(t)) if t else 0,
                     "avg_r": round(sum(x["r"] for x in t) / len(t), 2) if t else None,
                     "pf": round(sum(wins) / -sum(losses), 2) if losses and sum(losses) < 0 else None,
                     "max_dd": round(dd), "worst": min(nets) if nets else 0, "best": max(nets) if nets else 0,
                     "curve": curve[-400:]})
    return rows


def verdict(rep):
    lines = []
    for label, rows in (("Buys", rep["buys"]["base"]), ("Buys with the 20-minute time stop", rep["buys"]["time"]),
                        ("Trend rule: with the day's trend only, plus sell on rise / buy on dip (the live rule)", rep["buys"]["trend"]),
                        ("Buys with the volatility guard, read after entry, no trend filter", rep["buys"]["calm"]),
                        ("Buys read after entry, no volatility guard", rep["buys"]["read"]),
                        ("Buys, fixed stop and open target to 15:15", rep["buys"]["open"]),
                        ("Hedged sells (managed)", rep["spreads"]), ("Hedged sells held to expiry", rep["spreads_hold"])):
        good = [r for r in rows if r["key"] != "all" and r["trades"] >= 15 and r["net"] > 0 and (r["pf"] or 0) >= 1.2]
        bad = [r for r in rows if r["key"] != "all" and r["trades"] >= 15 and r["net"] < 0]
        tot = rows[-1]
        lines.append(f"{label}: {tot['trades']} trades, net ₹{tot['net']:,} per lot after costs"
                     + (f"; worked: {', '.join(r['name'] for r in good)}" if good else "")
                     + (f"; lost money: {', '.join(r['name'] for r in bad)}" if bad else "") + ".")
    sp = rep.get("expiry_split")
    if sp:
        e, o = sp["expiry"][-1], sp["other"][-1]
        lines.append(f"Live rule on expiry days: {e['trades']} trades, net ₹{e['net']:,} per lot "
                     f"(₹{e['per_trade']:,} a trade); on other days: {o['trades']} trades, net ₹{o['net']:,} "
                     f"(₹{o['per_trade']:,} a trade).")
    b = rep.get("btst")
    if b:
        tot = b["rows"][-1]
        lines.append(f"BTST / STBT (overnight): {tot['trades']} trades on {b['nights']} nights, net ₹{tot['net']:,} per lot after costs"
                     + (f"; {b['expiry_blocked']} more night{'s' if b['expiry_blocked'] != 1 else ''} qualified but "
                        f"{'their expiry was' if b['expiry_blocked'] != 1 else 'its expiry was'} under 5 days away "
                        f"(the data holds only the nearest expiry)" if b["expiry_blocked"] else "") + ".")
    thin = [r["name"] for g in (rep["buys"]["base"], rep["spreads"]) for r in g if r["key"] != "all" and 0 < r["trades"] < 15]
    if thin:
        lines.append(f"Too few trades to judge: {', '.join(thin)}.")
    return lines


# ── Demo history (no Dhan keys) ───────────────────────────────────────────────────────────────
def demo_days(sessions=200, seed=11, spot=24500.0, step=ol.STEP, cycle="WEEK", iv_range=(10, 15)):
    """Made-up 5-minute history with a rolling ±10-strike chain per bar, priced with Black-Scholes.
    Distances scale with the strike step (50 = NIFTY, 100 = BANK NIFTY)."""
    rng = random.Random(seed)
    f = step / ol.STEP
    d = date.today() - timedelta(days=int(sessions * 7 / 5) + 10)
    out = {}
    while len(out) < sessions:
        d += timedelta(days=1)
        if d.weekday() >= 5:
            continue
        exp = expiry_for(d, [], cycle)
        spot *= math.exp(rng.gauss(0, 0.004))
        atm0 = round(spot / step) * step
        cw, pw = atm0 + step * rng.randint(2, 6), atm0 - step * rng.randint(2, 6)
        iv = rng.uniform(*iv_range)
        oi = {}
        for i in range(-14, 15):
            k = atm0 + step * i
            bell = math.exp(-((k - atm0) / (10 * step)) ** 2)
            oi[k] = (3e6 * bell * (1.4 if k > atm0 else .6) + (7e6 if k == cw else 0),
                     3e6 * bell * (1.4 if k < atm0 else .6) + (7e6 if k == pw else 0))
        bars, s = [], spot
        sd = iv / 100 / math.sqrt(252 * 75)
        for j in range(75):
            m = 9 * 60 + 15 + 5 * j
            s *= math.exp(rng.gauss(0, sd * 1.1))
            pull = (cw if s > cw - 20 * f else pw if s < pw + 20 * f else None)   # a little stickiness at the walls
            if pull and rng.random() < 0.35:
                s += (pull - s) * 0.3
            ty = t_years(d, m, exp)
            atm = round(s / step) * step
            # sellers follow the price: puts are written into a rally, calls into a fall (in day-moves from the open)
            drift = (s - spot) / (spot * iv / 100 / math.sqrt(252))
            f_pe, f_ce = 1 + 0.25 * max(0.0, drift), 1 + 0.25 * max(0.0, -drift)
            ch = {}
            for i in range(-10, 11):
                k = atm + step * i
                v = iv + 30 * math.log(k / s) ** 2 * 100
                base = oi.get(k, (5e5, 5e5))
                ch[k] = {kind: {"c": max(0.05, round(ol.price(s, k, ty, v, kind), 2)), "iv": round(v, 2),
                                "oi": round(base[0] * f_ce) if kind == "CE" else round(base[1] * f_pe)} for kind in ("CE", "PE")}
            bars.append((m, round(s, 2), ch))
        spot = s
        out[d] = bars
    return out
