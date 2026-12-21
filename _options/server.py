"""Index Options Lab: NIFTY (weekly) and BANK NIFTY (monthly) options, as an app of its own.

    python3 server.py                 http://localhost:3070 (demo data until it has Dhan keys)
    python3 server.py --demo          always demo data

It shows where option sellers sit (walls, max pain, OI change, money flow), the price of volatility
(IV vs realised), Black-Scholes maths, intraday small-stop plans and hedged sells, and backtests those plans
on Dhan's expired-options candles. Maths: optionlab.py; backtest: optionbacktest.py; page: static/index.html.

Dhan keys. In order:
  1. keys saved in this app (Settings in the page; stored in OPT_DATA_DIR/settings.json), else
  2. Meridian's saved keys (OPT_SHARED_SETTINGS, default /var/lib/orderblock-scanner/settings.json or
     ~/.orderblock-scanner/settings.json), read-only and re-read when the file changes, so the token Meridian
     renews every day carries over by itself. No keys: demo data.

Environment:
  OPT_HOST / OPT_PORT       where to listen (127.0.0.1:3070)
  OPT_DATA_DIR              settings, saved backtests, downloaded history (~/.index-options)
  OPT_CLOUD=1               behind Caddy on the droplet: open to anyone with the address (no sign-in, by the
                            owner's choice); Dhan keys can't be changed from the web there (Meridian's are used)
  OPT_DEMO=1                demo data even with keys
  OPT_PUBLIC_URL            the app's https address (identifies this server to the phone push services)
  OPT_ORDERFLOW=0           don't open the live feed for the Order flow tab (one Dhan feed connection, 9:00-15:35)
  OPT_CLAUDE_URL            Claude API address (tests); ANTHROPIC_API_KEY: Claude key if none is saved in the app
Only Python's standard library is used, plus python3-cryptography for phone notifications and anthropic for reading
strategy PDFs (both optional).

Trade alerts: in market hours the server snapshots both chains just after each 5-minute candle closes and runs the
backtest's own rules on today's bars (livewatch.py). Each entry and exit goes to the phones that turned
notifications on in the home-screen app.
"""
import base64
import json
import math
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import btst
import daysetup
import optionsell
import flowsweep
import ema5
import custom
import pdfread
import btconfig
import events
import exitread
import gex
import livewatch
import optionbacktest
import optionlab
import orderflow
import paper
import stocks
import stream
import videotest
import webpush

HERE = Path(__file__).resolve().parent
IST = timezone(timedelta(hours=5, minutes=30))
API = "https://api.dhan.co/v2"
SCRIP_MASTER = "https://images.dhan.co/api-data/api-scrip-master.csv"

HOST = os.environ.get("OPT_HOST", "127.0.0.1")
PORT = int(os.environ.get("OPT_PORT", "3070"))
DATA = Path(os.environ.get("OPT_DATA_DIR") or Path.home() / ".index-options")
CLOUD = os.environ.get("OPT_CLOUD") == "1"
FORCE_DEMO = os.environ.get("OPT_DEMO", "").lower() in ("1", "true", "yes") or "--demo" in sys.argv
SHARED = [Path(p) for p in (os.environ.get("OPT_SHARED_SETTINGS") or "").split(os.pathsep) if p] or \
    [Path("/var/lib/orderblock-scanner/settings.json"), Path.home() / ".orderblock-scanner" / "settings.json"]

# The two indices. cycle: Dhan's expiryFlag for expired options (NIFTY weekly, BANK NIFTY monthly since Nov 2024).
INDICES = {
    "NIFTY": {"sid": "13", "step": 50, "cycle": "WEEK", "lot": 75, "demo_spot": 26150.0, "demo_iv": (10, 15)},
    "BANKNIFTY": {"sid": "25", "step": 100, "cycle": "MONTH", "lot": 35, "demo_spot": 59000.0, "demo_iv": (12, 17)},
}


# ── Settings and Dhan keys ────────────────────────────────────────────────────────────────────
DATA.mkdir(parents=True, exist_ok=True)
SETTINGS_FILE = DATA / "settings.json"
SET_LOCK = threading.Lock()


def load_settings():
    try:
        return json.loads(SETTINGS_FILE.read_text())
    except (OSError, ValueError):
        return {}


def save_settings(**changes):
    with SET_LOCK:
        s = load_settings()
        s.update(changes)
        s = {k: v for k, v in s.items() if v is not None}
        tmp = SETTINGS_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(s, indent=1))
        os.chmod(tmp, 0o600)
        os.replace(tmp, SETTINGS_FILE)
        return s


SETTINGS = load_settings()

_shared = {"path": None, "mtime": None, "keys": (None, None)}


def keys():
    """(client id, access token, where from). Own keys first, then Meridian's."""
    own = load_settings()
    if own.get("client_id") and own.get("access_token"):
        return own["client_id"], own["access_token"], "this app"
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


def demo():
    return FORCE_DEMO or not keys()[1]


# ── Dhan ──────────────────────────────────────────────────────────────────────────────────────
class DhanError(Exception):
    def __init__(self, message, fatal=True):
        super().__init__(message)
        self.fatal = fatal


def dhan_post(path, body, retries=3):
    cid, tok, _ = keys()
    if not tok:
        raise DhanError("No Dhan keys.")
    req = urllib.request.Request(API + path, data=json.dumps(body).encode(), method="POST",
                                 headers={"access-token": tok, "client-id": str(cid),
                                          "Content-Type": "application/json", "Accept": "application/json"})
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(req, timeout=25) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            text = e.read().decode(errors="replace")
            if e.code == 429 or "DH-904" in text:
                time.sleep(2 * (attempt + 1))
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


_chain_lock, _last_chain = threading.Lock(), [0.0]


def chain_call(path, body):
    """Option chain endpoints allow one request every 3 seconds, across both indices."""
    with _chain_lock:
        wait = 3.1 - (time.time() - _last_chain[0])
        if wait > 0:
            time.sleep(wait)
        try:
            return dhan_post(path, body, retries=2)
        finally:
            _last_chain[0] = time.time()


_cache = {}
_cache_lock = threading.Lock()


def cached(key, ttl, fn):
    with _cache_lock:
        hit = _cache.get(key)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    val = fn()
    with _cache_lock:
        _cache[key] = (time.time(), val)
    return val


def expiries(name):
    """Expiries still to come for the index (live from Dhan; worked out by the calendar in demo)."""
    spec, now = INDICES[name], datetime.now(IST)
    today = now.date()
    if demo():
        out, d = [], today
        while len(out) < (4 if spec["cycle"] == "WEEK" else 3):
            e = optionlab.calendar_expiry(d, spec["cycle"])
            if not (e == today and now.hour * 60 + now.minute > 930):
                out.append(e.isoformat())
            d = e + timedelta(days=1)
        return out

    def fetch():
        d = chain_call("/optionchain/expirylist", {"UnderlyingScrip": int(spec["sid"]), "UnderlyingSeg": "IDX_I"})
        return [str(x)[:10] for x in ((d or {}).get("data") or [])]
    exps = cached(("exp", name, today), 1800, fetch)
    over = now.hour * 60 + now.minute > 930
    return [e for e in exps if e > today.isoformat() or (e == today.isoformat() and not over)][:6]


LOTS = {}
OPT_IDS = {}                                                  # (index, expiry, strike, "CE"/"PE") -> Dhan security id
STK_IDS = {}                                                  # (stock, expiry, strike, "CE"/"PE") -> Dhan security id
EQ_IDS = {}                                                   # stock symbol -> Dhan NSE equity security id
FUT_IDS = {}                                                  # index -> (near-month future security id, expiry)


def lot(name):
    return LOTS.get(name) or INDICES[name]["lot"]


def load_lots():
    """Lot sizes of the nearest NIFTY / BANK NIFTY options, from Dhan's instrument list (once a day)."""
    import csv
    import io
    cache = DATA / "scrip-master.csv"
    if not cache.exists() or time.time() - cache.stat().st_mtime > 20 * 3600:
        with urllib.request.urlopen(SCRIP_MASTER, timeout=90) as r:
            tmp = cache.with_suffix(".tmp")
            tmp.write_bytes(r.read())
            os.replace(tmp, cache)
    today, best, ids, stk, eq, fut = date.today().isoformat(), {}, {}, {}, {}, {}
    until = (date.today() + timedelta(days=75)).isoformat()
    with open(cache, newline="", encoding="utf-8", errors="replace") as f:
        for row in csv.DictReader(f):
            if row.get("SEM_EXM_EXCH_ID") != "NSE":
                continue
            inst = row.get("SEM_INSTRUMENT_NAME")
            if inst == "OPTSTK":                                 # stock options (for the stock setup's option leg)
                sym, exp, kind = (row.get("SEM_TRADING_SYMBOL") or "").split("-")[0], (row.get("SEM_EXPIRY_DATE") or "")[:10], row.get("SEM_OPTION_TYPE")
                if today <= exp <= until and kind in ("CE", "PE"):
                    try:
                        stk[(sym, exp, float(row.get("SEM_STRIKE_PRICE") or 0), kind)] = str(row["SEM_SMST_SECURITY_ID"])
                    except (ValueError, KeyError):
                        pass
                continue
            if row.get("SEM_SEGMENT") == "E" and row.get("SEM_SERIES") == "EQ":
                eq[(row.get("SEM_TRADING_SYMBOL") or "").strip()] = str(row.get("SEM_SMST_SECURITY_ID"))
                continue
            if inst == "FUTIDX":                                 # near-month index futures (for order flow)
                name = (row.get("SEM_TRADING_SYMBOL") or "").split("-")[0]
                exp = (row.get("SEM_EXPIRY_DATE") or "")[:10]
                if name in INDICES and exp >= today and (name not in fut or exp < fut[name][1]):
                    fut[name] = (str(row.get("SEM_SMST_SECURITY_ID")), exp)
                continue
            if inst != "OPTIDX":
                continue
            name = (row.get("SEM_TRADING_SYMBOL") or "").split("-")[0]
            exp = (row.get("SEM_EXPIRY_DATE") or "")[:10]
            if name not in INDICES or exp < today:
                continue
            if name not in best or exp < best[name][0]:
                try:
                    best[name] = (exp, int(float(row.get("SEM_LOT_UNITS") or 0)))
                except ValueError:
                    pass
            kind = row.get("SEM_OPTION_TYPE")
            if exp <= until and kind in ("CE", "PE"):          # security ids for live option prices
                try:
                    ids[(name, exp, float(row.get("SEM_STRIKE_PRICE") or 0), kind)] = str(row["SEM_SMST_SECURITY_ID"])
                except (ValueError, KeyError):
                    pass
    LOTS.update({n: l for n, (_, l) in best.items() if l})
    OPT_IDS.update(ids)
    STK_IDS.update(stk)
    EQ_IDS.update({k: v for k, v in eq.items() if k and v})
    FUT_IDS.update(fut)


def lots_loop():
    while True:
        try:
            load_lots()
        except Exception as e:                                # noqa: BLE001 - the defaults stay
            print("Lot sizes:", e, flush=True)
        time.sleep(6 * 3600)


def daily_closes(name):
    spec = INDICES[name]
    if demo():
        return optionlab.demo_closes(spec["demo_spot"], vol=sum(spec["demo_iv"]) / 2 - 2)

    def fetch():
        now = datetime.now(IST)
        d = dhan_post("/charts/historical", {"securityId": spec["sid"], "exchangeSegment": "IDX_I", "instrument": "INDEX",
                                            "expiryCode": 0, "oi": False,
                                            "fromDate": (now - timedelta(days=60)).strftime("%Y-%m-%d"),
                                            "toDate": (now + timedelta(days=1)).strftime("%Y-%m-%d")})
        return [float(c) for c in (d or {}).get("close") or [] if c]
    try:
        return cached(("closes", name, date.today()), 6 * 3600, fetch)
    except DhanError:
        return []


# ── The lab ───────────────────────────────────────────────────────────────────────────────────
_lab_lock = threading.Lock()


def lab(name, expiry=None):
    spec = INDICES[name]
    try:
        exps = expiries(name)
    except DhanError as e:
        return {"error": str(e), "expiries": [], "index": name}
    if not exps:
        return {"error": "No expiries found for this index.", "expiries": [], "index": name}
    expiry = expiry if expiry in exps else exps[0]
    now = datetime.now(IST)
    key = ("lab", name, expiry)
    with _lab_lock:
        hit = _cache.get(key)
        if hit and time.time() - hit[0] < 60:
            return hit[1]
        try:
            if demo():
                wobble = 1 + 0.002 * math.sin(time.time() / 900)
                spot = round(spec["demo_spot"] * wobble, 2)
                chain = optionlab.demo_chain(spot, expiry, now, step=spec["step"], lot=lot(name))
            else:
                d = chain_call("/optionchain", {"UnderlyingScrip": int(spec["sid"]), "UnderlyingSeg": "IDX_I", "Expiry": expiry})
                chain = (d or {}).get("data") or None
                if not chain or not chain.get("oc"):
                    raise ValueError("Dhan sent no option chain for this expiry.")
                spot = float(chain.get("last_price") or 0)
                for k, row in chain["oc"].items():            # the chain may carry each option's id too
                    for side in ("ce", "pe"):
                        sid = ((row or {}).get(side) or {}).get("security_id")
                        if sid:
                            try:
                                OPT_IDS[(name, expiry, float(k), side.upper())] = str(sid)
                            except ValueError:
                                pass
            days = max(optionlab.years_to_expiry(expiry, now) * 365, 0.05)
            g = gex.analyse(chain, spot, days=days)
            g = {k: g[k] for k in ("net_gex", "flip", "regime", "note", "call_wall", "put_wall")} if g else None
            out = optionlab.analyse(chain, spot, expiry, now, lot=lot(name), closes=daily_closes(name), gex_view=g,
                                    name=name, step=spec["step"])
            if not out:
                raise ValueError("The option chain was empty.")
            out.update(events={"today": events.on(now.date()), "upcoming": events.upcoming(now.date()),
                               "paused": [[btst.hhmm(a + 5), btst.hhmm(b + 5)] for a, b in events.entry_block(now.date())],   # candle closes
                               "overnight": events.overnight_risk(now.date())})
            out.update(expiries=exps, demo=demo(), index=name, cycle=spec["cycle"], at=now.strftime("%d %b %H:%M:%S"),
                       lot_known=name in LOTS)
        except Exception as e:                                # noqa: BLE001 - show the last good result
            print(f"Lab {name} {expiry}:", e, flush=True)
            if hit:
                return dict(hit[1], stale=f"Couldn't refresh: {e}")
            return {"error": f"Couldn't load the option chain: {e}", "expiries": exps, "index": name}
        _cache[key] = (time.time(), out)
        return out


