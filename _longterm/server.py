"""Long Term Picks: find Indian stocks worth holding for years, with fundamentals, technicals and red flags.

    python3 server.py                 http://localhost:3080 (demo data until it has Dhan keys)
    python3 server.py --demo          always demo data

An app of its own (not the Trading Desk, not the Options Lab). It never places orders.

Where the data comes from:
  - The list of stocks: every NSE equity (series EQ) in Dhan's instrument list, refreshed daily.
  - Fundamentals: each company's Screener.in page (ten years of results, balance sheet, cash flow, ratios,
    shareholding), read slowly in the background (one page every few seconds) and kept for 7 days. The first
    full pass over ~2,000 stocks takes a few hours; searching a stock reads it at once.
  - Prices: Dhan daily candles (about 3 years), refreshed once a day after the close, plus NIFTY for
    relative strength.
Analysis: fundamentals.py (page reader and ratios), technicals.py (trend), scoring.py (scorecard, red flags,
screens). Page: static/index.html.
IPOs (the IPO tab): NSE's current and upcoming issues and their subscription (read from NSE, or pasted from NSE's
website where NSE blocks the server), apply / hold / exit rules (ipoadvice.py),
kept and served by ipo.py.
Mutual funds (the Funds tab): every Direct plan, Growth option fund from AMFI's daily NAV file, with each fund's
history from mfapi.in; scored within its category (funds.py), plans (fundplan.py), kept and served by mf.py.

Dhan keys, in order: keys saved in this app (Settings; LT_DATA_DIR/settings.json), else Meridian's saved keys
(LT_SHARED_SETTINGS, default /var/lib/orderblock-scanner/settings.json or ~/.orderblock-scanner/settings.json),
read-only and re-read when that file changes. No keys: demo data (made-up companies).

Environment:
  LT_HOST / LT_PORT       where to listen (127.0.0.1:3080)
  LT_DATA_DIR             settings and the downloaded data (~/.long-term-picks)
  LT_CLOUD=1              behind Caddy on the droplet: open to anyone with the address (no sign-in, as the other
                          trading apps); Dhan keys can't be changed from the web there
  LT_DEMO=1               demo data even with keys
  LT_FUND_GAP             seconds between Screener pages for the background reader (6; slows itself if told to)
Only Python's standard library is used.
"""
import csv
import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import demo
import fundamentals
import ipo
import mf
import planner
import scoring
import sectors
import signals
import webpush
import technicals

HERE = Path(__file__).resolve().parent
IST = timezone(timedelta(hours=5, minutes=30))
API = "https://api.dhan.co/v2"
SCRIP_MASTER = "https://images.dhan.co/api-data/api-scrip-master.csv"
SCREENER = "https://www.screener.in/company/{}/{}"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"
NIFTY_SID = "13"

HOST = os.environ.get("LT_HOST", "127.0.0.1")
PORT = int(os.environ.get("LT_PORT", "3080"))
DATA = Path(os.environ.get("LT_DATA_DIR") or Path.home() / ".long-term-picks")
CLOUD = os.environ.get("LT_CLOUD") == "1"
FORCE_DEMO = os.environ.get("LT_DEMO", "").lower() in ("1", "true", "yes") or "--demo" in sys.argv
FUND_GAP = float(os.environ.get("LT_FUND_GAP", "6"))
PARSER = 2                                             # bump to re-read pages when the reader learns more
FUND_TTL = 7 * 86400                                   # fundamentals change once a quarter; re-read weekly
SHARED = [Path(p) for p in (os.environ.get("LT_SHARED_SETTINGS") or "").split(os.pathsep) if p] or \
    [Path("/var/lib/orderblock-scanner/settings.json"), Path.home() / ".orderblock-scanner" / "settings.json"]
SYMBOL_RE = re.compile(r"^[A-Z0-9&_\-]{1,24}$")
TEST_SYMBOL = re.compile(r"^(NSETEST|TEST)|DUMMY", re.I)

DATA.mkdir(parents=True, exist_ok=True)
(DATA / "fund").mkdir(exist_ok=True)
(DATA / "px").mkdir(exist_ok=True)
SETTINGS_FILE = DATA / "settings.json"
SET_LOCK = threading.Lock()


# ── Settings and Dhan keys ────────────────────────────────────────────────────────────────────
def load_settings():
    try:
        return json.loads(SETTINGS_FILE.read_text())
    except (OSError, ValueError):
        return {}


def save_settings(**changes):
    with SET_LOCK:
        s = load_settings()
        s.update(changes)
        s = {k: v for k, v in s.items() if v not in (None, "")}
        tmp = SETTINGS_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(s, indent=1))
        os.chmod(tmp, 0o600)
        os.replace(tmp, SETTINGS_FILE)
        return s


_shared = {"path": None, "mtime": None, "keys": (None, None)}


def keys():
    """(client id, access token, where from). Own keys first, then Meridian's."""
    own = load_settings()
    if own.get("client_id") and own.get("access_token"):
        return str(own["client_id"]), own["access_token"], "this app"
    for p in SHARED:
        try:
            m = p.stat().st_mtime
        except OSError:
            continue
        if _shared["path"] != p or _shared["mtime"] != m:
            try:
                d = json.loads(p.read_text())
                _shared.update(path=p, mtime=m, keys=(d.get("client_id"), d.get("access_token")))
            except (OSError, ValueError):
                continue
        cid, tok = _shared["keys"]
        if cid and tok:
            return str(cid), tok, "Meridian"
    return None, None, None


def is_demo():
    return FORCE_DEMO or not keys()[1]


DEMO = is_demo()                                       # fixed at start: switching needs a restart


# ── Small file store ──────────────────────────────────────────────────────────────────────────
def _path(kind, sym):
    return DATA / kind / (re.sub(r"[^A-Za-z0-9_\-]", lambda m: f"%{ord(m.group()):02X}", sym) + ".json")


def read(kind, sym):
    try:
        return json.loads(_path(kind, sym).read_text())
    except (OSError, ValueError):
        return None


def write(kind, sym, obj):
    p = _path(kind, sym)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, separators=(",", ":")))
    os.replace(tmp, p)


# ── Dhan ──────────────────────────────────────────────────────────────────────────────────────
class DhanError(Exception):
    def __init__(self, message, fatal=True):
        super().__init__(message)
        self.fatal = fatal


_dhan_lock, _dhan_last = threading.Lock(), [0.0]


