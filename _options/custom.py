"""My strategies: trading setups the owner builds (or Claude reads out of a PDF), backtested on the index.

A strategy is plain data (a dict, kept in strategies.json), so it can be edited in the Backtest tab:

    tf          candle size in minutes: 5, 10, 15, 30 or 60 (made from the index's 5-minute candles)
    side        "long", "short" or "both" (with "both", the short side mirrors the long rules: above ↔ below,
                high ↔ low, green ↔ red, crosses up ↔ crosses down, RSI 60 ↔ 40)
    conditions  rules that must ALL hold on the closed signal candle (see KINDS)
    entry       at the signal candle's close, or when a later candle breaks its high (low for a short), within N candles
    stop        points, % of price, × ATR, past the signal candle, past the last N candles' swing, or past an EMA
    target      × risk (R), points, % or none; optional stop to entry once some R up, and a trailing exit
    session     entry window, square-off time, trades a day (one at a time)

Trades are on the index price; results per futures lot after costs (videotest.costs: brokerage, STT, charges,
GST, stamp, 1 point slippage each way). If one candle reaches both the stop and the target, the stop is counted.
"""
import copy
import re

import videotest

OPEN = 9 * 60 + 15
CLOSE = 15 * 60 + 30
TFS = (5, 10, 15, 30, 60)
MAX_CONDITIONS = 12

KINDS = {
    "price_ema": "Price vs a moving average (EMA / SMA)",
    "ema_cross": "Moving average crosses another",
    "ema_order": "Moving averages lined up",
    "ema_slope": "Moving average rising / falling",
    "breakout": "Breakout of a level (day, week, pivots, CPR)",
    "fib": "Fibonacci retracement",
    "vwap": "VWAP",
    "rsi": "RSI",
    "macd": "MACD",
    "supertrend": "Supertrend",
    "bollinger": "Bollinger Bands",
    "stoch": "Stochastic",
    "adx": "ADX (trend strength)",
    "volume": "Volume spike (stocks only)",
    "pattern": "Candlestick pattern",
    "chart": "Chart pattern",
    "candle": "Candle colour and body",
    "streak": "Candles in a row",
    "gap": "Gap at the open",
}
KIND_GROUPS = [
    ["Moving averages", ["price_ema", "ema_cross", "ema_order", "ema_slope"]],
    ["Levels", ["breakout", "fib", "vwap", "gap"]],
    ["Indicators", ["rsi", "macd", "supertrend", "bollinger", "stoch", "adx", "volume"]],
    ["Patterns", ["pattern", "chart", "candle", "streak"]],
]
LEVELS = {"pdh": "previous day's high", "pdl": "previous day's low", "pdc": "previous day's close",
          "orh": "opening range high", "orl": "opening range low", "dayhigh": "day's high so far",
          "daylow": "day's low so far", "nhigh": "high of the last N candles", "nlow": "low of the last N candles",
          "pwh": "previous week's high", "pwl": "previous week's low",
          "pivot": "pivot point (P)", "r1": "pivot R1", "s1": "pivot S1", "r2": "pivot R2", "s2": "pivot S2",
          "cpr_top": "CPR top", "cpr_bottom": "CPR bottom"}
MIRROR_LEVEL = {"pdh": "pdl", "pdl": "pdh", "orh": "orl", "orl": "orh", "dayhigh": "daylow", "daylow": "dayhigh",
                "nhigh": "nlow", "nlow": "nhigh", "pdc": "pdc", "pwh": "pwl", "pwl": "pwh", "pivot": "pivot",
                "r1": "s1", "s1": "r1", "r2": "s2", "s2": "r2", "cpr_top": "cpr_bottom", "cpr_bottom": "cpr_top"}
FIB_RATIOS = ("0.236", "0.382", "0.5", "0.618", "0.786", "zone")
FIB_SWINGS = {"pdr": "previous day's range", "today": "the day's range so far", "nswing": "the last N candles' swing"}
# Candlestick patterns, named for the bullish (buy) side; "down" is the bearish twin.
PATTERNS = {"engulfing": ("bullish engulfing", "bearish engulfing"), "hammer": ("hammer / bullish pin bar", "shooting star / bearish pin bar"),
            "morning_star": ("morning star", "evening star"), "piercing": ("piercing line", "dark cloud cover"),
            "three_soldiers": ("three white soldiers", "three black crows"), "inside_break": ("inside bar broken upward", "inside bar broken downward"),
            "marubozu": ("green marubozu (no wicks)", "red marubozu (no wicks)"), "tweezer": ("tweezer bottom", "tweezer top"),
            "doji": ("doji", "doji")}
PATTERN_LABELS = {"engulfing": "Engulfing", "hammer": "Hammer / pin bar / shooting star", "morning_star": "Morning / evening star",
                  "piercing": "Piercing line / dark cloud", "three_soldiers": "Three soldiers / crows",
                  "inside_break": "Inside bar breakout", "marubozu": "Marubozu", "tweezer": "Tweezer bottom / top", "doji": "Doji"}
CHART_LABELS = {"double_bottom": "Double bottom / top", "range_breakout": "Range (box) breakout", "triangle": "Triangle breakout",
                "flag": "Flag breakout", "hh_hl": "Higher highs & lows / lower highs & lows"}
CHARTS = {"double_bottom": ("double bottom: close above its neckline", "double top: close below its neckline"),
          "range_breakout": ("breakout up from a tight range (box)", "breakdown from a tight range (box)"),
          "triangle": ("triangle breakout up", "triangle breakdown"),
          "flag": ("bull flag breakout", "bear flag breakdown"),
          "hh_hl": ("uptrend: higher highs and higher lows", "downtrend: lower highs and lower lows")}
STOPS = {"points": "points", "pct": "% of price", "atr": "× ATR", "signal": "past the signal candle",
         "swing": "past the swing of the last N candles", "ema": "past an EMA"}
TARGETS = {"r": "× risk (R)", "points": "points", "pct": "% of price", "none": "no target"}
TRAILS = {"none": "none", "ema": "close back across an EMA", "candle": "previous candle's low (high for a short)",
          "supertrend": "Supertrend (10, 3) turns against it"}

TEMPLATE = {
    "name": "EMA 9 / 21 crossover with trend",
    "notes": "",
    "source": "",
    "tf": 15,
    "side": "both",
    "conditions": [
        {"kind": "ema_cross", "fast": 9, "slow": 21, "dir": "up", "within": 1},
        {"kind": "price_ema", "period": 50, "op": "above", "price": "close"},
    ],
    "entry": {"mode": "close", "valid": 2, "from": "09:30", "until": "14:30"},
    "stop": {"type": "swing", "value": 0, "n": 3, "period": 20, "buffer": 5, "min_risk": 0, "max_risk": 0},
    "target": {"type": "r", "value": 2},
    "manage": {"breakeven_r": 0, "trail": "none", "trail_period": 9},
    "session": {"square_off": "15:15", "max_trades": 2},
}


# ── Checking a strategy ─────────────────────────────────────────────────────────────────────────
def hhmm(m):
    return f"{m // 60:02d}:{m % 60:02d}"


def mins(v, default):
    m = re.fullmatch(r"\s*(\d{1,2})[:.](\d{2})\s*", str(v or ""))
    if not m:
        return default
    return int(m.group(1)) * 60 + int(m.group(2))


def _num(v, lo, hi, default, whole=False, errors=None, label=""):
    try:
        x = float(v)
        if x != x:                                            # NaN
            raise ValueError
    except (TypeError, ValueError):
        return default
    if x < lo or x > hi:
        if errors is not None:
            errors.append(f"{label} must be between {lo:g} and {hi:g}.")
        x = min(max(x, lo), hi)
    return int(round(x)) if whole else round(x, 4)


def _pick(v, allowed, default):
    v = str(v or "").strip().lower()
    return v if v in allowed else default


