"""Nemotron reads the scanner's shortlist and gives each pick a verdict.

NVIDIA's hosted models answer on an OpenAI-style chat API (https://integrate.api.nvidia.com/v1, key from
build.nvidia.com). The model only sees the numbers the scan worked out; it is told not to make up news or
prices. It answers in JSON: one line on the list as a whole, then for each pick TAKE / WATCH / SKIP,
a confidence from 1 to 5, why, and the main risk.
"""
import json
import re
import time
import urllib.error
import urllib.request

BASE_URL = "https://integrate.api.nvidia.com/v1"
DEFAULT_MODEL = "auto"          # the best Nemotron chat model NVIDIA currently serves to the key
VERDICTS = ("TAKE", "WATCH", "SKIP")

SYSTEM = """You are an experienced NSE (India) F&O trader reviewing a rule-based scanner's shortlist.
Judge each pick ONLY from the numbers given. Do not invent news, results, prices or levels.
For each pick decide:
- TAKE: the setup is clean, with room to the targets and a sensible stop.
- WATCH: promising but something is missing (wait for the entry to trigger or for confirmation).
- SKIP: weak, stretched, against the bigger trend, or the stop is too wide or too tight.
Look for conflicts: overbought RSI on a long, price far from VWAP or the 20 EMA (late entry),
low relative volume, a long against a falling 50/200 EMA, a target beyond the 52-week high, risk over 3% (intraday 1.5%).
{style}
Reply with JSON only, no other text:
{{"market": "<one sentence on the list as a whole: which side looks stronger and why>",
 "picks": [{{"sym": "<symbol>", "verdict": "TAKE|WATCH|SKIP", "confidence": <1-5>,
            "why": "<at most 30 words>", "risk": "<the main risk, at most 15 words>"}}]}}
Include every symbol you were given, once."""

STYLE = {
    "intraday": "These are INTRADAY trades on 5-minute candles, closed by 3:15 PM. Targets are 1.5R and 2.5R. "
                "daily_range_avg is the normal day's high-low; range_left is how much of it today has not used yet.",
    "swing": "These are SWING trades on daily candles, held days to a few weeks. Targets are 1.5R and 3R.",
}


# NVIDIA retires models (Nemotron 3 Super answered "410 Gone" from Oct 2026) and doesn't serve every model to
# every key. So the model is picked from the key's own model list; these are tried only if that list can't be read.
FALLBACKS = ["nvidia/nemotron-3-ultra-550b-a55b", "nvidia/nemotron-3-nano-30b-a3b",
             "nvidia/llama-3.3-nemotron-super-49b-v1.5", "nvidia/nvidia-nemotron-nano-9b-v2"]
NOT_CHAT = ("embed", "rerank", "reward", "safety", "guard", "-vl", "vl-", "parse", "retriever", "ocr", "audio",
            "asr", "tts", "omni", "voice", "speech", "vision", "translate", "pii", "nemoguard")
TIER = (("super", 0), ("ultra", 1), ("lightning", 2), ("nano", 3))   # which size to prefer within a version
GONE = (404, 410)               # not served to this key / retired


class NemotronError(Exception):
    def __init__(self, message, code=None):
        super().__init__(message)
        self.code = code


def messages(mode, picks, extra=""):
    rows = [{"sym": p["sym"], "side": p["side"], "setup": p["setup"], "score": p["score"], "close": p["close"],
             "chg_pct": p["chg"], "entry": p["entry"], "stop": p["stop"], "t1": p["t1"], "t2": p["t2"],
             "risk_pct": p["risk_pct"], **{k: v for k, v in p["facts"].items() if v is not None}}
            for p in picks]
    user = f"{mode.upper()} shortlist ({len(rows)} picks):\n" + json.dumps(rows, separators=(",", ":"))
    if extra:
        user += "\n" + extra
    return [{"role": "system", "content": SYSTEM.format(style=STYLE[mode])},
            {"role": "user", "content": user}]


def _strip_thinking(text):
    text = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S)
    text = re.sub(r"^.*?</think>", "", text, flags=re.S)       # thinking cut off without its opening tag
    text = re.sub(r"<think>.*$", "", text, flags=re.S)          # thinking never closed: no answer after it
    return re.sub(r"```(?:json)?", "", text)