def dhan_post(path, body, retries=3):
    cid, tok, _ = keys()
    if not tok:
        raise DhanError("No Dhan keys.")
    req = urllib.request.Request(API + path, data=json.dumps(body).encode(), method="POST",
                                 headers={"access-token": tok, "client-id": str(cid),
                                          "Content-Type": "application/json", "Accept": "application/json"})
    for attempt in range(retries):
        with _dhan_lock:                               # data APIs: a few requests a second at most
            wait = 0.35 - (time.time() - _dhan_last[0])
            if wait > 0:
                time.sleep(wait)
            _dhan_last[0] = time.time()
        try:
            with urllib.request.urlopen(req, timeout=25) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            text = e.read().decode(errors="replace")
            if e.code == 429 or "DH-904" in text:
                time.sleep(3 * (attempt + 1))
                continue
            if e.code in (401, 403) or "DH-901" in text:
                raise DhanError("Dhan rejected the access token (it may have expired). Meridian renews its token "
                                "daily; or paste a new one in Settings.") from None
            if "DH-902" in text:
                raise DhanError("This Dhan account has no Data API subscription.") from None
            raise DhanError(f"Dhan error {e.code}: {text[:200]}", fatal=False) from None
        except (urllib.error.URLError, TimeoutError) as e:
            if attempt == retries - 1:
                raise DhanError(f"Can't reach Dhan: {getattr(e, 'reason', e)}") from None
            time.sleep(2)
    raise DhanError("Dhan kept rate-limiting the requests", fatal=False)


def dhan_daily(sid, segment="NSE_EQ", instrument="EQUITY", days=1120):
    now = datetime.now(IST)
    d = dhan_post("/charts/historical", {"securityId": str(sid), "exchangeSegment": segment, "instrument": instrument,
                                         "expiryCode": 0, "oi": False,
                                         "fromDate": (now - timedelta(days=days)).strftime("%Y-%m-%d"),
                                         "toDate": (now + timedelta(days=1)).strftime("%Y-%m-%d")})
    ks = ("timestamp", "open", "high", "low", "close", "volume")
    if not isinstance(d, dict) or not all(isinstance(d.get(k), list) for k in ks):
        return []
    return [{"t": int(t), "o": o, "h": h, "l": l, "c": c, "v": v} for t, o, h, l, c, v in zip(*(d[k] for k in ks)) if c]


# ── The list of stocks ────────────────────────────────────────────────────────────────────────
UNIVERSE = {}                                          # symbol -> {"name", "sid"}
STATE = {"universe_at": None, "universe_error": None, "fund_running": False, "fund_current": None,
         "fund_error": None, "screener_pause_until": 0, "px_running": False, "px_error": None, "px_day": None}


def load_universe():
    if DEMO:
        UNIVERSE.update({s: {"name": n, "sid": i} for s, n, i in demo.universe()})
        STATE["universe_at"] = time.time()
        return
    cache = DATA / "scrip-master.csv"
    if not cache.exists() or time.time() - cache.stat().st_mtime > 20 * 3600:
        with urllib.request.urlopen(urllib.request.Request(SCRIP_MASTER, headers={"User-Agent": UA}), timeout=120) as r:
            tmp = cache.with_suffix(".tmp")
            tmp.write_bytes(r.read())
            os.replace(tmp, cache)
    got = {}
    with open(cache, newline="", encoding="utf-8", errors="replace") as f:
        for row in csv.DictReader(f):
            if row.get("SEM_EXM_EXCH_ID") != "NSE" or row.get("SEM_SEGMENT") != "E" or row.get("SEM_SERIES") != "EQ":
                continue
            sym = (row.get("SEM_TRADING_SYMBOL") or "").strip().upper()
            if not sym or TEST_SYMBOL.search(sym) or not SYMBOL_RE.match(sym):
                continue
            got[sym] = {"name": (row.get("SM_SYMBOL_NAME") or row.get("SEM_CUSTOM_SYMBOL") or sym).strip(),
                        "sid": str(row.get("SEM_SMST_SECURITY_ID") or "")}
    if got:
        UNIVERSE.clear()
        UNIVERSE.update(got)
        STATE["universe_at"] = time.time()


# ── Screener.in fundamentals ──────────────────────────────────────────────────────────────────
_scr_lock, _scr_last = threading.Lock(), [0.0]


class SourceError(Exception):
    pass


def _get(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "text/html,application/xhtml+xml",
                                               "Accept-Language": "en-IN,en;q=0.9"})
    with urllib.request.urlopen(req, timeout=25) as r:
        return r.read().decode("utf-8", errors="replace")


SCR = {"gap": FUND_GAP, "crawl_until": 0.0, "user_until": 0.0, "strikes": 0, "ok_run": 0, "waiting": 0}


def _retry_after(e):
    try:
        return max(5.0, min(float(e.headers.get("Retry-After") or 0), 7200.0)) if e.headers else 0.0
    except (TypeError, ValueError):
        return 0.0


def _slow_down(e):
    """Screener said 429. The background reader backs off hard (10 min, doubling up to 2 hours, and reads more
    slowly from then on); a search waits only what Screener asks for (at most 2 minutes)."""
    ra = _retry_after(e)
    SCR["strikes"] = min(SCR["strikes"] + 1, 5)
    SCR["ok_run"] = 0
    SCR["gap"] = min(SCR["gap"] * 1.6, 30.0)
    now = time.time()
    SCR["crawl_until"] = now + max(ra, 600 * 2 ** (SCR["strikes"] - 1))
    SCR["user_until"] = now + min(max(ra, 45.0), 120.0)
    STATE["screener_pause_until"] = SCR["crawl_until"]


def screener_page(sym, user=False):
    """Parsed Screener page: consolidated figures if the company reports them, else standalone.
    user=True for a search: it jumps ahead of the background reader and isn't held by its long pause."""
    now = time.time()
    until = SCR["user_until"] if user else SCR["crawl_until"]
    if now < until:
        raise SourceError(f"Screener asked us to slow down; try again in {max(1, round((until - now) / 60))} min.")
    tried = []
    for kind in ("consolidated/", ""):
        if user:
            SCR["waiting"] += 1
        try:
            while not user and SCR["waiting"]:           # searches go first
                time.sleep(0.5)
            with _scr_lock:
                wait = (1.5 if user else SCR["gap"]) - (time.time() - _scr_last[0])
                if wait > 0:
                    time.sleep(wait)
                _scr_last[0] = time.time()
        finally:
            if user:
                SCR["waiting"] -= 1
        try:
            html = _get(SCREENER.format(urllib.parse.quote(sym, safe=""), kind))
        except urllib.error.HTTPError as e:
            if e.code == 429:
                _slow_down(e)
                raise SourceError("Screener asked us to slow down; try again in a minute or two.") from None
            if e.code == 404:
                tried.append("not found")
                continue
            if e.code == 403:
                raise SourceError("Screener refused the request (403): it may be blocking this server.") from None
            raise SourceError(f"Screener answered {e.code}.") from None
        except (urllib.error.URLError, TimeoutError) as e:
            raise SourceError(f"Can't reach Screener: {getattr(e, 'reason', e)}") from None
        SCR["ok_run"] += 1
        if SCR["ok_run"] >= 50 and SCR["gap"] > FUND_GAP:   # calm again: speed back up slowly
            SCR["gap"], SCR["ok_run"] = max(FUND_GAP, SCR["gap"] / 1.25), 0
            SCR["strikes"] = max(0, SCR["strikes"] - 1)
        try:
            d = fundamentals.parse(html)
        except ValueError:
            tried.append("unreadable")
            continue
        pl = d.get("profit-loss") or {}
        if kind and len([v for v in (pl.get("rows") or {}).get("Net Profit", []) if v is not None]) < 3:
            continue                                   # no consolidated accounts: the standalone page has them
        d["basis"] = "consolidated" if kind else "standalone"
        return d
    raise SourceError(f"Screener has no page for {sym} ({', '.join(tried) or 'no figures'}).")