def clean_condition(c, errors):
    """A condition as the engine needs it, or None if it can't be understood."""
    if not isinstance(c, dict):
        return None
    k = _pick(c.get("kind") or c.get("type"), KINDS, None)
    if not k:
        return None
    P = lambda key, d, lo=1, hi=400: _num(c.get(key), lo, hi, d, True, errors, f"{KINDS[k]}: {key}")   # noqa: E731
    up = lambda key="dir": _pick(c.get(key), ("up", "down"), "up")                                   # noqa: E731
    above = lambda: _pick(c.get("op"), ("above", "below"), "above")                                  # noqa: E731
    ma = lambda: _pick(str(c.get("ma") or "ema").lower(), ("ema", "sma"), "ema")                      # noqa: E731
    pct = lambda key, d, lo=0, hi=100: _num(c.get(key), lo, hi, d, False, errors, f"{KINDS[k]}: {key}")  # noqa: E731
    if k == "price_ema":
        return {"kind": k, "period": P("period", 20), "op": above(), "price": _pick(c.get("price"), ("close", "low", "high"), "close"),
                "ma": ma()}
    if k == "ema_cross":
        fast, slow = P("fast", 9), P("slow", 21)
        if fast >= slow:
            errors.append("EMA crosses EMA: the fast EMA must be shorter than the slow one.")
            fast, slow = min(fast, slow), max(fast, slow) + (fast == slow)
        return {"kind": k, "fast": fast, "slow": slow, "dir": up(), "within": P("within", 1, 1, 20), "ma": ma()}
    if k == "ema_order":
        ps = c.get("periods")
        if isinstance(ps, str):
            ps = re.findall(r"\d+", ps)
        ps = [_num(p, 1, 400, None, True) for p in (ps if isinstance(ps, list) else [])]
        ps = sorted({p for p in ps if p})
        if len(ps) < 2:
            errors.append("EMAs lined up needs at least two EMAs (for example 9, 21, 50).")
            ps = [9, 21, 50]
        return {"kind": k, "periods": ps[:5], "dir": up(), "ma": ma()}
    if k == "ema_slope":
        return {"kind": k, "period": P("period", 20), "dir": up(), "bars": P("bars", 3, 1, 50), "ma": ma()}
    if k == "breakout":
        lvl = _pick(c.get("level"), LEVELS, "pdh")
        return {"kind": k, "level": lvl, "dir": up(), "mode": _pick(c.get("mode"), ("cross", "beyond"), "cross"),
                "n": P("n", 10, 2, 200), "minutes": _num(c.get("minutes"), 5, 120, 15, True, errors, "Opening range minutes"),
                "buffer": _num(c.get("buffer"), 0, 500, 0, False, errors, "Breakout buffer")}
    if k == "rsi":
        return {"kind": k, "period": P("period", 14, 2, 100), "op": above(),
                "value": _num(c.get("value"), 1, 99, 50, False, errors, "RSI value")}
    if k == "vwap":
        return {"kind": k, "op": above(), "mode": _pick(c.get("mode"), ("side", "cross", "bounce"), "side")}
    if k == "fib":
        r = str(c.get("ratio") or "0.618")
        r = {"0.50": "0.5", "50": "0.5", "61.8": "0.618", "38.2": "0.382", "78.6": "0.786", "23.6": "0.236"}.get(r, r)
        return {"kind": k, "dir": up(), "ratio": _pick(r, FIB_RATIOS, "0.618"), "swing": _pick(c.get("swing"), FIB_SWINGS, "pdr"),
                "mode": _pick(c.get("mode"), ("bounce", "hold"), "bounce"), "n": P("n", 30, 5, 300)}
    if k == "macd":
        f, sl = P("fast", 12, 2, 100), P("slow", 26, 3, 200)
        if f >= sl:
            errors.append("MACD: the fast length must be shorter than the slow one.")
            f, sl = min(f, sl), max(f, sl) + (f == sl)
        return {"kind": k, "fast": f, "slow": sl, "signal": P("signal", 9, 2, 50), "dir": up(),
                "mode": _pick(c.get("mode"), ("cross", "above", "zero", "zero_cross", "hist"), "cross"), "within": P("within", 1, 1, 20)}
    if k == "supertrend":
        return {"kind": k, "period": P("period", 10, 2, 100), "mult": pct("mult", 3, 0.5, 10), "dir": up(),
                "mode": _pick(c.get("mode"), ("trend", "flip"), "trend"), "within": P("within", 1, 1, 20)}
    if k == "bollinger":
        return {"kind": k, "period": P("period", 20, 5, 200), "std": pct("std", 2, 0.5, 5), "dir": up(),
                "mode": _pick(c.get("mode"), ("breakout", "bounce", "middle", "squeeze"), "breakout"), "n": P("n", 20, 5, 300)}
    if k == "stoch":
        return {"kind": k, "k": P("k", 14, 2, 100), "d": P("d", 3, 1, 20), "smooth": P("smooth", 3, 1, 20),
                "op": _pick(c.get("op"), ("above", "below", "cross_up", "cross_down"), "cross_up"),
                "value": pct("value", 20, 0, 100)}
    if k == "adx":
        return {"kind": k, "period": P("period", 14, 2, 100), "op": above(), "value": pct("value", 25, 1, 99),
                "di": _pick(c.get("di"), ("any", "up", "down"), "up")}
    if k == "volume":
        return {"kind": k, "mult": pct("mult", 1.5, 0.1, 20), "n": P("n", 20, 2, 200)}
    if k == "pattern":
        return {"kind": k, "name": _pick(c.get("name"), PATTERNS, "engulfing"), "dir": up()}
    if k == "chart":
        return {"kind": k, "name": _pick(c.get("name"), CHARTS, "double_bottom"), "dir": up(), "n": P("n", 30, 6, 300),
                "tol": pct("tol", 0.5, 0.05, 10)}
    if k == "candle":
        return {"kind": k, "color": _pick(c.get("color"), ("green", "red", "any"), "green"),
                "body_pct": _num(c.get("body_pct"), 0, 100, 0, False, errors, "Candle body %")}
    if k == "streak":
        return {"kind": k, "color": _pick(c.get("color"), ("green", "red"), "green"), "count": P("count", 2, 2, 10)}
    return {"kind": k, "dir": up(), "pct": _num(c.get("pct"), 0, 10, 0.3, False, errors, "Gap %")}


def clean(spec):
    """(spec as the engine runs it, list of problems). Unknown or missing values take sensible defaults."""
    errors = []
    s = spec if isinstance(spec, dict) else {}
    out = {"name": str(s.get("name") or "").strip()[:80] or "My strategy",
           "notes": str(s.get("notes") or "").strip()[:4000],
           "source": str(s.get("source") or "").strip()[:200],
           "tf": int(_num(s.get("tf"), 5, 60, 15, True)), "side": _pick(s.get("side"), ("long", "short", "both"), "both")}
    if out["tf"] not in TFS:
        out["tf"] = min(TFS, key=lambda t: abs(t - out["tf"]))
    conds = [x for x in (clean_condition(c, errors) for c in (s.get("conditions") or [])[:MAX_CONDITIONS]) if x]
    if not conds:
        errors.append("Add at least one entry condition.")
    out["conditions"] = conds
    e = s.get("entry") if isinstance(s.get("entry"), dict) else {}
    out["entry"] = {"mode": _pick(e.get("mode"), ("close", "break"), "close"),
                    "valid": _num(e.get("valid"), 1, 20, 2, True, errors, "Break within (candles)"),
                    "from": hhmm(min(max(mins(e.get("from"), OPEN + 15), OPEN), CLOSE - 5)),
                    "until": hhmm(min(max(mins(e.get("until"), 14 * 60 + 30), OPEN), CLOSE - 5))}
    if mins(out["entry"]["until"], 0) < mins(out["entry"]["from"], 0):
        errors.append("The entry window ends before it starts.")
    st = s.get("stop") if isinstance(s.get("stop"), dict) else {}
    out["stop"] = {"type": _pick(st.get("type"), STOPS, "signal"),
                   "value": _num(st.get("value"), 0, 1000, 0, False, errors, "Stop value"),
                   "n": _num(st.get("n"), 1, 50, 3, True, errors, "Swing candles"),
                   "period": _num(st.get("period"), 1, 400, 20, True, errors, "Stop EMA"),
                   "buffer": _num(st.get("buffer"), 0, 500, 0, False, errors, "Stop buffer"),
                   "min_risk": _num(st.get("min_risk"), 0, 2000, 0, False, errors, "Smallest risk"),
                   "max_risk": _num(st.get("max_risk"), 0, 5000, 0, False, errors, "Largest risk")}
    if out["stop"]["type"] in ("points", "pct", "atr") and not out["stop"]["value"]:
        errors.append("Give the stop a size (points, % or × ATR).")
    t = s.get("target") if isinstance(s.get("target"), dict) else {}
    out["target"] = {"type": _pick(t.get("type"), TARGETS, "r"), "value": _num(t.get("value"), 0, 1000, 2, False, errors, "Target")}
    if out["target"]["type"] != "none" and not out["target"]["value"]:
        errors.append("Give the target a size, or choose no target.")
    mg = s.get("manage") if isinstance(s.get("manage"), dict) else {}
    out["manage"] = {"breakeven_r": _num(mg.get("breakeven_r"), 0, 20, 0, False, errors, "Stop to entry at"),
                     "trail": _pick(mg.get("trail"), TRAILS, "none"),
                     "trail_period": _num(mg.get("trail_period"), 1, 400, 9, True, errors, "Trailing EMA")}
    se = s.get("session") if isinstance(s.get("session"), dict) else {}
    out["session"] = {"square_off": hhmm(min(max(mins(se.get("square_off"), 15 * 60 + 15), OPEN + 5), CLOSE)),
                      "max_trades": _num(se.get("max_trades"), 1, 20, 2, True, errors, "Trades a day")}
    return out, errors


