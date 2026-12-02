"""Turns a person's requirements (capital, how long, how much risk, sectors) into a plan: which stocks, how much
in each, how to buy (in parts) and when to exit.

  Who qualifies   score 55+, no serious red flag, most of the scorecard checked; no micro caps (aggressive plans
                  may take micro caps over ₹1,000 Cr).
  Ranking         the scorecard groups re-weighted for the horizon: short plans lean on trend and value, long
                  plans on quality and growth (a great business can be bought through a weak spell over 5 years).
  Size mix        by risk: low 70% large / 30% mid; medium 50 / 30 / 20 small; high 30 / 35 / 35.
  How many        5 stocks under ₹50,000, 8 under ₹2 lakh, 10 under ₹10 lakh, 12 under ₹50 lakh, else 15;
                  no sector over a quarter of the stocks (at least 2 allowed), and each stock must be affordable
                  (one share within its share of the money).
  Buying          in 2 / 3 / 4 monthly parts (by horizon). The first part now if the trend is up and not
                  stretched; otherwise wait for a buy signal (the app alerts).
  Exit            a trailing stop of 15 / 20 / 25% below the highest close since buying (by horizon), a close
                  well below the 200-day average, or the business weakening (score under 45 or a serious red flag).
"""
import math

HORIZONS = {"1-3": {"label": "1–3 years", "w": {"quality": .2, "growth": .25, "strength": .15, "value": .15, "trend": .25},
                    "parts": 2, "trail": 15},
            "3-5": {"label": "3–5 years", "w": {"quality": .25, "growth": .25, "strength": .2, "value": .15, "trend": .15},
                    "parts": 3, "trail": 20},
            "5+": {"label": "5+ years", "w": {"quality": .3, "growth": .3, "strength": .2, "value": .1, "trend": .1},
                   "parts": 4, "trail": 25}}
RISKS = {"low": {"label": "Low", "mix": {"large": .7, "mid": .3}},
         "medium": {"label": "Medium", "mix": {"large": .5, "mid": .3, "small": .2}},
         "high": {"label": "High", "mix": {"large": .3, "mid": .35, "small": .35}}}


def how_many(capital):
    for limit, n in ((50000, 5), (200000, 8), (1000000, 10), (5000000, 12)):
        if capital < limit:
            return n
    return 15


def clean(prefs):
    """Validated requirements."""
    try:
        capital = float(prefs.get("capital") or 0)
    except (TypeError, ValueError):
        capital = 0
    capital = max(5000.0, min(capital, 1e10))
    horizon = prefs.get("horizon") if prefs.get("horizon") in HORIZONS else "3-5"
    risk = prefs.get("risk") if prefs.get("risk") in RISKS else "medium"
    secs = [str(s)[:60] for s in (prefs.get("sectors") or []) if s][:30]
    avoid = [str(s)[:60] for s in (prefs.get("avoid") or []) if s][:30]
    return {"capital": capital, "horizon": horizon, "risk": risk, "sectors": secs, "avoid": avoid,
            "alerts_market": bool(prefs.get("alerts_market"))}


def plan_score(row, horizon):
    w = HORIZONS[horizon]["w"]
    total = 0.0
    for g in row["s"]["groups"]:
        pct = g["score"] / g["weight"] if g["score"] is not None else 0.5
        total += w[g["id"]] * pct
    return round(total * 100, 1)


def ready(row):
    """(buy now?, why) from the trend."""
    t = row.get("t") or {}
    if not t.get("dma200"):
        return False, "Not enough price history: buy a small first part only after a buy signal."
    if (t.get("from_200_pct") or 0) > 40 or (t.get("rsi") or 0) > 75:
        return False, f"Stretched ({t['from_200_pct']:.0f}% above its 200-day average): wait for a pullback or a support bounce."
    if t.get("above_200") and t.get("dma200_rising"):
        return True, "In an uptrend: buy the first part now."
    if t.get("above_200"):
        return True, "Above its 200-day average: buy the first part now, add as the trend firms."
    return False, "Below its 200-day average: wait for the uptrend alert before buying."


def strengths(row, n=3):
    cs = [c for c in row["s"]["criteria"] if c["status"] == "pass"]
    cs.sort(key=lambda c: -c["max"])
    return [f"{c['name']} ({c['value']})" for c in cs[:n]]


