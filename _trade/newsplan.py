"""A trade for a stock in the news (9 Dec 2026): is the news big for this company, and at what levels.

Size: an order, deal or buyback with an amount is measured against the company's market value (from NSE:
shares x price): 3% or more is big, 1-3% medium, under 1% too small to trade on. A story without an amount
(results, SEBI action, a downgrade...) goes by its weight: 8+ big, 5-7 medium, less small.

Levels (15-minute candles, intraday, the news' way: a buy for good news, a sell for bad):
  before the session's first candle closes   buy above yesterday's high (sell below yesterday's low); if the stock
                                             closed beyond it already, 0.3 ATR past the close
  from 9:30                                  the first 15-minute candle's high (low): its breakout is the entry,
                                             its other side the stop (kept between 0.6 and 1.5 ATR)
  targets                                    T1 at 1.5R, T2 the next key level 2-4R away (yesterday's / last week's
                                             high or low, a daily swing) or 2.5R
Status: waiting, triggered (a candle closed past the entry), ran away (already more than 1R past it: buy a
pullback to the entry, don't chase), failed (closed beyond the stop first, or stopped out after triggering).
"""
import sys
import os
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "_scanner"))
import retest                                            # noqa: E402  (atr, daily candles from 15-minute ones)
import breakout                                          # noqa: E402  (key levels)

IST = timezone(timedelta(hours=5, minutes=30))
SIZED = {"order", "deal", "buyback", "expansion"}       # stories whose amount says how big they are


def _day(t):
    return datetime.fromtimestamp(int(t), IST).date()


def size(story, score, mcap_cr):
    """("big" | "medium" | "small", plain reason)."""
    cr = story.get("cr")
    if story.get("type") in SIZED and cr and mcap_cr:
        pct = 100 * cr / mcap_cr
        what = {"order": "The order", "deal": "The deal", "buyback": "The buyback", "expansion": "The project"}[story["type"]]
        txt = f"{what} (₹{cr:,.0f} cr) is {pct:.1f}% of the company's value (₹{mcap_cr:,.0f} cr)"
        return ("big" if pct >= 3 else "medium" if pct >= 1 else "small"), txt
    a = abs(score)
    txt = f"{story.get('label', 'News')}" + (f" ₹{cr:,.0f} cr" if cr else "") + f", news score {score:+g}"
    return ("big" if a >= 8 else "medium" if a >= 5 else "small"), txt


def plan(side, bars, now, ltp=None):
    """{entry, sl, t1, t2, status, note, basis} for an intraday trade the news' way, or None without candles."""
    if len(bars) < 30:
        return None
    s = 1 if side == "BUY" else -1
    A = retest.atr(bars)
    a = A[-1] or abs(bars[-1]["h"] - bars[-1]["l"]) or 1e-6
    today = now.date()
    todays = [b for b in bars if _day(b["t"]) == today]
    before = [b for b in bars if _day(b["t"]) < today]
    if not before:
        return None
    daily = retest.daily_from(before)
    prev = daily[-1]
    session = (today - datetime(1970, 1, 1).date()).days
    levels = [lv["price"] for lv in breakout.htf_levels(daily, session)]
    if todays:                                          # the first 15 minutes are in: their breakout
        orc = todays[0]
        entry = orc["h"] if s == 1 else orc["l"]
        risk = min(max(abs(entry - (orc["l"] if s == 1 else orc["h"])), 0.6 * a), 1.5 * a)
        basis = f"first 15-min candle's {'high' if s == 1 else 'low'}"
    else:                                               # before the open: yesterday's high / low
        ref = prev["h"] if s == 1 else prev["l"]
        entry = ref if (ref - prev["c"]) * s > 0 else prev["c"] + s * 0.3 * a
        risk = 1.2 * a
        basis = f"yesterday's {'high' if s == 1 else 'low'}" if (ref - prev["c"]) * s > 0 else "0.3 ATR past yesterday's close"
    sl = entry - s * risk
    t1 = entry + s * 1.5 * risk
    ahead = sorted((p for p in levels if 2 * risk <= (p - entry) * s <= 4 * risk), key=lambda p: (p - entry) * s)
    t2 = ahead[0] if ahead else entry + s * 2.5 * risk
    status, note = "waiting", f"{'Buy above' if s == 1 else 'Sell below'} {entry:,.2f} ({basis})."
    if not todays:
        note += " From 9:30 the plan moves to the first 15-minute candle's breakout."
    trig = None
    for b in todays[1:]:
        if trig is None:
            if (b["c"] - sl) * s < 0:
                status, note = "failed", "Closed beyond the stop-loss before triggering: the news isn't holding. No trade."
                break
            if (b["c"] - entry) * s > 0:
                trig = b
                status = "triggered"
                note = f"Triggered at {datetime.fromtimestamp(b['t'] + 900, IST).strftime('%H:%M')}."
        elif (b["l"] <= sl) if s == 1 else (b["h"] >= sl):
            status, note = "failed", "Triggered and hit the stop-loss. No trade now."
            break
        elif (b["h"] >= t1) if s == 1 else (b["l"] <= t1):
            status, note = "done", "Reached T1 already. Too late for a fresh entry."
            break
    px = ltp or (todays[-1]["c"] if todays else None)
    if status in ("waiting", "triggered") and px and (px - entry) * s > risk:
        status = "ran"
        note = (f"Already {(px - entry) * s / risk:.1f}R past the entry: don't chase. "
                f"{'Buy' if s == 1 else 'Sell'} only on a pullback to {entry:,.2f}, same stop-loss.")
    r2 = lambda x: round(x, 2)
    return {"side": side, "entry": r2(entry), "sl": r2(sl), "t1": r2(t1), "t2": r2(t2), "status": status, "note": note,
            "basis": basis, "atr": r2(a)}