# ── Live option prices ────────────────────────────────────────────────────────────────────────
_feed_lock, _last_feed, _quote_cache = threading.Lock(), [0.0], {}


def parse_leg(leg):
    """'59000CE' -> (59000.0, 'CE')."""
    leg = str(leg).strip().upper()
    if len(leg) < 3 or leg[-2:] not in ("CE", "PE"):
        raise ValueError(leg)
    return float(leg[:-2]), leg[-2:]


def chain_prices(name, expiry):
    """Prices from the last option chain read (at most a minute old), as a fallback."""
    hit = _cache.get(("lab", name, expiry))
    out = {}
    for r in ((hit[1] if hit else None) or {}).get("strikes") or []:
        for kind in ("ce", "pe"):
            if r[kind].get("ltp"):
                out[(float(r["k"]), kind.upper())] = r[kind]["ltp"]
    return out, (hit[0] if hit else None)


def quotes(name, expiry, legs):
    """Last traded price of each leg: Dhan's market feed (1 request a second for all of them), cached 2 seconds;
    the option chain's price when an option's id isn't known."""
    want = {}
    for leg in legs[:40]:
        try:
            want[leg] = parse_leg(leg)
        except ValueError:
            continue
    fallback, chain_at = chain_prices(name, expiry)
    out = {}
    if demo():                                                # demo: the chain price, gently moving
        for leg, (k, kind) in want.items():
            px = fallback.get((k, kind))
            if px:
                out[leg] = {"ltp": round(max(0.05, px * (1 + 0.012 * math.sin(time.time() / 6 + k / 97))), 2), "src": "demo"}
        return out
    ids = {leg: OPT_IDS.get((name, expiry, k, kind)) for leg, (k, kind) in want.items()}
    need = sorted({i for i in ids.values() if i})
    got = {}
    if need:
        key = tuple(need)
        hit = _quote_cache.get(key)
        if hit and time.time() - hit[0] < 2:
            got = hit[1]
        else:
            with _feed_lock:
                wait = 1.05 - (time.time() - _last_feed[0])
                if wait > 0:
                    time.sleep(wait)
                try:
                    d = dhan_post("/marketfeed/ltp", {"NSE_FNO": [int(i) for i in need]}, retries=2)
                    got = {str(sid): q.get("last_price") for sid, q in (((d or {}).get("data") or {}).get("NSE_FNO") or {}).items()
                           if isinstance(q, dict)}
                    _quote_cache[key] = (time.time(), got)
                except DhanError as e:
                    print("Quotes:", e, flush=True)
                finally:
                    _last_feed[0] = time.time()
    for leg, (k, kind) in want.items():
        px = got.get(ids[leg]) if ids[leg] else None
        if px:
            out[leg] = {"ltp": float(px), "src": "live"}
        elif fallback.get((k, kind)):
            out[leg] = {"ltp": fallback[(k, kind)], "src": "chain",
                        "age": round(time.time() - chain_at) if chain_at else None}
    return out


# ── Backtests (one at a time) ─────────────────────────────────────────────────────────────────
BT = {n: {"running": False, "step": "", "done": 0, "total": 0, "error": None, "report": None, "failed": 0}
      for n in INDICES}
_bt_lock = threading.Lock()


def bt_file(name):
    return DATA / f"backtest-{name}.json"


def backtest_job(name, sessions):
    st, spec = BT[name], INDICES[name]

    def prog(i, n, step):
        st.update(done=i, total=n, step=step)
    try:
        if demo():
            st.update(step="Making demo history")
            days = optionbacktest.demo_days(sessions, spot=spec["demo_spot"], step=spec["step"], cycle=spec["cycle"],
                                            iv_range=spec["demo_iv"])
            failed = []
        else:
            failed = []

            def post(body):
                time.sleep(0.25)                              # Dhan data APIs: a few requests a second
                return dhan_post("/charts/rollingoption", body)
            rows = optionbacktest.fetch(post, spec["sid"], sessions, datetime.now(IST).date(), DATA / "history" / name,
                                        prog, cycle=spec["cycle"], failed=failed)
            days = optionbacktest.assemble(rows)
            if not days:
                raise ValueError("Dhan returned no expired-options candles for these dates"
                                 + (f" ({len(failed)} requests refused, e.g. {failed[0]})" if failed else "") + ".")
        mod, edits = bt_mod("bt")
        rep = mod.run(days, lot(name), sessions, prog, step=spec["step"], cycle=spec["cycle"])
        rep["edited"] = edits
        rep.update(demo=demo(), index=name, cycle=spec["cycle"], at=datetime.now(IST).strftime("%d %b %Y %H:%M"),
                   failed=len(failed), failed_examples=failed[:5])
        st["report"] = rep
        try:
            bt_file(name).write_text(json.dumps(rep))
        except OSError as e:
            print("Backtest save:", e, flush=True)
    except optionbacktest.FormatError as e:
        st["error"] = f"Dhan's expired-options reply wasn't in the expected shape ({e}). Nothing was tested."
    except Exception as e:                                    # noqa: BLE001
        st["error"] = f"Backtest stopped: {e}"
    finally:
        st.update(running=False, step="")


def backtest_state(name):
    st = BT[name]
    if st["report"] is None and bt_file(name).exists():
        try:
            st["report"] = json.loads(bt_file(name).read_text())
        except (OSError, ValueError):
            pass
    return {k: st[k] for k in ("running", "step", "done", "total", "error", "report")}


# ── YouTube strategy test (videotest.py): NIFTY previous-day high/low breakouts on index candles ──────────
VT = {"running": False, "step": "", "done": 0, "total": 0, "error": None, "report": None}
VT_FILE = DATA / "videotest-NIFTY.json"


def videotest_job(sessions):
    def prog(i, n, step):
        VT.update(done=i, total=n, step=step)
    try:
        if demo():
            VT.update(step="Making demo candles")
            days = videotest.demo_days(sessions + 1)
        else:
            def post(body):
                time.sleep(0.3)
                return dhan_post("/charts/intraday", body)
            days = videotest.fetch(post, INDICES["NIFTY"]["sid"], sessions + 1, datetime.now(IST).date(),
                                   DATA / "history" / "NIFTY-index", prog)
            if len(days) < 30:
                raise ValueError(f"Dhan returned only {len(days)} days of NIFTY candles.")
        mod, edits = bt_mod("vt")
        rep = mod.run(days, lot("NIFTY"), sessions, prog)
        rep["edited"] = edits
        rep.update(demo=demo(), at=datetime.now(IST).strftime("%d %b %Y %H:%M"))
        VT["report"] = rep
        try:
            VT_FILE.write_text(json.dumps(rep))
        except OSError as e:
            print("Video test save:", e, flush=True)
    except Exception as e:                                    # noqa: BLE001
        VT["error"] = f"Test stopped: {e}"
    finally:
        VT.update(running=False, step="")


# ── Backtest of the index day setup (daysetup.py) on real 5-minute index candles ──────────────────
DS = {n: {"running": False, "step": "", "done": 0, "total": 0, "error": None, "report": None} for n in INDICES}


def ds_file(name):
    return DATA / f"daysetup-{name}.json"


def daysetup_job(name, sessions):
    st = DS[name]

    def prog(i, n, step):
        st.update(done=i, total=n, step=step)
    mod, edits = bt_mod("ds")
    try:
        if demo():
            st.update(step="Making demo candles")
            spot = 25000.0 if name == "NIFTY" else 57000.0
            days = videotest.demo_days(sessions + mod.MIN_HISTORY + mod.LOOKBACK + 5, spot=spot)
        else:
            def post(body):
                time.sleep(0.3)
                return dhan_post("/charts/intraday", body)
            days = videotest.fetch(post, INDICES[name]["sid"], sessions + mod.LOOKBACK + 1, datetime.now(IST).date(),
                                   DATA / "history" / f"{name}-index", prog, optionlab.display(name))
            if len(days) < 40:
                raise ValueError(f"Dhan returned only {len(days)} days of {name} candles.")
        rep = mod.run(days, lot(name), sessions, optionlab.display(name), prog)
        rep["edited"] = edits
        rep.update(demo=demo(), at=datetime.now(IST).strftime("%d %b %Y %H:%M"))
        st["report"] = rep
        try:
            ds_file(name).write_text(json.dumps(rep))
        except OSError as e:
            print("Day setup test save:", e, flush=True)
    except Exception as e:                                    # noqa: BLE001
        st["error"] = f"Test stopped: {e}"
    finally:
        st.update(running=False, step="")


def daysetup_state(name):
    st = DS[name]
    if st["report"] is None and ds_file(name).exists():
        try:
            st["report"] = json.loads(ds_file(name).read_text())
        except (OSError, ValueError):
            pass
    out = {k: st[k] for k in ("running", "step", "done", "total", "error", "report")}
    out["today"] = DESK[name].state(datetime.now(IST).date())["trades"]
    return out


# ── The Backtest tab's strategies: edits (backtests only) and deleting ──────────────────────────
BT_IDS = [x["id"] for x in btconfig.STRATEGIES]


def bt_settings():
    s = load_settings()
    return s.get("bt_params") or {}, set(s.get("bt_hidden") or [])


def bt_mod(sid):
    """(module to run, lines describing the edits) for one backtest of strategy `sid`."""
    params, _ = bt_settings()
    vals, _ = btconfig.clean(sid, params.get(sid) or {})
    return btconfig.module(sid, vals), btconfig.describe(sid, vals)


def bt_config():
    params, hidden = bt_settings()
    return {"strategies": [btconfig.view(sid, btconfig.clean(sid, params.get(sid) or {})[0], hidden) for sid in BT_IDS]}


def bt_results(sid):
    """The saved results and in-memory reports of a strategy, for deleting."""
    if sid == "bt":
        return [bt_file(n) for n in INDICES], list(BT.values())
    if sid == "ds":
        return [ds_file(n) for n in INDICES], list(DS.values())
    if sid == "ss":
        return [sell_file(n) for n in INDICES], list(SELLT.values())
    if sid == "vt":
        return [VT_FILE], [VT]
    return [em_file(n) for n in INDICES], list(EM.values())


def bt_change(body):
    """POST /api/btconfig {id, action: save (with params) | reset | delete | restore}."""
    sid, action = str(body.get("id") or ""), str(body.get("action") or "")
    if sid not in BT_IDS:
        return 400, {"error": "Unknown strategy."}
    params, hidden = bt_settings()
    files, states = bt_results(sid)
    if action in ("save", "reset", "delete") and any(st["running"] for st in states):
        return 409, {"error": "Its backtest is running: wait for it to finish."}
    if action == "save":
        vals, errors = btconfig.clean(sid, body.get("params") or {})
        if errors:
            return 400, {"error": " ".join(errors)}
        params[sid] = vals
    elif action == "reset":
        params.pop(sid, None)
    elif action == "delete":
        hidden.add(sid)
        params.pop(sid, None)
        for f in files:                                       # its saved results go too
            try:
                f.unlink()
            except OSError:
                pass
        for st in states:
            st.update(report=None, error=None)
    elif action == "restore":
        hidden.discard(sid)
    else:
        return 400, {"error": "Unknown action."}
    save_settings(bt_params={k: v for k, v in params.items() if v} or None, bt_hidden=sorted(hidden) or None)
    return 200, bt_config()


# ── The "5 EMA Short" from an Instagram reel (ema5.py) on real 5-minute index candles ──────────────
EM = {n: {"running": False, "step": "", "done": 0, "total": 0, "error": None, "report": None} for n in INDICES}


def em_file(name):
    return DATA / f"ema5-{name}.json"


def ema5_job(name, sessions):
    st = EM[name]

    def prog(i, n, step):
        st.update(done=i, total=n, step=step)
    try:
        if demo():
            st.update(step="Making demo candles")
            days = videotest.demo_days(sessions + 5, spot=25000.0 if name == "NIFTY" else 57000.0)
        else:
            def post(body):
                time.sleep(0.3)
                return dhan_post("/charts/intraday", body)
            days = videotest.fetch(post, INDICES[name]["sid"], sessions + 5, datetime.now(IST).date(),
                                   DATA / "history" / f"{name}-index", prog, optionlab.display(name))
            if len(days) < 40:
                raise ValueError(f"Dhan returned only {len(days)} days of {name} candles.")
        mod, edits = bt_mod("em")
        rep = mod.run(days, lot(name), sessions, optionlab.display(name), prog)
        rep["edited"] = edits
        rep.update(demo=demo(), at=datetime.now(IST).strftime("%d %b %Y %H:%M"))
        st["report"] = rep
        try:
            em_file(name).write_text(json.dumps(rep))
        except OSError as e:
            print("5 EMA test save:", e, flush=True)
    except Exception as e:                                    # noqa: BLE001
        st["error"] = f"Test stopped: {e}"
    finally:
        st.update(running=False, step="")


