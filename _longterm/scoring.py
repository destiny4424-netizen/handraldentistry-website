"""The long-term scorecard: 100 points across five groups, red flags, a verdict and ready-made screens.

  Quality 30    does the business earn well on the money in it, and is the profit real (turns into cash)?
  Growth 25     has it grown sales and profit, steadily, and is it still growing?
  Strength 20   little debt, interest easily covered, promoters committed (not selling or pledging)
  Value 10      is the price sensible for the growth (PEG, P/E)?
  Trend 15      is the market agreeing (above a rising 200-day average, near highs, beating NIFTY), and not stretched?

Each criterion earns full, part or no points. With missing data the criterion is left out and the score is
scaled to what could be checked ("checked 85% of the scorecard"). Banks and NBFCs skip the debt and cash-flow
tests (their business is debt) and use return on assets instead.

Red flags are dealbreakers a score can hide (e.g. heavy pledging); any serious one caps the verdict.
"""

GROUPS = [("quality", "Quality", 30), ("growth", "Growth", 25), ("strength", "Strength", 20),
          ("value", "Value", 10), ("trend", "Trend", 15)]


def _fmt(v, unit="", nd=1):
    if v is None:
        return "no data"
    if isinstance(v, bool):
        return "yes" if v else "no"
    if unit == "x":
        return f"{v:.{nd}f}x"
    return f"{v:,.{nd}f}{unit}"


def _band(v, full, part, higher=True):
    """1.0 at or past full, 0.5 at or past part, else 0 (higher or lower is better)."""
    if v is None:
        return None
    if higher:
        return 1.0 if v >= full else 0.5 if v >= part else 0.0
    return 1.0 if v <= full else 0.5 if v <= part else 0.0


