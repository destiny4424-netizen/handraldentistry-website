"""The Backtest tab's strategies: the numbers the owner can edit for each one, and a private copy of a strategy's module
with those numbers in force for one backtest run.

Edits change backtests only. The live alerts and paper accounts keep running the module as written: a run with edits
loads its own copy of the module (importlib) and changes the copy, so nothing the live watcher reads is touched.

A param: key (the module's constant), label, kind ("num", "int" or "time"), min, max, step; a "time" is shown as the
clock time of the candle's close, stored in the module as that minus `shift` minutes (5 for a candle's start minute).
"""
import importlib.util
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent

STRATEGIES = [
    {"id": "bt", "name": "Backtest the setups on past sessions (option walls)", "module": "optionbacktest", "params": [
        {"key": "LAST_ENTRY", "label": "Last entry (candle closing at)", "kind": "time", "shift": 5, "min": 600, "max": 905},
        {"key": "EXPIRY_IDLE", "label": "Expiry day: out if no move after (minutes)", "kind": "int", "min": 5, "max": 120, "step": 5},
        {"key": "PULL_MAX", "label": "Pullback trades a side a day (most)", "kind": "int", "min": 0, "max": 6},
        {"key": "STOP_NOISE", "label": "Stop at least this × the recent noise", "kind": "num", "min": 0.5, "max": 6, "step": 0.1},
        {"key": "WILD", "label": "No entry when noise is this × normal", "kind": "num", "min": 1, "max": 6, "step": 0.1}]},
    {"id": "ds", "name": "The index day setup: noise-area breakout", "module": "daysetup", "params": [
        {"key": "LOOKBACK", "label": "Sessions measured for the noise area", "kind": "int", "min": 10, "max": 60},
        {"key": "STOP_WIDTHS", "label": "Stop: noise widths past the boundary", "kind": "num", "min": 0.25, "max": 3, "step": 0.05},
        {"key": "MAX_TRADES", "label": "Trades a day (most)", "kind": "int", "min": 1, "max": 6},
        {"key": "FIRST_CHECK", "label": "First entry (candle closing at)", "kind": "time", "shift": 5, "min": 565, "max": 900},
        {"key": "LAST_ENTRY", "label": "Last entry (candle closing at)", "kind": "time", "shift": 5, "min": 570, "max": 905},
        {"key": "SQUARE_OFF", "label": "Close everything (candle closing at)", "kind": "time", "shift": 5, "min": 600, "max": 925}]},
    {"id": "ss", "name": "Option selling: short strangle on range days", "module": "optionsell", "params": [
        {"key": "ENTRY", "label": "Sell at (candle closing at)", "kind": "time", "shift": 5, "min": 565, "max": 870},
        {"key": "SQUARE_OFF", "label": "Buy back by (candle closing at)", "kind": "time", "shift": 5, "min": 600, "max": 925},
        {"key": "DELTA", "label": "Strike sold: about this delta", "kind": "num", "min": 0.05, "max": 0.45, "step": 0.01},
        {"key": "STOP_MULT", "label": "Stop: premium × this", "kind": "num", "min": 1.1, "max": 5, "step": 0.05},
        {"key": "STRADDLE_STOP", "label": "Straddle benchmark stop: premium × this", "kind": "num", "min": 1.05, "max": 3, "step": 0.05},
        {"key": "STRESS_PCT", "label": "Bad-day loss allowed (% of the account)", "kind": "num", "min": 1, "max": 50, "step": 0.5}]},
    {"id": "vt", "name": "YouTube strategy test: NIFTY previous-day high / low breakout", "module": "videotest", "params": [
        {"key": "STOP", "label": "Stop (points); targets are 2× and 1.5× it", "kind": "num", "min": 5, "max": 300, "step": 1},
        {"key": "MAX_TRADES", "label": "Trades a day (most)", "kind": "int", "min": 1, "max": 6},
        {"key": "LAST_ENTRY", "label": "Last entry (candle closing at)", "kind": "time", "shift": 5, "min": 570, "max": 905}]},
    {"id": "em", "name": "Instagram strategy test: the \"5 EMA Short\"", "module": "ema5", "params": [
        {"key": "PERIOD", "label": "EMA length (candles)", "kind": "int", "min": 2, "max": 50},
        {"key": "GREENS", "label": "Green candles above the EMA before the alert", "kind": "int", "min": 1, "max": 6},
        {"key": "ALERT_LIFE", "label": "Alert stays valid for (candles)", "kind": "int", "min": 1, "max": 6},
        {"key": "T1", "label": "Target 1 (× the risk)", "kind": "num", "min": 0.5, "max": 10, "step": 0.1},
        {"key": "T2", "label": "Target 2 (× the risk)", "kind": "num", "min": 0.5, "max": 10, "step": 0.1},
        {"key": "MAX_TRADES", "label": "Trades a day (most)", "kind": "int", "min": 1, "max": 20},
        {"key": "LAST_ENTRY", "label": "Entries until (candle starting at)", "kind": "time", "shift": 0, "min": 570, "max": 910},
        {"key": "RISK_RS", "label": "₹ risked a trade (the reel's sizing)", "kind": "int", "min": 100, "max": 100000, "step": 100}]},
]
BY_ID = {s["id"]: s for s in STRATEGIES}


