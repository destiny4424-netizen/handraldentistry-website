"""Naked option selling on NIFTY and BANK NIFTY: an intraday short strangle on range days.

Why it can work: index options usually price in a bigger move than the index then makes (the variance risk premium,
seen here as IV above realised volatility). Sellers collect that gap. How it goes wrong: many small wins, then a day
that runs through the stops (election results, a crash, a gap). So the rules choose when premium is worth selling,
get out of the losing side early, and size every trade for the bad day.

The setup ("strangle", traded on the selling paper account), on 5-minute bars of the index and its option chain:
  when    not on expiry day; no RBI / Budget day; the at-the-money IV above the last 20 days' realised volatility;
          the open within one normal day's move of yesterday's close; at 9:45 the index still inside the day's noise
          area (daysetup.py) — a range day so far
  entry   at the 9:45 close, sell one call and one put of the nearest expiry: the first strike out from the money with
          delta at most DELTA (0.17) and at least the rest of the day's 1-sigma move away
  exits   per leg: bought back when its premium closes at STOP_MULT (2x) what it was sold for, or when the index closes
          outside the noise area on that leg's side (the trend day sellers lose on: the day setup's buy is the
          seller's exit). Both legs: bought back if together they have lost as much as they were sold for.
          No target: what is left is bought back at 15:15. Nothing is held overnight.
Stops are checked on 5-minute closes; a stop exit is charged STOP_SLIP (5%) more than the close, since a real stop
order fills worse in a fast market. Results per lot after costs (optionbacktest.costs, with STT on the sell).

Variants in the backtest, side by side:
  straddle920  the common Indian "9:20 straddle": sell the at-the-money call and put at 9:20, each bought back at
               +25%, else 15:15. Every day. The benchmark.
  strangle     the setup above
  nonoise      the setup without the noise-area exit
  hedged       the setup with a bought option HEDGE_STEPS strikes further out on each side (caps the loss, needs far
               less margin)
"""
import json
import math
import os
import threading
from datetime import date, datetime

import daysetup
import optionbacktest as bt
import optionlab as ol

ENTRY = 9 * 60 + 40                  # the candle closing 9:45
STRADDLE_AT = 9 * 60 + 15            # closing 9:20
SQUARE_OFF = 15 * 60 + 10            # closing 15:15
DELTA = 0.17
STOP_MULT = 2.0
STRADDLE_STOP = 1.25
STOP_SLIP = 0.05
HEDGE_STEPS = 4
MARGIN_PCT = 0.10                    # rough naked margin per leg: 10% of the contract value (check Dhan for the real one)
STRESS_SD = 3.0                      # the bad day sized for: the index jumps 3 normal days' moves through the stops
STRESS_PCT = 10.0                    # all open legs together may lose at most this % of the account on that day
VARIANTS = ("straddle920", "strangle", "nonoise", "hedged")
NAMES = {"straddle920": "9:20 straddle, 25% stop per leg (benchmark)", "strangle": "Short strangle on range days (the setup)",
         "nonoise": "Same, without the noise-area exit", "hedged": "Same, hedged with far options"}
WHY = {"stop": "stop: premium doubled", "noise": "index broke out of the noise area", "both": "both legs' loss reached the credit",
       "15:15": "bought back at 15:15", "stop25": "stop: premium up 25%"}
SETUP_KEY = {"CE": "ssc", "PE": "ssp"}


def hhmm(m):
    return f"{m // 60:02d}:{m % 60:02d}"


def _px(chain, k, kind):
    o = (chain.get(k) or {}).get(kind)
    return o["c"] if o and o.get("c") else None


def atm_iv(spot, chain):
    if not chain:
        return None
    k = min(chain, key=lambda x: abs(x - spot))
    ivs = [v for v in ((chain[k].get("CE") or {}).get("iv"), (chain[k].get("PE") or {}).get("iv")) if v]
    return sum(ivs) / len(ivs) if ivs else None


def pick_strike(spot, chain, kind, t, step, min_dist, min_px):
    """The first strike out from the money with delta <= DELTA and at least min_dist away, priced at min_px or more."""
    ks = sorted((k for k in chain if (k > spot if kind == "CE" else k < spot)), reverse=(kind == "PE"))
    for k in ks:
        o = chain[k].get(kind) or {}
        px, iv = o.get("c"), o.get("iv")
        if not px or not iv or abs(k - spot) < min_dist:
            continue
        d = abs(ol.greeks(spot, k, t, iv, kind)["delta"])
        if d <= DELTA:
            return (k, px) if px >= min_px else None
    return None