def criteria(m, t):
    """m: fundamentals.metrics(), t: technicals.analyse() or None. -> list of criterion dicts."""
    t = t or {}
    fin = m.get("financial")
    out = []

    def add(group, cid, name, pts, frac, value, rule, why):
        out.append({"group": group, "id": cid, "name": name, "max": pts, "value": value, "rule": rule, "why": why,
                    "points": None if frac is None else round(pts * frac, 1),
                    "status": None if frac is None else ("pass" if frac >= 1 else "part" if frac > 0 else "fail")})

    # Quality
    if fin:
        add("quality", "roe", "Return on equity", 8, _band(m.get("roe"), 16, 12), _fmt(m.get("roe"), "%"),
            "≥ 16% full, ≥ 12% part", "For a bank or NBFC, ROE is the return on shareholders' money; above 15% "
            "lets it grow without raising new capital.")
        add("quality", "roa", "Return on assets", 6, _band(m.get("roa"), 1.5, 1.0), _fmt(m.get("roa"), "%", 2),
            "≥ 1.5% full, ≥ 1% part", "Lenders run on thin margins: ROA above 1.5% marks a high-quality lender.")
    else:
        add("quality", "roce", "Return on capital employed (ROCE)", 8, _band(m.get("roce"), 20, 15),
            _fmt(m.get("roce"), "%"), "≥ 20% full, ≥ 15% part",
            "How much profit each ₹100 of capital (equity + debt) earns. Compounders keep this above 15–20% for years.")
        add("quality", "cash", "Profit turns into cash", 6, _band(m.get("cfo_to_profit"), 0.9, 0.7),
            _fmt(m.get("cfo_to_profit"), "x", 2), "cash from operations ≥ 0.9x profit over 5 years (≥ 0.7x part)",
            "Profit on paper but no cash is the most common sign of aggressive accounting or customers not paying.")
    add("quality", "roe5", "5-year average ROE", 6, _band(m.get("roe_5"), 18, 14), _fmt(m.get("roe_5"), "%"),
        "≥ 18% full, ≥ 14% part", "One good year proves little; five years of high ROE suggests a real moat.")
    if not fin:
        add("quality", "margin", "Margins holding up", 4,
            None if m.get("opm_change") is None else (1.0 if m["opm_change"] >= 0 else 0.5 if m["opm_change"] >= -2 else 0.0),
            None if m.get("opm_change") is None else f"{m['opm']:.0f}% now, {m['opm_change']:+.1f} pts vs earlier 3 yrs"
            if m.get("opm") is not None else _fmt(m.get("opm_change"), " pts"),
            "last 3 years' operating margin ≥ the 3 before",
            "Steady or rising margins mean pricing power: the company can pass on costs.")
    add("quality", "noloss", "No loss years", 3,
        None if not m.get("years") else (1.0 if m.get("loss_years") == 0 else 0.0),
        "none" if m.get("loss_years") == 0 and m.get("years") else f"{m.get('loss_years')} in 10 yrs",
        "no annual loss in 10 years", "Compounding needs an unbroken run of profits.")
    fs = m.get("fscore")
    add("quality", "fscore", "Piotroski F-score", 3,
        None if not m.get("fscore_of") else _band(fs / m["fscore_of"] * 9, 7, 5),
        f"{fs} / {m.get('fscore_of')}" if m.get("fscore_of") else "no data", "≥ 7 of 9 full, ≥ 5 part",
        "Nine yes/no tests of improving profitability, leverage and efficiency (Piotroski, 2000).")

    # Growth
    add("growth", "sales5", "Sales growth, 5 years", 7, _band(m.get("sales_cagr_5"), 15, 10),
        _fmt(m.get("sales_cagr_5"), "% a year"), "≥ 15% a year full, ≥ 10% part",
        "Revenue growth is the engine; profit can't outgrow sales for long.")
    add("growth", "profit5", "Profit growth, 5 years", 8, _band(m.get("profit_cagr_5"), 18, 12),
        _fmt(m.get("profit_cagr_5"), "% a year"), "≥ 18% a year full, ≥ 12% part",
        "Over the long run a share price follows its earnings: profit growth of 15%+ doubles earnings in 5 years.")
    up, seen = m.get("profit_up_years"), m.get("profit_years_seen")
    add("growth", "steady", "Steady growth", 5, None if not seen else _band(up / seen, 0.7, 0.5),
        f"profit up in {up} of {seen} years" if seen else "no data", "profit up in ≥ 70% of years (≥ 50% part)",
        "Consistent growers are easier to hold through bad markets and less likely to disappoint.")
    ttm, qy = m.get("profit_ttm_growth"), m.get("quarter_profit_yoy")
    recent = None
    if ttm is not None or qy is not None:
        recent = 1.0 if (ttm is None or ttm >= 10) and (qy is None or qy >= 0) else \
            0.5 if (ttm is None or ttm >= 0) else 0.0
    add("growth", "recent", "Still growing now", 5, recent,
        f"last 12 months {_fmt(ttm, '%')}, latest quarter {_fmt(qy, '%')} vs a year ago",
        "last 12 months' profit ≥ +10% and latest quarter not down",
        "Checks the story hasn't broken recently: the past record only matters if it is continuing.")

    # Strength
    if not fin:
        add("strength", "debt", "Low debt", 7, _band(m.get("debt_equity"), 0.1, 0.5, higher=False),
            _fmt(m.get("debt_equity"), "x", 2), "debt / equity ≤ 0.1 full, ≤ 0.5 part",
            "Low-debt companies survive downturns and can grow without diluting shareholders.")
        add("strength", "cover", "Interest covered", 4, _band(m.get("interest_cover"), 8, 4),
            "debt free" if m.get("interest_cover") == 999.0 else _fmt(m.get("interest_cover"), "x"),
            "profit before interest ≥ 8x interest (≥ 4x part)", "Thin cover means one bad year can make the debt a problem.")
    p, pc = m.get("promoter"), m.get("promoter_change_3y")
    if p:
        frac = (1.0 if p >= 50 else 0.5 if p >= 35 else 0.0)
        if pc is not None and pc < -5:
            frac = max(0.0, frac - 0.5)
        add("strength", "promoter", "Promoters own a big stake", 5, frac,
            f"{p:.1f}%" + (f" ({pc:+.1f} pts in 3 yrs)" if pc is not None else ""),
            "≥ 50% full, ≥ 35% part; less if they sold more than 5 pts in 3 years",
            "Owners with a lot at stake think long term; steady selling by promoters is a warning.")
    else:
        add("strength", "promoter", "Promoters own a big stake", 5, None, "no promoter (professionally run)",
            "not scored", "Widely held companies (no promoter) are judged on the other tests.")
    pl = m.get("pledge")
    add("strength", "pledge", "No pledged shares", 2, None if pl is None else _band(pl, 0, 5, higher=False),
        _fmt(pl, "%"), "0% full, ≤ 5% part", "Pledged shares can be sold by lenders in a fall, crashing the price.")
    ic = m.get("institutions_change_1y")
    add("strength", "inst", "Institutions not selling", 2, None if ic is None else (1.0 if ic >= 0 else 0.5 if ic >= -2 else 0.0),
        f"FII + DII {_fmt(m.get('institutions'), '%')} ({ic:+.1f} pts in a year)" if ic is not None else "no data",
        "FII + DII holding steady or rising over the last year", "Big funds research deeply; their buying is a quiet vote of confidence.")

    # Value
    add("value", "peg", "Price fair for the growth (PEG)", 6,
        None if m.get("pe") is None else (0.0 if m.get("peg") is None else _band(m["peg"], 1.0, 1.8, higher=False)),
        _fmt(m.get("peg"), "", 2) if m.get("peg") is not None else ("no growth" if m.get("pe") else "no data"),
        "P/E ÷ 5-year profit growth ≤ 1.0 full, ≤ 1.8 part",
        "A great company bought too dear can still be a poor investment. PEG compares the price paid with growth.")
    pe = m.get("pe")
    add("value", "pe", "P/E not extreme", 4, None if pe is None else (0.0 if pe <= 0 else _band(pe, 30, 55, higher=False)),
        _fmt(pe, "", 1), "P/E ≤ 30 full, ≤ 55 part",
        "Very high P/Es need years of perfect growth; any stumble and the multiple falls with the profit.")

    # Trend
    if t:
        up200 = None if t.get("above_200") is None else (1.0 if t["above_200"] and t.get("dma200_rising") else
                                                         0.5 if t["above_200"] or t.get("dma200_rising") else 0.0)
        add("trend", "dma200", "Above a rising 200-day average", 5, up200,
            f"{_fmt(t.get('from_200_pct'), '%')} from 200-DMA, which is {'rising' if t.get('dma200_rising') else 'falling'}"
            if t.get("dma200") else "under 200 sessions of data", "price above the 200-DMA and the 200-DMA rising",
            "The simplest test of a long-term uptrend. Stocks below a falling 200-DMA often keep falling.")
        add("trend", "golden", "50-day above 200-day", 3, None if t.get("golden") is None else (1.0 if t["golden"] else 0.0),
            _fmt(t.get("golden")), "50-DMA above 200-DMA", "Medium-term trend agrees with the long-term one.")
        add("trend", "high", "Near its 52-week high", 3, _band(t.get("from_high_pct"), -15, -25),
            _fmt(t.get("from_high_pct"), "% from high"), "within 15% of the 52-week high (25% part)",
            "Leaders make new highs; stocks far below their highs have something the market dislikes.")
        add("trend", "rs", "Beating NIFTY (1 year)", 2, None if t.get("rs_1y") is None else (1.0 if t["rs_1y"] > 0 else 0.0),
            f"{_fmt(t.get('ret_1y'), '%')} vs NIFTY {_fmt(t.get('index_ret_1y'), '%')}" if t.get("rs_1y") is not None
            else "no data", "1-year return above NIFTY's", "Relative strength: winners tend to keep winning for months.")
        stretched = t.get("from_200_pct")
        add("trend", "calm", "Not stretched", 2,
            None if stretched is None else (1.0 if stretched <= 25 and (t.get("rsi") or 0) < 75 else
                                            0.5 if stretched <= 40 else 0.0),
            f"{_fmt(stretched, '%')} above 200-DMA, RSI {_fmt(t.get('rsi'))}" if stretched is not None else "no data",
            "≤ 25% above the 200-DMA and daily RSI under 75",
            "Buying after a vertical run often means sitting through a long pause or pullback.")
    return out


