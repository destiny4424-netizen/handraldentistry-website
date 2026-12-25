"""Meridian (formerly OrderBlock Scanner): scans NSE F&O stocks with the Dhan API, finds order
blocks and liquidity, and serves a live ranked dashboard.

Run:  python app.py        (needs Python 3.9+, no extra packages)
Keys: put DHAN_CLIENT_ID and DHAN_ACCESS_TOKEN in a .env file next to this one.
      With no keys it starts in DEMO mode with made-up prices.
"""
import base64
import csv
import hashlib
import hmac
import io
import json
import secrets
import signal
import socket
import struct
import zlib
from http.cookies import SimpleCookie
import os
import pickle
import random
import re
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

import analysis
import backtest
import breakout
import bullion
import bnf
import bhav
import cas
import discipline
import earnings
import notify
import dhanpace
import outlook
import pulse
import entryretest as retest                # (not "retest": the trading desk has its own retest.py)
import swing
import events
import gex
import intraday
import journal
import market
import options
import orb
import picks
import pivots
import risk
import trades

HERE = Path(__file__).resolve().parent
IST = timezone(timedelta(hours=5, minutes=30))
API = "https://api.dhan.co/v2"
SCRIP_MASTER = "https://images.dhan.co/api-data/api-scrip-master.csv"
VERSION = "1 Dec · watchdog keeps the scans coming; NSE test stocks skipped"


def load_env():
    env = {}
    path = HERE / ".env"
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                v = v.split(" #", 1)[0].split("\t#", 1)[0]     # drop trailing notes
                env[k.strip()] = v.strip().strip('"').strip("'")
    for k in list(env):
        env[k] = os.environ.get(k, env[k])
    return env


ENV = load_env()
# On the droplet (installed by _scanner/deploy/install.sh) the scanner sits behind Caddy
# with HTTPS, and every visitor, phone or PC, signs in with the scanner password.
CLOUD = os.environ.get("OBS_CLOUD") == "1"
PASSWORD = os.environ.get("OBS_PASSWORD", "")
PUBLIC_URL = os.environ.get("OBS_PUBLIC_URL", "")

# Saved settings (Dhan keys, phone PIN) live outside the app folder, so they survive
# deleting the folder or unzipping a new version: %APPDATA%\OrderBlockScanner on Windows.
SETTINGS_DIR = Path(os.environ.get("OBS_SETTINGS_DIR") or
                    (Path(os.environ["APPDATA"]) / "OrderBlockScanner" if os.environ.get("APPDATA")
                     else Path.home() / ".orderblock-scanner"))
SETTINGS_FILE = SETTINGS_DIR / "settings.json"
SETTINGS_LOCK = threading.Lock()


def load_settings():
    try:
        return json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_settings(**changes):
    with SETTINGS_LOCK:
        data = load_settings()
        data.update(changes)
        data = {k: v for k, v in data.items() if v is not None}
        SETTINGS_DIR.mkdir(parents=True, exist_ok=True)
        tmp = SETTINGS_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        try:
            os.chmod(tmp, 0o600)                      # holds the Dhan token: owner only
        except OSError:
            pass
        os.replace(tmp, SETTINGS_FILE)
        SETTINGS.clear()
        SETTINGS.update(data)


SETTINGS = load_settings()
_env_id = ENV.get("DHAN_CLIENT_ID", os.environ.get("DHAN_CLIENT_ID", ""))
_env_tok = ENV.get("DHAN_ACCESS_TOKEN", os.environ.get("DHAN_ACCESS_TOKEN", ""))
if _env_id and _env_tok and not SETTINGS.get("access_token"):
    try:                                               # move keys from an old .env into saved settings
        save_settings(client_id=_env_id, access_token=_env_tok,
                      saved_at=datetime.now(IST).strftime("%d %b %Y %H:%M"))
    except OSError:
        pass
CLIENT_ID = SETTINGS.get("client_id") or _env_id
TOKEN = SETTINGS.get("access_token") or _env_tok
DEMO = not (CLIENT_ID and TOKEN) or ENV.get("DEMO", "").lower() in ("1", "true", "yes")
TIMEFRAME = ENV.get("TIMEFRAME", "5")                  # 1, 5, 15, 25 or 60 minutes
SCAN_EVERY = int(ENV.get("SCAN_EVERY_MIN", "15"))     # auto-scan, right after each 15-min candle closes
BREAKOUT_TF = int(ENV.get("BREAKOUT_TF", "15"))        # HTF key level breakout candles
DAYS = int(ENV.get("DAYS", "5"))                       # calendar days of candles
SWING = int(ENV.get("SWING", "3"))
TOP_N = int(ENV.get("TOP_N", "20"))
HOST = os.environ.get("OBS_HOST") or ENV.get("HOST", "0.0.0.0")   # other devices need the phone PIN
PORT = int(os.environ.get("OBS_PORT") or ENV.get("PORT", "8000"))
N_PICKS = int(ENV.get("PICKS", "6"))                  # how many top picks to show
MIN_RR = float(ENV.get("MIN_RR", "1.5"))               # minimum reward:risk to the first target
MIN_SETUP = float(ENV.get("MIN_SETUP_SCORE", "55"))    # order block / breakout score needed to go on
OI_CHECKS = int(ENV.get("OI_CHECKS", "30"))            # shortlisted stocks to check futures OI for
LIQ_DAYS = 20                                          # liquidity = averages over the last 20 sessions
MIN_TURNOVER_CR = 200                                  # default: ₹200 crore traded a day on average
MIN_VOLUME_LAKH = 5                                    # default: 5 lakh shares a day on average
ONLY = [s.strip().upper() for s in ENV.get("SYMBOLS", "").split(",") if s.strip()]


class DhanError(Exception):
    """fatal=True stops the whole scan (bad token, no plan, no internet);
    otherwise only the one stock is skipped."""
    def __init__(self, message, fatal=True):
        super().__init__(message)
        self.fatal = fatal


RATE_LIMITED = {"in_a_row": 0}                         # requests that gave up on rate limits, one after another


def dhan_post(path, body, retries=3):
    req = urllib.request.Request(
        API + path, data=json.dumps(body).encode(), method="POST",
        headers={"access-token": TOKEN, "client-id": CLIENT_ID,
                 "Content-Type": "application/json", "Accept": "application/json"})
    limited = 0
    attempt = 0
    while attempt < retries:
        dhanpace.wait(path)                            # one speed limit shared with the Trading Desk
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                out = json.loads(r.read())
            RATE_LIMITED["in_a_row"] = 0
            return out
        except urllib.error.HTTPError as e:
            text = e.read().decode(errors="replace")
            if e.code == 429 or "DH-904" in text:          # rate limited: everyone waits, then try again
                limited += 1
                if limited >= 6:
                    break
                dhanpace.penalty(path, 2 * limited)
                continue                               # rate limits don't use up the normal retries
            if e.code in (401, 403) or "DH-901" in text:
                raise DhanError("Dhan rejected the access token (it may have expired - "
                                "tokens from web.dhan.co last 24 hours). Click Update token "
                                "and paste a new one.") from None
            if "DH-902" in text:
                raise DhanError("This Dhan account has no Data API subscription. "
                                "Historical candles need the Data API plan.") from None
            raise DhanError(f"Dhan error {e.code}: {text[:200]}", fatal=False) from None
        except urllib.error.URLError as e:
            if attempt == retries - 1:
                raise DhanError(f"Can't reach Dhan: {e.reason}") from None
            time.sleep(2)
        attempt += 1
    # Still rate-limited after about 30 seconds of waiting: skip this one request. Only when that keeps
    # happening (Dhan is refusing everything) does the whole scan stop.
    RATE_LIMITED["in_a_row"] += 1
    raise DhanError("Dhan kept rate-limiting the requests", fatal=RATE_LIMITED["in_a_row"] >= 4)


MASTER_LOCK = threading.Lock()


def scrip_master():
    """Path of Dhan's instrument list, downloaded again when older than 20 hours."""
    SETTINGS_DIR.mkdir(parents=True, exist_ok=True)
    cache = SETTINGS_DIR / "scrip-master.csv"
    with MASTER_LOCK:                                  # the F&O and bullion scans both read it
        fresh = cache.exists() and time.time() - cache.stat().st_mtime < 20 * 3600
        if not fresh:
            try:
                with urllib.request.urlopen(SCRIP_MASTER, timeout=60) as r:
                    tmp = cache.with_suffix(".tmp")
                    tmp.write_bytes(r.read())
                    os.replace(tmp, cache)
            except (urllib.error.URLError, TimeoutError) as e:
                if not cache.exists():
                    raise DhanError("Couldn't download Dhan's list of instruments. Check your internet "
                                    f"connection and press Scan now. ({getattr(e, 'reason', e)})") from None
    return cache


TEST_SYMBOL = re.compile(r"NSETEST|^TEST|TEST\d*$")   # NSE's dummy F&O test stocks, e.g. 011NSETEST


def fno_stocks():
    """{symbol: NSE equity security id} for every stock with NSE stock futures."""
    cache = scrip_master()
    f = open(cache, encoding="utf-8", errors="replace", newline="")   # streamed: the file is ~30 MB
    rows = csv.DictReader(f)
    underlyings, equity, futures, names = set(), {}, {}, {}
    fut_all = {}                                       # symbol -> every futures contract (expiry, id)
    opts, lots, comm = {}, {}, {}
    exp_n = exp_s = None                               # nearest NIFTY / SENSEX option expiry
    today = datetime.now(IST).strftime("%Y-%m-%d")
    for row in rows:
        exch, inst = row.get("SEM_EXM_EXCH_ID"), row.get("SEM_INSTRUMENT_NAME")
        sym = row.get("SEM_TRADING_SYMBOL", "")
        if (exch == "MCX" and inst == "FUTCOM" and sym.startswith("CRUDEOIL-")) or \
                (exch == "NSE" and inst == "FUTCUR" and sym.startswith("USDINR-")):
            key = "CRUDE" if exch == "MCX" else "USDINR"
            expiry = (row.get("SEM_EXPIRY_DATE") or "")[:10]
            if expiry > today and (key not in comm or expiry < comm[key][0]):
                comm[key] = (expiry, row["SEM_SMST_SECURITY_ID"], inst)
            continue
        if exch == "BSE":                              # SENSEX: its options, index id, and CAS feed stocks
            if inst == "OPTIDX" and sym.split("-")[0] == "SENSEX":
                expiry = (row.get("SEM_EXPIRY_DATE") or "")[:10]
                if expiry >= today and (exp_s is None or expiry < exp_s):
                    exp_s = expiry
                try:
                    lots["SENSEX"] = int(float(row.get("SEM_LOT_UNITS") or 0)) or lots.get("SENSEX")
                except ValueError:
                    pass
            elif inst == "INDEX" and cas.norm(sym) in ("SENSEX", "BSESENSEX"):
                INDEXES["SENSEX"] = row["SEM_SMST_SECURITY_ID"]
            elif row.get("SEM_SEGMENT") == "E" and sym in CAS_STOCKS:
                BSE_IDS[sym] = row["SEM_SMST_SECURITY_ID"]
            continue
        if exch != "NSE":
            continue
        if inst == "OPTSTK":                           # stock options: strikes, expiries, lot size
            expiry = (row.get("SEM_EXPIRY_DATE") or "")[:10]
            kind = row.get("SEM_OPTION_TYPE")
            if expiry < today or kind not in ("CE", "PE"):
                continue
            under = sym.rsplit("-", 3)[0]
            try:
                strike = float(row.get("SEM_STRIKE_PRICE") or 0)
                lots[under] = int(float(row.get("SEM_LOT_UNITS") or 0)) or lots.get(under)
            except ValueError:
                continue
            opts.setdefault(under, {}).setdefault(expiry, {})[(strike, kind)] = row["SEM_SMST_SECURITY_ID"]
            continue
        if inst == "FUTSTK":
            under = sym.rsplit("-", 2)[0]
            underlyings.add(under)
            expiry = (row.get("SEM_EXPIRY_DATE") or "")[:10]
            if expiry >= today and (under not in futures or expiry < futures[under][0]):
                futures[under] = (expiry, row["SEM_SMST_SECURITY_ID"])   # nearest expiry
            if expiry >= today:
                fut_all.setdefault(under, []).append((expiry, row["SEM_SMST_SECURITY_ID"]))
        elif row.get("SEM_SEGMENT") == "E" and row.get("SEM_SERIES") == "EQ":
            equity[sym] = row["SEM_SMST_SECURITY_ID"]
            names[sym] = (row.get("SM_SYMBOL_NAME") or row.get("SEM_CUSTOM_SYMBOL") or sym).strip()
        elif row.get("SEM_INSTRUMENT_NAME") == "INDEX":
            pn = pulse.ALIAS.get(pulse.norm(sym)) or pulse.ALIAS.get(pulse.norm(row.get("SM_SYMBOL_NAME")))
            if pn and pn not in INDEX_IDS:
                INDEX_IDS[pn] = row["SEM_SMST_SECURITY_ID"]   # for Market Pulse
            key = sym.upper().replace(" ", "")
            if key in ("NIFTY", "NIFTY50", "BANKNIFTY", "NIFTYBANK", "INDIAVIX"):
                INDEXES[{"NIFTY50": "NIFTY", "NIFTYBANK": "BANKNIFTY"}.get(key, key)] = row["SEM_SMST_SECURITY_ID"]
        elif inst == "OPTIDX" and sym.split("-")[0] == "BANKNIFTY":   # Bank Nifty options (monthly)
            expiry = (row.get("SEM_EXPIRY_DATE") or "")[:10]
            kind = row.get("SEM_OPTION_TYPE")
            if expiry >= today and kind in ("CE", "PE"):
                try:
                    strike = float(row.get("SEM_STRIKE_PRICE") or 0)
                    lots["BANKNIFTY"] = int(float(row.get("SEM_LOT_UNITS") or 0)) or lots.get("BANKNIFTY")
                except ValueError:
                    continue
                opts.setdefault("BANKNIFTY", {}).setdefault(expiry, {})[(strike, kind)] = row["SEM_SMST_SECURITY_ID"]
        elif inst == "FUTIDX" and sym.split("-")[0] == "BANKNIFTY":
            expiry = (row.get("SEM_EXPIRY_DATE") or "")[:10]
            if expiry >= today and (not BNF_FUT or expiry < BNF_FUT[0]):
                BNF_FUT[:] = [expiry, row["SEM_SMST_SECURITY_ID"]]
        elif inst == "FUTIDX" and sym.split("-")[0] == "NIFTY":
            expiry = (row.get("SEM_EXPIRY_DATE") or "")[:10]
            if expiry >= today and (not NIFTY_FUT or expiry < NIFTY_FUT[0]):
                NIFTY_FUT[:] = [expiry, row["SEM_SMST_SECURITY_ID"]]
        elif row.get("SEM_INSTRUMENT_NAME") == "OPTIDX" and sym.split("-")[0] == "NIFTY":
            expiry = (row.get("SEM_EXPIRY_DATE") or "")[:10]
            if expiry >= today and (exp_n is None or expiry < exp_n):
                exp_n = expiry
            try:
                lots["NIFTY"] = int(float(row.get("SEM_LOT_UNITS") or 0)) or lots.get("NIFTY")
            except ValueError:
                pass
    f.close()
    if exp_n:                                          # (re-worked out each time: yesterday's expiry is gone)
        EXPIRY["nifty"] = exp_n
    if exp_s:
        EXPIRY["sensex"] = exp_s
    stocks = {s: equity[s] for s in sorted(underlyings) if s in equity and not TEST_SYMBOL.search(s)}
    if ONLY:
        stocks = {s: i for s, i in stocks.items() if s in ONLY}
    if not stocks:
        raise DhanError("Couldn't find F&O stocks in Dhan's scrip master file.")
    FUTURES.clear()
    FUTURES.update({u: fid for u, (_, fid) in futures.items()})
    FUT_LIST.clear()
    FUT_LIST.update({u: sorted(v) for u, v in fut_all.items()})
    OPTIONS.clear()
    OPTIONS.update(opts)
    LOTS.update({u: l for u, l in lots.items() if l})
    NAMES.update(names)
    ALL_EQUITY.clear()
    ALL_EQUITY.update(equity)
    COMMODITY.update({k: (sid, inst) for k, (_, sid, inst) in comm.items()})
    return stocks


FUTURES = {}                                           # symbol -> current-month futures security id
ALL_EQUITY = {}                                        # every NSE EQ symbol -> security id (for the mid caps)
INDEX_IDS = {}                                         # Market Pulse index name -> Dhan security id (IDX_I)
BNF_FUT = []                                           # [expiry, security id] of the current Bank Nifty future
NIFTY_FUT = []                                         # [expiry, security id] of the current NIFTY future
# 18 Dec 2026, owner: "use index futures and stock futures instead of equity and index itself". The intraday scan
# reads each stock's current-month futures (candles, daily levels, prices of trades) and NIFTY / BANK NIFTY futures.
# What needs months of daily history stays on the stock / index (one futures contract only trades ~3 months): the
# liquidity filter and the Bank Nifty daily strategy. The swing list (19 Dec 2026, owner: "use futures for the swing
# list too") is on the futures it would hold: the nearest contract with more than SWING_ROLL_DAYS left (else next
# month's), its daily candles continued back with the stock's moved by the premium (swing needs 60+ sessions).
CASH_DAILY = {}                                        # symbol -> the stock's daily candles (when it has futures)
FUT_SESS = {}                                          # symbol -> its nearest futures' daily candles
FUT_LIST = {}                                          # symbol -> every futures contract [(expiry, id)], soonest first
SWING_ROLL_DAYS = 15                                   # swing trades: a contract with more days than this to expiry
# Dhan security ids of the indices (IDX_I); read from the scrip master, these are fallbacks.
INDEXES = {"NIFTY": "13", "BANKNIFTY": "25", "INDIAVIX": "21", "SENSEX": "51"}
BSE_IDS = {}                                           # BSE equity ids of the CAS feed stocks (for SENSEX)
CAS_STOCKS = ("RELIANCE", "HDFCBANK", "ICICIBANK", "INFY", "TCS", "BHARTIARTL", "LT", "ITC", "SBIN", "AXISBANK")
EXPIRY = {}                                            # "nifty" -> nearest NIFTY option expiry, YYYY-MM-DD
OPTIONS = {}                                           # symbol -> {expiry: {(strike, "CE"/"PE"): security id}}
LOTS = {}                                              # symbol -> F&O lot size
NAMES = {}                                             # symbol -> company name (for its news)
COMMODITY = {}                                         # "CRUDE" / "USDINR" -> (nearest futures id, instrument)


def _rows(d):
    keys = ("timestamp", "open", "high", "low", "close", "volume")
    if not all(isinstance(d.get(k), list) for k in keys):
        return []
    rows = [{"t": int(t), "o": o, "h": h, "l": l, "c": c, "v": v}
            for t, o, h, l, c, v in zip(*(d[k] for k in keys))]
    if isinstance(d.get("open_interest"), list) and len(d["open_interest"]) == len(rows):
        for r, oi in zip(rows, d["open_interest"]):
            r["oi"] = oi
    return rows


def dhan_futures_oi(fut_id):
    """15-minute futures candles with open interest, last few days."""
    now = datetime.now(IST)
    body = {"securityId": str(fut_id), "exchangeSegment": "NSE_FNO", "instrument": "FUTSTK",
            "interval": "15", "oi": True,
            "fromDate": (now - timedelta(days=DAYS)).strftime("%Y-%m-%d 09:15:00"),
            "toDate": now.strftime("%Y-%m-%d %H:%M:%S")}
    return _rows(dhan_post("/charts/intraday", body))


def dhan_daily(security_id, segment="NSE_EQ", instrument="EQUITY", days=120):
    """Daily candles, about 4 months by default (for the HTF key levels)."""
    now = datetime.now(IST)
    body = {"securityId": str(security_id), "exchangeSegment": segment, "instrument": instrument,
            "expiryCode": 0, "oi": False,
            "fromDate": (now - timedelta(days=days)).strftime("%Y-%m-%d"),
            "toDate": (now + timedelta(days=1)).strftime("%Y-%m-%d")}
    return _rows(dhan_post("/charts/historical", body))


def dhan_range(security_id, start, end, interval="5", segment="NSE_EQ", instrument="EQUITY"):
    """Intraday candles between two dates (inclusive), for the backtest."""
    body = {"securityId": str(security_id), "exchangeSegment": segment, "instrument": instrument,
            "interval": str(interval), "oi": False,
            "fromDate": start.strftime("%Y-%m-%d 09:15:00"), "toDate": end.strftime("%Y-%m-%d 15:30:00")}
    return _rows(dhan_post("/charts/intraday", body))


def dhan_candles(security_id, interval=TIMEFRAME, segment="NSE_EQ", instrument="EQUITY"):
    now = datetime.now(IST)
    body = {"securityId": str(security_id), "exchangeSegment": segment,
            "instrument": instrument, "interval": str(interval), "oi": False,
            "fromDate": (now - timedelta(days=DAYS)).strftime("%Y-%m-%d 09:15:00"),
            "toDate": now.strftime("%Y-%m-%d %H:%M:%S")}
    return _rows(dhan_post("/charts/intraday", body))


# ── Demo data (no keys) ─────────────────────────────────────────────────────
DEMO_SYMBOLS = sorted(picks.SECTOR_OF)                 # the whole F&O list, with made-up prices


