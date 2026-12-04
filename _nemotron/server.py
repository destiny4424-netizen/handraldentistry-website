"""Nemotron Scanner: NSE F&O stocks scanned for intraday and swing setups, then reviewed by NVIDIA Nemotron.

    python3 server.py             http://localhost:3090 (demo data until it has Dhan keys)
    python3 server.py --demo      always demo data

1. The scans (scan.py) are plain rules on Dhan candles: 5-minute candles for intraday, daily for swing.
2. The 10 strongest longs and 10 strongest shorts of each go to Nemotron (nemotron.py), which says
   TAKE / WATCH / SKIP for each, with why and the main risk. Without an NVIDIA key, simple rules stand in (demo).
It never places orders.

Dhan keys, in order: saved in this app (Settings; NEMO_DATA_DIR/settings.json), else Meridian's saved keys
(NEMO_SHARED_SETTINGS, default /var/lib/orderblock-scanner/settings.json or ~/.orderblock-scanner/settings.json),
read-only and re-read when they change, so the token Meridian renews every day carries over. No keys: demo data.
The NVIDIA key (build.nvidia.com) is saved in settings.json too, or given as NVIDIA_API_KEY. It is never sent
back to the page.

Environment:
  NEMO_HOST / NEMO_PORT     where to listen (127.0.0.1:3090)
  NEMO_DATA_DIR             settings, last results, Dhan's instrument list (~/.nemotron-scanner)
  NEMO_CLOUD=1              behind Caddy on the droplet: Dhan keys can't be changed from the web (Meridian's are used)
  NEMO_DEMO=1               demo candles even with keys
  NVIDIA_API_KEY            NVIDIA key, if not saved in Settings
  NEMO_MODEL                model (default auto: the best Nemotron NVIDIA serves to the key)
  NEMO_BASE_URL             OpenAI-style API address (default NVIDIA's; a self-hosted NIM works too)
  NEMO_ONLY                 comma-separated symbols, to scan only those (testing)
Only Python's standard library is used.
"""
import csv
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

import demo as demodata
import nemotron
import scan
from scan import IST

HERE = Path(__file__).resolve().parent
API = "https://api.dhan.co/v2"
SCRIP_MASTER = "https://images.dhan.co/api-data/api-scrip-master.csv"

HOST = os.environ.get("NEMO_HOST", "127.0.0.1")
PORT = int(os.environ.get("NEMO_PORT", "3090"))
DATA = Path(os.environ.get("NEMO_DATA_DIR") or Path.home() / ".nemotron-scanner")
CLOUD = os.environ.get("NEMO_CLOUD") == "1"
FORCE_DEMO = os.environ.get("NEMO_DEMO", "").lower() in ("1", "true", "yes") or "--demo" in sys.argv
BASE_URL = os.environ.get("NEMO_BASE_URL") or nemotron.BASE_URL
ONLY = {s.strip().upper() for s in os.environ.get("NEMO_ONLY", "").split(",") if s.strip()}
SHARED = [Path(p) for p in (os.environ.get("NEMO_SHARED_SETTINGS") or "").split(os.pathsep) if p] or \
    [Path("/var/lib/orderblock-scanner/settings.json"), Path.home() / ".orderblock-scanner" / "settings.json"]
MODES = ("intraday", "swing")
PER_SIDE = 10
# Intraday scans: every 15 minutes, 20 seconds after the candle closes. Swing: once after the close.
INTRADAY_TIMES = [(h, m) for h in range(9, 15) for m in (0, 15, 30, 45) if (9, 30) <= (h, m) <= (14, 30)]
SWING_TIME = (15, 40)

DATA.mkdir(parents=True, exist_ok=True)
SETTINGS_FILE = DATA / "settings.json"
RESULTS_FILE = DATA / "results.json"
LOCK = threading.Lock()


# ── Settings and keys ─────────────────────────────────────────────────────────────────────────
def load_json(p, default):
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return default


def save_json(p, d):
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=1))
    os.chmod(tmp, 0o600)
    os.replace(tmp, p)


def save_settings(**changes):
    with LOCK:
        s = load_json(SETTINGS_FILE, {})
        s.update(changes)
        s = {k: v for k, v in s.items() if v not in (None, "")}
        save_json(SETTINGS_FILE, s)
        return s


_shared = {"path": None, "mtime": None, "keys": (None, None)}