def context(history, prev_close, today_open, rv, blocked=()):
    """What the day's rules need, from earlier days' 5-minute candles [(m, o, h, l, c)]."""
    sig = daysetup.noise(history)
    return {"sig": sig, "prev_close": prev_close, "open": today_open, "rv": rv, "blocked": list(blocked or []),
            "hi": max(today_open, prev_close) if prev_close else None, "lo": min(today_open, prev_close) if prev_close else None}


def _outside(ctx, m, s):
    """+1 above the noise area, -1 below, 0 inside (or unknown)."""
    sg = ctx["sig"].get(m)
    if not sg or ctx["hi"] is None:
        return 0
    return 1 if s > ctx["hi"] * (1 + sg) else -1 if s < ctx["lo"] * (1 - sg) else 0


def skip_reason(day, expiry, ctx, spot, chain):
    if expiry == day:
        return "expiry day"
    if ctx["blocked"]:
        return "RBI / Budget day"
    if not ctx["prev_close"] or not ctx["rv"] or len(ctx["sig"]) < 20:
        return "not enough history"
    iv = atm_iv(spot, chain)
    if not iv or iv <= ctx["rv"]:
        return f"options not expensive (IV {iv or 0:.1f}% vs realised {ctx['rv']:.1f}%)"
    sd_day = ctx["prev_close"] * ctx["rv"] / 100 / math.sqrt(252)
    if abs(ctx["open"] - ctx["prev_close"]) > sd_day:
        return "opened with a gap bigger than a normal day's move"
    if _outside(ctx, ENTRY, spot):
        return "already trending by 9:45"
    return None


def replay_sell(day, bars, expiry, lot, step, ctx, variant="strangle"):
    """Legs sold and bought back on one day's bars [(m, spot, chain)]. A leg still held at the last bar has why 'open'.
    Returns (legs, skip reason or None)."""
    at = STRADDLE_AT if variant == "straddle920" else ENTRY
    entry = next((b for b in bars if b[0] == at), None)
    if not entry:
        return [], "no 9:45 bar" if bars and bars[-1][0] >= at else None
    m0, s0, ch0 = entry
    t0 = bt.t_years(day, m0, expiry)
    legs = []
    if variant == "straddle920":
        k = min(ch0, key=lambda x: abs(x - s0)) if ch0 else None
        for kind in ("CE", "PE"):
            px = _px(ch0, k, kind) if k is not None else None
            if px:
                legs.append({"kind": kind, "k": k, "px_in": px, "stop": round(px * STRADDLE_STOP, 2)})
    else:
        why = skip_reason(day, expiry, ctx, s0, ch0)
        if why:
            return [], why
        iv = atm_iv(s0, ch0)
        move = ol.day_move(s0, iv, (SQUARE_OFF + 5 - m0 - 5) / 60, t0)
        for kind in ("CE", "PE"):
            got = pick_strike(s0, ch0, kind, t0, step, move, 5.0 * step / ol.STEP)
            if not got:
                return [], f"no {kind} strike far enough out with a usable price"
            k, px = got
            leg = {"kind": kind, "k": k, "px_in": px, "stop": round(px * STOP_MULT, 2)}
            if variant == "hedged":
                hk = k + HEDGE_STEPS * step if kind == "CE" else k - HEDGE_STEPS * step
                hp = _px(ch0, hk, kind)
                if hp is None:
                    return [], "no price for the hedge"
                leg.update(hk=hk, h_in=hp)
            legs.append(leg)
    if len(legs) < 2:
        return [], "no at-the-money prices"
    credit = sum(L["px_in"] - L.get("h_in", 0) for L in legs)
    last = {(L["k"], L["kind"]): L["px_in"] for L in legs}
    last.update({(L["hk"], L["kind"]): L["h_in"] for L in legs if "hk" in L})

    def close(L, m, s, px, why, slip=False):
        px = round(px * (1 + STOP_SLIP), 2) if slip else px
        L.update(m_out=m, out=hhmm(m + 5), px_out=px, spot_out=s, why=why)
        if "hk" in L:
            L["h_out"] = last[(L["hk"], L["kind"])]

    for m, s, ch in bars:
        if m <= m0:
            continue
        for key in last:
            p = _px(ch, *key)
            if p is not None:
                last[key] = p
        live = [L for L in legs if "why" not in L]
        if not live:
            break
        if m >= SQUARE_OFF:
            for L in live:
                close(L, m, s, last[(L["k"], L["kind"])], "15:15")
            break
        lost = sum((last[(L["k"], L["kind"])] if "why" not in L else L["px_out"]) - L["px_in"]
                   - ((last[(L["hk"], L["kind"])] if "why" not in L else L["h_out"]) - L["h_in"] if "hk" in L else 0) for L in legs)
        if variant != "straddle920" and lost >= credit:
            for L in live:
                close(L, m, s, last[(L["k"], L["kind"])], "both", slip=True)
            break
        out = _outside(ctx, m, s) if variant in ("strangle", "hedged") else 0
        for L in live:
            px = last[(L["k"], L["kind"])]
            if px >= L["stop"]:
                close(L, m, s, px, "stop25" if variant == "straddle920" else "stop", slip=True)
            elif out and (out > 0) == (L["kind"] == "CE"):
                close(L, m, s, px, "noise", slip=True)
    out = []
    for L in legs:
        t = {"date": day.isoformat(), "variant": variant, "kind": L["kind"], "strike": L["k"], "m_in": m0, "in": hhmm(m0 + 5),
             "px_in": L["px_in"], "stop": L["stop"], "spot_in": s0, "credit_day": round(credit, 2)}
        if "hk" in L:
            t.update(hedge=L["hk"], h_in=L["h_in"])
        if "why" in L:
            t.update(m_out=L["m_out"], out=L["out"], px_out=L["px_out"], spot_out=L["spot_out"], why=L["why"])
            pts = L["px_in"] - L["px_out"] + ((L["h_out"] - L["h_in"]) if "hk" in L else 0)
            fee = bt.costs(L["px_out"], L["px_in"], lot) + (bt.costs(L["h_in"], L["h_out"], lot) if "hk" in L else 0)
            t.update(pts=round(pts, 2), net=round(pts * lot - fee), jumped=L["why"] in ("stop", "stop25") and L["px_out"] > 1.25 * L["stop"])
        else:
            t.update(why="open", m_out=None, out=None, px_out=last[(L["k"], L["kind"])], pts=None, net=None)
        out.append(t)
    return out, None