def _json_part(text):
    """The answer's JSON object: the first one with "picks" in it, else the last object in the text."""
    text = _strip_thinking(text)
    dec, found, i = json.JSONDecoder(), [], text.find("{")
    while i >= 0:
        try:
            obj, end = dec.raw_decode(text, i)
        except ValueError:
            i = text.find("{", i + 1)
            continue
        if isinstance(obj, dict):
            if "picks" in obj:
                return obj
            found.append(obj)
        i = text.find("{", end)
    if found:
        return found[-1]
    raise NemotronError("no JSON in the answer", code="nojson")


def parse(text, symbols):
    """{"market": str, "picks": {sym: {verdict, confidence, why, risk}}}, keeping only symbols we asked about."""
    d = _json_part(text)
    wanted = {s.upper() for s in symbols}
    out = {}
    for p in d.get("picks") or []:
        if not isinstance(p, dict):
            continue
        sym = str(p.get("sym", "")).upper().strip()
        if sym not in wanted or sym in out:
            continue
        v = str(p.get("verdict", "")).upper().strip()
        v = v if v in VERDICTS else "WATCH"
        try:
            conf = max(1, min(5, int(round(float(p.get("confidence", 3))))))
        except (TypeError, ValueError):
            conf = 3
        out[sym] = {"verdict": v, "confidence": conf,
                    "why": str(p.get("why", ""))[:300], "risk": str(p.get("risk", ""))[:200]}
    return {"market": str(d.get("market", ""))[:400], "picks": out}


