"""Mutual funds: read AMFI's NAV data, measure each fund against its own category, score it and flag it.

Data
  - AMFI's daily file (www.amfiindia.com/spages/NAVAll.txt) lists every scheme's latest NAV under headers that give
    its category, e.g. "Open Ended Schemes(Equity Scheme - Large Cap Fund)", then the fund house, then lines
    "code;ISIN;ISIN;name;NAV;02-Dec-2026".
  - Full NAV history per scheme from mfapi.in (a free public mirror of AMFI's history):
    {"meta": {...}, "data": [{"date": "02-12-2026", "nav": "101.2345"}, ...]} (newest first).
Only Direct plans with the Growth option are kept (no commission, nothing paid out), open-ended, no ETFs.

How a fund is judged (always against funds of the same category; index funds against funds on the same index):
  Consistency 30  how often its 3-year return (measured at every month-end) beat the category's middle fund
  Returns 25      3- and 5-year yearly returns, ranked in the category
  Risk 25         worst fall, ups and downs (volatility) and, for equity, how much of the market's falls it took
  Risk-adjusted 20 Sharpe and Sortino ratios (return per unit of risk; 6.5% risk-free), ranked in the category
Flags: under 3 years old, lagging the category for the last year (below the middle at each of the last 4
quarter-ends), falling more than the market. Costs (expense ratio) and fund size aren't in these files, so the
report reminds to check them.
"""
import math
import re
from datetime import date, datetime

RF = 6.5                                               # risk-free rate, % a year (about the 10-year G-sec)
EXCLUDE = re.compile(r"idcw|dividend|bonus|segregat|unclaimed|payout|reinvest|\bdaily\b|weekly|monthly|quarterly|"
                     r"annual|half.?yearly|\betf\b|exchange traded", re.I)


# ── Reading AMFI ─────────────────────────────────────────────────────────────────────────────
def parse_navall(text):
    """NAVAll.txt -> {code: {"code", "name", "house", "asset", "category", "nav", "day"}} (Direct Growth only)."""
    out, asset, cat, house, open_ended = {}, None, None, None, False
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("Scheme Code"):
            continue
        if ";" not in line:
            m = re.match(r"(.*?)Schemes?\s*\((.+)\)\s*$", line)
            if m:
                open_ended = "open" in m.group(1).lower()
                head = m.group(2)
                parts = [p.strip() for p in head.split(" - ", 1)]
                asset = parts[0].replace("Scheme", "").strip() if parts else None
                cat = parts[1] if len(parts) > 1 else parts[0]
            else:
                house = line
            continue
        f = [x.strip() for x in line.split(";")]
        if len(f) < 6 or not f[0].isdigit() or not open_ended:
            continue
        name, nav = f[3], f[4]
        if not keep(name, cat):
            continue
        try:
            v = float(nav)
            d = datetime.strptime(f[5], "%d-%b-%Y").date()
        except ValueError:
            continue
        out[f[0]] = {"code": f[0], "name": clean_name(name), "house": house, "asset": asset, "category": cat,
                     "nav": v, "day": d.toordinal()}
    return out


def keep(name, category=""):
    n = name.lower()
    if "direct" not in n or EXCLUDE.search(name) or "etf" in (category or "").lower():
        return False
    return "growth" in n or not re.search(r"\b(plan|option)\b.*\b(div|idcw)", n)


def clean_name(name):
    """"X Fund - Direct Plan - Growth" (in any order or bracketing) -> "X Fund"."""
    n = re.sub(r"\b(direct|growth)\b(\s*(plan|option))?", " ", name, flags=re.I)
    n = re.sub(r"\(\s*[-–]?\s*\)", " ", n)
    n = re.sub(r"(\s*[-–(]\s*)+$", "", re.sub(r"(\s*[-–]\s*)+(?=[-–]|$)", "", n))
    n = re.sub(r"\s+", " ", n).strip(" -–")
    return n or name


def parse_history(obj):
    """mfapi JSON -> [(ordinal day, nav)] oldest first."""
    pts = {}
    for row in (obj or {}).get("data") or []:
        try:
            d = datetime.strptime(row["date"], "%d-%m-%Y").date().toordinal()
            v = float(row["nav"])
        except (KeyError, ValueError, TypeError):
            continue
        if v > 0:
            pts[d] = v
    return sorted(pts.items())