def margin_lot(spot, lot, hedged=False, width=0.0):
    """Rough margin for one lot of one sold leg (an estimate; Dhan's margin calculator has the real number)."""
    return width * lot * 1.1 if hedged else MARGIN_PCT * spot * lot


def stress_lot(spot, k, kind, px_in, rv, lot):
    """₹ lost on one lot if the index jumps STRESS_SD normal days' moves against the leg at once."""
    jump = spot * rv / 100 / math.sqrt(252) * STRESS_SD
    s2 = spot + jump if kind == "CE" else spot - jump
    worth = max(0.0, s2 - k if kind == "CE" else k - s2) + px_in * 0.5
    return max(0.0, worth - px_in) * lot


# ── Backtest ──────────────────────────────────────────────────────────────────────────────────
def _candles(bars):
    """(m, spot, chain) bars -> (m, open, h, l, c) candles from the 5-minute closes (open = the first close)."""
    o = bars[0][1] if bars else 0
    return [(m, o, s, s, s) for m, s, _ in bars]


def run(days, lot, sessions=250, step=ol.STEP, cycle="WEEK", blocked=lambda d: (), progress=None, label="NIFTY", capital=1e6,
        day_loss_pct=2.0):
    ds = sorted(days)
    test = ds[-sessions:]
    by = {v: [] for v in VARIANTS}
    skips = {}
    for i, d in enumerate(test):
        if progress and i % 10 == 0:
            progress(i, len(test), f"Replaying {d:%d %b %Y}")
        k = ds.index(d)
        if k < 1 or not days[d]:
            continue
        hist = [_candles(days[x]) for x in ds[max(0, k - daysetup.LOOKBACK):k] if days[x]]
        prev_close = days[ds[k - 1]][-1][1] if days[ds[k - 1]] else None
        closes = [days[x][-1][1] for x in ds[max(0, k - 21):k] if days[x]]
        ctx = context(hist, prev_close, days[d][0][1], ol.realised_vol(closes), blocked(d))
        exp = bt.expiry_for(d, ds, cycle)
        for v in VARIANTS:
            legs, why = replay_sell(d, days[d], exp, lot, step, ctx, v)
            if why and v == "strangle":
                r = why.split(" (")[0]
                skips[r] = skips.get(r, 0) + 1
            by[v] += [L for L in legs if L["why"] != "open"]
    rows = [summary(by[v], v, lot) for v in VARIANTS]
    limit = capital * day_loss_pct / 100
    rep = {"index": label, "from": test[0].isoformat() if test else None, "to": test[-1].isoformat() if test else None,
           "sessions": len(test), "lot": lot, "rows": rows, "skips": sorted(skips.items(), key=lambda x: -x[1]),
           "worst": worst_days(by["strangle"], 10), "quarters": quarters(by["strangle"]), "limit": round(limit),
           "trades": by["strangle"][-300:]}
    rep["verdict"] = verdict(rep)
    return rep


