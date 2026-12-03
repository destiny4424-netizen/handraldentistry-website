"""The mutual-fund side of Long Term Picks: keeps every Direct Growth fund's NAV history, scores the funds within
their categories, answers the Funds tab and finds the fund alerts (lagging fund, market dip, rebalance).

  - The list and the latest NAVs: AMFI's NAVAll.txt, read every few hours (AMFI posts the day's NAVs by about
    11 pm IST); each new NAV is added to the stored history.
  - Each fund's full history once from mfapi.in (one fund a second in the background, about half an hour for
    all), then re-read monthly to catch corrections.
  - "The market" is the oldest Nifty 50 index fund's NAV: NIFTY with dividends, after a small cost.
Kept in LT_DATA_DIR/mf/<scheme code>.json. Demo mode uses made-up funds (demofunds.py).
"""
import json
import os
import threading
import time
import urllib.request
from datetime import date, datetime, timedelta, timezone

import demofunds
import fundplan
import funds

NAVALL = ["https://www.amfiindia.com/spages/NAVAll.txt", "https://portal.amfiindia.com/spages/NAVAll.txt"]
HISTORY = "https://api.mfapi.in/mf/{}"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"
IST = timezone(timedelta(hours=5, minutes=30))
KEEP_DAYS = int(365.25 * 11)
HIST_TTL = 30 * 86400

DATA, DEMO = None, False
INFO = {}                                              # code -> AMFI fields (latest NAV)
STATE = {"navall_at": 0, "navall_error": None, "hist_current": None, "hist_todo": 0, "hist_error": None,
         "scored_at": 0, "dirty": True, "scoring": False}
CACHE = {"funds": {}, "stats": {}, "market": [], "day": None}
EVENTS = {"day": None, "lagging": [], "history": []}
_lock = threading.Lock()
_score_lock = threading.Lock()
on_events = None                                       # set by the server: called with the day's new events


def init(data_dir, demo):
    global DATA, DEMO
    DATA, DEMO = data_dir, demo
    (DATA / "mf").mkdir(parents=True, exist_ok=True)
    if not demo:
        EVENTS.update(_load(DATA / "mfevents.json", EVENTS))
    if DEMO:
        for code, f in demofunds.funds().items():
            INFO[code] = f["info"]
    else:
        INFO.update({k: v for k, v in _load(DATA / "mf" / "_navall.json", {}).items()})


def _load(path, default):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return default


def _save(path, obj):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, separators=(",", ":")))
    os.replace(tmp, path)


def _get(url, timeout=40):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


# ── Data ─────────────────────────────────────────────────────────────────────────────────────
def series(code):
    if DEMO:
        f = demofunds.funds().get(code)
        return f["series"] if f else []
    hit = _load(DATA / "mf" / f"{code}.json", None)
    return [tuple(x) for x in (hit or {}).get("s") or []]


def _hist_at(code):
    try:
        return (DATA / "mf" / f"{code}.json").stat().st_mtime if not DEMO else time.time()
    except OSError:
        return 0


def fetch_navall():
    err = None
    for url in NAVALL:
        try:
            parsed = funds.parse_navall(_get(url).decode("utf-8", "replace"))
            if len(parsed) > 100:
                break
            err = f"NAVAll from {url} had only {len(parsed)} funds"
        except Exception as e:                        # noqa: BLE001 - try the other address
            err = f"{type(e).__name__}: {e}"
    else:
        STATE["navall_error"] = err
        return False
    with _lock:
        INFO.clear()
        INFO.update(parsed)
    _save(DATA / "mf" / "_navall.json", parsed)
    for code, f in parsed.items():                    # add the new NAV to each stored history
        p = DATA / "mf" / f"{code}.json"
        hit = _load(p, None)
        if hit and hit.get("s") and hit["s"][-1][0] < f["day"]:
            hit["s"].append([f["day"], f["nav"]])
            _save(p, hit)
    STATE.update(navall_at=time.time(), navall_error=None, dirty=True)
    return True


