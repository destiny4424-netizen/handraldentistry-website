"""The IPO side of Long Term Picks: current, upcoming and recently listed IPOs, their subscription numbers, the
apply / hold / exit advice (ipoadvice.py) and the IPO alerts.

  - NSE's public IPO pages (the same JSON its website uses): current issues and upcoming issues every 30 minutes
    in market hours, and each open IPO's subscription by category (QIB, NII, retail). NSE wants a browser-like
    visit first (cookies), which this does. Anything NSE doesn't give (GMP, the company's numbers from its RHP) the
    user types in; it is kept per phone.
  - Pasted from NSE's website: NSE blocks servers from its IPO pages, so the owner copies NSE's Current / Upcoming
    Issues table on the phone and pastes it into the IPO tab (parse_paste), and on the last day an IPO's
    subscription-by-category table (parse_detail). Rows without NSE's symbol get a key made from the name; once the
    company is trading, its NSE symbol is found by name in Dhan's list (ticker_fn) for the prices after listing.
  - IPOs seen are remembered for a year (LT_DATA_DIR/ipo/known.json); after listing (about 3 working days after
    the issue closes) their daily prices come from Dhan, as for any stock, and the stock's scorecard once Screener
    has its results.
Demo mode uses made-up IPOs (demoipo.py).
"""
import http.cookiejar
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone

import demoipo
import ipoadvice

NSE = "https://www.nseindia.com"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"
IST = timezone(timedelta(hours=5, minutes=30))

DATA, DEMO = None, False
KNOWN = {}                                             # symbol -> record
STATE = {"at": 0, "error": None, "subs_at": 0, "pasted_at": 0}
_lock = threading.Lock()
px_fn = lambda sym, fetch=False: None                  # noqa: E731 - set by the server: daily candles of a symbol
ticker_fn = lambda name: None                          # noqa: E731 - set by the server: NSE symbol of a company name
score_fn = lambda sym: None                            # noqa: E731 - set by the server: the stock's scorecard row
on_check = None                                        # set by the server: called after each refresh (alerts)


def init(data_dir, demo):
    global DATA, DEMO
    DATA, DEMO = data_dir, demo
    (DATA / "ipo").mkdir(parents=True, exist_ok=True)
    if DEMO:
        KNOWN.update(demoipo.ipos())
    else:
        KNOWN.update(_load(DATA / "ipo" / "known.json", {}))


def _load(path, default):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return default


def _save():
    tmp = DATA / "ipo" / "known.tmp"
    tmp.write_text(json.dumps(KNOWN, separators=(",", ":")))
    os.replace(tmp, DATA / "ipo" / "known.json")


# ── NSE ──────────────────────────────────────────────────────────────────────────────────────
class _Nse:
    def __init__(self):
        self.jar = http.cookiejar.CookieJar()
        self.op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))
        self.warm = 0

    def _req(self, url, accept):
        r = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": accept, "Accept-Language": "en-IN,en;q=0.9",
                                                 "Referer": NSE + "/market-data/all-upcoming-issues-ipo"})
        with self.op.open(r, timeout=25) as resp:
            return resp.read()

    def get(self, path):
        for attempt in (0, 1):
            if time.time() - self.warm > 600 or attempt:
                self._req(NSE + "/", "text/html")
                self._req(NSE + "/market-data/all-upcoming-issues-ipo", "text/html")
                self.warm = time.time()
            try:
                return json.loads(self._req(NSE + path, "application/json, text/plain, */*"))
            except (urllib.error.HTTPError, ValueError):
                if attempt:
                    raise
        return None


_nse = _Nse()


def pick(d, *names):
    low = {str(k).lower(): v for k, v in (d or {}).items()}
    for n in names:
        v = low.get(n.lower())
        if v not in (None, "", "-", "NA"):
            return v
    return None