def red_flags(m, t):
    """[(severity, text)]; severity 'serious' caps the verdict, 'warn' is shown."""
    t = t or {}
    f = []
    mc = m.get("market_cap")
    if mc is not None and mc < 500:
        f.append(("warn", f"Very small company (₹{mc:,.0f} Cr): thinly traded and easier to manipulate."))
    if (m.get("pledge") or 0) > 20:
        f.append(("serious", f"{m['pledge']:.0f}% of promoter shares are pledged."))
    if (m.get("promoter_change_3y") or 0) < -10:
        f.append(("serious", f"Promoters sold {-m['promoter_change_3y']:.1f} pts of their stake in 3 years."))
    if not m.get("financial"):
        if (m.get("debt_equity") or 0) > 1.5:
            f.append(("serious", f"Heavy debt: debt is {m['debt_equity']:.1f}x equity."))
        if m.get("cfo_to_profit") is not None and m["cfo_to_profit"] < 0.5:
            f.append(("serious", "Over 5 years less than half of the reported profit came in as cash."))
        if m.get("interest_cover") is not None and m["interest_cover"] < 2:
            f.append(("serious", f"Interest barely covered ({m['interest_cover']:.1f}x)."))
        d0, d3 = m.get("debtor_days"), m.get("debtor_days_3y_ago")
        if d0 and d3 and d3 > 10 and d0 > d3 * 1.5:
            f.append(("warn", f"Customers paying slower: debtor days {d3:.0f} → {d0:.0f} in 3 years."))
        dn, d3b = m.get("debt_now"), m.get("debt_3y_ago")
        if dn and d3b is not None and dn > max(d3b, 1) * 2 and (m.get("debt_equity") or 0) > 0.5:
            f.append(("warn", "Debt has more than doubled in 3 years."))
    if m.get("last_year_loss"):
        f.append(("serious", "Made a loss in the latest year."))
    if (m.get("loss_years") or 0) >= 3:
        f.append(("warn", f"Losses in {m['loss_years']} of the last 10 years."))
    if t.get("traded_value_cr") is not None and t["traded_value_cr"] < 0.5:
        f.append(("warn", f"Low liquidity: about ₹{t['traded_value_cr'] * 100:.0f} lakh traded a day."))
    if t.get("above_200") is False and t.get("dma200_rising") is False and (t.get("from_high_pct") or 0) < -40:
        f.append(("warn", f"Falling knife: {t['from_high_pct']:.0f}% below its high, under a falling 200-DMA."))
    if (m.get("pe") or 0) > 100:
        f.append(("warn", f"P/E of {m['pe']:.0f}: priced for perfection."))
    return f


