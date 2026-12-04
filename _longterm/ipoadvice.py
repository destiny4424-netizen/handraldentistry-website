"""Should I apply for this IPO, and what to do once it lists: rules, no predictions.

Two questions, judged separately, then combined:

  Listing demand (will it list higher?)  QIB subscription first (institutions do their own homework and bid on the
      last day), then the total, then the grey-market premium (GMP) if you entered one. These say most about the
      first day; they say little about the years after.
        strong    QIB 20x+ and total 20x+, or GMP 25%+ (with QIB 5x+ if known)
        good      QIB 5x+ and total 5x+, or GMP 10%+ (with QIB 3x+ if known)
        weak      total under 2x, QIB under 1.5x, or GMP under 3%
        moderate  in between
  Business quality (worth holding?)  sales growth, profit growth, ROE, debt, price vs listed peers (P/E), and how much
      of the issue is promoters/investors selling (OFS) rather than new money for the company.
        strong 70%+ of the points available, fair 45%+, weak below.

  Verdict
    demand strong/good + quality strong   Apply — hold for the long term
    demand strong/good + quality fair     Apply — sell half on listing, hold the rest short term
    demand strong/good + quality weak/?   Apply for listing gains only — sell on listing day
    demand moderate   + quality strong    Apply — long term (expect a quiet listing)
    demand moderate   + quality fair/weak Skip
    demand weak                           Avoid (if the business is strong: watch it after listing, it may get cheaper)
    no subscription numbers yet           Wait for the last day (QIB bids come in then), with a first view
  SME IPOs (NSE Emerge / BSE SME): big lots, thin trading — listing gains only, and only on strong demand.

After listing (for an allotment, or any recent IPO):
    exit       closes below the listing-day low, or 10%+ below the issue price (unless the business is strong)
    book       up 50%+ on a weak business
    long term  strong business above its 50-day average: hold, stop at the listing-day low, later the 200-day average
    otherwise  hold short term with a stop at the listing-day low
"""

FIELDS = {  # user / RHP inputs: (label, unit)
    "gmp": ("Grey market premium", "₹"), "pe": ("P/E at the upper price band", "x"), "peer_pe": ("Listed peers' P/E", "x"),
    "rev_growth": ("Sales growth, 3 years a year", "%"), "profit_growth": ("Profit growth, 3 years a year", "%"),
    "roe": ("Return on equity (latest year)", "%"), "de": ("Debt / equity", "x"), "ofs_pct": ("Share of the issue that is OFS", "%"),
}


def num(v):
    try:
        if v is None or v == "":
            return None
        return float(str(v).replace(",", "").replace("%", "").replace("x", "").strip())
    except ValueError:
        return None


def _band(v, steps):
    """Points for v from [(threshold, points)] ascending."""
    pts = 0
    for t, p in steps:
        if v >= t:
            pts = p
    return pts


def demand(subs, gmp_pct):
    """(level or None, points 0..1 or None, reasons)."""
    subs = subs or {}
    qib, tot, nii, ret = (num(subs.get(k)) for k in ("qib", "total", "nii", "retail"))
    why = []
    if qib is not None:
        why.append(f"QIB {qib:g}x")
    if tot is not None:
        why.append(f"total {tot:g}x")
    if nii is not None:
        why.append(f"NII {nii:g}x")
    if ret is not None:
        why.append(f"retail {ret:g}x")
    if gmp_pct is not None:
        why.append(f"GMP {gmp_pct:+.0f}%")
    if qib is None and tot is None and gmp_pct is None:
        return None, None, why
    pts, avail = 0.0, 0.0
    if qib is not None:
        pts += _band(qib, [(1, 4), (3, 10), (10, 18), (30, 23), (75, 25)])
        avail += 25
    if tot is not None:
        pts += _band(tot, [(1, 3), (5, 6), (20, 9), (50, 10)])
        avail += 10
    if gmp_pct is not None:
        pts += 0 if gmp_pct <= 0 else _band(gmp_pct, [(0.01, 3), (5, 8), (15, 13), (30, 15)])
        avail += 15
    frac = pts / avail
    known_q = qib if qib is not None else None
    if (tot is not None and tot < 2) or (qib is not None and qib < 1.5) or (gmp_pct is not None and gmp_pct < 3 and qib is None):
        level = "weak"
    elif (qib is not None and tot is not None and qib >= 20 and tot >= 20) or \
            (gmp_pct is not None and gmp_pct >= 25 and (known_q is None or known_q >= 5)):
        level = "strong"
    elif (qib is not None and tot is not None and qib >= 5 and tot >= 5) or \
            (gmp_pct is not None and gmp_pct >= 10 and (known_q is None or known_q >= 3)):
        level = "good"
    else:
        level = "moderate"
    return level, round(frac, 2), why