def _days(legs):
    d = {}
    for L in legs:
        d[L["date"]] = d.get(L["date"], 0) + L["net"]
    return d


def summary(legs, key, lot):
    days = _days(legs)
    nets = list(days.values())
    wins, losses = [x for x in nets if x > 0], [x for x in nets if x <= 0]
    eq = peak = dd = 0
    curve = []
    for d in sorted(days):
        eq += days[d]
        peak, dd = max(peak, eq), min(dd, eq - peak)
        curve.append([d, eq])
    weeks = {}
    for d, x in days.items():
        y, w, _ = date.fromisoformat(d).isocalendar()
        weeks[(y, w)] = weeks.get((y, w), 0) + x
    n = len(nets)
    return {"key": key, "name": NAMES[key], "days": n, "legs": len(legs), "trades": n,
            "win_rate": round(len(wins) / n * 100, 1) if n else None, "net": round(sum(nets)),
            "per_day": round(sum(nets) / n) if n else 0,
            "pf": round(sum(wins) / -sum(losses), 2) if losses and sum(losses) < 0 else None,
            "worst_day": round(min(nets)) if nets else 0, "worst_week": round(min(weeks.values())) if weeks else 0,
            "max_dd": round(dd), "stops": sum(L["why"] in ("stop", "stop25", "both") for L in legs),
            "noise_exits": sum(L["why"] == "noise" for L in legs), "jumped": sum(bool(L.get("jumped")) for L in legs),
            "avg_credit": round(sum(L["px_in"] for L in legs) / len(legs), 1) if legs else None, "curve": curve[-500:]}


def worst_days(legs, n):
    days = _days(legs)
    return [{"date": d, "net": round(x), "legs": [f"{L['strike']:g} {L['kind']} {L['why']}" for L in legs if L["date"] == d]}
            for d, x in sorted(days.items(), key=lambda kv: kv[1])[:n]]


def quarters(legs):
    q = {}
    for d, x in _days(legs).items():
        dd = date.fromisoformat(d)
        k = f"{dd.year} Q{(dd.month - 1) // 3 + 1}"
        r = q.setdefault(k, {"quarter": k, "days": 0, "net": 0})
        r["days"] += 1
        r["net"] += round(x)
    return [q[k] for k in sorted(q)]


def passes(rep):
    r = next(x for x in rep["rows"] if x["key"] == "strangle")
    full = [q for q in rep["quarters"] if q["days"] >= 15]
    return (r["days"] >= 60 and (r["pf"] or 0) >= 1.3 and -r["worst_day"] <= rep["limit"]
            and all(q["net"] > 0 for q in full))


def verdict(rep):
    rs = lambda x: ("−" if x < 0 else "") + f"₹{abs(x):,.0f}"
    rows = {r["key"]: r for r in rep["rows"]}
    a = rows["strangle"]
    if a["days"] < 30:
        return [f"Only {a['days']} days traded: too few to judge. Test more sessions."]
    lines = [f"The setup: traded {a['days']} days, {a['win_rate']}% of them profitable, net {rs(a['net'])} per lot after costs, "
             f"profit factor {a['pf']}, worst day {rs(a['worst_day'])}, worst week {rs(a['worst_week'])}, "
             f"{a['jumped']} stops filled well past the stop price."]
    if passes(rep):
        lines.append(f"It passes the bar set before testing (profit factor 1.3+, worst day per lot inside the "
                     f"{rs(rep['limit'])} daily limit, no losing quarter). Paper trade it; real money only after 4 good weeks.")
    else:
        lines.append(f"It does not pass the bar set before testing (60+ days, profit factor 1.3+, worst day per lot inside "
                     f"{rs(rep['limit'])}, no losing quarter). Paper only.")
    for k in ("straddle920", "nonoise", "hedged"):
        r = rows[k]
        lines.append(f"{NAMES[k]}: {r['days']} days, net {rs(r['net'])}, profit factor {r['pf']}, worst day {rs(r['worst_day'])}.")
    return lines


