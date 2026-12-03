"""Made-up mutual funds for demo mode and the tests: invented fund houses and NAVs, no real scheme."""
import math
import random
from datetime import date, timedelta

HOUSES = ["Aurora", "Banyan", "Cedar", "Deccan", "Everest", "Falcon", "Granite", "Harbor", "Indus", "Jasper"]
# (asset, category, how many, yearly extra return vs market (spread), market beta, own noise, yearly return if debt)
CATS = [
    ("Equity", "Large Cap Fund", 7, 0.012, 0.92, 0.035, None),
    ("Equity", "Flexi Cap Fund", 7, 0.02, 0.98, 0.05, None),
    ("Equity", "Large & Mid Cap Fund", 5, 0.02, 1.02, 0.05, None),
    ("Equity", "Mid Cap Fund", 6, 0.03, 1.12, 0.07, None),
    ("Equity", "Small Cap Fund", 6, 0.035, 1.22, 0.09, None),
    ("Equity", "Focused Fund", 4, 0.02, 1.0, 0.06, None),
    ("Equity", "ELSS", 5, 0.02, 1.0, 0.05, None),
    ("Other", "Index Funds", 5, 0.0, 1.0, 0.004, None),
    ("Hybrid", "Aggressive Hybrid Fund", 4, 0.012, 0.72, 0.03, None),
    ("Hybrid", "Dynamic Asset Allocation or Balanced Advantage", 4, 0.01, 0.5, 0.025, None),
    ("Debt", "Corporate Bond Fund", 4, 0.004, 0.0, 0.01, 0.073),
    ("Debt", "Short Duration Fund", 4, 0.004, 0.0, 0.008, 0.07),
    ("Debt", "Banking and PSU Fund", 3, 0.003, 0.0, 0.009, 0.071),
    ("Debt", "Gilt Fund", 3, 0.006, 0.0, 0.03, 0.074),
    ("Debt", "Liquid Fund", 3, 0.001, 0.0, 0.001, 0.065),
]
INDEX_NAMES = ["Nifty 50 Index Fund", "Nifty 50 Index Fund", "Nifty 50 Index Fund", "Nifty Next 50 Index Fund",
               "Nifty Midcap 150 Index Fund"]
YEARS = 11
_cache = {}


def _days(end=None):
    end = end or date.today()
    while end.weekday() >= 5:
        end -= timedelta(days=1)
    start = end - timedelta(days=int(365.25 * YEARS))
    out, d = [], start
    while d <= end:
        if d.weekday() < 5:
            out.append(d.toordinal())
        d += timedelta(days=1)
    return out


def market():
    """[(ordinal day, level)]: ten years of a made-up NIFTY total-return index (12% a year, a 2020-like crash,
    a 9% dip at the end so the top-up alert has something to say)."""
    if "mkt" in _cache:
        return _cache["mkt"]
    rng = random.Random("m5")
    days = _days()
    lvl, out = 100.0, []
    n = len(days)
    for i, d in enumerate(days):
        r = 0.12 / 252 + rng.gauss(0, 0.15 / math.sqrt(252))
        k = i / n
        if 0.47 < k < 0.485:
            r -= 0.012                                 # the crash
        elif 0.485 < k < 0.56:
            r += 0.0024                                # and the recovery
        if k > 0.985:
            r -= 0.0027
        lvl *= math.exp(r)
        out.append((d, round(lvl, 4)))
    _cache["mkt"] = out
    return out


def funds():
    """{code: {"info": {...AMFI fields}, "series": [(ordinal, nav)]}}"""
    if "funds" in _cache:
        return _cache["funds"]
    mkt = market()
    out, code = {}, 900001
    for asset, cat, n, spread, beta, noise, debt in CATS:
        for j in range(n):
            rng = random.Random(f"{cat}-{j}")
            house = HOUSES[(j * 3 + len(cat)) % len(HOUSES)]
            if cat == "Index Funds":
                name = f"{house} {INDEX_NAMES[j]}"
                alpha = -0.002 - 0.003 * j % 0.008                 # cost and tracking difference
                bt = {"Nifty Next 50 Index Fund": 1.1, "Nifty Midcap 150 Index Fund": 1.15}.get(INDEX_NAMES[j], 1.0)
            else:
                name = f"{house} {cat.replace(' Fund', '').replace('Dynamic Asset Allocation or ', '')} Fund"
                alpha = rng.gauss(0, spread) + (0.015 if j == 0 else -0.012 if j == n - 1 else 0)
                bt = beta * rng.uniform(0.9, 1.08) if beta else 0
            age = YEARS if j < n - 1 else rng.choice([YEARS, 2.2])      # the last one is sometimes new
            start = len(mkt) - int(252 * age)
            nav, series = 10.0 + rng.uniform(0, 40), []
            for i in range(max(start, 1), len(mkt)):
                mret = math.log(mkt[i][1] / mkt[i - 1][1])
                own = rng.gauss(0, noise / math.sqrt(252))
                if debt is not None:
                    r = debt / 252 + alpha / 252 + own
                    if cat == "Gilt Fund" and 0.47 < i / len(mkt) < 0.48:
                        r += 0.002
                else:
                    r = bt * (mret - 0.12 / 252) + 0.12 / 252 + alpha / 252 + own
                    if j == n - 2 and i > len(mkt) - 330:
                        r -= 0.08 / 252                               # one fund has been lagging for a year
                nav *= math.exp(r)
                series.append((mkt[i][0], round(nav, 4)))
            out[str(code)] = {"info": {"code": str(code), "name": name, "house": f"{house} Mutual Fund (demo)",
                                       "asset": asset, "category": cat,
                                       "nav": series[-1][1], "day": series[-1][0]}, "series": series}
            code += 1
    _cache["funds"] = out
    return out