def score(m, t):
    """The full scorecard."""
    cs = criteria(m, t)
    groups = []
    for gid, name, weight in GROUPS:
        g = [c for c in cs if c["group"] == gid]
        got = sum(c["points"] for c in g if c["points"] is not None)
        avail = sum(c["max"] for c in g if c["points"] is not None)
        total = sum(c["max"] for c in g)
        groups.append({"id": gid, "name": name, "weight": weight,
                       "score": round(got / avail * weight, 1) if avail else None,
                       "checked": round(avail / total, 2) if total else 0})
    got = sum(c["points"] for c in cs if c["points"] is not None)
    avail = sum(c["max"] for c in cs if c["points"] is not None)
    total = round(got / avail * 100) if avail else None
    flags = red_flags(m, t)
    fund = [g for g in groups if g["id"] != "trend" and g["score"] is not None]
    fund_pct = sum(g["score"] for g in fund) / sum(g["weight"] for g in fund) * 100 if fund else None
    trend = next(g for g in groups if g["id"] == "trend")
    trend_pct = trend["score"] / trend["weight"] * 100 if trend["score"] is not None else None
    serious = sum(1 for s, _ in flags if s == "serious")
    if total is None or avail < 40:
        verdict, tone = "Not enough data", "muted"
    elif serious >= 2 or total < 45:
        verdict, tone = "Avoid for now", "bad"
    elif total >= 70 and not serious and (trend_pct is None or trend_pct >= 50):
        verdict, tone = "Strong long-term candidate", "good"
    elif fund_pct is not None and fund_pct >= 68 and not serious:
        verdict, tone = "Good business — wait for a better entry", "ok"
    elif serious:
        verdict, tone = "Check the red flag first", "warn"
    else:
        verdict, tone = "Watchlist", "ok"
    return {"score": total, "checked": round(avail / 100, 2), "groups": groups, "criteria": cs,
            "flags": [{"level": s, "text": x} for s, x in flags], "verdict": verdict, "tone": tone,
            "fundamental_pct": round(fund_pct) if fund_pct is not None else None,
            "trend_pct": round(trend_pct) if trend_pct is not None else None}


def entry_note(m, t, verdict):
    """Plain-English advice on how to buy, from the trend and valuation."""
    t = t or {}
    if not t:
        return "No price history yet: check the chart before buying."
    z = t.get("zone")
    f200 = t.get("from_200_pct")
    if f200 is None:
        return "Listed recently (under 200 sessions): let it build a track record, or buy only a small first part."
    if f200 > 40 or (t.get("rsi") or 0) > 78:
        return (f"Stretched ({f200:.0f}% above its 200-day average). Wait for a pullback towards "
                f"₹{z[1]:,.0f} or buy only a small first part.") if z else "Stretched: wait for a pullback."
    if t.get("above_200") and t.get("dma200_rising"):
        return (f"Uptrend. Sensible to buy in 3–4 parts over a few months; dips towards ₹{z[0]:,.0f}–₹{z[1]:,.0f} "
                "(between the 50- and 200-day averages) are good places to add.") if z else "Uptrend: buy in parts."
    if t.get("above_200") is False:
        return (f"Below its 200-day average (₹{t['dma200']:,.0f}). Even good businesses can fall further: wait for the price "
                "to climb back above it, or buy only a small first part.")
    return "Trend is mixed: buy in small parts and add as the trend confirms."