def fetch_history(code):
    obj = json.loads(_get(HISTORY.format(code)))
    s = funds.parse_history(obj)
    if not s:
        raise ValueError("no NAV history")
    cut = s[-1][0] - KEEP_DAYS
    _save(DATA / "mf" / f"{code}.json", {"at": time.time(), "s": [[d, v] for d, v in s if d >= cut]})
    STATE["dirty"] = True


def loop():
    """Background: NAVAll every 4 hours (and late evening), missing histories one a second, monthly re-reads."""
    last_fail = 0
    while True:
        try:
            now = datetime.now(IST)
            if time.time() - STATE["navall_at"] > 4 * 3600 or (now.hour == 23 and time.time() - STATE["navall_at"] > 3600):
                fetch_navall()
            todo = sorted((_hist_at(c), c) for c in list(INFO))
            todo = [c for at, c in todo if time.time() - at > HIST_TTL]
            STATE["hist_todo"] = len(todo)
            fails = 0
            for i, code in enumerate(todo[:400]):
                STATE.update(hist_current=code, hist_todo=len(todo) - i)
                try:
                    fetch_history(code)
                    STATE["hist_error"] = None
                    fails = 0
                except Exception as e:                # noqa: BLE001
                    STATE["hist_error"] = f"{code}: {type(e).__name__}: {e}"
                    fails += 1
                    if fails >= 5:
                        last_fail = time.time()
                        break
                time.sleep(1.0)
                if i % 100 == 99:
                    rescore()
            STATE["hist_current"] = None
            if STATE["dirty"]:
                rescore()
        except Exception as e:                        # noqa: BLE001 - keep going whatever happens
            STATE["hist_error"] = f"{type(e).__name__}: {e}"
            print("Funds:", e, flush=True)
        time.sleep(600 if time.time() - last_fail < 600 else 120)


# ── Scoring ──────────────────────────────────────────────────────────────────────────────────
def market_series(infos=None):
    """The oldest Nifty 50 index fund's NAVs (NIFTY with dividends)."""
    infos = infos or INFO
    best = []
    for code, info in infos.items():
        if funds.group_of(info) == "Index: Nifty 50":
            s = series(code)
            if len(s) > len(best):
                best = s
    return best


def rescore():
    """Measure and score every fund with history; then find the day's events."""
    if not _score_lock.acquire(blocking=False):
        return
    try:
        STATE.update(scoring=True, dirty=False)
        with _lock:
            infos = dict(INFO)
        mkt = market_series(infos)
        out = {}
        for code, info in infos.items():
            s = series(code)
            if len(s) < 30:
                continue
            m = funds.measure(s, mkt if funds.asset_class(info) in ("Equity", "Hybrid") else None)
            if m:
                out[code] = {"info": info, "m": m}
        stats = funds.score_all(out)
        day = max((f["m"]["day"] for f in out.values()), default=None)
        CACHE.update(funds=out, stats=stats, market=mkt, day=day)
        STATE["scored_at"] = time.time()
        find_events()
    finally:
        STATE["scoring"] = False
        _score_lock.release()


def scored():
    if not CACHE["funds"] and (DEMO or INFO):
        rescore()
    return CACHE["funds"]


def iso(d):
    return date.fromordinal(d).isoformat() if d else None