def mirror(c):
    """The same condition for the other side."""
    c = dict(c)
    swap = {"up": "down", "down": "up", "above": "below", "below": "above", "green": "red", "red": "green",
            "low": "high", "high": "low"}
    for key in ("dir", "op", "color"):
        if key == "op" and c["kind"] in ("stoch", "adx"):     # handled below / ADX strength has no side
            continue
        if c.get(key) in swap:
            c[key] = swap[c[key]]
    if c["kind"] == "price_ema" and c.get("price") in ("low", "high"):
        c["price"] = swap[c["price"]]
    if c["kind"] == "breakout":
        c["level"] = MIRROR_LEVEL[c["level"]]
    if c["kind"] == "rsi":
        c["value"] = round(100 - c["value"], 4)
    if c["kind"] == "stoch":
        c["op"] = {"above": "below", "below": "above", "cross_up": "cross_down", "cross_down": "cross_up"}[c["op"]]
        c["value"] = round(100 - c["value"], 4)
    if c["kind"] == "adx":
        c["di"] = {"up": "down", "down": "up"}.get(c["di"], c["di"])
    return c


# ── Plain words ─────────────────────────────────────────────────────────────────────────────────
def _g(x):
    return f"{x:g}"


def say(c):
    k = c["kind"]
    MA = (c.get("ma") or "ema").upper()
    upw = c.get("dir") == "up"
    if k == "price_ema":
        what = {"close": "closes", "low": "whole candle (its low)", "high": "whole candle (its high)"}[c["price"]]
        return f"Candle {what} {c['op']} {MA} {c['period']}" if c["price"] == "close" else f"The {what} is {c['op']} {MA} {c['period']}"
    if k == "ema_cross":
        when = "on this candle" if c["within"] == 1 else f"within the last {c['within']} candles"
        return f"{MA} {c['fast']} crosses {'above' if upw else 'below'} {MA} {c['slow']} {when}"
    if k == "ema_order":
        sign = " > " if upw else " < "
        return f"{MA}s lined up: " + sign.join(f"{MA} {p}" for p in c["periods"])
    if k == "ema_slope":
        return f"{MA} {c['period']} {'rising' if upw else 'falling'} over the last {c['bars']} candles"
    if k == "breakout":
        lvl = LEVELS[c["level"]]
        if c["level"] in ("nhigh", "nlow"):
            lvl = f"{'high' if c['level'] == 'nhigh' else 'low'} of the last {c['n']} candles"
        if c["level"] in ("orh", "orl"):
            lvl += f" (first {c['minutes']} min)"
        buf = f" by {_g(c['buffer'])} points" if c["buffer"] else ""
        if c["mode"] == "cross":
            return f"Candle closes {'above' if upw else 'below'} the {lvl}{buf} (a fresh break)"
        return f"Price is {'above' if upw else 'below'} the {lvl}{buf}"
    if k == "rsi":
        return f"RSI {c['period']} {c['op']} {_g(c['value'])}"
    if k == "vwap":
        if c["mode"] == "cross":
            return f"Candle closes {c['op']} VWAP, crossing it on this candle"
        if c["mode"] == "bounce":
            return ("Candle dips to VWAP and closes back above it" if c["op"] == "above"
                    else "Candle rises to VWAP and closes back below it")
        return f"Candle closes {c['op']} VWAP"
    if k == "fib":
        sw = FIB_SWINGS[c["swing"]] if c["swing"] != "nswing" else f"the last {c['n']} candles' swing"
        lvl = "the 0.5-0.618 golden zone" if c["ratio"] == "zone" else f"the {c['ratio']} Fibonacci level"
        move = "pulls back to" if upw else "rallies to"
        if c["mode"] == "hold" and c["ratio"] != "zone":
            return f"Price holds {'above' if upw else 'below'} {lvl} of {sw} ({'up' if upw else 'down'} move)"
        return f"Price {move} {lvl} of {sw} and closes back {'above' if upw else 'below'} it"
    if k == "macd":
        nm = f"MACD {c['fast']}/{c['slow']}/{c['signal']}"
        when = "" if c["within"] == 1 else f" within the last {c['within']} candles"
        return {"cross": f"{nm} line crosses {'above' if upw else 'below'} its signal line{when or ' on this candle'}",
                "above": f"{nm} line is {'above' if upw else 'below'} its signal line",
                "zero": f"{nm} line is {'above' if upw else 'below'} zero",
                "zero_cross": f"{nm} line crosses {'above' if upw else 'below'} zero{when or ' on this candle'}",
                "hist": f"{nm} histogram {'rising' if upw else 'falling'}"}[c["mode"]]
    if k == "supertrend":
        nm = f"Supertrend ({c['period']}, {_g(c['mult'])})"
        if c["mode"] == "flip":
            when = "on this candle" if c["within"] == 1 else f"within the last {c['within']} candles"
            return f"{nm} turns {'up (buy)' if upw else 'down (sell)'} {when}"
        return f"{nm} is {'up: price above it' if upw else 'down: price below it'}"
    if k == "bollinger":
        nm = f"Bollinger Bands ({c['period']}, {_g(c['std'])})"
        return {"breakout": f"Candle closes {'above the upper' if upw else 'below the lower'} band of the {nm}",
                "bounce": (f"Candle touches the lower band of the {nm} and closes back inside" if upw
                           else f"Candle touches the upper band of the {nm} and closes back inside"),
                "middle": f"Candle closes {'above' if upw else 'below'} the middle band of the {nm}",
                "squeeze": f"{nm} squeeze: the bands are the narrowest of the last {c['n']} candles"}[c["mode"]]
    if k == "stoch":
        nm = f"Stochastic ({c['k']}, {c['d']}, {c['smooth']})"
        if c["op"] in ("cross_up", "cross_down"):
            zone = ""
            if c["value"]:
                zone = f" below {_g(c['value'])}" if c["op"] == "cross_up" else f" above {_g(c['value'])}"
            return f"{nm} %K crosses {'above' if c['op'] == 'cross_up' else 'below'} %D{zone}"
        return f"{nm} %K {c['op']} {_g(c['value'])}"
    if k == "adx":
        di = {"any": "", "up": " with +DI above −DI (buyers in control)", "down": " with −DI above +DI (sellers in control)"}[c["di"]]
        return f"ADX {c['period']} {c['op']} {_g(c['value'])}{di}"
    if k == "volume":
        return f"Volume at least {_g(c['mult'])}× the average of the last {c['n']} candles (stocks only)"
    if k == "pattern":
        return ("Doji candle (tiny body)" if c["name"] == "doji"
                else "Candlestick pattern: " + PATTERNS[c["name"]][0 if upw else 1])
    if k == "chart":
        nm = CHARTS[c["name"]][0 if upw else 1]
        extra = {"double_bottom": f", the two {'lows' if upw else 'highs'} within {_g(c['tol'])}%",
                 "range_breakout": f", the box no taller than {_g(c['tol'])}% of price"}.get(c["name"], "")
        return f"Chart pattern: {nm} (last {c['n']} candles{extra})"
    if k == "candle":
        col = "Any colour candle" if c["color"] == "any" else f"A {c['color']} candle"
        return col + (f" with a body of at least {_g(c['body_pct'])}% of its range" if c["body_pct"] else "")
    if k == "streak":
        return f"{c['count']} {c['color']} candles in a row"
    return f"Day opened with a gap {c['dir']} of at least {_g(c['pct'])}%"