def parse_date(s):
    if not s:
        return None
    s = re.sub(r"[\s,/]+", " ", str(s).strip()).replace("- ", "-").replace(" -", "-")
    for t in (s, s[:11], s[:10]):
        for f in ("%d-%b-%Y", "%Y-%m-%d", "%d-%m-%Y", "%d %b %Y", "%d-%B-%Y", "%d %B %Y", "%d %m %Y"):
            try:
                return datetime.strptime(t, f).date()
            except ValueError:
                pass
    return None


def prices(s):
    xs = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", str(s or "").replace(",", ""))]
    xs = [x for x in xs if x > 0]
    return (min(xs), max(xs)) if xs else (None, None)


def working_days_after(d, n):
    while n:
        d += timedelta(days=1)
        if d.weekday() < 5:
            n -= 1
    return d


def parse_issue(d):
    """One row of NSE's current/upcoming issues -> our record (None if not usable)."""
    sym = pick(d, "symbol")
    start, end = parse_date(pick(d, "issueStartDate", "bidStartDate", "startDate")), parse_date(pick(d, "issueEndDate", "bidEndDate", "endDate"))
    if not sym or not end:
        return None
    lo, hi = prices(pick(d, "issuePrice", "priceBand", "price"))
    series = str(pick(d, "series") or "").upper()
    lot = pick(d, "lotSize", "minBidQuantity", "marketLot", "minBidQty")
    times = pick(d, "noOfTime", "noOfTimes", "subscription")
    rec = {"symbol": str(sym).upper(), "name": str(pick(d, "companyName", "company", "name") or sym).strip(),
           "sme": series in ("SME", "SM", "ST") or "SME" in series, "series": series, "open": (start or end).isoformat(),
           "close": end.isoformat(), "listing": working_days_after(end, 3).isoformat(), "price_lo": lo, "price_hi": hi,
           "lot": int(float(lot)) if lot and re.match(r"^\d+(\.\d+)?$", str(lot)) else None,
           "issue_size": pick(d, "issueSize", "totalIssueSize"), "subs": {}}
    t = ipoadvice.num(times)
    if t is not None:
        rec["subs"]["total"] = t
    return rec


CATS = [("qualified", "qib"), ("qib", "qib"), ("non institutional", "nii"), ("nii", "nii"), ("retail", "retail"),
        ("rii", "retail"), ("employee", "employee"), ("total", "total")]


def parse_subs(obj):
    """NSE's subscription-by-category JSON -> {"qib", "nii", "retail", "employee", "total"} (times subscribed)."""
    rows = []

    def walk(o):
        if isinstance(o, dict):
            if any("categ" in str(k).lower() for k in o):
                rows.append(o)
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    walk(obj)
    out = {}
    for r in rows:
        cat = str(next((v for k, v in r.items() if "categ" in str(k).lower()), "")).lower()
        key = next((k for w, k in CATS if w in cat), None)
        if not key or key in out:
            continue
        t = None
        for k, v in r.items():
            if re.search(r"time|meant", str(k), re.I):
                t = ipoadvice.num(v)
                if t is not None:
                    break
        if t is None:
            bid = next((ipoadvice.num(v) for k, v in r.items() if "bid" in str(k).lower() and ipoadvice.num(v)), None)
            off = next((ipoadvice.num(v) for k, v in r.items() if "offer" in str(k).lower() and ipoadvice.num(v)), None)
            t = round(bid / off, 2) if bid and off else None
        if t is not None:
            out[key] = t
    return out


