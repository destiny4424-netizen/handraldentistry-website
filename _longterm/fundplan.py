"""Turns a person's needs (SIP or lump sum, amount, how long, how much risk, tax saving) into a fund plan.

  Equity share   by horizon and risk (the rest goes to debt, which steadies the ride and is there when needed):
                     low  medium  high
                 1–3 yrs   20    35     50
                 3–5 yrs   40    60     75
                 5+ yrs    60    75     90
  Equity split   low:    Large Cap 50, Flexi Cap 30, Large & Mid Cap 20
                 medium: Large Cap 30, Flexi Cap 30, Mid Cap 25, Small Cap 15
                 high:   Flexi Cap 25, Mid Cap 30, Small Cap 30, Large Cap 15
                 Tax saving swaps Flexi Cap for ELSS (80C, 3-year lock-in). "Index for large caps" uses the best
                 Nifty 50 index fund instead of an active large-cap fund.
  Debt           1–3 yrs: Short Duration + Corporate Bond; 3–5: Corporate Bond + Banking and PSU;
                 5+: Corporate Bond + Gilt.
  Fund chosen    the best-scoring fund of the category with at least 3 years of history and not lagging; the next
                 two are shown as alternatives.
  How many       small amounts go into fewer funds (each SIP at least ₹500, each lump sum at least ₹5,000).
"""

EQUITY = {"1-3": {"low": 20, "medium": 35, "high": 50}, "3-5": {"low": 40, "medium": 60, "high": 75},
          "5+": {"low": 60, "medium": 75, "high": 90}}
SPLIT = {"low": [("Large Cap Fund", 50), ("Flexi Cap Fund", 30), ("Large & Mid Cap Fund", 20)],
         "medium": [("Large Cap Fund", 30), ("Flexi Cap Fund", 30), ("Mid Cap Fund", 25), ("Small Cap Fund", 15)],
         "high": [("Flexi Cap Fund", 25), ("Mid Cap Fund", 30), ("Small Cap Fund", 30), ("Large Cap Fund", 15)]}
DEBT = {"1-3": [("Short Duration Fund", 50), ("Corporate Bond Fund", 50)],
        "3-5": [("Corporate Bond Fund", 50), ("Banking and PSU Fund", 50)],
        "5+": [("Corporate Bond Fund", 60), ("Gilt Fund", 40)]}
HORIZONS = {"1-3": "1–3 years", "3-5": "3–5 years", "5+": "5+ years"}
RISKS = {"low": "Low", "medium": "Medium", "high": "High"}
MIN = {"sip": 500, "lump": 5000}
WHY = {"Large Cap Fund": "India's 100 biggest companies: the steady core.",
       "Flexi Cap Fund": "The manager can move between large, mid and small companies.",
       "ELSS": "Flexi-cap style, saves tax under 80C (old regime); each instalment is locked for 3 years.",
       "Large & Mid Cap Fund": "At least 35% each in large and mid companies.",
       "Mid Cap Fund": "Companies ranked 101–250: faster growth, bigger falls.",
       "Small Cap Fund": "Companies ranked beyond 250: the most growth and the deepest falls; needs 7+ years.",
       "Index: Nifty 50": "Follows the NIFTY 50 at the lowest cost; most active large-cap funds fail to beat it.",
       "Short Duration Fund": "Bonds maturing in 1–3 years: little swing.",
       "Corporate Bond Fund": "Top-rated company bonds (80%+ AA+ or better).",
       "Banking and PSU Fund": "Bonds of banks, PSUs and public financial institutions.",
       "Gilt Fund": "Government bonds: no default risk, but prices swing with interest rates."}


def inr(v):
    """₹ in Indian grouping: ₹12,34,567."""
    n = str(int(round(v)))
    head, tail = n[:-3], n[-3:]
    while len(head) > 2:
        tail, head = head[-2:] + "," + tail, head[:-2]
    return "₹" + (head + "," + tail if head else tail)


def clean(prefs):
    try:
        amount = float(prefs.get("amount") or 0)
    except (TypeError, ValueError):
        amount = 0
    mode = prefs.get("mode") if prefs.get("mode") in ("sip", "lump") else "sip"
    amount = max(MIN[mode], min(amount, 1e10))
    return {"mode": mode, "amount": amount, "horizon": prefs.get("horizon") if prefs.get("horizon") in HORIZONS else "5+",
            "risk": prefs.get("risk") if prefs.get("risk") in RISKS else "medium", "tax": bool(prefs.get("tax")),
            "index": bool(prefs.get("index"))}