def quality(x):
    """(level or None, fraction, checks [(name, ok/None, text)])."""
    checks, pts, avail = [], 0.0, 0.0

    def add(name, v, rule, ok, max_pts, text):
        nonlocal pts, avail
        if v is None:
            checks.append({"name": name, "ok": None, "text": "not entered", "rule": rule})
            return
        avail += max_pts
        pts += max_pts if ok == 1 else max_pts / 2 if ok == 0.5 else 0
        checks.append({"name": name, "ok": ok, "text": text, "rule": rule})
    rg, pg, roe, de = (num(x.get(k)) for k in ("rev_growth", "profit_growth", "roe", "de"))
    pe, peer, ofs = num(x.get("pe")), num(x.get("peer_pe")), num(x.get("ofs_pct"))
    add("Sales growth", rg, "15%+ a year good, 8%+ fair", 1 if rg is not None and rg >= 15 else 0.5 if rg is not None and rg >= 8 else 0,
        5, f"{rg:g}% a year" if rg is not None else "")
    add("Profit growth", pg, "20%+ a year good, 10%+ fair", 1 if pg is not None and pg >= 20 else 0.5 if pg is not None and pg >= 10 else 0,
        5, f"{pg:g}% a year" if pg is not None else "")
    add("Return on equity", roe, "15%+ good, 10%+ fair", 1 if roe is not None and roe >= 15 else 0.5 if roe is not None and roe >= 10 else 0,
        6, f"{roe:g}%" if roe is not None else "")
    add("Debt", de, "debt/equity 0.5 or less good, up to 1 fair", 1 if de is not None and de <= 0.5 else 0.5 if de is not None and de <= 1 else 0,
        4, f"{de:g}x equity" if de is not None else "")
    if pe is not None and pe <= 0:
        add("Price vs peers", pe, "P/E at or below peers good, up to 1.3x fair", 0, 10, "loss-making: no P/E")
    elif pe is not None and peer:
        r = pe / peer
        add("Price vs peers", r, "P/E at or below peers good, up to 1.3x fair", 1 if r <= 1 else 0.5 if r <= 1.3 else 0, 10,
            f"P/E {pe:g} vs peers {peer:g} ({'cheaper' if r < 1 else 'dearer'} by {abs(r - 1) * 100:.0f}%)")
    elif pe is not None:
        add("Price", pe, "P/E under 30 fair, under 20 good (no peers entered)", 1 if pe < 20 else 0.5 if pe < 30 else 0, 6,
            f"P/E {pe:g}")
    else:
        add("Price vs peers", None, "P/E at or below peers good, up to 1.3x fair", None, 10, "")
    add("New money vs selling", ofs, "under half the issue sold by existing holders (OFS) good, under 75% fair",
        1 if ofs is not None and ofs <= 50 else 0.5 if ofs is not None and ofs <= 75 else 0, 5,
        f"{ofs:g}% is promoters/investors selling" if ofs is not None else "")
    if avail < 10:
        return None, None, checks
    frac = pts / avail
    return ("strong" if frac >= 0.7 else "fair" if frac >= 0.45 else "weak"), round(frac, 2), checks


def allotment(subs, sme=False):
    r = num((subs or {}).get("retail"))
    if r is None:
        return None
    if r <= 1:
        return "Retail part not full: every valid application should get shares."
    n = max(2, round(r)) if not sme else max(2, round(r))
    return (f"Retail is {r:g}x subscribed: about a 1 in {n} chance per application. Apply for 1 lot at the cut-off price "
            f"(more lots don't raise the odds; separate applications from family members' own PANs do).")


VERDICTS = {
    "apply_long": ("Apply — hold for the long term", "good"),
    "apply_split": ("Apply — sell half on listing, hold the rest", "good"),
    "apply_listing": ("Apply for listing gains only", "ok"),
    "apply_quiet": ("Apply — long term (quiet listing likely)", "ok"),
    "skip": ("Skip", "muted"),
    "avoid": ("Avoid", "bad"),
    "wait": ("Wait for the last day's numbers", "warn"),
}