def verdict(size_word, p):
    """The one-line answer: trade, trade if price confirms, or no trade."""
    if size_word == "small":
        return "no", "Too small for this company to move it. No trade on the news."
    if not p:
        return "wait", "Levels come after the desk's first scan of the day."
    if p["status"] in ("failed", "done"):
        return "no", p["note"]
    if p["status"] == "ran":
        return "wait", p["note"]
    if size_word == "big":
        return "trade", p["note"]
    return "confirm", "Medium news: trade only on the breakout. " + p["note"]


def retest_watch(side, bars, now, level):
    """The news trade, only after a retest (owner, 9 Dec 2026): a 15-minute candle closes past `level` (the
    plan's entry), price comes back to it within 2 hours and no candle closes back through it, then a candle
    closes past the retest candle: confirmed, with entry, stop (past the retest) and target. Same rules as the
    Retest tab (retest.follow). A fake-out doesn't end it: a later clean break counts again.
    {"status": "watching" | "waiting" | "retesting" | "confirmed" | "fake-out" | "ran away", ...}"""
    s = 1 if side == "BUY" else -1
    today = now.date()
    first = next((i for i, b in enumerate(bars) if _day(b["t"]) == today), None)
    if first is None or first == 0 or len(bars) < 30:
        return {"status": "watching", "level": round(level, 2)}
    A = retest.atr(bars)
    daily = retest.daily_from(bars[:first])
    session = (today - datetime(1970, 1, 1).date()).days
    beyond = [lv["price"] for lv in breakout.htf_levels(daily, session) if (lv["price"] - level) * s > 0]
    ev, i = None, first
    while i < len(bars):
        prev, b = bars[i - 1], bars[i]
        if (b["c"] - level) * s > 0 and (prev["c"] - level) * s <= 0:
            a = A[i] or abs(b["h"] - b["l"]) or 1e-9
            ev = retest.follow(bars, i, s, lambda j: level, lambda j: level, a, beyond, "news", "News level")
            if ev["status"] != "fake-out":
                break
            i = ev["fail_i"]
        i += 1
    if not ev:
        return {"status": "watching", "level": round(level, 2)}
    out = {k: ev.get(k) for k in ("status", "entry", "sl", "tgt", "rr", "break_t", "retest_t", "confirm_t")}
    out["level"] = round(level, 2)
    fmt = lambda t: datetime.fromtimestamp(t + 900, IST).strftime("%H:%M") if t else None
    out.update(broke=fmt(ev.get("break_t")), retested=fmt(ev.get("retest_t")), confirmed=fmt(ev.get("confirm_t")))
    if ev["status"] == "confirmed":
        risk = abs(ev["entry"] - ev["sl"])
        out["t2"] = round(max(ev["tgt"], ev["entry"] + s * 2.5 * risk) if s == 1 else min(ev["tgt"], ev["entry"] + s * 2.5 * risk), 2)
    return out


def retest_say(side, w):
    """One plain line for the News card."""
    lv, st = f"{w['level']:,.2f}", w["status"]
    word = "above" if side == "BUY" else "below"
    return {"watching": f"Watching {lv}: needs a 15-minute close {word} it, then a retest that holds. You'll get an alert then.",
            "waiting": f"Broke {lv} at {w.get('broke')}: waiting for the retest (within 2 hours). Alert when it holds.",
            "retesting": f"Retesting {lv} now (broke {w.get('broke')}). Alert when it holds and moves on.",
            "confirmed": f"Retest held: broke {w.get('broke')}, retested {w.get('retested')}, confirmed {w.get('confirmed')}.",
            "fake-out": f"Broke {lv} but closed back through it: fake-out. No trade unless it breaks cleanly again.",
            "ran away": f"Broke {lv} and ran without a retest: not chased."}.get(st, "")