def dhan_keys():
    """(client id, access token, where from). This app's own keys first, then Meridian's."""
    own = load_json(SETTINGS_FILE, {})
    if own.get("client_id") and own.get("access_token"):
        return own["client_id"], own["access_token"], "this app"
    for p in SHARED:
        try:
            m = p.stat().st_mtime
        except OSError:
            continue
        if _shared["path"] != p or _shared["mtime"] != m:
            d = load_json(p, None)
            if not isinstance(d, dict):
                continue
            _shared.update(path=p, mtime=m, keys=(d.get("client_id"), d.get("access_token")))
        cid, tok = _shared["keys"]
        if cid and tok:
            return str(cid), tok, "Meridian"
    return None, None, None


def ai_settings():
    s = load_json(SETTINGS_FILE, {})
    return (s.get("nvidia_key") or os.environ.get("NVIDIA_API_KEY") or "",
            s.get("model") or os.environ.get("NEMO_MODEL") or nemotron.DEFAULT_MODEL)


def is_demo():
    return FORCE_DEMO or not dhan_keys()[1]


# ── Dhan ──────────────────────────────────────────────────────────────────────────────────────
class DhanError(Exception):
    pass


_pace = {"t": 0.0}
PACE_LOCK = threading.Lock()


def dhan_post(path, body, retries=3):
    cid, tok, _ = dhan_keys()
    if not tok:
        raise DhanError("No Dhan keys.")
    req = urllib.request.Request(API + path, data=json.dumps(body).encode(), method="POST",
                                 headers={"access-token": tok, "client-id": str(cid),
                                          "Content-Type": "application/json", "Accept": "application/json"})
    for attempt in range(retries):
        with PACE_LOCK:                                # Dhan's data API allows a few requests a second
            wait = _pace["t"] + 0.25 - time.time()
            if wait > 0:
                time.sleep(wait)
            _pace["t"] = time.time()
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            text = e.read().decode(errors="replace")
            if e.code == 429 or "DH-904" in text:
                time.sleep(2 * (attempt + 1))
                continue
            if e.code in (401, 403) or "DH-901" in text:
                raise DhanError("Dhan rejected the access token (it may have expired). Paste a new one in "
                                "Settings, or renew it in Meridian.") from None
            if "DH-902" in text:
                raise DhanError("This Dhan account has no Data API subscription.") from None
            return {}                                  # one stock's bad answer shouldn't stop the scan
        except (urllib.error.URLError, TimeoutError) as e:
            if attempt == retries - 1:
                raise DhanError(f"Can't reach Dhan: {getattr(e, 'reason', e)}") from None
            time.sleep(2)
    raise DhanError("Dhan kept rate-limiting the requests.")


def rows_of(d):
    ks = ("timestamp", "open", "high", "low", "close", "volume")
    if not isinstance(d, dict) or not all(isinstance(d.get(k), list) for k in ks):
        return []
    return [{"t": int(t), "o": o, "h": h, "l": l, "c": c, "v": v} for t, o, h, l, c, v in zip(*(d[k] for k in ks))]


def fno_stocks():
    """{symbol: NSE equity security id} for every stock with NSE stock futures (Dhan's list, kept 20 hours)."""
    cache = DATA / "scrip-master.csv"
    if not (cache.exists() and time.time() - cache.stat().st_mtime < 20 * 3600):
        try:
            with urllib.request.urlopen(SCRIP_MASTER, timeout=90) as r:
                tmp = cache.with_suffix(".tmp")
                tmp.write_bytes(r.read())
                os.replace(tmp, cache)
        except (urllib.error.URLError, TimeoutError) as e:
            if not cache.exists():
                raise DhanError(f"Couldn't download Dhan's list of instruments ({getattr(e, 'reason', e)}).") from None
    under, equity = set(), {}
    with open(cache, encoding="utf-8", errors="replace", newline="") as f:
        for row in csv.DictReader(f):
            if row.get("SEM_EXM_EXCH_ID") != "NSE":
                continue
            sym = row.get("SEM_TRADING_SYMBOL", "")
            if row.get("SEM_INSTRUMENT_NAME") == "FUTSTK":
                under.add(sym.split("-")[0])
            elif row.get("SEM_SEGMENT") == "E" and row.get("SEM_SERIES") == "EQ":
                equity[sym] = row["SEM_SMST_SECURITY_ID"]
    stocks = {s: equity[s] for s in sorted(under) if s in equity and "NSETEST" not in s}
    if ONLY:
        stocks = {s: i for s, i in stocks.items() if s in ONLY}
    if not stocks:
        raise DhanError("Couldn't find F&O stocks in Dhan's instrument list.")
    return stocks