def describe(s):
    """The strategy in plain sentences, for its card."""
    side = {"long": "Buys only", "short": "Sells only", "both": "Buys and sells (sells mirror the rules)"}[s["side"]]
    lines = [f"{s['tf']}-minute candles. {side}."]
    for i, c in enumerate(s["conditions"]):
        t = say(c)
        keep = t.split(" ")[0].isupper() or t.startswith(("Bollinger", "Stochastic", "Supertrend", "Doji", "Chart", "Candlestick"))
        lines.append("When: " + t if i == 0 else "and " + (t if keep else t[0].lower() + t[1:]))
    e = s["entry"]
    if e["mode"] == "close":
        lines.append(f"Entry at the signal candle's close, signals from {e['from']} to {e['until']}.")
    else:
        lines.append(f"Entry when one of the next {e['valid']} candles breaks the signal candle's high (low for a sell), "
                     f"signals from {e['from']} to {e['until']}.")
    st = s["stop"]
    buf = f" + {_g(st['buffer'])} points" if st["buffer"] else ""
    stop = {"points": f"{_g(st['value'])} points", "pct": f"{_g(st['value'])}% of price", "atr": f"{_g(st['value'])} × ATR 14",
            "signal": f"past the signal candle{buf}", "swing": f"past the low / high of the last {st['n']} candles{buf}",
            "ema": f"past EMA {st['period']}{buf}"}[st["type"]]
    lim = []
    if st["min_risk"]:
        lim.append(f"skip if under {_g(st['min_risk'])} points")
    if st["max_risk"]:
        lim.append(f"skip if over {_g(st['max_risk'])} points")
    lines.append("Stop-loss " + stop + (f" ({', '.join(lim)})" if lim else "") + ".")
    t = s["target"]
    tg = {"r": f"{_g(t['value'])} × risk", "points": f"{_g(t['value'])} points", "pct": f"{_g(t['value'])}%",
          "none": "none"}[t["type"]]
    extra = []
    if s["manage"]["breakeven_r"]:
        extra.append(f"stop to entry once {_g(s['manage']['breakeven_r'])}R up")
    if s["manage"]["trail"] == "ema":
        extra.append(f"out on a close back across EMA {s['manage']['trail_period']}")
    if s["manage"]["trail"] == "candle":
        extra.append("stop trails the previous candle")
    if s["manage"]["trail"] == "supertrend":
        extra.append("out when Supertrend (10, 3) turns against it")
    lines.append(f"Target {tg}" + ("; " + "; ".join(extra) if extra else "") +
                 f". Out by {s['session']['square_off']}, at most {s['session']['max_trades']} trades a day.")
    return lines


# ── Candles and indicators ──────────────────────────────────────────────────────────────────────
def resample(bars, tf, vols=None):
    """5-minute (m, o, h, l, c[, volume]) → tf-minute (m, o, h, l, c) candles, keyed by their start minute.
    With vols (a list), each candle's summed volume is appended to it (0 when the data has none)."""
    out, vol = {}, {}
    for b in bars:
        m, o, h, l, c = b[:5]
        v = b[5] if len(b) > 5 else 0
        k = OPEN + (m - OPEN) // tf * tf
        if k in out:
            _, o0, h0, l0, _ = out[k]
            out[k] = (k, o0, max(h0, h), min(l0, l), c)
            vol[k] += v
        else:
            out[k] = (k, o, h, l, c)
            vol[k] = v
    if vols is not None:
        vols += [vol[k] for k in sorted(out)]
    return [out[k] for k in sorted(out)]


def _sma(xs, p):
    out, run = [], 0.0
    for i, x in enumerate(xs):
        run += x
        if i >= p:
            run -= xs[i - p]
        out.append(run / min(i + 1, p))
    return out


def _ema_of(xs, p):
    k, out, e = 2 / (p + 1), [], None
    for x in xs:
        e = x if e is None else e + k * (x - e)
        out.append(e)
    return out


class Series:
    """Every test day's tf candles in one line, so indicators carry over from day to day."""

    def __init__(self, days, tf):
        self.days = sorted(days)
        self.raw = days
        self.c = []                                           # (day, m, o, h, l, c)
        self.v = []                                           # each candle's volume (0: none, as on the index)
        self.start = {}
        for d in self.days:
            self.start[d] = len(self.c)
            self.c += [(d,) + b for b in resample(days[d], tf, self.v)]
        self.has_volume = any(self.v)
        self.cache = {}

    def _get(self, key, make):
        if key not in self.cache:
            self.cache[key] = make()
        return self.cache[key]

    def closes(self):
        return self._get(("close",), lambda: [x[5] for x in self.c])

    def ma(self, kind, p):
        return self.sma(p) if kind == "sma" else self.ema(p)

    def sma(self, p):
        return self._get(("sma", p), lambda: _sma(self.closes(), p))

    def macd(self, f, sl, sig):
        def make():
            line = [a - b for a, b in zip(self.ema(f), self.ema(sl))]
            sg = _ema_of(line, sig)
            return line, sg, [a - b for a, b in zip(line, sg)]
        return self._get(("macd", f, sl, sig), make)

    def supertrend(self, p, mult):
        """(line, trend) with trend +1 (up: price above the line) or -1."""
        def make():
            atr = self.atr(p)
            line, trend, fu, fl, t, prev = [], [], None, None, 1, None
            for i, x in enumerate(self.c):
                hl2 = (x[3] + x[4]) / 2
                bu, bl = hl2 + mult * atr[i], hl2 - mult * atr[i]
                if fu is None:
                    fu, fl = bu, bl
                else:
                    fu = bu if (bu < fu or prev > fu) else fu
                    fl = bl if (bl > fl or prev < fl) else fl
                if t == 1 and x[5] < fl:
                    t = -1
                elif t == -1 and x[5] > fu:
                    t = 1
                line.append(fl if t == 1 else fu)
                trend.append(t)
                prev = x[5]
            return line, trend
        return self._get(("st", p, mult), make)

    def bollinger(self, p, k):
        def make():
            cl, mid = self.closes(), self.sma(p)
            up, lo = [], []
            for i in range(len(cl)):
                w = cl[max(0, i - p + 1):i + 1]
                sd = (sum((x - mid[i]) ** 2 for x in w) / len(w)) ** 0.5
                up.append(mid[i] + k * sd)
                lo.append(mid[i] - k * sd)
            return mid, up, lo
        return self._get(("bb", p, k), make)

    def stoch(self, k, d, smooth):
        def make():
            raw = []
            for i in range(len(self.c)):
                w = self.c[max(0, i - k + 1):i + 1]
                hh, ll = max(x[3] for x in w), min(x[4] for x in w)
                raw.append(50.0 if hh == ll else (self.c[i][5] - ll) / (hh - ll) * 100)
            kk = _sma(raw, smooth)
            return kk, _sma(kk, d)
        return self._get(("stoch", k, d, smooth), make)

    def adx(self, p):
        """(ADX, +DI, −DI), Wilder's smoothing."""
        def make():
            adx, pdi, mdi = [], [], []
            tr_s = pdm_s = mdm_s = 0.0
            a = None
            for i, x in enumerate(self.c):
                if i == 0:
                    adx.append(0.0); pdi.append(0.0); mdi.append(0.0)                          # noqa: E702
                    continue
                pr = self.c[i - 1]
                upm, dnm = x[3] - pr[3], pr[4] - x[4]
                pdm = upm if upm > dnm and upm > 0 else 0.0
                mdm = dnm if dnm > upm and dnm > 0 else 0.0
                tr = max(x[3] - x[4], abs(x[3] - pr[5]), abs(x[4] - pr[5]))
                tr_s = tr_s - tr_s / p + tr
                pdm_s = pdm_s - pdm_s / p + pdm
                mdm_s = mdm_s - mdm_s / p + mdm
                pd_ = 100 * pdm_s / tr_s if tr_s else 0.0
                md_ = 100 * mdm_s / tr_s if tr_s else 0.0
                dx = 100 * abs(pd_ - md_) / (pd_ + md_) if pd_ + md_ else 0.0
                a = dx if a is None else (a * (p - 1) + dx) / p
                adx.append(a if i >= p else 0.0)
                pdi.append(pd_)
                mdi.append(md_)
            return adx, pdi, mdi
        return self._get(("adx", p), make)

    def vol_avg(self, n):
        """Average volume of the n candles before each one."""
        def make():
            out, run = [], 0.0
            for i, v in enumerate(self.v):
                out.append(run / min(i, n) if i else 0.0)
                run += v
                if i >= n:
                    run -= self.v[i - n]
            return out
        return self._get(("vavg", n), make)

    def swings(self, i, n, k=2):
        """Confirmed swing highs and lows in the n candles before i: ([(j, high)], [(j, low)]). A swing needs k candles
        on each side, all before candle i."""
        hs, ls = [], []
        for j in range(max(k, i - n), i - k):
            before, after, x = self.c[j - k:j], self.c[j + 1:j + k + 1], self.c[j]
            if x[3] > max(y[3] for y in before) and x[3] >= max(y[3] for y in after):   # a flat top counts once
                hs.append((j, x[3]))
            if x[4] < min(y[4] for y in before) and x[4] <= min(y[4] for y in after):
                ls.append((j, x[4]))
        return hs, ls

    def ema(self, p):
        key = ("ema", p)
        if key not in self.cache:
            k, out, e = 2 / (p + 1), [], None
            for x in self.c:
                e = x[5] if e is None else e + k * (x[5] - e)
                out.append(e)
            self.cache[key] = out
        return self.cache[key]

    def rsi(self, p):
        key = ("rsi", p)
        if key not in self.cache:
            out, up, dn, prev = [], 0.0, 0.0, None
            for i, x in enumerate(self.c):
                if prev is None:
                    out.append(50.0)
                else:
                    ch = x[5] - prev
                    g, lo = max(ch, 0.0), max(-ch, 0.0)
                    if i <= p:
                        up += g / p
                        dn += lo / p
                    else:
                        up = (up * (p - 1) + g) / p
                        dn = (dn * (p - 1) + lo) / p
                    out.append(100.0 if dn == 0 else 100 - 100 / (1 + up / dn))
                prev = x[5]
            self.cache[key] = out
        return self.cache[key]

    def atr(self, p=14):
        key = ("atr", p)
        if key not in self.cache:
            out, a, prev = [], None, None
            for x in self.c:
                tr = x[3] - x[4] if prev is None else max(x[3] - x[4], abs(x[3] - prev), abs(x[4] - prev))
                a = tr if a is None else (a * (p - 1) + tr) / p
                out.append(a)
                prev = x[5]
            self.cache[key] = out
        return self.cache[key]