def slots(p):
    """[(group, weight %, "Equity"/"Debt")] before trimming for small amounts."""
    eq = EQUITY[p["horizon"]][p["risk"]]
    out = []
    for cat, w in SPLIT[p["risk"]]:
        if p["tax"] and cat == "Flexi Cap Fund":
            cat = "ELSS"
        if p["index"] and cat == "Large Cap Fund":
            cat = "Index: Nifty 50"
        out.append((cat, eq * w / 100, "Equity"))
    if p["tax"] and not any(c == "ELSS" for c, _, _ in out):
        out[0] = ("ELSS", out[0][1], "Equity")
    for cat, w in DEBT[p["horizon"]]:
        out.append((cat, (100 - eq) * w / 100, "Debt"))
    return [s for s in out if s[1] > 0]


def trim(sl, amount, minimum):
    """Fewer funds for small amounts: drop the smallest slot into the largest of its kind until each meets the minimum."""
    sl = sorted(sl, key=lambda s: -s[1])
    while len(sl) > 1 and amount * sl[-1][1] / 100 < minimum:
        cat, w, kind = sl.pop()
        same = [i for i, s in enumerate(sl) if s[2] == kind] or [0]
        i = same[0]
        sl[i] = (sl[i][0], sl[i][1] + w, sl[i][2])
    return sl


def choose(funds, group):
    """Best funds of a group: (pick, alternatives)."""
    cands = [f for f in funds if f.get("g") == group and f["s"]["score"] is not None]
    cands.sort(key=lambda f: (f["s"]["lagging"], -f["s"]["score"]))
    return (cands[0] if cands else None), cands[1:3]


def build(funds, prefs):
    """funds: scored fund dicts ({"info", "m", "s", "g"}). -> the plan."""
    p = clean(prefs)
    sl = trim(slots(p), p["amount"], MIN[p["mode"]])
    picks = []
    for cat, w, kind in sl:
        f, alts = choose(funds, cat)
        if not f and cat == "Index: Nifty 50":
            cat = "Large Cap Fund"
            f, alts = choose(funds, cat)
        amt = round(p["amount"] * w / 100 / 100) * 100
        picks.append({"group": cat, "kind": kind, "weight": round(w, 1), "amount": amt, "why": WHY.get(cat, ""),
                      "fund": brief(f) if f else None, "alternatives": [brief(a) for a in alts]})
    if picks:                                          # rounding to ₹100: the largest slot takes the difference
        picks[0]["amount"] += round(p["amount"]) - sum(x["amount"] for x in picks)
    eq = round(sum(x["weight"] for x in picks if x["kind"] == "Equity"))
    lump, sip = p["mode"] == "lump", p["mode"] == "sip"
    how = []
    if sip:
        how.append(f"Start a monthly SIP of the amounts below ({inr(p['amount'])} a month in all), Direct plan, Growth option.")
        how.append("Keep the SIPs going through market falls: that is when they buy the most units.")
        how.append("When NIFTY is 10% or more below its high, add a one-off top-up to the equity funds (the app alerts you).")
        how.append("Raise the SIP by about 10% each year as your income grows.")
    else:
        months = {"1-3": 3, "3-5": 6, "5+": 12}[p["horizon"]]
        how.append(f"Put the debt part in at once. For the equity part ({inr(p['amount'] * eq / 100)}), park it in a liquid fund "
                   f"of the same fund house and move it in over {months} months with a monthly STP (systematic transfer).")
        how.append("If NIFTY falls 10% or more below its high meanwhile, move a bigger part in at once (the app alerts you).")
    how.append(f"Rebalance once a year: if equity drifts more than 10 points from {eq}%, move money back to the plan's mix.")
    how.append("Switch a fund only if it lags its category for a whole year (the app alerts you), not after one bad quarter.")
    if p["horizon"] != "1-3":
        how.append("In the last year before you need the money, move it step by step into the debt funds.")
    if p["tax"]:
        how.append("ELSS instalments are locked for 3 years each; up to ₹1.5 lakh a year counts for 80C in the old tax regime.")
    tax = ("Tax (check current rules): equity funds held over a year pay 12.5% on gains above ₹1.25 lakh a year, "
           "within a year 20%. Debt fund gains are added to your income and taxed at your slab.")
    return {"prefs": p, "picks": picks, "equity_pct": eq, "debt_pct": 100 - eq, "how": how, "tax": tax,
            "horizon_label": HORIZONS[p["horizon"]], "risk_label": RISKS[p["risk"]],
            "unit": "a month" if sip else "once"}


def brief(f):
    m, s, i = f["m"], f["s"], f["info"]
    return {"code": i["code"], "name": i["name"], "house": i.get("house"), "category": i.get("category"), "group": f.get("g"),
            "score": s["score"], "verdict": s["verdict"], "tone": s["tone"], "cagr_3y": m["cagr_3y"], "cagr_5y": m["cagr_5y"],
            "max_dd": m["max_dd"], "consistency": s["consistency"], "nav": m["nav"]}