def get_fund(sym, fetch=True, max_age=FUND_TTL, user=False):
    """{"at", "data"} or {"at", "error"} for a stock; fetches if missing or old (and fetch is True)."""
    if DEMO:
        u = UNIVERSE.get(sym)
        return {"at": time.time(), "data": demo.fundamentals(sym, u["name"])} if u else None
    hit = read("fund", sym)
    fresh = hit and time.time() - hit.get("at", 0) < (max_age if hit.get("data") else 86400) \
        and (not hit.get("data") or hit.get("v", 1) >= PARSER)
    if fresh or not fetch:
        return hit
    try:
        rec = {"at": time.time(), "v": PARSER, "data": screener_page(sym, user=user)}
    except SourceError as e:
        if "slow down" in str(e) or "reach" in str(e) or "403" in str(e):
            if hit:
                return hit
            raise
        rec = {"at": time.time(), "error": str(e)}
    write("fund", sym, rec)
    ROWS.pop(sym, None)
    return rec


def get_px(sym, fetch=True):
    """{"day", "candles"} of a stock; refreshed once a trading day after the close."""
    if DEMO:
        f = get_fund(sym) or {}
        d = f.get("data") or {}
        return {"day": today_key(), "candles": demo.candles(sym, (d.get("top") or {}).get("price"), d.get("kind"))}
    hit = read("px", sym)
    if (hit and hit.get("day") == today_key()) or not fetch:
        return hit
    sid = (UNIVERSE.get(sym) or {}).get("sid")
    if not sid:
        return hit
    rows = dhan_daily(sid)
    rec = {"day": today_key(), "at": time.time(), "candles": [{"t": c["t"], "o": c.get("o"), "h": c["h"], "l": c["l"], "c": c["c"], "v": c["v"]}
                                                              for c in rows]}
    write("px", sym, rec)
    ROWS.pop(sym, None)
    return rec


def today_key():
    """The trading day whose close the prices should include: today after 16:00 IST, else the day before."""
    now = datetime.now(IST)
    d = now.date() if now.hour >= 16 else now.date() - timedelta(days=1)
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d.isoformat()


_nifty = {"day": None, "closes": []}


def nifty_closes():
    if DEMO:
        if not _nifty["closes"]:
            _nifty["closes"] = [c["c"] for c in demo.index_candles()]
        return _nifty["closes"]
    if _nifty["day"] != today_key():
        hit = read("px", "_NIFTY")
        if not hit or hit.get("day") != today_key():
            try:
                rows = dhan_daily(NIFTY_SID, "IDX_I", "INDEX")
                hit = {"day": today_key(), "candles": [{"t": c["t"], "c": c["c"]} for c in rows]}
                write("px", "_NIFTY", hit)
            except DhanError as e:
                STATE["px_error"] = str(e)
        if hit:
            _nifty.update(day=hit.get("day"), closes=[c["c"] for c in hit.get("candles") or []])
    return _nifty["closes"]


# ── Analysis ──────────────────────────────────────────────────────────────────────────────────
ROWS = {}                                             # symbol -> (stamp, row) cache of scored stocks
_rows_lock = threading.Lock()


def analyse(sym, fund, px):
    d = fund["data"]
    m = fundamentals.metrics(d)
    t = technicals.analyse((px or {}).get("candles"), nifty_closes()) if px else None
    if t and m.get("price") is None:
        m["price"] = t["price"]
    if t and m.get("market_cap") and m.get("price") and t.get("price"):
        m["market_cap"] = round(m["market_cap"] * t["price"] / m["price"])   # keep market cap in step with today's price
        if m.get("pe"):
            m["pe"] = round(m["pe"] * t["price"] / m["price"], 1)
            m["earnings_yield"] = round(100 / m["pe"], 2) if m["pe"] > 0 else None
            g5 = m["profit_cagr_5"] if m.get("profit_cagr_5") is not None else m.get("profit_cagr_3")
            m["peg"] = round(m["pe"] / g5, 2) if m["pe"] > 0 and g5 and g5 > 0 else None
        m["price"] = t["price"]
    s = scoring.score(m, t)
    return {"sym": sym, "m": m, "t": t, "s": s, "d": d}


def row(sym):
    """Scored row from stored data (no fetching), cached until the files change."""
    fund = get_fund(sym, fetch=False)
    if not fund or not fund.get("data"):
        return None
    px = get_px(sym, fetch=False)
    stamp = (fund.get("at"), (px or {}).get("day"))
    with _rows_lock:
        hit = ROWS.get(sym)
    if hit and hit[0] == stamp:
        return hit[1]
    try:
        r = analyse(sym, fund, px)
    except Exception as e:                            # noqa: BLE001 - one odd page must not break the screen
        print("Analyse", sym, e, flush=True)
        return None
    with _rows_lock:
        ROWS[sym] = (stamp, r)
    return r


def sector_of(sym, d):
    c = d.get("classes") or {}
    return sectors.classify(c.get("Industry") or d.get("industry"), c.get("Broad Industry"),
                            c.get("Sector") or d.get("sector"), c.get("Broad Sector"),
                            d.get("name") or (UNIVERSE.get(sym) or {}).get("name"))


def compact(r):
    m, t, s, d = r["m"], r["t"] or {}, r["s"], r["d"]
    return {"sym": r["sym"], "name": fundamentals._dedupe(d.get("name") or (UNIVERSE.get(r["sym"]) or {}).get("name") or ""),
            "sector": sector_of(r["sym"], d), "industry": d.get("industry") or d.get("sector"), "fin": m.get("financial"),
            "mcap": m.get("market_cap"), "price": m.get("price"), "pe": m.get("pe"), "peg": m.get("peg"),
            "roce": m.get("roe") if m.get("financial") else m.get("roce"), "roe": m.get("roe"),
            "sales5": m.get("sales_cagr_5"), "profit5": m.get("profit_cagr_5"), "de": m.get("debt_equity"),
            "promoter": m.get("promoter"), "divy": m.get("div_yield"), "fscore": m.get("fscore"),
            "from_high": t.get("from_high_pct"), "from_200": t.get("from_200_pct"),
            "trend_up": bool(t.get("above_200") and t.get("dma200_rising")) if t else None, "rs": t.get("rs_1y"),
            "score": s["score"], "verdict": s["verdict"], "tone": s["tone"],
            "groups": {g["id"]: g["score"] for g in s["groups"]},
            "flags": len(s["flags"]), "serious": sum(1 for f in s["flags"] if f["level"] == "serious"),
            "coffee": m.get("coffee_can"), "cap": r.get("cap") or cap_class(m.get("market_cap"))}


