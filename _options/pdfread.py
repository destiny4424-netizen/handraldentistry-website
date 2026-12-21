"""Reading a trading setup out of a PDF (or a description in words) with Claude, as a strategy for custom.py.

Claude gets the PDF and the list of building blocks the backtester has, and answers with the strategy in those
blocks, a short summary, what it had to assume (the PDF didn't say), and what it couldn't express (so the owner
knows the test is not the whole setup). Its answer is checked by custom.clean before anyone sees it, and opens
in the strategy editor for the owner to review before saving.

The key: saved in Settings (Backtest → My strategies), else ANTHROPIC_API_KEY. The anthropic package is looked
for in the usual places and in /opt/index-options/venv (installed there by deploy/update.sh).
"""
import base64
import glob
import json
import os
import re
import sys

import custom

MODEL = "claude-opus-5-5"
MAX_TOKENS = 32000
MAX_PDF = 15 * 1024 * 1024
VENV = os.environ.get("OPT_PYLIB_VENV", "/opt/index-options/venv")
# Video Notes' own folder already has the package (it reads videos with Claude), so it is the second place to look.
VENVS = [p for p in (VENV, os.environ.get("OPT_PYLIB_VENV2", "/opt/video-notes/venv")) if p]


class ReadError(Exception):
    pass