def _mod(name):
    return sys.modules.get(name) or importlib.import_module(name)


def shown(p, module_value):
    """The value as the page shows it (a time: its candle's close, as minutes of the day)."""
    return module_value + p.get("shift", 0) if p["kind"] == "time" else module_value


def defaults(sid):
    m = _mod(BY_ID[sid]["module"])
    return {p["key"]: shown(p, getattr(m, p["key"])) for p in BY_ID[sid]["params"]}


def clean(sid, values):
    """Only known keys, inside their limits, of the right type; values equal to the default are dropped.
    Returns (kept, errors)."""
    if sid not in BY_ID:
        return {}, ["Unknown strategy."]
    base, kept, errors = defaults(sid), {}, []
    for p in BY_ID[sid]["params"]:
        if p["key"] not in (values or {}):
            continue
        try:
            v = float(values[p["key"]])
        except (TypeError, ValueError):
            errors.append(f"{p['label']}: not a number.")
            continue
        if p["kind"] in ("int", "time"):
            v = int(round(v))
        if not p["min"] <= v <= p["max"]:
            lo, hi = (hhmm(p["min"]), hhmm(p["max"])) if p["kind"] == "time" else (f"{p['min']:g}", f"{p['max']:g}")
            errors.append(f"{p['label']}: must be between {lo} and {hi}.")
            continue
        if v != base[p["key"]]:
            kept[p["key"]] = v
    if sid == "em" and not errors:
        t1, t2 = kept.get("T1", base["T1"]), kept.get("T2", base["T2"])
        if t1 == t2:
            errors.append("Target 1 and target 2 must differ.")
    return kept, errors


def hhmm(m):
    return f"{int(m) // 60:02d}:{int(m) % 60:02d}"


def describe(sid, values):
    """['Stop (points)…: 40 (was 30)', …] for a report run with edits."""
    base, out = defaults(sid), []
    for p in BY_ID[sid]["params"]:
        if p["key"] in values:
            f = (lambda v: hhmm(v)) if p["kind"] == "time" else (lambda v: f"{v:g}")
            out.append(f"{p['label']}: {f(values[p['key']])} (was {f(base[p['key']])})")
    return out


def module(sid, values):
    """The strategy's module for one backtest: the normal one when nothing is edited, else a private copy with the
    edits in force."""
    name = BY_ID[sid]["module"]
    if not values:
        return _mod(name)
    spec = importlib.util.spec_from_file_location(f"_bt_{name}", HERE / f"{name}.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    for p in BY_ID[sid]["params"]:
        if p["key"] in values:
            v = values[p["key"]]
            setattr(m, p["key"], v - p.get("shift", 0) if p["kind"] == "time" else v)
    if sid == "vt" and "STOP" in values:                      # the two targets stay 1:2 and 1:1.5 of the stop
        m.TARGETS = (2 * m.STOP, 1.5 * m.STOP)
    return m


def view(sid, values, hidden):
    base = defaults(sid)
    return {"id": sid, "name": BY_ID[sid]["name"], "hidden": sid in hidden, "edited": describe(sid, values),
            "params": [dict(p, value=values.get(p["key"], base[p["key"]]), default=base[p["key"]])
                       for p in BY_ID[sid]["params"]]}