def demo_candles(symbol):
    rng = random.Random(symbol + datetime.now(IST).strftime("%Y%m%d%H") + str(int(time.time() // 300)))
    price = rng.uniform(200, 4000)
    step = int(TIMEFRAME) * 60
    start = datetime.now(IST).replace(hour=9, minute=15, second=0, microsecond=0) - timedelta(days=DAYS - 1)
    out, drift = [], 0.0
    t = int(start.timestamp())
    for day in range(DAYS):
        for _ in range(375 // int(TIMEFRAME)):
            if rng.random() < 0.04:
                drift = rng.uniform(-0.0012, 0.0012)
            o = price
            c = o * (1 + drift + rng.gauss(0, 0.0016))
            h = max(o, c) * (1 + abs(rng.gauss(0, 0.0012)))
            l = min(o, c) * (1 - abs(rng.gauss(0, 0.0012)))
            out.append({"t": t, "o": round(o, 2), "h": round(h, 2), "l": round(l, 2),
                        "c": round(c, 2), "v": int(rng.uniform(5e4, 3e5) * (1 + abs(drift) * 900))})
            price, t = c, t + step
        t = int((start + timedelta(days=day + 1)).timestamp())
    return out


def demo_oi(symbol, pct):
    rng = random.Random(symbol + datetime.now(IST).strftime("%Y%m%d%H"))
    doi = rng.gauss(4 if rng.random() < 0.7 else -3, 3)  # OI usually rises with a trend
    kind = ("LONG BUILD-UP" if doi > 0 else "SHORT COVERING") if pct > 0 else \
           ("SHORT BUILD-UP" if doi > 0 else "LONG UNWINDING")
    return {"kind": kind, "oi_pct": round(doi, 2), "price_pct": round(pct, 2)}


def demo_daily(symbol, intraday):
    """Made-up daily candles ending just before the demo intraday data."""
    rng = random.Random(symbol + "daily")
    first = intraday[0]
    price, out = first["o"], []
    demo_vol = int(rng.uniform(1e5, 1.5e7) / max(1, first["o"] / 1000))   # some demo stocks trade thin
    day0 = (first["t"] + 19800) // 86400
    for back in range(1, 100):
        day = day0 - back
        if (day + 3) % 7 >= 5:                        # skip Sat/Sun (1970-01-01 was a Thursday)
            continue
        c = price
        o = c * (1 + rng.gauss(0, 0.012))
        h = max(o, c) * (1 + abs(rng.gauss(0, 0.006)))
        l = min(o, c) * (1 - abs(rng.gauss(0, 0.006)))
        out.append({"t": day * 86400 - 19800, "o": o, "h": h, "l": l, "c": c, "v": demo_vol})
        price = o
    out.reverse()
    by_day = {}
    for k in intraday:                                # the intraday days themselves
        by_day.setdefault((k["t"] + 19800) // 86400, []).append(k)
    for day, ks in sorted(by_day.items()):
        out.append({"t": day * 86400 - 19800, "o": ks[0]["o"], "h": max(k["h"] for k in ks),
                    "l": min(k["l"] for k in ks), "c": ks[-1]["c"], "v": sum(k["v"] for k in ks)})
    return out


# ── Scanner ─────────────────────────────────────────────────────────────────
STATE = {"status": "starting", "message": "Starting first scan…", "demo": DEMO,
         "timeframe": TIMEFRAME, "scanned": 0, "total": 0, "last_scan": None,
         "breakout_tf": BREAKOUT_TF, "scan_every": SCAN_EVERY, "min_rr": MIN_RR, "next_scan": None,
         "version": VERSION, "market": None, "trades": {"rows": [], "summary": {}},
         "btst": {"open": False, "from": "11:00", "picks": [], "book": {"rows": [], "summary": {}}},
         "schedule": "Breakout scans every 15 min 9:30–2:00 · Swing from 11:00, final list at 3:00",
         "bullion": None, "bullish": [], "bearish": [], "scores": [],
         "breakouts": {"bullish": [], "bearish": [], "scores": []},
         "picks": {"funnel": [], "flow": [], "sectors": [], "picks": [], "watch": []}}
CANDLES = {}
BREAKOUTS = {}                                         # symbol -> (15m candles, setup, levels, result)
PICKS = {}                                             # symbol -> pick (with its 5m candles)
PERF_RESET = "2026-10-28-breakouts"                   # bump to start the performance record afresh


def reset_performance():
    """Once per PERF_RESET: move every recorded trade out of the performance record (into
    old-trades/<reset>/), so the new setup's results aren't mixed with the old one's."""
    if SETTINGS.get("perf_reset") == PERF_RESET:
        return
    old = SETTINGS_DIR / "old-trades" / PERF_RESET
    try:
        files = list(SETTINGS_DIR.glob("trades-*.json")) + [f for f in [SETTINGS_DIR / "btst.json"] if f.exists()]
        if files:
            old.mkdir(parents=True, exist_ok=True)
            for f in files:
                f.replace(old / f.name)
        save_settings(perf_reset=PERF_RESET)
        SETTINGS["perf_reset"] = PERF_RESET
        print(f"Performance reset: {len(files)} old trade files moved to {old}")
    except OSError as e:
        print(f"Performance reset failed: {e}", file=sys.stderr)


reset_performance()
TRADES = trades.TradeBook(SETTINGS_DIR)                # today's locked-in picks, followed to the end
SWINGS = trades.SwingBook(SETTINGS_DIR)                # swing trades, followed for up to 10 sessions
BNFS = trades.BnfBook(SETTINGS_DIR)                    # Bank Nifty option swing trades, up to 6 sessions
for _r in BNFS.rows:                                   # trades from before WhatsApp alerts: nothing old to send
    _r.setdefault("wa", notify.stages(_r))


def alert_config(force=False):
    """Where alerts go (ntfy topic, or WhatsApp number + key) when they are switched on, else None."""
    if not (SETTINGS.get("alerts_on") or force):
        return None
    if (SETTINGS.get("alert_via") or "ntfy") == "ntfy":
        t = SETTINGS.get("ntfy_topic")
        return {"via": "ntfy", "topic": t, "server": SETTINGS.get("ntfy_server"), "click": PUBLIC_URL or None} if t else None
    if SETTINGS.get("wa_phone") and SETTINGS.get("wa_key"):
        return {"via": "whatsapp", "phone": SETTINGS["wa_phone"], "key": SETTINGS["wa_key"]}
    return None


def ntfy_topic():
    """Your private ntfy topic (made once, long and random: anyone who knows it can read the alerts)."""
    if not SETTINGS.get("ntfy_topic"):
        save_settings(ntfy_topic=notify.new_topic())
    return SETTINGS["ntfy_topic"]


ALERT_KINDS = ("bnf", "swing", "intra", "results", "cas")
RETEST_KINDS = ("bnf", "swing", "intra", "results")     # the trade books (CAS is a separate expiry alert)


def alert_on(kind):
    """Alerts switched on, and for this kind of trade (Bank Nifty options, swing, intraday)."""
    kinds = list(SETTINGS.get("alert_kinds", ALERT_KINDS))
    if "cas" not in kinds and not SETTINGS.get("alert_kinds_v2"):
        kinds.append("cas")                            # chosen before Expiry CAS existed: on by default
    if kind in ("bnf", "cas") and not SETTINGS.get("advanced"):
        return False                                   # hidden tools (Settings > Show advanced) don't alert
    return bool(alert_config()) and kind in kinds


def hook_sig(kind, picked_at, symbol):
    """Signs a "Took it" button in a notification, so the phone can mark the trade without signing in."""
    if not SETTINGS.get("hook_secret"):
        save_settings(hook_secret=secrets.token_hex(16))
    msg = f"{kind}|{float(picked_at):.0f}|{symbol}".encode()
    return hmac.new(bytes.fromhex(SETTINGS["hook_secret"]), msg, hashlib.sha256).hexdigest()[:32]


def tv_symbol(symbol):
    return "NSE:" + ("BANKNIFTY" if symbol == "BANKNIFTY" else symbol.replace("&", "_").replace("-", "_"))


def fill_mine(kind, picked_at, sym):
    """Complete a just-marked trade: which option, its lot, and the stop (keeping what you entered)."""
    book = {"intra": TRADES, "swing": SWINGS, "bnf": BNFS, "results": RESULTS}[kind]
    row = next((r for r in book.rows if abs(r["picked_at"] - picked_at) < 1 and r["symbol"] == sym), None)
    if not row or not row.get("mine"):
        return
    m, o = row["mine"], trades.option_of(row, kind)
    if m.get("inst") == "option":
        m["opt"] = o or m.get("opt")
        if m.get("sl") is None:
            m["sl"] = discipline.default_option_stop(m["entry"], o)
        if not m.get("qty") and o and o.get("lot"):
            m["qty"] = o["lot"]
    elif m.get("sl") is None:
        m["sl"] = row["sl"]
    book.save()


def mood_now():
    return (((STATE.get("pulse") or {}).get("mood")) or {}).get("score")


def alert_extra(kind, row, stage):
    """Buttons on the notification: ✓ Took it (marks the trade as yours at the planned price),
    TradingView, and open Meridian."""
    acts = []
    if row is not None and stage in ("new", "trig", "retest") and PUBLIC_URL and not row.get("mine"):
        o = trades.option_of(row, kind)
        for inst in (["option", "stock"] if o and kind != "bnf" else ["option"] if o else ["stock"]):
            body = {"kind": kind, "picked_at": row["picked_at"], "symbol": row["symbol"], "inst": inst,
                    "sig": hook_sig(kind, row["picked_at"], row["symbol"])}
            acts.append({"action": "http", "label": ("✓ Took option" if o and kind != "bnf" else "✓ Took it") if inst == "option" else "✓ Took stock",
                         "url": PUBLIC_URL.rstrip("/") + "/api/hook/took", "method": "POST",
                         "headers": {"Content-Type": "application/json"}, "body": json.dumps(body), "clear": True})
    if row is not None and stage == "exit" and PUBLIC_URL and row.get("mine") and row["mine"].get("exit") is None:
        body = {"kind": kind, "picked_at": row["picked_at"], "symbol": row["symbol"], "sig": hook_sig(kind, row["picked_at"], row["symbol"])}
        acts.append({"action": "http", "label": "✓ I exited", "url": PUBLIC_URL.rstrip("/") + "/api/hook/exited", "method": "POST",
                     "headers": {"Content-Type": "application/json"}, "body": json.dumps(body), "clear": True})
    if row is not None:
        acts.append({"action": "view", "label": "TradingView",
                     "url": "https://www.tradingview.com/chart/?symbol=" + quote(tv_symbol(row["symbol"]))})
    if PUBLIC_URL:
        acts.append({"action": "view", "label": "Open Meridian", "url": PUBLIC_URL})
    return {"actions": acts[:3]} if acts else None


def retest_only():
    """Alerts only after the entry level breaks, is retested and holds (Settings). Off unless turned on: the owner,
    19 Dec 2026, wants the pick and its trigger alerted too (a trade like INDIGO triggered with no retest and sent
    nothing). A new setting name, so the box saved on by default before then doesn't count."""
    return SETTINGS.get("retest_only_v2") is True


def alert(kind, text, row=None, stage=None):
    if DEMO or not alert_on(kind):
        return
    if retest_only() and stage in ("new", "trig") and kind in RETEST_KINDS and not (row and row.get("mine")):
        return                                         # wait for the retest alert instead
    g = GUARD.get("state") or {}
    if g.get("lock") and stage in ("new", "trig", "retest") and not (row and row.get("mine")):
        return                                         # done for the day: no new trades (your open ones still alert)
    if g.get("paper") and stage in ("new", "trig", "retest"):
        text = "PAPER ONLY · " + text
    notify.send(text, notify.priority_of(text), alert_extra(kind, row, stage))


# ── Discipline guard: your real trades and your own rules ────────────────────────────────────
GUARD = {"state": None, "alerted": set()}
GUARD_WAKE = threading.Event()


def real_books():
    """(kind, book rows) of the trades you can mark as taken; intraday = today's book."""
    return [("intra", TRADES.rows), ("swing", SWINGS.rows), ("bnf", BNFS.rows), ("results", RESULTS.rows)]


def real_trades():
    """Your marked trades with their results, for the circuit breakers."""
    out = []
    for kind, rows in real_books():
        for r in rows:
            if r.get("mine"):
                res = trades.mine_result(r, kind) or {}
                out.append({"kind": kind, "symbol": r["symbol"], "rs": res.get("rs"), "open": res.get("open"),
                            "closed_at": r["mine"].get("exit_at") or r["mine"].get("at") or r["picked_at"]})
    # earlier days' intraday trades (this month) from their files
    today = datetime.now(IST)
    for f in sorted(SETTINGS_DIR.glob(f"trades-{today.strftime('%Y-%m')}-*.json")):
        if f.stem == f"trades-{TRADES.day}":
            continue
        try:
            for r in json.loads(f.read_text(encoding="utf-8")):
                if r.get("mine"):
                    res = trades.mine_result(r, "intra") or {}
                    out.append({"kind": "intra", "symbol": r["symbol"], "rs": res.get("rs"), "open": res.get("open"),
                                "closed_at": r["mine"].get("exit_at") or r["mine"].get("at") or r["picked_at"]})
        except (OSError, ValueError):
            continue
    return out


def instrument_price(row, kind, m, opt, chains):
    """The live price of what you hold: the option (from Dhan's option chain) or the stock."""
    if opt:
        o = m.get("opt") or {}
        if not o.get("strike") or not o.get("expiry"):
            return None
        under = INDEXES["BANKNIFTY"] if kind == "bnf" else (STOCK_IDS.get(row["symbol"]) or ALL_EQUITY.get(row["symbol"]))
        if not under:
            return None
        key = (under, o["expiry"])
        if key not in chains:
            chains[key] = option_chain(under, o["expiry"], ("IDX_I",) if kind == "bnf" else ("NSE_EQ", "NSE_FNO"))
        q = options.from_chain(chains[key], o["kind"], o["strike"]) if chains[key] else None
        return q["ltp"] if q else None
    sid = STOCK_IDS.get(row["symbol"]) or ALL_EQUITY.get(row["symbol"])
    if not sid:
        return None
    fid = FUTURES.get(row["symbol"]) if kind == "intra" else None     # intraday trades are on the futures' levels
    cs = dhan_candles(fid, "5", "NSE_FNO", "FUTSTK") if fid else dhan_candles(sid, "5")
    time.sleep(0.25)
    return cs[-1]["c"] if cs else None


def guard_once():
    """Watch your open real trades (prices, stop, time rules) and work out the circuit breakers."""
    if DEMO:
        return
    now = datetime.now(IST)
    hm, now_ts = now.strftime("%H:%M"), time.time()
    chains, changed = {}, set()
    if market_open(now):
        for kind, rows in real_books():
            for r in rows:
                m = r.get("mine")
                if not m or m.get("exit") is not None:
                    continue
                opt = trades.is_option(m, kind)
                try:
                    px = instrument_price(r, kind, m, opt, chains)
                except DhanError as e:
                    if e.fatal:
                        raise
                    px = None
                if px is not None:
                    m["ltp"], m["ltp_at"] = round(px, 2), now_ts
                if m.get("sl") is None:
                    m["sl"] = discipline.default_option_stop(m["entry"], m.get("opt")) if opt else r["sl"]
                for text, exit_btn in discipline.watch(r, kind, opt, now_ts, hm):
                    if alert_config():
                        notify.send(text, 3, alert_extra(kind, r, "exit") if exit_btn else None)
                changed.add(kind)
    for kind, book in (("intra", TRADES), ("swing", SWINGS), ("bnf", BNFS), ("results", RESULTS)):
        if kind in changed:
            book.save()
    rcfg = risk.config(dict(SETTINGS, guard_mult=1.0))
    st = discipline.guard_state(real_trades(), rcfg["capital"], now)
    if st["mult"] != float(SETTINGS.get("guard_mult") or 1.0):
        save_settings(guard_mult=st["mult"])
    day = now.date().isoformat()
    for flag, text in (("lock", "🛑 Done for today\n" + " · ".join(st["why"]) + ". No new-trade alerts until tomorrow; "
                                "your open trades are still watched. Close the app and step away."),
                       ("paper", "📝 Paper only this month\n" + " · ".join(st["why"]) + ". Follow the picks on paper; "
                                 "real money again next month."),
                       ("half", "½ Half size this week\n" + " · ".join(st["why"]) + ". Risk per trade is halved.")):
        on = st["mult"] < 1 if flag == "half" else st[flag]
        key = (flag, day if flag == "lock" else now.strftime("%Y-%W") if flag == "half" else now.strftime("%Y-%m"))
        if on and key not in GUARD["alerted"]:
            GUARD["alerted"].add(key)
            if alert_config():
                notify.send(text, 3, alert_extra(None, None, None))
    GUARD["state"] = st
    set_state(guard=dict(st, at=now.strftime("%H:%M")))


def guard_loop():
    GUARD_WAKE.wait(30)
    GUARD_WAKE.clear()
    while True:
        try:
            guard_once()
        except Exception as e:
            warn("discipline guard", e)
        GUARD_WAKE.wait(120 if market_open() else 900)
        GUARD_WAKE.clear()


def book_notify(book, kind):
    """Phone alert for every new stage of the trades in a book (live data only)."""
    if DEMO:
        return
    msgs, gate = [], retest_only()
    for r in book.rows:
        rt = r.get("rt") or {}
        if rt.get("state") == retest.CONFIRMED and not rt.get("sent") and not rt.get("skip") \
                and not r.get("mine") and r.get("exit_at") is None:
            if not retest.fresh(rt, kind, time.time()):
                rt["skip"] = "late"                    # found long after it happened (scanner was down): too late to act
            elif not (GUARD.get("state") or {}).get("lock") and alert_on(kind):
                rt["sent"] = time.time()               # the alert to act on: the level broke, was retested and held
                late = kind != "intra" and datetime.now(IST).strftime("%H:%M") >= "15:30"
                msgs.append((r, "retest", notify.retest_alert(r, kind, next_open=late)))
        for st, m in notify.trade_alerts(r, kind):
            if gate and (st == "trig" or not retest.allowed(r)):
                continue                               # not alerted: no retest yet (or it never came)
            msgs.append((r, st, m))
    if msgs:
        book.save()
        for r, st, m in msgs:
            alert(kind, m, r, st)


def bnf_option_marks(chains=None):
    """The real price of each open (or just closed) Bank Nifty trade's option, from Dhan's option chain."""
    today = datetime.now(IST).date()
    rows = [r for r in BNFS.rows if r.get("opt_strike") and r.get("opt_expiry") >= today.isoformat()
            and (r.get("exit_at") is None or (r.get("triggered_at") and r.get("opt_exit") is None
                                              and datetime.fromtimestamp(r["exit_at"], IST).date() >= today - timedelta(days=1)))]
    if not rows:
        return
    chains = dict(chains or {})
    for r in rows:
        exp = r["opt_expiry"]
        if exp not in chains:
            try:
                chains[exp] = option_chain(INDEXES["BANKNIFTY"], exp, ("IDX_I",))
            except DhanError as e:
                if e.fatal:
                    raise
                chains[exp] = None
        o = options.from_chain(chains[exp], r["opt_kind"], r["opt_strike"]) if chains[exp] else None
        trades.option_marks(r, o["ltp"] if o else None)
    BNFS.save()


def bnf_notify():
    book_notify(BNFS, "bnf")
BNF_BT = {}                                            # "day" -> date, "cmp" -> rule variants on Bank Nifty history
BTST_PICKS = {}                                        # symbol -> (swing pick, daily candles) for the chart
FUT_DAILY = {}                                         # futures id -> (IST day, daily candles with OI)
PICK_SINCE = {}                                        # (day, symbol, side) -> first time it was picked
OPTION_PLANS = {}                                      # (day, symbol, side) -> option plan, made when first picked
STOCK_IDS = {}                                         # symbol -> NSE equity security id (last scan)
DAILY = {}                                             # security id -> (IST day fetched, candles)
LOCK = threading.Lock()
WAKE = threading.Event()


# NSE trading holidays (weekdays only). The market was shut on 25 Dec 2026 and the scanner still gave picks from the
# 24th's candles (owner: "Today market is closed how u are giving trades"). A day missing here is still caught:
# traded_today() checks that NIFTY has a candle from today.
# Only fixed-date holidays are listed (festival dates move each year: the NIFTY check covers those).
NSE_HOLIDAYS = {"2026-12-25", "2027-01-26", "2027-03-26", "2027-04-14"}
TRADED = {}                                            # IST date -> (traded?, final?); "t" -> last check


def trading_day(d):
    """A weekday that isn't on the NSE holiday list."""
    return d.weekday() < 5 and d.isoformat() not in NSE_HOLIDAYS


def traded_today():
    """Has NIFTY traded today? From 9:25 on a trading day: does Dhan have a NIFTY candle from today?
    (A holiday that isn't in NSE_HOLIDAYS shows up here.) Until 10:00 the answer is checked again every
    10 minutes (Dhan's first candles can come late); after 10:00 "traded" is final and "closed" is checked
    every 30 minutes. While it isn't known, or Dhan doesn't answer, the day counts as open."""
    now = datetime.now(IST)
    today = now.date()
    if not trading_day(today):
        return False
    known = TRADED.get(today)
    if known and known[1]:
        return known[0]
    if DEMO or (now.hour, now.minute) < (9, 25):
        return True
    wait = 600 if (now.hour, now.minute) < (10, 0) or not known else 1800
    if time.time() - TRADED.get("t", 0) < wait:
        return known[0] if known else True
    TRADED["t"] = time.time()
    try:
        cs = dhan_candles(INDEXES["NIFTY"], "5", "IDX_I", "INDEX")
    except Exception:                                  # Dhan down: don't stop the scanner over it
        return known[0] if known else True
    if not cs:
        return known[0] if known else True
    traded = datetime.fromtimestamp(cs[-1]["t"], IST).date() == today
    TRADED[today] = (traded, traded and (now.hour, now.minute) >= (10, 0))
    if not traded and not known:
        warn("market", "NIFTY has no candle today: the market is closed (holiday). No new picks today.")
    return traded


def market_open(now=None):
    now = now or datetime.now(IST)
    if not trading_day(now.date()):
        return False
    if not (9, 15) <= (now.hour, now.minute) <= (15, 35):
        return False
    return now.date() != datetime.now(IST).date() or traded_today()


def set_state(**kw):
    with LOCK:
        STATE.update(kw)


def liquidity(daily):
    """Average daily turnover (₹ crore) and volume (shares) over the last LIQ_DAYS finished sessions."""
    today = analysis._day(time.time())
    past = [d for d in daily if analysis._day(d["t"]) < today][-LIQ_DAYS:]
    if len(past) < 5:
        return None                                    # too new to judge: keep it
    return {"turnover_cr": round(sum(d["c"] * d["v"] for d in past) / len(past) / 1e7, 1),
            "volume": int(sum(d["v"] for d in past) / len(past))}


def liq_limits():
    """(minimum turnover in ₹ crore, minimum volume in lakh shares) from Settings; 0 switches one off."""
    t, v = SETTINGS.get("min_turnover_cr"), SETTINGS.get("min_volume_lakh")
    return (float(MIN_TURNOVER_CR if t is None else t), float(MIN_VOLUME_LAKH if v is None else v))


def liquid_enough(liq):
    if not liq:
        return True
    min_t, min_v = liq_limits()
    return liq["turnover_cr"] >= min_t and liq["volume"] >= min_v * 1e5


def fetch_stock(sym, sid, demo, keep=False):
    """Order-block candles, 15-minute breakout candles and daily candles for one stock.
    Returns (None, None, daily) for a stock that doesn't trade enough (unless keep is set)."""
    if demo:
        candles = demo_candles(sym)
        daily = demo_daily(sym, candles)
        if not keep and not liquid_enough(liquidity(daily)):
            return None, None, daily
        return candles, breakout.resample(candles, BREAKOUT_TF), daily
    today = datetime.now(IST).date()
    cached = DAILY.get(sid)
    if not cached or cached[0] != today:             # daily levels only change once a day
        DAILY[sid] = (today, dhan_daily(sid))
        time.sleep(0.25)
    if not keep and not liquid_enough(liquidity(DAILY[sid][1])):
        return None, None, DAILY[sid][1]             # thin stock: skip the intraday calls
    fid = FUTURES.get(sym)
    rid, seg, inst = (fid, "NSE_FNO", "FUTSTK") if fid else (sid, "NSE_EQ", "EQUITY")
    daily = DAILY[sid][1]
    if fid:                                          # the futures: their own daily levels
        hit = DAILY.get("FUT" + fid)
        if not hit or hit[0] != today:
            DAILY["FUT" + fid] = (today, dhan_daily(fid, "NSE_FNO", "FUTSTK"))
            time.sleep(0.25)
        CASH_DAILY[sym], FUT_SESS[sym] = DAILY[sid][1], DAILY["FUT" + fid][1]
        daily = FUT_SESS[sym] or daily
    else:
        CASH_DAILY.pop(sym, None)
        FUT_SESS.pop(sym, None)
    candles = dhan_candles(rid, TIMEFRAME, seg, inst)
    time.sleep(0.25)                                 # Dhan data API: 5 requests a second
    tf = int(TIMEFRAME)
    if tf <= BREAKOUT_TF and BREAKOUT_TF % tf == 0:
        c15 = breakout.resample(candles, BREAKOUT_TF)  # build 15m from the same data, no extra call
    else:
        c15 = breakout.resample(dhan_candles(rid, BREAKOUT_TF, seg, inst), BREAKOUT_TF)
        time.sleep(0.25)
    return candles, c15, daily


def premium(a, b):
    """a's close less b's at the last finished session both have (daily candles), 0 if none."""
    today = analysis._day(time.time())
    closes = {analysis._day(d["t"]): d["c"] for d in b or [] if analysis._day(d["t"]) < today}
    for d in reversed(a or []):
        day = analysis._day(d["t"])
        if day < today and day in closes:
            return d["c"] - closes[day]
    return 0.0


def fut_basis(sym):
    """The nearest futures' premium over the stock (0 without futures)."""
    return premium(FUT_SESS.get(sym), CASH_DAILY.get(sym))


def shifted(cs, b):
    """Candles moved down by b."""
    return [dict(c, o=c["o"] - b, h=c["h"] - b, l=c["l"] - b, c=c["c"] - b) for c in cs] if b else list(cs)


def stitch(fut, base):
    """A continuous futures daily chart: the contract's own sessions and, before its first one, the stock's (index's)
    sessions moved up by the premium on the first day both have."""
    if not fut:
        return list(base or [])
    days = {analysis._day(c["t"]): c for c in base or []}
    first = next((c for c in fut if analysis._day(c["t"]) in days), None)
    if not first:
        return list(fut)
    b = first["c"] - days[analysis._day(first["t"])]["c"]
    f0 = analysis._day(fut[0]["t"])
    return shifted([c for c in base if analysis._day(c["t"]) < f0], -b) + list(fut)


def contract_daily(fid, inst="FUTSTK"):
    """One futures contract's daily candles, fetched once a day."""
    today = datetime.now(IST).date()
    hit = DAILY.get("FUT" + fid)
    if not hit or hit[0] != today:
        DAILY["FUT" + fid] = (today, dhan_daily(fid, "NSE_FNO", inst))
        time.sleep(0.25)
    return DAILY["FUT" + fid][1]


def swing_fid(sym):
    """(expiry, id) of the futures a swing trade holds: the soonest with more than SWING_ROLL_DAYS to expiry
    (a swing trade runs up to 10 sessions), else the last one listed."""
    lst = FUT_LIST.get(sym) or []
    cut = (datetime.now(IST).date() + timedelta(days=SWING_ROLL_DAYS)).isoformat()
    return next((x for x in lst if x[0] > cut), lst[-1] if lst else None)


def cash_day(sym, c5):
    """The stock's daily candles with today's from the nearest futures moved down by their premium (swing trades
    opened before 19 Dec 2026 were on the stock)."""
    return with_today(CASH_DAILY[sym], shifted(c5, fut_basis(sym)))


def swing_day(sym, c5, daily=None, fid=None):
    """The swing list's daily candles, on the futures contract it would hold (fid, else swing_fid): its sessions
    continued back with the stock's, and today's candle from the nearest futures' 5-minute candles (moved by the
    gap between the two contracts when the swing one is next month's). Without futures (or demo): as before."""
    if sym not in CASH_DAILY:
        return with_today(daily or [], c5)
    fid = fid or (swing_fid(sym) or (None, None))[1]
    if not fid:
        return cash_day(sym, c5)
    fd = contract_daily(fid)
    if fid != FUTURES.get(sym):                       # next month's: today from the nearest, moved by the gap
        c5 = shifted(c5, premium(FUT_SESS.get(sym), fd))
    return with_today(stitch(fd, CASH_DAILY[sym]), c5)


def swing_follow(candles_by, daily_by=None):
    """Daily candles to follow each open swing trade on: the contract it was picked on (or the stock, for trades
    picked before 19 Dec 2026)."""
    out = {}
    for r in SWINGS.open_rows():
        s_, cs = r["symbol"], candles_by.get(r["symbol"])
        if not cs:
            continue
        if s_ in CASH_DAILY and not r.get("fut_id"):
            out[s_] = cash_day(s_, cs)
        else:
            out[s_] = swing_day(s_, cs, (daily_by or {}).get(s_) or (DAILY.get(STOCK_IDS.get(s_)) or (None, []))[1],
                                fid=r.get("fut_id"))
    return out


def fetch_market(demo):
    """5-minute candles for NIFTY, BANK NIFTY and India VIX (plus VIX daily, once a day)."""
    out = {}
    for key in ("NIFTY", "BANKNIFTY", "INDIAVIX"):
        try:
            if demo:
                c = demo_candles(key)
                if key == "INDIAVIX":                  # make the demo VIX look like a VIX
                    f = 14 / c[0]["o"]
                    c = [dict(x, o=x["o"] * f, h=x["h"] * f, l=x["l"] * f, c=x["c"] * f) for x in c]
                out[key] = (c, demo_daily(key, c) if key == "INDIAVIX" else None)
                continue
            sid = INDEXES[key]
            fut = {"NIFTY": NIFTY_FUT, "BANKNIFTY": BNF_FUT}.get(key)
            c = dhan_candles(fut[1], "5", "NSE_FNO", "FUTIDX") if fut else dhan_candles(sid, "5", "IDX_I", "INDEX")
            time.sleep(0.25)
            if fut and key == "BANKNIFTY":             # the Bank Nifty daily strategy is on the index's history
                out["BANKNIFTY_IDX"] = (dhan_candles(sid, "5", "IDX_I", "INDEX"), None)
                time.sleep(0.25)
            daily = None
            if key == "INDIAVIX":
                today = datetime.now(IST).date()
                cached = DAILY.get("IDX" + sid)
                if not cached or cached[0] != today:
                    DAILY["IDX" + sid] = (today, dhan_daily(sid, "IDX_I", "INDEX"))
                    time.sleep(0.25)
                daily = DAILY["IDX" + sid][1]
            out[key] = (c, daily)
        except DhanError as e:
            if e.fatal:
                raise
            warn(key, e)
    return out


HEALTH = {"started": time.time(), "errors": [], "scan": None, "sources": {}, "scans_today": 0, "scan_day": None}


def warn(where, e):
    """Log a problem and keep the last 30 for Scanner health."""
    print(f"  {where}: {e}", file=sys.stderr)
    HEALTH["errors"] = (HEALTH["errors"] + [{"at": datetime.now(IST).strftime("%d %b %H:%M"), "where": where,
                                             "msg": str(e)[:200]}])[-30:]


def fetch_events(demo, vix):
    """Scheduled events, crude oil, USD/INR, risk headlines and the results calendar."""
    today = datetime.now(IST).date()
    cal = events.calendar(today)
    comm = {}
    for key, name, seg in (("CRUDE", "Crude oil (MCX)", "MCX_COMM"), ("USDINR", "USD/INR", "NSE_CURRENCY")):
        try:
            if demo:
                c = demo_candles(key)
                f = (6000 if key == "CRUDE" else 88) / c[0]["o"]
                c = [dict(x, o=x["o"] * f, h=x["h"] * f, l=x["l"] * f, c=x["c"] * f) for x in c]
            elif key in COMMODITY:
                sid, inst = COMMODITY[key]
                c = dhan_candles(sid, "5", seg, inst)
                time.sleep(0.25)
            else:
                continue
            today_c, before = market.session(c)
            comm[key] = events.commodity_view(name, today_c or c, before[-1]["c"] if before else None)
        except Exception as e:                         # optional: never stop the scan for it
            warn(key, e)
    news = events.headlines()
    results = events.results_calendar()
    HEALTH["sources"].update(news=len(news), results=len(results), crude="CRUDE" in comm, usdinr="USDINR" in comm)
    if demo and not results:                           # show what a results warning looks like
        results = {s: (today + timedelta(days=1 + i % 3)).isoformat() for i, s in enumerate(DEMO_SYMBOLS[::25])}
    risk = events.risk_level(news, cal, vix, comm.get("CRUDE"))
    return {"calendar": cal, "crude": comm.get("CRUDE"), "usdinr": comm.get("USDINR"),
            "news": news, "results": results, "risk": risk}


_last_chain = [0.0]


def option_chain(sid, expiry, segs=("NSE_EQ", "NSE_FNO")):
    """Dhan option chain for one stock (or index) and expiry (1 request every 3 seconds)."""
    for seg in segs:
        wait = 3.1 - (time.time() - _last_chain[0])
        if wait > 0:
            time.sleep(wait)
        _last_chain[0] = time.time()
        try:
            d = dhan_post("/optionchain", {"UnderlyingScrip": int(sid), "UnderlyingSeg": seg, "Expiry": expiry}, retries=2)
        except DhanError:
            continue
        data = d.get("data") if isinstance(d, dict) else None
        if isinstance(data, dict) and data.get("oc"):
            return data
    return None


GEX_CACHE = {}


def nifty_gex(demo, spot):
    """NIFTY dealer gamma exposure from the nearest-expiry option chain (refreshed every 5 minutes)."""
    if not spot:
        return None
    hit = GEX_CACHE.get("nifty")
    if hit and time.time() - hit[0] < 300:
        return hit[1]
    try:
        if demo:
            chain = gex.demo_chain(spot)
        else:
            expiry = EXPIRY.get("nifty")
            chain = option_chain(INDEXES["NIFTY"], expiry, ("IDX_I",)) if expiry else None
        days = (datetime.strptime(EXPIRY["nifty"], "%Y-%m-%d").date() - datetime.now(IST).date()).days \
            if EXPIRY.get("nifty") else 5
        g = gex.analyse(chain, float((chain or {}).get("last_price") or spot), days=max(days, 0) + 0.5) if chain else None
        if g:
            g["expiry"] = EXPIRY.get("nifty")
            g["chain"] = bnf.chain_view(chain, float((chain or {}).get("last_price") or spot))   # PCR, walls, max pain
    except Exception as e:                             # extra information: never stop the scan
        warn("NIFTY GEX", e)
        g = hit[1] if hit else None
    GEX_CACHE["nifty"] = (time.time(), g)
    HEALTH["sources"]["gex"] = bool(g)
    return g


def option_plan(sym, sid, side, plan, spot, demo, on_fut=False):
    """Call (buy) or put (sell) to trade instead of the stock, with entry/SL/targets.
    on_fut: the plan's levels are the futures' (spot is then the futures' price)."""
    kind = "CE" if side == "bull" else "PE"
    today = datetime.now(IST).date()
    try:
        if demo:
            exps, d0 = [], today.replace(day=1)
            for m in range(3):                         # last Tuesday of this and the next two months
                first = (d0 + timedelta(days=32 * m)).replace(day=1)
                last = (first + timedelta(days=32)).replace(day=1) - timedelta(days=1)
                exps.append((last - timedelta(days=(last.weekday() - 1) % 7)).isoformat())
            expiry, rolled = options.choose_expiry(exps, today)
            step = options.demo_strike_step(spot)
            strikes = [round(spot / step) * step + i * step for i in range(-5, 6)]
            strike = options.strikes_near(strikes, plan["entry"], kind)[0]
            days = (datetime.fromisoformat(expiry).date() - today).days
            iv = 28 + (hash(sym) % 12)
            ltp, delta, gamma = options.bs(spot, strike, days, iv, kind)
            opt = {"ltp": ltp, "delta": delta, "gamma": gamma, "iv": iv, "oi": 120000, "volume": 5000, "spread_pct": 1.2}
            lot = max(1, round(600000 / spot / 25) * 25)
            return options.plan(kind, opt, spot, plan, lot, expiry, rolled, strike)
        chains = OPTIONS.get(sym)
        if not chains:
            return None
        expiry, rolled = options.choose_expiry(list(chains), today)
        if not expiry:
            return None
        strikes = sorted({k for (k, t) in chains[expiry] if t == kind})
        data = option_chain(sid, expiry)
        if not data:
            return None
        stock = float(data.get("last_price") or 0)
        basis = (spot - stock) if on_fut and spot and stock else 0   # futures levels: strikes at entry less the premium
        near = options.strikes_near(strikes, plan["entry"] - basis, kind)
        spot = spot if basis else (stock or spot)
        got = [(k, options.from_chain(data, kind, k)) for k in near]
        got = [(k, o) for k, o in got if o]
        best = next(((k, o) for k, o in got if options.usable(o)), got[0] if got else None)
        if not best:
            return None
        return options.plan(kind, best[1], spot, plan, LOTS.get(sym), expiry, rolled, best[0])
    except Exception as e:                             # options are extra: never stop the scan
        warn(f"{sym} option", e)
        return None


def add_event_info(c, ev, demo, news=True):
    """Event / crude / rupee / results flags and the latest company news on one pick."""
    today = datetime.now(IST).date()
    c["flags"] = events.stock_flags(c["symbol"], picks.sector_of(c["symbol"]), c["side"], ev.get("crude"),
                                    ev.get("usdinr"), ev.get("calendar", []), ev.get("results", {}).get(c["symbol"]), today)
    if news and not demo:
        c["news"] = events.stock_news(NAMES.get(c["symbol"], c["symbol"]), c["symbol"])


def intraday_list(fresh=()):
    """Every intraday pick given today, once each (newest first), with its live trade status."""
    out = []
    for r in sorted(TRADES.rows, key=lambda r: -r["picked_at"]):
        c = dict(r.get("card") or {"symbol": r["symbol"], "side": r["side"], "plan": {}})
        c["plan"] = dict(c.get("plan") or {}, entry=r["entry"], sl=r["sl"], t1=r["t1"], t2=r["t2"])
        c["trade"] = {k: r.get(k) for k in ("status", "result_r", "revised", "t2_now", "last", "triggered_at", "exit_at")}
        c["since"] = datetime.fromtimestamp(r["picked_at"], IST).strftime("%H:%M")
        c["option"] = r.get("option") or c.get("option")
        if r.get("last") is not None:
            c["price"] = r["last"]
        c["fresh"] = r["symbol"] in fresh
        out.append(c)
    return out


# ── MCX gold & silver (positional, daily candles) ───────────────────────────
BULLION_EVERY = 30                                     # minutes between refreshes while MCX is open
BULLION_WAKE = threading.Event()
BULLION_CANDLES = {}                                   # "GOLD" / "SILVER" -> daily candles of the near contract
BULLION_SYMBOLS = {s for rows in bullion.CONTRACTS.values() for s, _, _ in rows}


def mcx_contracts():
    """{symbol: [(expiry, security id)]} for MCX gold and silver futures still trading, and the
    USD/INR futures id."""
    today = datetime.now(IST).strftime("%Y-%m-%d")
    out, usd = {}, None
    with open(scrip_master(), encoding="utf-8", errors="replace", newline="") as f:
        for row in csv.DictReader(f):
            exch, inst = row.get("SEM_EXM_EXCH_ID"), row.get("SEM_INSTRUMENT_NAME")
            sym = row.get("SEM_TRADING_SYMBOL", "")
            expiry = (row.get("SEM_EXPIRY_DATE") or "")[:10]
            if expiry <= today:
                continue
            if exch == "MCX" and inst == "FUTCOM" and sym.split("-")[0] in BULLION_SYMBOLS:
                out.setdefault(sym.split("-")[0], []).append((expiry, row["SEM_SMST_SECURITY_ID"]))
            elif exch == "NSE" and inst == "FUTCUR" and sym.startswith("USDINR-") and (not usd or expiry < usd[0]):
                usd = (expiry, row["SEM_SMST_SECURITY_ID"])
    return out, usd[1] if usd else None


def demo_bullion(metal):
    """Two years of made-up daily candles: gold trending up, silver up but stretched."""
    rng = random.Random(metal + "bullion")
    price, drift, vol = (72000, .0009, .009) if metal == "GOLD" else (82000, .0011, .015)
    if metal == "USDINR":
        price, drift, vol = 84.0, .0001, .002
    day, out = (int(time.time()) + 19800) // 86400 - 730, []
    while day <= (int(time.time()) + 19800) // 86400 - 1:
        day += 1
        if (day + 3) % 7 >= 5:
            continue
        o = price
        c = o * (1 + drift + rng.gauss(0, vol))
        out.append({"t": day * 86400 - 19800, "o": o, "h": max(o, c) * (1 + abs(rng.gauss(0, vol / 2))),
                    "l": min(o, c) * (1 - abs(rng.gauss(0, vol / 2))), "c": c, "v": int(rng.uniform(5e3, 2e4))})
        price = c
    return out


def mcx_open(now=None):
    now = now or datetime.now(IST)
    return now.weekday() < 5 and (9, 0) <= (now.hour, now.minute) <= (23, 30)


def bullion_once():
    demo, today = DEMO, datetime.now(IST).strftime("%Y-%m-%d")
    if not demo and not SETTINGS.get("advanced"):
        return                                         # Gold & Silver is hidden: don't spend Dhan requests on it
    if demo:
        contracts = {s: [(_add_days(today, 38), s + "1"), (_add_days(today, 98), s + "2")]
                     for s in BULLION_SYMBOLS}
        daily = {m: demo_bullion(m) for m in ("GOLD", "SILVER", "USDINR")}
    else:
        contracts, usd_id = mcx_contracts()
        daily = {}
        for metal in ("GOLD", "SILVER"):
            rows = sorted(contracts.get(metal, []))
            if not rows:
                raise DhanError(f"No {metal} futures found in Dhan's MCX contract list.", fatal=False)
            daily[metal] = dhan_daily(rows[0][1], "MCX_COMM", "FUTCOM", days=730)
            time.sleep(0.25)
        try:
            daily["USDINR"] = dhan_daily(usd_id, "NSE_CURRENCY", "FUTCUR", days=150) if usd_id else []
        except DhanError as e:
            if e.fatal:
                raise
            daily["USDINR"] = []
    metals = []
    for metal in ("GOLD", "SILVER"):
        r = bullion.screen(metal, daily[metal])
        if r:
            metals.append(r)
            with LOCK:
                BULLION_CANDLES[metal] = daily[metal]
    view = {"metals": metals, "ratio": bullion.ratio_view(daily["GOLD"], daily["SILVER"]),
            "usdinr": bullion.usdinr_view(daily.get("USDINR") or []),
            "contracts": bullion.contract_plan({s: contracts.get(s, []) for s in sorted(BULLION_SYMBOLS)}, today),
            "updated": datetime.now(IST).strftime("%d %b %H:%M"), "error": None}
    if not metals:
        view["error"] = "Dhan returned too little daily history for gold and silver futures."
    set_state(bullion=view)


def _add_days(d, n):
    return (datetime.strptime(d, "%Y-%m-%d") + timedelta(days=n)).strftime("%Y-%m-%d")


def bullion_loop():
    while True:
        try:
            bullion_once()
        except DhanError as e:
            set_state(bullion=dict(STATE.get("bullion") or {}, error=str(e)))
        except Exception as e:
            set_state(bullion=dict(STATE.get("bullion") or {}, error=f"Gold & silver scan failed: {e}"))
        wait = BULLION_EVERY * 60 if mcx_open() or DEMO else 3 * 3600
        BULLION_WAKE.wait(wait)
        BULLION_WAKE.clear()


# ── Results breakouts: mid caps at a new 52-week high after their results ─────────────────
RESULTS = trades.ResultsBook(SETTINGS_DIR)             # followed for up to 25 sessions
RESULT_PICKS = {}                                      # symbol -> (pick, daily candles) for the chart
RES_DAILY = {}                                         # symbol -> (IST date, ~400 days of daily candles)
RUNS_FILE = SETTINGS_DIR / "runs.json"


def runs_read():
    try:
        r = json.loads(RUNS_FILE.read_text(encoding="utf-8"))
        return r if isinstance(r, list) else []
    except (OSError, ValueError):
        return []


def runs_write(runs):
    try:
        tmp = RUNS_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(runs[-30:]), encoding="utf-8")
        os.replace(tmp, RUNS_FILE)
    except OSError:
        pass


def run_started():
    """Note this start; returns how the previous run ended ("stopped", "watchdog" or None = crashed / killed)."""
    runs = runs_read()
    prev = runs[-1].get("end") if runs else "stopped"
    runs.append({"start": HEALTH["started"], "end": None, "prev_end": prev})
    runs_write(runs)
    return prev


def run_ended(how):
    runs = runs_read()
    if runs and runs[-1].get("start") == HEALTH["started"]:
        runs[-1]["end"] = how
        runs_write(runs)


def restarts_today():
    """[(HH:MM, how the run before it ended)] for today's starts after the first."""
    today = datetime.now(IST).date()
    out = []
    for r in runs_read():
        t = datetime.fromtimestamp(r["start"], IST)
        if t.date() == today:
            out.append((t.strftime("%H:%M"), r.get("prev_end")))
    return out


CACHE_FILE = SETTINGS_DIR / "daily-cache.pkl"
CACHE_LOCK = threading.Lock()


def save_daily_cache():
    """Keep today's daily candles on disk, so a restart (every update restarts the scanner) doesn't fetch them
    all again: with futures that was 400+ Dhan calls and a first scan of about 15 minutes (18 Dec 2026)."""
    if DEMO:
        return
    today = datetime.now(IST).date()
    with CACHE_LOCK:
        try:
            data = {name: {k: v for k, v in list(book.items()) if isinstance(v, tuple) and v and v[0] == today}
                    for name, book in (("daily", DAILY), ("res", RES_DAILY))}
            tmp = CACHE_FILE.with_suffix(".tmp")
            with open(tmp, "wb") as f:
                pickle.dump({"day": today, **data}, f)
            os.replace(tmp, CACHE_FILE)
        except (OSError, pickle.PicklingError, TypeError) as e:
            print(f"Couldn't save the daily candles: {e}", file=sys.stderr)


def load_daily_cache():
    """Today's daily candles saved by the last run (nothing from an earlier day). Returns how many."""
    try:
        with open(CACHE_FILE, "rb") as f:
            saved = pickle.load(f)                     # our own file, written above
    except (OSError, ValueError, EOFError, pickle.UnpicklingError, AttributeError, KeyError, ImportError):
        return 0
    if not isinstance(saved, dict) or saved.get("day") != datetime.now(IST).date():
        return 0
    for book, name in ((DAILY, "daily"), (RES_DAILY, "res")):
        for k, v in (saved.get(name) or {}).items():
            book.setdefault(k, v)
    return len(saved.get("daily") or {}) + len(saved.get("res") or {})
RES_WAKE = threading.Event()
RES_BT = {}                                            # "day", "cmp": the rule variants on ~2 years of history
MIDCAP_URLS = ("https://niftyindices.com/IndexConstituent/ind_niftymidcap150list.csv",
               "https://nsearchives.nseindia.com/content/indices/ind_niftymidcap150list.csv",
               "https://archives.nseindia.com/content/indices/ind_niftymidcap150list.csv")


def midcap_list():
    """Nifty Midcap 150 constituents {symbol: industry}, refreshed weekly from Nifty Indices / NSE (cached)."""
    f = SETTINGS_DIR / "midcap150.json"
    try:
        cached = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cached = None
    if cached and time.time() - cached.get("at", 0) < 7 * 86400 and cached.get("symbols"):
        return cached["symbols"]
    for url in MIDCAP_URLS:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": events.UA, "Accept": "text/csv,*/*"})
            with urllib.request.urlopen(req, timeout=20) as r:
                syms = earnings.parse_index_csv(r.read().decode("utf-8", "replace"))
            if len(syms) >= 100:
                SETTINGS_DIR.mkdir(parents=True, exist_ok=True)
                f.write_text(json.dumps({"at": time.time(), "symbols": syms}), encoding="utf-8")
                return syms
        except Exception:
            continue
    return (cached or {}).get("symbols")               # an older list beats none


def demo_long_daily(sym):
    """Made-up ~300 sessions of daily candles; some demo stocks get a results jump to a 52-week high."""
    rng = random.Random(sym + "long")
    jump = rng.random() < 0.3
    p, out = rng.uniform(150, 3000), []
    day0 = datetime.now(IST).date() - timedelta(days=1100)
    i = 0
    d = day0
    while d <= datetime.now(IST).date():
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    rows = []
    n = len(out)
    cap = None
    for i, dd in enumerate(out):
        t = int(datetime(dd.year, dd.month, dd.day, tzinfo=IST).timestamp())
        o = p
        if jump and i == n - 7:
            o, c = p * 1.04, p * 1.09
        else:
            c = o * (1 + rng.gauss(0.0005 if not jump or i > n - 7 else 0.0003, 0.013))
        if jump and i < n - 7:
            cap = cap or p * 1.18
            c = min(c, cap)
        h, l = max(o, c) * (1 + abs(rng.gauss(0, .005))), min(o, c) * (1 - abs(rng.gauss(0, .005)))
        rows.append({"t": t, "o": o, "h": h, "l": l, "c": c, "v": (4e6 if jump and i == n - 7 else 1e6 * rng.uniform(.6, 1.4))})
        p = c
    return rows


def res_daily(sym, sid, demo):
    if demo:
        return demo_long_daily(sym)
    today = datetime.now(IST).date()
    hit = RES_DAILY.get(sym)
    if not hit or hit[0] != today:
        RES_DAILY[sym] = (today, dhan_daily(sid, days=1100))   # ~3 years: 52-week highs + the backtest
        time.sleep(0.25)
    return RES_DAILY[sym][1]


def results_once():
    """Scan the mid caps for results breakouts; lock in the list after the close; follow the trades."""
    demo = DEMO
    set_state(results=dict(STATE.get("results") or {}, status="scanning"))
    if demo:
        uni, source = {s: "" for s in DEMO_SYMBOLS[:60]}, "demo stocks"
    else:
        if not ALL_EQUITY:
            fno_stocks()
        mids = midcap_list()
        uni, source = (mids, "Nifty Midcap 150") if mids else ({s: "" for s in FUTURES}, "F&O stocks (the mid-cap list couldn't be fetched)")
    rec = {} if demo else events.recent_results(40)
    if demo:                                           # demo: no results calendar, the big-volume day stands in
        rec = {}
    try:
        nifty_d = demo_long_daily("NIFTY") if demo else index_daily("NIFTY", INDEXES["NIFTY"], False, None, days=1100)
    except DhanError as e:
        if e.fatal:
            raise
        nifty_d = []
    cands, daily_of, failed = [], {}, 0
    open_syms = {r["symbol"] for r in RESULTS.open_rows()}
    for sym in sorted(set(uni) | open_syms):
        sid = sym if demo else ALL_EQUITY.get(sym)
        if not sid:
            continue
        try:
            d = res_daily(sym, sid, demo)
        except DhanError as e:
            if e.fatal:
                raise
            failed += 1
            continue
        daily_of[sym] = d
    # Backtest the rule variants once a day on the same history; the ⭐ variant is used live.
    today = datetime.now(IST).date()
    if RES_BT.get("day") != today and daily_of:
        set_state(results=dict(STATE.get("results") or {}, status="backtesting"))
        past = {} if demo else events.past_results(1000)
        for k, v in rec.items():
            past.setdefault(k, [])
            if v not in past[k]:
                past[k] = sorted(past[k] + [v])
        hist = {s: daily_of[s] for s in uni if s in daily_of}
        RES_BT.update(day=today, cmp=earnings.compare(hist, nifty_d, past, trades.ResultsBook),
                      stocks=len(hist), dated=sum(1 for s in hist if past.get(s)),
                      since=min((datetime.fromtimestamp(d[260]["t"], IST).strftime("%d %b %Y") for d in hist.values()
                                 if len(d) > 280), default=None))
    star = next((v for v in RES_BT.get("cmp") or [] if v.get("pick")), None)
    rules = star["rules"] if star else {}
    for sym in uni:
        d = daily_of.get(sym)
        if not d:
            continue
        rd = rec.get(sym)
        rday = analysis._day(int(datetime.fromisoformat(rd).replace(tzinfo=IST).timestamp())) if rd else None
        c = earnings.analyse(sym, d, rday, nifty_d, NAMES.get(sym), rules)
        if c:
            c["sector"] = uni.get(sym) or picks.sector_of(sym)
            c["spark"] = [round(x["c"], 2) for x in d[-60:]]
            cands.append(c)
    buys, watch = earnings.rank(cands)
    rcfg = risk.config(SETTINGS)
    free = max(0, rcfg["results_max"] - len(RESULTS.open_rows()))
    for i, c in enumerate(buys):
        c["size"] = risk.size_stock(c["plan"], rcfg, btst=True)
        c["take"] = i < free
    now = time.time()
    closed_today = not demo and today.weekday() < 5 and datetime.now(IST).strftime("%H:%M") >= "15:45"
    for c in buys:                                     # the day's list is locked in after the close
        d = daily_of.get(c["symbol"]) or []
        if closed_today and c["take"] and d and datetime.fromtimestamp(d[-1]["t"], IST).date() == today:
            c["mood"] = mood_now()
            if RESULTS.record(c, now):
                RESULTS.rows[-1].update(wa=[], card={"size": c.get("size")})
                RESULTS.save()
                alert("results", notify.results_new(c), RESULTS.rows[-1], "new")
    RESULTS.update({s: daily_of[s] for s in open_syms | {r["symbol"] for r in RESULTS.rows} if s in daily_of}, now)
    book_notify(RESULTS, "results")
    with LOCK:
        RESULT_PICKS.clear()
        RESULT_PICKS.update({c["symbol"]: (c, daily_of[c["symbol"]]) for c in buys + watch if c["symbol"] in daily_of})
    if not demo:
        save_daily_cache()
    set_state(results={"status": "done", "source": source, "universe": len(uni), "failed": failed,
                       "results_known": len(rec), "at": datetime.now(IST).strftime("%d %b %H:%M"),
                       "picks": buys[:10], "watch": watch[:10], "book": RESULTS.view(), "demo": demo,
                       "rules": star["name"] if star else "Current rules", "edge": bool(star),
                       "bt": {k: RES_BT.get(k) for k in ("cmp", "stocks", "dated", "since")}})


def results_loop():
    """At start, then every market day after the close (16:05), or when asked to."""
    RES_WAKE.wait(60)                                  # let the first market scan go first
    RES_WAKE.clear()
    while True:
        try:
            results_once()
        except DhanError as e:
            set_state(results=dict(STATE.get("results") or {}, status="error", error=str(e)))
        except Exception as e:
            warn("results breakouts", e)
            set_state(results=dict(STATE.get("results") or {}, status="error", error=f"Results scan failed: {e}"))
        now = datetime.now(IST)
        nxt = now.replace(hour=16, minute=5, second=0, microsecond=0)
        if nxt <= now:
            nxt += timedelta(days=1)
        while nxt.weekday() >= 5:
            nxt += timedelta(days=1)
        RES_WAKE.wait((nxt - now).total_seconds())
        RES_WAKE.clear()


# ── Market Pulse: the whole market's mood ───────────────────────────────────────────────────
PULSE_WAKE = threading.Event()
PULSE_DAILY = {}                                       # index name -> (IST date, daily candles)


def pulse_history():
    f = SETTINGS_DIR / "pulse.json"
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def pulse_save(h):
    try:
        SETTINGS_DIR.mkdir(parents=True, exist_ok=True)
        (SETTINGS_DIR / "pulse.json").write_text(json.dumps(h), encoding="utf-8")
    except OSError:
        pass


def mid_breadth():
    """From the mid caps' daily candles (the results scan): % above the 50-day average, new 52-week highs/lows."""
    rows = [v[1] for v in RES_DAILY.values() if v and len(v[1]) >= 60]
    if len(rows) < 30:
        return None
    above = sum(1 for d in rows if d[-1]["c"] > sum(x["c"] for x in d[-50:]) / 50)
    hi = sum(1 for d in rows if len(d) > 251 and d[-1]["h"] >= max(x["h"] for x in d[-251:-1]))
    lo = sum(1 for d in rows if len(d) > 251 and d[-1]["l"] <= min(x["l"] for x in d[-251:-1]))
    return {"n": len(rows), "above50": round(100 * above / len(rows)), "highs": hi, "lows": lo}


def pulse_once():
    demo = DEMO
    sources = {}
    snap = pulse.demo_snapshot() if demo else pulse.nse_indices()
    sources["NSE indices"] = bool(snap)
    snap = snap or {}
    # Trends from Dhan daily candles (once a day per index).
    trends = {}
    today = datetime.now(IST).date()
    names = [n for n, _ in pulse.ALL] if demo else list(INDEX_IDS)
    for name in names:
        try:
            hit = PULSE_DAILY.get(name)
            after_close = market_open() is False and datetime.now(IST).strftime("%H:%M") >= "15:40" and today.weekday() < 5
            # After the close, fetch again (every 30 minutes) until today's candle is in: tomorrow's outlook needs it.
            stale_close = bool(hit and hit[1]) and after_close and not demo and \
                datetime.fromtimestamp(hit[1][-1]["t"], IST).date() != today and time.time() - hit[2] > 1800
            if not hit or hit[0] != today or stale_close:
                d = demo_long_daily(name) if demo else dhan_daily(INDEX_IDS[name], "IDX_I", "INDEX",
                                                                  days=1100 if name == "NIFTY 50" else 400)
                PULSE_DAILY[name] = (today, d, time.time())
                if not demo:
                    time.sleep(0.25)
            trends[name] = pulse.trend_of(PULSE_DAILY[name][1])
        except DhanError as e:
            if e.fatal:
                break
        except Exception as e:
            warn(f"Pulse {name}", e)
    sources["Dhan index trends"] = bool(trends)
    # FII / DII cash, kept day by day.
    hist = pulse_history()
    if demo:
        fii = pulse.demo_fii()
    else:
        cash = pulse.nse_fii_cash()
        sources["NSE FII/DII cash"] = bool(cash)
        fii = hist.get("fii") or []
        if cash and cash.get("fii") and cash["fii"].get("net") is not None:
            row = {"date": cash.get("date") or today.strftime("%d-%b-%Y"), "fii": cash["fii"]["net"],
                   "dii": (cash.get("dii") or {}).get("net"), "fii_buy": cash["fii"].get("buy"), "fii_sell": cash["fii"].get("sell")}
            fii = [x for x in fii if x["date"] != row["date"]] + [row]
            hist["fii"] = fii[-60:]
            pulse_save(hist)
    pos = pulse.demo_positioning() if demo else pulse.fii_positioning(10, today)
    if not demo:
        sources["NSE FII positions"] = bool(pos)
    gx = (GEX_CACHE.get("nifty") or (0, None))[1] or {}
    pcr = (gx.get("chain") or {}).get("pcr")
    mk = STATE.get("market") or {}
    vix = (mk.get("vix") or {}).get("price")
    vd = (DAILY.get("LONGINDIAVIX") or (None, None))[1] or (DAILY.get("IDX" + INDEXES["INDIAVIX"]) or (None, None))[1]
    vix_pct = bnf.vix_on(vd, analysis._day(time.time()))[1] if vd else None
    mb = mid_breadth()

    def view(name):
        sn, tr = snap.get(name) or {}, trends.get(name) or {}
        if not sn and not tr:
            return None
        return {"name": name, "short": pulse.short(name), "pct": sn.get("pct"), "last": sn.get("last") or tr.get("last"),
                "adv": sn.get("adv"), "dec": sn.get("dec"), "pe": sn.get("pe"), "y1": sn.get("y1"),
                "w1": tr.get("w1"), "m1": tr.get("m1") if tr.get("m1") is not None else sn.get("m1"), "m3": tr.get("m3"),
                "trend": tr.get("label"), "above": tr.get("above"), "of": tr.get("of"), "from_high": tr.get("from_high")}
    broad = [v for v in (view(n) for n, _ in pulse.BROAD) if v]
    bench = view("NIFTY 50") or {}
    secs = [v for v in (view(n) for n, _ in pulse.SECTORS) if v]
    for v in secs:
        v["rotation"] = pulse.rotation(v, bench)
    secs.sort(key=lambda v: -(v["pct"] if v["pct"] is not None else (v.get("w1") or 0)))
    sm = view("NIFTY SMALLCAP 250") or view("NIFTY SMALLCAP 100")
    svl = round(sm["m1"] - bench["m1"], 2) if sm and sm.get("m1") is not None and bench.get("m1") is not None else None
    m = pulse.mood(trends.get("NIFTY 50"), snap.get("NIFTY 500"), mb, fii, pos, pcr, vix, vix_pct, svl)
    sec_up = sum(1 for v in secs if (v["pct"] or 0) > 0)
    try:
        ol = market_outlook(demo, m, fii, pos, mk, gx, hist)
    except Exception as e:
        warn("Outlook", e)
        ol = None
    hist = pulse_history() if not demo else hist
    if m and not demo:                                 # the day's mood, for the history line
        hist.setdefault("mood", {})[today.isoformat()] = m["score"]
        hist["mood"] = dict(sorted(hist["mood"].items())[-60:])
        pulse_save(hist)
    set_state(pulse={"at": datetime.now(IST).strftime("%d %b %H:%M"), "demo": demo, "mood": m, "broad": broad, "sectors": secs,
                     "sectors_up": sec_up, "fii": fii[-10:], "positions": pos, "pcr": pcr,
                     "walls": {k: (gx.get("chain") or {}).get(k) for k in ("call_wall", "put_wall", "max_pain")} if gx.get("chain") else None,
                     "vix": vix, "vix_pct": vix_pct, "mid": mb, "small_vs_large": svl, "sources": sources,
                     "history": (hist.get("mood") or {}) if not demo else {}, "outlook": ol})


OUTLOOK_WF = {}                                        # (kind, last bar date) -> walk-forward test


def _next_weekday(d):
    d += timedelta(days=1)
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d


def market_outlook(demo, m, fii, pos, mk, gx, hist):
    """Tomorrow and next week for NIFTY: odds from similar past days/weeks, nudged by the flows,
    with the walk-forward test and the live track record."""
    hit = PULSE_DAILY.get("NIFTY 50")
    d = hit[1] if hit else None
    if not d or len(d) < 200:
        return None
    last = datetime.fromtimestamp(d[-1]["t"], IST).date()
    # Day
    p = outlook.analogue(d, len(d) - 1)
    if not p:
        return None
    fii_today = fii[-1]["fii"] if fii and fii[-1].get("date") and _same_day(fii[-1]["date"], last) else None
    lchg = (pos[-1]["long_pct"] - pos[-2]["long_pct"]) if len(pos) >= 2 and pos[-1]["date"] == last.isoformat() \
        and pos[-1]["long_pct"] is not None and pos[-2]["long_pct"] is not None else None
    vchg = (mk.get("vix") or {}).get("pct") if last == datetime.now(IST).date() else None
    q = outlook.nudge(p, (m or {}).get("score"), fii_today, lchg, vchg)
    v = outlook.verdicts(q)
    target = _next_weekday(last)
    a = outlook.atr_list(d)[-1]
    lv = outlook.levels(d)
    ch = gx.get("chain") or {}
    key = ("day", last)
    if key not in OUTLOOK_WF:
        OUTLOOK_WF[key] = outlook.walk_forward(d)
    day = dict(q, verdict=v, target=target.isoformat(), target_txt=target.strftime("%a %d %b"),
               based_on=last.strftime("%a %d %b"), levels=dict(lv, call_wall=ch.get("call_wall"), put_wall=ch.get("put_wall")),
               summary=outlook.summary(v, q, target.strftime("%A"), q["move_med"] / 100 * d[-1]["c"]),
               test=OUTLOOK_WF[key], features=None)
    # Week: from the last complete week (Friday close), or the week before while this one is running.
    w = outlook.weekly(d)
    week_done = last.weekday() == 4
    wbars = w if week_done else w[:-1]
    wk = None
    if len(wbars) > 70:
        pw = outlook.analogue(wbars, len(wbars) - 1, k=30, flat=outlook.FLAT_WEEK, start=30)
        if pw:
            qw = outlook.nudge(pw, (m or {}).get("score"), sum(x["fii"] for x in fii[-5:]) / 3 if fii else None, None, None)
            vw = outlook.verdicts(qw)
            wend = datetime.fromtimestamp(wbars[-1].get("t_end", wbars[-1]["t"]), IST).date()
            mon = wend + timedelta(days=(7 - wend.weekday()))
            fri = mon + timedelta(days=4)
            kw = ("week", wend)
            if kw not in OUTLOOK_WF:
                OUTLOOK_WF[kw] = outlook.walk_forward(wbars, last=80, k=30, flat=outlook.FLAT_WEEK, first=60, start=30)
            evs = [e for e in events.calendar(mon - timedelta(days=1)) if mon.isoformat() <= e["date"] <= fri.isoformat()]
            tue = mon + timedelta(days=1)
            notes = [f'{e["name"]} ({datetime.fromisoformat(e["date"]).strftime("%a %d %b")})' for e in evs]
            notes.append(f"NIFTY weekly expiry {tue.strftime('%a %d %b')}")
            if (tue + timedelta(days=7)).month != tue.month:
                notes.append("monthly F&O expiry that Tuesday (bigger moves around expiry)")
            wk = dict(qw, verdict=vw, target=mon.isoformat(), target_txt=f"{mon.strftime('%d %b')}–{fri.strftime('%d %b')}",
                      based_on=f"week to {wend.strftime('%d %b')}", levels=outlook.levels(wbars), events=notes,
                      summary=outlook.summary({**vw, "open": None}, qw, "Next week" if week_done else "This week",
                                              qw["move_med"] / 100 * d[-1]["c"]), test=OUTLOOK_WF[kw], features=None)
            if not week_done:
                wk["note"] = "The week is still running: this is the forecast made at last Friday's close."
    # Log today's forecasts, grade the old ones.
    rec = hist.setdefault("outlook", {"day": {}, "week": {}})
    if not demo:
        rec["day"].setdefault(day["target"], {k: v[k]["pick"] for k in ("direction", "type", "open")} | {"ref_dir": p["ref_dir"]})
        if wk:
            rec["week"].setdefault(wk["target"], {k: wk["verdict"][k]["pick"] for k in ("direction", "type")} | {"ref_dir": wk["ref_dir"]})
    graded = []
    idx = {datetime.fromtimestamp(c["t"], IST).date().isoformat(): i for i, c in enumerate(d)}
    for t, f in sorted(rec["day"].items()):
        i = idx.get(t)
        if i and i > 0:
            act = outlook.actual(d, i - 1, outlook.FLAT_DAY, f["ref_dir"])
            graded.append({"date": t, **{k: f[k] == act[k] for k in ("direction", "type", "open")}, "move": act["move"]})
    rec["day"] = dict(sorted(rec["day"].items())[-90:])
    rec["week"] = dict(sorted(rec["week"].items())[-30:])
    if not demo:
        pulse_save(hist)
    g = graded[-30:]
    track = {"n": len(g), **{k: sum(1 for x in g if x[k]) for k in ("direction", "type", "open")}} if g else None
    return {"day": day, "week": wk, "track": track, "recent": g[-10:]}


def _same_day(txt, d):
    try:
        return datetime.strptime(txt, "%d-%b-%Y").date() == d
    except ValueError:
        return False


def pulse_loop():
    PULSE_WAKE.wait(20)
    PULSE_WAKE.clear()
    while True:
        try:
            pulse_once()
        except Exception as e:
            warn("Market Pulse", e)
        PULSE_WAKE.wait(600 if market_open() or DEMO else 3600)
        PULSE_WAKE.clear()


# ── Expiry CAS: the closing-auction trade on NIFTY / SENSEX expiry days ───────────────────────
CAS_LIVE = {}                                          # "NIFTY"/"SENSEX" -> {"close", "history": [(t, close)], "at"}
CAS_WAKE = threading.Event()
CAS_FROM, CAS_UNTIL = "15:08", "15:42"


CAS_BT = {}                                            # the bhavcopy check of past expiries (shown on the CAS card)


def cas_backtest_job():
    """Past NIFTY / SENSEX expiries since the auction began: last trade vs settlement, from the bhavcopy.
    Each day's file is read once (kept in bhav_cas.json)."""
    f = SETTINGS_DIR / "bhav_cas.json"
    try:
        saved = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        saved = {}
    seen = {"NSE": False, "BSE": False}

    def fetcher(exch, d):
        rows = bhav.fetch(exch, d)
        if rows is not None:
            seen[exch] = True
        return rows
    CAS_BT.update(status="running")
    res, cache = bhav.cas_backtest(datetime.now(IST).date(), LOTS, saved.get("cache"), fetcher=fetcher)
    for k in ("NSE", "BSE"):
        seen[k] = seen[k] or any(v for key, v in cache.items() if key.startswith("NIFTY" if k == "NSE" else "SENSEX"))
    out = {"at": datetime.now(IST).strftime("%d %b %H:%M"), "summary": bhav.summary(res), "access": seen,
           "results": [{k: r[k] for k in ("date", "symbol", "close", "count", "best", "sum_top3_lot")} for r in res][-30:]}
    try:
        SETTINGS_DIR.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps({"cache": cache, "out": out}), encoding="utf-8")
    except OSError:
        pass
    CAS_BT.clear()
    CAS_BT.update(out, status="done", day=datetime.now(IST).date().isoformat())


def cas_bt_due():
    now = datetime.now(IST)
    if not CAS_BT:                                     # after a restart: show the saved result first
        try:
            out = json.loads((SETTINGS_DIR / "bhav_cas.json").read_text(encoding="utf-8")).get("out")
            if out:
                CAS_BT.update(out, status="done", day=None)
        except (OSError, ValueError):
            pass
    return CAS_BT.get("status") != "running" and CAS_BT.get("day") != now.date().isoformat() \
        and (now.strftime("%H:%M") >= "17:00" or not CAS_BT.get("at"))


def cas_today():
    """Which indices expire today ([("NIFTY", expiry), ...]) while the auction still settles them."""
    today = datetime.now(IST).date().isoformat()
    if today > cas.LAST_DAY:
        return []
    return [(k, EXPIRY.get(k.lower())) for k in ("NIFTY", "SENSEX") if EXPIRY.get(k.lower()) == today]


def cas_feed(stop, demo):
    """The CAS Live Feed: indicative index close (and stock IEPs) into CAS_LIVE until `stop` is set."""
    if demo:
        rng = random.Random(datetime.now(IST).strftime("%Y%m%d"))
        close = 24480.0
        while not stop.is_set():
            close += rng.gauss(0, 1.2)
            for p in cas.parse(cas.demo_packets(close, time.time())):
                cas_note(p)
            stop.wait(2)
        return
    subs = [{"ExchangeSegment": "NSE_EQ", "SecurityId": str(ALL_EQUITY[s_])} for s_ in CAS_STOCKS if s_ in ALL_EQUITY] + \
           [{"ExchangeSegment": "BSE_EQ", "SecurityId": str(BSE_IDS[s_])} for s_ in CAS_STOCKS if s_ in BSE_IDS]
    while not stop.is_set():
        ws = None
        try:
            ws = cas.WS(f"{cas.FEED_URL}?token={TOKEN}&clientId={CLIENT_ID}&authType=2")
            ws.sock.settimeout(5)
            ws.send_json({"RequestCode": 23, "InstrumentCount": len(subs), "InstrumentList": subs})
            CAS_LIVE["_feed"] = "connected"
            while not stop.is_set():
                try:
                    m = ws.recv()
                except socket.timeout:
                    continue
                if m is None:
                    break
                if isinstance(m, bytes):
                    for p in cas.parse(m):
                        if p["type"] == "disconnect":
                            CAS_LIVE["_feed"] = f"disconnected by Dhan (code {p['reason']})"
                        cas_note(p)
        except Exception as e:                         # reconnect after a short wait
            CAS_LIVE["_feed"] = f"feed error: {e}"
            warn("CAS feed", e)
        finally:
            if ws:
                try:
                    ws.send_json({"RequestCode": 12})
                except OSError:
                    pass
                ws.close()
        stop.wait(5)


def cas_note(p):
    if p["type"] == "index":
        k = cas.index_key(p["name"])
        if k and p["close"] > 0:
            v = CAS_LIVE.setdefault(k, {"history": []})
            v.update(close=p["close"], at=time.time(), name=p["name"])
            v["history"] = (v["history"] + [(time.time(), p["close"])])[-600:]
    elif p["type"] == "cas":
        CAS_LIVE.setdefault("_stocks", {})[p["security_id"]] = {k: p[k] for k in ("iep", "buy_qty", "sell_qty", "imbalance", "ref")}


def cas_session(idxs, demo):
    """3:08-3:42 PM on an expiry day: follow the indicative close, read the expiring chain every few seconds,
    work out the edges, alert."""
    stop = threading.Event()
    CAS_LIVE.clear()
    threading.Thread(target=cas_feed, args=(stop, demo), daemon=True).start()
    sent, finals = {}, set()
    rcfg = risk.config(SETTINGS)
    try:
        while True:
            now = datetime.now(IST)
            hm = now.strftime("%H:%M")
            if not demo and hm > CAS_UNTIL:
                break
            views = []
            for k, expiry in idxs:
                live = CAS_LIVE.get(k) or {}
                close = live.get("close")
                lot = LOTS.get(k) or (75 if k == "NIFTY" else 20)
                hist = live.get("history") or []
                steady = len(hist) > 3 and time.time() - max((t for t, c in hist if c != close), default=0) > 45
                final = (hm >= "15:35" or demo and len(hist) > 40) and steady
                view = {"index": k, "expiry": expiry, "close": close, "final": final, "lot": lot,
                        "feed": CAS_LIVE.get("_feed") or ("demo" if demo else "connecting"),
                        "history": [c for _, c in hist[-120:]], "at": now.strftime("%H:%M:%S")}
                if close:
                    try:
                        if demo:
                            chain = cas_demo_chain(close, k)
                        else:
                            chain = option_chain(INDEXES[k], expiry, ("IDX_I",))
                    except DhanError as e:
                        if e.fatal:
                            raise
                        chain = None
                    band = cas.band_for(close, hist, final)
                    rows = cas.opportunities(chain, close, band, lot, rcfg["risk_amt"], final) if chain else []
                    view.update(band=band, rows=rows[:12], ladder=cas.ladder(chain, close, 6) if chain else [],
                                chain_ok=bool(chain))
                    for r in rows[:5]:                 # alert the clear ones, each at most every 2 minutes
                        key = (k, r["strike"], r["kind"], r["side"])
                        if r["edge_lot"] >= 300 and time.time() - sent.get(key, 0) > 120:
                            sent[key] = time.time()
                            cas_alert(k, close, final, r, lot)
                    if final and k not in finals:
                        finals.add(k)
                        if alert_on("cas") and not demo:
                            notify.send(f"🔔 {k} auction close is in: {close:,.2f}\nExpiring options now settle at this. "
                                        "Check the Pulse tab for anything still mispriced before 3:40.", 3)
                views.append(view)
            set_state(cas={"status": "live", "views": views, "demo": demo, "bt": dict(CAS_BT)})
            if demo and not CAS_WAKE.is_set():
                CAS_WAKE.wait(4)
                if CAS_WAKE.is_set():
                    break
                continue
            time.sleep(3.2)                            # Dhan's option chain: one request every 3 seconds
    finally:
        stop.set()
        st = dict(STATE.get("cas") or {})
        st["status"] = "done"
        set_state(cas=st)


def cas_alert(k, close, final, r, lot):
    if DEMO or not alert_on("cas"):
        return
    word = "BUY" if r["side"] == "BUY" else "SELL"
    price = r["ask"] if r["side"] == "BUY" else r["bid"]
    text = (f"⚡ CAS {k} · {word} {int(r['strike'])} {r['kind']} at {price:,.2f}\n"
            f"Indicative close {close:,.2f}{' (final)' if final else ''} → settles at {r['settle']:,.2f}. "
            f"Edge ₹{r['edge']:,.2f}/unit after charges = ₹{r['edge_lot']:,}/lot"
            + (f" · max {r['max_lots']} lot{'s' if r.get('max_lots') != 1 else ''} by your risk" if r.get("max_lots") is not None else "")
            + (f" · {r['note']}" if r.get("note") else "")
            + ("" if final else ". The auction is still running: the close can move."))
    notify.send(text, 3)


def cas_demo_chain(close, k):
    """Made-up expiring chain near intrinsic, with a few mispriced strikes (demo only)."""
    step = 50 if k == "NIFTY" else 100
    rng = random.Random(int(close))
    oc, atm = {}, round(close / step) * step
    for i in range(-8, 9):
        st = atm + i * step
        for kind in ("ce", "pe"):
            v = max(0.0, close - st) if kind == "ce" else max(0.0, st - close)
            v += rng.uniform(-0.3, 1.2)
            if (i, kind) in ((-2, "ce"), (2, "pe")):
                v -= 11                                # cheap vs settlement
            if (i, kind) in ((3, "ce"), (-3, "pe")):
                v = 2.6                                # out of the money but still bid
            v = max(0.05, v)
            oc.setdefault(f"{st:.6f}", {})[kind] = {"last_price": round(v, 2), "top_bid_price": round(max(0.05, v - .4), 2),
                                                     "top_ask_price": round(v + .4, 2), "oi": 100000, "volume": 50000}
    return {"oc": oc, "last_price": close}


def cas_loop():
    """Waits for expiry days; runs the session 3:08-3:42 PM. In demo, shows a made-up session."""
    while True:
        try:
            if DEMO:
                cas_session([("NIFTY", datetime.now(IST).date().isoformat())], True)
                CAS_WAKE.clear()
            else:
                now = datetime.now(IST)
                hm = now.strftime("%H:%M")
                idxs = cas_today()
                nxt = sorted(v for v in (EXPIRY.get("nifty"), EXPIRY.get("sensex")) if v)
                after_rules = now.date().isoformat() > cas.LAST_DAY
                if idxs and CAS_FROM <= hm <= CAS_UNTIL and market_open(now) and SETTINGS.get("advanced"):
                    cas_session(idxs, False)
                elif not (STATE.get("cas") or {}).get("status") == "done" or hm < CAS_FROM:
                    set_state(cas={"status": "rules" if after_rules else "idle", "today": [k for k, _ in idxs],
                                   "next": {"nifty": EXPIRY.get("nifty"), "sensex": EXPIRY.get("sensex")},
                                   "window": f"{CAS_FROM}-{CAS_UNTIL}", "last_day": cas.LAST_DAY, "bt": dict(CAS_BT)})
                if not DEMO and cas_bt_due() and not (CAS_FROM <= hm <= CAS_UNTIL):
                    threading.Thread(target=cas_backtest_job, daemon=True).start()
        except Exception as e:
            warn("Expiry CAS", e)
            set_state(cas=dict(STATE.get("cas") or {}, status="error", error=str(e)))
        CAS_WAKE.wait(30)
        CAS_WAKE.clear()


def bullion_payload(symbol):
    with LOCK:
        candles = BULLION_CANDLES.get(symbol)
        m = next((x for x in (STATE.get("bullion") or {}).get("metals", []) if x["symbol"] == symbol), None)
    if not candles or not m:
        return None
    view = candles[-180:]
    return {"symbol": symbol, "price": m["price"], "pct": m["pct"], "side": "bull", "bullion": m,
            "candles": [{k: x[k] for k in "tohlcv"} for x in view], "ind": pivots.indicator(candles, view[0]["t"])}


BACKTEST = {"status": "idle", "message": ""}
BACKTEST_SESSIONS = 60


def _history(sid, segment="NSE_EQ", instrument="EQUITY", days=90):
    """5-minute candles for the last `days` calendar days before today, in 30-day pieces."""
    today = datetime.now(IST).date()
    out, end = {}, today - timedelta(days=1)
    start = today - timedelta(days=days)
    while end >= start:
        s0 = max(start, end - timedelta(days=29))
        for c in dhan_range(sid, s0, end, "5", segment, instrument):
            out[c["t"]] = c
        time.sleep(0.6 if market_open() else 0.25)    # gentle while the live scanner is running
        end = s0 - timedelta(days=1)
    return [out[t] for t in sorted(out)]


def load_history(demo):
    """~3 months of 5-minute history for the liquid F&O stocks + NIFTY. Kept on disk for the day,
    so comparing rule variants or re-running doesn't download it again."""
    if demo:
        BACKTEST.update(message="Making demo history…")
        return backtest.demo_data(DEMO_SYMBOLS[:150], sessions=BACKTEST_SESSIONS + 5)
    cache = SETTINGS_DIR / "history.pkl"
    today = datetime.now(IST).strftime("%Y-%m-%d")
    try:
        with open(cache, "rb") as f:
            saved = pickle.load(f)                     # our own file, written below
        if saved.get("made") == today:
            return saved["data"], saved["nifty"]
    except (OSError, ValueError, EOFError, pickle.UnpicklingError, AttributeError, KeyError):
        pass
        stocks = fno_stocks()
        data = {}
        for n, (sym, sid) in enumerate(stocks.items(), 1):
            BACKTEST.update(message=f"Downloading history {n}/{len(stocks)}: {sym}…")
            try:
                daily = dhan_daily(sid, days=230)
                time.sleep(0.25)
                if not liquid_enough(liquidity(daily)):
                    continue
                data[sym] = {"c5": backtest.pack(_history(sid)), "daily": daily}   # compact: ~48 B a candle
            except DhanError as e:
                if e.fatal:
                    raise
        BACKTEST.update(message="Downloading NIFTY history…")
        nifty = _history(INDEXES["NIFTY"], "IDX_I", "INDEX")
    try:
        with open(cache, "wb") as f:
            pickle.dump({"made": today, "data": data, "nifty": nifty}, f)
    except OSError:
        pass
    return data, nifty


OPEN_VOL = {}                                          # security id -> (day, {setup: {IST day: opening volume}})


def opening_volumes(sym, sid, setup, demo):
    """Opening-range volume of the last sessions (for "in play"), downloaded once a day per stock."""
    today = datetime.now(IST).strftime("%Y-%m-%d")
    hit = OPEN_VOL.get(sid)
    if not hit or hit[0] != today:
        if demo:
            c5 = demo_candles(sym)
        else:
            fid = FUTURES.get(sym)
            c5 = (dhan_range(fid, datetime.now(IST).date() - timedelta(days=30), datetime.now(IST).date() - timedelta(days=1),
                             "5", "NSE_FNO", "FUTSTK") if fid else
                  dhan_range(sid, datetime.now(IST).date() - timedelta(days=30), datetime.now(IST).date() - timedelta(days=1)))
            time.sleep(0.25)
        hit = (today, {s: orb.opening_volumes(c5, kk) for s, kk in orb.ORB_MINUTES.items()})
        OPEN_VOL[sid] = hit
    return hit[1][setup]


def orb_picks(setup, results, candles_by, daily_by, demo):
    """Opening range breakout on stocks in play: picked once, right after the opening range closes."""
    k = orb.ORB_MINUTES[setup]
    rl = live_rules().get("intraday") or {}
    rcfg = risk.config(SETTINGS)
    now_hm = datetime.now(IST).strftime("%H:%M")
    cands = []
    in_window = demo or (f"09:{15 + 5 * k:02d}" <= now_hm <= "10:00")   # decided only on the first scans
    if in_window:
        for sym, r in results.items():
            today5, _ = market.session(candles_by[sym])
            if len(today5) < k:
                continue
            try:
                vols = opening_volumes(sym, STOCK_IDS.get(sym, sym), setup, demo)
            except DhanError as e:
                if e.fatal:
                    raise
                continue
            day = analysis._day(today5[0]["t"])
            if demo:                                   # demo history is short: average what there is
                prev = [v for d, v in vols.items() if d < day]
                usual = sum(prev) / len(prev) if prev else None
            else:
                usual = orb.usual_opening(vols, day)
            daily = [d for d in daily_by.get(sym, []) if analysis._day(d["t"]) < day]
            c = orb.candidate(sym, today5[:k], usual, orb.daily_atr(daily), setup, rl.get("orb_stop", "atr10"),
                              picks.sector_of(sym))
            if c:
                c.update(price=r["price"], pct=r["pct"], sector_pct=0, sector_rank=0, sources=[c["plan"]["basis"]])
                cands.append(c)
    chosen = orb.rank(cands, min(N_PICKS, rcfg["max_open"]))
    names, picked = {c["symbol"] for c in cands}, {c["symbol"] for c in chosen}

    def finish(oi):
        flow = [{"symbol": s, "pct": r["pct"], "side": "bull" if r["pct"] >= 0 else "bear",
                 "stage": 2 if s in picked else 1 if s in names else 0} for s, r in results.items()]
        return {"funnel": [{"name": "Scanned", "count": len(results)}, {"name": "In play (RVOL ≥ 1)", "count": len(cands)},
                           {"name": "Intraday picks", "count": len(chosen)}],
                "flow": sorted(flow, key=lambda f: -f["pct"]),
                "sectors": picks.sector_table({s: r["pct"] for s, r in results.items()}),
                "picks": chosen, "watch": [], "picks_open": True, "kind": setup}
    return [], finish


def apply_best(cmp):
    """You asked Claude to decide: switch to the ⭐ variants from a comparison, unless you picked one yourself.
    No swing variant with a tested edge -> Swing is marked paper only."""
    rules, names = dict(SETTINGS.get("rules") or {}), dict(SETTINGS.get("rules_names") or {})
    manual = SETTINGS.get("rules_manual") or {}
    btst_edge = True
    for kind in ("intraday", "btst"):
        star = next((r for r in cmp.get(kind) or [] if r.get("pick")), None)
        if kind == "btst" and not star:
            btst_edge = False
        if star and not manual.get(kind):
            rules[kind], names[kind] = star["rules"], star["name"]
    if (rules.get("intraday") or {}).get("setup", "breakout") != "breakout":   # intraday = breakouts only
        rules["intraday"], names["intraday"] = {}, "Current rules"
    save_settings(rules=rules, rules_names=names, btst_edge=btst_edge, auto_applied=cmp.get("ran_at") or "yes")


def health_report():
    """Plain checks for Scanner health: ok / warn / bad, each with what it means."""
    now = time.time()
    checks = []
    add = lambda name, level, text: checks.append({"name": name, "level": level, "text": text})
    up = int(now - HEALTH["started"])
    add("Server", "ok", f"Running for {up // 3600}h {up % 3600 // 60}m · version {VERSION}")
    rs = restarts_today()
    if rs:
        why = {"stopped": "update or restart", "watchdog": "watchdog: scans had stopped", None: "crashed or was killed"}
        crashed = any(e is None for _, e in rs)
        add("Restarts today", "warn" if crashed else "ok",
            " · ".join(f"{t} ({why.get(e, e)})" for t, e in rs[-6:]) +
            (" · a crash or kill is often the droplet running out of memory: journalctl -u orderblock-scanner" if crashed else ""))
    if DEMO:
        add("Dhan connection", "bad", "No Dhan keys: showing DEMO data. Open Settings → Connect Dhan.")
    else:
        tk = token_info()
        if tk["expired"]:
            add("Dhan connection", "bad", f"Token expired {tk['expires']}. Paste a new one in Settings.")
        else:
            add("Dhan connection", "ok", f"Token valid until {tk['expires'] or '—'}" +
                (" · the trading desk's token, renewed by the desk" if SETTINGS.get("token_shared") else
                 (f" · renewed {tk['last_renewed']}" if tk.get("last_renewed") else "") + " · renews by itself"))
    sc, st = HEALTH["scan"], STATE.get("status")
    open_now = market_open()
    if st == "error":
        add("Last scan", "bad", f"The last scan failed: {STATE.get('message')}")
    elif not sc:
        add("Last scan", "warn", "No scan finished yet since the server started (one starts straight away).")
    else:
        age = int((now - sc["ts"]) / 60)
        late = open_now and age > 20
        add("Last scan", "warn" if late else "ok",
            f"{sc['at']} ({age} min ago), took {sc['secs']}s · {HEALTH['scans_today']} scans today" +
            (" · should have scanned again by now" if late else "" if open_now else " · market closed: next scan " + str(STATE.get("next_scan"))))
        bad_share = sc["failed"] / max(1, sc["liquid"])
        add("Stocks scanned", "warn" if bad_share > 0.1 else "ok",
            f"{sc['analysed']} of {sc['liquid']} liquid F&O stocks analysed ({sc['stocks']} F&O in all)" +
            (f" · {sc['failed']} could not be fetched: {', '.join(sc['failed_list'])}" if sc["failed"] else " · none failed"))
        add("Picks", "ok", f"Setup in use: {(SETTINGS.get('rules_names') or {}).get('intraday') or 'Current rules'} · "
            f"{sc['picks']} intraday picks today, {sc['btst']} swing setups on the last scan · option plans for {sc['options']}")
    lt = STATE.get("last_track")
    if lt:
        add("Trade tracking", "ok", f"Today's trades last updated {lt}")
    src = HEALTH["sources"]
    if src:
        add("NIFTY GEX", "ok" if src.get("gex") else "warn",
            "Read from the NIFTY option chain" if src.get("gex") else "Not available yet (option chain didn't answer)")
        add("Crude & USD/INR", "ok" if src.get("crude") and src.get("usdinr") else "warn",
            "Both read from Dhan" if src.get("crude") and src.get("usdinr") else
            "Not read (MCX / currency data may not be in your Dhan plan) — only the event tags use them")
        add("News & results dates", "ok" if src.get("news") else "warn",
            f"{src.get('news', 0)} headlines, {src.get('results', 0)} results dates" +
            ("" if src.get("results") else " · NSE refused the results calendar (optional)"))
    rk = STATE.get("risk") or {}
    if rk.get("capital"):
        add("Risk engine", "ok" if rk.get("status") == "OK" else "warn",
            f"₹{int(rk['capital']):,} capital, {rk['risk_pct']}% a trade · today {rk.get('day_r', 0):+}R · "
            f"open {rk.get('open', 0)}/{rk['max_open']} · trades {rk.get('taken', 0)}/{rk['max_trades']} · {rk.get('status')}")
    try:
        cmp = json.loads((SETTINGS_DIR / "compare.json").read_text(encoding="utf-8"))
        add("Rule comparison", "ok", f"Last compared {cmp.get('ran_at')}; the ⭐ rules are in use automatically")
    except (OSError, ValueError):
        add("Rule comparison", "warn", "Not run yet: Performance → Compare rule variants (after 3:30 PM)")
    errs = HEALTH["errors"][-8:]
    level = "bad" if any(c["level"] == "bad" for c in checks) else "warn" if any(c["level"] == "warn" for c in checks) else "ok"
    return {"level": level, "checks": checks, "errors": list(reversed(errs)), "market_open": open_now}


def live_rules():
    """The rule variants chosen in Performance → Compare rules (empty = the default rules).
    Intraday is the 15-minute key-level breakout only (you asked for that): any ORB choice is ignored."""
    r = dict(SETTINGS.get("rules") or {})
    if (r.get("intraday") or {}).get("setup", "breakout") != "breakout":
        r["intraday"] = {}
    return r


def backtest_job(compare=False):
    """Replay the intraday and BTST setups on ~3 months of history (or compare rule variants)."""
    try:
        demo = DEMO
        data, nifty = load_history(demo)
        if compare:
            cmp = backtest.compare(data, nifty, N_PICKS, BACKTEST_SESSIONS, progress=lambda m: BACKTEST.update(message=m),
                                   rcfg=risk.config(SETTINGS))
            cmp.update(ran_at=datetime.now(IST).strftime("%d %b %Y %H:%M"), demo=demo)
            (SETTINGS_DIR / "compare.json").write_text(json.dumps(cmp), encoding="utf-8")
            apply_best(cmp)
            BACKTEST.update(status="done", message="")
            return
        rep = backtest.run(data, nifty, N_PICKS, BACKTEST_SESSIONS, progress=lambda m: BACKTEST.update(message=m),
                           rcfg=risk.config(SETTINGS), rules=live_rules())
        rep.update(rules=SETTINGS.get("rules_names") or {}, ran_at=datetime.now(IST).strftime("%d %b %Y %H:%M"), demo=demo)
        (SETTINGS_DIR / "backtest.json").write_text(json.dumps(rep), encoding="utf-8")
        BACKTEST.update(status="done", message="")
    except DhanError as e:
        BACKTEST.update(status="error", message=str(e))
    except Exception as e:
        BACKTEST.update(status="error", message=f"Backtest failed: {e}")


def with_today(daily, c5, from_hm=None):
    """Daily candles with today's (forming) candle built from the 5-minute ones.
    from_hm="09:30": today's candle starts at 9:30 (no entry in the first 15 minutes; its open is the 9:30 price)."""
    if not c5:
        return daily
    today, _ = market.session(c5)
    if today and from_hm:
        dn0 = analysis._day(today[0]["t"])
        today = [c for c in today if datetime.fromtimestamp(c["t"], IST).strftime("%H:%M") >= from_hm]
        if not today:
            return [d for d in daily if analysis._day(d["t"]) < dn0]
    if not today:
        return daily
    dn = analysis._day(today[0]["t"])
    t0 = dn * 86400 - 19800
    bar = {"t": t0, "o": today[0]["o"], "h": max(c["h"] for c in today), "l": min(c["l"] for c in today),
           "c": today[-1]["c"], "v": sum(c["v"] for c in today)}
    return [d for d in daily if analysis._day(d["t"]) < dn] + [bar]


def nifty_daily(demo, idx):
    """NIFTY daily candles (for strength vs NIFTY), fetched once a day."""
    if demo:
        c = idx.get("NIFTY", ([], None))[0]
        return demo_daily("NIFTY", c) if c else []
    today = datetime.now(IST).date()
    hit = DAILY.get("IDXN")
    if not hit or hit[0] != today:
        try:
            DAILY["IDXN"] = (today, dhan_daily(INDEXES["NIFTY"], "IDX_I", "INDEX"))
            time.sleep(0.25)
        except DhanError as e:
            if e.fatal:
                raise
            warn("NIFTY daily", e)
            return []
    c5 = idx.get("NIFTY", ([], None))[0]
    if NIFTY_FUT:                                      # the 5-minute candles are NIFTY futures: so is the daily
        try:
            return with_today(stitch(contract_daily(NIFTY_FUT[1], "FUTIDX"), DAILY["IDXN"][1]), c5)
        except DhanError as e:
            if e.fatal:
                raise
            warn("NIFTY futures daily", e)
            return DAILY["IDXN"][1]
    return with_today(DAILY["IDXN"][1], c5)


def swing_oi(sym, pct, demo, fid=None, inst="FUTSTK"):
    """Futures OI build-up over the last 5 sessions (current-month contract), cached for the day."""
    if demo:
        o = demo_oi(sym, pct)
        return {"kind": o["kind"], "oi_pct": o["oi_pct"], "price_pct": o["price_pct"], "days": 5}
    fid = fid or FUTURES.get(sym)
    if not fid:
        return None
    today = datetime.now(IST).date()
    hit = FUT_DAILY.get(fid)
    if not hit or hit[0] != today:
        try:
            now = datetime.now(IST)
            body = {"securityId": str(fid), "exchangeSegment": "NSE_FNO", "instrument": inst, "expiryCode": 0,
                    "oi": True, "fromDate": (now - timedelta(days=30)).strftime("%Y-%m-%d"),
                    "toDate": (now + timedelta(days=1)).strftime("%Y-%m-%d")}
            FUT_DAILY[fid] = (today, _rows(dhan_post("/charts/historical", body)))
            time.sleep(0.25)
        except DhanError as e:
            if e.fatal:
                raise
            warn(f"{sym} futures OI", e)
            return None
    return swing.futures_oi(FUT_DAILY[fid][1])


def last_tuesdays(today, n=3):
    out, d0 = [], today.replace(day=1)
    for m in range(n):
        first = (d0 + timedelta(days=32 * m)).replace(day=1)
        last = (first + timedelta(days=32)).replace(day=1) - timedelta(days=1)
        out.append((last - timedelta(days=(last.weekday() - 1) % 7)).isoformat())
    return out


def index_daily(key, sid, demo, c5, days=800):
    """Long daily history of an index (Bank Nifty / India VIX), fetched once a day, with today's candle."""
    if demo:
        return demo_daily(key, c5) if c5 else []
    today = datetime.now(IST).date()
    hit = DAILY.get("LONG" + key)
    if not hit or hit[0] != today:
        DAILY["LONG" + key] = (today, dhan_daily(sid, "IDX_I", "INDEX", days=days))
        time.sleep(0.25)
    return with_today(DAILY["LONG" + key][1], c5)


def bank_nifty(demo, idx, swing_daily, ev, now_ts, open_, session_time):
    """Bank Nifty option buying (monthly expiry): today's view, the trade, the book and the backtest."""
    c5 = (idx.get("BANKNIFTY_IDX") or idx.get("BANKNIFTY") or ([], None))[0]   # the index (its daily history)
    if demo and c5:                                    # make the demo Bank Nifty look like Bank Nifty
        f = 57000 / c5[0]["o"]
        c5 = [dict(x, o=x["o"] * f, h=x["h"] * f, l=x["l"] * f, c=x["c"] * f) for x in c5]
    vc5 = (idx.get("INDIAVIX") or ([], None))[0]
    d = index_daily("BANKNIFTY", INDEXES["BANKNIFTY"], demo, c5)
    vix_d = index_daily("INDIAVIX", INDEXES["INDIAVIX"], demo, vc5) if not demo else (idx.get("INDIAVIX") or ([], []))[1]
    today = datetime.now(IST).date()
    # The backtest of the rule variants, once a day; the ⭐ variant is used live (you asked Claude to decide).
    if BNF_BT.get("day") != today and len(d) > 120:
        BNF_BT.update(day=today, cmp=bnf.compare(d[:-1], vix_d, trades.BnfBook), sessions=len(d) - 1 - 70,
                      since=datetime.fromtimestamp(d[70]["t"], IST).strftime("%d %b %Y"))
    star = next((v for v in BNF_BT.get("cmp") or [] if v.get("pick")), None)
    rules = star["rules"] if star else {}
    state = {"open": open_, "rules": star["name"] if star else "Current rules", "edge": bool(star),
             "bt": {k: BNF_BT.get(k) for k in ("cmp", "sessions", "since")}}
    if open_ and len(d) >= 70:
        if demo:
            exps = last_tuesdays(today)
            lot = 30
        else:
            exps, lot = sorted((OPTIONS.get("BANKNIFTY") or {}).keys()), LOTS.get("BANKNIFTY")
        expiry, rolled = options.choose_expiry(exps, today, bnf.MIN_DAYS_LEFT)
        days_left = (datetime.fromisoformat(expiry).date() - today).days if expiry else None
        spot = d[-1]["c"]
        chain = None
        if expiry:
            chain = bnf.demo_chain(spot, days_left) if demo else option_chain(INDEXES["BANKNIFTY"], expiry, ("IDX_I",))
        strikes = sorted(float(k) for k in ((chain or {}).get("oc") or {}))
        pct = (d[-1]["c"] - d[-2]["c"]) / d[-2]["c"] * 100
        fo = swing_oi("BANKNIFTY", pct, demo, BNF_FUT[1] if BNF_FUT else None, "FUTIDX") if demo or BNF_FUT else None
        heavy = {s: swing_daily[s] for s in bnf.HEAVY if s in swing_daily}
        res = bnf.analyse(d, vix_d, heavy, fo, chain, expiry, rolled, strikes, lot, rules, days_left)
        rcfg = risk.config(SETTINGS)
        pick = res.get("pick")
        if pick:
            o = pick.get("option")
            pick["opt_size"] = risk.size_option(o, rcfg)
            if o and o.get("risk_lot"):
                o["risk_lot_pct"] = round(o["risk_lot"] / rcfg["capital"] * 100, 1)
                if o.get("spread") and o["spread"].get("risk_lot"):
                    o["spread"]["risk_lot_pct"] = round(o["spread"]["risk_lot"] / rcfg["capital"] * 100, 1)
            # Events: RBI policy / budget inside the holding window can crush option IV.
            big = [e for e in ev.get("calendar") or [] if e.get("name", "").startswith(("RBI", "Union Budget", "FOMC"))
                   and e.get("date", "") >= today.isoformat()]
            if big:
                pick["caution"] = "Big event soon: " + ", ".join(f'{e["name"]} ({e.get("label", "")})' for e in big) + \
                    ". Option IV usually drops after it: enter after the event, or with smaller size."
            if not demo and market_open() and session_time >= "15:00":
                pick["mood"] = mood_now()
                if BNFS.record(pick, now_ts):
                    if o:
                        BNFS.rows[-1].update(option=o["label"], opt_entry=o["entry"], opt_sl=o["sl"], opt_t1=o["t1"],
                                             opt_t2=o["t2"], opt_kind=o["kind"], opt_strike=o["strike"],
                                             opt_expiry=o["expiry"], opt_lot=o.get("lot"))
                    BNFS.rows[-1]["wa"] = []
                    BNFS.save()
                    alert("bnf", notify.bnf_new(BNFS.rows[-1], pick), BNFS.rows[-1], "new")
        state.update(res)
    BNFS.update({"BANKNIFTY": with_today(d, c5, "09:30") if c5 else d}, now_ts)
    if not demo:
        bnf_option_marks({expiry: chain} if open_ and len(d) >= 70 and expiry and chain else {})
    bnf_notify()
    state["book"] = BNFS.view()
    return state, d


def scan_once():
    demo = DEMO                                      # keys can be added mid-scan
    stocks = {s: s for s in DEMO_SYMBOLS} if demo else fno_stocks()
    STOCK_IDS.clear()
    STOCK_IDS.update(stocks)
    set_state(status="scanning", total=len(stocks), scanned=0,
              message=f"Scanning {len(stocks)} F&O stocks (liquid ones only)…")
    results, candles_by, bo, funnel_in, daily_by = {}, {}, {}, {}, {}
    thin, liq_of, failed = [], {}, []
    t_start = time.time()
    # Stocks with a trade still being followed are always fetched, liquid or not.
    keep = {r["symbol"] for r in TRADES.rows} | {r["symbol"] for r in SWINGS.open_rows()}
    idx = fetch_market(demo)
    for n, (sym, sid) in enumerate(stocks.items(), 1):
        try:
            if demo != DEMO:
                return                                   # switched to live keys: stop this scan
            candles, c15, daily = fetch_stock(sym, sid, demo, keep=sym in keep)
        except DhanError as e:
            if e.fatal:
                raise
            warn(sym, e)
            failed.append(sym)
            continue
        except Exception as e:                       # one bad stock shouldn't stop the scan
            warn(sym, e)
            failed.append(sym)
            continue
        liq_of[sym] = liquidity(CASH_DAILY.get(sym) or daily)    # the stock's own volume
        if candles is None:
            thin.append(sym)
            set_state(scanned=n)
            continue
        res = analysis.analyse(candles, SWING)
        if res and sym in keep and not liquid_enough(liq_of[sym]):
            candles_by[sym] = candles                  # followed for its trade only, not scanned for new ones
            res = None
        if res:
            res["vwap"] = market.vwap(candles)
            res["rvol"] = market.rvol(candles, daily)
            res["liq"] = liq_of[sym]
            results[sym], candles_by[sym], daily_by[sym] = res, candles, daily
            now_ts = c15[-1]["end"] if demo else time.time()
            setup, levels = breakout.detect(c15, daily, now_ts, res["price"])
            if setup:
                bo[sym] = (c15, setup, levels, res)
            prev_days = [x for x in daily if analysis._day(x["t"]) < analysis._day(candles[-1]["t"])]
            funnel_in[sym] = {"res": res, "bo": setup, "levels": levels,
                              "pdh": prev_days[-1]["h"] if prev_days else None,
                              "pdl": prev_days[-1]["l"] if prev_days else None,
                              "pdc": prev_days[-1]["c"] if prev_days else None,
                              "c15": [c for c in c15 if c["end"] <= now_ts], "now": now_ts}
        set_state(scanned=n)

    def row(sym, side):
        r, ob = results[sym], results[sym][side]
        return {"symbol": sym, "price": r["price"], "pct": r["pct"], "score": ob["score"],
                "zone": [round(ob["bottom"], 2), round(ob["top"], 2)], "tests": ob["tests"]}

    def side_of(sym):                                # each stock goes on its stronger side
        b, s = results[sym]["bull"], results[sym]["bear"]
        if b and (not s or b["score"] >= s["score"]):
            return "bull"
        return "bear" if s else None

    sides = {s: side_of(s) for s in results}
    bull = sorted((s for s in results if sides[s] == "bull"), key=lambda s: -results[s]["bull"]["score"])
    bear = sorted((s for s in results if sides[s] == "bear"), key=lambda s: -results[s]["bear"]["score"])
    scores = [{"side": "bull", "score": results[s]["bull"]["score"]} for s in bull] + \
             [{"side": "bear", "score": results[s]["bear"]["score"]} for s in bear]
    # Intraday picks: funnel, then futures OI for the shortlisted stocks only.
    # Picks come from the 9:30, 9:45, 10:00 and 10:15 scans; after that the day's list is final.
    picks_from = SETTINGS.get("intraday_from") or INTRADAY_FROM
    clock = max((d["c15"][-1]["end"] for d in funnel_in.values() if d["c15"]), default=time.time())
    session_time = datetime.fromtimestamp(clock, IST).strftime("%H:%M")
    if not demo:
        # The real time of day. (Before the first 15-min candle closes, the newest closed candle is
        # yesterday's 15:15 one, which made a 9:20 scan think it was 15:30.)
        session_time = datetime.now(IST).strftime("%H:%M")
    if demo and os.environ.get("OBS_DEMO_CLOCK"):     # testing: pretend it is this time of day
        session_time = os.environ["OBS_DEMO_CLOCK"]
    ev = fetch_events(demo, market.vix_view(*idx["INDIAVIX"]) if "INDIAVIX" in idx else None)
    nifty = market.index_view("NIFTY 50", idx["NIFTY"][0]) if "NIFTY" in idx else None
    # Intraday = 15-minute PDH/PDL breakouts on volume only (order blocks have their own tab).
    window_closed = session_time > INTRADAY_UNTIL and (not demo or os.environ.get("OBS_DEMO_CLOCK"))
    setup = (live_rules().get("intraday") or {}).get("setup", "breakout")
    if setup in orb.ORB_MINUTES:
        cands, finish = orb_picks(setup, results, candles_by, daily_by, demo)
    else:
        cands, finish = intraday.build(funnel_in, N_PICKS, picks_open=picks_from <= session_time and not window_closed,
                                       nifty_trend=nifty["trend"] if nifty else None, rules=live_rules().get("intraday"))
    oi = {}
    checks = cands[:OI_CHECKS]
    for n, c in enumerate(checks, 1):
        if demo != DEMO:
            return
        set_state(message=f"Checking futures OI for the shortlist… {n}/{len(checks)}")
        if demo:
            oi[c["symbol"]] = demo_oi(c["symbol"], c["pct"])
            continue
        fid = FUTURES.get(c["symbol"])
        if not fid:
            continue
        try:
            oi[c["symbol"]] = picks.oi_build(dhan_futures_oi(fid))
        except DhanError as e:
            if e.fatal:
                raise
        time.sleep(0.25)
    top = finish(oi)
    top["intraday_until"], top["picks_from"] = INTRADAY_UNTIL, picks_from
    if window_closed:
        top["window_closed"], top["watch"] = True, []
    # Each stock's real path today (every 15 minutes, % from yesterday's close) for the flow chart.
    for f in top["flow"]:
        cs, r = candles_by.get(f["symbol"]), results.get(f["symbol"])
        if not cs or not r:
            continue
        today = [c for c in cs if analysis._day(c["t"]) == analysis._day(cs[-1]["t"])]
        pc = r["prev_close"] or today[0]["o"]
        f["path"] = [round((c["c"] - pc) / pc * 100, 2) for c in today[2::3]]
        if not f["path"] or f["path"][-1] != r["pct"]:
            f["path"].append(r["pct"])
        f["price"], f["sector"] = r["price"], picks.sector_of(f["symbol"])
        o = oi.get(f["symbol"])
        if o:
            f["oi"] = f'{o["kind"]} · OI {o["oi_pct"]:+.2f}%'
    # Market context: index direction, VIX, breadth, movers, and how each pick sits against it.
    bank = market.index_view("BANK NIFTY", idx["BANKNIFTY"][0]) if "BANKNIFTY" in idx else None
    vix = market.vix_view(*idx["INDIAVIX"]) if "INDIAVIX" in idx else None
    br = market.breadth([r["pct"] for r in results.values()])
    mv = market.movers([{"symbol": s, "price": r["price"], "pct": r["pct"], "rvol": r.get("rvol"),
                         "sector": picks.sector_of(s)} for s, r in results.items()])
    today_s = datetime.now(IST).strftime("%Y-%m-%d")
    gx = nifty_gex(demo, nifty["price"] if nifty else None)
    mkt = {"nifty": nifty, "bank": bank, "vix": vix, "breadth": br, "movers": mv, "gex": gx,
           "verdict": market.verdict(nifty, bank, vix, br),
           "expiry": EXPIRY.get("nifty"), "expiry_today": EXPIRY.get("nifty") == today_s}
    for c in top["picks"] + [f for f in top["flow"] if f.get("stage")]:
        r = results.get(c["symbol"]) or {}
        is_bull = c["side"] == "bull"
        if r.get("vwap"):
            c["vwap"] = round(r["vwap"], 2)
            c["vwap_ok"] = (r["price"] >= r["vwap"]) if is_bull else (r["price"] <= r["vwap"])
        c["rvol"] = r.get("rvol")
        c["liq"] = r.get("liq")
        if gx:
            c["gex"] = gx["regime"]                    # recorded with the trade, for the Learning journal
        if nifty:
            c["market"] = ("with" if nifty["trend"] == ("Bullish" if is_bull else "Bearish")
                           else "neutral" if nifty["trend"] == "Sideways" else "against")
            c["rs"] = round(r.get("pct", 0) - nifty["pct"], 2)   # strength vs NIFTY today
    # Swing (daily chart): FVG / IFVG / BPR / gap zones + price action + 5-day futures OI. Worked out from
    # 11:00 on today's forming daily candle; the 3 PM list is locked in and followed for up to 10 sessions.
    btst_from = "11:00"
    btst_open = demo or session_time >= btst_from
    btst_picks, skipped, btst_caution = [], [], ""
    swing_daily = {s: swing_day(s, candles_by[s], daily_by[s]) for s in results if s in daily_by}
    if btst_open:
        nifty_d = nifty_daily(demo, idx)
        srules = live_rules().get("btst")
        cands = []
        for s_, d_ in swing_daily.items():
            if picks.sector_of(s_) in swing.rules_of(srules)["skip_sectors"]:
                continue
            c = swing.analyse(s_, d_, nifty_d, None, srules, picks.sector_of(s_))
            if c:
                cands.append(c)
        sfut = {s_: swing_fid(s_) for s_ in swing_daily if s_ in CASH_DAILY}
        # Futures OI over 5 sessions, only for the shortlist; then score again with it.
        cands = swing.rank(cands, 15)
        final = []
        for c in cands:
            sf = sfut.get(c["symbol"])
            fo = swing_oi(c["symbol"], c["pct"] if "pct" in c else 0, demo, sf[1] if sf else None)
            c2 = swing.analyse(c["symbol"], swing_daily[c["symbol"]], nifty_d, fo, srules, c.get("sector"))
            if c2:
                c2["pct"] = results[c["symbol"]]["pct"]
                if sf:                                 # the futures contract the levels are on
                    c2["fut_id"], c2["fut_exp"] = sf[1], sf[0]
                final.append(c2)
        btst_picks = swing.rank(final, 8)
        # Events: no new swing trade into the company's results within the holding window.
        horizon = (datetime.now(IST).date() + timedelta(days=7)).isoformat()
        for c in btst_picks:
            add_event_info(c, ev, demo, news=False)
            r_on = ev["results"].get(c["symbol"])
            if r_on and r_on <= horizon:
                skipped.append({"symbol": c["symbol"], "why": f"results on {r_on}, inside the holding period"})
        btst_picks = [c for c in btst_picks if c["symbol"] not in {x["symbol"] for x in skipped}]
        overnight = [e for e in ev["calendar"] if e["overnight"]]
        if overnight or ev["risk"]["level"] == "High":
            btst_caution = (("Big event before tomorrow's open: " + ", ".join(e["name"] for e in overnight) + ". ")
                            if overnight else "") + ("Risk is high today. " if ev["risk"]["level"] == "High" else "") + \
                           "Wait for the entry to trigger; use smaller size."
        if SETTINGS.get("btst_edge") is False:
            btst_caution = ("Paper only: no swing rule has made money after costs in the backtest yet. "
                            "Follow these on paper first. ") + btst_caution
        btst_picks = btst_picks[:5]
        rcfg = risk.config(SETTINGS)
        free = max(0, rcfg["btst_max"] - len(SWINGS.open_rows()))
        for i, c in enumerate(btst_picks):
            if gx:
                c["gex"] = gx["regime"]
            if not demo:
                c["news"] = events.stock_news(NAMES.get(c["symbol"], c["symbol"]), c["symbol"])
            c["option"] = option_plan(c["symbol"], STOCK_IDS.get(c["symbol"]), c["side"], c["plan"], c["price"], demo,
                                      on_fut=bool(c.get("fut_id")))
            c["size"] = risk.size_stock(c["plan"], rcfg, btst=True)
            c["opt_size"] = risk.size_option(c["option"], rcfg)
            c["take"] = i < free                       # the risk engine caps open swing trades
            c["spark"] = [round(x["c"], 2) for x in swing_daily[c["symbol"]][-60:]]
    btst_now = time.time() if not demo else max((cs[-1]["t"] + 300 for cs in candles_by.values()), default=time.time())
    if not demo and market_open() and session_time >= "15:00":   # lock in the 3 PM swing list
        for c in btst_picks:
            if c.get("take"):
                c["mood"] = mood_now()
                if SWINGS.record(c, btst_now):
                    SWINGS.rows[-1]["wa"] = []
                    SWINGS.save()
                    alert("swing", notify.swing_new(c), SWINGS.rows[-1], "new")
    SWINGS.update(dict(swing_daily, **swing_follow(candles_by, daily_by)), btst_now)
    book_notify(SWINGS, "swing")
    btst_state = {"open": btst_open, "from": btst_from, "picks": btst_picks, "book": SWINGS.view(),
                  "skipped": skipped, "caution": btst_caution, "kind": "swing"}
    bnf_daily = None
    try:
        bnf_state, bnf_daily = bank_nifty(demo, idx, swing_daily, ev, btst_now, btst_open, session_time)
        btst_state["bnf"] = bnf_state
    except DhanError as e:
        if e.fatal:
            raise
        warn("Bank Nifty options", e)
    except Exception as e:                             # extra: never stop the scan
        warn("Bank Nifty options", e)

    # Lock every new pick into today's trades and follow them all through the day's candles.
    book_now = max((cs[-1]["t"] + 300 for cs in candles_by.values()), default=time.time()) if demo else time.time()
    day_s = datetime.now(IST).strftime("%Y-%m-%d")
    rcfg = risk.config(SETTINGS)
    TRADES.update(candles_by, book_now)                # up-to-date results before the risk check
    blocked = []
    min_score = float(SETTINGS.get("intra_min_score") or 0)   # your minimum score (Settings); 0 = all
    below = [c for c in top["picks"] if c["score"] < min_score]
    top["picks"] = [c for c in top["picks"] if c["score"] >= min_score]
    for c in top["picks"]:
        add_event_info(c, ev, demo)
        key = (day_s, c["symbol"], c["side"])
        if key not in OPTION_PLANS:                    # worked out once, when first picked
            OPTION_PLANS[key] = option_plan(c["symbol"], STOCK_IDS.get(c["symbol"]), c["side"], c["plan"], c["price"], demo,
                                            on_fut=c["symbol"] in FUTURES)
        c["option"] = OPTION_PLANS[key]
        c["size"] = risk.size_stock(c["plan"], rcfg)
        c["opt_size"] = risk.size_option(c["option"], rcfg)
        if any(r["symbol"] == c["symbol"] and r["side"] == c["side"] for r in TRADES.rows):
            continue                                   # already in today's list
        st = risk.day_status(TRADES.rows, rcfg)
        if st["blocked"]:
            blocked.append({"symbol": c["symbol"], "side": c["side"], "why": st["blocked"]})
            continue
        if not demo and not traded_today():
            continue                                   # holiday / weekend: yesterday's candles, not a trade
        c["mood"] = mood_now()                         # recorded with the trade, for the Learning journal
        c["locked_new"] = TRADES.record(c, book_now)
        if c["locked_new"] and not demo:
            TRADES.rows[-1]["wa"] = []
            alert("intra", notify.intra_new(c), TRADES.rows[-1], "new")
    TRADES.update(candles_by, book_now)
    book_notify(TRADES, "intra")
    risk_state = dict(rcfg, **risk.day_status(TRADES.rows, rcfg), skipped=blocked)
    day = datetime.now(IST).date()
    for c in top["picks"]:
        key = (day, c["symbol"], c["side"])
        PICK_SINCE.setdefault(key, datetime.now(IST).strftime("%H:%M"))
        c["since"] = PICK_SINCE[key]
        if c["symbol"] in candles_by:
            c["spark"] = [round(k["c"], 2) for k in candles_by[c["symbol"]][-60:]]
    # The Intraday tab always shows the day's list: every breakout given today, once each, newest first.
    fresh = {c["symbol"] for c in top["picks"]}
    top["picks"] = intraday_list(fresh)
    top["list"] = True
    top["min_score"] = min_score
    top["below"] = [{"symbol": c["symbol"], "side": c["side"], "score": c["score"]} for c in below]
    for c in top["picks"]:
        if c["symbol"] in candles_by:
            c["spark"] = [round(k["c"], 2) for k in candles_by[c["symbol"]][-60:]]

    def bo_row(sym):
        _, st, _, r = bo[sym]
        return {"symbol": sym, "price": r["price"], "pct": r["pct"], "score": st["score"],
                "level": st["level"], "level_price": round(st["level_price"], 2),
                "status": st["status"], "time": datetime.fromtimestamp(st["time"] + 900, IST).strftime("%H:%M"),   # candle close
                "key": f'{sym}|{st["level"]}|{st["time"]}'}

    bo_bull = sorted((s for s in bo if bo[s][1]["side"] == "bull"), key=lambda s: -bo[s][1]["score"])
    bo_bear = sorted((s for s in bo if bo[s][1]["side"] == "bear"), key=lambda s: -bo[s][1]["score"])
    breakouts = {"bullish": [bo_row(s) for s in bo_bull[:TOP_N]],
                 "bearish": [bo_row(s) for s in bo_bear[:TOP_N]],
                 "scores": [{"side": bo[s][1]["side"], "score": bo[s][1]["score"]} for s in bo]}
    with LOCK:
        if demo != DEMO:
            return
        CANDLES.clear()
        CANDLES.update({s: (candles_by[s], results[s]) for s in results})
        BREAKOUTS.clear()
        BREAKOUTS.update(bo)
        PICKS.clear()
        PICKS.update({c["symbol"]: (c, candles_by[c["symbol"]]) for c in top["picks"] if c["symbol"] in candles_by})
        BTST_PICKS.clear()
        BTST_PICKS.update({c["symbol"]: (c, swing_daily[c["symbol"]]) for c in btst_picks})
        bp = (btst_state.get("bnf") or {}).get("pick")
        if bp and bnf_daily:
            BTST_PICKS["BANKNIFTY"] = (bp, bnf_daily)
        STATE.update(status="live", message="", scores=scores,
                     events={k: ev[k] for k in ("calendar", "crude", "usdinr", "news", "risk")}, risk=risk_state,
                     universe={"total": len(stocks), "liquid": len(stocks) - len(thin), "skipped": len(thin),
                               "skipped_list": sorted(thin),
                               "min_turnover_cr": liq_limits()[0], "min_volume_lakh": liq_limits()[1]}, breakouts=breakouts, picks=top, market=mkt,
                     trades=TRADES.view(), btst=btst_state,
                     last_scan=datetime.now(IST).strftime("%H:%M"),
                     last_scan_ts=time.time(),
                     bullish=[row(s, "bull") for s in bull[:TOP_N]],
                     bearish=[row(s, "bear") for s in bear[:TOP_N]])
    day_s2 = datetime.now(IST).strftime("%Y-%m-%d")
    if HEALTH["scan_day"] != day_s2:
        HEALTH.update(scan_day=day_s2, scans_today=0)
    HEALTH["scans_today"] += 1
    HEALTH["scan"] = {"at": datetime.now(IST).strftime("%a %d %b %H:%M"), "ts": time.time(), "secs": round(time.time() - t_start),
                      "stocks": len(stocks), "liquid": len(stocks) - len(thin), "analysed": len(results),
                      "failed": len(failed), "failed_list": failed[:10], "picks": len(top.get("picks") or []),
                      "btst": len(btst_picks), "setup": (live_rules().get("intraday") or {}).get("setup", "breakout"),
                      "options": sum(1 for c in top.get("picks") or [] if c.get("option")), "demo": demo}
    if not demo:
        save_daily_cache()


INTRADAY_FROM, INTRADAY_UNTIL = "09:30", intraday.LAST_ENTRY
# Every 15 minutes from 9:30 to 14:00 (right after each 15-min candle closes) for breakouts;
# then 14:30 and 15:00 for the Swing list (also worked out in every scan from 11:00).
INTRADAY_SCANS = [(9 + (30 + 15 * i) // 60, (30 + 15 * i) % 60) for i in range(19)]   # 9:30 ... 14:00
BTST_SCANS = [(14, 30), (15, 0)]
SCHEDULE = INTRADAY_SCANS + BTST_SCANS
TRACK_EVERY = 5                                        # minutes: follow the day's trades between scans


def track_once():
    """Between scans: fetch only the stocks with an open trade and move their trades along."""
    if DEMO:
        return
    now = time.time()
    open_intra = {r["symbol"] for r in TRADES.rows if r.get("exit_at") is None}
    open_btst = {r["symbol"] for r in SWINGS.open_rows()}
    candles_by = {}
    for sym in sorted(open_intra | open_btst):
        sid = STOCK_IDS.get(sym)
        if not sid:
            continue
        fid = FUTURES.get(sym)
        try:
            candles_by[sym] = dhan_candles(fid, TIMEFRAME, "NSE_FNO", "FUTSTK") if fid else dhan_candles(sid)
        except DhanError as e:
            if e.fatal:
                raise
        time.sleep(0.25)
    TRADES.update(candles_by, now)
    book_notify(TRADES, "intra")
    if BNFS.open_rows():
        try:
            c5 = dhan_candles(INDEXES["BANKNIFTY"], "5", "IDX_I", "INDEX")
            hit = DAILY.get("LONGBANKNIFTY")
            if hit:
                BNFS.update({"BANKNIFTY": with_today(hit[1], c5, "09:30")}, now)
                bnf_option_marks()
                bnf_notify()
        except DhanError as e:
            if e.fatal:
                raise
    SWINGS.update(swing_follow(candles_by), now)
    book_notify(SWINGS, "swing")
    with LOCK:
        for sym, cs in candles_by.items():
            if sym in PICKS:
                PICKS[sym] = (PICKS[sym][0], cs)
        pk = STATE.get("picks") or {}
        if not pk.get("list") and datetime.now(IST).strftime("%H:%M") > INTRADAY_UNTIL and "funnel" in pk:
            pk.update(list=True, window_closed=True, watch=[])   # 10:20/10:30: the day's list, no waiting for 11:00
        if pk.get("list"):
            pk["picks"] = intraday_list()
            for c in pk["picks"]:
                if c["symbol"] in candles_by:
                    PICKS[c["symbol"]] = (c, candles_by[c["symbol"]])
        STATE["trades"] = TRADES.view()
        rcfg = risk.config(SETTINGS)
        STATE["risk"] = dict(rcfg, **risk.day_status(TRADES.rows, rcfg), skipped=(STATE.get("risk") or {}).get("skipped", []))
        if STATE.get("btst"):
            STATE["btst"]["book"] = SWINGS.view()
            if STATE["btst"].get("bnf"):
                STATE["btst"]["bnf"]["book"] = BNFS.view()
        STATE["last_track"] = datetime.now(IST).strftime("%H:%M")


def next_scan_time(now):
    """Next scheduled scan (20 seconds after the candle closes), skipping nights and weekends."""
    day = now
    for _ in range(8):
        if day.weekday() < 5:
            for h, m in SCHEDULE:
                t = day.replace(hour=h, minute=m, second=20, microsecond=0)
                if t > now:
                    return t
        day = (day + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return now + timedelta(hours=1)


def scanner():
    """The scan loop. It must never stop: an error in one round is logged and the loop goes on (the watchdog
    below starts a new one if it ever does stop)."""
    while True:
        try:
            _scanner_loop()
        except Exception as e:                         # never let the scanning thread die
            warn("scan loop", e)
            time.sleep(10)


SCAN_BEAT = {"t": time.time()}                         # the scan loop's heartbeat, for the watchdog


def _scanner_loop():
    first = forced = True
    while True:
        SCAN_BEAT["t"] = time.time()
        if first or forced or market_open() or DEMO:
            try:
                scan_once()
            except DhanError as e:
                warn("scan", e)
                if "access token" in str(e) and keep_token_once(force=True):
                    WAKE.set()                         # renewed: scan again right away
                    set_state(status="starting", message="Dhan token renewed automatically. Scanning…")
                else:
                    set_state(status="error", message=str(e))
            except Exception as e:
                warn("scan", e)
                set_state(status="error", message=f"Scan failed: {e}")
            first = False
            if not market_open() and not DEMO and STATE["status"] == "live":
                set_state(message="Market closed - showing the last scan.")
        now = datetime.now(IST)
        nxt = now + timedelta(minutes=SCAN_EVERY) if DEMO else next_scan_time(now)
        set_state(next_scan=nxt.strftime("%H:%M") if nxt.date() == now.date() else nxt.strftime("%a %H:%M"))
        while True:
            now = datetime.now(IST)
            # After the 10:15 scan, follow the day's trades every 5 minutes until the next scan.
            tracking = not DEMO and market_open(now) and now.strftime("%H:%M") > INTRADAY_UNTIL
            step = now.replace(second=20, microsecond=0) + timedelta(minutes=TRACK_EVERY - now.minute % TRACK_EVERY)
            until = min(nxt, step) if tracking else nxt
            SCAN_BEAT["t"] = time.time()
            forced = WAKE.wait(max(0, (until - now).total_seconds()))  # True when "Scan now" or new keys
            WAKE.clear()
            if forced or datetime.now(IST) >= nxt:
                break
            try:
                track_once()
            except Exception as e:
                warn("tracking", e)


SCAN_THREAD = [None]


def start_scanner():
    t = threading.Thread(target=scanner, daemon=True, name="scanner")
    t.start()
    SCAN_THREAD[0] = t
    return t


def scan_watchdog():
    """In market hours, make sure scans keep coming (the owner saw the list stop for an hour):
      - the scanning thread died: start a new one
      - no scan finished for 25 minutes and it isn't scanning: ask for a scan now
      - a scan has been running (or the loop has been silent) for 45 minutes: restart the whole scanner
        (systemd brings it back in seconds; the day's trades and settings are on disk)."""
    time.sleep(120)
    while True:
        try:
            watchdog_once()
        except Exception as e:
            warn("watchdog", e)
        time.sleep(60)


def watchdog_once(now=None, exit_fn=os._exit):
    """One check; returns what it did ("", "restarted thread", "scan now", "restart")."""
    if DEMO or not market_open():
        return ""
    now = now or time.time()
    last = (HEALTH.get("scan") or {}).get("ts") or HEALTH["started"]
    t = SCAN_THREAD[0]
    if t is None or not t.is_alive():
        warn("watchdog", "the scanning thread had stopped; starting it again")
        start_scanner()
        return "restarted thread"
    if now - last > 45 * 60 and now - HEALTH["started"] > 45 * 60:
        warn("watchdog", f"no scan for {int((now - last) // 60)} min; restarting the scanner")
        if exit_fn is os._exit:
            run_ended("watchdog")
        exit_fn(3)                                     # systemd: Restart=always
        return "restart"
    if now - last > 25 * 60 and STATE.get("status") != "scanning":
        warn("watchdog", f"no scan for {int((now - last) // 60)} min; scanning now")
        WAKE.set()
        return "scan now"
    return ""


def save_keys(client_id, token):
    """Save the Dhan keys on this PC and switch from demo to live data."""
    global CLIENT_ID, TOKEN, DEMO
    save_settings(client_id=client_id, access_token=token,
                  saved_at=datetime.now(IST).strftime("%d %b %Y %H:%M"))
    CLIENT_ID, TOKEN, DEMO = client_id, token, False
    set_state(demo=False, status="starting", message="Keys saved. Starting a scan with your Dhan data…",
              bullish=[], bearish=[], scores=[], last_scan=None)
    with LOCK:
        CANDLES.clear()
    WAKE.set()
    BULLION_WAKE.set()


def forget_keys():
    global CLIENT_ID, TOKEN, DEMO
    save_settings(client_id=None, access_token=None, saved_at=None)
    CLIENT_ID, TOKEN, DEMO = "", "", True
    set_state(demo=True, status="starting", message="Dhan keys removed. Showing demo data.",
              bullish=[], bearish=[], scores=[], last_scan=None)
    WAKE.set()
    BULLION_WAKE.set()


# ── Keeping the Dhan token alive ────────────────────────────────────────────
# Dhan tokens last 24 hours. GET /v2/RenewToken swaps a still-valid token for a new
# 24-hour one, so the scanner renews it whenever less than RENEW_BEFORE is left:
# a token pasted once keeps going for as long as the scanner keeps running.
RENEW_BEFORE = 4 * 3600
TOKEN_STATUS = {"note": "", "last_renewed": None}


def token_expiry(token):
    """Expiry (epoch seconds) from the token's JWT payload, or None."""
    try:
        part = token.split(".")[1]
        payload = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
        return int(payload["exp"])
    except (IndexError, ValueError, KeyError, TypeError):
        return None


def _token_from(resp):
    """Find the new token in Dhan's reply, whatever the field is called."""
    if isinstance(resp, dict):
        for k in ("accessToken", "access_token", "token"):
            if isinstance(resp.get(k), str) and len(resp[k]) > 20:
                return resp[k]
        for v in resp.values():
            t = _token_from(v)
            if t:
                return t
    return None


def renew_token():
    req = urllib.request.Request(API + "/RenewToken", method="GET",
                                 headers={"access-token": TOKEN, "dhanClientId": CLIENT_ID,
                                          "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return _token_from(json.loads(r.read() or b"{}"))
    except urllib.error.HTTPError as e:
        raise DhanError(f"Dhan said {e.code}: {e.read().decode(errors='replace')[:200]}") from None
    except urllib.error.URLError as e:
        raise DhanError(f"Can't reach Dhan: {e.reason}") from None


def adopt_shared_token(cid, tok):
    """The trading desk on this server hands over its Dhan token (the owner asked for one token for both).
    The desk renews it and hands over each new one, so the scanner stops renewing it itself: renewing the same
    token twice could cancel the other app's copy. Keys pasted in Settings are used (and renewed here) until the desk's
    next check, within 5 minutes, hands its own token over again."""
    global TOKEN
    now = datetime.now(IST).strftime("%d %b %Y %H:%M")
    if not DEMO and cid == CLIENT_ID:
        TOKEN = tok                                    # same account: swap the token, keep today's scan as it is
        save_settings(access_token=tok, saved_at=now, token_shared=True)
        TOKEN_STATUS.update(note="")
        if STATE.get("status") == "error":
            WAKE.set()                                 # the last scan failed (likely the old token): scan again now
    else:
        save_keys(cid, tok)                            # first time, or another account: switch over and scan
        save_settings(token_shared=True)


def keep_token_once(force=False):
    """Renew the token when it is close to expiring. Returns True if a new token is in use."""
    global TOKEN
    if DEMO or not TOKEN:
        return False
    if SETTINGS.get("token_shared"):                   # the trading desk renews it and hands it over
        TOKEN_STATUS["note"] = "Uses the trading desk's token; the desk renews it."
        return False
    exp = token_expiry(TOKEN)
    left = (exp - time.time()) if exp else None
    if not force and left is not None and left > RENEW_BEFORE:
        return False
    if left is not None and left <= 0:
        TOKEN_STATUS["note"] = "The token has already expired; renewing only works on a valid one. Paste a new token once."
        return False
    try:
        new = renew_token()
    except DhanError as e:
        TOKEN_STATUS["note"] = f"Renewing failed: {e}"
        print("  " + TOKEN_STATUS["note"])
        return False
    if not new:
        TOKEN_STATUS["note"] = "Renewing failed: Dhan sent no token back."
        return False
    TOKEN = new
    now = datetime.now(IST).strftime("%d %b %H:%M")
    save_settings(access_token=new, saved_at=now)
    TOKEN_STATUS.update(note="", last_renewed=now)
    print(f"  Dhan token renewed at {now}")
    return True


def token_keeper():
    while True:
        try:
            if keep_token_once():
                WAKE.set()                             # rescan straight away with the new token
        except Exception as e:                         # never let the keeper die
            TOKEN_STATUS["note"] = f"Renewal check failed: {e}"
        time.sleep(15 * 60)


PROBLEMS = {}                                          # problem key -> its text, while it lasts


def problems_now(now=None):
    """What is wrong right now: the Dhan token, a failing scan, or no scan for 30 minutes in market hours."""
    now = now or datetime.now(IST)
    out = {}
    if DEMO:
        return out
    exp = token_expiry(TOKEN) if TOKEN else None
    if exp and exp < time.time():
        out["token"] = "The Dhan token has expired: scans have stopped. Paste a new token in Settings."
    elif exp and exp - time.time() < 2 * 3600 and TOKEN_STATUS.get("note"):
        out["token"] = (f"The Dhan token expires at {datetime.fromtimestamp(exp, IST).strftime('%H:%M')} and renewing "
                        f"failed ({TOKEN_STATUS['note']}). Paste a new token in Settings.")
    if STATE.get("status") == "error":
        out["scan"] = "The scan is failing: " + str(STATE.get("message") or "see Scanner health")[:200]
    last = (HEALTH.get("scan") or {}).get("ts")
    if market_open(now) and now.strftime("%H:%M") >= "09:50" and now.strftime("%H:%M") <= "15:30":
        # Measured from the last scan, or from the start for a scanner that just restarted (an update restarts it,
        # and its first scan takes a few minutes): no alarm until 30 minutes without a scan.
        mins = (time.time() - (last or HEALTH["started"])) / 60
        if mins > 30:
            out["stale"] = (f"No scan for {int(mins)} minutes during market hours." if last else
                            f"No scan has finished in the {int(mins)} minutes since the scanner started at "
                            f"{datetime.fromtimestamp(HEALTH['started'], IST).strftime('%H:%M')}.") + " Open Scanner health."
    return out


def watchdog():
    """Every 5 minutes: alert once when something goes wrong, and once when it is fixed.
    (Until 18 Dec 2026 this had the same name as scan_watchdog, so that one never ran and this one ran twice.)"""
    while True:
        time.sleep(5 * 60)                             # first check 5 minutes after start (the first scan runs)
        try:
            now = problems_now()
            for k, text in now.items():
                if k not in PROBLEMS and alert_config():
                    notify.send("🚨 Scanner problem\n" + text, 3, alert_extra(None, None, None))
            for k in [k for k in PROBLEMS if k not in now]:
                if alert_config():
                    notify.send("✅ Scanner back to normal\n" + {"token": "The Dhan token is working again.",
                                                                  "scan": "Scans are working again.",
                                                                  "stale": "Scans are running again."}[k], 3)
            PROBLEMS.clear()
            PROBLEMS.update(now)
        except Exception as e:                         # never let the watchdog die
            warn("watchdog", e)


def token_info():
    exp = token_expiry(TOKEN) if TOKEN and not DEMO else None
    return {"expires": datetime.fromtimestamp(exp, IST).strftime("%d %b %H:%M") if exp else None,
            "expired": bool(exp and exp < time.time()),
            "last_renewed": TOKEN_STATUS["last_renewed"], "note": TOKEN_STATUS["note"]}


# ── Phone access ────────────────────────────────────────────────────────────
FAILED_LOGINS = {}                                     # ip -> (count, locked until)


def loose(password):
    """Forgiving form of a password for comparing: phones capitalise the first letter,
    add spaces when pasting and change dashes, so those don't count."""
    return "".join(ch for ch in password.lower() if ch.isalnum())


def hash_pin(pin, salt):
    return hashlib.pbkdf2_hmac("sha256", pin.encode(), bytes.fromhex(salt), 120_000).hex()


def session_token():
    key = SETTINGS.get("session_key")
    if not key:
        return None
    if CLOUD:                                          # changing the password logs everyone out
        if not PASSWORD:
            return None
        return hmac.new(bytes.fromhex(key), b"cloud:" + hashlib.sha256(PASSWORD.encode()).digest(),
                        "sha256").hexdigest()
    return hmac.new(bytes.fromhex(key), b"phone-access", "sha256").hexdigest()


if CLOUD and not SETTINGS.get("session_key"):
    save_settings(session_key=secrets.token_hex(32))


def set_phone_access(enabled, pin=None):
    if pin:
        salt = secrets.token_hex(16)
        save_settings(pin_salt=salt, pin_hash=hash_pin(pin, salt),
                      session_key=secrets.token_hex(32))   # a new PIN logs out every phone
    save_settings(phone=bool(enabled))


def local_addresses():
    """This PC's addresses a phone can use: home Wi-Fi and Tailscale (100.x)."""
    ips = set()
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ips.add(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    try:
        ips.update(socket.gethostbyname_ex(socket.gethostname())[2])
    except OSError:
        pass
    out = []
    for ip in sorted(ips):
        if ip.startswith("127.") or ip.startswith("169.254."):
            continue
        a, b = (int(x) for x in ip.split(".")[:2])
        kind = "Tailscale - works from anywhere" if a == 100 and 64 <= b <= 127 else "Home Wi-Fi"
        out.append({"url": f"http://{ip}:{PORT}", "kind": kind})
    out.sort(key=lambda u: not u["kind"].startswith("Tailscale"))
    return out


def _png(size, pixel):
    raw = b"".join(b"\x00" + b"".join(bytes(pixel(x, y)) for x in range(size)) for y in range(size))
    chunk = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def _icon_pixel(x, y):
    """Home-screen icon: the Meridian mark (a gold globe with its meridian) on ink."""
    import math
    cx = cy = 90
    dx, dy = x + .5 - cx, y + .5 - cy
    r = math.hypot(dx, dy)
    gold, ink = (201, 164, 92), (13, 16, 21)

    def mix(a):                                        # a: 0..1 coverage of gold
        a = max(0.0, min(1.0, a))
        return tuple(round(i + (g - i) * a) for i, g in zip(ink, gold))
    ring = 1 - abs(r - 62) / 3.2                       # outer circle
    mer = (1 - abs(dx) / 2.6) if abs(dy) <= 62 else 0  # the meridian
    e = math.hypot(dx / 26, dy / 62)                   # inner ellipse
    ell = (1 - abs(e - 1) * 62 / 2.2) * .55 if r < 64 else 0
    dot = 1 - (r - 9) / 1.5 if r < 10.5 else 0
    return mix(max(ring, mer, ell, dot))


ICON = _png(180, _icon_pixel)
MANIFEST = json.dumps({"name": "Meridian · Market Desk", "short_name": "Meridian", "start_url": "/",
                       "display": "standalone", "background_color": "#0d1015", "theme_color": "#0d1015",
                       "icons": [{"src": "/icon.png", "sizes": "180x180", "type": "image/png"}]}).encode()

PAGE_STYLE = """<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="apple-mobile-web-app-capable" content="yes"><meta name="theme-color" content="#0d1015">
<link rel="apple-touch-icon" href="/icon.png"><link rel="manifest" href="/manifest.webmanifest">
<link href="https://fonts.googleapis.com/css2?family=Cormorant+Garamond:wght@600&family=Inter:wght@400;600&display=swap" rel="stylesheet">
<style>body{margin:0;min-height:100vh;display:grid;place-items:center;color:#e7e2d6;
background:radial-gradient(800px 420px at 80% -10%,rgba(201,164,92,.10),transparent 60%),#0d1015;
font:16px Inter,system-ui,-apple-system,sans-serif;padding:16px;box-sizing:border-box}
.box{width:min(340px,100%);box-sizing:border-box;background:linear-gradient(180deg,#171b23,#12161c);border:1px solid rgba(201,164,92,.22);
border-radius:18px;padding:28px 24px;text-align:center;box-shadow:0 30px 80px -20px rgba(0,0,0,.8)}
.mk{color:#c9a45c;font-size:30px;line-height:1}
h1{font:600 34px/1.1 "Cormorant Garamond",Georgia,serif;letter-spacing:.03em;margin:6px 0 2px;color:#efe7d4}
.tag{font:600 9px Inter,sans-serif;letter-spacing:.34em;text-transform:uppercase;color:#c9a45c;margin-bottom:16px}
p{color:#8d8a83;font-size:14px;margin:0 0 16px}
input{width:100%;box-sizing:border-box;padding:14px;border-radius:12px;border:1px solid #2c3340;background:#161a21;
color:#e7e2d6;font:600 24px Inter,monospace;text-align:center;letter-spacing:.3em}input:focus{outline:1px solid #c9a45c}
button{margin-top:14px;width:100%;padding:13px;border:0;border-radius:12px;font:600 16px Inter,system-ui;color:#17130b;
background:linear-gradient(180deg,#dcbd7d,#b38c4b);box-shadow:inset 0 1px 0 rgba(255,255,255,.28)}
.err{color:#f0b4b2;font-size:14px;min-height:20px;margin-top:10px}</style>"""
LOGIN_PAGE = f"""<!doctype html><html><head><meta charset="utf-8"><title>Meridian · Market Desk</title>{PAGE_STYLE}</head>
<body><form class="box" id="f"><svg class="mk" viewBox="0 0 32 32" width="38" height="38"><circle cx="16" cy="16" r="14.5" fill="none" stroke="#c9a45c" stroke-width="1.3"/><ellipse cx="16" cy="16" rx="6" ry="14.5" fill="none" stroke="#c9a45c" stroke-width="1" opacity=".55"/><path d="M16 1.5v29" stroke="#c9a45c" stroke-width="1.3"/><circle cx="16" cy="16" r="2.2" fill="#c9a45c"/></svg><h1>Meridian</h1><div class="tag">Market Desk</div><p>{"Enter your scanner password." if CLOUD else "Enter the phone PIN you set on your PC."}</p>
<input id="pin" type="password" autocapitalize="off" autocorrect="off" spellcheck="false" {'autocomplete="current-password" style="font-size:18px;letter-spacing:.05em"' if CLOUD else 'inputmode="numeric" autocomplete="current-password" maxlength="8"'} autofocus>
<label style="display:flex;gap:8px;align-items:center;justify-content:center;margin-top:10px;font-size:14px;color:#8a94a3">
<input type="checkbox" onchange="pin.type=this.checked?'text':'password'" style="width:18px;height:18px">Show password</label>
<button>Open</button><div class="err" id="e"></div></form>
<script>f.onsubmit=async e=>{{e.preventDefault();const r=await fetch('/api/login',{{method:'POST',
headers:{{'Content-Type':'application/json'}},body:JSON.stringify({{pin:pin.value}})}});
if(r.ok)location.reload();else{{e=await r.json();document.getElementById('e').textContent=e.error;pin.value=''}}}}</script>
</body></html>""".encode()
OFF_PAGE = f"""<!doctype html><html><head><meta charset="utf-8"><title>Meridian · Market Desk</title>{PAGE_STYLE}</head>
<body><div class="box"><h1>Phone access is off</h1><p>On your PC, open the scanner, click <b>Settings</b>
and turn on <b>Phone access</b> with a PIN. Then reload this page.</p></div></body></html>""".encode()


def chart_payload(symbol, side):
    with LOCK:
        item = CANDLES.get(symbol)
    if not item:
        return None
    candles, res = item
    ob = res.get(side) or res.get("bull") or res.get("bear")
    view = candles[-90:]
    offset = len(candles) - len(view)
    return {"symbol": symbol, "price": res["price"], "pct": res["pct"], "side": ob["side"],
            "candles": view, "ind": pivots.indicator(candles, view[0]["t"]),
            "zone": {"top": ob["top"], "bottom": ob["bottom"], "start": max(0, ob["index"] - offset)},
            "support": ob["support"], "resistance": ob["resistance"], "liquidity": ob["liquidity"],
            "score": ob["score"], "tests": ob["tests"]}


def pick_payload(symbol, book=None):
    with LOCK:
        item = (book if book is not None else PICKS).get(symbol)
    if not item:
        return None
    c, candles = item
    view = candles[-90:]
    return {"symbol": symbol, "price": c["price"], "pct": c["pct"], "side": c["side"], "pick": c,
            "candles": [{k: x[k] for k in "tohlcv"} for x in view], "ind": pivots.indicator(candles, view[0]["t"])}


def breakout_payload(symbol):
    with LOCK:
        item = BREAKOUTS.get(symbol)
    if not item:
        return None
    c15, st, levels, res = item
    view = c15[-60:]
    lo, hi = min(c["l"] for c in view), max(c["h"] for c in view)
    span = hi - lo
    near = [l for l in levels if lo - span * .5 <= l["price"] <= hi + span * .5]
    return {"symbol": symbol, "price": res["price"], "pct": res["pct"], "side": st["side"],
            "candles": [{k: c[k] for k in "tohlcv"} for c in view], "ind": pivots.indicator(c15, view[0]["t"]),
            "breakout_index": st["index"] - (len(c15) - len(view)) if st["index"] >= len(c15) - len(view) else None,
            "level": st["level"], "level_price": st["level_price"], "status": st["status"],
            "stop": st["stop"], "target": st["target"], "vol_ratio": st["vol_ratio"],
            "score": st["score"], "time": datetime.fromtimestamp(st["time"] + 900, IST).strftime("%d %b %H:%M"),
            "levels": [{"name": l["name"], "price": l["price"]} for l in near]}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def is_local(self):
        if CLOUD:                                       # behind Caddy every request looks local
            return False
        ip = self.client_address[0]
        return ip.startswith("127.") or ip in ("::1", "::ffff:127.0.0.1")

    def client_ip(self):
        if CLOUD:
            return (self.headers.get("X-Forwarded-For") or self.client_address[0]).split(",")[0].strip()
        return self.client_address[0]

    def can_admin(self):
        """Who may change settings: this PC, or anyone signed in to the cloud copy."""
        return self.is_local() or (CLOUD and self.signed_in())

    def signed_in(self):
        """This PC always; a phone only with phone access on and a valid PIN cookie.
        In the cloud: anyone with a valid password cookie."""
        if self.is_local():
            return True
        token = session_token()
        if CLOUD:
            if not token:
                return False
        elif not (SETTINGS.get("phone") and SETTINGS.get("pin_hash") and token):
            return False
        cookie = SimpleCookie(self.headers.get("Cookie", "")).get("obs")
        return bool(cookie) and hmac.compare_digest(cookie.value, token)

    def json_body(self):
        if not self.headers.get("Content-Type", "").startswith("application/json"):
            raise ValueError("JSON only")               # other websites can't send JSON without asking
        body = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length", 0)), 10000)) or b"{}")
        if not isinstance(body, dict):
            raise ValueError("bad body")
        return body

    def do_GET(self):
        url = urlparse(self.path)
        q = parse_qs(url.query)
        if url.path == "/icon.png":
            return self.send(200, ICON, "image/png")
        if url.path.startswith("/static/vendor/") and url.path.endswith(".js"):
            f = HERE / "static" / "vendor" / url.path.rsplit("/", 1)[1]   # the chart library (no paths in names)
            return self.send(200, f.read_bytes(), "text/javascript") if f.is_file() else self.send(404, {"error": "not found"})
        if url.path == "/manifest.webmanifest":
            return self.send(200, MANIFEST, "application/manifest+json")
        if url.path == "/healthz":
            return self.send(200, b"ok", "text/plain")
        if not self.signed_in():
            if url.path.startswith("/api/"):
                return self.send(401, {"error": "Sign in first."})
            page = LOGIN_PAGE if CLOUD or (SETTINGS.get("phone") and SETTINGS.get("pin_hash")) else OFF_PAGE
            return self.send(200, page, "text/html; charset=utf-8")
        if url.path in ("/", "/index.html"):
            self.send(200, (HERE / "static" / "index.html").read_bytes(), "text/html; charset=utf-8")
        elif url.path == "/api/state":
            with LOCK:
                self.send(200, dict(STATE, local=self.is_local(), admin=self.can_admin(), cloud=CLOUD,
                                    advanced=bool(SETTINGS.get("advanced"))))
        elif url.path == "/api/settings":
            if not self.can_admin():
                return self.send(403, {"error": "Settings can only be changed on the PC."})
            tok = SETTINGS.get("access_token") or ""
            self.send(200, {"client_id": SETTINGS.get("client_id") or CLIENT_ID,
                            "token_tail": tok[-4:] if tok else "", "saved_at": SETTINGS.get("saved_at"),
                            "saved_where": str(SETTINGS_FILE), "phone": bool(SETTINGS.get("phone")),
                            "has_pin": bool(SETTINGS.get("pin_hash")), "listening": HOST == "0.0.0.0",
                            "cloud": CLOUD, "public_url": PUBLIC_URL,
                            "picks_from": SETTINGS.get("intraday_from") or INTRADAY_FROM,
                            "intra_min_score": int(SETTINGS.get("intra_min_score") or 0),
                            "risk": risk.config(SETTINGS),
                            "min_turnover_cr": liq_limits()[0], "min_volume_lakh": liq_limits()[1],
                            "token": token_info(), "advanced": bool(SETTINGS.get("advanced")),
                            "alerts": {"on": bool(SETTINGS.get("alerts_on")), "via": SETTINGS.get("alert_via") or "ntfy",
                                   "retest_only": retest_only(),
                                   "kinds": list(SETTINGS.get("alert_kinds", ALERT_KINDS)) + ([] if SETTINGS.get("alert_kinds_v2")
                                            or "cas" in SETTINGS.get("alert_kinds", ALERT_KINDS) else ["cas"]),
                                   "topic": ntfy_topic(), "server": SETTINGS.get("ntfy_server") or notify.NTFY,
                                   "phone": SETTINGS.get("wa_phone") or "", "has_key": bool(SETTINGS.get("wa_key")),
                                   "last": [{"at": datetime.fromtimestamp(t, IST).strftime("%d %b %H:%M"), "ok": ok, "text": x}
                                            for t, ok, x in notify.LOG[-3:]]},
                            "urls": [] if CLOUD else local_addresses()})
        elif url.path == "/api/health":
            self.send(200, health_report())
        elif url.path == "/api/journal":
            live = []
            for f in sorted(SETTINGS_DIR.glob("trades-*.json")):
                try:
                    live += json.loads(f.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    pass
            try:
                bt = json.loads((SETTINGS_DIR / "backtest.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                bt = None
            self.send(200, {
                "live": {"intraday": journal.analyse(live), "btst": journal.analyse(SWINGS.rows, "btst")},
                "backtest": {"intraday": journal.analyse(bt["intraday"]["trades"]),
                             "btst": journal.analyse(bt["btst"]["trades"], "btst"), "ran_at": bt.get("ran_at")} if bt else None})
        elif url.path == "/api/backtest":
            try:
                rep = json.loads((SETTINGS_DIR / "backtest.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                rep = None
            try:
                cmp = json.loads((SETTINGS_DIR / "compare.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                cmp = None
            self.send(200, {"job": dict(BACKTEST), "report": rep, "compare": cmp,
                            "rules": SETTINGS.get("rules_names") or {}, "manual": SETTINGS.get("rules_manual") or {},
                            "btst_edge": SETTINGS.get("btst_edge", True)})
        elif url.path == "/api/performance":
            month = (q.get("month", [""])[0] or datetime.now(IST).strftime("%Y-%m"))[:7]
            if not (len(month) == 7 and month[4] == "-" and month.replace("-", "").isdigit()):
                return self.send(400, {"error": "month must be YYYY-MM"})
            self.send(200, trades.month_report(SETTINGS_DIR, month, SWINGS.rows))
        elif url.path == "/api/mine":
            month = (q.get("month", [""])[0] or datetime.now(IST).strftime("%Y-%m"))[:7]
            if not (len(month) == 7 and month[4] == "-" and month.replace("-", "").isdigit()):
                return self.send(400, {"error": "month must be YYYY-MM"})
            self.send(200, trades.mine_report(SETTINGS_DIR, month, SWINGS.rows, BNFS.rows, RESULTS.rows))
        elif url.path == "/api/btst":
            sym_ = q.get("symbol", [""])[0].upper()
            p = pick_payload(sym_, BTST_PICKS) or pick_payload(sym_, RESULT_PICKS)
            self.send(200 if p else 404, p or {"error": "not found"})
        elif url.path == "/api/pick":
            p = pick_payload(q.get("symbol", [""])[0].upper())
            self.send(200 if p else 404, p or {"error": "not found"})
        elif url.path == "/api/breakout":
            p = breakout_payload(q.get("symbol", [""])[0].upper())
            self.send(200 if p else 404, p or {"error": "not found"})
        elif url.path == "/api/bullion":
            p = bullion_payload(q.get("symbol", [""])[0].upper())
            self.send(200 if p else 404, p or {"error": "not found"})
        elif url.path == "/api/chart":
            p = chart_payload(q.get("symbol", [""])[0].upper(), q.get("side", ["bull"])[0])
            self.send(200 if p else 404, p or {"error": "not found"})
        else:
            self.send(404, {"error": "not found"})

    def do_POST(self):
        path = urlparse(self.path).path
        try:
            body = self.json_body()
        except ValueError:
            return self.send(400, {"error": "Bad request"})
        if path == "/api/login":
            return self.login(body)
        if path == "/api/hook/took":                   # "✓ Took it" on a phone notification (signed, no sign-in)
            return self.took_hook(body)
        if path == "/api/hook/exited":                 # "✓ I exited" on an exit alarm
            return self.exited_hook(body)
        if not self.signed_in():
            return self.send(401, {"error": "Sign in first."})
        if path == "/api/scan":
            WAKE.set()
            return self.send(200, {"ok": True})
        if path == "/api/pulse/scan":
            PULSE_WAKE.set()
            return self.send(200, {"ok": True})
        if path == "/api/results/scan":
            RES_WAKE.set()
            return self.send(200, {"ok": True})
        if path == "/api/bullion/scan":
            BULLION_WAKE.set()
            return self.send(200, {"ok": True})
        if path == "/api/logout":
            return self.send_cookie("", 0)
        if not self.can_admin():                        # everything below changes settings
            return self.send(403, {"error": "Settings can only be changed on the PC."})
        if path == "/api/backtest":
            if BACKTEST["status"] == "running":
                return self.send(200, {"ok": True, "running": True})
            BACKTEST.update(status="running", message="Starting…")
            threading.Thread(target=backtest_job, args=(bool(body.get("compare")),), daemon=True).start()
            return self.send(200, {"ok": True})
        if path == "/api/rules":
            kind, name = body.get("kind"), body.get("name")
            if name == "auto" and kind in ("intraday", "btst"):
                save_settings(rules_manual=dict(SETTINGS.get("rules_manual") or {}, **{kind: False}))
                try:
                    apply_best(json.loads((SETTINGS_DIR / "compare.json").read_text(encoding="utf-8")))
                except (OSError, ValueError):
                    pass
                WAKE.set()
                return self.send(200, {"ok": True})
            variants = dict(backtest.INTRADAY_VARIANTS if kind == "intraday" else backtest.SWING_VARIANTS if kind == "btst" else [])
            if name not in variants:
                return self.send(400, {"error": "Unknown rule variant."})
            rules, names = dict(SETTINGS.get("rules") or {}), dict(SETTINGS.get("rules_names") or {})
            rules[kind], names[kind] = variants[name], name
            save_settings(rules=rules, rules_names=names,
                          rules_manual=dict(SETTINGS.get("rules_manual") or {}, **{kind: True}))
            WAKE.set()
            return self.send(200, {"ok": True})
        if path == "/api/prefs":
            t = str(body.get("picks_from") or "").strip()
            if t not in ("09:30", "09:45", "10:00", "10:15"):
                return self.send(400, {"error": "Pick 09:30, 09:45, 10:00 or 10:15."})
            liq = {}
            for key, lo, hi in (("min_turnover_cr", 0, 5000), ("min_volume_lakh", 0, 500)):
                if body.get(key) in (None, ""):
                    continue
                try:
                    v = float(body[key])
                except (TypeError, ValueError):
                    v = -1
                if not lo <= v <= hi:
                    return self.send(400, {"error": "Liquidity: turnover 0–5000 crore, volume 0–500 lakh."})
                liq[key] = v
            for k, (lo, hi) in risk.LIMITS.items():
                v = body.get("risk_" + k)
                if v in (None, ""):
                    continue
                try:
                    v = float(v)
                except (TypeError, ValueError):
                    v = None
                if v is None or not lo <= v <= hi:
                    return self.send(400, {"error": f"Risk setting {k.replace('_', ' ')} must be between {lo:g} and {hi:g}."})
                liq["risk_" + k] = int(v) if k in ("capital", "max_open", "max_trades", "btst_max", "results_max") else v
            ms = body.get("intra_min_score")
            if ms not in (None, ""):
                try:
                    ms = float(ms)
                except (TypeError, ValueError):
                    ms = -1
                if not 0 <= ms <= 100:
                    return self.send(400, {"error": "The minimum intraday score must be between 0 and 100."})
                liq["intra_min_score"] = int(ms)
            save_settings(intraday_from=t, **liq)
            WAKE.set()                                  # rescan so the change shows now
            return self.send(200, {"ok": True})
        if path == "/api/display":
            save_settings(advanced=bool(body.get("advanced")))
            CAS_WAKE.set()
            BULLION_WAKE.set()
            return self.send(200, {"ok": True})
        if path == "/api/took":
            kind = body.get("kind")
            try:
                picked_at, sym = float(body.get("picked_at")), str(body.get("symbol") or "")
                data = None
                if not body.get("clear"):
                    entry = float(body.get("entry"))
                    ex = float(body["exit"]) if body.get("exit") not in (None, "") else None
                    qty = int(float(body["qty"])) if body.get("qty") not in (None, "") else None
                    if entry <= 0 or (ex is not None and ex <= 0) or (qty is not None and qty <= 0):
                        raise ValueError
                    inst = "option" if body.get("inst") == "option" else "stock"
                    sl = float(body["sl"]) if body.get("sl") not in (None, "") else None
                    if sl is not None and sl <= 0:
                        raise ValueError
                    data = {"entry": entry, "exit": ex, "qty": qty, "at": time.time(), "inst": inst, "sl": sl,
                            "sl_placed": bool(body.get("sl_placed"))}
                    if ex is not None:
                        data["exit_at"] = time.time()
            except (TypeError, ValueError):
                return self.send(400, {"error": "Enter your entry price (and exit price / quantity if you have them) as numbers."})
            if kind == "intra":
                day = datetime.fromtimestamp(picked_at, IST).strftime("%Y-%m-%d")
                if day == TRADES.day:
                    ok = trades.set_mine(TRADES.rows, picked_at, sym, data)
                    TRADES.save()
                else:
                    f = SETTINGS_DIR / f"trades-{day}.json"
                    try:
                        rows = json.loads(f.read_text(encoding="utf-8"))
                    except (OSError, ValueError):
                        rows = []
                    ok = trades.set_mine(rows, picked_at, sym, data)
                    if ok:
                        f.write_text(json.dumps(rows), encoding="utf-8")
            elif kind in ("swing", "bnf", "results"):
                book = {"swing": SWINGS, "bnf": BNFS, "results": RESULTS}[kind]
                ok = trades.set_mine(book.rows, picked_at, sym, data)
                book.save()
            if ok and data:
                fill_mine(kind, picked_at, sym)
            else:
                ok = False
            if not ok:
                return self.send(404, {"error": "That trade wasn't found."})
            GUARD_WAKE.set()                            # re-check the circuit breakers now
            with LOCK:
                STATE["trades"] = TRADES.view()
                if STATE.get("btst"):
                    STATE["btst"]["book"] = SWINGS.view()
                    if STATE["btst"].get("bnf"):
                        STATE["btst"]["bnf"]["book"] = BNFS.view()
            return self.send(200, {"ok": True})
        if path == "/api/alerts":
            via = body.get("via") if body.get("via") in ("ntfy", "whatsapp") else "ntfy"
            kinds = [k for k in (body.get("kinds") if isinstance(body.get("kinds"), list) else ALERT_KINDS) if k in ALERT_KINDS]
            ch = {"alerts_on": bool(body.get("on")), "alert_via": via, "alert_kinds": kinds, "alert_kinds_v2": True,
                  "retest_only_v2": body.get("retest_only") is True}
            if via == "ntfy":
                topic = notify.clean_topic(body.get("topic")) if body.get("topic") else ntfy_topic()
                if not topic:
                    return self.send(400, {"error": "The topic name can use letters, numbers, - and _ (6 to 64 characters)."})
                ch["ntfy_topic"] = topic
            else:
                phone = notify.clean_phone(body.get("phone"))
                if body.get("phone") and not phone:
                    return self.send(400, {"error": "Enter the phone number with its country code, e.g. +91 98765 43210."})
                key = str(body.get("key") or "").strip()
                if key and not (key.isdigit() and 4 <= len(key) <= 12):
                    return self.send(400, {"error": "The CallMeBot API key is the number it sent you (digits only)."})
                if phone:
                    ch["wa_phone"] = phone
                if key:
                    ch["wa_key"] = key
            save_settings(**ch)
            if ch["alerts_on"] and not alert_config():
                return self.send(400, {"error": "Saved, but WhatsApp alerts need both your number and the API key."})
            return self.send(200, {"ok": True})
        if path == "/api/alerts/test":
            cfg = alert_config(force=True)
            if not cfg:
                return self.send(400, {"error": "Save the alert settings first."})
            ok, detail = notify.send_now(cfg, "✅ Meridian alerts are working\nYou'll get new picks, "
                                              "entries and exits here.", 4)
            notify.LOG.append((time.time(), ok, "test message" if ok else detail))
            return self.send(200 if ok else 400, {"ok": ok, "error": None if ok else detail})
        if path == "/api/forget":
            forget_keys()
            self.send(200, {"ok": True})
        elif path == "/api/phone":
            if CLOUD:
                return self.send(400, {"error": "Not needed in the cloud: every device signs in with the password."})
            pin = str(body.get("pin") or "").strip()
            if pin and not (pin.isdigit() and 4 <= len(pin) <= 8):
                return self.send(400, {"error": "The PIN should be 4 to 8 digits."})
            if body.get("enabled") and not pin and not SETTINGS.get("pin_hash"):
                return self.send(400, {"error": "Choose a PIN first."})
            set_phone_access(body.get("enabled"), pin or None)
            self.send(200, {"ok": True})
        elif path == "/api/keys":
            cid = str(body.get("client_id", "")).strip()
            tok = str(body.get("access_token", "")).strip()
            if not tok and SETTINGS.get("access_token") and cid == SETTINGS.get("client_id"):
                return self.send(400, {"error": "Paste a new access token, or press Close to keep the saved one."})
            if not cid.isdigit():
                self.send(400, {"error": "Client ID should be numbers only."})
            elif len(tok) < 20 or any(c.isspace() for c in tok):
                self.send(400, {"error": "That access token doesn't look complete. Copy the whole token."})
            else:
                save_keys(cid, tok)
                save_settings(token_shared=None)          # pasted here: the scanner manages this token itself
                self.send(200, {"ok": True})
        elif path == "/api/keys/shared":                  # the trading desk on this server, with its token
            cid = str(body.get("client_id", "")).strip()
            tok = str(body.get("access_token", "")).strip()
            if not cid.isdigit() or len(tok) < 20 or any(c.isspace() for c in tok):
                self.send(400, {"error": "Bad client ID or token."})
            else:
                adopt_shared_token(cid, tok)
                self.send(200, {"ok": True})
        else:
            self.send(404, {"error": "not found"})

    def took_hook(self, body):
        kind, sym = body.get("kind"), str(body.get("symbol") or "")
        try:
            at = float(body.get("picked_at"))
        except (TypeError, ValueError):
            return self.send(400, {"error": "bad"})
        if kind not in ALERT_KINDS or not hmac.compare_digest(str(body.get("sig") or ""), hook_sig(kind, at, sym)):
            return self.send(403, {"error": "bad signature"})
        book = {"intra": TRADES, "swing": SWINGS, "bnf": BNFS, "results": RESULTS}[kind]
        row = next((r for r in book.rows if abs(r["picked_at"] - at) < 1 and r["symbol"] == sym), None)
        if not row:
            return self.send(404, {"error": "That trade wasn't found."})
        o = trades.option_of(row, kind)
        inst = "option" if (body.get("inst") == "option" and o) else "stock"
        if inst == "option":
            entry = (row.get("opt_fill") if kind == "bnf" else None) or o.get("entry")
            qty = o.get("lot")
        else:
            rt = row.get("rt") or {}
            entry = rt.get("price") if rt.get("state") == retest.CONFIRMED and rt.get("price") else row["entry"]
            qty = ((row.get("card") or {}).get("size") or {}).get("qty")
        if not entry:
            return self.send(400, {"error": "no price"})
        if not row.get("mine"):
            row["mine"] = {"entry": entry, "exit": None, "qty": qty, "at": time.time(), "via": "alert",
                           "inst": inst, "sl": None, "sl_placed": False}
            book.save()
            fill_mine(kind, row["picked_at"], sym)
        m = row["mine"]
        what = (o or {}).get("label") if inst == "option" else row["symbol"]
        notify.send(f"✓ Marked as taken · {what}\nAt {entry:,.2f}{f' × {qty}' if qty else ''} · your stop {m.get('sl') or 0:,.2f}. "
                    "Place that stop in Dhan now (Super Order). Correct the prices with TOOK in Meridian.", 3)
        GUARD_WAKE.set()
        return self.send(200, {"ok": True})

    def exited_hook(self, body):
        kind, sym = body.get("kind"), str(body.get("symbol") or "")
        try:
            at = float(body.get("picked_at"))
        except (TypeError, ValueError):
            return self.send(400, {"error": "bad"})
        if kind not in ALERT_KINDS or not hmac.compare_digest(str(body.get("sig") or ""), hook_sig(kind, at, sym)):
            return self.send(403, {"error": "bad signature"})
        book = {"intra": TRADES, "swing": SWINGS, "bnf": BNFS, "results": RESULTS}[kind]
        row = next((r for r in book.rows if abs(r["picked_at"] - at) < 1 and r["symbol"] == sym), None)
        if not row or not row.get("mine"):
            return self.send(404, {"error": "That trade wasn't found."})
        m = row["mine"]
        if m.get("exit") is None:
            m["exit"] = m.get("ltp") or m["entry"]
            m["exit_at"] = time.time()
            book.save()
        res = trades.mine_result(row, kind) or {}
        notify.send(f"✓ Closed · {discipline.name_of(m, row, trades.is_option(m, kind))}\nAt about {m['exit']:,.2f}"
                    + (f" · {res['rs']:+,.0f} ₹" if res.get("rs") is not None else "")
                    + ". Correct the exit price with TOOK in Meridian if it differs. Well done for exiting.", 3)
        GUARD_WAKE.set()
        return self.send(200, {"ok": True})

    def login(self, body):
        ip, now = self.client_ip(), time.time()
        count, until = FAILED_LOGINS.get(ip, (0, 0))
        word = "password" if CLOUD else "PIN"
        if until > now:
            return self.send(429, {"error": f"Too many wrong {word}s. Try again in {int(until - now) // 60 + 1} min."})
        given = str(body.get("pin") or "")
        if CLOUD:
            if not PASSWORD:
                return self.send(403, {"error": "No password is set on the server."})
            ok = hmac.compare_digest(hashlib.sha256(loose(given).encode()).digest(),
                                     hashlib.sha256(loose(PASSWORD).encode()).digest())
        else:
            if not (SETTINGS.get("phone") and SETTINGS.get("pin_hash")):
                return self.send(403, {"error": "Phone access is off on the PC."})
            ok = hmac.compare_digest(hash_pin(given, SETTINGS["pin_salt"]), SETTINGS["pin_hash"])
        if not ok:
            count += 1
            FAILED_LOGINS[ip] = (count, now + 600 if count >= 5 else 0)
            time.sleep(1)
            return self.send(401, {"error": f"Wrong {word}."})
        FAILED_LOGINS.pop(ip, None)
        self.send_cookie(session_token(), 7776000)

    def send_cookie(self, value, max_age):
        data = b'{"ok": true}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        secure = "; Secure" if CLOUD else ""
        self.send_header("Set-Cookie", f"obs={value}; Max-Age={max_age}; Path=/; HttpOnly; SameSite=Lax{secure}")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def main():
    r = dict(SETTINGS.get("rules") or {})              # intraday is breakouts only: drop a saved ORB choice
    if (r.get("intraday") or {}).get("setup", "breakout") != "breakout":
        r["intraday"] = {}
        save_settings(rules=r, rules_names=dict(SETTINGS.get("rules_names") or {}, intraday="Current rules"),
                      rules_manual=dict(SETTINGS.get("rules_manual") or {}, intraday=False))
    try:                                               # a comparison made before auto-pick existed: use it once
        if not SETTINGS.get("auto_applied") and (SETTINGS_DIR / "compare.json").exists():
            apply_best(json.loads((SETTINGS_DIR / "compare.json").read_text(encoding="utf-8")))
    except (OSError, ValueError, KeyError, TypeError) as e:
        print(f"Couldn't apply the saved comparison: {e}", file=sys.stderr)
    prev_end = run_started()

    def on_term(*_):
        run_ended("stopped")
        os._exit(0)
    try:
        signal.signal(signal.SIGTERM, on_term)
    except (ValueError, OSError, AttributeError):
        pass
    if prev_end is None and not DEMO and market_open():
        threading.Thread(target=lambda: (time.sleep(20), alert_config() and notify.send(
            "🚨 Scanner restarted after a crash\nIt stopped without being asked to (a crash, or the droplet ran out of "
            "memory) and came back by itself. Scans carry on; see Scanner health.", 3, alert_extra(None, None, None))),
            daemon=True).start()
    if not DEMO:
        n = load_daily_cache()
        if n:
            print(f"Reused {n} sets of today's daily candles from {CACHE_FILE}")
    start_scanner()
    threading.Thread(target=scan_watchdog, daemon=True).start()
    threading.Thread(target=token_keeper, daemon=True).start()
    threading.Thread(target=bullion_loop, daemon=True).start()
    threading.Thread(target=results_loop, daemon=True).start()
    threading.Thread(target=pulse_loop, daemon=True).start()
    threading.Thread(target=guard_loop, daemon=True).start()
    threading.Thread(target=cas_loop, daemon=True).start()
    notify.start(alert_config)
    threading.Thread(target=watchdog, daemon=True).start()
    try:
        server = ThreadingHTTPServer((HOST, PORT), Handler)
    except OSError:
        print(f"\n  Port {PORT} is already in use - the scanner is probably already running.")
        print(f"  Open http://localhost:{PORT} in your browser, or close the other black window first.\n")
        if "--no-browser" not in sys.argv:
            webbrowser.open(f"http://localhost:{PORT}")
        run_ended("stopped")
        sys.exit(1)
    url = f"http://{'localhost' if HOST in ('127.0.0.1', '0.0.0.0') else HOST}:{PORT}"
    print(f"Meridian (scanner) running at {url}" + ("   (DEMO data - click Connect Dhan on the dashboard)" if DEMO else ""))
    print(f"  Keys and phone PIN are saved in {SETTINGS_FILE}")
    if CLOUD:
        print(f"  Cloud mode: {PUBLIC_URL or 'behind Caddy'}; everyone signs in with the password.")
    elif SETTINGS.get("phone"):
        for u in local_addresses():
            print(f"  On your iPhone: {u['url']}   ({u['kind']})")
    if "--no-browser" not in sys.argv and not CLOUD:
        threading.Timer(1, webbrowser.open, [url]).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        run_ended("stopped")


if __name__ == "__main__":
    main()
