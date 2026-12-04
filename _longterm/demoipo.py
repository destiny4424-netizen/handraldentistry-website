"""Made-up IPOs for demo mode and the tests (invented companies, dates around today)."""
import math
import random
from datetime import date, datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))


def _wd(d, n):
    """n working days after (n > 0) or before (n < 0) d."""
    step = 1 if n > 0 else -1
    while n:
        d += timedelta(days=step)
        if d.weekday() < 5:
            n -= step
    return d


# (symbol, name, sme, open offset in working days, price band, lot, subs, sample RHP numbers, listing path)
SPEC = [
    ("SARAVANA", "Saravana Precision Ltd (demo)", False, -2, (380, 400), 37,
     {"qib": 62.4, "nii": 41.8, "retail": 14.2, "total": 38.6},
     {"gmp": 120, "pe": 32, "peer_pe": 41, "rev_growth": 24, "profit_growth": 31, "roe": 21, "de": 0.2, "ofs_pct": 35}, None),
    ("KOSHIFIN", "Koshi Finserv Ltd (demo)", False, -2, (290, 305), 49,
     {"qib": 0.9, "nii": 0.6, "retail": 1.4, "total": 1.0},
     {"gmp": 3, "pe": 58, "peer_pe": 30, "rev_growth": 9, "profit_growth": 4, "roe": 9, "de": 2.4, "ofs_pct": 100}, None),
    ("TRIVENI", "Triveni Tiles & Bath Ltd (demo)", True, -1, (95, 100), 1200,
     {"qib": 3.1, "nii": 18.0, "retail": 25.4, "total": 16.2}, {"gmp": 18, "pe": 19}, None),
    ("NIMBUS", "Nimbus Cloud Systems Ltd (demo)", False, 3, (520, 548), 27, {},
     {"gmp": 95, "pe": 74, "peer_pe": 52, "rev_growth": 38, "profit_growth": 45, "roe": 16, "de": 0.1, "ofs_pct": 80}, None),
    ("HIMGIRI", "Himgiri Foods Ltd (demo)", False, 6, (210, 222), 67, {}, {}, None),
    ("ANANTA", "Ananta Hospitals Ltd (demo)", False, -4, (650, 685), 21,
     {"qib": 118.0, "nii": 72.5, "retail": 21.3, "total": 79.6},
     {"gmp": 210, "pe": 45, "peer_pe": 60, "rev_growth": 27, "profit_growth": 35, "roe": 18, "de": 0.3, "ofs_pct": 40}, None),
    ("ORBITAL", "Orbital Logistics Ltd (demo)", False, -40, (140, 148), 101,
     {"qib": 54.0, "nii": 33.0, "retail": 9.8, "total": 31.5},
     {"gmp": 40, "pe": 28, "peer_pe": 34, "rev_growth": 21, "profit_growth": 26, "roe": 19, "de": 0.4, "ofs_pct": 45}, "up"),
    ("VELVET", "Velvet Apparel Ltd (demo)", False, -60, (315, 332), 45,
     {"qib": 7.2, "nii": 5.1, "retail": 3.3, "total": 5.0},
     {"gmp": 25, "pe": 48, "peer_pe": 35, "rev_growth": 10, "profit_growth": 6, "roe": 11, "de": 0.9, "ofs_pct": 90}, "fade"),
    ("BRIGHTEN", "Brighten Solar Ltd (demo)", False, -90, (180, 190), 78,
     {"qib": 1.2, "nii": 1.6, "retail": 2.1, "total": 1.5},
     {"gmp": 0, "pe": 66, "peer_pe": 40, "rev_growth": 12, "profit_growth": -5, "roe": 7, "de": 1.8, "ofs_pct": 70}, "down"),
]


def ipos(today=None):
    today = today or date.today()
    out = {}
    for sym, name, sme, off, (lo, hi), lot, subs, sample, path in SPEC:
        start = _wd(today, off) if off else today
        if start.weekday() >= 5:
            start = _wd(start, 1)
        close = _wd(start, 2)
        out[sym] = {"symbol": sym, "name": name, "sme": sme, "series": "SME" if sme else "EQ", "open": start.isoformat(),
                    "close": close.isoformat(), "listing": _wd(close, 3).isoformat(), "price_lo": lo, "price_hi": hi, "lot": lot,
                    "issue_size": None, "subs": dict(subs), "sample": dict(sample), "path": path}
    return out


def candles(rec):
    """Daily candles from the listing day to today for the listed demo IPOs."""
    if not rec.get("path"):
        return None
    lst = date.fromisoformat(rec["listing"])
    rng = random.Random(rec["symbol"])
    hi = rec["price_hi"]
    open_px = {"up": hi * 1.32, "fade": hi * 1.12, "down": hi * 0.96}[rec["path"]]
    drift = {"up": 0.0025, "fade": -0.0045, "down": -0.003}[rec["path"]]
    out, px, d = [], open_px, lst
    while d <= date.today():
        if d.weekday() < 5:
            o = px
            c = o * math.exp(drift + rng.gauss(0, 0.022))
            h, l_ = max(o, c) * (1 + abs(rng.gauss(0, 0.008))), min(o, c) * (1 - abs(rng.gauss(0, 0.008)))
            if d == lst:
                l_ = min(o, c) * 0.97
            t = datetime.combine(d, datetime.min.time(), IST).timestamp() + 9 * 3600
            out.append({"t": int(t), "o": round(o, 2), "h": round(h, 2), "l": round(l_, 2), "c": round(c, 2), "v": 100000})
            px = c
        d += timedelta(days=1)
    return out