def refresh():
    """Read NSE's current and upcoming issues, and the subscription of open/just-closed ones."""
    found = {}
    for path in ("/api/ipo-current-issue", "/api/all-upcoming-issues?category=ipo"):
        obj = _nse.get(path)
        rows = obj if isinstance(obj, list) else (obj or {}).get("data") or []
        for d in rows:
            rec = parse_issue(d) if isinstance(d, dict) else None
            if rec:
                found[rec["symbol"]] = rec
    today = date.today().isoformat()
    with _lock:
        for sym, rec in found.items():
            old = KNOWN.get(sym) or {}
            rec["subs"] = dict(old.get("subs") or {}, **rec["subs"])
            KNOWN[sym] = dict(old, **{k: v for k, v in rec.items() if v is not None})
        for sym, rec in list(KNOWN.items()):
            if rec["open"] <= today <= working_days_after(date.fromisoformat(rec["close"]), 1).isoformat():
                try:
                    s = parse_subs(_nse.get("/api/ipo-active-category?symbol=" + urllib.request.quote(sym)))
                    if s:
                        rec["subs"] = dict(rec.get("subs") or {}, **s)
                        rec["subs_at"] = time.time()
                except Exception as e:                # noqa: BLE001 - keep the rest
                    STATE["error"] = f"subscription {sym}: {type(e).__name__}: {e}"
                time.sleep(1)
        cut = (date.today() - timedelta(days=400)).isoformat()
        for sym in [s for s, r in KNOWN.items() if r["close"] < cut]:
            KNOWN.pop(sym)
        _save()
    STATE.update(at=time.time(), error=None if found else "NSE returned no IPOs")


def loop():
    while True:
        try:
            now = datetime.now(IST)
            busy = now.weekday() < 5 and 9 <= now.hour < 20
            if time.time() - STATE["at"] > (1800 if busy else 6 * 3600):
                refresh()
                if now.hour >= 16 or not busy:                      # the day's prices of listed IPOs
                    for rec in list(KNOWN.values()):
                        if status_of(rec) == "listed":
                            try:
                                px_fn(tick(rec), True)
                            except Exception:                       # noqa: BLE001 - not on Dhan yet
                                pass
                if on_check:
                    on_check()
        except Exception as e:                        # noqa: BLE001
            STATE["error"] = f"{type(e).__name__}: {e}"
            print("IPOs:", e, flush=True)
            STATE["at"] = time.time() - 1200          # try again in about 10 minutes
        time.sleep(120)


# ── Pasted from NSE's website ────────────────────────────────────────────────────────────────
TYPES = re.compile(r"^(?:equity|equity shares?|sme|sme ipo|ipo|debt|ncds?|bonds?|reits?|invits?)$", re.I)
STATUS_W = re.compile(r"^(?:active|forthcoming|upcoming|open|closed?|live)$", re.I)
_N = r"(?i:rs\.?|₹|inr)?\s*\d[\d,]*(?:\.\d+)?"
VAL = re.compile(rf"^(?:-|–|na|n\.a\.?|nil|{_N}\s*(?:x|times|cr\.?|crores?|lakhs?|shares)?(?:\s*(?:to|-|–)\s*{_N})?)$", re.I)
SYM = re.compile(r"^[A-Z][A-Z0-9&\-]{1,19}$")
DATE_CELL = re.compile(r"^(?:\d{1,2}[- ]?[A-Za-z]{3,9}[- ,]*\d{4}|\d{4}-\d\d-\d\d|\d{1,2}[-/]\d{1,2}[-/]\d{4})$")
HEAD = re.compile(r"company|security|issue|status|price|size|offered|reserved|bid|times|subscri|symbol|lot|date|series|type|range", re.I)


def _cells(text):
    out = [re.sub(r"\s+", " ", c).strip() for c in re.split(r"[\t\r\n]+", str(text or ""))]
    return [c for c in out if c]


def _dcell(c):
    return parse_date(c) if DATE_CELL.match(c) else None


def norm_name(name):
    """'Monomark Engineering (India) Limited' -> 'MONOMARKENGINEERINGINDIA' (to match names across sources)."""
    n = re.sub(r"\b(?:limited|ltd|pvt|private|the)\b\.?", " ", str(name or "").lower())
    return re.sub(r"[^a-z0-9]", "", n).upper()


def _key(name):
    k = re.sub(r"INDIA$", "", norm_name(name))[:20] or norm_name(name)[:20]
    return k if k and k[0].isalpha() else ("X" + k)[:20]


def _field(label):
    lb = label.lower()
    for words, f in ((("times", "subscri"), "total"), (("lot",), "lot"), (("range", "band"), "band"), (("price",), "price"),
                     (("offered", "reserved"), "offered"), (("bid",), "bid"), (("size",), "size"), (("symbol",), "symbol")):
        if any(w in lb for w in words):
            return f
    return None