_screen_cache = {"at": 0, "rows": None}


# Size classes, as SEBI / AMFI rank them by market cap: large 1-100, mid 101-250, small 251-500 (the NIFTY
# Smallcap 250 range), micro beyond. Ranks are used once most stocks have been read; before that (and in demo)
# the approximate market caps at those ranks stand in.
CAP_RANKS = (("large", 100), ("mid", 250), ("small", 500))
CAP_CR = (("large", 100000), ("mid", 33000), ("small", 10000))
CAP_NAMES = {"large": "Large cap", "mid": "Mid cap", "small": "Small cap", "micro": "Micro cap"}
_cap_cache = {}


def cap_class(mcap, rank=None):
    if mcap is None:
        return None
    if rank is not None:
        return next((c for c, n in CAP_RANKS if rank <= n), "micro")
    return next((c for c, cr in CAP_CR if mcap >= cr), "micro")


def assign_caps(rows):
    """Puts a size class on every row: by rank when at least 80% of the list has been read, else by market cap."""
    ranked = not DEMO and len(rows) >= 0.8 * max(len(UNIVERSE), 1)
    order = sorted((r for r in rows if r["m"].get("market_cap") is not None), key=lambda r: -r["m"]["market_cap"])
    _cap_cache.clear()
    for i, r in enumerate(order, 1):
        r["cap"] = cap_class(r["m"]["market_cap"], i if ranked else None)
        _cap_cache[r["sym"]] = r["cap"]
    _cap_cache["_by"] = "rank" if ranked else "market cap"


def all_rows():
    if _screen_cache["rows"] is not None and time.time() - _screen_cache["at"] < 30:
        return _screen_cache["rows"]
    rows = [r for r in (row(s) for s in list(UNIVERSE)) if r]
    assign_caps(rows)
    _screen_cache.update(at=time.time(), rows=rows)
    return rows


def screen(sid):
    rows = all_rows()
    if sid == "magic":
        picked = scoring.magic_formula(rows)
    else:
        picked = [r for r in rows if scoring.in_screen(sid, r)]
        picked.sort(key=lambda r: -(r["s"]["score"] or 0))
    return [compact(r) for r in picked]


def stock(sym):
    """Full analysis of one stock, fetching what is missing first."""
    sym = sym.upper().strip()
    if not SYMBOL_RE.match(sym):
        return {"error": "Unknown symbol."}
    if sym not in UNIVERSE and not DEMO:
        hits = search(sym, 1)
        if hits and hits[0]["name"].upper() == sym:
            sym = hits[0]["sym"]
    notes = []
    try:
        fund = get_fund(sym, user=True)
    except SourceError as e:
        fund = None
        notes.append(f"Company results not read yet: {e} Showing the price checks only for now.")
    if (not fund or not fund.get("data")) and sym in UNIVERSE and not (fund or {}).get("error"):
        fund = {"at": None, "data": {"name": (UNIVERSE.get(sym) or {}).get("name") or sym, "partial": True}}
    if not fund or not fund.get("data"):
        err = (fund or {}).get("error") or (notes[0] if notes else f"No data for {sym}.")
        return {"error": err, "sym": sym, "retry": bool(notes)}
    px = None
    try:
        px = get_px(sym)
    except DhanError as e:
        px = get_px(sym, fetch=False)
        notes.append(f"Prices: {e}")
    if not px or not px.get("candles"):
        notes.append("No price history from Dhan for this stock: the trend checks are left out.")
    r = analyse(sym, fund, px)
    m, t, s, d = r["m"], r["t"], r["s"], r["d"]
    if d.get("partial"):
        s["score"] = None                              # a price-only score would look like a real one
    with _rows_lock:
        ROWS[sym] = ((fund.get("at"), (px or {}).get("day")), r)
    _screen_cache["at"] = 0
    keep = {k: v for k, v in m.items() if k != "fscore_tests"}
    return {"sym": sym, "name": fundamentals._dedupe(d.get("name") or (UNIVERSE.get(sym) or {}).get("name") or sym),
            "sector": sector_of(sym, d), "industry": d.get("industry") or d.get("sector"), "basis": d.get("basis"),
            "metrics": keep, "fscore_tests": m.get("fscore_tests"), "tech": t, "score": s,
            "entry": scoring.entry_note(m, t, s["verdict"]), "history": fundamentals.history(d),
            "chart": technicals.chart((px or {}).get("candles")), "pros": d.get("pros") or [], "cons": d.get("cons") or [],
            "cap": None if d.get("partial") else (_cap_cache.get(sym) or cap_class(m.get("market_cap"))),
            "partial": bool(d.get("partial")), "fund_at": fund.get("at"), "px_day": (px or {}).get("day"), "notes": notes, "demo": DEMO,
            "screener": None if DEMO else SCREENER.format(urllib.parse.quote(sym, safe=""), "")}


def search(q, n=12):
    q = q.strip().upper()
    if not q:
        return []
    starts, contains = [], []
    for sym, u in UNIVERSE.items():
        name = u["name"].upper()
        if sym.startswith(q) or name.startswith(q):
            starts.append((sym != q, len(sym), sym))
        elif q in sym or q in name:
            contains.append((len(sym), sym))
    hits = [s for *_, s in sorted(starts)] + [s for _, s in sorted(contains)]
    out = []
    for s in hits[:n]:
        r = row(s)
        out.append({"sym": s, "name": UNIVERSE[s]["name"], "score": r["s"]["score"] if r else None,
                    "verdict": r["s"]["verdict"] if r else None})
    return out