def judge(ipo, inputs=None):
    """ipo: {"price_hi", "sme", "status", "subs": {...}} ; inputs: the FIELDS (strings or numbers). -> the advice."""
    x = dict(inputs or {})
    hi = num(ipo.get("price_hi"))
    gmp = num(x.get("gmp"))
    gmp_pct = gmp / hi * 100 if gmp is not None and hi else None
    subs = ipo.get("subs") or {}
    d_level, d_frac, d_why = demand(subs, gmp_pct)
    q_level, q_frac, checks = quality(x)
    has_subs = num(subs.get("qib")) is not None or num(subs.get("total")) is not None
    status = ipo.get("status")
    sme = bool(ipo.get("sme"))
    plan = []
    if d_level is None or (not has_subs and status in ("upcoming", "open")):
        key = "wait"
        first = ("A first view from what's known: " +
                 ({"strong": "strong grey-market interest", "good": "decent grey-market interest", "weak": "little grey-market interest",
                   "moderate": "some grey-market interest"}.get(d_level, "no demand numbers yet")) +
                 ({"strong": ", and a strong business", "fair": ", and a fair business", "weak": ", but a weak business"}.get(q_level, "")) + ".")
        plan.append("Decide on the last day after about 3 pm, once the QIB (institutions) numbers are in: apply if QIB is "
                    "5x or more and the total 5x or more.")
        plan.append(first)
    elif d_level == "weak":
        key = "avoid"
        plan.append("Little demand: weak IPOs often list flat or below the issue price.")
        if q_level == "strong":
            plan.append("The business looks strong: watch it after listing; it may be cheaper to buy then.")
    elif d_level in ("strong", "good"):
        key = {"strong": "apply_long", "fair": "apply_split"}.get(q_level, "apply_listing")
    else:
        key = "apply_quiet" if q_level == "strong" else "skip"
    if sme and key in ("apply_long", "apply_split", "apply_quiet"):
        key = "apply_listing" if d_level == "strong" else "skip"
    elif sme and key == "apply_listing" and d_level != "strong":
        key = "skip"
    title, tone = VERDICTS[key]
    after = {
        "apply_long": ["On listing day, hold. Exit only if it closes below the listing-day low in its first weeks.",
                       "Then treat it like any long-term stock: once its results are on Screener it gets the full scorecard; "
                       "exit if the business weakens or it closes well below its 200-day average."],
        "apply_split": ["On listing day, sell half at or soon after the open to lock in the gain.",
                        "Hold the rest for weeks to months with a stop at the listing-day low; sell it if the stock closes below."],
        "apply_listing": ["Sell on listing day: at the open if it opens near or above the grey-market price, or set a stop "
                          "a few % under the opening price and let it run for the day.",
                          "If it opens below the issue price, sell anyway: the business isn't a reason to wait."],
        "apply_quiet": ["Expect a quiet listing. Hold for the long term if it holds above the issue price; exit if it closes "
                        "10%+ below the issue price in the first weeks."],
    }.get(key, [])
    if sme:
        plan.append("SME IPO: lots cost ₹1–2 lakh or more, trading is thin and exits can be hard. Only for strong demand and "
                    "listing gains.")
    allot = allotment(subs, sme) if key.startswith("apply") else None
    return {"verdict": title, "tone": tone, "key": key, "demand": d_level, "demand_why": d_why, "quality": q_level,
            "quality_pct": None if q_frac is None else round(q_frac * 100), "checks": checks, "gmp_pct": None if gmp_pct is None else round(gmp_pct, 1),
            "plan": plan, "after_listing": after, "allotment": allot}


def after_listing(issue_price, candles, quality_level=None, score=None):
    """Advice for a listed IPO: candles from the listing day on. -> {...} or None."""
    c = [x for x in candles or [] if x.get("c")]
    if not c or not issue_price:
        return None
    first = c[0]
    lst_open = float(first.get("o") or first["c"])
    lst_low = float(first.get("l") or first["c"])
    last = float(c[-1]["c"])
    closes = [float(x["c"]) for x in c]
    dma50 = sum(closes[-50:]) / 50 if len(closes) >= 50 else None
    strong = quality_level == "strong" or (score is not None and score >= 60)
    weak = quality_level == "weak" or (score is not None and score < 45)
    gain = (last / issue_price - 1) * 100
    listing_gain = (lst_open / issue_price - 1) * 100
    below_low = last < lst_low and len(c) > 1
    if below_low and not strong:
        advice, tone = f"Exit: closed below the listing-day low (₹{lst_low:,.2f}), the level buyers defended on day one.", "bad"
    elif gain <= -10 and not strong:
        advice, tone = f"Exit: {abs(gain):.0f}% below the issue price.", "bad"
    elif gain >= 50 and weak:
        advice, tone = f"Book the profit: up {gain:.0f}% on a business that doesn't score well.", "warn"
    elif strong and (dma50 is None or last >= dma50):
        advice, tone = (f"Hold for the long term. Stop: a close below the listing-day low (₹{lst_low:,.2f}); after a few "
                        f"months, the 200-day average."), "good"
    elif strong:
        advice, tone = "Hold, but it's below its 50-day average: watch the listing-day low closely.", "warn"
    else:
        advice, tone = f"Short-term hold with a stop at the listing-day low (₹{lst_low:,.2f}); sell if it closes below.", "ok"
    return {"issue_price": issue_price, "listing_open": round(lst_open, 2), "listing_low": round(lst_low, 2),
            "listing_gain": round(listing_gain, 1), "last": round(last, 2), "gain": round(gain, 1), "days": len(c),
            "high": round(max(float(x.get("h") or x["c"]) for x in c), 2), "below_listing_low": below_low,
            "dma50": None if dma50 is None else round(dma50, 2), "advice": advice, "tone": tone}