def asset_class(f):
    """Equity / Debt / Hybrid for planning (index funds and FoFs by their name)."""
    a, c, n = (f.get("asset") or "").lower(), (f.get("category") or "").lower(), (f.get("name") or "").lower()
    if a.startswith("equity") or c == "elss":
        return "Equity"
    if a.startswith("debt"):
        return "Debt"
    if a.startswith("hybrid"):
        return "Hybrid"
    if re.search(r"gilt|g-sec|gsec|sdl|bond|crisil|psu|debt|t-bill|liquid|money market|income|duration|target maturity", n):
        return "Debt"
    if re.search(r"gold|silver|commodit", n):
        return "Gold & silver"
    if re.search(r"overseas|global|us |nasdaq|world|international|china|japan|s&p", n):
        return "International"
    if a.startswith("solution") or "retirement" in c or "children" in c:
        return "Hybrid"
    return "Equity"


INDEXES = [("nifty next 50", "Nifty Next 50"), ("nifty midcap 150", "Nifty Midcap 150"), ("midcap 150", "Nifty Midcap 150"),
           ("nifty smallcap 250", "Nifty Smallcap 250"), ("smallcap 250", "Nifty Smallcap 250"),
           ("nifty 500", "Nifty 500"), ("nifty 100", "Nifty 100"), ("nifty 200", "Nifty 200"),
           ("nifty bank", "Nifty Bank"), ("nifty it", "Nifty IT"), ("sensex", "Sensex"), ("nifty 50", "Nifty 50"),
           ("nifty50", "Nifty 50"), ("midcap", "Other midcap index"), ("smallcap", "Other smallcap index")]


def group_of(f):
    """The peer group a fund is compared within: its SEBI category, or for index funds the index it follows."""
    c = f.get("category") or "Other"
    if "index" in c.lower():
        n = (f.get("name") or "").lower()
        if asset_class(f) != "Equity":
            return "Index funds (debt)"
        for k, g in INDEXES:
            if k in n:
                return "Index: " + g
        return "Index: other"
    return c


# ── Measuring one fund ───────────────────────────────────────────────────────────────────────
def _at(series, day):
    """NAV on or before a day (series sorted), or None."""
    lo, hi, best = 0, len(series) - 1, None
    while lo <= hi:
        mid = (lo + hi) // 2
        if series[mid][0] <= day:
            best, lo = series[mid][1], mid + 1
        else:
            hi = mid - 1
    return best


def cagr_between(series, days_back, end=None):
    end = end or series[-1][0]
    first = series[0][0]
    if end - days_back < first - 5:
        return None
    a, b = _at(series, end - days_back), _at(series, end)
    if not a or not b:
        return None
    yrs = days_back / 365.25
    return ((b / a) ** (1 / yrs) - 1) * 100 if yrs >= 1 else (b / a - 1) * 100


def month_ends(series):
    """{(year, month): nav at that month's last NAV day}."""
    out = {}
    for d, v in series:
        dt = date.fromordinal(d)
        out[(dt.year, dt.month)] = v
    return out


def rolling(monthly, months):
    """{month: return over the previous `months` months (yearly % if 12+)} at each month-end."""
    keys = sorted(monthly)
    out = {}
    for i in range(months, len(keys)):
        a, b = monthly[keys[i - months]], monthly[keys[i]]
        if a > 0:
            yrs = months / 12
            out[keys[i]] = ((b / a) ** (1 / yrs) - 1) * 100 if yrs >= 1 else (b / a - 1) * 100
    return out


