"""Retest check: alert a trade only after price breaks its entry level, comes back to it, and holds.

For a buy (a sell is the mirror image), with L = the entry level and R = entry − stop:
  1. Break   — a candle CLOSES above L (a wick through it is not a break).
  2. Retest  — a later candle comes back down to L (its low within a small band above L).
  3. Hold    — a candle then closes back above L as a green candle, and not far above it
               (within 0.6 R of L, so the entry is still near the level and the stop still makes sense).
The trade is dropped (no alert) if a candle closes clearly back below L after the break, the stop is
touched, price reaches T1 before any retest (it ran away: don't chase), or time runs out.

Only closed candles count. The result is kept on the trade row as row["rt"]."""
from datetime import datetime, timedelta, timezone

BAND = 0.2            # retest band above the level, as a share of R
MIN_BAND = 0.001      # ... at least 0.1% of the price
MAX_EXTEND = 0.6      # the hold candle must close within this many R of the level

WAITING, BROKE, TOUCHED, CONFIRMED = "waiting", "broke", "touched", "confirmed"
RAN, FAILED, EXPIRED, OLD = "ran", "failed", "expired", "old"
DONE = (CONFIRMED, RAN, FAILED, EXPIRED, OLD)


def check(row, candles, expired=False):
    """Work out the retest state from the closed candles since the pick (oldest first).
    expired: the time allowed for the retest has passed (applies only if it isn't confirmed yet).
    Returns the new state dict (also stored in row["rt"]). A finished state is never recomputed."""
    if "rt" not in row:                                                # given before the retest rule existed
        row["rt"] = {"state": OLD}
    old = row["rt"]
    if old.get("state") in DONE:
        return old
    bull = row["side"] == "bull"
    lvl, stop, t1 = row["entry"], row["sl"], row["t1"]
    risk = abs(lvl - stop) or 1e-9
    band = max(BAND * risk, MIN_BAND * lvl)
    up = (lambda a, b: a > b) if bull else (lambda a, b: a < b)        # "beyond" in the trade's direction
    hi = (lambda c: c["h"]) if bull else (lambda c: c["l"])            # the extreme toward the target
    lo = (lambda c: c["l"]) if bull else (lambda c: c["h"])            # the extreme toward the stop
    sgn = 1 if bull else -1
    st = {"state": WAITING}
    for c in candles:
        s = st["state"]
        if not up(lo(c), stop) or lo(c) == stop:                       # stop touched
            st.update(state=FAILED, why="stop touched", at=c["t"])
            break
        if s == WAITING:
            if not up(t1, hi(c)) and not up(c["c"], lvl):              # a spike to T1 that didn't even close past the level
                st.update(state=RAN, why="ran to T1 without a retest", at=c["t"])
                break
            if up(c["c"], lvl):
                st.update(state=BROKE, broke_at=c["t"])
                if not up(t1, hi(c)):                                  # the breakout candle itself reached T1
                    st.update(state=RAN, why="ran to T1 without a retest", at=c["t"])
                    break
            continue
        if s == BROKE:
            if not up(t1, hi(c)) and not up(lo(c), lvl + sgn * band):  # T1 before it came back
                st.update(state=RAN, why="ran to T1 without a retest", at=c["t"])
                break
            if not up(lo(c), lvl + sgn * band):                        # came back to the level
                st.update(state=TOUCHED, touch_at=c["t"], low=lo(c))
                s = TOUCHED                                            # the same candle may already hold
            else:
                continue
        if s == TOUCHED:
            st["low"] = lo(c) if not up(lo(c), st.get("low", lo(c))) else st.get("low", lo(c))
            if not up(c["c"], lvl - sgn * band):                       # closed clearly back through the level
                st.update(state=FAILED, why="closed back through the level", at=c["t"])
                break
            green = up(c["c"], c["o"])
            near = not up(c["c"], lvl + sgn * MAX_EXTEND * risk)
            if up(c["c"], lvl) and green and near:
                st.update(state=CONFIRMED, confirm_at=c["t"], price=round(c["c"], 2))
                break
            if not up(t1, hi(c)):                                      # went to T1 without a clean hold candle
                st.update(state=RAN, why="ran to T1 before a clean hold", at=c["t"])
                break
    if st["state"] not in DONE and expired:
        st.update(state=EXPIRED, why="no retest in time")
    row["rt"] = st
    return st


def fresh(rt, kind, now_ts):
    """Is the hold recent enough to act on? Intraday: within 15 minutes of the candle's close.
    Daily: the hold candle is from today (IST)."""
    t = rt.get("confirm_at")
    if t is None:
        return False
    if kind == "intra":
        return now_ts - (t + 300) <= 900
    ist = timezone(timedelta(hours=5, minutes=30))
    return datetime.fromtimestamp(t, ist).date() == datetime.fromtimestamp(now_ts, ist).date()


def allowed(row):
    """May this trade's later alerts (T1, stop, exits) go out? Only once its retest alert went out,
    or if you marked it as taken, or it was alerted before the retest rule existed."""
    rt = row.get("rt") or {}
    return bool(row.get("mine")) or rt.get("state") == OLD or (rt.get("state") == CONFIRMED and rt.get("sent"))


def label(row):
    """A short status for the screen."""
    s = (row.get("rt") or {}).get("state")
    return {WAITING: "waiting for break", BROKE: "broke · waiting for retest", TOUCHED: "retesting",
            CONFIRMED: "✓ retest done", RAN: "ran without retest", FAILED: "retest failed",
            EXPIRED: "no retest"}.get(s)