def ema5_state(name):
    st = EM[name]
    if st["report"] is None and em_file(name).exists():
        try:
            st["report"] = json.loads(em_file(name).read_text())
        except (OSError, ValueError):
            pass
    return {k: st[k] for k in ("running", "step", "done", "total", "error", "report")}


# ── My strategies (custom.py): built in the Backtest tab or read out of a PDF by Claude (pdfread.py) ─────────────
STRAT_FILE = DATA / "strategies.json"
STRAT_LOCK = threading.Lock()
CU = {}                                                       # (strategy id, index) → backtest state
READ = {"running": False, "step": "", "error": None, "result": None, "file": None, "started": None}
CLAUDE_URL = os.environ.get("OPT_CLAUDE_URL") or None
VN_SETTINGS = Path(os.environ.get("OPT_VN_SETTINGS") or "/var/lib/video-notes/settings.json")
MAX_STRATEGIES = 40
VIDEO_NOTES = (os.environ.get("OPT_VIDEO_NOTES") or "http://127.0.0.1:3100").rstrip("/")   # Video Notes, same droplet
_LOCAL = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class NotesError(Exception):
    pass


def vn_get(path, as_json=True):
    """GET from the Video Notes app on this droplet."""
    try:
        with _LOCAL.open(VIDEO_NOTES + path, timeout=10) as r:
            data = r.read()
    except urllib.error.HTTPError as e:
        raise NotesError("Video Notes doesn't have those notes any more." if e.code == 404 else
                         f"Video Notes answered {e.code}.") from None
    except (urllib.error.URLError, OSError):
        raise NotesError("Couldn't reach the Video Notes app on this server.") from None
    try:
        return json.loads(data) if as_json else data.decode("utf-8", "replace")
    except ValueError:
        raise NotesError("Video Notes gave an answer that couldn't be read.") from None


def video_notes_list():
    """The finished notes and playlist guides in Video Notes, newest first: [{ref, title, what, created}]."""
    st = vn_get("/api/state")
    pls = {p["id"]: p for p in st.get("playlists") or []}
    out = [{"ref": f"playlist:{p['id']}", "title": p.get("title") or "Playlist", "created": p.get("created") or "",
            "what": f"📚 Guide from {p.get('done')} videos"} for p in pls.values() if p.get("status") == "done"]
    for j in st.get("jobs") or []:
        if j.get("status") != "done":
            continue
        pl = pls.get(j.get("playlist"))
        what = f"🎬 V{j.get('n')} of {pl.get('title')}" if pl else "🎬 " + (j.get("site") or "Video")
        out.append({"ref": f"job:{j['id']}", "title": j.get("title") or j.get("url") or "Video",
                    "created": j.get("created") or "", "what": what})
    return sorted(out, key=lambda x: x["created"], reverse=True)[:200]


def video_notes_text(ref):
    """(title, text) of one video's notes, or of a playlist's guide followed by each video's notes."""
    kind, _, vid = str(ref).partition(":")
    if kind not in ("job", "playlist") or not vid or not all(c.isalnum() or c in "-_" for c in vid):
        raise NotesError("Unknown notes.")
    if kind == "job":
        text = vn_get(f"/api/jobs/{vid}/text", False)
        return text.split("\n", 1)[0].strip() or "Video", text
    pl = vn_get(f"/api/playlists/{vid}")
    parts = ["=== THE GUIDE (all the videos together) ===\n" + vn_get(f"/api/playlists/{vid}/text", False)]
    size = len(parts[0])
    for v in pl.get("videos") or []:
        if v.get("status") != "done" or size > pdfread.MAX_NOTES:
            continue
        t = f"=== VIDEO V{v.get('n')} ===\n" + vn_get(f"/api/jobs/{v['id']}/text", False)
        parts.append(t)
        size += len(t)
    return pl.get("title") or "Playlist", "\n\n".join(parts)


def any_running():
    return VT["running"] or any(s["running"] for s in list(BT.values()) + list(DS.values()) + list(SELLT.values())
                                + list(EM.values()) + list(CU.values()))


def strategies():
    try:
        items = json.loads(STRAT_FILE.read_text()).get("items") or []
    except (OSError, ValueError, AttributeError):
        items = []
    return [x for x in items if isinstance(x, dict) and x.get("id")]


def save_strategies(items):
    tmp = STRAT_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps({"items": items}, indent=1))
    os.replace(tmp, STRAT_FILE)


def cu_file(sid, name):
    return DATA / f"custom-{sid}-{name}.json"


def cu_state(sid, name):
    st = CU.get((sid, name)) or {"running": False, "step": "", "done": 0, "total": 0, "error": None, "report": None}
    if st["report"] is None and not st["running"] and cu_file(sid, name).exists():
        try:
            st = dict(st, report=json.loads(cu_file(sid, name).read_text()))
        except (OSError, ValueError):
            pass
    return {k: st[k] for k in ("running", "step", "done", "total", "error", "report")}


def claude_key():
    """(key, where it comes from)."""
    k = load_settings().get("claude_key")
    if k:
        return k, "saved here"
    try:                                                      # Video Notes' key, copied here by the updater
        k = (DATA / "claude-key.shared").read_text().strip()
        if k:
            return k, "Video Notes (the same key)"
    except OSError:
        pass
    try:
        k = json.loads(VN_SETTINGS.read_text()).get("anthropic_key")
        if k:
            return k, "Video Notes (the same key)"
    except (OSError, ValueError, AttributeError):
        pass
    if os.environ.get("ANTHROPIC_API_KEY"):
        return os.environ["ANTHROPIC_API_KEY"], "the server's settings"
    return "", None


# A PDF comes in pieces of under 1 MB: one big upload fails on a phone connection and at the web address's size limit.
UPLOADS = {}                                                  # upload id → {"n", "parts": {i: bytes}, "t"}
UP_LOCK = threading.Lock()


def upload_part(body, raw=None):
    """One piece: JSON {id, i, n, data (base64)}, or the bytes themselves (raw) with id, i, n in the address."""
    uid, data = str(body.get("id") or ""), str(body.get("data") or "")
    try:
        i, n = int(body.get("i")), int(body.get("n"))
    except (TypeError, ValueError):
        return 400, {"error": "Bad piece."}
    if not re.fullmatch(r"[0-9a-f]{8,32}", uid) or not 0 < n <= 40 or not 0 <= i < n:
        return 400, {"error": "Bad piece."}
    if raw is None:
        try:
            raw = base64.b64decode(data, validate=False)
        except ValueError:
            return 400, {"error": "The file couldn't be read."}
    with UP_LOCK:
        for k in [k for k, u in UPLOADS.items() if time.time() - u["t"] > 1800]:
            UPLOADS.pop(k, None)                              # abandoned uploads go after 30 minutes
        if uid not in UPLOADS and len(UPLOADS) >= 5:         # tries that never finished make room for a new one
            UPLOADS.pop(min(UPLOADS, key=lambda k: UPLOADS[k]["t"]), None)
        u = UPLOADS.setdefault(uid, {"n": n, "parts": {}, "t": time.time()})
        if u["n"] != n:
            return 400, {"error": "Bad piece."}
        u["parts"][i] = raw
        u["t"] = time.time()
        if sum(len(x) for x in u["parts"].values()) > pdfread.MAX_PDF:
            UPLOADS.pop(uid, None)
            return 400, {"error": "The PDF is over 15 MB. Send a smaller one (or only the pages with the setup)."}
        return 200, {"ok": True, "got": len(u["parts"])}


def upload_take(uid):
    """(the whole file, None) once every piece has come, else (None, error)."""
    with UP_LOCK:
        u = UPLOADS.pop(uid, None)
    if not u:
        return None, "The upload was lost. Choose the PDF and try again."
    if len(u["parts"]) != u["n"]:
        return None, "Part of the PDF didn't arrive. Try again."
    return b"".join(u["parts"][i] for i in range(u["n"])), None


def custom_view(name):
    _, src = claude_key()
    rd = {k: READ[k] for k in ("running", "step", "error", "result", "file")}
    if READ["running"] and READ["started"]:
        rd["seconds"] = round(time.time() - READ["started"])
    return {"strategies": [{"id": x["id"], "spec": custom.clean(x)[0], "rules": custom.describe(custom.clean(x)[0]),
                            "updated": x.get("updated"), "test": cu_state(x["id"], name),
                            "stock_test": cu_state(x["id"], STOCKS_KEY)} for x in strategies()],
            "stocks": {"symbols": load_settings().get("cu_stocks") or "RELIANCE, HDFCBANK, ICICIBANK, INFY, TCS",
                       "capital": load_settings().get("cu_capital") or 100000, "max": MAX_STOCKS},
            "template": custom.TEMPLATE, "kinds": custom.KINDS, "groups": custom.KIND_GROUPS, "levels": custom.LEVELS,
            "patterns": custom.PATTERN_LABELS, "charts": custom.CHART_LABELS,
            "fib_swings": custom.FIB_SWINGS, "stops": custom.STOPS,
            "targets": custom.TARGETS, "trails": custom.TRAILS, "key": {"has": bool(src), "from": src},
            "reading": rd, "busy": any_running()}


def custom_change(body, name):
    """POST /api/custom {action: save | delete | key}."""
    action = str(body.get("action") or "")
    with STRAT_LOCK:
        items = strategies()
        if action == "save":
            spec, problems = custom.clean(body.get("spec"))
            if problems:
                return 400, {"error": " ".join(problems)}
            sid = str(body.get("id") or "")
            old = next((x for x in items if x["id"] == sid), None)
            if old and any(CU.get((sid, n), {}).get("running") for n in INDICES):
                return 409, {"error": "Its backtest is running: wait for it to finish."}
            if not old:
                if len(items) >= MAX_STRATEGIES:
                    return 400, {"error": f"At most {MAX_STRATEGIES} strategies: delete one first."}
                sid = os.urandom(5).hex()
                items.append({"id": sid})
            row = next(x for x in items if x["id"] == sid)
            row.clear()
            row.update(spec, id=sid, updated=datetime.now(IST).strftime("%d %b %Y %H:%M"))
            if old:                                           # old results no longer match the rules
                for n in list(INDICES) + [STOCKS_KEY]:
                    CU.pop((sid, n), None)
                    try:
                        cu_file(sid, n).unlink()
                    except OSError:
                        pass
            save_strategies(items)
            return 200, dict(custom_view(name), saved=sid)
        if action == "delete":
            sid = str(body.get("id") or "")
            if not any(x["id"] == sid for x in items):
                return 400, {"error": "Unknown strategy."}
            if any(CU.get((sid, n), {}).get("running") for n in list(INDICES) + [STOCKS_KEY]):
                return 409, {"error": "Its backtest is running: wait for it to finish."}
            save_strategies([x for x in items if x["id"] != sid])
            for n in list(INDICES) + [STOCKS_KEY]:
                CU.pop((sid, n), None)
                try:
                    cu_file(sid, n).unlink()
                except OSError:
                    pass
            return 200, custom_view(name)
    if action == "key":
        k = str(body.get("key") or "").strip()
        if k and not k.startswith("sk-") and not CLAUDE_URL:    # (a pretend Claude in tests takes any key)
            return 400, {"error": "That doesn't look like a Claude API key (they start with sk-ant-)."}
        save_settings(claude_key=k[:300] or None)
        return 200, custom_view(name)
    if action == "clear_read":
        if not READ["running"]:
            READ.update(error=None, result=None, file=None)
        return 200, custom_view(name)
    return 400, {"error": "Unknown action."}


def custom_job(sid, name, spec, sessions):
    st = CU[(sid, name)]

    def prog(i, n, step):
        st.update(done=i, total=n, step=step)
    try:
        warm = 30 if spec["tf"] <= 15 else 60                 # earlier days so the EMAs have settled
        if demo():
            st.update(step="Making demo candles")
            days = videotest.demo_days(sessions + warm, spot=25000.0 if name == "NIFTY" else 57000.0)
        else:
            def post(body):
                time.sleep(0.3)
                return dhan_post("/charts/intraday", body)
            days = videotest.fetch(post, INDICES[name]["sid"], sessions + warm, datetime.now(IST).date(),
                                   DATA / "history" / f"{name}-index", prog, optionlab.display(name))
            if len(days) < 40:
                raise ValueError(f"Dhan returned only {len(days)} days of {name} candles.")
        rep = custom.run(spec, days, lot(name), sessions, optionlab.display(name), prog)
        rep.update(demo=demo(), at=datetime.now(IST).strftime("%d %b %Y %H:%M"))
        st["report"] = rep
        try:
            cu_file(sid, name).write_text(json.dumps(rep))
        except OSError as e:
            print("Strategy test save:", e, flush=True)
    except Exception as e:                                    # noqa: BLE001
        st["error"] = f"Test stopped: {e}"
    finally:
        st.update(running=False, step="")


# My strategies on stocks: the same rules on each stock's own 5-minute candles, traded as intraday shares.
STOCKS_KEY = "STOCKS"                                         # CU / file key for a strategy's stock result
DEMO_STOCKS = {"RELIANCE": 1400, "HDFCBANK": 1700, "ICICIBANK": 1300, "INFY": 1600, "TCS": 3500, "SBIN": 800,
               "TATAMOTORS": 700, "ITC": 420, "LT": 3600, "AXISBANK": 1150, "BHARTIARTL": 1900, "KOTAKBANK": 2000}
MAX_STOCKS = 10