def measure(series, index_series=None):
    """The numbers for one fund. series: [(ordinal, nav)] oldest first."""
    if not series or len(series) < 30:
        return None
    last_d, last = series[-1]
    age = (last_d - series[0][0]) / 365.25
    m = {"nav": round(last, 4), "day": last_d, "age": round(age, 1),
         "ret_1y": cagr_between(series, 365), "cagr_3y": cagr_between(series, 1096), "cagr_5y": cagr_between(series, 1826),
         "cagr_10y": cagr_between(series, 3652)}
    recent = [p for p in series if p[0] >= last_d - 1096]
    rets = [math.log(b[1] / a[1]) for a, b in zip(recent, recent[1:]) if a[1] > 0 and b[1] > 0]
    if len(rets) > 120:
        per_year = len(rets) / max((recent[-1][0] - recent[0][0]) / 365.25, 0.1)
        mean = sum(rets) / len(rets)
        sd = (sum((r - mean) ** 2 for r in rets) / len(rets)) ** 0.5 * math.sqrt(per_year) * 100
        down = [min(r, 0) for r in rets]
        dd = (sum(r * r for r in down) / len(down)) ** 0.5 * math.sqrt(per_year) * 100
        c3 = m["cagr_3y"] if m["cagr_3y"] is not None else (math.exp(mean * per_year) - 1) * 100
        m["volatility"] = round(sd, 2)
        m["sharpe"] = round((c3 - RF) / sd, 2) if sd > 0.05 else None
        m["sortino"] = round((c3 - RF) / dd, 2) if dd > 0.05 else None
    else:
        m["volatility"] = m["sharpe"] = m["sortino"] = None
    five = [p for p in series if p[0] >= last_d - 1826]
    peak, worst, worst_at = None, 0.0, None
    for d, v in five:
        peak = v if peak is None or v > peak else peak
        if v / peak - 1 < worst:
            worst, worst_at = v / peak - 1, d
    m["max_dd"] = round(worst * 100, 1)
    monthly = month_ends(series)
    m["roll3"] = {f"{k[0]}-{k[1]:02d}": round(v, 2) for k, v in rolling(monthly, 36).items()}
    m["roll1"] = {f"{k[0]}-{k[1]:02d}": round(v, 2) for k, v in rolling(monthly, 12).items()}
    vals3 = list(m["roll3"].values())
    m["roll3_min"] = round(min(vals3), 1) if vals3 else None
    m["roll3_median"] = round(sorted(vals3)[len(vals3) // 2], 1) if vals3 else None
    m["up_capture"] = m["down_capture"] = m["beta"] = None
    if index_series and len(index_series) > 300:
        im = month_ends(index_series)
        keys = sorted(set(monthly) & set(im))[-61:]
        pairs = [(monthly[b] / monthly[a] - 1, im[b] / im[a] - 1) for a, b in zip(keys, keys[1:])]
        up = [(f, i) for f, i in pairs if i > 0]
        dn = [(f, i) for f, i in pairs if i < 0]
        if len(up) >= 6 and len(dn) >= 4:
            m["up_capture"] = round(sum(f for f, _ in up) / sum(i for _, i in up) * 100)
            m["down_capture"] = round(sum(f for f, _ in dn) / sum(i for _, i in dn) * 100)
            mi = sum(i for _, i in pairs) / len(pairs)
            mf = sum(f for f, _ in pairs) / len(pairs)
            var = sum((i - mi) ** 2 for _, i in pairs)
            m["beta"] = round(sum((f - mf) * (i - mi) for f, i in pairs) / var, 2) if var else None
    for k in ("ret_1y", "cagr_3y", "cagr_5y", "cagr_10y"):
        m[k] = round(m[k], 2) if m[k] is not None else None
    return m


# ── Comparing within a category and scoring ─────────────────────────────────────────────────
def _pct_rank(values, v, higher=True):
    """Share of the other values this one beats (0..1)."""
    xs = [x for x in values if x is not None]
    if v is None or len(xs) < 3:
        return None
    beat = sum(1 for x in xs if (x < v if higher else x > v)) + 0.5 * (sum(1 for x in xs if x == v) - 1)
    return max(0.0, min(1.0, beat / (len(xs) - 1)))


def _median(xs):
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return None
    n = len(xs)
    return xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2


def score_all(funds):
    """funds: {code: {"info": {...}, "m": measure()}}. Adds "g" (group), "cmp", "s" (score) to each, in place.
    Returns {group: {"n", "median_cagr_3y", "median_cagr_5y", "roll3_median": {month: median}}}."""
    groups = {}
    for code, f in funds.items():
        if f.get("m"):
            f["g"] = group_of(f["info"])
            groups.setdefault(f["g"], []).append(code)
    stats = {}
    for g, codes in groups.items():
        ms = [funds[c]["m"] for c in codes]
        r3 = {}
        r1 = {}
        for m in ms:
            for k, v in m["roll3"].items():
                r3.setdefault(k, []).append(v)
            for k, v in m["roll1"].items():
                r1.setdefault(k, []).append(v)
        stats[g] = {"n": len(codes), "median_cagr_3y": _median(m["cagr_3y"] for m in ms),
                    "median_cagr_5y": _median(m["cagr_5y"] for m in ms), "median_max_dd": _median(m["max_dd"] for m in ms),
                    "roll3_median": {k: _median(v) for k, v in r3.items() if len(v) >= 3},
                    "roll1_median": {k: _median(v) for k, v in r1.items() if len(v) >= 3}}
        col = {k: [m.get(k) for m in ms] for k in ("cagr_3y", "cagr_5y", "sharpe", "sortino", "max_dd", "volatility",
                                                    "down_capture")}
        for c in codes:
            f = funds[c]
            f["s"] = score_one(f["info"], f["m"], col, stats[g])
    return stats


def consistency(m, st, months=60):
    med = st["roll3_median"]
    keys = sorted(k for k in m["roll3"] if k in med)[-months:]
    if len(keys) < 12:
        return None, len(keys)
    return sum(1 for k in keys if m["roll3"][k] > med[k]) / len(keys), len(keys)


def lagging(m, st):
    """Below the category's middle fund on 1-year return at each of the last 4 quarter-ends."""
    med = st["roll1_median"]
    keys = sorted(k for k in m["roll1"] if k in med)
    if len(keys) < 10:
        return False
    pts = [keys[-1], keys[-4], keys[-7], keys[-10]]
    return all(m["roll1"][k] < med[k] for k in pts)


def score_one(info, m, col, st):
    parts = []                                         # (name, max points, fraction or None, value text, rule)
    cons, n = consistency(m, st)
    parts.append(("consistency", "Beats its category consistently", 30,
                  None if cons is None else max(0.0, min(1.0, (cons - 0.3) / 0.5)),
                  f"beat the middle fund in {cons * 100:.0f}% of {n} monthly 3-year periods" if cons is not None
                  else "under 4 years of history", "80%+ of periods full marks, under 30% none"))
    r3, r5 = _pct_rank(col["cagr_3y"], m["cagr_3y"]), _pct_rank(col["cagr_5y"], m["cagr_5y"])
    rr = [x for x in (r3, r5) if x is not None]
    parts.append(("returns", "Returns vs category", 25, sum(rr) / len(rr) if rr else None,
                  f"3 yrs {_f(m['cagr_3y'])}% a year (category {_f(st['median_cagr_3y'])}%), "
                  f"5 yrs {_f(m['cagr_5y'])}% (category {_f(st['median_cagr_5y'])}%)", "ranked in the category"))
    risk = [x for x in (_pct_rank(col["max_dd"], m["max_dd"]), _pct_rank(col["volatility"], m["volatility"], higher=False),
                        _pct_rank(col["down_capture"], m["down_capture"], higher=False)) if x is not None]
    parts.append(("risk", "Falls less than peers", 25, sum(risk) / len(risk) if risk else None,
                  f"worst fall {_f(m['max_dd'])}% (category {_f(st['median_max_dd'])}%)" +
                  (f", took {m['down_capture']}% of NIFTY's falls" if m.get("down_capture") is not None else ""),
                  "smaller falls and swings rank higher"))
    ra = [x for x in (_pct_rank(col["sharpe"], m["sharpe"]), _pct_rank(col["sortino"], m["sortino"])) if x is not None]
    parts.append(("riskadj", "Return for the risk taken", 20, sum(ra) / len(ra) if ra else None,
                  f"Sharpe {_f(m['sharpe'], 2)}, Sortino {_f(m['sortino'], 2)}", "ranked in the category"))
    got = sum(p[2] * p[3] for p in parts if p[3] is not None)
    avail = sum(p[2] for p in parts if p[3] is not None)
    score = round(got / avail * 100) if avail >= 45 and m["age"] >= 3 else None
    flags = []
    if m["age"] < 3:
        flags.append(("warn", f"New fund: only {m['age']:.1f} years of history; judge it again later."))
    lag = lagging(m, st)
    if lag:
        flags.append(("serious", "Lagging: below the category's middle fund on 1-year return at each of the last 4 quarter-ends."))
    if (m.get("down_capture") or 0) > 110 and asset_class(info) == "Equity":
        flags.append(("warn", f"Falls more than the market: took {m['down_capture']}% of NIFTY's down months."))
    if st["n"] < 4:
        flags.append(("warn", f"Only {st['n']} funds in this group: the comparison is rough."))
    if score is None:
        verdict, tone = "Too new to judge", "muted"
    elif lag:
        verdict, tone = "Lagging its category — watch", "warn"
    elif score >= 70:
        verdict, tone = "Top fund in its category", "good"
    elif score >= 55:
        verdict, tone = "Good fund", "ok"
    elif score >= 40:
        verdict, tone = "Average", "muted"
    else:
        verdict, tone = "Below its category", "bad"
    return {"score": score, "checked": round(avail / 100, 2), "verdict": verdict, "tone": tone, "lagging": lag,
            "consistency": round(cons * 100) if cons is not None else None,
            "parts": [{"id": p[0], "name": p[1], "max": p[2], "points": None if p[3] is None else round(p[2] * p[3], 1),
                       "value": p[4], "rule": p[5]} for p in parts],
            "flags": [{"level": a, "text": b} for a, b in flags]}


def _f(v, nd=1):
    return "–" if v is None else f"{v:.{nd}f}"


# ── Lists ────────────────────────────────────────────────────────────────────────────────────
SCREENS = [
    {"id": "best", "name": "Best in each category", "desc": "The top-scoring fund of every category (Direct, Growth)."},
    {"id": "consistent", "name": "Consistent equity", "desc": "Equity funds that beat their category's middle fund in 70%+ of "
                                                               "3-year periods, 5+ years old."},
    {"id": "lowrisk", "name": "Equity that falls less", "desc": "Equity funds taking under 85% of NIFTY's falls, score 60+."},
    {"id": "index", "name": "Index funds", "desc": "Low-cost funds that follow an index; within the same index, the higher "
                                                   "return usually means lower cost and tighter tracking."},
    {"id": "elss", "name": "Tax saving (ELSS)", "desc": "80C tax saving (old tax regime), 3-year lock-in."},
    {"id": "hybrid", "name": "Hybrid", "desc": "Equity and debt in one fund: smoother rides."},
    {"id": "debt", "name": "Debt for stability", "desc": "Debt funds, steadiest first within each category."},
    {"id": "all", "name": "All funds", "desc": "Every Direct Growth fund, best score first."},
]


def in_screen(sid, f):
    m, s, info = f["m"], f["s"], f["info"]
    a = asset_class(info)
    if sid == "all":
        return True
    if sid == "consistent":
        return a == "Equity" and (s["consistency"] or 0) >= 70 and m["age"] >= 5
    if sid == "lowrisk":
        return a == "Equity" and m.get("down_capture") is not None and m["down_capture"] < 85 and (s["score"] or 0) >= 60
    if sid == "index":
        return f["g"].startswith("Index:")
    if sid == "elss":
        return (info.get("category") or "").upper().startswith("ELSS")
    if sid == "hybrid":
        return a == "Hybrid"
    if sid == "debt":
        return a == "Debt"
    return False


# ── Market dip (for top-up alerts) ───────────────────────────────────────────────────────────
DIP_LEVELS = (10, 15, 20)


def dip(index_series):
    """(% below the 52-week high, the level just crossed today or None, day of that high)."""
    if not index_series or len(index_series) < 250:
        return None, None, None
    last_d = index_series[-1][0]
    year = [p for p in index_series if p[0] >= last_d - 365]
    hi_d, hi = max(year, key=lambda p: p[1])
    below = (1 - index_series[-1][1] / hi) * 100
    prev = (1 - index_series[-2][1] / max(v for d, v in year[:-1])) * 100 if len(year) > 1 else 0
    crossed = None
    for lvl in DIP_LEVELS:
        if below >= lvl > prev:
            crossed = lvl
    return round(below, 1), crossed, hi_d