def day_levels(days, ds, k, minutes_list):
    """Previous day's high / low / close, today's open and opening ranges (per number of minutes)."""
    d = ds[k]
    lv = {"open": days[d][0][1]}
    if k > 0:
        prev = days[ds[k - 1]]
        H, L, C = max(b[2] for b in prev), min(b[3] for b in prev), prev[-1][4]
        P = (H + L + C) / 3
        bc = (H + L) / 2
        tc = 2 * P - bc
        lv.update(pdh=H, pdl=L, pdc=C, pivot=P, r1=2 * P - L, s1=2 * P - H, r2=P + (H - L), s2=P - (H - L),
                  cpr_top=max(tc, bc), cpr_bottom=min(tc, bc))
        wk = d.isocalendar()[:2]
        j = k - 1
        while j >= 0 and ds[j].isocalendar()[:2] == wk:       # back to the previous week
            j -= 1
        if j >= 0:
            pw, bars = ds[j].isocalendar()[:2], []
            while j >= 0 and ds[j].isocalendar()[:2] == pw:
                bars += days[ds[j]]
                j -= 1
            lv.update(pwh=max(b[2] for b in bars), pwl=min(b[3] for b in bars))
    for mn in minutes_list:
        first = [b for b in days[d] if b[0] < OPEN + mn]
        if first:
            lv[("or", mn)] = (max(b[2] for b in first), min(b[3] for b in first))
    return lv


# ── The rules on one candle ─────────────────────────────────────────────────────────────────────
def level_of(c, S, i, lv, day_hi, day_lo):
    L = c["level"]
    if L in ("pdh", "pdl", "pdc", "pwh", "pwl", "pivot", "r1", "s1", "r2", "s2", "cpr_top", "cpr_bottom"):
        return lv.get(L)
    if L in ("orh", "orl"):
        if S.c[i][1] < OPEN + c["minutes"]:                   # the range isn't finished yet
            return None
        r = lv.get(("or", c["minutes"]))
        return None if not r else (r[0] if L == "orh" else r[1])
    if L == "dayhigh":
        return day_hi
    if L == "daylow":
        return day_lo
    lo = i - c["n"]
    if lo < 0:
        return None
    w = S.c[lo:i]
    return max(x[3] for x in w) if L == "nhigh" else min(x[4] for x in w)


def _crossed(a, b, i, within, up):
    """Did series a cross above (below) series b (a list, or a number) on one of the last `within` candles up to i?"""
    for j in range(max(1, i - within + 1), i + 1):
        b0, b1 = (b[j - 1], b[j]) if isinstance(b, list) else (b, b)
        eps = 1e-9 * max(1.0, abs(b0))                        # equal lines (a flat stretch) differ only by rounding
        if (a[j - 1] <= b0 + eps and a[j] > b1 + eps) if up else (a[j - 1] >= b0 - eps and a[j] < b1 - eps):
            return True
    return False


def _fib(c, S, i, lv, day):
    _, m, o, h, l, cl = S.c[i]
    up = c["dir"] == "up"
    if c["swing"] == "pdr":
        H, L = lv.get("pdh"), lv.get("pdl")
    elif c["swing"] == "today":
        H, L = day["hi"], day["lo"]
    else:
        w = range(max(0, i - c["n"]), i)
        if len(w) < 5:
            return False
        jh = max(w, key=lambda j: S.c[j][3])
        jl = min(w, key=lambda j: S.c[j][4])
        if (jh <= jl) if up else (jl <= jh):                 # the leg must run the right way: low then high for a buy
            return False
        H, L = S.c[jh][3], S.c[jl][4]
    if H is None or L is None or H <= L:
        return False
    rng = H - L
    lvl = (lambda r: H - r * rng) if up else (lambda r: L + r * rng)
    if c["ratio"] == "zone":                                  # dipped into 0.5-0.618 without breaking 0.618, closed back past 0.5
        a, b = lvl(0.5), lvl(0.618)
        return (b <= l <= a and cl > a) if up else (a <= h <= b and cl < a)
    x = lvl(float(c["ratio"]))
    if c["mode"] == "hold":
        return cl > x if up else cl < x
    return (l <= x < cl) if up else (h >= x > cl)


def _macd(c, S, i, lv, day):
    line, sig, hist = S.macd(c["fast"], c["slow"], c["signal"])
    up = c["dir"] == "up"
    mode = c["mode"]
    if mode == "cross":
        return _crossed(line, sig, i, c["within"], up)
    if mode == "zero_cross":
        return _crossed(line, 0.0, i, c["within"], up)
    if mode == "above":
        return line[i] > sig[i] if up else line[i] < sig[i]
    if mode == "zero":
        return line[i] > 0 if up else line[i] < 0
    return i > 0 and (hist[i] > hist[i - 1] if up else hist[i] < hist[i - 1])


def _supertrend(c, S, i, lv, day):
    _, trend = S.supertrend(c["period"], c["mult"])
    want = 1 if c["dir"] == "up" else -1
    if c["mode"] == "trend":
        return trend[i] == want
    return any(trend[j] == want and trend[j - 1] != want for j in range(max(1, i - c["within"] + 1), i + 1))


def _bollinger(c, S, i, lv, day):
    mid, upb, lob = S.bollinger(c["period"], c["std"])
    _, m, o, h, l, cl = S.c[i]
    up = c["dir"] == "up"
    if c["mode"] == "breakout":
        return cl > upb[i] if up else cl < lob[i]
    if c["mode"] == "bounce":
        return (l <= lob[i] < cl) if up else (h >= upb[i] > cl)
    if c["mode"] == "middle":
        return cl > mid[i] if up else cl < mid[i]
    if i < c["n"]:
        return False
    width = lambda j: (upb[j] - lob[j]) / mid[j] if mid[j] else 0     # noqa: E731
    return width(i) <= min(width(j) for j in range(i - c["n"] + 1, i + 1))


def _stoch(c, S, i, lv, day):
    kk, dd = S.stoch(c["k"], c["d"], c["smooth"])
    op = c["op"]
    if op == "above":
        return kk[i] > c["value"]
    if op == "below":
        return kk[i] < c["value"]
    if not _crossed(kk, dd, i, 1, op == "cross_up"):
        return False
    if not c["value"]:
        return True
    return kk[i - 1] < c["value"] if op == "cross_up" else kk[i - 1] > c["value"]   # crossed from the oversold zone


def _adx(c, S, i, lv, day):
    adx, pdi, mdi = S.adx(c["period"])
    if i < c["period"] * 2:
        return False
    ok = adx[i] > c["value"] if c["op"] == "above" else adx[i] < c["value"]
    if c["di"] == "up":
        ok = ok and pdi[i] > mdi[i]
    elif c["di"] == "down":
        ok = ok and mdi[i] > pdi[i]
    return ok


def _volume(c, S, i, lv, day):
    if not S.has_volume:                                      # the index has no volume: not checked (the verdict says so)
        return True
    avg = S.vol_avg(c["n"])[i]
    return i >= c["n"] and avg > 0 and S.v[i] >= c["mult"] * avg


