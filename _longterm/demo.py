"""Made-up companies for demo mode (no Dhan keys) and the tests. Names and numbers are invented: no real stock."""
import math
import random
import time

SECTORS = [("Consumer", "FMCG"), ("Consumer", "Paints"), ("IT", "Software services"), ("Healthcare", "Pharma"),
           ("Financials", "Private bank"), ("Financials", "NBFC"), ("Industrials", "Capital goods"),
           ("Materials", "Specialty chemicals"), ("Auto", "Auto parts"), ("Energy", "Power"),
           ("Materials", "Cement"), ("Consumer", "Retail"), ("Commodities", "Iron & Steel"),
           ("Energy", "Refineries & Marketing"), ("Telecommunication", "Telecom - Cellular & Fixed line services")]
WORDS = ["Aurora", "Banyan", "Cobalt", "Deccan", "Everest", "Falcon", "Granite", "Harbor", "Indus", "Jasper",
         "Kestrel", "Lotus", "Meridian", "Neem", "Orchid", "Peacock", "Quartz", "Riverstone", "Saffron", "Teak",
         "Umber", "Vega", "Willow", "Xenon", "Yamuna", "Zenith", "Amber", "Basalt", "Cedar", "Dune",
         "Ember", "Fern", "Garnet", "Hazel", "Iris", "Juniper", "Kaveri", "Lumen", "Monsoon", "Nilgiri",
         "Onyx", "Pine", "Raven", "Sable", "Tundra", "Ultra", "Vista", "Warden"]
YEARS = [f"Mar {y}" for y in range(2015, 2027)]
QUARTERS = [f"{m} {y}" for y in (2024, 2025, 2026) for m in ("Mar", "Jun", "Sep", "Dec")][-12:]


def universe():
    """[(symbol, name, security id)] of the demo companies."""
    out = []
    for i, w in enumerate(WORDS):
        sec = SECTORS[i % len(SECTORS)][1]
        out.append((f"{w.upper()[:8]}", f"{w} {sec.split()[0].title()} Ltd (demo)", f"D{i:03d}"))
    return out


def _kind(rng):
    return rng.choices(["compounder", "steady", "cyclical", "stretched", "weak", "leveraged"],
                       [3, 3, 2, 2, 2, 1])[0]