def stock_symbols():
    """Every NSE stock Dhan lists (from its instrument list), or a few well-known names in demo mode."""
    if EQ_IDS:
        return sorted(EQ_IDS)
    return sorted(DEMO_STOCKS) if demo() else []


def clean_symbols(raw):
    """(symbols, problem). Typed as 'RELIANCE, HDFCBANK' or a list; at most MAX_STOCKS, each one Dhan knows."""
    items = raw if isinstance(raw, list) else re.split(r"[\s,;]+", str(raw or ""))
    syms = []
    for x in items:
        x = str(x).strip().upper()
        if x and x not in syms:
            syms.append(x)
    if not syms:
        return [], "Type at least one stock, e.g. RELIANCE."
    if len(syms) > MAX_STOCKS:
        return [], f"At most {MAX_STOCKS} stocks at a time."
    bad = [x for x in syms if not re.fullmatch(r"[A-Z0-9&_-]{1,20}", x)]
    known = set(stock_symbols())
    if not known:
        return [], "Dhan's list of stocks isn't loaded yet; try again in a minute."
    bad += [x for x in syms if x not in known and x not in bad]
    if bad:
        return [], "Not an NSE stock Dhan knows: " + ", ".join(bad[:5]) + ". Use the NSE symbol, e.g. TATAMOTORS."
    return syms, None


def custom_stock_job(sid, spec, syms, capital, sessions):
    st = CU[(sid, STOCKS_KEY)]

    def prog(i, n, step):
        st.update(done=i, total=n, step=step)
    try:
        warm = 30 if spec["tf"] <= 15 else 60
        by_sym = {}
        for k, sym in enumerate(syms):
            if demo():
                st.update(step=f"Making demo candles for {sym}", done=k, total=len(syms))
                px = DEMO_STOCKS.get(sym, 1000)
                by_sym[sym] = videotest.demo_days(sessions + warm, seed=sum(map(ord, sym)), spot=float(px), wick=px * 0.0004,
                                                  volume=True)
                continue

            def post(body):
                time.sleep(0.3)
                return dhan_post("/charts/intraday", body)

            def p2(i, n, step, k=k):
                st.update(done=k * 100 + round(i / max(n, 1) * 100), total=len(syms) * 100,
                          step=f"{step} ({k + 1} of {len(syms)})")
            days = videotest.fetch(post, EQ_IDS[sym], sessions + warm, datetime.now(IST).date(),
                                   DATA / "history" / f"{sym}-eq", p2, sym, "NSE_EQ", "EQUITY", vol=True)
            if len(days) < 40:
                raise ValueError(f"Dhan returned only {len(days)} days of {sym} candles.")
            by_sym[sym] = days
        rep = custom.run_stocks(spec, by_sym, capital, sessions, prog)
        rep.update(demo=demo(), at=datetime.now(IST).strftime("%d %b %Y %H:%M"))
        st["report"] = rep
        try:
            cu_file(sid, STOCKS_KEY).write_text(json.dumps(rep))
        except OSError as e:
            print("Strategy test save:", e, flush=True)
    except Exception as e:                                    # noqa: BLE001
        st["error"] = f"Test stopped: {e}"
    finally:
        st.update(running=False, step="")


def read_job(pdf, text, filename, notes="", source=""):
    try:
        key, _ = claude_key()
        READ["step"] = ("Claude is reading the video notes" if notes else
                        "Claude is reading the document" if pdf else "Claude is reading the description")
        READ["result"] = pdfread.read(key, pdf, text, filename, CLAUDE_URL, notes=notes, source=source)
    except pdfread.ReadError as e:
        READ["error"] = str(e)
    except Exception as e:                                    # noqa: BLE001
        READ["error"] = f"Reading stopped: {e}"
    finally:
        READ.update(running=False, step="")


# ── Backtest of option selling (optionsell.py) on Dhan's expired options ─────────────────────────
SELLT = {n: {"running": False, "step": "", "done": 0, "total": 0, "error": None, "report": None} for n in INDICES}


def sell_file(name):
    return DATA / f"selltest-{name}.json"


def selltest_job(name, sessions):
    st, spec = SELLT[name], INDICES[name]

    def prog(i, n, step):
        st.update(done=i, total=n, step=step)
    try:
        if demo():
            st.update(step="Making demo history")
            days = optionbacktest.demo_days(sessions + 25, spot=spec["demo_spot"], step=spec["step"], cycle=spec["cycle"],
                                            iv_range=spec["demo_iv"])
        else:
            failed = []

            def post(body):
                time.sleep(0.25)
                return dhan_post("/charts/rollingoption", body)
            rows = optionbacktest.fetch(post, spec["sid"], sessions + 25, datetime.now(IST).date(), DATA / "history" / name,
                                        prog, cycle=spec["cycle"], failed=failed)
            days = optionbacktest.assemble(rows)
            if not days:
                raise ValueError("Dhan returned no expired-options candles for these dates.")
        mod, edits = bt_mod("ss")
        rep = mod.run(days, lot(name), sessions, spec["step"], spec["cycle"], events.entry_block, prog,
                             optionlab.display(name), PAPER_SELL.s["capital"], PAPER_SELL.s["day_loss_pct"])
        rep["edited"] = edits
        rep.update(demo=demo(), at=datetime.now(IST).strftime("%d %b %Y %H:%M"))
        st["report"] = rep
        try:
            sell_file(name).write_text(json.dumps(rep))
        except OSError as e:
            print("Selling test save:", e, flush=True)
    except optionbacktest.FormatError as e:
        st["error"] = f"Dhan's expired-options reply wasn't in the expected shape ({e}). Nothing was tested."
    except Exception as e:                                    # noqa: BLE001
        st["error"] = f"Test stopped: {e}"
    finally:
        st.update(running=False, step="")


def selltest_state(name):
    st = SELLT[name]
    if st["report"] is None and sell_file(name).exists():
        try:
            st["report"] = json.loads(sell_file(name).read_text())
        except (OSError, ValueError):
            pass
    return {k: st[k] for k in ("running", "step", "done", "total", "error", "report")}


def videotest_state():
    if VT["report"] is None and VT_FILE.exists():
        try:
            VT["report"] = json.loads(VT_FILE.read_text())
        except (OSError, ValueError):
            pass
    return {k: VT[k] for k in ("running", "step", "done", "total", "error", "report")}


# ── Intraday stocks (Meridian's picks + the entry checklist) ──────────────────────────────────
MERIDIAN_DIR = Path(os.environ.get("OPT_MERIDIAN_DIR") or next((str(p.parent) for p in SHARED if p.parent.exists()), str(SHARED[0].parent)))
STOCK_STATE = {"last": None, "error": None, "rows": 0}
_stk_chain = {}


def stock_quote(items):
    """Live prices for ("EQ", symbol) and ("OPT", symbol, expiry, strike, kind) items: one market-feed request."""
    ids = {}
    for it in items:
        sid = EQ_IDS.get(it[1]) if it[0] == "EQ" else STK_IDS.get((it[1], it[2], float(it[3]), it[4]))
        if sid:
            ids[it] = ("NSE_EQ" if it[0] == "EQ" else "NSE_FNO", sid)
    if not ids:
        return {}
    body = {}
    for seg, sid in ids.values():
        body.setdefault(seg, []).append(int(sid))
    with _feed_lock:
        wait = 1.05 - (time.time() - _last_feed[0])
        if wait > 0:
            time.sleep(wait)
        try:
            d = dhan_post("/marketfeed/ltp", body, retries=2)
        except DhanError as e:
            print("Stock quotes:", e, flush=True)
            return {}
        finally:
            _last_feed[0] = time.time()
    data = (d or {}).get("data") or {}
    out = {}
    for it, (seg, sid) in ids.items():
        q = (data.get(seg) or {}).get(str(sid)) or {}
        if q.get("last_price"):
            out[it] = float(q["last_price"])
    return out


_c15 = {}
_c15_lock = threading.Lock()