def parse_paste(text):
    """NSE's Current Issues / Upcoming Issues table, as copied from the website on a phone or computer (cells split
    by tabs or new lines; with or without the header row) -> [record]."""
    cells = _cells(text)
    anchors = [i for i in range(len(cells) - 1) if _dcell(cells[i]) and _dcell(cells[i + 1])]
    heads = [c for c in cells[:anchors[0]] if HEAD.search(c) and len(c) < 60] if anchors else []
    after = next((i for i, h in enumerate(heads) if "status" in h.lower()), None)
    if after is None:
        after = next((i for i, h in enumerate(heads) if "end" in h.lower() or "close" in h.lower()), None)
    tail_heads = [_field(h) for h in heads[after + 1:]] if after is not None else []
    rows, prev_end = [], 0
    for a in anchors:
        if a < prev_end:
            continue
        j, typ, sym = a - 1, None, None
        for _ in range(2):                                     # security type and/or symbol right before the dates
            if j >= prev_end and TYPES.match(cells[j]) and not typ:
                typ = cells[j]
            elif j >= prev_end and SYM.match(cells[j]) and not sym and " " not in cells[j]:
                sym = cells[j]
            else:
                break
            j -= 1
        name = cells[j] if j >= prev_end and re.search(r"[A-Za-z]", cells[j]) and not _dcell(cells[j]) \
            and not VAL.match(cells[j]) and not HEAD.fullmatch(cells[j]) else None
        if not name and sym:
            name = sym
        start, end = _dcell(cells[a]), _dcell(cells[a + 1])
        k = a + 2
        if k < len(cells) and STATUS_W.match(cells[k]):
            k += 1
        vals = []
        while k < len(cells) and VAL.match(cells[k]):
            vals.append(cells[k])
            k += 1
        prev_end = k
        if not name or not end:
            continue
        got = {}
        if tail_heads and len(tail_heads) == len(vals):
            for f, v in zip(tail_heads, vals):
                if f and v not in ("-", "–") and f not in got:
                    got[f] = v
        else:
            for n, v in enumerate(vals):
                if re.search(r"\d\s*(?:to|-|–)\s*(?:rs\.?|₹)?\s*\d|rs|₹", v, re.I) and "band" not in got:
                    got["band"] = v
                elif re.search(r"x|times", v, re.I) and "total" not in got:
                    got["total"] = v
                elif n == len(vals) - 1 and n and "." in v and "total" not in got and (ipoadvice.num(v) or 1e9) < 10000:
                    got["total"] = v
        lo, hi = prices(got.get("band") or got.get("price"))
        sme = bool(typ and "sme" in typ.lower())
        rec = {"symbol": sym or _key(name), "name": name, "sme": sme, "series": "SME" if sme else "EQ",
               "open": (start or end).isoformat(), "close": end.isoformat(), "listing": working_days_after(end, 3).isoformat(),
               "price_lo": lo, "price_hi": hi, "subs": {}}
        if not sym:
            rec["guess"] = True
        lot = ipoadvice.num(got.get("lot"))
        if lot and lot > 0:
            rec["lot"] = int(lot)
        if got.get("size"):
            rec["issue_size"] = got["size"]
        t = ipoadvice.num(re.sub(r"(?i)x|times", "", got.get("total") or ""))
        if t is None and ipoadvice.num(got.get("offered")) and ipoadvice.num(got.get("bid")) is not None:
            t = round(ipoadvice.num(got["bid"]) / ipoadvice.num(got["offered"]), 2)
        if t is not None:
            rec["subs"]["total"] = t
        rows.append(rec)
    return rows


