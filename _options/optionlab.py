"""NIFTY Options Lab: the maths behind NIFTY weekly options, worked out from Dhan's option chain.

What it answers
  1. How is an option priced? Black-Scholes price and greeks for every strike, and the implied
     volatility (IV) the market is charging.
  2. How do sellers make money? Sellers sell IV. Over time IV is usually higher than the volatility
     NIFTY actually delivers (realised volatility, RV). The gap (IV − RV) is the sellers' edge; theta is
     how that edge is paid out to them each day.
  3. Where are the sellers positioned? The strikes with the most open interest (OI) written: the call
     wall above, the put wall below, max pain, and the range they are defending, with the probability
     NIFTY stays inside it.
  4. Where is the money going today? OI change × premium per strike, classified as writing, buying,
     short covering or long unwinding.
  5. How to trade the weekly expiry with a small stop? Plans whose stop sits just behind a sellers'
     wall (if it breaks, the sellers are wrong and must cover), priced with the option's greeks, plus
     defined-risk spreads where the most you can lose is known up front.

Everything here is pure Python (no packages) so it runs on the droplet and in the tests.
Probabilities are model probabilities (lognormal, no drift): a way of measuring, not a promise.
"""
import math
import random
from datetime import date, datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))
R = 0.065                       # risk-free rate (Indian T-bill); barely matters for a weekly option
YEAR = 365.0
STEP = 50                       # NIFTY strike gap (BANK NIFTY: 100; functions take step=)


# ── Black-Scholes ─────────────────────────────────────────────────────────────────────────────
def ncdf(x):
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def npdf(x):
    return math.exp(-x * x / 2) / math.sqrt(2 * math.pi)


def _d1d2(s, k, t, v, r=R):
    sq = v * math.sqrt(t)
    d1 = (math.log(s / k) + (r + v * v / 2) * t) / sq
    return d1, d1 - sq


def price(s, k, t, iv, kind, r=R):
    """Black-Scholes price. t in years, iv in % (e.g. 12.5)."""
    v = max(iv, 0.01) / 100
    if t <= 0:
        return max(0.0, s - k) if kind == "CE" else max(0.0, k - s)
    d1, d2 = _d1d2(s, k, t, v, r)
    if kind == "CE":
        return s * ncdf(d1) - k * math.exp(-r * t) * ncdf(d2)
    return k * math.exp(-r * t) * ncdf(-d2) - s * ncdf(-d1)


def greeks(s, k, t, iv, kind, r=R):
    """delta, gamma (per point), theta (₹ per calendar day), vega (₹ per 1% IV), and P(ITM at expiry)."""
    v = max(iv, 0.01) / 100
    t = max(t, 1e-6)
    d1, d2 = _d1d2(s, k, t, v, r)
    pdf, disc = npdf(d1), math.exp(-r * t)
    gamma = pdf / (s * v * math.sqrt(t))
    vega = s * pdf * math.sqrt(t) / 100
    common = -s * pdf * v / (2 * math.sqrt(t))
    if kind == "CE":
        delta, theta, itm = ncdf(d1), common - r * k * disc * ncdf(d2), ncdf(d2)
    else:
        delta, theta, itm = ncdf(d1) - 1, common + r * k * disc * ncdf(-d2), ncdf(-d2)
    return {"delta": delta, "gamma": gamma, "theta": theta / YEAR, "vega": vega, "p_itm": itm}


def implied_vol(px, s, k, t, kind, r=R):
    """IV in % that makes Black-Scholes match the market price (bisection; None if impossible)."""
    if not px or px <= 0 or t <= 0:
        return None
    intrinsic = max(0.0, s - k * math.exp(-r * t)) if kind == "CE" else max(0.0, k * math.exp(-r * t) - s)
    if px <= intrinsic + 1e-9:
        return None
    lo, hi = 0.5, 300.0
    for _ in range(80):
        mid = (lo + hi) / 2
        if price(s, k, t, mid, kind, r) > px:
            hi = mid
        else:
            lo = mid
    return round((lo + hi) / 2, 2)


# ── Probabilities (lognormal, no drift) ───────────────────────────────────────────────────────
def _z(s, x, t, iv):
    v = max(iv, 0.01) / 100
    return (math.log(x / s) + v * v * t / 2) / (v * math.sqrt(max(t, 1e-9)))


def prob_below(s, x, t, iv):
    """P(NIFTY at expiry < x)."""
    if t <= 0:
        return 1.0 if s < x else 0.0
    return ncdf(_z(s, x, t, iv))


def prob_between(s, lo, hi, t, iv):
    return max(0.0, prob_below(s, hi, t, iv) - prob_below(s, lo, t, iv))


def prob_touch(s, x, t, iv):
    """P(NIFTY trades at x at any time before expiry): about twice the chance of finishing beyond it."""
    beyond = 1 - prob_below(s, x, t, iv) if x > s else prob_below(s, x, t, iv)
    return min(1.0, 2 * beyond)


def expected_value(payoff, s, t, iv, n=600, r=R):
    """Today's value of payoff(NIFTY at expiry), averaged over the risk-neutral lognormal with volatility iv
    (the same assumptions as Black-Scholes, so at the market's own IV every option averages to its price)."""
    v = max(iv, 0.01) / 100 * math.sqrt(max(t, 1e-9))
    mu = math.log(s) + r * t - v * v / 2
    total = wsum = 0.0
    for i in range(n + 1):
        z = -6 + 12 * i / n
        w = npdf(z)
        total += w * payoff(math.exp(mu + v * z))
        wsum += w
    return total / wsum * math.exp(-r * t)