# ── Background crawlers ───────────────────────────────────────────────────────────────────────
def fund_loop():
    """Read every stock's Screener page in turn, oldest first, one every few seconds; repeat weekly."""
    while True:
        try:
            if not UNIVERSE:
                load_universe()
            todo = []
            for sym in UNIVERSE:
                hit = read("fund", sym)
                age = time.time() - hit.get("at", 0) if hit else 1e12
                if hit and hit.get("data") and hit.get("v", 1) < PARSER:
                    age = max(age, FUND_TTL + 1)              # read by an older reader: re-read, after new stocks
                if age > (FUND_TTL if hit and hit.get("data") else 86400 * 3 if hit else 0):
                    todo.append((-age, sym))
            todo.sort()
            STATE["fund_todo"] = len(todo)
            STATE["fund_running"] = bool(todo)
            for i, (_, sym) in enumerate(todo):
                STATE.update(fund_current=sym, fund_todo=len(todo) - i)
                try:
                    get_fund(sym)
                    STATE["fund_error"] = None
                except SourceError as e:
                    STATE["fund_error"] = str(e)
                    time.sleep(max(30, SCR["crawl_until"] - time.time()))
            STATE.update(fund_running=False, fund_current=None, fund_todo=0)
        except Exception as e:                        # noqa: BLE001 - keep crawling whatever happens
            STATE["fund_error"] = f"{type(e).__name__}: {e}"
            print("Fundamentals crawl:", e, flush=True)
        time.sleep(600)


def px_loop():
    """After each close, refresh daily prices of every stock that has fundamentals."""
    while True:
        try:
            day = today_key()
            if STATE["px_day"] != day:
                nifty_closes()
                syms = [s for s in UNIVERSE if (read("fund", s) or {}).get("data")]
                STATE["px_running"] = True
                for i, sym in enumerate(syms):
                    STATE["px_progress"] = [i, len(syms)]
                    try:
                        get_px(sym)
                    except DhanError as e:
                        STATE["px_error"] = str(e)
                        if e.fatal:
                            break
                else:
                    STATE.update(px_day=day, px_error=None)
                STATE["px_running"] = False
        except Exception as e:                        # noqa: BLE001
            STATE.update(px_running=False, px_error=f"{type(e).__name__}: {e}")
            print("Prices:", e, flush=True)
        time.sleep(900)


def universe_loop():
    while True:
        time.sleep(12 * 3600)
        try:
            load_universe()
            STATE["universe_error"] = None
        except Exception as e:                        # noqa: BLE001
            STATE["universe_error"] = str(e)


def status():
    cid, _, src = keys()
    files = list((DATA / "fund").glob("*.json")) if not DEMO else []
    have = len(UNIVERSE) if DEMO else sum(1 for s in UNIVERSE if _path("fund", s).exists())
    return {"demo": DEMO, "cloud": CLOUD, "keys_from": src, "client_id": (cid[:2] + "…" + cid[-2:]) if cid else None,
            "universe": len(UNIVERSE), "fundamentals": have, "files": len(files),
            "scored": len(all_rows()),
            "fund_running": STATE["fund_running"], "fund_current": STATE["fund_current"],
            "fund_todo": STATE.get("fund_todo"), "fund_error": STATE["fund_error"],
            "screener_paused": STATE["screener_pause_until"] > time.time(),
            "px_running": STATE["px_running"], "px_progress": STATE.get("px_progress"), "px_error": STATE["px_error"],
            "px_day": STATE["px_day"], "universe_error": STATE["universe_error"],
            "fund_gap": round(SCR["gap"], 1), "screener_resume": round(max(0, SCR["crawl_until"] - time.time()) / 60),
            "mf": mf.status(), "ipo": ipo.status()}


# ── Plans, holdings, signals and phone alerts ─────────────────────────────────────────────────
# Each phone (browser) has a random device id kept in its own storage; the server keeps that device's plan, ★ list,
# holdings and push subscription in devices.json, so the daily signal check knows whom to tell about which stock.
DEVICE_RE = re.compile(r"^[A-Za-z0-9\-]{8,64}$")
DEV_FILE = DATA / "devices.json"
SIG_FILE = DATA / "signals.json"
_dev_lock = threading.Lock()
PUSH = webpush.Push(str(DATA), load_settings, save_settings, os.environ.get("LT_PUBLIC_URL") or "https://localhost")


def _load_json(path, default):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return default


def _save_json(path, obj):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, separators=(",", ":")))
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


DEVICES = _load_json(DEV_FILE, {})
mf.init(DATA, DEMO)
ipo.init(DATA, DEMO)
SIGS = _load_json(SIG_FILE, {"day": None, "history": []})


def device(did):
    if not DEVICE_RE.match(str(did or "")):
        raise ValueError("bad device")
    with _dev_lock:
        return DEVICES.setdefault(did, {"watch": [], "holdings": [], "plan": None, "prefs": None, "endpoint": None,
                                        "sent": [], "seen": time.time()})


def save_devices():
    with _dev_lock:
        if len(DEVICES) > 2000:                        # forget the longest-unseen phones
            for k, _ in sorted(DEVICES.items(), key=lambda kv: kv[1].get("seen", 0))[:len(DEVICES) - 2000]:
                DEVICES.pop(k, None)
        _save_json(DEV_FILE, DEVICES)


def rows_by_sym():
    return {r["sym"]: r for r in all_rows()}


def make_plan(did, prefs):
    dev = device(did)
    rows = all_rows()
    for r in rows:
        r.setdefault("name", fundamentals._dedupe(r["d"].get("name") or (UNIVERSE.get(r["sym"]) or {}).get("name") or r["sym"]))
    plan = planner.build(rows, prefs, sector_of=lambda r: sector_of(r["sym"], r["d"]))
    plan["made"] = time.time()
    dev.update(prefs=plan["prefs"], plan=plan, seen=time.time())
    save_devices()
    return plan


def holding_advice(h, r, candles, horizon):
    v = signals.holding_view(candles, h["price"], h.get("t"), horizon) or {}
    advice, tone = "Hold. Review each quarter's results.", "good"
    recent = [x for x in SIGS.get("history", []) if x["sym"] == h["sym"] and x["side"] == "exit"][-1:]
    if r and (r["s"]["score"] or 0) < 45:
        advice, tone = "Consider exiting: the business has weakened (score under 45).", "bad"
    elif r and any(f["level"] == "serious" for f in r["s"]["flags"]):
        advice, tone = "Check the red flag: it may be a reason to exit.", "warn"
    if v.get("stop_hit"):
        advice, tone = (f"Exit: it closed below your trailing stop (₹{v['stop']:,.0f}, {v['trail_pct']}% under its "
                        f"highest close since you bought)."), "bad"
    elif recent and recent[0]["kind"] == "breakdown":
        advice, tone = "Consider exiting: it closed well below its 200-day average (trend broken).", "bad"
    elif recent and recent[0]["kind"] == "stretched":
        advice, tone = "Consider booking part of the profit: it is far above its 200-day average.", "warn"
    elif recent and recent[0]["kind"] == "death":
        advice, tone = "Watch closely: the 50-day average crossed below the 200-day. Tighten the stop.", "warn"
    return dict(v, advice=advice, tone=tone)