def parse_detail(text):
    """One IPO's page or subscription table from NSE -> {"subs": {...}, "price_lo", "price_hi", "lot", "symbol"}."""
    text = str(text or "")
    if "\t" in text:                                           # copied on a computer: one table row per line
        rows = [[c.strip() for c in ln.split("\t") if c.strip()] for ln in text.splitlines()]
    else:                                                      # on a phone: one cell per line
        rows = [_cells(text)]
    subs = {}
    for cells in rows:
        for i, c in enumerate(cells):
            low = c.lower()
            if len(c) > 90 or VAL.match(c) or re.search(r"\bno\.|\bshares\b|times|categor|meant|offered", low):
                continue
            key = next((k for w, k in CATS if w in low), None)
            if not key or key in subs:
                continue
            raw, k = [], i + 1
            while k < len(cells) and VAL.match(cells[k]):
                raw.append(cells[k])
                k += 1
            nums = [ipoadvice.num(re.sub(r"(?i)x|times|rs\.?|₹", "", v)) for v in raw]
            dec = [n for v, n in zip(raw, nums) if n is not None and "." in v]
            nums = [n for n in nums if n is not None]
            if not nums:
                continue
            t = dec[-1] if dec else nums[-1]
            if t > 2000 and len(nums) >= 2 and nums[-2] > 0:           # only shares offered and bid for were copied
                t = round(nums[-1] / nums[-2], 2)
            if t <= 2000:
                subs[key] = round(t, 2)
    cells = _cells(text)
    flat = " ".join(cells)
    out = {"subs": subs}
    m = re.search(rf"(?i:price\s*(?:band|range)|issue\s*price|offer\s*price)[^\d]{{0,20}}({_N})(?:\s*(?:to|-|–)\s*({_N}))?", flat)
    if m:
        out["price_lo"], out["price_hi"] = prices(m.group(0)[m.start(1) - m.start(0):])
    m = re.search(r"(?i:lot\s*size|market\s*lot|bid\s*lot|minimum\s*bid(?:\s*quantity)?)[^\d]{0,25}(\d[\d,]*)", flat)
    if m:
        out["lot"] = int(m.group(1).replace(",", ""))
    m = re.search(r"(?i:\bsymbol\b)[\s:]*([A-Z][A-Z0-9&\-]{1,19})\b", flat)
    if m and not TYPES.match(m.group(1)):
        out["symbol"] = m.group(1)
    return out


def merge_pasted(rows):
    """Add or update pasted IPOs; an IPO already known (by NSE symbol or by name) is updated, not doubled."""
    by_name = {norm_name(r["name"]): s for s, r in KNOWN.items()}
    added, updated = [], []
    with _lock:
        for rec in rows:
            sym = rec["symbol"] if rec["symbol"] in KNOWN else by_name.get(norm_name(rec["name"]))
            if sym:
                old = KNOWN[sym]
                subs = dict(old.get("subs") or {}, **rec["subs"])
                new = {k: v for k, v in rec.items() if v is not None and k not in ("symbol", "subs", "guess")}
                if not rec.get("guess") and old.get("guess"):
                    new["ticker"] = rec["symbol"]
                KNOWN[sym] = dict(old, **new, subs=subs)
                updated.append(old["name"])
            else:
                sym = rec["symbol"]
                while sym in KNOWN:
                    sym = sym[:18] + "2"
                KNOWN[sym] = dict(rec, symbol=sym)
                by_name[norm_name(rec["name"])] = sym
                added.append(rec["name"])
        cut = (date.today() - timedelta(days=400)).isoformat()
        for sym in [s for s, r in KNOWN.items() if r["close"] < cut]:
            KNOWN.pop(sym)
        STATE["pasted_at"] = time.time()
        _save()
    return {"added": added, "updated": updated}