def realised_vol(closes, n=20):
    """Annualised close-to-close volatility of the last n days, in %."""
    c = [x for x in closes if x][-(n + 1):]
    if len(c) < 6:
        return None
    rets = [math.log(b / a) for a, b in zip(c, c[1:])]
    m = sum(rets) / len(rets)
    var = sum((x - m) ** 2 for x in rets) / (len(rets) - 1)
    return round(math.sqrt(var * 252) * 100, 2)


def years_to_expiry(expiry, now=None):
    """Calendar time left until 3:30 PM IST on expiry day, in years (at least 15 minutes)."""
    now = now or datetime.now(IST)
    end = datetime.strptime(expiry, "%Y-%m-%d").replace(hour=15, minute=30, tzinfo=IST)
    secs = (end - now).total_seconds()
    return max(secs, 900) / (YEAR * 86400)


SESSION_H = 6.25                # NSE session, 9:15 to 15:30


def session_hours_left(now):
    """Trading hours left today; a full session before the open, after the close and at weekends."""
    m = now.hour * 60 + now.minute
    if now.weekday() >= 5 or m < 9 * 60 + 15 or m >= 15 * 60 + 30:
        return SESSION_H
    return max((15 * 60 + 30 - m) / 60, 0.25)


def day_move(s, iv, hours, t_years=None):
    """One standard deviation of NIFTY's move over `hours` of trading (capped by the time to expiry), in points."""
    sd = s * iv / 100 * math.sqrt(hours / SESSION_H / 252)
    if t_years is not None:
        sd = min(sd, s * iv / 100 * math.sqrt(t_years))
    return sd


def near_walls(strikes, s, reach, step=STEP):
    """Intraday walls: the biggest call OI above NIFTY and put OI below it within `reach` points (one strike
    of slack). strikes: [(k, call OI, put OI)]. Returns (call wall, put wall, top call strikes, top put strikes)."""
    up = [x for x in strikes if s <= x[0] <= s + reach + step and x[1] > 0]
    dn = [x for x in strikes if s - reach - step <= x[0] <= s and x[2] > 0]
    up = sorted(up, key=lambda x: -x[1])[:3] or sorted((x for x in strikes if x[0] >= s), key=lambda x: x[0])[:1]
    dn = sorted(dn, key=lambda x: -x[2])[:3] or sorted((x for x in strikes if x[0] <= s), key=lambda x: -x[0])[:1]
    if not up or not dn:
        return None
    return up[0][0], dn[0][0], [x[0] for x in up], [x[0] for x in dn]


# ── Reading the chain ─────────────────────────────────────────────────────────────────────────
def _num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def _side(o, s, k, t, kind):
    o = o or {}
    g = o.get("greeks") or {}
    ltp = _num(o.get("last_price")) or 0.0
    iv = _num(o.get("implied_volatility")) or (implied_vol(ltp, s, k, t, kind) if ltp else None) or 0.0
    oi, oi0 = _num(o.get("oi")) or 0.0, _num(o.get("previous_oi"))
    prev = _num(o.get("previous_close_price"))
    gk = greeks(s, k, t, iv, kind) if iv else {}
    return {"ltp": round(ltp, 2), "chg": round(ltp - prev, 2) if prev else None, "oi": oi,
            "doi": oi - oi0 if oi0 is not None else None, "vol": _num(o.get("volume")) or 0.0,
            "iv": round(iv, 2),
            "delta": round(_num(g.get("delta")) if g.get("delta") is not None else gk.get("delta", 0), 3),
            "gamma": _num(g.get("gamma")) if g.get("gamma") is not None else gk.get("gamma", 0),
            "theta": round(_num(g.get("theta")) if g.get("theta") is not None else gk.get("theta", 0), 2),
            "vega": round(_num(g.get("vega")) if g.get("vega") is not None else gk.get("vega", 0), 2),
            "p_itm": round(gk.get("p_itm", 0), 3)}


def buildup(chg, doi):
    """What OI and price together say about who is acting at a strike."""
    if chg is None or doi is None or doi == 0:
        return None
    if doi > 0:
        return "writing" if chg < 0 else "buying"         # new positions: sellers or buyers
    return "covering" if chg > 0 else "unwinding"         # positions closed: sellers exit / buyers exit


BUILD_NOTE = {"writing": "Fresh selling (OI up, premium down)", "buying": "Fresh buying (OI up, premium up)",
              "covering": "Sellers exiting (OI down, premium up)", "unwinding": "Buyers exiting (OI down, premium down)"}


def max_pain_curve(rows):
    """Total ₹ option buyers would receive at expiry for each settlement strike (sellers pay this)."""
    out = []
    for p in rows:
        x = p["k"]
        pay = sum(r["ce"]["oi"] * max(0.0, x - r["k"]) + r["pe"]["oi"] * max(0.0, r["k"] - x) for r in rows)
        out.append((x, pay))
    return out