def me(did):
    dev = device(did)
    dev["seen"] = time.time()
    by = rows_by_sym()
    horizon = (dev.get("prefs") or {}).get("horizon", "3-5")
    holds = []
    for h in dev["holdings"]:
        r = by.get(h["sym"])
        px = get_px(h["sym"], fetch=False) or {}
        holds.append(dict(h, name=(r or {}).get("name") or fundamentals._dedupe(((r or {}).get("d") or {}).get("name") or h["sym"]),
                          score=r["s"]["score"] if r else None, **holding_advice(h, r, px.get("candles"), horizon)))
    mine = my_syms(dev)
    hist = SIGS.get("history", [])
    return {"prefs": dev.get("prefs"), "plan": dev.get("plan"), "watch": dev["watch"], "holdings": holds,
            "alerts": [x for x in hist if x["sym"] in mine][-40:][::-1],
            "market": [x for x in hist if x.get("good") and x["side"] == "buy"][-40:][::-1],
            "signals_day": SIGS.get("day"),
            "push": {"available": PUSH.available() and not DEMO, "key": PUSH.public_key() if PUSH.available() else None,
                     "on": bool(dev.get("endpoint") and any(x["endpoint"] == dev["endpoint"] for x in PUSH.subs))},
            "horizons": {k: v["label"] for k, v in planner.HORIZONS.items()},
            "risks": {k: v["label"] for k, v in planner.RISKS.items()}, "sectors": sectors.SECTORS, "demo": DEMO,
            "funds": mf.me(dev.get("mf") or {}), "ipo": ipo.me(dev.get("ipo") or {})}


def my_syms(dev):
    picks = [x["sym"] for x in ((dev.get("plan") or {}).get("picks") or [])]
    return set(picks) | set(dev.get("watch") or []) | {h["sym"] for h in dev.get("holdings") or []}


def run_signals(notify=True):
    """Once a day after the prices: find today's signals, keep 60 days of them, and tell each phone about its stocks."""
    day = STATE.get("px_day") or today_key()
    if SIGS.get("day") == day:
        return
    by = rows_by_sym()
    wanted = set(by)
    for dev in list(DEVICES.values()):
        wanted |= my_syms(dev)
    today, back = [], 0
    if DEMO:                                           # demo: fill the last month so the page has something to show
        SIGS["history"], back = [], 30
    for sym in sorted(wanted):
        px = get_px(sym, fetch=False) or {}
        r = by.get(sym)
        cs = px.get("candles") or []
        found = []
        for k in range(back, -1, -1):
            part = cs[:len(cs) - k] if k else cs
            for sg in signals.detect(part):
                sg["day"] = datetime.fromtimestamp(part[-1]["t"], IST).date().isoformat() if k else day
                found.append(sg)
        for sg in found:
            good = bool(r and (r["s"]["score"] or 0) >= 60 and not any(f["level"] == "serious" for f in r["s"]["flags"]))
            name = fundamentals._dedupe((r["d"].get("name") if r else None) or (UNIVERSE.get(sym) or {}).get("name") or sym)
            today.append(dict(sg, sym=sym, name=name, good=good, score=r["s"]["score"] if r else None,
                              verdict=r["s"]["verdict"] if r else None))
    today.sort(key=lambda x: (x["day"], x["sym"]))
    SIGS["history"] = [x for x in SIGS.get("history", []) if x["day"] >= (datetime.now(IST) - timedelta(days=60)).date().isoformat()
                       and x["day"] != day] + today
    today = [x for x in today if x["day"] == day]
    SIGS["day"] = day
    _save_json(SIG_FILE, SIGS)
    if notify and not DEMO:
        notify_devices(today, by)


def notify_devices(today, by):
    for did, dev in list(DEVICES.items()):
        ep = dev.get("endpoint")
        if not ep:
            continue
        mine, held = my_syms(dev), {h["sym"]: h for h in dev.get("holdings") or []}
        horizon = (dev.get("prefs") or {}).get("horizon", "3-5")
        lines = []
        for x in today:
            if x["sym"] in mine and (x["side"] == "exit" and (x["sym"] in held or x["kind"] != "stretched") or x["side"] == "buy"):
                verb = "Buy signal" if x["side"] == "buy" else ("Exit signal" if x["sym"] in held else "Caution")
                lines.append((f"{x['sym']}-{x['kind']}-{x['day']}", f"{verb} · {x['sym']}: {x['title']}", f"{x['name']} {x['text']}."))
        for sym, h in held.items():
            px = get_px(sym, fetch=False) or {}
            v = signals.holding_view(px.get("candles"), h["price"], h.get("t"), horizon) or {}
            if v.get("stop_hit_today"):
                lines.append((f"{sym}-trail-{SIGS['day']}", f"Exit signal · {sym}: trailing stop hit",
                              f"Closed at ₹{v['last']:,.0f}, more than {v['trail_pct']}% below its highest close since you bought "
                              f"(₹{v['peak']:,.0f})."))
            r = by.get(sym)
            if r and ((r["s"]["score"] or 0) < 45 or any(f["level"] == "serious" for f in r["s"]["flags"])):
                lines.append((f"{sym}-weak-{r['s']['score']}", f"Check {sym}: the business has weakened",
                              "Its score fell under 45 or a serious red flag appeared. Open the app to see why."))
        if (dev.get("prefs") or {}).get("alerts_market"):
            top = sorted((x for x in today if x["side"] == "buy" and x["good"] and x["sym"] not in mine and (x["score"] or 0) >= 70),
                         key=lambda x: -(x["score"] or 0))[:3]
            for x in top:
                lines.append((f"{x['sym']}-{x['kind']}-{x['day']}", f"Top stock · {x['sym']}: {x['title']}",
                              f"{x['name']} (score {x['score']}) {x['text']}."))
        sent = set(dev.get("sent") or [])
        new = [x for x in lines if x[0] not in sent]
        if not new:
            continue
        if len(new) == 1:
            PUSH.send(new[0][1], new[0][2], tag=new[0][0], url="/#interact", only=[ep])
        else:
            PUSH.send(f"{len(new)} alerts for your stocks", "\n".join(t for _, t, _ in new[:5]) +
                      ("\n…" if len(new) > 5 else ""), tag=f"daily-{SIGS['day']}", url="/#interact", only=[ep])
        dev["sent"] = (list(sent) + [k for k, _, _ in new])[-300:]
    save_devices()