def _pattern(c, S, i, lv, day):
    up, name = c["dir"] == "up", c["name"]
    C = S.c
    if i < 2:                                                 # the longest patterns use the two candles before this one
        return False
    _, _, o, h, l, cl = C[i]
    _, _, o1, h1, l1, c1 = C[i - 1]
    rng, body = h - l, abs(cl - o)
    green = lambda x: x[5] > x[2]      # noqa: E731
    red = lambda x: x[5] < x[2]        # noqa: E731
    if name == "doji":
        return rng > 0 and body <= 0.1 * rng
    if name == "marubozu":
        return rng > 0 and body >= 0.9 * rng and (cl > o if up else cl < o)
    if name == "hammer":
        if rng <= 0:
            return False
        lower, upper = min(o, cl) - l, h - max(o, cl)
        if up:
            return lower >= 2 * max(body, rng * 0.05) and upper <= 0.25 * rng
        return upper >= 2 * max(body, rng * 0.05) and lower <= 0.25 * rng
    if name == "engulfing":
        b1 = abs(c1 - o1)
        if up:
            return red(C[i - 1]) and cl > o and cl >= o1 and o <= c1 and body > b1
        return green(C[i - 1]) and cl < o and cl <= o1 and o >= c1 and body > b1
    if name == "piercing":
        midp = (o1 + c1) / 2
        if up:
            return red(C[i - 1]) and cl > o and o < c1 and midp < cl < o1
        return green(C[i - 1]) and cl < o and o > c1 and o1 < cl < midp
    if name == "tweezer":
        if up:
            return red(C[i - 1]) and cl > o and abs(l - l1) <= 0.001 * l
        return green(C[i - 1]) and cl < o and abs(h - h1) <= 0.001 * h
    if name == "inside_break":
        _, _, _, h2, l2, _ = C[i - 2]
        if not (h1 < h2 and l1 > l2):
            return False
        return cl > h1 if up else cl < l1
    if name == "morning_star":
        a, b = C[i - 2], C[i - 1]
        ba, bb = abs(a[5] - a[2]), abs(b[5] - b[2])
        if a[3] - a[4] <= 0 or ba < 0.5 * (a[3] - a[4]) or bb > 0.3 * ba:
            return False
        midp = (a[2] + a[5]) / 2
        return (red(a) and cl > o and cl > midp) if up else (green(a) and cl < o and cl < midp)
    # three soldiers / crows
    w = C[i - 2:i + 1]
    for j, x in enumerate(w):
        r = x[3] - x[4]
        if r <= 0 or abs(x[5] - x[2]) < 0.5 * r or not (green(x) if up else red(x)):
            return False
        if j and not (x[5] > w[j - 1][5] if up else x[5] < w[j - 1][5]):
            return False
    return True


def _chart(c, S, i, lv, day):
    up, name, n = c["dir"] == "up", c["name"], c["n"]
    if i < min(n, 10):                                        # the first candles of the data: too little to see a shape
        return False
    n = min(n, i)
    C = S.c
    _, _, o, h, l, cl = C[i]
    pc = C[i - 1][5]
    if name == "range_breakout":
        if i < c["n"]:
            return False
        w = C[i - n:i]
        hi, lo = max(x[3] for x in w), min(x[4] for x in w)
        if (hi - lo) / cl * 100 > c["tol"]:
            return False
        return (cl > hi >= pc) if up else (cl < lo <= pc)
    hs, ls = S.swings(i, n)
    if name == "double_bottom":
        pts = ls if up else hs
        if len(pts) < 2:
            return False
        (j1, p1), (j2, p2) = pts[-2], pts[-1]
        if j2 - j1 < 4 or abs(p1 - p2) / p1 * 100 > c["tol"]:
            return False
        mid = C[j1 + 1:j2]
        neck = max(x[3] for x in mid) if up else min(x[4] for x in mid)
        if (min(x[4] for x in C[j2:i]) < min(p1, p2)) if up else (max(x[3] for x in C[j2:i]) > max(p1, p2)):
            return False                                      # broke the bottom (top) since
        return (cl > neck >= pc) if up else (cl < neck <= pc)
    if name == "hh_hl":
        if len(hs) < 2 or len(ls) < 2:
            return False
        if up:
            return hs[-1][1] > hs[-2][1] and ls[-1][1] > ls[-2][1]
        return hs[-1][1] < hs[-2][1] and ls[-1][1] < ls[-2][1]
    if name == "triangle":
        if len(hs) < 2 or len(ls) < 2:
            return False
        if not (hs[-1][1] < hs[-2][1] and ls[-1][1] > ls[-2][1]):     # lower highs and higher lows: narrowing
            return False
        return (cl > hs[-1][1] >= pc) if up else (cl < ls[-1][1] <= pc)
    # flag: a sharp pole (3× ATR within 8 candles), then at least 3 candles drifting against it (giving back at most
    # half the pole), then a close out of that drift
    atr = S.atr(14)[i]
    w = range(i - n, i - 3)
    jp = max(w, key=lambda j: C[j][3]) if up else min(w, key=lambda j: C[j][4])
    base = range(max(0, jp - 8), jp + 1)
    if up:
        top, bot = C[jp][3], min(C[j][4] for j in base)
    else:
        bot, top = C[jp][4], max(C[j][3] for j in base)
    pole = top - bot
    if pole < 3 * atr or i - jp - 1 < 3:
        return False
    flag = C[jp + 1:i]
    if up:
        if min(x[4] for x in flag) < top - pole / 2 or max(x[3] for x in flag) > top:
            return False
        fh = max(x[3] for x in flag)
        return cl > fh >= pc
    if max(x[3] for x in flag) > bot + pole / 2 or min(x[4] for x in flag) < bot:
        return False
    fl = min(x[4] for x in flag)
    return cl < fl <= pc


EXTRA = {"fib": _fib, "macd": _macd, "supertrend": _supertrend, "bollinger": _bollinger, "stoch": _stoch, "adx": _adx,
         "volume": _volume, "pattern": _pattern, "chart": _chart}


def holds(c, S, i, lv, day):
    """Does condition c hold on closed candle i? day = dict with the day's running facts."""
    _, m, o, h, l, cl = S.c[i]
    k = c["kind"]
    if k == "price_ema":
        e = S.ma(c.get("ma", "ema"), c["period"])[i]
        px = {"close": cl, "low": l, "high": h}[c["price"]]
        return px > e if c["op"] == "above" else px < e
    if k == "ema_cross":
        f, s = S.ma(c.get("ma", "ema"), c["fast"]), S.ma(c.get("ma", "ema"), c["slow"])
        for j in range(max(1, i - c["within"] + 1), i + 1):
            if c["dir"] == "up" and f[j - 1] <= s[j - 1] and f[j] > s[j]:
                return True
            if c["dir"] == "down" and f[j - 1] >= s[j - 1] and f[j] < s[j]:
                return True
        return False
    if k == "ema_order":
        vals = [S.ma(c.get("ma", "ema"), p)[i] for p in c["periods"]]   # shortest first
        pairs = list(zip(vals, vals[1:]))
        return all(a > b for a, b in pairs) if c["dir"] == "up" else all(a < b for a, b in pairs)
    if k == "ema_slope":
        e = S.ma(c.get("ma", "ema"), c["period"])
        if i - c["bars"] < 0:
            return False
        return e[i] > e[i - c["bars"]] if c["dir"] == "up" else e[i] < e[i - c["bars"]]
    if k == "breakout":
        lvl = level_of(c, S, i, lv, day["hi"], day["lo"])
        if lvl is None:
            return False
        lvl = lvl + c["buffer"] if c["dir"] == "up" else lvl - c["buffer"]
        now = cl > lvl if c["dir"] == "up" else cl < lvl
        if c["mode"] == "beyond" or not now:
            return now
        if i == 0:
            return False
        if c["level"] in ("dayhigh", "daylow", "nhigh", "nlow"):
            return True                                       # a level made by earlier candles: closing past it is the break
        pc = S.c[i - 1][5] if S.c[i - 1][0] == S.c[i][0] else o   # the day's first candle: compare with its open
        return pc <= lvl if c["dir"] == "up" else pc >= lvl
    if k == "rsi":
        r = S.rsi(c["period"])[i]
        return r > c["value"] if c["op"] == "above" else r < c["value"]
    if k == "vwap":
        vw, up = day["avg"], c["op"] == "above"
        if c.get("mode") == "cross":
            pv = day.get("avg_prev")
            if pv is None or S.c[i - 1][0] != S.c[i][0]:
                return False
            pc = S.c[i - 1][5]
            return (pc <= pv and cl > vw) if up else (pc >= pv and cl < vw)
        if c.get("mode") == "bounce":
            return (l <= vw < cl) if up else (h >= vw > cl)
        return cl > vw if up else cl < vw
    if k in EXTRA:
        return EXTRA[k](c, S, i, lv, day)
    if k == "candle":
        rng = h - l
        if c["color"] == "green" and not cl > o:
            return False
        if c["color"] == "red" and not cl < o:
            return False
        return not c["body_pct"] or (rng > 0 and abs(cl - o) / rng * 100 >= c["body_pct"])
    if k == "streak":
        if i - c["count"] + 1 < 0:
            return False
        w = S.c[i - c["count"] + 1:i + 1]
        if any(x[0] != S.c[i][0] for x in w):
            return False
        return all((x[5] > x[2]) if c["color"] == "green" else (x[5] < x[2]) for x in w)
    pdc = lv.get("pdc")
    if not pdc:
        return False
    gap = (lv["open"] - pdc) / pdc * 100
    return gap >= c["pct"] if c["dir"] == "up" else gap <= -c["pct"]