def candles(mode, sid):
    now = datetime.now(IST)
    if mode == "intraday":
        body = {"securityId": str(sid), "exchangeSegment": "NSE_EQ", "instrument": "EQUITY", "interval": "5",
                "oi": False, "fromDate": (now - timedelta(days=7)).strftime("%Y-%m-%d 09:15:00"),
                "toDate": now.strftime("%Y-%m-%d %H:%M:%S")}
        return rows_of(dhan_post("/charts/intraday", body))
    body = {"securityId": str(sid), "exchangeSegment": "NSE_EQ", "instrument": "EQUITY", "expiryCode": 0,
            "oi": False, "fromDate": (now - timedelta(days=420)).strftime("%Y-%m-%d"),
            "toDate": (now + timedelta(days=1)).strftime("%Y-%m-%d")}
    return rows_of(dhan_post("/charts/historical", body))


# ── Scanning and reviewing ────────────────────────────────────────────────────────────────────
STATE = {"running": None, "progress": "", "error": {}, "reviewing": set()}
RESULTS = load_json(RESULTS_FILE, {})                  # mode -> {time, demo, scanned, passed, picks, review...}


def save_results():
    with LOCK:
        save_json(RESULTS_FILE, RESULTS)


def run_scan(mode, review=True):
    """Scan every F&O stock, keep the strongest, then ask Nemotron. Runs in a background thread."""
    if STATE["running"]:
        return False
    STATE["running"] = mode
    STATE["error"].pop(mode, None)
    try:
        demo = is_demo()
        if demo:
            universe = {s: s for s in demodata.SYMBOLS if not ONLY or s in ONLY}
        else:
            STATE["progress"] = "Reading Dhan's instrument list"
            universe = fno_stocks()
        fn = scan.intraday if mode == "intraday" else scan.swing
        found = []
        for i, (sym, sid) in enumerate(universe.items()):
            STATE["progress"] = f"{sym} ({i + 1} of {len(universe)})"
            if demo:
                rows = demodata.intraday(sym) if mode == "intraday" else demodata.daily(sym)
            else:
                rows = candles(mode, sid)
            try:
                p = fn(sym, rows)
            except (ValueError, ZeroDivisionError, KeyError, TypeError):
                p = None                               # odd data for one stock: skip it
            if p:
                found.append(p)
        picks = scan.rank(found, PER_SIDE)
        RESULTS[mode] = {"time": datetime.now(IST).isoformat(timespec="seconds"), "demo": demo,
                         "scanned": len(universe), "passed": len(found), "picks": picks}
        save_results()
    except DhanError as e:
        STATE["error"][mode] = str(e)
        return False
    finally:
        STATE["running"] = None
        STATE["progress"] = ""
    if review:
        run_review(mode)
    return True


def run_review(mode):
    res = RESULTS.get(mode)
    if not res or mode in STATE["reviewing"]:
        return
    STATE["reviewing"].add(mode)
    key, model = ai_settings()
    try:
        if key:
            r, used = nemotron.review(key, model, mode, res["picks"], BASE_URL)
            if used != model:
                save_settings(model=used)              # remember the one that works for this key
            r["model"], r["demo"] = used, False
        else:
            r = nemotron.demo_review(mode, res["picks"])
            r["model"], r["demo"] = "demo rules", True
        r["time"] = datetime.now(IST).isoformat(timespec="seconds")
        res["review"] = r
        res.pop("review_error", None)
    except nemotron.NemotronError as e:
        res["review_error"] = str(e)
    finally:
        STATE["reviewing"].discard(mode)
        save_results()


def in_background(fn, *args):
    threading.Thread(target=fn, args=args, daemon=True).start()