def fundamentals(symbol, name):
    rng = random.Random("f" + symbol)
    i = [u[0] for u in universe()].index(symbol) if symbol in [u[0] for u in universe()] else rng.randrange(99)
    sector, industry = SECTORS[i % len(SECTORS)]
    fin = industry in ("Private bank", "NBFC")
    kind = _kind(rng)
    g = {"compounder": 0.17, "steady": 0.11, "cyclical": 0.07, "stretched": 0.2, "weak": 0.03, "leveraged": 0.09}[kind]
    margin = {"compounder": 0.24, "steady": 0.17, "cyclical": 0.12, "stretched": 0.28, "weak": 0.07, "leveraged": 0.14}[kind]
    sales, s = [], rng.uniform(300, 8000)
    for _ in YEARS:
        swing = rng.uniform(-0.12, 0.12) if kind in ("cyclical", "weak") else rng.uniform(-0.03, 0.04)
        s *= 1 + g + swing
        sales.append(round(s))
    opm = [round(margin * 100 + rng.uniform(-2, 2) + (j * 0.15 if kind == "compounder" else 0)) for j in range(len(YEARS))]
    op = [sa * o / 100 for sa, o in zip(sales, opm)]
    debt_ratio = {"leveraged": 1.8, "cyclical": 0.6, "weak": 0.9}.get(kind, rng.choice([0.0, 0.02, 0.15, 0.3]))
    eqcap = round(rng.uniform(20, 200))
    reserves, res = [], sales[0] * 0.5
    interest, pbt, np_, eps, payout, debt, cfo, cfi = [], [], [], [], [], [], [], []
    for j, o in enumerate(op):
        nw = eqcap + res
        d = nw * debt_ratio
        it = d * 0.09
        dep = sales[j] * 0.03
        p = o - it - dep + sales[j] * 0.01
        if kind == "weak" and j in (3, 8):
            p = -abs(p) * 0.5
        n = p * 0.75
        res += n * 0.7
        reserves.append(round(res))
        interest.append(round(it, 1))
        pbt.append(round(p))
        np_.append(round(n))
        eps.append(round(n / eqcap * 10, 2))
        payout.append(round(rng.uniform(15, 40)) if n > 0 and kind != "leveraged" else 0)
        debt.append(round(d))
        cq = {"compounder": 1.05, "steady": 0.95, "stretched": 0.9, "leveraged": 0.45}.get(kind, 0.75)
        cfo.append(round(n * cq * rng.uniform(0.85, 1.15)))
        cfi.append(round(-sales[j] * rng.uniform(0.03, 0.08)))
    assets = [round(eqcap + r + d + s_ * 0.25) for r, d, s_ in zip(reserves, debt, sales)]
    roce = [round((p + it) / (eqcap + r + d) * 100) for p, it, r, d in zip(pbt, interest, reserves, debt)]
    prom0 = rng.choice([0, 38, 48, 55, 62, 72])
    drift = -1.2 if kind == "leveraged" else rng.uniform(-0.3, 0.2)
    promoter = [round(max(prom0 + drift * q, 0), 2) if prom0 else 0 for q in range(12)]
    fii = [round(10 + rng.uniform(-1, 1) + q * (0.3 if kind in ("compounder", "stretched") else -0.1), 2) for q in range(12)]
    dii = [round(8 + q * 0.1, 2) for q in range(12)]
    pub = [round(100 - a - b - c, 2) for a, b, c in zip(promoter, fii, dii)]
    qnp = [round(np_[-1] / 4 * (1 + g) ** ((q - 7) / 4) * rng.uniform(0.9, 1.1)) for q in range(8)]
    ttm_np, ttm_sales = round(sum(qnp[-4:])), round(sales[-1] * (1 + g / 2))
    pe = {"compounder": 45, "steady": 24, "cyclical": 12, "stretched": 85, "weak": 30, "leveraged": 14}[kind] * rng.uniform(0.8, 1.2)
    mcap = max(ttm_np, 1) * pe
    shares = eqcap / 10 * 1e7
    price = mcap * 1e7 / shares
    roe_s = [n / (eqcap + r) * 100 for n, r in zip(np_, reserves)]

    def rows(**kw):
        return {k.replace("_", " "): v for k, v in kw.items()}

    def cg(a, n):
        return round(((a[-1] / a[-1 - n]) ** (1 / n) - 1) * 100) if a[-1 - n] > 0 and a[-1] > 0 else None
    pl = {"cols": YEARS + ["TTM"],
          "rows": {("Revenue" if fin else "Sales"): sales + [ttm_sales], "Expenses": [a - b for a, b in zip(sales, op)] + [None],
                   ("Financing Profit" if fin else "Operating Profit"): [round(x) for x in op] + [None],
                   "OPM %": opm + [None], "Interest": interest + [None], "Profit before tax": pbt + [None],
                   "Net Profit": np_ + [ttm_np], "EPS in Rs": eps + [None], "Dividend Payout %": payout + [None]}}
    bs = {"cols": YEARS, "rows": {"Equity Capital": [eqcap] * len(YEARS), "Reserves": reserves,
                                  ("Borrowing" if fin else "Borrowings"): debt,
                                  "Other Liabilities": [round(a * 0.15) for a in assets],
                                  "Total Liabilities": assets, "Other Assets": [round(a * 0.4) for a in assets],
                                  "Total Assets": assets}}
    if fin:
        bs["rows"]["Deposits"] = [round(a * 3) for a in assets]
    out = {
        "name": name, "sector": sector, "industry": industry, "demo": True,
        "top": {"market_cap": round(mcap), "price": round(price, 2), "pe": round(pe, 1),
                "book_value": round((eqcap + reserves[-1]) * 1e7 / shares, 1),
                "div_yield": round(payout[-1] / pe, 2) if pe else 0, "roce": roce[-1], "roe": round(roe_s[-1], 1),
                "high": round(price * 1.12, 1), "low": round(price * 0.72, 1),
                "pledge": round(rng.choice([0, 0, 0, 2, 25]) if kind == "leveraged" else 0, 1)},
        "profit-loss": pl, "balance-sheet": bs,
        "cash-flow": {"cols": YEARS, "rows": {"Cash from Operating Activity": cfo, "Cash from Investing Activity": cfi}},
        "ratios": {"cols": YEARS, "rows": {"Debtor Days": [round(40 + (j * 4 if kind == "leveraged" else 0)) for j in range(len(YEARS))],
                                           "Cash Conversion Cycle": [55] * len(YEARS), "ROCE %": roce}},
        "quarters": {"cols": QUARTERS[-8:], "rows": {"Net Profit": qnp}},
        "shareholding": {"cols": QUARTERS, "rows": {"Promoters": promoter, "FIIs": fii, "DIIs": dii, "Public": pub,
                                                    "No. of Shareholders": [50000 + q * 900 for q in range(12)]}},
        "ranges": {"Compounded Sales Growth": {"10 Years": cg(sales, 10), "5 Years": cg(sales, 5), "3 Years": cg(sales, 3),
                                               "TTM": round((ttm_sales / sales[-1] - 1) * 100)},
                   "Compounded Profit Growth": {"10 Years": cg(np_, 10), "5 Years": cg(np_, 5), "3 Years": cg(np_, 3),
                                                "TTM": round((ttm_np / np_[-1] - 1) * 100) if np_[-1] > 0 else None},
                   "Return on Equity": {"10 Years": round(sum(roe_s[-10:]) / 10), "5 Years": round(sum(roe_s[-5:]) / 5),
                                        "3 Years": round(sum(roe_s[-3:]) / 3), "Last Year": round(roe_s[-1])}},
        "pros": ["Demo company: these numbers are made up."], "cons": [],
        "kind": kind,
    }
    return out


def candles(symbol, price=None, kind=None, n=800, vol=0.018):
    """About 3 years of made-up daily candles ending today at roughly `price`."""
    rng = random.Random("c" + symbol)
    drift = {"compounder": 0.22, "steady": 0.12, "cyclical": 0.05, "stretched": 0.45, "weak": -0.15,
             "leveraged": -0.05}.get(kind, 0.1) / 248
    closes, c = [], 100.0
    for _ in range(n):
        c *= math.exp(drift + rng.gauss(0, vol))
        closes.append(c)
    k = (price or 500) / closes[-1]
    day = 86400
    end = int(time.time()) // day * day
    out = []
    t = end
    stamps = []
    while len(stamps) < n:
        if time.gmtime(t).tm_wday < 5:
            stamps.append(t)
        t -= day
    stamps.reverse()
    for ts, cl in zip(stamps, closes):
        cl *= k
        out.append({"t": ts, "o": round(cl * 0.998, 2), "h": round(cl * 1.01, 2), "l": round(cl * 0.99, 2),
                    "c": round(cl, 2), "v": rng.randint(20000, 400000)})
    return out


def index_candles():
    return candles("NIFTYDEMO", 26000, "steady", vol=0.008)