def paste_into(sym, text):
    """The subscription (and price band, lot, symbol) of one IPO, pasted from its NSE page."""
    rec = KNOWN.get(str(sym or "").upper())
    if not rec:
        return {"error": "Unknown IPO."}
    got = parse_detail(text)
    if not (got["subs"] or got.get("price_hi") or got.get("lot") or got.get("symbol")):
        return {"error": "Couldn't find subscription numbers in that. Copy the table with the categories (QIB, NII, "
                         "Retail, Total) and the number of times each is subscribed."}
    with _lock:
        if got["subs"]:
            rec["subs"] = dict(rec.get("subs") or {}, **got["subs"])
            rec["subs_at"] = time.time()
        for k in ("price_lo", "price_hi", "lot"):
            if got.get(k):
                rec[k] = got[k]
        if got.get("symbol") and rec.get("guess"):
            rec["ticker"] = got["symbol"]
        _save()
    return {"ok": True, "got": got}


def tick(rec):
    """The NSE symbol to read prices and the scorecard by (looked up by name for pasted IPOs)."""
    if rec.get("guess") and not rec.get("ticker"):
        try:
            t = ticker_fn(rec["name"])
        except Exception:                             # noqa: BLE001
            t = None
        if t:
            rec["ticker"] = t
    return rec.get("ticker") or rec["symbol"]


# ── Answers ──────────────────────────────────────────────────────────────────────────────────
def status_of(rec, today=None):
    today = (today or date.today()).isoformat()
    if today < rec["open"]:
        return "upcoming"
    if today <= rec["close"]:
        return "open"
    if today < rec["listing"]:
        return "closed"
    return "listed"


def listed_candles(rec):
    """Daily candles from the listing day on (None if not trading yet)."""
    if DEMO:
        c = demoipo.candles(rec)
    else:
        try:
            c = px_fn(tick(rec))
        except Exception:                             # noqa: BLE001 - prices are a bonus
            c = None
    if not c:
        return None
    start = datetime.combine(date.fromisoformat(rec["close"]) + timedelta(days=1), datetime.min.time(), IST).timestamp()
    c = [x for x in c if x["t"] >= start]
    return c or None


def inputs_for(rec, dev_inputs):
    """The device's own numbers for this IPO, else the demo's sample numbers."""
    mine = (dev_inputs or {}).get(rec["symbol"])
    return mine if mine else (rec.get("sample") or {})


def view(rec, dev_inputs=None, detail=False):
    st = status_of(rec)
    x = inputs_for(rec, dev_inputs)
    j = ipoadvice.judge(dict(rec, status=st), x)
    out = {k: rec.get(k) for k in ("symbol", "name", "sme", "open", "close", "listing", "price_lo", "price_hi", "lot", "issue_size")}
    out.update(status=st, subs=rec.get("subs") or {}, verdict=j["verdict"], tone=j["tone"], key=j["key"], demand=j["demand"],
               quality=j["quality"], gmp_pct=j["gmp_pct"], own_inputs=bool((dev_inputs or {}).get(rec["symbol"])),
               min_invest=round(rec["lot"] * rec["price_hi"]) if rec.get("lot") and rec.get("price_hi") else None)
    if st == "listed":
        c = listed_candles(rec)
        r = score_fn(tick(rec))
        score = (r or {}).get("s", {}).get("score") if r else None
        a = ipoadvice.after_listing(rec.get("price_hi"), c, j["quality"], score) if c else None
        out.update(after=a, score=score, ticker=tick(rec))
        if detail and c:
            out["chart"] = [[x["t"], x["c"]] for x in c[-260:]]
    if detail:
        out.update(judge=j, inputs=x, fields=ipoadvice.FIELDS, subs_at=rec.get("subs_at"), demo=DEMO)
    return out


ORDER = {"open": 0, "closed": 1, "upcoming": 2, "listed": 3}


def board(dev_inputs=None):
    rows = [view(r, dev_inputs) for r in KNOWN.values()]
    rows.sort(key=lambda r: (ORDER[r["status"]], r["close"] if r["status"] != "listed" else "~" + str(10 ** 8 - int(r["listing"].replace("-", "")))))
    return rows


def detail(sym, dev_inputs=None):
    rec = KNOWN.get(str(sym or "").upper())
    if not rec:
        return {"error": "Not in the IPO list (only IPOs on NSE from the last year)."}
    return view(rec, dev_inputs, detail=True)