def scheduler():
    """Intraday scans in market hours (Mon-Fri), the swing scan after the close, and a first run at start."""
    done = set()
    for mode in MODES:
        if not RESULTS.get(mode) or RESULTS[mode].get("demo") != is_demo():
            run_scan(mode)
    while True:
        now = datetime.now(IST)
        if now.weekday() < 5 and not FORCE_DEMO:
            hm, today = (now.hour, now.minute), now.date().isoformat()
            for t in INTRADAY_TIMES:
                k = ("intraday", today, t)
                if hm >= t and k not in done and (now.hour * 60 + now.minute) - (t[0] * 60 + t[1]) < 10 \
                        and now.second >= 20:
                    done.add(k)
                    run_scan("intraday")
            k = ("swing", today)
            if hm >= SWING_TIME and k not in done:
                done.add(k)
                if not (RESULTS.get("swing", {}).get("time", "")[:10] == today
                        and RESULTS["swing"]["time"][11:16] >= "15:40"):
                    run_scan("swing")
        time.sleep(10)


def next_scan():
    now = datetime.now(IST)
    if FORCE_DEMO or now.weekday() >= 5:
        return None
    for t in INTRADAY_TIMES + [SWING_TIME]:
        if (now.hour, now.minute) < t:
            return f"{t[0]:02d}:{t[1]:02d}"
    return None


def state():
    key, model = ai_settings()
    _, tok, src = dhan_keys()
    return {"demo": is_demo(), "dhan": src if tok and not FORCE_DEMO else None, "ai": bool(key), "model": model,
            "cloud": CLOUD, "running": STATE["running"], "progress": STATE["progress"],
            "reviewing": sorted(STATE["reviewing"]), "errors": STATE["error"], "next_scan": next_scan(),
            "results": RESULTS}


# ── Web ───────────────────────────────────────────────────────────────────────────────────────
STATIC = {"/": ("index.html", "text/html; charset=utf-8")}


class Handler(BaseHTTPRequestHandler):
    server_version = "NemotronScanner"

    def log_message(self, fmt, *args):
        pass

    def send(self, code, body, ctype="application/json"):
        if not isinstance(body, bytes):
            body = (json.dumps(body) if ctype == "application/json" else str(body)).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def json_body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n > 100_000:
            return None
        try:
            d = json.loads(self.rfile.read(n) or b"{}")
            return d if isinstance(d, dict) else None
        except ValueError:
            return None

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/healthz":
            return self.send(200, "ok", "text/plain")
        if path == "/api/state":
            return self.send(200, state())
        if path in STATIC:
            name, ctype = STATIC[path]
            return self.send(200, (HERE / "static" / name).read_bytes(), ctype)
        self.send(404, {"error": "not found"})

    def do_POST(self):
        path = urlparse(self.path).path
        d = self.json_body()
        if d is None:
            return self.send(400, {"error": "Bad request."})
        mode = d.get("mode")
        if path == "/api/scan":
            if mode not in MODES:
                return self.send(400, {"error": "mode must be intraday or swing"})
            if STATE["running"]:
                return self.send(409, {"error": f"The {STATE['running']} scan is still running."})
            in_background(run_scan, mode)
            return self.send(202, {"ok": True})
        if path == "/api/review":
            if mode not in MODES or not RESULTS.get(mode):
                return self.send(400, {"error": "Scan first."})
            rv = RESULTS[mode].get("review", {})
            last = rv.get("time", "")
            if last and not rv.get("demo") and not RESULTS[mode].get("review_error") and \
                    (datetime.now(IST) - datetime.fromisoformat(last)).total_seconds() < 120:
                return self.send(429, {"error": "Nemotron reviewed this list less than 2 minutes ago."})
            in_background(run_review, mode)
            return self.send(202, {"ok": True})
        if path == "/api/settings":
            changes = {}
            if "nvidia_key" in d:
                changes["nvidia_key"] = str(d["nvidia_key"] or "").strip()[:300] or None
            if "model" in d:
                changes["model"] = str(d["model"] or "").strip()[:120] or None
            if "client_id" in d or "access_token" in d:
                if CLOUD:
                    return self.send(403, {"error": "On the server the Dhan keys come from Meridian."})
                changes["client_id"] = str(d.get("client_id") or "").strip()[:40] or None
                changes["access_token"] = str(d.get("access_token") or "").strip()[:2000] or None
            save_settings(**changes)
            if changes.get("nvidia_key") or (changes.get("model") and ai_settings()[0]):
                for m in MODES:                        # a new key or model: let Nemotron read the lists now
                    if RESULTS.get(m):
                        in_background(run_review, m)
            return self.send(200, {"ok": True})
        self.send(404, {"error": "not found"})


def main():
    threading.Thread(target=scheduler, daemon=True).start()
    srv = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"Nemotron Scanner on http://{HOST}:{PORT}{' (demo data)' if is_demo() else ''}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