def notify_funds(new):
    """Fund alerts (lagging fund, market dip, rebalance) to each phone with a fund plan or fund holdings."""
    for did, dev in list(DEVICES.items()):
        ep, mfd = dev.get("endpoint"), dev.get("mf") or {}
        if not ep or not (mfd.get("plan") or mfd.get("holdings")):
            continue
        sent = set(dev.get("sent") or [])
        lines = [x for x in mf.alert_lines(mfd, new) if x[0] not in sent]
        if not lines:
            continue
        if len(lines) == 1:
            PUSH.send(lines[0][1], lines[0][2], tag=lines[0][0], url="/#funds", only=[ep])
        else:
            PUSH.send(f"{len(lines)} alerts for your funds", "\n".join(t for _, t, _ in lines[:5]), tag="mf-daily",
                      url="/#funds", only=[ep])
        dev["sent"] = (list(sent) + [k for k, _, _ in lines])[-300:]
    save_devices()


mf.on_events = notify_funds


def notify_ipos():
    """IPO alerts: new IPOs opening and last-day verdicts (phones that asked), and each phone's allotments."""
    for did, dev in list(DEVICES.items()):
        ep, d = dev.get("endpoint"), dev.get("ipo") or {}
        if not ep or not (d.get("alerts") or d.get("allotted")):
            continue
        sent = set(dev.get("sent") or [])
        lines = [x for x in ipo.alert_lines(d) if x[0] not in sent]
        if not lines:
            continue
        if len(lines) == 1:
            PUSH.send(lines[0][1], lines[0][2], tag=lines[0][0], url="/#ipo", only=[ep])
        else:
            PUSH.send(f"{len(lines)} IPO alerts", "\n".join(t for _, t, _ in lines[:5]), tag="ipo-daily", url="/#ipo", only=[ep])
        dev["sent"] = (list(sent) + [k for k, _, _ in lines])[-300:]
    save_devices()


ipo.on_check = notify_ipos
ipo.px_fn = lambda sym, fetch=False: (get_px(sym, fetch=fetch) or {}).get("candles")
ipo.score_fn = lambda sym: row(sym)


def ticker_for(name):
    """The NSE symbol of a company, by its name in Dhan's list (for IPOs pasted without their symbol)."""
    key = ipo.norm_name(name)
    return next((s for s, u in UNIVERSE.items() if ipo.norm_name(u["name"]) == key), None) if key else None


ipo.ticker_fn = ticker_for


def signals_loop():
    """Runs the day's signal check once the day's prices are in (live), or at once on the stored prices."""
    while True:
        try:
            if (DEMO or STATE.get("px_day") == today_key()) and SIGS.get("day") != (STATE.get("px_day") or today_key()):
                run_signals()
        except Exception as e:                        # noqa: BLE001
            print("Signals:", e, flush=True)
        time.sleep(300 if not DEMO else 3600)


def post_me(path, body):
    """The POST endpoints of the Interact tab. -> (code, answer)."""
    did = str(body.get("device") or "")
    try:
        dev = device(did)
    except ValueError:
        return 400, {"error": "This browser has no device id; reload the page."}
    if path == "/api/plan":
        return 200, make_plan(did, body)
    if path == "/api/mfplan":
        p = mf.plan(body)
        dev.setdefault("mf", {}).update(plan=p, prefs=p["prefs"])
        dev["seen"] = time.time()
        save_devices()
        return 200, p
    if path.startswith("/api/ipo/"):
        d = dev.setdefault("ipo", {})
        sym = str(body.get("symbol") or "").upper()
        if path == "/api/ipo/check":
            return 200, ipo.check(body)
        if path == "/api/ipo/paste":
            text = str(body.get("text") or "")[:300000]
            if sym:
                r = ipo.paste_into(sym, text)
                return (400 if r.get("error") else 200), r
            rows = ipo.parse_paste(text)
            if not rows:
                return 400, {"error": "Couldn't find any IPOs in that. Copy NSE's Current Issues or Upcoming Issues table: "
                                      "each row needs the company name and the issue start and end dates."}
            return 200, ipo.merge_pasted(rows)
        if path == "/api/ipo/alerts":
            d["alerts"] = bool(body.get("on"))
        elif path == "/api/ipo/inputs":
            if sym not in ipo.KNOWN:
                return 400, {"error": "Unknown IPO."}
            ins = d.setdefault("inputs", {})
            vals = ipo.clean_inputs(body.get("inputs") or {})
            if vals:
                ins[sym] = vals
            else:
                ins.pop(sym, None)
            if len(ins) > 100:
                for k in list(ins)[:len(ins) - 100]:
                    ins.pop(k)
        elif path == "/api/ipo/allot":
            al = [a for a in d.get("allotted") or [] if a["symbol"] != sym]
            if not body.get("remove"):
                if sym not in ipo.KNOWN:
                    return 400, {"error": "Unknown IPO."}
                try:
                    price, qty = float(body.get("price") or ipo.KNOWN[sym]["price_hi"]), int(float(body.get("qty") or 0))
                    assert 0 < price < 1e7 and 0 <= qty < 1e8
                except (TypeError, ValueError, AssertionError):
                    return 400, {"error": "Enter the price you got the shares at."}
                al.append({"symbol": sym, "price": round(price, 2), "qty": qty})
            d["allotted"] = al[-40:]
        else:
            return 404, {"error": "not found"}
        dev["seen"] = time.time()
        save_devices()
        return 200, {"ok": True}
    if path == "/api/me/fund":
        mfd = dev.setdefault("mf", {})
        code = str(body.get("code") or "")
        hs = [h for h in mfd.get("holdings") or [] if h["code"] != code]
        if not body.get("remove"):
            h, err = mf.clean_holding(body)
            if err:
                return 400, {"error": err}
            hs.append(h)
        mfd["holdings"] = hs[-60:]
        dev["seen"] = time.time()
        save_devices()
        return 200, {"ok": True}
    if path == "/api/me/watch":
        dev["watch"] = [w for w in (body.get("watch") or []) if isinstance(w, str) and SYMBOL_RE.match(w)][:200]
    elif path == "/api/me/prefs":
        p = dict(dev.get("prefs") or planner.clean({}))
        p["alerts_market"] = bool(body.get("alerts_market"))
        dev["prefs"] = p
    elif path == "/api/me/holding":
        sym = str(body.get("sym") or "").upper()
        if not SYMBOL_RE.match(sym):
            return 400, {"error": "Unknown symbol."}
        dev["holdings"] = [h for h in dev["holdings"] if h["sym"] != sym]
        if not body.get("remove"):
            try:
                price, qty = float(body.get("price")), int(float(body.get("qty") or 0))
                assert price > 0 and 0 <= qty < 10 ** 9
            except (TypeError, ValueError, AssertionError):
                return 400, {"error": "Enter the price you paid."}
            dev["holdings"].append({"sym": sym, "price": round(price, 2), "qty": qty, "t": int(time.time()) - 86400,
                                    "date": datetime.now(IST).strftime("%d %b %Y")})
            dev["holdings"] = dev["holdings"][-60:]
    elif path == "/api/push/subscribe":
        if DEMO:
            return 400, {"error": "Alerts work with live data only (this is the demo)."}
        err = PUSH.subscribe(body.get("subscription"), body.get("name") or "")
        if err:
            return 400, {"error": err}
        dev["endpoint"] = body["subscription"]["endpoint"]
        save_devices()
        PUSH.send("Long Term Picks alerts are on", "You'll get a notification when a stock in your plan, watchlist or "
                  "holdings gives a buy or exit signal, or one of your funds needs attention (checked each evening).",
                  tag="welcome",
                  only=[dev["endpoint"]])
    elif path == "/api/push/unsubscribe":
        if dev.get("endpoint"):
            PUSH.unsubscribe(dev["endpoint"])
        dev["endpoint"] = None
    elif path == "/api/push/test":
        if not dev.get("endpoint"):
            return 400, {"error": "Alerts aren't on for this phone yet."}
        PUSH.send("VBL · Bounced off support (test)", "This is how an alert looks. Real ones come after the close.",
                  tag="test", only=[dev["endpoint"]])
    else:
        return 404, {"error": "not found"}
    dev["seen"] = time.time()
    save_devices()
    return 200, {"ok": True}