def stop_for(s, S, i, side, entry):
    st, (_, _, _, h, l, _) = s["stop"], S.c[i]
    t, b = st["type"], st["buffer"]
    if t == "points":
        return entry - side * st["value"]
    if t == "pct":
        return entry * (1 - side * st["value"] / 100)
    if t == "atr":
        return entry - side * st["value"] * S.atr(14)[i]
    if t == "signal":
        return (l - b) if side > 0 else (h + b)
    if t == "swing":
        w = S.c[max(0, i - st["n"] + 1):i + 1]
        return (min(x[4] for x in w) - b) if side > 0 else (max(x[3] for x in w) + b)
    e = S.ema(st["period"])[i]
    return e - side * b


def target_for(s, side, entry, risk):
    t = s["target"]
    if t["type"] == "r":
        return entry + side * t["value"] * risk
    if t["type"] == "points":
        return entry + side * t["value"]
    if t["type"] == "pct":
        return entry * (1 + side * t["value"] / 100)
    return None


# ── Replaying one day ───────────────────────────────────────────────────────────────────────────
def replay_day(s, S, d, lv):
    a, b = S.start[d], S.start[d] + len(resample(S.raw[d], s["tf"]))
    tf = s["tf"]
    sides = []
    if s["side"] in ("long", "both"):
        sides.append((1, s["conditions"]))
    if s["side"] == "short":
        sides.append((-1, s["conditions"]))
    if s["side"] == "both":
        sides.append((-1, [mirror(c) for c in s["conditions"]]))
    e_from, e_until = mins(s["entry"]["from"], OPEN), mins(s["entry"]["until"], CLOSE)
    sq = mins(s["session"]["square_off"], 15 * 60 + 15)
    trades, pend, pos = [], None, None
    day = {"hi": None, "lo": None, "avg": None, "avg_prev": None}
    tp_sum = tpv = vsum = 0.0
    for i in range(a, b):
        _, m, o, h, l, cl = S.c[i]
        end = m + tf
        # 1. a trade already open: manage it on this candle
        if pos is not None:
            done = None
            if m >= sq:
                done = (o, "time")
            else:
                side = pos["side"]
                hit_stop = l <= pos["stop"] if side > 0 else h >= pos["stop"]
                hit_tgt = pos["target"] is not None and (h >= pos["target"] if side > 0 else l <= pos["target"])
                if hit_stop:
                    px = min(pos["stop"], o) if side > 0 else max(pos["stop"], o)
                    done = (px, "stop at entry" if pos["moved"] == "be" else ("trailing stop" if pos["moved"] == "trail" else "stop"))
                elif hit_tgt:
                    done = (max(pos["target"], o) if side > 0 else min(pos["target"], o), "target")
                else:
                    pos["best"] = max(pos["best"], h) if side > 0 else min(pos["best"], l)
                    if s["manage"]["trail"] == "ema":
                        e = S.ema(s["manage"]["trail_period"])[i]
                        if (cl < e) if side > 0 else (cl > e):
                            done = (cl, "trail exit")
                    elif s["manage"]["trail"] == "supertrend":
                        if S.supertrend(10, 3)[1][i] == -side:
                            done = (cl, "Supertrend exit")
                    if done is None and end >= sq:
                        done = (cl, "time")
            if done:
                trades.append(_close(pos, done[0], done[1], hhmm(min(end, sq) if done[1] == "time" else end)))
                pos = None
            else:
                _after_candle(s, pos, h, l)
        # 2. a pending break order (entry mode "break")
        elif pend is not None:
            side, lvl = pend["side"], pend["level"]
            if m >= sq or i > pend["last"]:
                pend = None
            elif (h >= lvl) if side > 0 else (l <= lvl):
                entry = max(lvl, o) if side > 0 else min(lvl, o)
                pos = _open(s, S, pend["i"], side, entry, d, hhmm(m))
                pend = None
                if pos is not None:
                    # the fill candle: the stop counts if it was reached; a target only if the candle closed past it
                    if (l <= pos["stop"]) if side > 0 else (h >= pos["stop"]):
                        trades.append(_close(pos, pos["stop"], "stop", hhmm(end)))
                        pos = None
                    elif pos["target"] is not None and ((cl >= pos["target"]) if side > 0 else (cl <= pos["target"])):
                        trades.append(_close(pos, pos["target"], "target", hhmm(end)))
                        pos = None
                    else:
                        pos["best"] = max(entry, h) if side > 0 else min(entry, l)
                        _after_candle(s, pos, h, l)
        # 3. the day's running facts, including this candle
        tp = (h + l + cl) / 3                                 # VWAP: volume-weighted on stocks; the plain day's average
        tp_sum += tp                                          # of the typical price on the index (it has no volume)
        tpv += tp * S.v[i]
        vsum += S.v[i]
        day["avg_prev"] = day["avg"]
        day["avg"] = tpv / vsum if vsum else tp_sum / (i - a + 1)
        # 4. a new signal on this closed candle (only when flat and below the day's limit)
        if pos is None and len(trades) < s["session"]["max_trades"] and e_from <= m <= e_until and end < sq:
            for side, conds in sides:
                if all(holds(c, S, i, lv, day) for c in conds):
                    if s["entry"]["mode"] == "close":
                        pos = _open(s, S, i, side, cl, d, hhmm(end))
                        if pos is not None:
                            pos["best"] = cl
                    else:
                        pend = {"side": side, "i": i, "last": i + s["entry"]["valid"],
                                "level": h if side > 0 else l}
                    break
        day["hi"] = h if day["hi"] is None else max(day["hi"], h)      # "day's high so far": before the next candle
        day["lo"] = l if day["lo"] is None else min(day["lo"], l)
    if pos is not None:                                       # data ended before the square-off
        last = S.c[b - 1]
        trades.append(_close(pos, last[5], "time", hhmm(last[1] + tf)))
    return trades


def _open(s, S, i, side, entry, d, at):
    stop = stop_for(s, S, i, side, entry)
    risk = (entry - stop) * side
    st = s["stop"]
    if risk <= 0.5 or (st["min_risk"] and risk < st["min_risk"]) or (st["max_risk"] and risk > st["max_risk"]):
        return None
    return {"date": d.isoformat(), "side": side, "time": at, "entry": round(entry, 2), "stop": round(stop, 2),
            "stop0": stop, "target": target_for(s, side, entry, risk), "risk": risk, "best": entry, "moved": None}


def _after_candle(s, pos, h, l):
    """After a candle closes with the trade still open: stop to entry, trailing candle stop."""
    side, risk = pos["side"], pos["risk"]
    be = s["manage"]["breakeven_r"]
    if be and pos["moved"] != "be" and (pos["best"] - pos["entry"]) * side >= be * risk:
        if (pos["entry"] - pos["stop"]) * side > 0:
            pos["stop"], pos["moved"] = pos["entry"], "be"
    if s["manage"]["trail"] == "candle":
        new = l if side > 0 else h
        if (new - pos["stop"]) * side > 0:
            pos["stop"], pos["moved"] = new, "trail"


def _close(pos, px, why, at):
    side = pos["side"]
    pts = (px - pos["entry"]) * side
    return {"date": pos["date"], "side": "buy" if side > 0 else "sell", "time": pos["time"], "out": at,
            "entry": pos["entry"], "stop": round(pos["stop0"], 2),
            "target": None if pos["target"] is None else round(pos["target"], 2),
            "exit": round(px, 2), "why": why, "pts": round(pts, 2), "risk": round(pos["risk"], 2),
            "r": round(pts / pos["risk"], 3), "best_r": round((pos["best"] - pos["entry"]) * side / pos["risk"], 2)}