SYSTEM = """You turn a trading setup (from a PDF, notes or a description) into a strategy that a backtester can run on \
the Indian index NIFTY 50 or BANK NIFTY, using only the building blocks below. Read everything given, including charts \
and tables in the PDF.

The backtester trades the index price itself (per futures lot), on candles of 5, 10, 15, 30 or 60 minutes built from \
5-minute candles, 09:15 to 15:30 IST. The same strategy can also be run on stocks (as intraday shares). The index has no \
volume: there VWAP is the day's average typical price and volume rules are skipped; on stocks both use real volume.

Answer with ONE JSON object and nothing else:
{
  "summary": "2-4 plain sentences: what the setup is, in the PDF's terms",
  "assumptions": ["each thing you had to choose because the document doesn't say it (e.g. 'No stop given: used the signal candle')"],
  "not_testable": ["each rule in the document the building blocks can't express (e.g. volume, options OI, news, stock selection)"],
  "strategy": {
    "name": "short name", "notes": "the setup in the document's words, briefly",
    "tf": 5|10|15|30|60,
    "side": "long"|"short"|"both",
    "conditions": [ ...all must hold on the closed signal candle... ],
    "entry": {"mode": "close"|"break", "valid": candles, "from": "HH:MM", "until": "HH:MM"},
    "stop": {"type": "points"|"pct"|"atr"|"signal"|"swing"|"ema", "value": number, "n": candles, "period": ema, "buffer": points, "min_risk": points or 0, "max_risk": points or 0},
    "target": {"type": "r"|"points"|"pct"|"none", "value": number},
    "manage": {"breakeven_r": R or 0, "trail": "none"|"ema"|"candle"|"supertrend", "trail_period": ema},
    "session": {"square_off": "HH:MM", "max_trades": number}
  }
}

Conditions (write them for the BUY side when side is "both"; the backtester mirrors them for sells: above/below, \
high/low, green/red, up/down swap and RSI 60 becomes 40. For a short-only setup, set side "short" and write them as \
the short rules):
Moving averages take "ma": "ema"|"sma" (default "ema").
- {"kind": "price_ema", "period": n, "op": "above"|"below", "price": "close"|"low"|"high", "ma": ...}  (price "low" + "above" = the whole candle is above the average)
- {"kind": "ema_cross", "fast": n, "slow": n, "dir": "up"|"down", "within": candles, "ma": ...}  (fast crossed slow on this candle, or within the last N)
- {"kind": "ema_order", "periods": [9, 21, 50], "dir": "up"|"down", "ma": ...}  (up = shortest on top: 9 > 21 > 50)
- {"kind": "ema_slope", "period": n, "dir": "up"|"down", "bars": candles, "ma": ...}
- {"kind": "breakout", "level": "pdh"|"pdl"|"pdc"|"orh"|"orl"|"dayhigh"|"daylow"|"nhigh"|"nlow"|"pwh"|"pwl"|"pivot"|"r1"|"s1"|"r2"|"s2"|"cpr_top"|"cpr_bottom", "dir": "up"|"down", "mode": "cross"|"beyond", "n": candles (nhigh/nlow), "minutes": opening-range minutes (orh/orl), "buffer": points}
  (pdh/pdl/pdc = previous day's high/low/close; pwh/pwl = previous week's high/low; pivot/r1/s1/r2/s2 = classic floor pivots and cpr_top/cpr_bottom = the Central Pivot Range, all from the previous day; orh/orl = opening range; dayhigh/daylow = day's high/low before this candle; nhigh/nlow = high/low of the previous N candles. "cross" = closes past it on this candle; "beyond" = is past it)
- {"kind": "fib", "dir": "up"|"down", "ratio": "0.236"|"0.382"|"0.5"|"0.618"|"0.786"|"zone", "swing": "pdr"|"today"|"nswing", "mode": "bounce"|"hold", "n": candles}
  (Fibonacci retracement of the previous day's range, the day's range so far, or the last n candles' swing. dir up = a pullback in an up move: "bounce" = the candle's low reaches the level and it closes back above it; "hold" = closes above it. "zone" = dips into 0.5-0.618 and closes back above 0.5)
- {"kind": "vwap", "op": "above"|"below", "mode": "side"|"cross"|"bounce"}  (side = closes above/below VWAP; cross = crosses it on this candle; bounce = touches it and closes back)
- {"kind": "rsi", "period": n, "op": "above"|"below", "value": 1-99}
- {"kind": "macd", "fast": 12, "slow": 26, "signal": 9, "dir": "up"|"down", "mode": "cross"|"above"|"zero"|"zero_cross"|"hist", "within": candles}
  (cross = MACD line crosses its signal line; above = line above signal; zero = line above zero; zero_cross = crosses zero; hist = histogram rising)
- {"kind": "supertrend", "period": 10, "mult": 3, "dir": "up"|"down", "mode": "trend"|"flip", "within": candles}  (trend = price on that side of it; flip = it turned that way)
- {"kind": "bollinger", "period": 20, "std": 2, "dir": "up"|"down", "mode": "breakout"|"bounce"|"middle"|"squeeze", "n": candles}
  (breakout = closes outside the upper band (up); bounce = touches the lower band and closes back inside (up); middle = closes above the middle band; squeeze = band width the narrowest of the last n candles)
- {"kind": "stoch", "k": 14, "d": 3, "smooth": 3, "op": "cross_up"|"cross_down"|"above"|"below", "value": 0-100}  (cross_up with value 20 = %K crosses above %D from below 20; value 0 = anywhere)
- {"kind": "adx", "period": 14, "op": "above"|"below", "value": 25, "di": "up"|"down"|"any"}  (di up = +DI above -DI)
- {"kind": "volume", "mult": 1.5, "n": 20}  (volume at least mult x the average of the last n candles; stocks only)
- {"kind": "pattern", "name": "engulfing"|"hammer"|"morning_star"|"piercing"|"three_soldiers"|"inside_break"|"marubozu"|"tweezer"|"doji", "dir": "up"|"down"}
  (candlestick patterns, dir up = the bullish one: hammer/pin bar, morning star, piercing line, three white soldiers, tweezer bottom; down = shooting star, evening star, dark cloud cover, three black crows, tweezer top)
- {"kind": "chart", "name": "double_bottom"|"range_breakout"|"triangle"|"flag"|"hh_hl", "dir": "up"|"down", "n": look-back candles, "tol": percent}
  (double_bottom = two lows within tol% and a close above the neckline (down = double top); range_breakout = a box no taller than tol% of price, then a close out of it; triangle = lower highs and higher lows, then a close out; flag = a sharp pole then a small pullback, then a close out; hh_hl = higher highs and higher lows)
- {"kind": "candle", "color": "green"|"red"|"any", "body_pct": 0-100}  (body as % of the candle's range)
- {"kind": "streak", "color": "green"|"red", "count": 2-10}  (this and the previous candles, same day)
- {"kind": "gap", "dir": "up"|"down", "pct": percent}  (the day's open vs the previous close)

Entry "close" = at the signal candle's close. "break" = a stop order at the signal candle's high (low for a sell), \
filled if one of the next "valid" candles reaches it. Stops: "signal" = past the signal candle (+buffer); "swing" = \
past the lowest low (highest high) of the last n candles; "ema" = past EMA period; "atr" = value × ATR 14. Target "r" = \
value × the risk. Prefer the document's own numbers; when it gives none, choose common, reasonable values and list \
them in assumptions. Keep to at most 8 conditions. Times are IST. Volume and VWAP rules can be used (they are tested \
on stocks); only list them as not testable if they need something else, such as delivery data or open interest."""


def _sdk():
    """The anthropic package: installed for this Python, else from this app's own folder, else from Video Notes'.
    A folder's packages go first on the path: older copies of the same packages from the system (apt) would
    otherwise be picked up and break the import."""
    try:
        import anthropic                                      # noqa: F401
        return anthropic
    except ImportError:
        pass
    why = "not found"
    for venv in VENVS:
        paths = [p for p in sorted(glob.glob(os.path.join(venv, "lib", "python3*", "site-packages")))
                 if os.path.isdir(os.path.join(p, "anthropic"))]
        if not paths:
            continue
        before = set(sys.modules)
        for p in paths:
            if p in sys.path:
                sys.path.remove(p)
            sys.path.insert(0, p)
        try:
            import anthropic
            return anthropic
        except Exception as e:                                 # a half-loaded try must not spoil the next folder
            why = f"{type(e).__name__}: {e}"[:200]
            for m in set(sys.modules) - before:
                sys.modules.pop(m, None)
            for p in paths:
                if p in sys.path:
                    sys.path.remove(p)
    raise ReadError("The Claude package isn't installed on the server yet. The updater installs it within "
                    f"5 minutes; try again then. ({why})")