def chat(key, model, msgs, base_url=BASE_URL, timeout=180, retries=3):
    """(text of the reply, finish reason). Asks the model to answer without thinking out loud first
    (Nemotron 3's enable_thinking switch, Nemotron Nano's /no_think): its thinking can use up the room before the
    answer. If the API refuses the switch (400/422), asks again without it."""
    sys_msg = dict(msgs[0], content=msgs[0]["content"] + "\n/no_think") if msgs[0]["role"] == "system" else msgs[0]
    body = {"model": model, "messages": [sys_msg] + msgs[1:], "temperature": 0.2, "top_p": 0.95,
            "max_tokens": 8192, "stream": False, "chat_template_kwargs": {"enable_thinking": False}}
    attempt = 0
    while True:
        req = urllib.request.Request(base_url.rstrip("/") + "/chat/completions", data=json.dumps(body).encode(),
                                     method="POST", headers={"Authorization": f"Bearer {key}",
                                                             "Content-Type": "application/json",
                                                             "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                d = json.loads(r.read())
            choice = (d.get("choices") or [{}])[0]
            msg = choice.get("message") or {}
            text = msg.get("content") or ""
            if isinstance(text, list):                  # content given as parts
                text = "".join(p.get("text", "") for p in text if isinstance(p, dict))
            if "{" not in text and msg.get("reasoning_content"):
                text = (msg["reasoning_content"] or "") + "\n" + text   # some models answer inside the reasoning
            return text, choice.get("finish_reason")
        except urllib.error.HTTPError as e:
            detail = e.read().decode(errors="replace")[:200]
            if e.code in (401, 403):
                raise NemotronError("NVIDIA rejected the API key. Paste a new one from build.nvidia.com "
                                    "in Settings.") from None
            if e.code in GONE:
                why = "has been retired" if e.code == 410 else "isn't available to this key"
                raise NemotronError(f"The model {model} {why} (NVIDIA answered {e.code}).", code=e.code) from None
            if e.code in (400, 422) and "chat_template_kwargs" in body:
                del body["chat_template_kwargs"]        # this model doesn't take the switch
                continue
            if e.code in (429, 500, 502, 503, 504) and attempt < retries - 1:
                attempt += 1
                time.sleep(5 * attempt)
                continue
            raise NemotronError(f"NVIDIA error {e.code}: {detail}") from None
        except (urllib.error.URLError, TimeoutError) as e:
            attempt += 1
            if attempt >= retries:
                raise NemotronError(f"Can't reach NVIDIA: {getattr(e, 'reason', e)}") from None
            time.sleep(3)
        except ValueError:
            raise NemotronError("NVIDIA's reply was not readable.") from None
        if attempt >= retries:
            raise NemotronError("NVIDIA kept refusing the request; try again in a minute.")


def list_models(key, base_url=BASE_URL):
    """Model ids NVIDIA lists for this key ([] if the list can't be read)."""
    req = urllib.request.Request(base_url.rstrip("/") + "/models",
                                 headers={"Authorization": f"Bearer {key}", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return [m.get("id", "") for m in json.loads(r.read()).get("data", []) if isinstance(m, dict)]
    except (urllib.error.URLError, TimeoutError, ValueError, AttributeError):
        return []


def chat_models(listed):
    """The Nemotron text-chat models in a model list, best first: newest version, then super / ultra / lightning / nano."""
    def rank(m):
        low = m.lower()
        v = re.search(r"nemotron-(\d+(?:\.\d+)?)", low)
        tier = next((t for word, t in TIER if word in low), 4)
        return (-(float(v.group(1)) if v else 0), tier, m)
    keep = [m for m in listed if "nemotron" in m.lower() and not any(w in m.lower() for w in NOT_CHAT)]
    return sorted(dict.fromkeys(keep), key=rank)


def candidates(model, listed):
    """Models to try instead of `model`: the key's own Nemotron chat models, or the known ones if there's no list."""
    return [m for m in (chat_models(listed) or FALLBACKS) if m != model]


def _snippet(text, finish):
    s = " ".join((text or "").split())
    s = f"“{s[:160]}{'…' if len(s) > 160 else ''}”" if s else "nothing"
    return s + (" (cut off: it ran out of room)" if finish == "length" else "")


def ask(key, model, msgs, syms, base_url=BASE_URL):
    """One model's review. A reply without JSON gets one follow-up asking for the JSON alone."""
    text, finish = chat(key, model, msgs, base_url)
    try:
        return parse(text, syms)
    except NemotronError:
        pass
    again = msgs + [{"role": "assistant", "content": _strip_thinking(text)[-3000:] or "(no answer)"},
                    {"role": "user", "content": "Reply with ONLY the JSON object in the format described, "
                                                "for every symbol, and nothing else."}]
    text2, finish2 = chat(key, model, again, base_url)
    try:
        return parse(text2, syms)
    except NemotronError:
        raise NemotronError(f"{model} answered {_snippet(text2 or text, finish2 or finish)} without the JSON "
                            "verdicts.", code="nojson") from None


def review(key, model, mode, picks, base_url=BASE_URL, fallback=True):
    """(review, model used). Model "auto", or one that is retired, not served (404/410) or never gives the JSON:
    tries the best Nemotron chat models this key can use, and returns the one that answered."""
    if not picks:
        return {"market": "Nothing passed the scan.", "picks": {}}, model
    msgs, syms = messages(mode, picks), [p["sym"] for p in picks]
    problems = []
    order = [] if model == "auto" else [model]
    if fallback or model == "auto":
        order += candidates(model, list_models(key, base_url))[:5]
    for m in dict.fromkeys(order):
        try:
            return ask(key, m, msgs, syms, base_url), m
        except NemotronError as e:
            if e.code not in GONE + ("nojson",) or not fallback and model != "auto":
                raise
            problems.append(str(e))
    if not problems:
        raise NemotronError("NVIDIA lists no Nemotron chat model for this key.", code=404)
    if all("JSON" not in p for p in problems):
        problems.append("None of them is served to this key: on build.nvidia.com open a Nemotron model, press "
                        "Get API Key there, and paste that key in Settings.")
    raise NemotronError(" | ".join(problems[:5]), code="nojson" if any("JSON" in p for p in problems) else 404)


def demo_review(mode, picks):
    """What the page shows without an NVIDIA key: simple rules standing in for the model, labelled demo."""
    out = {}
    for p in picks:
        f, long_ = p["facts"], p["side"] == "LONG"
        r = f.get("rsi", 50)
        stretched = (long_ and r > 72) or (not long_ and r < 28)
        wide = p["risk_pct"] > (1.5 if mode == "intraday" else 3)
        if stretched or wide:
            v, why = "SKIP", ("RSI is stretched; a late entry." if stretched else "The stop is too far away.")
        elif p["score"] >= 90 and p["facts"].get("rvol", p["facts"].get("vol_ratio", 1)) >= 1.5:
            v, why = "TAKE", "Trend, momentum and volume line up: " + "; ".join(p["reasons"][:2]) + "."
        else:
            v, why = "WATCH", "Only part of the setup is there; wait for the entry to trigger."
        out[p["sym"]] = {"verdict": v, "confidence": 4 if v == "TAKE" else 2 if v == "SKIP" else 3,
                         "why": why, "risk": "A reversal through the stop."}
    longs = sum(p["side"] == "LONG" for p in picks)
    side = "longs" if longs >= len(picks) - longs else "shorts"
    return {"market": f"Demo review (no NVIDIA key): {side} outnumber the other side.", "picks": out}