# ── The run ─────────────────────────────────────────────────────────────────────────────────────
def run(spec, days, lot, sessions=500, label="NIFTY", progress=None):
    s, _ = clean(spec)
    ds = sorted(days)
    test = ds[-sessions:]
    S = Series(days, s["tf"])
    at = {d: k for k, d in enumerate(ds)}
    minutes = sorted({c["minutes"] for c in s["conditions"] if c["kind"] == "breakout"} or {15})
    trades = []
    for n, d in enumerate(test):
        lv = day_levels(days, ds, at[d], minutes)
        trades += replay_day(s, S, d, lv)
        if progress and (n % 20 == 0 or n == len(test) - 1):
            progress(n + 1, len(test), "Replaying")
    for t in trades:
        t["net"] = round(t["pts"] * lot - videotest.costs(t["entry"], t["exit"], lot))
    rows = [summary(trades, "all", "All trades")]
    if s["side"] == "both":
        rows.append(summary([t for t in trades if t["side"] == "buy"], "buy", "Buys only"))
        rows.append(summary([t for t in trades if t["side"] == "sell"], "sell", "Sells only"))
    rep = {"index": label, "name": s["name"], "from": test[0].isoformat() if test else None,
           "to": test[-1].isoformat() if test else None, "sessions": len(test), "lot": lot, "tf": s["tf"],
           "rows": rows, "years": videotest.by_year(trades), "trades": trades[-400:], "rules": describe(s),
           "volume": S.has_volume}
    rep["verdict"] = verdict(rep, s)
    return rep


def run_stocks(spec, by_sym, capital, sessions=250, progress=None):
    """The strategy on stocks as intraday (MIS) shares: each trade buys (or shorts) as many shares as `capital` buys at
    the entry price. by_sym = {symbol: {date: 5-minute candles}}. Costs as the Stocks tab's paper book counts them."""
    import stocks                                             # (only here: its costs, not its live engine)
    s, _ = clean(spec)
    trades, per, vol = [], [], False
    syms = [x for x in by_sym if by_sym[x]]
    for k, sym in enumerate(syms):
        days = by_sym[sym]
        ds = sorted(days)
        test = ds[-sessions:]
        S = Series(days, s["tf"])
        vol = vol or S.has_volume
        at = {d: j for j, d in enumerate(ds)}
        minutes = sorted({c["minutes"] for c in s["conditions"] if c["kind"] == "breakout"} or {15})
        got = []
        for d in test:
            got += replay_day(s, S, d, day_levels(days, ds, at[d], minutes))
        for t in got:
            qty = max(1, int(capital // t["entry"]))
            buy, sell = (t["entry"], t["exit"]) if t["side"] == "buy" else (t["exit"], t["entry"])
            t.update(sym=sym, qty=qty, cost=stocks.equity_costs(buy, sell, qty))
            t["net"] = round(t["pts"] * qty - t["cost"])
        trades += got
        per.append((sym, got, test))
        if progress:
            progress(k + 1, len(syms), f"Replaying {sym}")
    trades.sort(key=lambda t: (t["date"], t["time"], t["sym"]))
    rows = [summary(trades, "all", "All trades")]
    if s["side"] == "both":
        rows.append(summary([t for t in trades if t["side"] == "buy"], "buy", "Buys only"))
        rows.append(summary([t for t in trades if t["side"] == "sell"], "sell", "Sells only"))
    if len(per) > 1:
        rows += [summary(got, "s:" + sym, sym) for sym, got, _ in per]
    first = min((x[2][0] for x in per if x[2]), default=None)
    last = max((x[2][-1] for x in per if x[2]), default=None)
    rep = {"kind": "stocks", "index": ", ".join(syms), "symbols": syms, "capital": capital, "name": s["name"],
           "from": first.isoformat() if first else None, "to": last.isoformat() if last else None,
           "sessions": max((len(x[2]) for x in per), default=0), "lot": None, "tf": s["tf"], "rows": rows,
           "years": videotest.by_year(trades), "trades": trades[-400:], "rules": describe(s), "volume": vol}
    rep["verdict"] = verdict(rep, s)
    return rep


def _point_sizes(s):
    """The parts of a strategy sized in points (₹ on a stock), which mean different things on a ₹300 and a ₹3,000 stock."""
    st, out = s["stop"], []
    if st["type"] == "points":
        out.append(f"a {st['value']:g}-point stop")
    if st["buffer"] and st["type"] in ("signal", "swing", "ema"):
        out.append(f"a {st['buffer']:g}-point stop buffer")
    if st["min_risk"] or st["max_risk"]:
        out.append("risk limits in points")
    if s["target"]["type"] == "points":
        out.append(f"a {s['target']['value']:g}-point target")
    if any(c["kind"] == "breakout" and c.get("buffer") for c in s["conditions"]):
        out.append("a breakout buffer in points")
    return out


def summary(trades, key, name):
    r = videotest.summary(trades, "all")
    n = len(trades)
    r.update(key=key, name=name, targets=sum(t["why"] == "target" for t in trades),
             risk_pts=round(sum(t["risk"] for t in trades) / n, 1) if n else None,
             went_1r=sum(t["r"] <= 0 and t["best_r"] >= 1 for t in trades))
    return r


def verdict(rep, spec=None):
    a = rep["rows"][0]
    rs = videotest.rs
    shares = rep.get("kind") == "stocks"
    pre = []
    if spec and not rep.get("volume", shares) and any(c["kind"] == "volume" for c in spec["conditions"]):
        pre.append(f"Volume rules weren't checked: {rep['index']} has no volume. Run it on stocks to test them.")
    if shares and spec and _point_sizes(spec):
        pre.append(f"Careful: this strategy has {', '.join(_point_sizes(spec))}. On a stock a point is ₹1 a share, so it "
                   "is much wider on a ₹300 stock than on a ₹3,000 one. Sizes in % or × ATR suit stocks better.")
    if a["trades"] == 0:
        return pre + ["No trades: the conditions never all held together on this data. Loosen a rule (or check the side, "
                      "time window and stop limits) and run again."]
    how = (f"on {rs(rep['capital'])} of shares a trade (MIS)" if shares else "per futures lot")
    lines = pre + [f"{rep['name']} on {rep['index']}: {a['trades']} trades, {a['win_rate']}% winners, net {rs(a['net'])} {how} "
                   f"after costs, profit factor {a['pf']}, worst drop {rs(a['max_dd'])}, {a['losing_streak']} losers in a row."]
    if a["trades"] < 30:
        lines.append(f"Only {a['trades']} trades: too few to judge. Test more sessions, more stocks or loosen a rule."
                     if shares else f"Only {a['trades']} trades: too few to judge. Test more sessions or loosen a rule.")
        return lines
    if shares:
        ts = [t for t in rep["trades"] if t.get("qty")]
        cost = sum(t["cost"] / t["qty"] for t in ts) / len(ts) if ts else 0
        risk = sum(t["risk"] for t in ts) / len(ts) if ts else 0
        if risk and cost / risk > 0.15:
            lines.append(f"Costs and slippage take about {cost / risk:.0%} of the average stop: stops this tight need a "
                         "big edge to pay for themselves.")
        weak = [r for r in rep["rows"] if r["key"].startswith("s:") and r["trades"] >= 10 and r["net"] < 0]
        if weak and len(weak) < len([r for r in rep["rows"] if r["key"].startswith("s:")]):
            lines.append("Lost money on " + ", ".join(r["name"] for r in weak) + ": the edge isn't the same on every stock.")
    else:
        per = (a["pts"] * rep["lot"] - a["net"]) / a["trades"] / rep["lot"]
        if a["risk_pts"] and per / a["risk_pts"] > 0.15:
            lines.append(f"Costs and slippage take about {per:.1f} points a trade, {per / a['risk_pts']:.0%} of the average "
                         f"{a['risk_pts']}-point stop: stops this tight need a big edge to pay for themselves.")
    if a["went_1r"]:
        lines.append(f"{a['went_1r']} losing trades were 1R in profit first: a stop to entry or a closer target may help.")
    yrs = [y for y in rep["years"] if y["trades"] >= 20]
    good = a["net"] > 0 and (a["pf"] or 0) >= 1.3 and a["trades"] >= 60 and all(y["net"] > 0 for y in yrs)
    if good:
        lines.append("It passes the bar (60+ trades, profit factor 1.3+, no losing year). Worth paper trading next, "
                     "not real money yet.")
    elif a["net"] > 0:
        lines.append(f"Profitable, but below the bar (60+ trades, profit factor 1.3+, no losing year): profit factor "
                     f"{a['pf']}. Too thin to trust with real fills.")
    else:
        lines.append("It lost money after costs on this data. Not worth trading as it is.")
    return lines


def new_from(spec):
    """A copy of a strategy (for duplicating)."""
    return copy.deepcopy(spec)