def pdf_ok(data):
    if not data:
        return "The file is empty."
    if len(data) > MAX_PDF:
        return "The PDF is over 15 MB. Send a smaller one (or only the pages with the setup)."
    if not data[:1024].lstrip().startswith(b"%PDF"):
        return "That file isn't a PDF."
    return None


MAX_NOTES = 150_000


def content(pdf=None, text="", filename="", notes=""):
    blocks = []
    if notes.strip():                                         # written notes of trading videos, from Video Notes
        blocks.append({"type": "text", "text": "Notes written from trading videos (from each video's transcript "
                       "and pictures, by the Video Notes app):\n\n" + notes.strip()[:MAX_NOTES]})
        ask = ("Turn the trading setup taught in these video notes into a strategy for the backtester. If they teach "
               "more than one setup, take the one taught most fully and name the others in not_testable.")
        if text.strip():
            ask += "\n\nThe owner's notes:\n" + text.strip()[:20000]
        blocks.append({"type": "text", "text": ask})
        return blocks
    if pdf:
        blocks.append({"type": "document", "source": {"type": "base64", "media_type": "application/pdf",
                                                      "data": base64.b64encode(pdf).decode()},
                       "title": (filename or "setup.pdf")[:120]})
    ask = "Turn the trading setup in this document into a strategy for the backtester."
    if text.strip():
        ask = ("Turn this trading setup into a strategy for the backtester." if not pdf else ask) + \
              "\n\nThe owner's notes:\n" + text.strip()[:20000]
    blocks.append({"type": "text", "text": ask})
    return blocks


def parse(text):
    """The JSON object in Claude's answer (allowing a code fence or words around it)."""
    t = text.strip()
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", t, re.S)
    if m:
        t = m.group(1)
    a, b = t.find("{"), t.rfind("}")
    if a < 0 or b <= a:
        raise ReadError("Claude's answer couldn't be read. Try again.")
    try:
        return json.loads(t[a:b + 1])
    except ValueError:
        raise ReadError("Claude's answer couldn't be read. Try again.") from None


def result(obj, filename="", source=""):
    """Claude's answer → {spec, problems, summary, assumptions, not_testable}, checked."""
    if not isinstance(obj, dict):
        raise ReadError("Claude's answer couldn't be read. Try again.")
    raw = obj.get("strategy") if isinstance(obj.get("strategy"), dict) else obj
    spec, problems = custom.clean(raw)
    if source and not spec["source"]:
        spec["source"] = source[:160]
    elif filename and not spec["source"]:
        spec["source"] = "PDF: " + filename[:120]
    lst = lambda k: [str(x).strip()[:400] for x in (obj.get(k) or []) if str(x).strip()][:20]   # noqa: E731
    return {"spec": spec, "problems": problems, "summary": str(obj.get("summary") or "").strip()[:2000],
            "assumptions": lst("assumptions"), "not_testable": lst("not_testable"), "rules": custom.describe(spec)}


def read(key, pdf=None, text="", filename="", base_url=None, model=MODEL, notes="", source=""):
    if not key:
        raise ReadError("Add a Claude API key first (the 🔑 button above).")
    anthropic = _sdk()
    client = anthropic.Anthropic(api_key=key, base_url=base_url or None, max_retries=2, timeout=600)
    try:
        with client.beta.messages.stream(
            model=model,
            max_tokens=MAX_TOKENS,
            system=SYSTEM,
            messages=[{"role": "user", "content": content(pdf, text, filename, notes)}],
            output_config={"effort": "high"},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",                              # if a safety check declines, another model answers
        ) as stream:
            msg = stream.get_final_message()
    except anthropic.AuthenticationError:
        raise ReadError("Claude rejected the API key. Check it (🔑).") from None
    except anthropic.PermissionDeniedError as e:
        raise ReadError(f"The Claude key isn't allowed to do this: {e.message}") from None
    except anthropic.NotFoundError:
        raise ReadError(f"Claude doesn't know the model '{model}'.") from None
    except anthropic.RateLimitError:
        raise ReadError("Claude is busy or the account's limit is reached. Try again in a few minutes.") from None
    except anthropic.BadRequestError as e:
        m = e.message
        if "credit" in m.lower():
            m = "The Claude account has run out of credit. Add credit at console.anthropic.com."
        raise ReadError(f"Claude couldn't read this: {m}") from None
    except anthropic.APIStatusError as e:
        raise ReadError(f"Claude had a problem ({e.status_code}). Try again later.") from None
    except anthropic.APIConnectionError:
        raise ReadError("Couldn't reach Claude. Try again later.") from None
    if msg.stop_reason == "refusal":
        raise ReadError("Claude declined to read this document.")
    if msg.stop_reason == "max_tokens":
        raise ReadError("Claude's answer was too long to finish. Try a shorter document.")
    text_out = "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")
    out = result(parse(text_out), filename, source)
    out["by"] = f"Claude · {getattr(msg, 'model', model)}"
    return out