def find_events():
    """New lagging funds and market-dip levels since the last NAV day. Calls on_events with the new ones."""
    fs = CACHE["funds"]
    day = iso(CACHE["day"])
    if not day or EVENTS.get("day") == day:
        return []
    lag_now = sorted(c for c, f in fs.items() if f["s"]["lagging"] and f["s"]["score"] is not None)
    first = EVENTS.get("day") is None
    new = []
    for c in lag_now:
        if c in EVENTS.get("lagging", []) and not first:
            continue
        f = fs[c]
        best = best_in(f["g"], exclude=c)
        new.append({"day": day, "kind": "lagging", "code": c, "name": f["info"]["name"],
                    "title": f"Lagging its category: {f['info']['name']}",
                    "text": "Below the category's middle fund on 1-year return at each of the last 4 quarter-ends." +
                            (f" Best in the category now: {best['info']['name']} (score {best['s']['score']})." if best else ""),
                    "switch_to": best["info"]["code"] if best else None})
    below, crossed, _ = funds.dip(CACHE["market"])
    if first and not crossed and below:
        crossed = max([lvl for lvl in funds.DIP_LEVELS if below >= lvl], default=None)
    if crossed:
        new.append({"day": day, "kind": "dip", "code": None, "name": "NIFTY",
                    "title": f"Market dip: NIFTY {crossed}% below its high",
                    "text": f"NIFTY (with dividends) is {below:.0f}% below its 52-week high. A good time for a one-off top-up "
                            f"of your equity funds, or to move a bigger part of a lump sum in."})
    keep_from = (date.fromisoformat(day) - timedelta(days=90)).isoformat()
    EVENTS["history"] = [x for x in EVENTS.get("history", []) if x["day"] >= keep_from and x["day"] != day] + new
    EVENTS.update(day=day, lagging=lag_now)
    _save(DATA / "mfevents.json", EVENTS)
    if new and on_events and not first and not DEMO:
        try:
            on_events(new)
        except Exception as e:                        # noqa: BLE001
            print("Fund alerts:", e, flush=True)
    return new


def best_in(group, exclude=None):
    c = [f for code, f in CACHE["funds"].items() if f.get("g") == group and code != exclude and f["s"]["score"] is not None
         and not f["s"]["lagging"]]
    return max(c, key=lambda f: f["s"]["score"]) if c else None


# ── Answers for the page ─────────────────────────────────────────────────────────────────────
def compact(code, f):
    m, s, i = f["m"], f["s"], f["info"]
    return {"code": code, "name": i["name"], "house": (i.get("house") or "").replace(" Mutual Fund", ""),
            "category": i.get("category"), "group": f["g"], "asset": funds.asset_class(i), "score": s["score"],
            "verdict": s["verdict"], "tone": s["tone"], "ret_1y": m["ret_1y"], "cagr_3y": m["cagr_3y"],
            "cagr_5y": m["cagr_5y"], "max_dd": m["max_dd"], "consistency": s["consistency"], "sharpe": m["sharpe"],
            "down_capture": m["down_capture"], "age": m["age"], "lagging": s["lagging"], "nav": m["nav"],
            "flags": len(s["flags"])}


def screen(sid):
    fs = scored()
    sid = sid if any(x["id"] == sid for x in funds.SCREENS) else "best"
    if sid == "best":
        rows = []
        for g in {f["g"] for f in fs.values()}:
            b = best_in(g)
            if b:
                rows.append(compact(b["info"]["code"], b))
    else:
        rows = [compact(c, f) for c, f in fs.items() if funds.in_screen(sid, f)]
    rows.sort(key=lambda r: (r["score"] is None, -(r["score"] or 0)))
    return rows


def groups():
    order = {"Equity": 0, "Hybrid": 1, "Debt": 3, "Gold & silver": 4, "International": 5}
    out = {}
    for f in CACHE["funds"].values():
        a = "Index" if f["g"].startswith("Index:") else funds.asset_class(f["info"])
        out.setdefault(f["g"], [a, 0])[1] += 1
    return [{"group": g, "asset": a, "n": n} for g, (a, n) in
            sorted(out.items(), key=lambda kv: (order.get(kv[1][0], 2), kv[0]))]


def search(q, n=8):
    words = [w for w in q.lower().split() if w]
    if not words:
        return []
    fs = scored()
    hits = [(f["s"]["score"] or -1, c, f) for c, f in fs.items()
            if all(w in (f["info"]["name"] + " " + f["g"]).lower() for w in words)]
    hits.sort(key=lambda h: -h[0])
    return [{"code": c, "name": f["info"]["name"], "group": f["g"], "score": f["s"]["score"]} for _, c, f in hits[:n]]