# ── Web server ────────────────────────────────────────────────────────────────────────────────
STATIC = {"/manifest.webmanifest": ("manifest.webmanifest", "application/manifest+json"),
          "/icon.svg": ("icon.svg", "image/svg+xml"), "/icon.png": ("icon.png", "image/png"),
          "/sw.js": ("sw.js", "text/javascript")}


class Handler(BaseHTTPRequestHandler):
    server_version = "LongTermPicks"

    def log_message(self, fmt, *args):
        pass

    def send(self, code, body, ctype="application/json", headers=()):
        data = body if isinstance(body, bytes) else json.dumps(body, default=str).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        for k, v in headers:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def allowed(self):
        """No sign-in. On the droplet Caddy forwards everyone (the app listens on 127.0.0.1 only); on a PC only
        this PC is served."""
        return CLOUD or self.client_address[0] in ("127.0.0.1", "::1")

    def do_GET(self):
        url = urlparse(self.path)
        q = parse_qs(url.query)
        if url.path == "/healthz":
            return self.send(200, b"ok", "text/plain")
        if url.path in STATIC:
            f, ctype = STATIC[url.path]
            p = HERE / "static" / f
            return self.send(200, p.read_bytes(), ctype) if p.exists() else self.send(404, {"error": "not found"})
        if not self.allowed():
            return self.send(403, {"error": "Only this computer can open Long Term Picks."})
        try:
            if url.path in ("/", "/index.html"):
                self.send(200, (HERE / "static" / "index.html").read_bytes(), "text/html; charset=utf-8")
            elif url.path == "/api/screens":
                self.send(200, {"screens": scoring.SCREENS, "groups": scoring.GROUPS, "sectors": sectors.SECTORS})
            elif url.path == "/api/screen":
                sid = (q.get("id") or ["all"])[0]
                rows = screen(sid if any(s["id"] == sid for s in scoring.SCREENS) else "all")
                self.send(200, {"rows": rows, "status": status(), "caps_by": _cap_cache.get("_by", "market cap")})
            elif url.path == "/api/search":
                qq = (q.get("q") or [""])[0]
                self.send(200, {"hits": search(qq), "funds": mf.search(qq, 6)})
            elif url.path == "/api/funds":
                sid = (q.get("id") or ["best"])[0]
                self.send(200, {"rows": mf.screen(sid), "screens": mf.funds.SCREENS, "groups": mf.groups(),
                                "market": mf.market(), "status": mf.status(), "demo": DEMO})
            elif url.path in ("/api/ipos", "/api/ipo"):
                did = (q.get("device") or [""])[0]
                ins = ((DEVICES.get(did) or {}).get("ipo") or {}).get("inputs") if DEVICE_RE.match(did) else None
                if url.path == "/api/ipos":
                    self.send(200, {"rows": ipo.board(ins), "status": ipo.status(), "demo": DEMO})
                else:
                    self.send(200, ipo.detail((q.get("symbol") or [""])[0], ins))
            elif url.path == "/api/fund":
                self.send(200, mf.fund((q.get("code") or [""])[0]))
            elif url.path == "/api/stock":
                self.send(200, stock((q.get("symbol") or [""])[0]))
            elif url.path == "/api/me":
                try:
                    self.send(200, me((q.get("device") or [""])[0]))
                except ValueError:
                    self.send(400, {"error": "This browser has no device id; reload the page."})
            elif url.path == "/api/status":
                self.send(200, status())
            else:
                self.send(404, {"error": "not found"})
        except Exception as e:                        # noqa: BLE001 - answer, don't hang the page
            print("GET", url.path, e, flush=True)
            self.send(500, {"error": f"{type(e).__name__}: {e}"})

    def do_POST(self):
        path = urlparse(self.path).path
        if not self.headers.get("Content-Type", "").startswith("application/json"):
            return self.send(400, {"error": "Bad request"})
        if not self.allowed():
            return self.send(403, {"error": "Only this computer can open Long Term Picks."})
        try:
            body = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length", 0)), 10000)) or b"{}")
            assert isinstance(body, dict)
        except (ValueError, AssertionError):
            return self.send(400, {"error": "Bad request"})
        if path.startswith(("/api/plan", "/api/mfplan", "/api/me/", "/api/push/", "/api/ipo/")):
            code, ans = post_me(path, body)
            return self.send(code, ans)
        if path == "/api/settings":
            if CLOUD:
                return self.send(403, {"error": "On the server the app uses Meridian's Dhan keys."})
            cid, tok = str(body.get("client_id") or "").strip(), str(body.get("access_token") or "").strip()
            if not cid or not tok:
                return self.send(400, {"error": "Enter both the client id and the access token."})
            save_settings(client_id=cid, access_token=tok)
            return self.send(200, {"ok": True, "note": "Saved. Restart the app to switch from demo to live data."})
        self.send(404, {"error": "not found"})


def main():
    try:
        load_universe()
    except Exception as e:                            # noqa: BLE001 - retried by the crawler
        STATE["universe_error"] = str(e)
        print("Stock list:", e, flush=True)
    if not DEMO:
        for fn in (fund_loop, px_loop, universe_loop, mf.loop, ipo.loop):
            threading.Thread(target=fn, daemon=True).start()
    if not DEMO and mf.INFO:
        threading.Thread(target=mf.rescore, daemon=True).start()   # score stored fund data at once
    if PUSH.available():
        PUSH.public_key()                              # make the server's push key now
    threading.Thread(target=signals_loop, daemon=True).start()
    srv = ThreadingHTTPServer((HOST, PORT), Handler)
    srv.daemon_threads = True
    print(f"Long Term Picks on http://{HOST}:{PORT} ({'demo data' if DEMO else 'live data'})", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