# ── Live ──────────────────────────────────────────────────────────────────────────────────────
class Desk:
    """Today's sold legs for one index on the selling paper account: the alerts already sent."""

    def __init__(self, name, store_dir, step):
        self.name, self.step, self.dir = name, step, store_dir
        self.lock = threading.Lock()
        self.day, self.sent, self.legs, self.skip = None, {}, [], None

    def _file(self, day):
        return os.path.join(self.dir, f"sell-{self.name}-{day.isoformat()}.json") if self.dir else None

    def _load(self, day):
        self.day, self.sent, self.legs, self.skip = day, {}, [], None
        f = self._file(day)
        if f and os.path.exists(f):
            try:
                with open(f) as fh:
                    d = json.load(fh)
                self.sent, self.legs, self.skip = d.get("sent", {}), d.get("legs", []), d.get("skip")
            except (OSError, ValueError):
                pass

    def _save(self):
        f = self._file(self.day)
        if f:
            os.makedirs(self.dir, exist_ok=True)
            with open(f + ".tmp", "w") as fh:
                json.dump({"sent": self.sent, "legs": self.legs, "skip": self.skip}, fh)
            os.replace(f + ".tmp", f)

    def on_bar(self, day, bars, expiry, lot, ctx, label, equity):
        """bars: today's [(m, spot, chain)]. Returns (alerts, open legs for the paper marks)."""
        with self.lock:
            if self.day != day:
                self._load(day)
            if not bars:
                return [], []
            legs, why = replay_sell(day, bars, date.fromisoformat(expiry), lot, self.step, ctx, "strangle")
            if why:
                self.skip = why
            alerts, marks = [], []
            rv = ctx.get("rv") or 12.0
            for L in legs:
                key = f"{L['kind']}@{L['in']}"
                t = self._t(day, L, lot, rv, equity, len(legs))
                if key not in self.sent:
                    if L["why"] != "open" or bars[-1][0] - L["m_in"] > 10:
                        continue                              # sold before we were watching (a restart): not chased
                    self.sent[key] = {"risk_lot": t["risk_lot"], "lots_cap": t["lots_cap"], "cap_lot": t["cap_lot"]}
                    alerts.append(self._entry(t, L, label, expiry))
                t.update(self.sent[key])
                if L["why"] == "open":
                    marks.append(dict(t, open=True, px_out=L["px_out"]))
                elif not self.sent[key].get("exit"):
                    self.sent[key]["exit"] = True
                    t.update(px_out=L["px_out"], out=L["out"], m_out=L["m_out"], why=WHY.get(L["why"], L["why"]),
                             nifty_out=L["spot_out"], net=L["net"])
                    alerts.append(self._exit(t, label))
            self.legs = legs
            self._save()
            return alerts, marks

    def _t(self, day, L, lot, rv, equity, n):
        stress = stress_lot(L["spot_in"], L["strike"], L["kind"], L["px_in"], rv, lot)
        cap = int(equity * STRESS_PCT / 100 / max(n, 1) // stress) if stress > 0 else 10 ** 6
        risk = round(L["px_in"] * (STOP_MULT - 1) * lot * (1 + 5 * STOP_SLIP) + bt.costs(L["px_in"], L["px_in"], lot))
        return {"date": day.isoformat(), "setup": SETUP_KEY[L["kind"]], "in": L["in"], "m_in": L["m_in"],
                "leg": f"SELL {L['strike']:g} {L['kind']}", "px_in": L["px_in"], "sl": L["stop"], "target": None,
                "risk_lot": risk, "side": -1, "cap_lot": round(margin_lot(L["spot_in"], lot)), "lots_cap": cap,
                "nifty_in": L["spot_in"]}

    @staticmethod
    def _entry(t, L, label, expiry):
        exp = datetime.strptime(expiry, "%Y-%m-%d").strftime("%d %b")
        return {"kind": "entry", "trade": t, "book": "selling",
                "title": f"{label} · {t['leg']} @ ₹{t['px_in']:.1f}",
                "body": f"Short strangle on a range day: sold at the {t['in']} close ({label} {L['spot_in']:,.0f}), expiry {exp}. "
                        f"Stop: buy back if the premium closes at ₹{t['sl']:.1f} or the index breaks out of the noise area on this "
                        f"side. Target open: bought back at 15:15."}

    @staticmethod
    def _exit(t, label):
        net = t["net"]
        return {"kind": "exit", "trade": t, "book": "selling",
                "title": f"{label} · {t['leg']}: {t['why']}",
                "body": f"Bought back at ₹{t['px_out']:.1f} ({label} {t['nifty_out']:,.0f}) at {t['out']}. "
                        f"{'+' if net > 0 else '−'}₹{abs(net):,} a lot after costs (sold {t['in']} at ₹{t['px_in']:.1f})."}

    def state(self, today):
        with self.lock:
            if self.day != today:
                self._load(today)
            return {"date": today.isoformat(), "legs": list(self.legs), "skip": self.skip}