def build(rows, prefs, sector_of=lambda r: r.get("sector")):
    """rows: scored rows with "cap", "sector", "m", "t", "s". -> the plan."""
    p = clean(prefs)
    hz, rk = HORIZONS[p["horizon"]], RISKS[p["risk"]]
    n = how_many(p["capital"])
    pool = []
    for r in rows:
        s = r["s"]
        cap = r.get("cap")
        if s["score"] is None or s["score"] < 55 or s["checked"] < 0.6:
            continue
        if any(f["level"] == "serious" for f in s["flags"]) or not (r.get("t") or {}).get("price"):
            continue
        sec = sector_of(r)
        if (p["sectors"] and sec not in p["sectors"]) or sec in p["avoid"]:
            continue
        if cap == "micro" and not (p["risk"] == "high" and (r["m"].get("market_cap") or 0) >= 1000):
            continue
        pool.append((plan_score(r, p["horizon"]), r, "small" if cap == "micro" else cap, sec))
    pool.sort(key=lambda x: -x[0])
    per_sector = max(2, math.ceil(n * 0.25))
    mix = {c: w for c, w in rk["mix"].items()}
    want = {c: max(1, round(n * w)) for c, w in mix.items()}
    picks, used, sec_count = [], set(), {}

    def take(bucket, limit):
        got = 0
        for ps, r, cap, sec in pool:
            if got >= limit or len(picks) >= n:
                break
            if r["sym"] in used or (bucket and cap != bucket) or sec_count.get(sec, 0) >= per_sector:
                continue
            share = p["capital"] * mix.get(cap, min(mix.values())) / max(want.get(cap, 1), 1)
            if r["t"]["price"] > share:
                continue                                  # can't afford one share within its share of the money
            picks.append((ps, r, cap, sec))
            used.add(r["sym"])
            sec_count[sec] = sec_count.get(sec, 0) + 1
            got += 1
        return got
    for cap in mix:
        take(cap, want[cap])
    take(None, n - len(picks))                            # not enough in a size class: fill from the best left
    # Money: each size class's share, split evenly among its picks (classes with no picks hand theirs over).
    have = {}
    for _, _, cap, _ in picks:
        have[cap] = have.get(cap, 0) + 1
    total_w = sum(mix.get(c, 0) for c in have) or 1
    out, invested = [], 0.0
    for ps, r, cap, sec in picks:
        amount = p["capital"] * (mix.get(cap, 0) / total_w) / have[cap] if total_w else p["capital"] / len(picks)
        price = r["t"]["price"]
        shares = int(amount // price)
        part = max(1, math.ceil(shares / hz["parts"])) if shares else 0
        now, why_now = ready(r)
        invested += shares * price
        out.append({"sym": r["sym"], "name": r.get("name") or (r.get("d") or {}).get("name") or r["sym"], "sector": sec, "cap": cap, "score": r["s"]["score"],
                    "fit": ps, "price": price, "amount": round(amount), "shares": shares, "part_shares": part,
                    "parts": hz["parts"], "buy_now": now, "action": why_now, "why": strengths(r),
                    "exit": (f"Sell if it closes more than {hz['trail']}% below its highest close since you bought "
                             f"(trailing stop), closes well below its 200-day average, or the business weakens "
                             f"(score under 45 or a serious red flag). Review every quarter's results."),
                    "verdict": r["s"]["verdict"], "tone": r["s"]["tone"]})
    secs, caps = {}, {}
    for x in out:
        secs[x["sector"]] = secs.get(x["sector"], 0) + x["shares"] * x["price"]
        caps[x["cap"]] = caps.get(x["cap"], 0) + x["shares"] * x["price"]
    return {"prefs": p, "picks": out, "invested": round(invested), "cash": round(p["capital"] - invested),
            "target": n, "pool": len(pool), "horizon_label": hz["label"], "risk_label": rk["label"],
            "parts": hz["parts"], "trail": hz["trail"],
            "sector_mix": sorted(([k, round(v)] for k, v in secs.items()), key=lambda x: -x[1]),
            "cap_mix": sorted(([k, round(v)] for k, v in caps.items()), key=lambda x: -x[1])}