def strike_step(strikes):
    """The usual gap between listed strikes (50 for NIFTY, 100 for BANK NIFTY)."""
    ks = sorted(set(strikes))
    gaps = sorted(b - a for a, b in zip(ks, ks[1:]) if b > a)
    return gaps[len(gaps) // 2] if gaps else STEP


def analyse(chain, spot, expiry, now=None, lot=75, closes=None, gex_view=None, name="NIFTY", step=None):
    """Everything on the Options Lab page for one expiry. chain = Dhan option chain `data`.
    name: the index, for the wording. step: strike gap (worked out from the chain when not given)."""
    oc = (chain or {}).get("oc") or {}
    s = _num((chain or {}).get("last_price")) or spot
    if not oc or not s:
        return None
    now = now or datetime.now(IST)
    t = years_to_expiry(expiry, now)
    hours_today = session_hours_left(now)
    rows = []
    for k, row in oc.items():
        kf = _num(k)
        if not kf or kf <= 0:
            continue
        rows.append({"k": kf, "ce": _side((row or {}).get("ce"), s, kf, t, "CE"),
                     "pe": _side((row or {}).get("pe"), s, kf, t, "PE")})
    rows = [r for r in rows if r["ce"]["oi"] or r["pe"]["oi"] or r["ce"]["ltp"] or r["pe"]["ltp"]]
    if not rows:
        return None
    rows.sort(key=lambda r: r["k"])
    step = step or strike_step([r["k"] for r in rows])
    for r in rows:
        r["ce"]["build"] = buildup(r["ce"]["chg"], r["ce"]["doi"])
        r["pe"]["build"] = buildup(r["pe"]["chg"], r["pe"]["doi"])

    # Price of volatility: ATM straddle, IV, realised vol and the sellers' edge
    atm = min(rows, key=lambda r: abs(r["k"] - s))
    ivs = [x for x in (atm["ce"]["iv"], atm["pe"]["iv"]) if x]
    atm_iv = sum(ivs) / len(ivs) if ivs else 12.0
    straddle = atm["ce"]["ltp"] + atm["pe"]["ltp"]
    sigma_pts = s * atm_iv / 100 * math.sqrt(t)                  # one standard deviation, in points
    rv = realised_vol(closes or [])
    rv5 = realised_vol(closes or [], 5) if closes and len(closes) >= 7 else None
    theta_day = (atm["ce"]["theta"] + atm["pe"]["theta"])          # ₹ per unit per day (negative)
    vol = {"atm": atm["k"], "atm_iv": round(atm_iv, 2), "straddle": round(straddle, 2),
           "move_1sd": round(sigma_pts, 1), "move_pct": round(sigma_pts / s * 100, 2),
           "range_1sd": [round(s - sigma_pts), round(s + sigma_pts)],
           "straddle_be": [round(atm["k"] - straddle), round(atm["k"] + straddle)],
           "rv20": rv, "rv5": rv5, "edge": round(atm_iv - rv, 2) if rv else None,
           "theta_day": round(theta_day, 2), "theta_lot": round(theta_day * lot),
           "theta_hour": round(theta_day / 6.25, 2) if t * YEAR <= 1.2 else None,
           "vega_lot": round((atm["ce"]["vega"] + atm["pe"]["vega"]) * lot)}
    day_sd = day_move(s, atm_iv, hours_today, t)
    vol.update(day_1sd=round(day_sd, 1), day_range=[round(s - day_sd), round(s + day_sd)], hours_today=round(hours_today, 2))
    vol["fair_straddle"] = round(price(s, atm["k"], t, rv, "CE") + price(s, atm["k"], t, rv, "PE"), 2) if rv else None
    if rv:
        vol["verdict"] = ("Options are expensive: IV is well above what NIFTY has been moving. Sellers have the edge."
                          if atm_iv - rv >= 2 else
                          "Options are cheap: NIFTY is moving more than IV pays for. Buyers have the edge."
                          if atm_iv - rv <= -1 else
                          "Options are about fairly priced: no big edge for sellers or buyers on volatility alone.")

    # Where the sellers sit
    ce_t, pe_t = sum(r["ce"]["oi"] for r in rows), sum(r["pe"]["oi"] for r in rows)
    have_d = all(r["ce"]["doi"] is not None and r["pe"]["doi"] is not None for r in rows)
    dce = sum(r["ce"]["doi"] for r in rows) if have_d else None
    dpe = sum(r["pe"]["doi"] for r in rows) if have_d else None
    above = [r for r in rows if r["k"] >= s] or rows
    below = [r for r in rows if r["k"] <= s] or rows
    cw = sorted(above, key=lambda r: -r["ce"]["oi"])[:3]
    pw = sorted(below, key=lambda r: -r["pe"]["oi"])[:3]
    call_wall, put_wall = cw[0]["k"], pw[0]["k"]
    curve = max_pain_curve(rows)
    pain = min(curve, key=lambda c: c[1])[0]
    window = [c for c in curve if abs(c[0] - s) <= max(4 * sigma_pts, 600)]
    sellers = {"call_wall": call_wall, "put_wall": put_wall,
               "call_walls": [{"k": r["k"], "oi": r["ce"]["oi"], "doi": r["ce"]["doi"]} for r in cw],
               "put_walls": [{"k": r["k"], "oi": r["pe"]["oi"], "doi": r["pe"]["doi"]} for r in pw],
               "max_pain": pain, "pain_curve": [[round(x), round(p / 1e7, 2)] for x, p in window],
               "pcr": round(pe_t / ce_t, 2) if ce_t else None,
               "pcr_change": round(dpe / dce, 2) if dce and dce > 0 and dpe is not None else None,
               "d_ce": dce, "d_pe": dpe,
               "p_inside": round(prob_between(s, put_wall, call_wall, t, atm_iv) * 100, 1),
               "p_touch_call": round(prob_touch(s, call_wall, t, atm_iv) * 100, 1) if call_wall > s else 100.0,
               "p_touch_put": round(prob_touch(s, put_wall, t, atm_iv) * 100, 1) if put_wall < s else 100.0,
               "room_up": round(call_wall - s, 1), "room_down": round(s - put_wall, 1)}
    nw = near_walls([(r["k"], r["ce"]["oi"], r["pe"]["oi"]) for r in rows], s, day_sd, step)
    if nw:
        sellers.update(day_call_wall=nw[0], day_put_wall=nw[1], day_call_walls=nw[2], day_put_walls=nw[3])
    if dce is not None and dpe is not None:
        tilt = dpe - dce
        sellers["bias"] = ("bullish" if tilt > 0.15 * (abs(dce) + abs(dpe) + 1) else
                           "bearish" if tilt < -0.15 * (abs(dce) + abs(dpe) + 1) else "neutral")
        sellers["bias_note"] = {"bullish": "Sellers are writing more puts than calls today: they are defending a floor.",
                                "bearish": "Sellers are writing more calls than puts today: they are capping the upside.",
                                "neutral": "Put and call writing are balanced: sellers expect a range."}[sellers["bias"]]

    # Where the money is going: ₹ committed by OI change × premium
    flows = []
    for r in rows:
        for kind in ("ce", "pe"):
            o = r[kind]
            if o["doi"] and o["build"]:
                flows.append({"k": r["k"], "kind": kind.upper(), "build": o["build"], "doi": o["doi"],
                              "ltp": o["ltp"], "chg": o["chg"], "cr": round(abs(o["doi"]) * o["ltp"] / 1e7, 2),
                              "note": BUILD_NOTE[o["build"]]})
    flows.sort(key=lambda f: -f["cr"])
    money = {"top": flows[:8]}
    for b in BUILD_NOTE:
        money[b] = {"CE": round(sum(f["cr"] for f in flows if f["build"] == b and f["kind"] == "CE"), 2),
                    "PE": round(sum(f["cr"] for f in flows if f["build"] == b and f["kind"] == "PE"), 2)}
    turnover = sorted(({"k": r["k"], "kind": kind.upper(), "cr": round(r[kind]["vol"] * r[kind]["ltp"] / 1e7, 2)}
                       for r in rows for kind in ("ce", "pe") if r[kind]["vol"]), key=lambda x: -x["cr"])
    money["turnover"] = turnover[:6]
    money["sell_call_cr"] = money["writing"]["CE"]
    money["sell_put_cr"] = money["writing"]["PE"]

    # Skew: put IV vs call IV about one standard deviation away
    def iv_near(x, kind):
        r = min(rows, key=lambda r: abs(r["k"] - x))
        return r[kind]["iv"] or None
    skew = None
    pi, ci = iv_near(s - sigma_pts, "pe"), iv_near(s + sigma_pts, "ce")
    if pi and ci:
        skew = {"put_iv": pi, "call_iv": ci, "diff": round(pi - ci, 2),
                "note": "Puts cost more than calls (normal: people pay for crash insurance)." if pi - ci > 0.5 else
                        "Calls cost as much as or more than puts: traders are chasing the upside." if pi - ci < -0.5 else
                        "Puts and calls are priced alike."}

    near = [r for r in rows if abs(r["k"] - s) <= max(3.5 * sigma_pts, 12 * step)]
    if len(near) > 61:                                   # long expiries: keep the table to ±30 strikes
        near = sorted(sorted(near, key=lambda r: abs(r["k"] - s))[:61], key=lambda r: r["k"])
    for r in near:
        r["ce"]["oi_l"] = round(r["ce"]["oi"] / lot) if lot else None
        r["pe"]["oi_l"] = round(r["pe"]["oi"] / lot) if lot else None
    out = {"name": name, "step": step, "spot": round(s, 2), "expiry": expiry, "lot": lot, "t_days": round(t * YEAR, 3),
           "hours_left": round(t * YEAR * 24, 1), "vol": vol, "sellers": sellers, "money": money,
           "skew": skew, "gex": gex_view, "strikes": [_slim(r) for r in near]}
    out["plans"] = plans(out, rows, t)
    out["summary"] = summary(out)
    if name != "NIFTY":                                  # the wording is written for NIFTY
        label = display(name)
        out["summary"] = [_rename(x, label) for x in out["summary"]]
        for p in out["plans"]:
            for key in ("why", "exit"):
                if key in p:
                    p[key] = _rename(p[key], label)
        if "verdict" in vol:
            vol["verdict"] = _rename(vol["verdict"], label)
    return out


def display(name):
    return {"BANKNIFTY": "BANK NIFTY", "FINNIFTY": "FIN NIFTY"}.get(name, name)


def _rename(text, label):
    return text.replace("NIFTY", label)


def _slim(r):
    keep = ("ltp", "chg", "oi", "doi", "vol", "iv", "delta", "theta", "p_itm", "build")
    return {"k": r["k"], "ce": {x: r["ce"].get(x) for x in keep}, "pe": {x: r["pe"].get(x) for x in keep}}


# ── Trade plans ───────────────────────────────────────────────────────────────────────────────
def _round_strike(x, step=STEP):
    return round(x / step) * step


def _row(rows, k):
    return min(rows, key=lambda r: abs(r["k"] - k))


def _iv_at(rows, k, kind, fallback):
    r = _row(rows, k)
    return r[kind.lower()]["iv"] or fallback


def option_plan(name, why, kind, rows, s, t, atm_iv, entry_x, sl_x, tgt_x, lot, hold_hours=1.5, step=STEP):
    """Buy one option: entry/SL/target are NIFTY levels; premiums repriced with Black-Scholes at each,
    with the time decay of `hold_hours` taken off (the stop is usually hit sooner, the target later)."""
    k = _round_strike(entry_x, step)
    if kind == "CE" and k > entry_x:                    # one notch in the money: more delta, less theta share
        k -= step
    if kind == "PE" and k < entry_x:
        k += step
    iv = _iv_at(rows, k, kind, atm_iv)
    t_later = max(t - hold_hours / (YEAR * 24), 1 / (YEAR * 96))
    p_entry = price(entry_x, k, t, iv, kind)
    p_sl = price(sl_x, k, t_later, iv, kind)
    p_tgt = price(tgt_x, k, t_later, iv, kind)
    risk, reward = p_entry - p_sl, p_tgt - p_entry
    if risk <= 0 or reward <= 0:
        return None
    d_sl, d_tgt = abs(entry_x - sl_x), abs(tgt_x - entry_x)
    p_win = d_sl / (d_sl + d_tgt)                       # no drift: chance of reaching target before stop
    g = greeks(entry_x, k, t, iv, kind)
    live = _row(rows, k)[kind.lower()]["ltp"]
    return {"name": name, "why": why, "type": "buy", "leg": f"BUY {int(k)} {kind}", "strike": k, "kind": kind,
            "nifty": {"entry": round(entry_x), "sl": round(sl_x), "target": round(tgt_x)},
            "premium": {"now": live, "entry": round(p_entry, 1), "sl": round(p_sl, 1), "target": round(p_tgt, 1)},
            "risk_pts": round(risk, 1), "reward_pts": round(reward, 1), "rr": round(reward / risk, 2),
            "risk_lot": round(risk * lot), "reward_lot": round(reward * lot),
            "p_win": round(p_win * 100, 1), "p_need": round(risk / (risk + reward) * 100, 1),
            "delta": round(g["delta"], 2), "theta_hour": round(g["theta"] / 6.25, 2), "iv": iv,
            "distance": round(abs(entry_x - s))}


def spread_plan(name, why, legs, rows, s, t, atm_iv, rv, lot):
    """Defined-risk option selling. legs: [(+1 buy / -1 sell, strike, kind)]. Prices at live LTP."""
    def ltp(k, kind):
        r = _row(rows, k)[kind.lower()]
        return r["ltp"] or price(s, k, t, r["iv"] or atm_iv, kind)
    credit = sum(-q * ltp(k, kind) for q, k, kind in legs)
    if credit <= 0:
        return None

    def pay(x):
        return credit + sum(q * (max(0.0, x - k) if kind == "CE" else max(0.0, k - x)) for q, k, kind in legs)
    grid = sorted({k for _, k, _ in legs})
    lo, hi = grid[0] - 2000, grid[-1] + 2000
    max_loss = -min(pay(x) for x in [lo, hi] + grid)
    if max_loss <= 0:
        return None
    # break-evens: where payoff crosses zero
    pts = [lo] + grid + [hi]
    bes = []
    for a, b in zip(pts, pts[1:]):
        pa, pb = pay(a), pay(b)
        if (pa < 0) != (pb < 0):
            bes.append(round(a + (b - a) * (-pa) / (pb - pa)))
    if len(bes) == 2:
        pop = prob_between(s, bes[0], bes[1], t, atm_iv)
    elif len(bes) == 1:
        up = pay(hi) > 0
        pop = 1 - prob_below(s, bes[0], t, atm_iv) if up else prob_below(s, bes[0], t, atm_iv)
    else:
        pop = 0.0
    ev_iv = expected_value(pay, s, t, atm_iv)
    ev_rv = expected_value(pay, s, t, rv) if rv else None
    shorts = [k for q, k, _ in legs if q < 0]
    return {"name": name, "why": why, "type": "spread",
            "legs": [f"{'BUY' if q > 0 else 'SELL'} {int(k)} {kind} @ {ltp(k, kind):.1f}" for q, k, kind in legs],
            "credit": round(credit, 1), "max_loss": round(max_loss, 1), "max_profit": round(credit, 1),
            "credit_lot": round(credit * lot), "max_loss_lot": round(max_loss * lot),
            "breakevens": bes, "pop": round(pop * 100, 1),
            "ev_iv_lot": round(ev_iv * lot), "ev_rv_lot": round(ev_rv * lot) if ev_rv is not None else None,
            "exit": f"Exit if NIFTY closes a 5-minute candle beyond {', '.join(str(int(k)) for k in shorts)} "
                    f"(the sold strike), or once 60–70% of the credit is in hand.",
            "margin_note": "Hedged: needs far less margin than a naked sell, and the loss can't run past max loss."}


def buffer_pts(move_1sd, step=STEP):
    """How far past a wall counts as "broken": 12% of the expected move, at least 30% of a strike gap
    (15 points on NIFTY, 30 on BANK NIFTY)."""
    return max(0.3 * step, round(0.12 * move_1sd))


def buy_setups(s, cw, pw, pain, move_1sd, call_walls=(), put_walls=(), reach=None, step=STEP):
    """The four wall setups as NIFTY levels. Shared by the live plans and the backtest so both use
    the same rules. call_walls / put_walls: other big-OI strikes (for the breakout targets).
    reach: NIFTY's expected move for the rest of the day. The buys are intraday, so with it the stop buffer is
    sized from the day's move and no target is further than one day's move from the entry."""
    span = reach or move_1sd
    buf = buffer_pts(span, step)
    stepped = 2 * max(step, round(span / 2 / step) * step)
    out = {}
    if pw < s:    # 1. put writers defend their wall: buy a call on a bounce, stop just under it
        out["bounce"] = {"kind": "CE", "entry": pw + buf, "sl": pw - buf,
                         "target": min(cw, max(pain, pw + 3 * buf)) if cw > pw + 3 * buf else pw + 4 * buf}
    if cw > s:    # 2. call writers cap their wall: buy a put on a rejection, stop just over it
        out["reject"] = {"kind": "PE", "entry": cw - buf, "sl": cw + buf,
                         "target": max(pw, min(pain, cw - 3 * buf)) if pw < cw - 3 * buf else cw - 4 * buf}
    nxt = [k for k in call_walls if k > cw]   # 3. close through the call wall: call writers must cover
    out["breakout"] = {"kind": "CE", "entry": cw + buf, "sl": cw - buf,
                       "target": max(nxt[0] if nxt else cw + stepped, cw + 4 * buf)}
    nxt = [k for k in put_walls if k < pw]    # 4. close through the put wall: put writers must cover
    out["breakdown"] = {"kind": "PE", "entry": pw - buf, "sl": pw + buf,
                        "target": min(nxt[0] if nxt else pw - stepped, pw - 4 * buf)}
    if reach:     # intraday: aim just short of the opposite wall of the day (max pain is a weekly idea)
        if "bounce" in out:
            out["bounce"]["target"] = cw - buf if cw - buf > pw + 3 * buf else pw + 4 * buf
        if "reject" in out:
            out["reject"]["target"] = pw + buf if pw + buf < cw - 3 * buf else cw - 4 * buf
    for v in out.values():
        v["buf"] = buf
        if reach:
            v["target"] = min(v["target"], v["entry"] + reach) if v["kind"] == "CE" else max(v["target"], v["entry"] - reach)
    return out


SETUP_NAMES = {"nab": "Noise-area breakout (index day setup)", "osw": "Liquidity sweep (order flow)", "ssc": "Short strangle: call sold", "ssp": "Short strangle: put sold", "bounce": "Bounce off the put wall", "reject": "Rejection at the call wall",
               "breakout": "Short-covering breakout", "breakdown": "Put-wall breakdown",
               "condor": "Iron condor at the walls", "bullput": "Bull put spread under support",
               "bearcall": "Bear call spread over resistance",
               "btst": "BTST: strong close (buy call)", "stbt": "STBT: weak close (buy put)",
               "sor": "Sell on rise (trend down)", "bod": "Buy on dip (trend up)"}


def wing_pts(move_1sd, step=STEP):
    return max(2 * step, round(move_1sd / 2 / step) * step)


def short_strike(wall, kind, s, move_1sd, ltp, step=STEP):
    """Sell at the wall, moved toward NIFTY (never inside half a standard deviation) only when the wall
    pays less than 12% of the wing. ltp(strike, kind) -> option price. Returns (strike, moved?)."""
    wing, half = wing_pts(move_1sd, step), 0.5 * move_1sd
    k, sign = wall, (-1 if kind == "CE" else 1)
    for _ in range(40):
        far = k + (wing if kind == "CE" else -wing)
        a, b = ltp(k, kind), ltp(far, kind)
        credit = (a - b) if a is not None and b is not None else 0.0
        nxt = k + sign * step
        if credit >= 0.12 * wing or (nxt - s if kind == "CE" else s - nxt) < half:
            return k, k != wall
        k = nxt
    return k, True


def spread_legs(s, cw, pw, move_1sd, ltp, step=STEP):
    """Legs of the three hedged sells: {name: [(+1 buy / -1 sell, strike, kind)]}, and which moved in."""
    wing = wing_pts(move_1sd, step)
    kc, mc = short_strike(cw, "CE", s, move_1sd, ltp, step) if cw > s else (None, False)
    kp, mp = short_strike(pw, "PE", s, move_1sd, ltp, step) if pw < s else (None, False)
    legs = {}
    if kc and kp:
        legs["condor"] = [(-1, kc, "CE"), (1, kc + wing, "CE"), (-1, kp, "PE"), (1, kp - wing, "PE")]
    if kp:
        legs["bullput"] = [(-1, kp, "PE"), (1, kp - wing, "PE")]
    if kc:
        legs["bearcall"] = [(-1, kc, "CE"), (1, kc + wing, "CE")]
    return legs, mc, mp


def plans(a, rows, t):
    s, lot = a["spot"], a["lot"]
    v, sel = a["vol"], a["sellers"]
    iv, rv = v["atm_iv"], v["rv20"]
    cw, pw, pain = sel["call_wall"], sel["put_wall"], sel["max_pain"]
    # Buys are intraday: they use the walls within today's reach, not the week's biggest strikes.
    day, hrs = v["day_1sd"], v["hours_today"]
    dcw, dpw = sel.get("day_call_wall", cw), sel.get("day_put_wall", pw)
    lv = buy_setups(s, dcw, dpw, pain, v["move_1sd"], sel.get("day_call_walls", [dcw]),
                    sel.get("day_put_walls", [dpw]), reach=day, step=a["step"])
    why = {"bounce": lambda L: f"Within today's reach the most put OI is at {int(dpw)}: put sellers defend it. Buy only on a "
                               f"5-min bounce near it; if NIFTY closes below {int(L['sl'])} they are wrong.",
           "reject": lambda L: f"Within today's reach the most call OI is at {int(dcw)}: call sellers cap it. Buy only on a "
                               f"5-min rejection near it; if NIFTY closes above {int(L['sl'])} they are wrong.",
           "breakout": lambda L: f"A 5-min close above {int(L['entry'])} traps the call sellers at {int(dcw)}; "
                                 f"their buying back fuels the move. Stop back inside the wall.",
           "breakdown": lambda L: f"A 5-min close below {int(L['entry'])} traps the put sellers at {int(dpw)}; "
                                  f"their covering (selling futures / buying puts) speeds the fall. Stop back inside the wall."}
    t_day = hrs / SESSION_H / 252                      # rest of today in trading-years (same basis as day_move)
    out = []
    for key in ("bounce", "reject", "breakout", "breakdown"):
        L = lv.get(key)
        if not L:
            continue
        p = option_plan(SETUP_NAMES[key], why[key](L), L["kind"], rows, s, t, iv, L["entry"], L["sl"], L["target"], lot,
                        step=a["step"])
        if p:
            p["key"] = key
            wall = dpw if key in ("bounce", "breakdown") else dcw
            # the level NIFTY must reach first: the wall zone for bounce/reject, the entry for breaks
            lvl = {"bounce": dpw + L["buf"], "reject": dcw - L["buf"]}.get(key, L["entry"])
            beyond = (s <= lvl) if key in ("bounce", "breakdown") else (s >= lvl)
            p["p_reach"] = 100.0 if beyond else round(prob_touch(s, lvl, t_day, iv) * 100, 1)
            p["status"] = "near" if abs(s - wall) <= 2 * L["buf"] else "unlikely" if p["p_reach"] < 25 else "wait"
            p["weak"] = p["rr"] < 1.5
            out.append(p)

    def ltp(k, kind):
        r = min(rows, key=lambda r: abs(r["k"] - k))
        return r[kind.lower()]["ltp"] if abs(r["k"] - k) < 1 else None
    legs, mc, mp = spread_legs(s, cw, pw, v["move_1sd"], ltp, a["step"])
    wing = wing_pts(v["move_1sd"], a["step"])
    moved = " The wall itself pays too little this close to expiry, so the sold strike is moved closer."
    kc = legs["bearcall"][0][1] if "bearcall" in legs else None
    kp = legs["bullput"][0][1] if "bullput" in legs else None
    text = {"condor": lambda: f"Sell {int(kp)} PE and {int(kc)} CE on the sellers' side of the walls "
                              f"({int(pw)} / {int(cw)}), buy protection {int(wing)} points further out. "
                              f"Wins if NIFTY stays between the sold strikes.{moved if mc or mp else ''}",
            "bullput": lambda: f"Sell the {int(kp)} PE with the put writers (wall {int(pw)}), buy the {int(kp - wing)} PE. "
                               f"Wins if NIFTY stays above {int(kp)}.{moved if mp else ''}",
            "bearcall": lambda: f"Sell the {int(kc)} CE with the call writers (wall {int(cw)}), buy the {int(kc + wing)} CE. "
                                f"Wins if NIFTY stays below {int(kc)}.{moved if mc else ''}"}
    for key in ("condor", "bullput", "bearcall"):
        if key in legs:
            sp = spread_plan(SETUP_NAMES[key], text[key](), legs[key], rows, s, t, iv, rv, lot)
            if sp:
                sp["key"] = key
                out.append(sp)
    return out


def summary(a):
    """Plain-English lines for the top of the page."""
    v, sel = a["vol"], a["sellers"]
    left = f"{a['hours_left']:.0f} hours" if a["hours_left"] <= 30 else f"{a['t_days']:.0f} days"
    lines = [f"NIFTY {a['spot']:.0f}, {left} to expiry. The market prices a one-standard-deviation "
             f"move of ±{v['move_1sd']:.0f} points ({v['range_1sd'][0]}–{v['range_1sd'][1]}).",
             f"Today NIFTY's typical move is about ±{v['day_1sd']:.0f} points ({v['day_range'][0]}–{v['day_range'][1]}), "
             f"so intraday plans use the walls inside that: put {int(sel.get('day_put_wall', sel['put_wall']))}, "
             f"call {int(sel.get('day_call_wall', sel['call_wall']))}.",
             f"Sellers' range to expiry (biggest OI): put wall {int(sel['put_wall'])} to call wall {int(sel['call_wall'])}, "
             f"{int(sel['call_wall'] - sel['put_wall'])} points wide. Model chance NIFTY expires inside it: {sel['p_inside']}%. "
             f"Max pain: {int(sel['max_pain'])}. This range is for the hedged sells held to expiry, not intraday targets."]
    if v.get("edge") is not None:
        lines.append(f"ATM IV {v['atm_iv']}% vs NIFTY's 20-day realised volatility {v['rv20']}% "
                     f"(edge {v['edge']:+.1f}). {v.get('verdict', '')}")
    lines.append(f"Time decay: the ATM straddle loses about ₹{abs(v['theta_lot']):,} per lot per day if NIFTY stands still; "
                 f"that is what option sellers earn for carrying the risk.")
    if sel.get("bias_note"):
        lines.append(sel["bias_note"])
    g = a.get("gex")
    if g and g.get("note"):
        lines.append(g["note"])
    return lines


# ── Demo chain (no Dhan keys) ─────────────────────────────────────────────────────────────────
def _expiry_weekday(d):
    """NSE moved every derivatives expiry to Tuesday from 1 Sep 2025 (Thursday before)."""
    return 1 if d >= date(2025, 9, 1) else 3


def calendar_expiry(d, cycle="WEEK"):
    """Nearest expiry on or after d by the calendar (holidays not known here):
    WEEK = NIFTY weekly; MONTH = BANK NIFTY monthly, the last expiry weekday of the month."""
    if cycle == "WEEK":
        thu = d + timedelta(days=(3 - d.weekday()) % 7)
        if thu < date(2025, 9, 1):
            return thu
        return d + timedelta(days=(1 - d.weekday()) % 7)
    y, m = d.year, d.month
    for _ in range(3):
        first = date(y, m, 1)
        e = (date(y + (m == 12), m % 12 + 1, 1)) - timedelta(days=1)
        wd = _expiry_weekday(first)
        while e.weekday() != wd:
            e -= timedelta(days=1)
        if e >= d:
            return e
        y, m = y + (m == 12), m % 12 + 1
    return e


def next_weekly_expiry(today=None, weekday=1):
    """Next NIFTY weekly expiry (Tuesday since Sep 2025) on or after today."""
    today = today or datetime.now(IST).date()
    return today + timedelta(days=(weekday - today.weekday()) % 7)


def demo_chain(spot, expiry, now=None, seed=7, step=STEP, lot=75):
    """Made-up but realistic chain (NIFTY weekly or BANK NIFTY monthly): IV smile, walls, OI changes and
    yesterday's prices. Distances scale with the strike step (50 for NIFTY)."""
    now = now or datetime.now(IST)
    rng = random.Random(seed)
    t = years_to_expiry(expiry, now)
    t0 = t + 1 / YEAR
    f = step / STEP
    atm = _round_strike(spot, step)
    spot0 = spot - 60 * f                                # the index was a bit lower yesterday
    cw, pw = atm + 4 * step, atm - 5 * step
    oc = {}
    for i in range(-30, 31):
        k = atm + step * i
        m = math.log(k / spot)
        iv = 11.5 + 55 * m * m - 9 * m                   # smile with put skew
        bell = math.exp(-((k - atm) / (14 * step)) ** 2)
        ce_oi = 4e6 * bell * rng.uniform(0.7, 1.2) * (1.5 if k > spot else 0.6) + (9e6 if k == cw else 0) \
            + (4e6 if k == cw + 6 * step else 0)
        pe_oi = 4e6 * bell * rng.uniform(0.7, 1.2) * (1.5 if k < spot else 0.6) + (8e6 if k == pw else 0) \
            + (3.5e6 if k == pw - 5 * step else 0)
        side = {}
        for kind, oi, d in (("ce", ce_oi, 0.22 if k >= atm else -0.05), ("pe", pe_oi, 0.3 if k <= atm else -0.08)):
            kk = kind.upper()
            ltp = max(0.05, round(price(spot, k, t, iv, kk), 2))
            prev = max(0.05, round(price(spot0, k, t0, iv + 0.6, kk), 2))
            g = greeks(spot, k, t, iv, kk)
            oi = int(oi / lot) * lot
            side[kind] = {"last_price": ltp, "previous_close_price": prev, "oi": oi,
                          "previous_oi": int(oi / (1 + d * bell + rng.uniform(-0.03, 0.03)) / lot) * lot,
                          "volume": int(oi * rng.uniform(3, 9) * bell + 1000), "implied_volatility": round(iv, 2),
                          "greeks": {"delta": round(g["delta"], 4), "gamma": round(g["gamma"], 6),
                                     "theta": round(g["theta"], 2), "vega": round(g["vega"], 2)},
                          "top_bid_price": round(ltp - 0.1, 2), "top_ask_price": round(ltp + 0.1, 2)}
        oc[f"{k:.6f}"] = side
    return {"oc": oc, "last_price": spot}


def demo_closes(spot, n=40, vol=10.5, seed=3):
    rng = random.Random(seed)
    d = vol / 100 / math.sqrt(252)
    c = [spot]
    for _ in range(n):
        c.append(c[-1] / math.exp(rng.gauss(0, d)))
    return c[::-1]