def stock_candles(sym):
    """The stock's closed 15-minute candles over the last month (for the retest), read from Dhan once per candle."""
    sid = EQ_IDS.get(sym)
    if not sid:
        return None
    now = datetime.now(IST)
    slot = int((now.timestamp() - 30) // 900)                 # a new read 30 s after each 15-minute candle closes
    with _c15_lock:
        hit = _c15.get(sym)
        if hit and hit[0] == slot:
            return hit[1]
        body = {"securityId": sid, "exchangeSegment": "NSE_EQ", "instrument": "EQUITY", "interval": "15", "oi": False,
                "fromDate": (now - timedelta(days=30)).strftime("%Y-%m-%d 09:15:00"), "toDate": now.strftime("%Y-%m-%d %H:%M:%S")}
        try:
            time.sleep(0.25)
            rows = videotest.parse(dhan_post("/charts/intraday", body))
        except (DhanError, ValueError) as e:
            print("Candles", sym, e, flush=True)
            return hit[1] if hit else None
        bars = [{"t": t, "o": o, "h": h, "l": lo, "c": c} for t, o, h, lo, c in rows if t + 900 <= now.timestamp() - 15]
        _c15[sym] = (slot, bars)
        return bars


def stock_chain(row):
    """chain_view() of the stock's option chain (the expiry of Meridian's option, else the nearest), cached 10 minutes."""
    sym = row["symbol"]
    exp = (row.get("option") or {}).get("expiry") or min((k[1] for k in STK_IDS if k[0] == sym), default=None)
    sid = EQ_IDS.get(sym)
    if not exp or not sid:
        return None
    hit = _stk_chain.get((sym, exp))
    if hit and time.time() - hit[0] < 600:
        return hit[1]
    view = None
    for seg in ("NSE_EQ", "NSE_FNO"):
        try:
            d = chain_call("/optionchain", {"UnderlyingScrip": int(sid), "UnderlyingSeg": seg, "Expiry": exp})
        except DhanError as e:
            if e.fatal:
                raise
            continue
        data = (d or {}).get("data") or {}
        if data.get("oc"):
            view = stocks.chain_view(data, float(data.get("last_price") or row.get("last") or row["entry"]))
            break
    _stk_chain[(sym, exp)] = (time.time(), view)
    return view


BOOK_LABEL = {"index": "Index options", "selling": "Option selling", "shares": "Shares", "options": "Stock options"}


def risk_check():
    """The daily loss rule in every book, on live prices: refresh the marks, close a book that is down 2% today."""
    try:
        positions_view()                                       # live prices -> the books' marks
    except Exception as e:                                    # noqa: BLE001 - still check on the last marks
        print("Risk check prices:", e, flush=True)
    for key, book in BOOKS.items():
        line = book.enforce_day_limit()
        if line:
            title, body = f"{BOOK_LABEL[key]}: daily loss limit hit", "Everything closed. No new trades today."
            if "STOCKS" in alert_indices() or key == "index":
                PUSH.send(title, body, tag=f"daylimit-{key}", url="/?tab=pos")
            record_alert("STOCKS" if key != "index" else "NIFTY", {"kind": "limit", "title": title, "body": body, "detail": line},
                         bool(PUSH.subs))
            print(title, line, flush=True)


def stocks_loop():
    """Every 30 seconds in market hours: Meridian's picks -> checklist -> both stock paper books -> alerts;
    then the daily loss rule in every book."""
    while True:
        time.sleep(30)
        if demo() or not market_now():
            continue
        now = datetime.now(IST)
        today = now.date().isoformat()
        try:
            rows = stocks.read_meridian(str(MERIDIAN_DIR), today)
            STOCK_STATE.update(rows=len(rows))
            for a in STOCK.step(rows, today, time.time(), stock_quote, stock_chain, stock_candles):
                on = "STOCKS" in alert_indices()
                if on:
                    PUSH.send(a["title"], a["body"], tag=f"stock-{a['symbol']}-{a['title'][-20:]}", url="/?tab=pos")
                record_alert("STOCKS", {"kind": "stock", "title": a["title"], "body": a["body"], "detail": a.get("detail")},
                             on and bool(PUSH.subs))
                print("Stock alert:", a["title"], flush=True)
            STOCK_STATE.update(last=now.strftime("%H:%M:%S"), error=None)
        except Exception as e:                                # noqa: BLE001 - try again in 30 seconds
            STOCK_STATE["error"] = f"{now:%H:%M} {e}"
            print("Stocks:", e, flush=True)
        risk_check()


# ── Every open position, all books, live (the bar at the top of every tab) ───────────────────
def _leg(leg):
    """'BUY 26200 CE' -> (26200.0, 'CE')."""
    parts = str(leg).split()
    try:
        return float(parts[-2]), parts[-1]
    except (IndexError, ValueError):
        return None, None


def _card(book, label, tab, k, p, now, under):
    side = p.get("side", 1)
    upnl = side * (now - p["px_in"]) * p["qty"]
    pct = side * (now / p["px_in"] - 1) * 100 if p["px_in"] else 0
    qty = f"{p['qty']:,} shares" if book == "shares" else f"{p['lots']} lot{'s' if p['lots'] > 1 else ''} ({p['qty']:,})"
    return {"book": book, "book_label": label, "tab": tab, "key": k, "name": p["index"], "leg": p["leg"],
            "side": side, "qty": qty, "px_in": p["px_in"], "now": round(now, 2), "upnl": round(upnl), "pct": round(pct, 2),
            "sl": p.get("sl"), "target": p.get("target"), "under": under, "date": p["date"],
            "since": btst.hhmm(p["m_in"] + 5) if p.get("m_in") is not None else p.get("in"),
            "overnight": p.get("setup") in ("btst", "stbt")}


def positions_view():
    """Open positions in every paper book with live prices (index options via quotes(), stocks via stock_quote())."""
    if demo():
        v = demo_stocks()
        cards = [_card(b, lbl, "stocks", o["key"], o, o["now"], o["index"]) for b, lbl in (("shares", "Shares"), ("options", "Stock options"))
                 for o in v["books"][b]["open"]]
        today = datetime.now(IST).date().isoformat()
        demo_books = {"index": PAPER.report(), "shares": v["books"]["shares"], "options": v["books"]["options"]}
        demo_books["index"] = dict(demo_books["index"], open=[], closed=[], skipped=[])
        return {"positions": cards, "total": sum(c["upnl"] for c in cards), "at": datetime.now(IST).strftime("%H:%M:%S"), "live": False,
                "day": day_book(demo_books, v["engine"], v["books"]["shares"]["today"])}
    cards = []
    for book_key, BK in (("index", PAPER), ("selling", PAPER_SELL)):
        cards += _index_cards(book_key, BK)
    return _stock_cards(cards)


def _index_cards(book_key, BK):
    cards = []
    with BK.lock:
        idx = list(BK.s["open"].items())
    st = btst_load()
    for name in INDICES:
        mine = [(k, p) for k, p in idx if p["index"] == name]
        if not mine:
            continue
        by_exp = {}
        for k, p in mine:
            o = (st["open"].get(name) or {}) if p.get("setup") in ("btst", "stbt") else {}
            exp = o.get("expiry") or WATCH[name].expiry or (expiries(name) or [None])[0]
            by_exp.setdefault(exp, []).append((k, p))
        for exp, items in by_exp.items():
            legs = []
            for k, p in items:
                strike, kind = _leg(p["leg"])
                if strike:
                    legs.append(f"{int(strike)}{kind}")
            q = quotes(name, exp, legs) if exp and legs else {}
            for k, p in items:
                strike, kind = _leg(p["leg"])
                live = (q.get(f"{int(strike)}{kind}") or {}).get("ltp") if strike else None
                with BK.lock:
                    if live:
                        BK.s["marks"][k] = live
                    now = BK.s["marks"].get(k, p["px_in"])
                label = "BTST overnight" if p.get("setup") in ("btst", "stbt") else BOOK_LABEL[book_key]
                cards.append(_card(book_key, label, "paper", k, p, now, optionlab.display(name)))
    return cards


def _stock_cards(cards):
    with STOCK.lock:
        taken = [v for v in STOCK.s["seen"].values() if v.get("decision") == "taken" and not v.get("closed")]
    items = []
    for v in taken:
        if v.get("eq"):
            items.append(("EQ", v["symbol"]))
        if v.get("opt"):
            o = v["opt"]
            items.append(("OPT", v["symbol"], o["expiry"], o["strike"], o["kind"]))
    q = stock_quote(items) if items else {}
    for v in taken:
        for book, label, part, it in (("shares", "Shares", v.get("eq"), ("EQ", v["symbol"])),
                                       ("options", "Stock options", v.get("opt"),
                                        ("OPT", v["symbol"], (v.get("opt") or {}).get("expiry"), (v.get("opt") or {}).get("strike"),
                                         (v.get("opt") or {}).get("kind")))):
            b = BOOKS[book]
            if not part or part["key"] not in b.s["open"]:
                continue
            with b.lock:
                if q.get(it):
                    b.s["marks"][part["key"]] = q[it]
                p = b.s["open"][part["key"]]
                now = b.s["marks"].get(part["key"], p["px_in"])
            cards.append(_card(book, label, "stocks", part["key"], p, now, v["symbol"]))
    shown = {c["key"] for c in cards}
    for book, label in (("shares", "Shares"), ("options", "Stock options")):   # anything the stock engine lost track of
        b = BOOKS[book]
        with b.lock:
            rest = [(k, dict(p), b.s["marks"].get(k, p["px_in"])) for k, p in b.s["open"].items() if k not in shown]
        for k, p, now in rest:
            cards.append(_card(book, label, "stocks", k, p, now, p["index"]))
    return {"positions": cards, "total": sum(c["upnl"] for c in cards), "at": datetime.now(IST).strftime("%H:%M:%S"),
            "live": True, "market": market_now()}


def day_book(books, engine_view, today):
    """Today across every book, for the Positions tab: P&L, trades closed today, and what wasn't taken and why."""
    label = BOOK_LABEL
    sums, closed, skipped = [], [], []
    for key, rep in books.items():
        booked = sum(c["pnl"] for c in rep["closed"] if c.get("closed_on", c["date"]) == today)
        sums.append({"book": key, "label": label[key], "booked": booked, "open": sum(o["upnl"] for o in rep["open"]),
                     "equity": rep["equity"], "capital": rep["capital"], "limit": rep["day"]["limit"],
                     "halted": rep["day"]["halted"], "trades": sum(1 for c in rep["closed"] if c.get("closed_on", c["date"]) == today)})
        for c in rep["closed"]:
            if c.get("closed_on", c["date"]) != today:
                continue
            closed.append({"book": key, "book_label": label[key], "name": c["index"], "leg": c["leg"], "side": c.get("side", 1),
                           "qty": f"{c['qty']:,} shares" if key == "shares" else f"{c['lots']} lot{'s' if c['lots'] > 1 else ''} ({c['qty']:,})",
                           "px_in": c["px_in"], "px_out": c["px_out"], "pnl": c["pnl"], "why": c["why"],
                           "in": c.get("in"), "out": c.get("out"), "best_pnl": c.get("best_pnl"), "best": c.get("best")})
        if key in ("index", "selling"):
            skipped += [{"what": f"{optionlab.display(x['index'])} {x['leg'].replace('BUY ', '')}", "at": x.get("at"),
                         "why": x["why"], "book_label": label[key]} for x in rep["skipped"] if x.get("date") == today]
    for c in (engine_view or {}).get("candidates") or []:
        if c.get("decision") in ("skipped", "not taken"):
            skipped.append({"what": f"{c['symbol']} {'buy' if c['side'] == 'bull' else 'sell'}", "at": c.get("picked"),
                            "why": c.get("why") or "", "book_label": "Stocks"})
    closed.sort(key=lambda c: c.get("out") or "", reverse=True)
    return {"books": sums, "closed": closed, "skipped": skipped,
            "booked": sum(x["booked"] for x in sums), "trades": len(closed), "wins": sum(1 for c in closed if c["pnl"] > 0)}


_DEMO_STOCKS = {}


def demo_stocks():
    """Demo: replay a made-up morning of Meridian picks through the checklist into throwaway books."""
    if "v" in _DEMO_STOCKS:
        return _DEMO_STOCKS["v"]
    import tempfile
    tmp = tempfile.mkdtemp()
    today = datetime.now(IST).date().isoformat()
    t0 = datetime.strptime(today, "%Y-%m-%d").replace(hour=9, tzinfo=IST)
    eqb = paper.Paper(os.path.join(tmp, "eq.json"), now=lambda: t0, defaults={"capital": 1000000.0, "max_lots": 100000, "indices": []},
                      fee_fn=stocks.equity_costs, margin=True, leverage=5.0, accept_all=True, unit="share",
                      slots=stocks.SETTINGS["max_open"])
    sob = paper.Paper(os.path.join(tmp, "so.json"), now=lambda: t0, defaults={"capital": 1000000.0, "max_lots": 10, "indices": []},
                      accept_all=True, slots=stocks.SETTINGS["max_open"])
    eng = stocks.Engine(None, eqb, sob)
    rows = stocks.demo_rows(today, 0)
    px = {"TATAMOTORS": 744.0, "HDFCBANK": 1719.0, "INFY": 1836.0, "SBIN": 803.0}
    opx = {"TATAMOTORS": 19.0, "SBIN": 14.5}
    q = lambda items: {it: (px[it[1]] if it[0] == "EQ" else opx.get(it[1], 23.0)) for it in items}
    for m in range(9 * 60 + 30, 12 * 60 + 1, 15):              # each 15-minute close, a minute later
        if m >= 11 * 60:                                        # SBIN falls back through its fixed stop at 11
            px["SBIN"], opx["SBIN"] = 795.0, 9.0
        t = t0.replace(hour=m // 60, minute=m % 60).timestamp() + 60
        eng.step(stocks.as_of(rows, t), today, t, q, stocks.demo_chain, lambda sym, t=t: stocks.demo_candles(sym, today, t))
    for key, book in (("TATAMOTORS", eqb), ("TATAMOTORS", sob)):
        for k in book.s["open"]:                               # show a little open profit
            book.s["marks"][k] = book.s["open"][k]["px_in"] * 1.012
    _DEMO_STOCKS["v"] = {"engine": eng.view(), "books": {"shares": eqb.report(), "options": sob.report()}}
    return _DEMO_STOCKS["v"]


def stocks_view():
    if demo():
        v = demo_stocks()
        return dict(v, live=False, market=False, meridian=False, state=STOCK_STATE)
    today = datetime.now(IST).date().isoformat()
    return {"engine": STOCK.view(), "books": {"shares": PAPER_EQ.report(), "options": PAPER_SO.report()}, "live": True,
            "market": market_now(), "meridian": os.path.exists(os.path.join(str(MERIDIAN_DIR), f"trades-{today}.json")),
            "state": STOCK_STATE}


# ── BTST view for the page ────────────────────────────────────────────────────────────────────
_DEMO_BTST = {}


def btst_view(name):
    if demo():
        return demo_btst(name)
    today = datetime.now(IST).date().isoformat()
    st = btst_load()
    ev = st["today"].get(name)
    return {"eval": ev if ev and ev.get("date") == today else None, "open": st["open"].get(name),
            "history": [h for h in st["history"] if h.get("index") == name][:15], "live": True,
            "market": market_now(), "lot": lot(name)}


def demo_btst(name):
    """Demo: the checklist on the latest made-up day where it fired (or the latest day), to show how it reads."""
    if name in _DEMO_BTST:
        return _DEMO_BTST[name]
    spec, bt = INDICES[name], optionbacktest
    days = bt.demo_days(60, spot=spec["demo_spot"], step=spec["step"], cycle=spec["cycle"], iv_range=spec["demo_iv"])
    trading, closes = sorted(days), {d: days[d][-1][1] for d in days}
    best = None
    for i in range(len(trading) - 1, 0, -1):
        d = trading[i]
        bars = [b for b in days[d] if b[0] <= btst.DECIDE]
        exp = bt.expiry_for(d, trading, spec["cycle"])
        at = next((b for b in bars if b[0] >= bt.LEVELS_AT), None)
        lv = bt.levels(at[1], at[2], bt.t_years(d, at[0], exp), spec["step"]) if at else None
        pc = [b[1] for b in days[trading[i - 1]]]
        rv = optionlab.realised_vol([closes[x] for x in trading[max(0, i - 21):i]] + [bars[-1][1]])
        edays = max((exp - d).days, btst.MIN_DAYS)            # live, a later expiry is bought when the nearest is too close
        ev = btst.evaluate(bars, {"high": max(pc), "low": min(pc), "close": pc[-1]}, lv, edays, rv, d.weekday(), 1, spec["step"],
                           events.overnight_risk(d))
        if ev and best is None:
            best = (d, ev)
        if ev and ev["signal"]:
            best = (d, ev)
            break
    d, ev = best
    plan = btst.plan(ev["signal"], ev["spot"], ev["iv"], ev["expiry_days"], lot(name), spec["step"], sd=ev["sd"]) if ev["signal"] else None
    _DEMO_BTST[name] = {"eval": dict(ev, date=d.isoformat()), "open": None, "history": [], "live": False,
                        "market": False, "demo_day": d.isoformat(), "plan": plan, "lot": lot(name)}
    return _DEMO_BTST[name]


# ── Live trade alerts ─────────────────────────────────────────────────────────────────────────
PUSH = webpush.Push(str(DATA), load_settings, save_settings, os.environ.get("OPT_PUBLIC_URL") or "https://localhost")
if PUSH.available():
    PUSH.public_key()                                         # make the server's push key now, so no alert waits on it
WATCH = {n: livewatch.Watcher(n, str(DATA / "live"), s["step"], blocked=events.entry_block) for n, s in INDICES.items()}
PAPER = paper.Paper(str(DATA / "paper.json"))
PAPER_EQ = paper.Paper(str(DATA / "paper-shares.json"), defaults={"capital": 1000000.0, "max_lots": 100000, "indices": []},
                       fee_fn=stocks.equity_costs, margin=True, leverage=5.0, accept_all=True, unit="share",
                       slots=stocks.SETTINGS["max_open"])
PAPER_SO = paper.Paper(str(DATA / "paper-stock-options.json"), defaults={"capital": 1000000.0, "max_lots": 10, "indices": []},
                       accept_all=True, slots=stocks.SETTINGS["max_open"])
PAPER_SELL = paper.Paper(str(DATA / "paper-selling.json"), defaults={"capital": 1000000.0, "max_lots": 10, "deploy_pct": 75.0},
                         margin=True, slots=2)            # sold options: margin, not premium; each leg gets half the day's risk
BOOKS = {"index": PAPER, "selling": PAPER_SELL, "shares": PAPER_EQ, "options": PAPER_SO}
if not load_settings().get("index_topup_2026_12"):          # the owner asked for more paper money: +₹5,00,000 once
    PAPER.deposit(500000, "Added ₹5,00,000 (more paper money)")
    save_settings(index_topup_2026_12=True)
if not load_settings().get("fresh_start_2026_12_selling"):   # the owner: start both index accounts again at ₹10 lakh,
    PAPER.reset(1000000.0)                                   # with up to 75% of the money in use (daily loss stays 2%)
    PAPER_SELL.reset(1000000.0)
    for _b in BOOKS.values():
        _b.settings(deploy_pct=75.0)
    save_settings(fresh_start_2026_12_selling=True, index_topup_2026_12=True)
STOCK = stocks.Engine(str(DATA / "stocks.json"), PAPER_EQ, PAPER_SO)
ALERT_FILE = DATA / "alerts.json"
ALERT_LOCK = threading.Lock()
WATCH_STATE = {"last": None, "error": None}
FIRST_CANDLE, LAST_CANDLE = 9 * 60 + 15, 15 * 60 + 25


ALERT_KINDS = list(INDICES) + ["STOCKS"]


def alert_indices():
    got = load_settings().get("alert_indices")
    return [n for n in (got if isinstance(got, list) else ALERT_KINDS) if n in ALERT_KINDS]


def alert_history():
    try:
        return json.loads(ALERT_FILE.read_text())
    except (OSError, ValueError):
        return []


def record_alert(name, a, sent):
    with ALERT_LOCK:
        h = alert_history()
        h.insert(0, {"at": datetime.now(IST).strftime("%d %b %H:%M"), "index": name, "kind": a["kind"],
                     "title": a["title"], "body": a["body"], "detail": a.get("detail"), "sent": sent})
        ALERT_FILE.write_text(json.dumps(h[:60]))


def snapshot(name, day, minute):
    """One closed 5-minute candle of `name`: chain now -> watcher -> alerts."""
    spec = INDICES[name]
    exps = expiries(name)
    if not exps:
        return
    d = chain_call("/optionchain", {"UnderlyingScrip": int(spec["sid"]), "UnderlyingSeg": "IDX_I", "Expiry": exps[0]})
    chain = (d or {}).get("data") or {}
    spot = float(chain.get("last_price") or 0)
    if not spot or not chain.get("oc"):
        raise ValueError(f"no option chain for {name} {exps[0]}")
    PAPER.close_stale(day.isoformat())
    PAPER_SELL.close_stale(day.isoformat())
    alerts = WATCH[name].on_bar(day, minute, spot, livewatch.slim_chain(chain, spot, spec["step"]), exps[0], lot(name))
    if LEGACY_INDEX:                                          # the old wall / trend setups (kept for their tests only)
        for a in alerts:
            emit(name, a)
        PAPER.mark(name, WATCH[name].trades)
    try:
        day_step(name, day, minute, exps, chain)              # the index day setup (daysetup.py): option buying
    except Exception as e:                                    # noqa: BLE001 - never stop the watcher
        WATCH_STATE["error"] = f"{datetime.now(IST):%H:%M} {name} setup: {e}"
        print("Day setup:", e, flush=True)
    try:
        sell_step(name, day, minute)                          # the short strangle (optionsell.py): option selling
    except Exception as e:                                    # noqa: BLE001
        WATCH_STATE["error"] = f"{datetime.now(IST):%H:%M} {name} selling: {e}"
        print("Selling:", e, flush=True)
    try:
        sweep_step(name, day, minute, exps, chain, spot)      # liquidity sweep on the futures' order flow: option buying
    except Exception as e:                                    # noqa: BLE001
        WATCH_STATE["error"] = f"{datetime.now(IST):%H:%M} {name} sweep: {e}"
        print("Sweep:", e, flush=True)
    for key, BK in (("index", PAPER), ("selling", PAPER_SELL)):
        line = BK.enforce_day_limit()                         # the 2% daily loss rule, on the fresh marks
        if line:
            title, body = f"{BOOK_LABEL[key]}: daily loss limit hit", "Everything closed. No new trades today."
            PUSH.send(title, body, tag=f"daylimit-{key}", url="/?tab=pos")
            record_alert(name, {"kind": "limit", "title": title, "body": body, "detail": line}, bool(PUSH.subs))
    try:
        btst_step(name, day, minute)                          # the overnight setup: checklist, entry at 15:20, exit next morning
    except Exception as e:                                    # noqa: BLE001 - never stop the intraday alerts
        WATCH_STATE["error"] = f"{datetime.now(IST):%H:%M} {name} BTST: {e}"
        print("BTST:", e, flush=True)


# ── The index day setup (daysetup.py) ─────────────────────────────────────────────────────────
LEGACY_INDEX = False                 # True brings back the old index setups and BTST entries (the owner replaced them)
DESK = {n: daysetup.Desk(n, str(DATA / "live"), s["step"]) for n, s in INDICES.items()}
_idx5, _idx5_lock = {}, threading.Lock()


def index_candles(name, day, minute):
    """{date: [(m, o, h, l, c)]}: about a month of the index's 5-minute candles up to the one at `minute`,
    read from Dhan once per candle."""
    with _idx5_lock:
        hit = _idx5.get(name)
        if hit and hit[0] == (day, minute):
            return hit[1]
        body = videotest.request_body(INDICES[name]["sid"], day - timedelta(days=30), day)
        rows = videotest.parse(dhan_post("/charts/intraday", body))
        days = daysetup.group(rows)
        if day in days:
            days[day] = [b for b in days[day] if b[0] <= minute]
        _idx5[name] = ((day, minute), days)
        return days


def setup_expiry(name, day, exps=None):
    """The option bought: the nearest expiry that isn't today (on expiry day, the next one)."""
    return next((e for e in (exps or expiries(name)) if e > day.isoformat()), None)


def day_step(name, day, minute, exps, chain=None):
    """After each 5-minute candle: the setup on the index candles, its option bought or sold on paper and on the phone."""
    if demo():
        return                                                # no index candles without Dhan keys
    days = index_candles(name, day, minute)
    hist, prev_close, bars = daysetup.split(days, day)
    if not bars or bars[-1][0] != minute:
        return                                                # Dhan hasn't got this candle yet: next time
    exp = setup_expiry(name, day, exps)
    near = exps[0] if exps else None

    def quote(e, k, kind):
        if e == near and chain:                               # the chain already read for this candle
            row = next((r for kk, r in (chain.get("oc") or {}).items() if abs(float(kk) - k) < 1e-6), None)
            px = float(((row or {}).get(kind.lower()) or {}).get("last_price") or 0)
            if px:
                return px
        return chain_quote(name, e, k, kind)[0]
    alerts, marks = DESK[name].on_candle(day, hist, prev_close, bars, exp, lot(name), quote, optionlab.display(name),
                                         optionbacktest.costs)
    for a in alerts:
        emit(name, a)
    PAPER.mark(name, marks)


SELL_DESK = {n: optionsell.Desk(n, str(DATA / "live"), s["step"]) for n, s in INDICES.items()}


def sell_context(name, day, minute):
    """The selling rules' inputs: the noise area from a month of index candles, yesterday's close, realised volatility."""
    days = index_candles(name, day, minute)
    hist, prev_close, bars = daysetup.split(days, day)
    if not bars:
        return None
    return optionsell.context(hist, prev_close, bars[0][1], optionlab.realised_vol(daily_closes(name)), events.entry_block(day))


def sell_step(name, day, minute):
    """After each 5-minute candle: the short strangle on today's bars and chains, on the selling paper account."""
    if demo():
        return
    w = WATCH[name]
    with w.lock:
        bars, exp = list(w.bars), w.expiry
    if not bars or not exp or bars[-1][0] != minute:
        return
    ctx = sell_context(name, day, minute)
    if not ctx:
        return
    alerts, marks = SELL_DESK[name].on_bar(day, bars, exp, lot(name), ctx, optionlab.display(name), PAPER_SELL.equity())
    for a in alerts:
        emit(name, a)
    PAPER_SELL.mark(name, marks)


SWEEP_DESK = {n: flowsweep.Desk(n, str(DATA / "live"), s["step"]) for n, s in INDICES.items()}


def flow_sweeps(name, f, now):
    """The day's liquidity-sweep trades on one Flow, from the candles closed by minute `now`."""
    c5 = [c for c in f.view(5)["candles"] if c["t"] + 5 <= now]
    c1 = [c for c in f.view(1)["candles"] if c["t"] + 1 <= now]
    prev = flowsweep.prev_levels(f.folder, name, f.day) if f.day else None
    return flowsweep.scan(c5, c1, prev, flowsweep.SPEC[name]), prev


def sweep_step(name, day, minute, exps, chain, spot):
    """After each 5-minute candle: sweeps on the futures' footprint, the index option bought on paper and on the phone."""
    if demo() or not OF_ON or FLOW[name].day != day.isoformat():
        return                                                # no live order flow today: nothing to read
    trades, _ = flow_sweeps(name, FLOW[name], minute + 5)
    exp, near = setup_expiry(name, day, exps), exps[0] if exps else None

    def quote(e, k, kind):
        if e == near and chain:
            row = next((r for kk, r in (chain.get("oc") or {}).items() if abs(float(kk) - k) < 1e-6), None)
            px = float(((row or {}).get(kind.lower()) or {}).get("last_price") or 0)
            if px:
                return px
        return chain_quote(name, e, k, kind)[0]
    alerts, marks = SWEEP_DESK[name].on_candle(day, trades, minute + 5, spot, exp, lot(name), quote, optionlab.display(name),
                                               optionbacktest.costs)
    for a in alerts:
        emit(name, a)
    PAPER.mark(name, marks)


def emit(name, a):
    """One alert: the paper account takes it, the phones get it, the history keeps it."""
    t = a["trade"]
    BK = PAPER_SELL if a.get("book") == "selling" else PAPER
    line = BK.on_alert(name, a, lot(name))                   # the pretend account takes the same trade
    did = BK.last
    detail = f"{a['title']}. {a['body']}" + (f" {line}" if line else "")
    if not did:                                               # the account didn't trade it: kept in the history, no ping
        record_alert(name, dict(a, title=f"Not taken: {a['title']}", body=line or "", detail=detail), False)
        print(f"Signal {name} (not traded): {a['title']}", flush=True)
        return
    t, label = a["trade"], optionlab.display(name)
    title = paper.action_text(did, label)
    if a["kind"] == "entry" and a.get("push"):
        body = a["push"]                                          # entry, stop-loss and target in the notification
    elif a["kind"] == "entry" and BK is PAPER_SELL:
        body = f"Stop: premium ₹{t['sl']:,.1f} or a breakout · Target open (15:15)"
    elif a["kind"] == "entry":
        body = f"Stop {label} {t['sl']:,} (fixed) · Target open"
    else:
        body = a["title"].rsplit(": ", 1)[-1].capitalize()        # "Stopped out", "Trend broken", "Closed at 15:15"
        if t.get("read"):
            body += f": {t['read']}"                              # what the chart or the sellers showed
    on = name in alert_indices()
    if on:
        PUSH.send(title, body, tag=f"{name}-{t['setup']}-{t['date']}-{t['in']}", url="/?tab=pos")
    record_alert(name, {"kind": a["kind"], "title": title, "body": body, "detail": detail}, on and bool(PUSH.subs))
    print(f"Alert {name}: {title}", flush=True)


# ── BTST / STBT (overnight) ───────────────────────────────────────────────────────────────────
BTST_FILE = DATA / "btst.json"
BTST_LOCK = threading.Lock()


def btst_load():
    try:
        st = json.loads(BTST_FILE.read_text())
    except (OSError, ValueError):
        st = {}
    return {"open": st.get("open") or {}, "today": st.get("today") or {}, "history": st.get("history") or []}


def btst_save(st):
    tmp = BTST_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(st))
    os.replace(tmp, BTST_FILE)


def prev_day_hlc(name, day):
    """Yesterday's high, low and close: from the watcher's saved bars, else Dhan's daily candles."""
    folder, pre = DATA / "live", f"live-{name}-"
    for f in sorted(folder.glob(pre + "*.json"), reverse=True) if folder.exists() else []:
        if f.stem[len(pre):] < day.isoformat():
            try:
                c = [b[1] for b in json.loads(f.read_text())["bars"]]
            except (OSError, ValueError, KeyError):
                continue
            if c:
                return {"high": max(c), "low": min(c), "close": c[-1]}
    try:
        d = dhan_post("/charts/historical", {"securityId": INDICES[name]["sid"], "exchangeSegment": "IDX_I", "instrument": "INDEX",
                                            "expiryCode": 0, "oi": False, "fromDate": (day - timedelta(days=10)).isoformat(),
                                            "toDate": day.isoformat()})
        rows = [(datetime.fromtimestamp(t, IST).date(), h, lo, c) for t, h, lo, c in
                zip(d["timestamp"], d["high"], d["low"], d["close"])]
        rows = [r for r in rows if r[0] < day]
        return {"high": rows[-1][1], "low": rows[-1][2], "close": rows[-1][3]} if rows else None
    except (DhanError, KeyError, TypeError, IndexError):
        return None


def btst_expiry(name, day):
    """The nearest expiry at least btst.MIN_DAYS calendar days away (NIFTY on Monday: next week's)."""
    for e in expiries(name):
        if (date.fromisoformat(e) - day).days >= btst.MIN_DAYS:
            return e
    return None


def chain_quote(name, expiry, strike, kind):
    """(option price, index price, option IV) from that expiry's chain."""
    d = chain_call("/optionchain", {"UnderlyingScrip": int(INDICES[name]["sid"]), "UnderlyingSeg": "IDX_I", "Expiry": expiry})
    ch = (d or {}).get("data") or {}
    spot = float(ch.get("last_price") or 0)
    for k, row in (ch.get("oc") or {}).items():
        try:
            if abs(float(k) - strike) < 1e-6:
                o = (row or {}).get(kind.lower()) or {}
                return float(o.get("last_price") or 0) or None, spot or None, float(o.get("implied_volatility") or 0) or None
        except ValueError:
            continue
    return None, spot or None, None


def btst_entry_alert(name, pos):
    label, up = optionlab.display(name), pos["kind"] == "CE"
    t = {"date": pos["date"], "setup": "btst" if up else "stbt", "in": btst.hhmm(btst.DECIDE), "m_in": btst.DECIDE,
         "leg": f"BUY {int(pos['strike'])} {pos['kind']}", "px_in": pos["px_in"], "sl": round(btst.stop_level(pos)),
         "target": None, "risk_lot": pos["risk_lot"]}
    exp = datetime.strptime(pos["expiry"], "%Y-%m-%d").strftime("%d %b")
    return {"kind": "entry", "trade": t,
            "title": f"{label} · {'BTST' if up else 'STBT'} · {t['leg']} @ ₹{pos['px_in']:.1f}",
            "body": f"{'Strong' if up else 'Weak'} close at {pos['index_in']:,.0f}, the option sellers backing it. Held overnight "
                    f"(expiry {exp}). Fixed stop: a 5-min close {'below' if up else 'above'} {btst.stop_level(pos):,.0f}. "
                    f"Target open: otherwise held to 15:15 tomorrow. "
                    f"Risk on a normal overnight gap about ₹{pos['risk_lot']:,} a lot."}


def btst_exit_alert(name, t):
    label = optionlab.display(name)
    net = t["net"]
    return {"kind": "exit", "trade": t,
            "title": f"{label} · {'BTST' if t['setup'] == 'btst' else 'STBT'} {t['leg'].replace('BUY ', '')}: {t['why']}",
            "body": f"Out at ₹{t['px_out']:.1f} ({label} {t['nifty_out']:,.0f}) at {btst.hhmm(t['m_out'] + 5)}. "
                    f"{'+' if net > 0 else '−'}₹{abs(net):,} a lot after costs (bought yesterday 15:20 at ₹{t['px_in']:.1f})."}


def btst_step(name, day, minute):
    """After each 5-minute candle: next morning's exit of an open BTST/STBT, and from 14:15 today's checklist,
    final on the 15:15 candle (entry at its 15:20 close)."""
    spec, today = INDICES[name], day.isoformat()
    with BTST_LOCK:
        st, changed = btst_load(), False
        pos = st["open"].get(name)
        if pos and pos["date"] < today and minute >= btst.FIRST:
            px, spot, _ = chain_quote(name, pos["expiry"], pos["strike"], pos["kind"])
            if px and spot:
                first = pos.get("morning") != today
                pos["morning"] = today
                w = WATCH[name]
                with w.lock:                                  # today's 5-minute closes and chains, read after entry
                    today_bars = [b for b in w.bars if btst.FIRST <= b[0] <= minute] if w.day == day else []
                closes = [pos["index_in"]] + [b[1] for b in today_bars]
                oi = [pos.get("oi_in")] + [exitread.near_oi(b[2], pos["strike"], spec["step"]) for b in today_bars]
                why = btst.exit_check(pos, minute, spot, px, first, closes, oi)
                if why:
                    t = btst.record(pos, pos["date"], today, minute, spot, px, why, lot(name))
                    emit(name, btst_exit_alert(name, t))
                    st["history"].insert(0, dict(t, index=name))
                    del st["history"][100:]
                    del st["open"][name]
                else:
                    PAPER.mark(name, [dict(btst_entry_alert(name, pos)["trade"], open=True, px_out=px)])
                changed = True
        if btst.OI_FROM <= minute <= btst.DECIDE:
            w = WATCH[name]
            with w.lock:
                bars, exp0 = list(w.bars), w.expiry
            at = next((b for b in bars if b[0] >= optionbacktest.LEVELS_AT), None)
            if at and exp0:
                lv = optionbacktest.levels(at[1], at[2], optionbacktest.t_years(day, at[0], date.fromisoformat(exp0)), spec["step"])
                exp = btst_expiry(name, day)
                edays = (date.fromisoformat(exp) - day).days if exp else None
                ev = btst.evaluate(bars, prev_day_hlc(name, day), lv, edays, optionlab.realised_vol(daily_closes(name)),
                                   day.weekday(), None, spec["step"], events.overnight_risk(day))
                if ev:
                    st["today"][name] = dict(ev, date=today, expiry=exp)
                    changed = True
                    if LEGACY_INDEX and minute == btst.DECIDE and ev["signal"] and name not in st["open"]:
                        kind = ev["signal"]
                        k = optionbacktest._strike_for(ev["spot"], kind, spec["step"])
                        px, _, iv = chain_quote(name, exp, k, kind)
                        pos = btst.plan(kind, ev["spot"], iv or ev["iv"], edays, lot(name), spec["step"], px=px, sd=ev["sd"])
                        pos.update(date=today, expiry=exp, oi_in=exitread.near_oi(bars[-1][2], pos["strike"], spec["step"]))
                        st["open"][name] = pos
                        emit(name, btst_entry_alert(name, pos))
        if changed:
            btst_save(st)


def watch_loop():
    """Just after each 5-minute candle closes (20 s past 9:20, 9:25 … 15:30, Mon–Fri), snapshot both indices.
    Holidays cost nothing: the price doesn't move, so no setup can fire."""
    done = set()
    while True:
        time.sleep(5)
        if demo():
            continue
        now = datetime.now(IST)
        if now.weekday() >= 5:
            continue
        mins = now.hour * 60 + now.minute
        edge = mins - mins % 5
        if mins == edge and now.second < 20:
            continue                                          # give Dhan a moment after the close
        candle = edge - 5
        if not FIRST_CANDLE <= candle <= LAST_CANDLE or (now.date(), candle) in done:
            continue
        done.add((now.date(), candle))
        for name in INDICES:
            try:
                snapshot(name, now.date(), candle)
                WATCH_STATE.update(last=now.strftime("%H:%M:%S"), error=None)
            except Exception as e:                            # noqa: BLE001 - try again next candle
                WATCH_STATE["error"] = f"{now:%H:%M} {name}: {e}"
                print("Watch:", WATCH_STATE["error"], flush=True)


def watch_summary():
    """What the live watcher has done today, per index, for the Paper account tab."""
    out = {}
    for n, w in WATCH.items():
        st = w.state()
        out[n] = {"bars": st["bars"], "last": st["last"], "spot": st["spot"], "walls": st["walls"],
                  "trades": len(st["trades"]), "open": sum(1 for t in st["trades"] if t.get("open"))}
    return {"indices": out, "last_check": WATCH_STATE["last"], "error": WATCH_STATE["error"]}


def market_now():
    now = datetime.now(IST)
    m = now.hour * 60 + now.minute
    return now.weekday() < 5 and 9 * 60 + 15 <= m <= 15 * 60 + 30


# ── Order flow (live footprint of the near-month futures) ─────────────────────────────────────
FEED_URL = "wss://api-feed.dhan.co"
OF_ON = os.environ.get("OPT_ORDERFLOW", "1") != "0"
FLOW = {n: orderflow.Flow(n, lot(n), DATA / "orderflow") for n in INDICES}
_flow_demo = {}


def _of_creds():
    cid, tok, _ = keys()
    return (cid, tok) if tok and not FORCE_DEMO else None


def _of_quote(key, fields):
    for n, (sid, _) in list(FUT_IDS.items()):
        if key == f"NSE_FNO:{sid}":
            FLOW[n].on_tick(fields, time.time())


OF_STREAM = stream.Stream(FEED_URL, _of_creds, _of_quote, enabled=False)


def orderflow_loop():
    """One extra connection to Dhan's live feed (Dhan allows 5 an account), open only from 9:00 to 15:35 on
    weekdays, with the two near-month futures in full mode (price, volume, 5-level book)."""
    threading.Thread(target=OF_STREAM.run, daemon=True).start()
    while True:
        on = OF_ON and not demo() and bool(FUT_IDS) and orderflow.session_open(datetime.now(IST))
        OF_STREAM.set_keys({f"NSE_FNO:{sid}" for sid, _ in FUT_IDS.values()} if on else set())
        OF_STREAM.enabled = on
        if not on and OF_STREAM.connected:
            OF_STREAM._drop()
            for f in FLOW.values():
                f.save()
        for n, f in FLOW.items():
            f.lot = lot(n)
        time.sleep(20)


def orderflow_view(name, tf, row, last):
    if demo():
        if name not in _flow_demo:
            _flow_demo[name] = orderflow.demo_flow(name, lot(name), INDICES[name]["demo_spot"], sweep=True)
        v = _flow_demo[name].view(tf, row, last)
        v["sweeps"], v["prev"] = flow_sweeps(name, _flow_demo[name], orderflow.CLOSE)
        v.update(live=False, feed="Demo data: a made-up session (no Dhan keys, or demo mode)", future=None)
        return v
    v = FLOW[name].view(tf, row, last)
    now = datetime.now(IST)
    v["sweeps"], v["prev"] = flow_sweeps(name, FLOW[name], now.hour * 60 + now.minute)
    sid, exp = FUT_IDS.get(name, (None, None))
    mode, why = OF_STREAM.mode()
    if not OF_ON:
        feed = "Order flow switched off on this server (OPT_ORDERFLOW=0)"
    elif not sid:
        feed = "Waiting for Dhan's instrument list to find the futures contract"
    elif not orderflow.session_open(datetime.now(IST)):
        feed = "Feed closed outside market hours (opens 9:00 on weekdays)"
    elif mode == "stream":
        feed = f"Live: {OF_STREAM.packets:,} packets from Dhan's feed"
    else:
        feed = why
    v.update(live=True, streaming=mode == "stream", feed=feed,
             future={"sid": sid, "expiry": exp} if sid else None)
    return v


# ── Web ───────────────────────────────────────────────────────────────────────────────────────
PUBLIC = {"/manifest.webmanifest": ("manifest.webmanifest", "application/manifest+json"),
          "/icon.svg": ("icon.svg", "image/svg+xml"), "/icon.png": ("icon.png", "image/png"),
          "/apple-touch-icon.png": ("icon.png", "image/png"), "/apple-touch-icon-precomposed.png": ("icon.png", "image/png"),
          "/sw.js": ("sw.js", "text/javascript")}


class Handler(BaseHTTPRequestHandler):
    server_version = "IndexOptionsLab"

    def log_message(self, fmt, *args):
        pass

    def send(self, code, body, ctype="application/json", headers=()):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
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

    def json_body(self, limit=10000):
        if not self.headers.get("Content-Type", "").startswith("application/json"):
            raise ValueError("JSON only")                     # other sites can't post JSON without asking first
        n = int(self.headers.get("Content-Length", 0))
        if n > limit:
            left = min(n, 40_000_000)                         # read it anyway (up to 40 MB) so the phone gets the
            while left > 0:                                   # message instead of a dropped connection
                chunk = self.rfile.read(min(left, 1 << 20))
                if not chunk:
                    break
                left -= len(chunk)
            raise ValueError("too big")
        body = json.loads(self.rfile.read(n) or b"{}")
        if not isinstance(body, dict):
            raise ValueError("bad body")
        return body

    def do_GET(self):
        url = urlparse(self.path)
        q = parse_qs(url.query)
        if url.path == "/healthz":
            return self.send(200, b"ok", "text/plain")
        if url.path in PUBLIC:                                # the home-screen app's files: needed before sign-in
            f, ctype = PUBLIC[url.path]
            return self.send(200, (HERE / "static" / f).read_bytes(), ctype)
        if not self.allowed():
            return self.send(403, {"error": "Only this computer can open the Options Lab."})
        name = (q.get("index") or ["NIFTY"])[0].upper()
        if name not in INDICES:
            name = "NIFTY"
        if url.path in ("/", "/index.html"):
            self.send(200, (HERE / "static" / "index.html").read_bytes(), "text/html; charset=utf-8")
        elif url.path == "/api/lab":
            self.send(200, lab(name, (q.get("expiry") or [None])[0]))
        elif url.path == "/api/backtest":
            self.send(200, backtest_state(name))
        elif url.path == "/api/videotest":
            self.send(200, videotest_state())
        elif url.path == "/api/daysetup":
            self.send(200, daysetup_state(name))
        elif url.path == "/api/btconfig":
            self.send(200, bt_config())
        elif url.path == "/api/ema5":
            self.send(200, ema5_state(name))
        elif url.path == "/api/custom":
            self.send(200, custom_view(name))
        elif url.path == "/api/videonotes":
            try:
                self.send(200, {"available": True, "items": video_notes_list()})
            except NotesError as e:
                self.send(200, {"available": False, "error": str(e), "items": []})
        elif url.path == "/api/signals":
            st = WATCH[name].state()
            st.update(live=not demo(), market=market_now(), alerts_on=name in alert_indices(),
                      watch=WATCH_STATE, history=[h for h in alert_history() if h["index"] == name][:20])
            self.send(200, st)
        elif url.path == "/api/push":
            self.send(200, {"available": PUSH.available(), "key": PUSH.public_key(),
                            "phones": [{"device": p.get("device"), "since": p.get("since"), "endpoint": p["endpoint"]}
                                       for p in PUSH.subs],
                            "indices": alert_indices(), "log": PUSH.log[-10:][::-1], "live": not demo()})
        elif url.path == "/api/btst":
            self.send(200, btst_view(name))
        elif url.path == "/api/quotes":
            legs = [x for x in (q.get("legs") or [""])[0].split(",") if x]
            exp = (q.get("expiry") or [""])[0]
            self.send(200, {"quotes": quotes(name, exp, legs), "live": not demo(), "market": market_now(),
                            "at": datetime.now(IST).strftime("%H:%M:%S")})
        elif url.path == "/api/paper":
            bk = (q.get("book") or ["index"])[0]
            BK = PAPER_SELL if bk == "selling" else PAPER
            self.send(200, dict(BK.report(), book="selling" if BK is PAPER_SELL else "index", live=not demo(),
                                market=market_now(), watch=watch_summary(),
                                selling={n: SELL_DESK[n].state(datetime.now(IST).date()) for n in INDICES} if BK is PAPER_SELL else None))
        elif url.path == "/api/selltest":
            self.send(200, selltest_state(name))
        elif url.path == "/api/positions":
            v = positions_view()
            if "day" not in v:
                v["day"] = day_book({k: b.report() for k, b in BOOKS.items()}, STOCK.view(), datetime.now(IST).date().isoformat())
            self.send(200, v)
        elif url.path == "/api/stocks":
            self.send(200, stocks_view())
        elif url.path == "/api/orderflow":
            try:
                tf, row, last = (int(float((q.get(k) or ["0"])[0])) for k in ("tf", "row", "last"))
            except ValueError:
                tf = row = last = 0
            self.send(200, orderflow_view(name, tf or 5, row or None, last or None))
        elif url.path == "/api/status":
            cid, _, src = keys()
            self.send(200, {"demo": demo(), "keys_from": src, "client_id": (cid[:2] + "…" + cid[-2:]) if cid else None,
                            "indices": {n: {"cycle": s["cycle"], "step": s["step"], "lot": lot(n), "lot_known": n in LOTS}
                                        for n, s in INDICES.items()}, "cloud": CLOUD})
        else:
            self.send(404, {"error": "not found"})

    def do_POST(self):
        path = urlparse(self.path).path
        if path == "/api/custom/upload" and self.headers.get("Content-Type", "").startswith("application/octet-stream"):
            # a piece of a PDF as plain bytes, straight from the file (light on the phone's memory). Other sites can't
            # send this type without asking first, like JSON.
            if not self.allowed():
                return self.send(403, {"error": "Only this computer can open the Options Lab."})
            n = int(self.headers.get("Content-Length", 0))
            if n > 900_000:
                return self.send(400, {"error": "Bad piece."})
            q = {k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()}
            code, out = upload_part(q, self.rfile.read(n))
            return self.send(code, out)
        try:
            body = self.json_body(22_000_000 if path == "/api/custom/read" else 900_000 if path == "/api/custom/upload"
                                  else 60000 if path == "/api/custom" else 10000)
        except ValueError:
            return self.send(400, {"error": "Bad request (or the file is too big: at most 15 MB)."})
        if not self.allowed():
            return self.send(403, {"error": "Only this computer can open the Options Lab."})
        if path == "/api/backtest":
            name = str(body.get("index") or "NIFTY").upper()
            if name not in INDICES:
                return self.send(400, {"error": "Unknown index."})
            with _bt_lock:
                if any_running():
                    return self.send(409, {"error": "A backtest is already running."})
                sessions = max(20, min(int(body.get("sessions") or 200), 400))
                BT[name].update(running=True, error=None, done=0, total=0, step="Starting")
            threading.Thread(target=backtest_job, args=(name, sessions), daemon=True).start()
            return self.send(200, {"ok": True})
        if path == "/api/selltest":
            name = str(body.get("index") or "NIFTY").upper()
            if name not in INDICES:
                return self.send(400, {"error": "Unknown index."})
            with _bt_lock:
                if any_running():
                    return self.send(409, {"error": "A backtest is already running."})
                sessions = max(40, min(int(body.get("sessions") or 250), 400))
                SELLT[name].update(running=True, error=None, done=0, total=0, step="Starting")
            threading.Thread(target=selltest_job, args=(name, sessions), daemon=True).start()
            return self.send(200, {"ok": True})
        if path == "/api/daysetup":
            name = str(body.get("index") or "NIFTY").upper()
            if name not in INDICES:
                return self.send(400, {"error": "Unknown index."})
            with _bt_lock:
                if any_running():
                    return self.send(409, {"error": "A backtest is already running."})
                sessions = max(60, min(int(body.get("sessions") or 500), 1200))
                DS[name].update(running=True, error=None, done=0, total=0, step="Starting")
            threading.Thread(target=daysetup_job, args=(name, sessions), daemon=True).start()
            return self.send(200, {"ok": True})
        if path == "/api/btconfig":
            with _bt_lock:
                code, out = bt_change(body)
            return self.send(code, out)
        if path == "/api/custom":
            name = str(body.get("index") or "NIFTY").upper()
            if name not in INDICES:
                return self.send(400, {"error": "Unknown index."})
            if body.get("action") == "run_stocks":
                sid = str(body.get("id") or "")
                row = next((x for x in strategies() if x["id"] == sid), None)
                if not row:
                    return self.send(400, {"error": "Unknown strategy."})
                syms, err = clean_symbols(body.get("symbols"))
                if err:
                    return self.send(400, {"error": err})
                try:
                    capital = float(body.get("capital") or 100000)
                except (TypeError, ValueError):
                    capital = 0
                if not 1000 <= capital <= 1e8:
                    return self.send(400, {"error": "Money a trade: between ₹1,000 and ₹10 crore."})
                with _bt_lock:
                    if any_running():
                        return self.send(409, {"error": "A backtest is already running."})
                    sessions = max(20, min(int(body.get("sessions") or 250), 1200))
                    CU[(sid, STOCKS_KEY)] = {"running": True, "step": "Starting", "done": 0, "total": 0, "error": None,
                                             "report": None}
                save_settings(cu_stocks=", ".join(syms), cu_capital=round(capital))
                threading.Thread(target=custom_stock_job, args=(sid, custom.clean(row)[0], syms, round(capital), sessions),
                                 daemon=True).start()
                return self.send(200, {"ok": True})
            if body.get("action") == "run":
                sid = str(body.get("id") or "")
                row = next((x for x in strategies() if x["id"] == sid), None)
                if not row:
                    return self.send(400, {"error": "Unknown strategy."})
                with _bt_lock:
                    if any_running():
                        return self.send(409, {"error": "A backtest is already running."})
                    sessions = max(20, min(int(body.get("sessions") or 250), 1200))
                    CU[(sid, name)] = {"running": True, "step": "Starting", "done": 0, "total": 0, "error": None,
                                       "report": None}
                threading.Thread(target=custom_job, args=(sid, name, custom.clean(row)[0], sessions), daemon=True).start()
                return self.send(200, {"ok": True})
            with _bt_lock:
                code, out = custom_change(body, name)
            return self.send(code, out)
        if path == "/api/custom/upload":
            code, out = upload_part(body)
            return self.send(code, out)
        if path == "/api/custom/read":
            text = str(body.get("text") or "")[:20000]
            filename = os.path.basename(str(body.get("filename") or ""))[:120]
            pdf, notes, source = None, "", ""
            if body.get("video"):                             # notes from the Video Notes app
                try:
                    title, notes = video_notes_text(body["video"])
                except NotesError as e:
                    return self.send(400, {"error": str(e)})
                filename, source = title[:120], "Video Notes: " + title
            elif body.get("pdf") or body.get("upload"):
                if body.get("upload"):                        # sent in pieces (/api/custom/upload)
                    pdf, err = upload_take(str(body["upload"]))
                    if err:
                        return self.send(400, {"error": err})
                else:
                    try:
                        pdf = base64.b64decode(str(body["pdf"]), validate=False)
                    except ValueError:
                        return self.send(400, {"error": "The file couldn't be read."})
                err = pdfread.pdf_ok(pdf)
                if err:
                    return self.send(400, {"error": err})
            elif len(text.strip()) < 20:
                return self.send(400, {"error": "Choose a PDF, or describe the setup in a few sentences."})
            if not claude_key()[0]:
                return self.send(400, {"error": "Add a Claude API key first (the 🔑 button)."})
            if READ["running"]:
                return self.send(409, {"error": "Claude is already reading a document."})
            READ.update(running=True, step="Sending to Claude", error=None, result=None, file=filename or None,
                        started=time.time())
            threading.Thread(target=read_job, args=(pdf, text, filename, notes, source), daemon=True).start()
            return self.send(200, {"ok": True})
        if path == "/api/ema5":
            name = str(body.get("index") or "NIFTY").upper()
            if name not in INDICES:
                return self.send(400, {"error": "Unknown index."})
            with _bt_lock:
                if any_running():
                    return self.send(409, {"error": "A backtest is already running."})
                sessions = max(60, min(int(body.get("sessions") or 500), 1200))
                EM[name].update(running=True, error=None, done=0, total=0, step="Starting")
            threading.Thread(target=ema5_job, args=(name, sessions), daemon=True).start()
            return self.send(200, {"ok": True})
        if path == "/api/videotest":
            with _bt_lock:
                if any_running():
                    return self.send(409, {"error": "A backtest is already running."})
                sessions = max(60, min(int(body.get("sessions") or 500), 1200))
                VT.update(running=True, error=None, done=0, total=0, step="Starting")
            threading.Thread(target=videotest_job, args=(sessions,), daemon=True).start()
            return self.send(200, {"ok": True})
        if path == "/api/push/subscribe":
            err = PUSH.subscribe(body.get("subscription"), body.get("device") or "")
            if err:
                return self.send(400, {"error": err})
            PUSH.send("Options Lab alerts are on", "You'll get a notification when a NIFTY or BANK NIFTY plan enters "
                      "or exits a trade, in market hours.", tag="welcome")
            return self.send(200, {"ok": True})
        if path == "/api/push/unsubscribe":
            PUSH.unsubscribe(str(body.get("endpoint") or ""))
            return self.send(200, {"ok": True})
        if path == "/api/push/test":
            if not PUSH.subs:
                return self.send(400, {"error": "No phone has notifications on yet."})
            PUSH.send("BANK NIFTY · test alert", "This is how a trade alert looks. Real ones come in market hours.", tag="test")
            return self.send(200, {"ok": True})
        if path == "/api/push/indices":
            got = [n for n in (body.get("indices") or []) if n in ALERT_KINDS]
            save_settings(alert_indices=got)
            return self.send(200, {"ok": True, "indices": got})
        if path == "/api/paper/deposit":
            book = BOOKS.get(str(body.get("book") or "index"))
            try:
                amt = float(body.get("amount"))
            except (TypeError, ValueError):
                return self.send(400, {"error": "Enter an amount in rupees."})
            if not book or not 1000 <= amt <= 1e9:
                return self.send(400, {"error": "Add between ₹1,000 and ₹100 crore."})
            book.deposit(amt, f"Added ₹{amt:,.0f}")
            return self.send(200, dict(book.report(), live=not demo(), market=market_now()))
        if path in ("/api/paper/reset", "/api/paper/settings"):
            num = lambda k: float(body[k]) if body.get(k) not in (None, "") else None
            try:
                risk = num("risk_pct")
                mx = int(body["max_lots"]) if body.get("max_lots") not in (None, "") else None
                cap = num("capital")
                dep, dl = num("deploy_pct"), num("day_loss_pct")
                ixs = [n for n in body["indices"] if n in INDICES] if isinstance(body.get("indices"), list) else None
            except (TypeError, ValueError):
                return self.send(400, {"error": "Numbers only, please."})
            if dep is not None and not 10 <= dep <= 100:
                return self.send(400, {"error": "Capital to use must be between 10% and 100%."})
            if dl is not None and not 0.25 <= dl <= 10:
                return self.send(400, {"error": "Max loss a day must be between 0.25% and 10%."})
            if risk is not None and not 0.1 <= risk <= 10:
                return self.send(400, {"error": "Risk per trade must be between 0.1% and 10%."})
            if mx is not None and not 1 <= mx <= 200:
                return self.send(400, {"error": "Max lots must be between 1 and 200."})
            book = BOOKS.get(str(body.get("book") or "index"))
            if not book:
                return self.send(400, {"error": "Unknown account."})
            if book not in (PAPER, PAPER_SELL):
                ixs = None                                        # the stock books take any symbol
                if mx is not None and book is PAPER_EQ:
                    mx = None                                     # shares are sized by risk and margin
            if path.endswith("reset"):
                if cap is None or not 10000 <= cap <= 1e9:
                    return self.send(400, {"error": "Starting money must be between ₹10,000 and ₹100 crore."})
                with book.lock:
                    book.reset(cap, risk, mx, ixs)
            else:
                book.settings(risk, mx, ixs, dep, dl)
            return self.send(200, dict(book.report(), book=next(k for k, b in BOOKS.items() if b is book),
                                       live=not demo(), market=market_now()))
        if path == "/api/keys":
            if CLOUD:                                         # open to the web: nobody may swap the Dhan keys from it
                return self.send(403, {"error": "On the server the Options Lab uses Meridian's Dhan keys. "
                                                "Keys can only be changed in Meridian."})
            cid, tok = str(body.get("client_id", "")).strip(), str(body.get("access_token", "")).strip()
            if not cid and not tok:                           # forget this app's keys: use Meridian's again
                save_settings(client_id=None, access_token=None)
            elif not cid.isdigit() or len(tok) < 20 or any(c.isspace() for c in tok):
                return self.send(400, {"error": "That doesn't look like a Dhan client ID and access token."})
            else:
                save_settings(client_id=cid, access_token=tok)
            with _cache_lock:
                _cache.clear()
            return self.send(200, {"ok": True})
        self.send(404, {"error": "not found"})


def main():
    if not FORCE_DEMO:
        threading.Thread(target=lots_loop, daemon=True).start()
        threading.Thread(target=orderflow_loop, daemon=True).start()
    threading.Thread(target=watch_loop, daemon=True).start()
    threading.Thread(target=stocks_loop, daemon=True).start()
    try:
        srv = ThreadingHTTPServer((HOST, PORT), Handler)
    except OSError as e:
        print(f"Can't listen on {HOST}:{PORT}: {e}")
        sys.exit(1)
    cid, _, src = keys()
    print(f"Index Options Lab on http://{HOST}:{PORT}  ({'demo data' if demo() else 'Dhan keys from ' + src})", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
