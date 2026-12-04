"""Scheduled market events for the Options Lab: RBI policy, the Union Budget and the US Fed (FOMC).

One calendar for both apps: the dates are read from Meridian's `_scanner/events.py` (the same checkout on the
droplet, so its yearly update reaches here on the next restart); the copy below is the fallback.

What they change here:
  - on the day: no new intraday entries in the minutes around the announcement (exits and stops still work);
  - overnight: no BTST/STBT is bought when RBI or the Budget is the next morning, or a Fed decision lands tonight
    (its statement comes at 11:30 PM–12:30 AM IST, so Indian options react at the next open);
  - a banner at the top of the app, and the same rules in the backtest.
"""
import ast
from datetime import date, timedelta
from pathlib import Path

FOMC = ["2026-01-28", "2026-03-18", "2026-04-29", "2026-06-17", "2026-07-29", "2026-09-16",
        "2026-10-28", "2026-12-09",
        "2027-01-27", "2027-03-17", "2027-04-28", "2027-06-09", "2027-07-28", "2027-09-15",
        "2027-10-27", "2027-12-08"]
RBI = ["2026-04-08", "2026-06-05", "2026-08-05", "2026-10-07", "2026-12-04", "2027-02-05"]
BUDGET = ["2027-02-01"]

# Candles (by their start minute) when no new intraday entry is taken on the day itself.
WINDOWS = {"RBI": (9 * 60 + 45, 10 * 60 + 30), "BUDGET": (10 * 60 + 45, 13 * 60)}
INFO = {"RBI": ("RBI policy decision", "10:00 AM", "Rate decision: banks swing most, so BANK NIFTY more than NIFTY."),
        "BUDGET": ("Union Budget", "11:00 AM", "The whole market swings during the speech."),
        "FOMC": ("US Fed (FOMC) decision", "11:30 PM IST", "Announced tonight India time: tomorrow's open can gap.")}


def _from_meridian():
    """FOMC / RBI / BUDGET lists from Meridian's events.py, read as text (nothing of it is run)."""
    f = Path(__file__).resolve().parent.parent / "_scanner" / "events.py"
    try:
        tree = ast.parse(f.read_text())
    except (OSError, SyntaxError):
        return {}
    out = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            name = node.targets[0].id
            if name in ("FOMC", "RBI", "BUDGET"):
                try:
                    val = ast.literal_eval(node.value)
                except ValueError:
                    continue
                if isinstance(val, list) and all(isinstance(x, str) for x in val):
                    out[name] = val
    return out


_m = _from_meridian()
DATES = {k: sorted(set(globals()[k]) | set(_m.get(k, []))) for k in ("FOMC", "RBI", "BUDGET")}


def _when(kind, d):
    if kind == "FOMC" and not 3 <= d.month <= 10:
        return "12:30 AM IST (after midnight)"               # US winter time
    return INFO[kind][1]


def on(day):
    """Events on `day`: [{"kind", "name", "when", "note"}]."""
    d = day.isoformat()
    return [dict(kind=k, name=INFO[k][0], when=_when(k, day), note=INFO[k][2]) for k in ("RBI", "BUDGET", "FOMC") if d in DATES[k]]


def entry_block(day):
    """[(first, last)] candle start minutes with no new intraday entry on `day`."""
    d = day.isoformat()
    return [WINDOWS[k] for k in ("RBI", "BUDGET") if d in DATES[k]]


def overnight_risk(day, next_day=None):
    """Why holding overnight from `day` meets a scheduled event (None if it doesn't): a Fed decision tonight,
    or RBI / Budget on the next trading day (the next weekday when it isn't known)."""
    if day.isoformat() in DATES["FOMC"]:
        return "US Fed decision tonight"
    nd = next_day or day + timedelta(days=3 if day.weekday() == 4 else 1)
    for k in ("RBI", "BUDGET"):
        if nd.isoformat() in DATES[k]:
            return f"{INFO[k][0]} tomorrow at {INFO[k][1]}"
    return None


def upcoming(day, days=10):
    """Events from today to `days` ahead, soonest first."""
    out = []
    for k in ("RBI", "BUDGET", "FOMC"):
        for s in DATES[k]:
            d = date.fromisoformat(s)
            if day <= d <= day + timedelta(days=days):
                lbl = "Today" if d == day else "Tomorrow" if d == day + timedelta(days=1) else d.strftime("%a %d %b")
                out.append({"date": s, "label": lbl, "kind": k, "name": INFO[k][0], "when": _when(k, d), "note": INFO[k][2]})
    return sorted(out, key=lambda e: e["date"])