# ── Ready-made screens ───────────────────────────────────────────────────────────────────────
SCREENS = [
    {"id": "all", "name": "All stocks", "desc": "Every stock, best score first."},
    {"id": "top", "name": "Top picks",
     "desc": "Score 70+, no serious red flag, in an uptrend: strong businesses the market already likes."},
    {"id": "coffee", "name": "Coffee Can",
     "desc": "Sales up ≥ 10% and ROCE ≥ 15% in every one of the last 10 years (7+ years of data), "
             "market cap ≥ ₹1,000 Cr. Saurabh Mukherjea's buy-and-forget test."},
    {"id": "garp", "name": "Quality at a fair price",
     "desc": "ROCE ≥ 18%, 5-year profit growth ≥ 15%, PEG ≤ 1.2, debt/equity ≤ 0.5."},
    {"id": "magic", "name": "Magic Formula",
     "desc": "Joel Greenblatt's ranking: high earnings yield plus high ROCE. Non-financials over ₹1,000 Cr; "
             "the top 50 by combined rank."},
    {"id": "debtfree", "name": "Debt-free growers",
     "desc": "Almost no debt (≤ 0.05x equity), sales growth ≥ 15% a year, ROCE ≥ 15%."},
    {"id": "dividend", "name": "Dividend compounders",
     "desc": "Dividend yield ≥ 1.5%, paid in all 5 years, profit growth ≥ 8%, payout under 80%."},
    {"id": "momentum", "name": "Quality in an uptrend",
     "desc": "ROCE ≥ 15%, above a rising 200-DMA, within 15% of the 52-week high and beating NIFTY."},
    {"id": "wait", "name": "Great business, wait for price",
     "desc": "Fundamentals in the top band but the price is stretched or below its 200-DMA: a watchlist."},
]


def in_screen(sid, r):
    m, t, s = r["m"], r.get("t") or {}, r["s"]
    roce = m.get("roe") if m.get("financial") else m.get("roce")
    if sid == "all":
        return True
    if sid == "top":
        return s["verdict"] == "Strong long-term candidate"
    if sid == "coffee":
        return bool(m.get("coffee_can")) and (m.get("market_cap") or 0) >= 1000
    if sid == "garp":
        return (roce or 0) >= 18 and (m.get("profit_cagr_5") or 0) >= 15 and m.get("peg") is not None \
            and m["peg"] <= 1.2 and (m.get("financial") or (m.get("debt_equity") or 0) <= 0.5)
    if sid == "debtfree":
        return not m.get("financial") and m.get("debt_equity") is not None and m["debt_equity"] <= 0.05 \
            and (m.get("sales_cagr_5") or 0) >= 15 and (m.get("roce") or 0) >= 15
    if sid == "dividend":
        return (m.get("div_yield") or 0) >= 1.5 and (m.get("dividend_years") or 0) >= 5 \
            and (m.get("profit_cagr_5") or 0) >= 8 and (m.get("payout") or 100) < 80
    if sid == "momentum":
        return (roce or 0) >= 15 and t.get("above_200") and t.get("dma200_rising") \
            and (t.get("from_high_pct") or -99) >= -15 and (t.get("rs_1y") or 0) > 0
    if sid == "wait":
        return s["verdict"] == "Good business — wait for a better entry"
    return False


def magic_formula(rows, n=50):
    """Greenblatt: rank by earnings yield and by ROCE, add the ranks, keep the best n."""
    pool = [r for r in rows if not r["m"].get("financial") and (r["m"].get("market_cap") or 0) >= 1000
            and (r["m"].get("earnings_yield") or 0) > 0 and (r["m"].get("roce") or 0) > 0]
    by_ey = {id(r): i for i, r in enumerate(sorted(pool, key=lambda r: -r["m"]["earnings_yield"]))}
    by_roce = {id(r): i for i, r in enumerate(sorted(pool, key=lambda r: -r["m"]["roce"]))}
    return sorted(pool, key=lambda r: by_ey[id(r)] + by_roce[id(r)])[:n]