def fund(code):
    fs = scored()
    f = fs.get(code)
    if not f:
        return {"error": "No such fund (only Direct plan, Growth option funds are covered)." if INFO else
                "Fund data is still loading; try again in a few minutes."}
    m, s, info = f["m"], f["s"], f["info"]
    st = CACHE["stats"].get(f["g"], {})
    ser = series(code)
    last = ser[-1][0]
    five = [p for p in ser if p[0] >= last - 1826]
    step = max(1, len(five) // 260)
    chart = [[(date.fromordinal(d) - date(1970, 1, 1)).days * 86400, v] for d, v in five[::step]]
    mkt = {d: v for d, v in CACHE["market"]}
    if five and five[0][0] in mkt and funds.asset_class(info) != "Debt":
        base = mkt[five[0][0]] / five[0][1]
        for row in chart:
            dd = date(1970, 1, 1).toordinal() + row[0] // 86400
            row.append(round(mkt[dd] / base, 4) if dd in mkt else None)
    keys = sorted(m["roll3"])[-60:]
    roll = {"months": keys, "fund": [m["roll3"][k] for k in keys], "category": [_r(st.get("roll3_median", {}).get(k)) for k in keys]}
    peers = sorted((x for x in fs.values() if x["g"] == f["g"]), key=lambda x: -(x["s"]["score"] or -1))
    rank = next((i for i, x in enumerate(peers) if x["info"]["code"] == code), 0) + 1
    m2 = {k: v for k, v in m.items() if k not in ("roll3", "roll1")}
    return {"code": code, "name": info["name"], "house": info.get("house"), "category": info.get("category"),
            "group": f["g"], "asset": funds.asset_class(info), "m": m2, "s": s, "rank": rank, "of": len(peers),
            "category_stats": {k: _r(st.get(k)) for k in ("median_cagr_3y", "median_cagr_5y", "median_max_dd")},
            "chart": chart, "roll": roll, "peers": [compact(x["info"]["code"], x) for x in peers[:6]],
            "nav_day": iso(m["day"]), "demo": DEMO, "advice": advice(f)}


def _r(v, nd=2):
    return None if v is None else round(v, nd)


def advice(f):
    s = f["s"]
    if s["score"] is None:
        return "Too new to judge: wait for 3 years of history, or pick a proven fund in the same category."
    if s["lagging"]:
        b = best_in(f["g"], exclude=f["info"]["code"])
        return ("Lagging its category for a year. If you hold it, consider switching" +
                (f" to {b['info']['name']} (score {b['s']['score']})" if b else "") +
                " (mind exit load and tax: switching is a sale).")
    if s["score"] >= 70:
        return "A top fund in its category: fine for a new SIP or lump sum."
    if s["score"] >= 55:
        return "A good fund. Keep it if you hold it; for new money, compare with the category's top funds."
    if s["score"] >= 40:
        return "Average for its category. Better options exist for new money."
    return "Below its category on most checks: prefer another fund for new money."


def market():
    below, _, hi_d = funds.dip(CACHE["market"])
    return {"below_high": below, "high_day": iso(hi_d), "day": iso(CACHE["day"]),
            "tip": None if below is None else
            "Market dip: a good time to top up equity funds." if below >= 10 else
            "Near its high: keep SIPs going, no need to top up." if below < 5 else
            "A small dip: SIPs are buying cheaper."}


def status():
    have = sum(1 for c in INFO if _hist_at(c)) if not DEMO else len(INFO)
    return {"funds": len(INFO), "histories": have, "scored": len(CACHE["funds"]),
            "navall_at": STATE["navall_at"], "navall_error": STATE["navall_error"], "hist_current": STATE["hist_current"],
            "hist_todo": STATE["hist_todo"], "hist_error": STATE["hist_error"], "nav_day": iso(CACHE["day"])}


# ── A phone's fund plan, holdings and alerts ────────────────────────────────────────────────
def plan(prefs):
    p = fundplan.build(list(scored().values()), prefs)
    p["made"] = time.time()
    return p


def holdings_view(mfd):
    fs = scored()
    out, eq_val, total = [], 0.0, 0.0
    for h in mfd.get("holdings") or []:
        f = fs.get(h["code"])
        if not f:
            out.append(dict(h, name=h.get("name") or h["code"], advice="No data for this fund yet.", tone="muted"))
            continue
        nav = f["m"]["nav"]
        value = h["units"] * nav if h.get("units") else None
        gain = (value / h["amount"] - 1) * 100 if value and h.get("amount") else None
        if value:
            total += value
            if funds.asset_class(f["info"]) == "Equity":
                eq_val += value
            elif funds.asset_class(f["info"]) == "Hybrid":
                eq_val += value * 0.65
        s = f["s"]
        tone = "bad" if s["lagging"] else "warn" if (s["score"] or 50) < 40 else "good"
        out.append(dict(h, name=f["info"]["name"], group=f["g"], score=s["score"], verdict=s["verdict"], nav=nav,
                        value=round(value) if value else None, gain_pct=round(gain, 1) if gain is not None else None,
                        advice=advice(f) if tone != "good" else "Hold, and keep the SIP going.", tone=tone))
    target = (mfd.get("plan") or {}).get("equity_pct")
    reb = None
    if total > 0 and target is not None and all(x.get("value") for x in out):
        eq = eq_val / total * 100
        reb = {"equity_now": round(eq), "target": target, "drift": round(eq - target),
               "text": (f"Equity is {eq:.0f}% of your funds against the plan's {target}%: " +
                        ("move some from equity to debt funds." if eq > target else "move some from debt to equity funds.")
                        if abs(eq - target) > 10 else f"Equity {eq:.0f}% vs plan {target}%: no rebalancing needed.")}
    return out, reb


def my_codes(mfd):
    codes = {h["code"] for h in mfd.get("holdings") or []}
    for p in (mfd.get("plan") or {}).get("picks") or []:
        if p.get("fund"):
            codes.add(p["fund"]["code"])
    return codes


def me(mfd):
    holds, reb = holdings_view(mfd)
    codes = my_codes(mfd)
    hist = EVENTS.get("history", [])
    mine = [x for x in hist if x["code"] in codes or (x["kind"] == "dip" and codes)][-30:][::-1]
    return {"prefs": mfd.get("prefs"), "plan": mfd.get("plan"), "holdings": holds, "rebalance": reb, "alerts": mine,
            "market": market(), "horizons": fundplan.HORIZONS, "risks": fundplan.RISKS}


def alert_lines(mfd, new):
    """Push lines [(key, title, body)] for one phone from the day's new events, plus a monthly rebalance nudge."""
    codes = my_codes(mfd)
    held = {h["code"] for h in mfd.get("holdings") or []}
    lines = []
    for x in new:
        if x["kind"] == "lagging" and x["code"] in codes:
            verb = "Switch?" if x["code"] in held else "Plan fund lagging"
            lines.append((f"mf-lag-{x['code']}-{x['day'][:7]}", f"{verb} · {x['name']}", x["text"]))
        elif x["kind"] == "dip" and codes:
            lines.append((f"mf-dip-{x['title']}-{x['day'][:7]}", x["title"], x["text"]))
    _, reb = holdings_view(mfd)
    if reb and abs(reb["drift"]) > 10:
        lines.append((f"mf-rebal-{date.today().isoformat()[:7]}", "Time to rebalance your funds", reb["text"]))
    return lines


def clean_holding(body):
    """A holding from the page: {"code", "amount", "units", "sip"} or an error."""
    code = str(body.get("code") or "")
    if not code.isdigit() or len(code) > 8:
        return None, "Unknown fund."
    try:
        amount = float(str(body.get("amount") or 0).replace(",", ""))
        units = float(str(body.get("units") or 0).replace(",", ""))
        sip = float(str(body.get("sip") or 0).replace(",", ""))
        assert 0 <= amount < 1e10 and 0 <= units < 1e10 and 0 <= sip < 1e8 and (amount > 0 or sip > 0)
    except (TypeError, ValueError, AssertionError):
        return None, "Enter the amount you invested (or your monthly SIP)."
    f = scored().get(code)
    return {"code": code, "name": f["info"]["name"] if f else code, "amount": round(amount, 2), "units": round(units, 4),
            "sip": round(sip), "date": datetime.now(IST).strftime("%d %b %Y")}, None