def clean_inputs(body):
    out = {}
    for k in ipoadvice.FIELDS:
        v = ipoadvice.num(body.get(k))
        if v is not None and -1e6 < v < 1e6:
            out[k] = v
    return out


def check(body):
    """A hand-entered IPO (not in NSE's list, or to try numbers)."""
    hi = ipoadvice.num(body.get("price_hi"))
    if not hi or hi <= 0:
        return {"error": "Enter the upper end of the price band."}
    subs = {k: ipoadvice.num(body.get(k)) for k in ("qib", "nii", "retail", "total")}
    subs = {k: v for k, v in subs.items() if v is not None}
    j = ipoadvice.judge({"price_hi": hi, "sme": bool(body.get("sme")), "status": "closed" if subs else "open", "subs": subs},
                        clean_inputs(body))
    return j


def status():
    return {"ipos": len(KNOWN), "at": STATE["at"], "error": STATE["error"], "pasted_at": STATE["pasted_at"]}


# ── A phone's allotments and IPO alerts ──────────────────────────────────────────────────────
def me(d):
    allot = []
    for a in d.get("allotted") or []:
        rec = KNOWN.get(a["symbol"])
        v = view(rec, d.get("inputs")) if rec else {"symbol": a["symbol"], "name": a["symbol"], "status": "unknown"}
        after = None
        if rec and v["status"] == "listed":
            c = listed_candles(rec)
            after = ipoadvice.after_listing(a["price"], c, v.get("quality"), v.get("score")) if c else None
        allot.append(dict(a, name=v.get("name"), status=v.get("status"), listing=v.get("listing"), after=after,
                          plan=ipoadvice.judge(dict(rec, status=v["status"]), inputs_for(rec, d.get("inputs")))["after_listing"] if rec else []))
    return {"alerts": bool(d.get("alerts")), "allotted": allot}


def alert_lines(d, now=None):
    """[(key, title, body)] for one phone: new IPOs opening, last-day verdicts, and its allotments after listing."""
    now = now or datetime.now(IST)
    today = now.date().isoformat()
    lines = []
    if d.get("alerts"):
        for rec in KNOWN.values():
            st = status_of(rec, now.date())
            x = inputs_for(rec, d.get("inputs"))
            if st == "open" and rec["open"] == today:
                band = f"₹{rec['price_lo']:g}–{rec['price_hi']:g}" if rec.get("price_lo") else ""
                lines.append((f"ipo-open-{rec['symbol']}", f"IPO opens today: {rec['name']}",
                              f"{band}{' · SME' if rec.get('sme') else ''}. Closes {rec['close']}. The app's verdict comes on the "
                              f"last day, once the QIB numbers are in."))
            if st == "open" and rec["close"] == today and now.hour >= 15 and (rec.get("subs") or {}).get("qib") is not None:
                j = ipoadvice.judge(dict(rec, status="closed"), x)
                lines.append((f"ipo-last-{rec['symbol']}", f"Last day · {rec['name']}: {j['verdict']}",
                              ", ".join(j["demand_why"]) + ". " + " ".join(j["after_listing"][:1])))
    for a in d.get("allotted") or []:
        rec = KNOWN.get(a["symbol"])
        if not rec or status_of(rec, now.date()) != "listed":
            continue
        c = listed_candles(rec)
        v = view(rec, d.get("inputs"))
        aa = ipoadvice.after_listing(a["price"], c, v.get("quality"), v.get("score")) if c else None
        if not aa:
            continue
        if aa["days"] == 1:
            lines.append((f"ipo-listed-{rec['symbol']}", f"{rec['name']} listed {aa['listing_gain']:+.0f}%",
                          f"Closed at ₹{aa['last']:,.2f} ({aa['gain']:+.0f}% on your price). {aa['advice']}"))
        elif aa["tone"] in ("bad", "warn"):
            lines.append((f"ipo-exit-{rec['symbol']}-{aa['advice'][:12]}", f"{rec['name']}: {aa['advice'].split(':')[0]}", aa["advice"]))
    return lines
