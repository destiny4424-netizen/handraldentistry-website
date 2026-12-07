"""Intraday stocks: Meridian's breakout picks, put through a stricter entry checklist, paper-traded as shares and
as the stock's option.

Candidates come from Meridian (`_scanner/`), which already scans every liquid F&O stock: a 15-minute close through a
key level (yesterday's / last week's high or low, daily swings), 1.5× volume, a strong candle, holding the level,
VWAP and the 15-minute Supertrend agreeing. It locks each pick into `trades-YYYY-MM-DD.json` in its data folder and
follows it candle by candle (trigger, T1 with half booked and the stop to cost, T2, stop, momentum exits, 3:15). The
Options Lab reads that file (read-only, same system user), so there is one scanner and no extra Dhan load.

A pick is traded only when it triggers and EVERY check passes:
  market    NIFTY's trend agrees (or is sideways and the stock is ≥ 0.5% stronger/weaker than NIFTY);
            the stock is stronger than NIFTY for a buy, weaker for a sell
  stock     on the right side of VWAP; volume ≥ 1.5× usual for the time of day; Meridian's score ≥ 60
  news      no results within 3 days, no RBI/crude/rupee headwind flag, no big-event caution, no headline against it
  chain     the stock's option chain: the biggest call wall (put wall for a sell) is not between entry and T1, and
            today's near-the-money OI change isn't leaning against the trade (puts written ≥ calls written for a buy)
  risk      reward to T2 ≥ 3 × risk (the owner's 1:3); ≤ 3 open trades, ≤ 2 in one sector, no new trade after 2 losses
            today. The paper books then apply the owner's money rules: 50% of capital, 2% daily loss, size = the daily
            loss left ÷ the stop (see paper.py)
Then both paper books take it:
  shares    MIS: entry at the live price when the trigger is seen (never better than Meridian's entry); the full
            position is held to Meridian's exit (T2, the stop - moved to cost at T1 -, a momentum exit or 3:15)
  options   the option Meridian picked from the stock's chain, bought at the live price, sold in full at the live
            price when Meridian exits
"""
import json
import math
import os
import threading
from datetime import datetime, timedelta, timezone

import paper

IST = timezone(timedelta(hours=5, minutes=30))
SETTINGS = {"min_score": 60, "min_rr": 3.0, "min_rvol": 1.5, "max_open": 3, "max_sector": 2, "max_losses": 2,
            "late_min": 15}
TRIGGERED = ("Triggered", "T1 hit")


def equity_costs(buy, sell, qty):
    """₹ round-trip costs of an intraday (MIS) equity trade: brokerage ₹20 or 0.03% an order (lower), STT 0.025% on the
    sell, exchange 0.00297%, SEBI ₹10 a crore, GST 18% on those charges, stamp 0.003% on the buy, and 0.02% slippage
    each side."""
    tb, ts = buy * qty, sell * qty
    brok = min(20.0, 0.0003 * tb) + min(20.0, 0.0003 * ts)
    exch = 0.0000297 * (tb + ts)
    sebi = 1e-6 * (tb + ts)
    return round(brok + 0.00025 * ts + exch + sebi + 0.18 * (brok + exch + sebi) + 0.00003 * tb + 0.0002 * (tb + ts), 2)


def hhmm_ts(ts):
    return datetime.fromtimestamp(ts, IST).strftime("%H:%M")


def chain_view(data, spot, near=5):
    """Walls and today's OI tilt from a Dhan option chain (`data` of /optionchain) of one stock."""
    rows = []
    for k, r in ((data or {}).get("oc") or {}).items():
        try:
            k = float(k)
        except ValueError:
            continue
        ce, pe = (r or {}).get("ce") or {}, (r or {}).get("pe") or {}
        rows.append((k, float(ce.get("oi") or 0), float(pe.get("oi") or 0),
                     ce.get("previous_oi"), pe.get("previous_oi")))
    if not rows or not spot:
        return None
    rows.sort()
    above = [r for r in rows if r[0] > spot]
    below = [r for r in rows if r[0] < spot]
    cw = max(above, key=lambda r: r[1])[0] if above and max(r[1] for r in above) > 0 else None
    pw = max(below, key=lambda r: r[2])[0] if below and max(r[2] for r in below) > 0 else None
    i = min(range(len(rows)), key=lambda j: abs(rows[j][0] - spot))
    band = rows[max(0, i - near):i + near + 1]
    have = all(r[3] is not None and r[4] is not None for r in band)
    dce = sum(r[1] - float(r[3]) for r in band) if have else None
    dpe = sum(r[2] - float(r[4]) for r in band) if have else None
    ce_t, pe_t = sum(r[1] for r in band), sum(r[2] for r in band)
    return {"call_wall": cw, "put_wall": pw, "dce": dce, "dpe": dpe, "pcr": round(pe_t / ce_t, 2) if ce_t else None}


def _chk(name, ok, detail):
    return {"name": name, "ok": bool(ok), "detail": detail}


def checks(row, chain, book, cfg=None):
    """The entry checklist for one Meridian pick. chain: chain_view() or None; book: {"open", "sectors", "losses"}."""
    cfg = dict(SETTINGS, **(cfg or {}))
    card = row.get("card") or {}
    bull = row["side"] == "bull"
    entry, sl, t1 = row["entry"], row["sl"], row["t1"]
    risk = abs(entry - sl) or 1e-9
    mk, rs, rvol = card.get("market"), card.get("rs"), card.get("rvol")
    score = row.get("score") if row.get("score") is not None else card.get("score")
    out = [
        _chk("Market agrees", mk == "with" or (mk == "neutral" and rs is not None and (rs >= 0.5 if bull else rs <= -0.5)),
             f"NIFTY trend {'with the trade' if mk == 'with' else 'against it' if mk == 'against' else 'sideways' if mk == 'neutral' else 'not known'}"),
        _chk("Stronger than NIFTY" if bull else "Weaker than NIFTY", rs is not None and (rs > 0 if bull else rs < 0),
             f"{rs:+.2f}% vs NIFTY today" if rs is not None else "not known"),
        _chk("Right side of VWAP", card.get("vwap_ok") is True,
             f"VWAP {card['vwap']:,.2f}" if card.get("vwap") else "not known"),
        _chk(f"Volume {cfg['min_rvol']}× usual", rvol is not None and rvol >= cfg["min_rvol"],
             f"{rvol:.1f}× the usual for this time" if rvol is not None else "not known"),
        _chk(f"Quality score ≥ {cfg['min_score']}", score is not None and score >= cfg["min_score"],
             f"Meridian score {score}" if score is not None else "not known"),
    ]
    bad = [f["text"] for f in card.get("flags") or [] if not f.get("ok")]
    out.append(_chk("No results or event headwind", not bad, "; ".join(bad) or "none"))
    out.append(_chk("No big-event warning", not card.get("caution"), card.get("caution") or "none"))
    against = [n.get("title", "") for n in card.get("news") or [] if n.get("tone") == ("bad" if bull else "good")]
    out.append(_chk("No headline against the trade", not against, "; ".join(t[:90] for t in against) or "none in the last 3 days"))
    if chain:
        wall = chain["call_wall"] if bull else chain["put_wall"]
        blocked = wall is not None and ((entry < wall < t1) if bull else (t1 < wall < entry))
        out.append(_chk("Room to T1 (option chain)", not blocked,
                        f"{'call' if bull else 'put'} wall {wall:,.0f}, T1 {t1:,.2f}" if wall else "no wall found"))
        lean = None if chain["dce"] is None else (chain["dpe"] - chain["dce"]) * (1 if bull else -1)
        out.append(_chk("Option sellers not against it", lean is not None and lean >= 0,
                        (f"today near the money: puts {chain['dpe'] / 1e3:+,.0f}k, calls {chain['dce'] / 1e3:+,.0f}k"
                         + (f", PCR {chain['pcr']}" if chain.get("pcr") else "")) if lean is not None else "OI change not known"))
    else:
        out.append(_chk("Room to T1 (option chain)", False, "the stock's option chain couldn't be read"))
        out.append(_chk("Option sellers not against it", False, "the stock's option chain couldn't be read"))
    t2 = row["t2"]
    plan_rr = abs(t2 - entry) / risk                       # the owner's 1:3 rule, on the plan's prices (Meridian's T2)
    per = equity_costs(entry, t2, 1000) / 1000 if bull else equity_costs(t2, entry, 1000) / 1000
    net_rr = (abs(t2 - entry) - per) / risk
    out.append(_chk(f"Reward ≥ {cfg['min_rr']:g}× risk (to T2)", plan_rr >= cfg["min_rr"] * 0.99,
                    f"1 : {plan_rr:.2f} to T2 {t2:,.2f} (1 : {net_rr:.2f} after costs)"))
    sec = row.get("sector") or card.get("sector")
    room = (book["open"] < cfg["max_open"] and book["sectors"].get(sec, 0) < cfg["max_sector"]
            and book["losses"] < cfg["max_losses"])
    out.append(_chk("Room in the book", room,
                    f"{book['open']} open (max {cfg['max_open']}), {book['sectors'].get(sec, 0)} in {sec or 'its sector'} "
                    f"(max {cfg['max_sector']}), {book['losses']} losses today (stop at {cfg['max_losses']})"))
    return out


class Engine:
    """Follows Meridian's picks for the day and trades the two paper books."""

    def __init__(self, path, eq_book, opt_book, cfg=None):
        self.path, self.eq, self.opt = path, eq_book, opt_book
        self.cfg = dict(SETTINGS, **(cfg or {}))
        self.lock = threading.Lock()
        self.s = {}
        if path:                                              # None: kept in memory only (the demo)
            try:
                self.s = json.load(open(path))
            except (OSError, ValueError):
                self.s = {}
        self.s.setdefault("date", None)
        self.s.setdefault("seen", {})
        self.s.setdefault("losses", 0)

    def _save(self):
        if not self.path:
            return
        tmp = self.path + ".tmp"
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        with open(tmp, "w") as f:
            json.dump(self.s, f)
        os.replace(tmp, self.path)

    @staticmethod
    def key(row):
        return f"{row['symbol']}|{row['side']}|{int(row['picked_at'])}"

    def _book(self):
        taken = [v for v in self.s["seen"].values() if v.get("decision") == "taken" and not v.get("closed")]
        sectors = {}
        for v in taken:
            sectors[v.get("sector")] = sectors.get(v.get("sector"), 0) + 1
        return {"open": len(taken), "sectors": sectors, "losses": self.s["losses"]}

    def step(self, rows, today, now_ts, quote, chain_of):
        """rows: Meridian's trades for `today`. quote(items) -> {item: price} for ("EQ", sym) and
        ("OPT", sym, expiry, strike, kind) items; chain_of(row) -> chain_view() or None. Returns alerts."""
        with self.lock:
            if self.s["date"] != today:
                self.s.update(date=today, seen={}, losses=0)
            alerts = []
            for row in sorted(rows, key=lambda r: r["picked_at"]):
                alerts += self._one(row, today, now_ts, quote, chain_of)
            self._mark(quote)
            self._save()
            return alerts

    def _one(self, row, today, now_ts, quote, chain_of):
        k = self.key(row)
        v = self.s["seen"].get(k)
        trig = row.get("triggered_at")
        if v is None:
            v = self.s["seen"][k] = {"symbol": row["symbol"], "side": row["side"], "sector": row.get("sector"),
                                     "picked": hhmm_ts(row["picked_at"]), "entry": row["entry"], "sl": row["sl"],
                                     "t1": row["t1"], "t2": row["t2"], "decision": "watching", "checks": None,
                                     "option": (row.get("option") or {}).get("label")}
            if trig and now_ts - trig > self.cfg["late_min"] * 60:
                v.update(decision="skipped", why="seen after it had triggered (more than 15 minutes ago)")
        if v["decision"] == "watching":
            if trig and row.get("exit_at"):
                v.update(decision="skipped", why="it triggered and finished before it was seen")
                return []
            if trig:
                chain = chain_of(row)
                v["checks"] = checks(row, chain, self._book(), self.cfg)
                failed = [c["name"] for c in v["checks"] if not c["ok"]]
                if failed:
                    v.update(decision="skipped", why="failed: " + ", ".join(failed))
                    return []
                return self._enter(k, v, row, today, now_ts, quote)
            if row.get("exit_at") or row.get("status", "").startswith(("Cancelled", "Not triggered")):
                v.update(decision="not triggered", why=row.get("status"))
            elif v["checks"] is None:                         # a preview while it waits (chain read once)
                v["checks"] = checks(row, chain_of(row), self._book(), self.cfg)
            return []
        if v["decision"] != "taken" or v.get("closed"):
            return []
        out = []
        if row.get("t1_at") and not v.get("t1_done"):
            v["t1_done"] = True
            o = v.get("opt")
            if o:
                o["t1_px"] = quote([("OPT", row["symbol"], o["expiry"], o["strike"], o["kind"])]).get(
                    ("OPT", row["symbol"], o["expiry"], o["strike"], o["kind"]))
            out.append({"title": f"{row['symbol']}: stop moved to cost ₹{v.get('eq_px') or row['entry']:,.2f}",
                        "symbol": row["symbol"], "body": f"T1 {row['t1']:,.2f} reached. Holding for target {row['t2']:,.2f}.",
                        "detail": "Stop moved to cost; the full position is held for T2 (the 1:3 target) or Meridian's exit."})
        if row.get("exit_at") and row.get("exit") is not None:
            out += self._exit(k, v, row, quote)
        return out

    def _enter(self, k, v, row, today, now_ts, quote):
        bull = row["side"] == "bull"
        sym, o = row["symbol"], row.get("option") or {}
        items = [("EQ", sym)] + ([("OPT", sym, o["expiry"], o["strike"], o["kind"])] if o.get("strike") else [])
        px = quote(items)
        live = px.get(("EQ", sym))
        if live and ((live >= row["t1"]) if bull else (live <= row["t1"])):
            v.update(decision="skipped", why=f"already past T1 when seen (₹{live:,.2f})")
            return []
        eq_px = max(live, row["entry"]) if (bull and live) else min(live, row["entry"]) if live else row["entry"]
        at = hhmm_ts(row["triggered_at"])
        lines, done = [], []
        risk_sh = abs(eq_px - row["sl"])
        rr = round(abs(row["t2"] - eq_px) / risk_sh, 2) if risk_sh else None   # at the real fill, to T2
        if risk_sh > 0:
            t = {"date": today, "setup": "eq_long" if bull else "eq_short", "in": at, "m_in": _m(row["triggered_at"]) - 5,
                 "leg": f"{'BUY' if bull else 'SELL'} {sym}", "px_in": round(eq_px, 2), "sl": row["sl"], "target": row["t2"],
                 "risk_lot": round(risk_sh, 2), "side": 1 if bull else -1, "rr": rr}
            line = self.eq.on_alert(sym, {"kind": "entry", "trade": t}, 1)
            if line:
                lines.append("Shares: " + line.replace("Paper account: ", ""))
            if self.eq.last:
                done.append(paper.action_text(self.eq.last))
            if self.eq.key(sym, t) in self.eq.s["open"]:      # bought (a refusal also returns a line)
                v["eq"] = {"key": self.eq.key(sym, t), "px_in": t["px_in"], "trade": t}
        opx = px.get(items[1]) if len(items) > 1 else None
        if opx and o.get("risk_lot") and o.get("lot"):
            scale = opx / o["entry"] if o.get("entry") else 1.0
            t = {"date": today, "setup": "so_call" if o["kind"] == "CE" else "so_put", "in": at, "m_in": _m(row["triggered_at"]) - 5,
                 "leg": f"BUY {sym} {o.get('label') or (str(o['strike']) + ' ' + o['kind'])}", "px_in": round(opx, 2),
                 "sl": row["sl"], "target": row["t2"], "risk_lot": round(o["risk_lot"] * scale), "rr": rr}
            line = self.opt.on_alert(sym, {"kind": "entry", "trade": t}, o["lot"])
            if line:
                lines.append("Option: " + line.replace("Paper account: ", ""))
            if self.opt.last:
                done.insert(0, paper.action_text(self.opt.last))
            if self.opt.key(sym, t) in self.opt.s["open"]:
                v["opt"] = {"key": self.opt.key(sym, t), "px_in": t["px_in"], "trade": t, "expiry": o["expiry"],
                            "strike": o["strike"], "kind": o["kind"]}
        elif o.get("strike"):
            lines.append("Option: no live price, not taken.")
        if not v.get("eq") and not v.get("opt"):              # the accounts' money rules said no (capital, daily loss, 1:3)
            v.update(decision="skipped", why="every check passed, but the paper accounts didn't take it: "
                     + " ".join(x.replace("Paper account skipped it: ", "") for x in lines))
            return []
        v.update(decision="taken", why="every check passed", at=at, eq_px=round(eq_px, 2))
        return [{"title": done[0], "symbol": sym, "kind": "entry",
                 "body": "\n".join(done[1:] + [f"Stop {sym} {row['sl']:,.2f} · Target {row['t2']:,.2f}"]),
                 "detail": f"Meridian breakout{' after a retest' if row.get('retest') else ''}, all {len(v['checks'])} checks "
                           f"passed. Stop {row['sl']:,.2f}, T1 {row['t1']:,.2f}, T2 {row['t2']:,.2f}. " + " ".join(lines)}]

    def _exit(self, k, v, row, quote):
        v["closed"] = True
        sym, lines, pnl_total, done = row["symbol"], [], 0, []
        if v.get("eq"):
            px = row["exit"]                                  # the full position at Meridian's exit (no half at T1: 1:3)
            t = dict(v["eq"]["trade"], px_out=round(px, 2), out=hhmm_ts(row["exit_at"]), m_out=_m(row["exit_at"]),
                     why=row.get("status") or "exit")
            line = self.eq.on_alert(sym, {"kind": "exit", "trade": t}, 1)
            if line:
                lines.append("Shares: " + line.replace("Paper account: ", ""))
            if self.eq.last:
                done.append(paper.action_text(self.eq.last))
                pnl_total += self.eq.s["closed"][0]["pnl"] if self.eq.s["closed"] else 0
        o = v.get("opt")
        if o:
            item = ("OPT", sym, o["expiry"], o["strike"], o["kind"])
            now_px = quote([item]).get(item) or self.opt.s["marks"].get(o["key"]) or o["px_in"]
            px = now_px
            t = dict(o["trade"], px_out=round(px, 2), out=hhmm_ts(row["exit_at"]), m_out=_m(row["exit_at"]),
                     why=row.get("status") or "exit")
            line = self.opt.on_alert(sym, {"kind": "exit", "trade": t}, 1)
            if line:
                lines.append("Option: " + line.replace("Paper account: ", ""))
            if self.opt.last:
                done.insert(0, paper.action_text(self.opt.last))
                pnl_total += self.opt.s["closed"][0]["pnl"] if self.opt.s["closed"] else 0
        if pnl_total < 0:
            self.s["losses"] += 1
        v["result"] = round(pnl_total)
        why = row.get("status") or "exit"
        if not done:
            return [{"title": f"{sym}: closed ({why})", "symbol": sym, "kind": "exit", "body": "", "detail": " ".join(lines)}]
        return [{"title": done[0], "symbol": sym, "kind": "exit",
                 "body": "\n".join(done[1:] + [f"{why[:1].upper()}{why[1:]} · total {paper.money(pnl_total)}" if len(done) > 1
                                                else f"{why[:1].upper()}{why[1:]}"]),
                 "detail": f"{sym} {why} @ ₹{row['exit']:,.2f}. " + " ".join(lines)}]

    def _mark(self, quote):
        """Latest prices of the open positions in both books."""
        items, keys = [], []
        for v in self.s["seen"].values():
            if v.get("decision") != "taken" or v.get("closed"):
                continue
            if v.get("eq"):
                items.append(("EQ", v["symbol"]))
                keys.append((self.eq, v["eq"]["key"], ("EQ", v["symbol"])))
            if v.get("opt"):
                o = v["opt"]
                it = ("OPT", v["symbol"], o["expiry"], o["strike"], o["kind"])
                items.append(it)
                keys.append((self.opt, o["key"], it))
        if not items:
            return
        px = quote(items)
        for book, key, it in keys:
            if px.get(it) and key in book.s["open"]:
                with book.lock:
                    book.s["marks"][key] = px[it]
                    book._save()

    def view(self):
        with self.lock:
            rows = sorted(self.s["seen"].values(), key=lambda v: v.get("picked") or "", reverse=True)
            return {"date": self.s["date"], "losses": self.s["losses"], "candidates": rows, "settings": self.cfg}


def _m(ts):
    d = datetime.fromtimestamp(ts, IST)
    return d.hour * 60 + d.minute


def read_meridian(folder, day):
    """Meridian's locked intraday picks for `day` (YYYY-MM-DD), or [] if there are none (yet)."""
    try:
        with open(os.path.join(folder, f"trades-{day}.json"), encoding="utf-8") as f:
            rows = json.load(f)
        return [r for r in rows if isinstance(r, dict) and r.get("symbol") and r.get("entry") and r.get("sl")]
    except (OSError, ValueError):
        return []


def demo_rows(today, now_ts):
    """Made-up Meridian picks for the demo server: one taken (T1 hit), one skipped by the chain, one waiting."""
    base = datetime.strptime(today, "%Y-%m-%d").replace(tzinfo=IST)
    at = lambda h, m: (base + timedelta(hours=h, minutes=m)).timestamp()
    card = lambda **kw: dict({"market": "with", "rs": 0.8, "vwap_ok": True, "vwap": 0, "rvol": 2.1, "flags": [], "news": []}, **kw)
    return [
        {"symbol": "TATAMOTORS", "side": "bull", "picked_at": at(9, 45), "score": 72, "sector": "Auto", "entry": 742.5,
         "sl": 736.0, "t1": 754.0, "t2": 764.5, "status": "T1 hit · stop moved to cost", "triggered_at": at(9, 55),
         "t1_at": at(10, 40), "exit_at": None, "exit": None,
         "option": {"kind": "CE", "strike": 740, "expiry": "2026-12-29", "lot": 550, "entry": 18.4, "risk_lot": 2200,
                    "label": "29 DEC 740 CE"}, "card": card(vwap=739.1)},
        {"symbol": "HDFCBANK", "side": "bull", "picked_at": at(10, 0), "score": 66, "sector": "Banks", "entry": 1712.0,
         "sl": 1701.0, "t1": 1729.0, "t2": 1740.0, "status": "Triggered", "triggered_at": at(10, 20), "t1_at": None,
         "exit_at": None, "exit": None, "option": {"kind": "CE", "strike": 1710, "expiry": "2026-12-29", "lot": 550,
                                                   "entry": 22.0, "risk_lot": 2900, "label": "29 DEC 1710 CE"},
         "card": card(vwap=1706.0, rs=0.4)},
        {"symbol": "INFY", "side": "bear", "picked_at": at(11, 15), "score": 64, "sector": "IT", "entry": 1838.0,
         "sl": 1849.0, "t1": 1820.0, "t2": 1800.0, "status": "Waiting for trigger", "triggered_at": None, "t1_at": None,
         "exit_at": None, "exit": None, "option": {"kind": "PE", "strike": 1840, "expiry": "2026-12-29", "lot": 400,
                                                   "entry": 25.0, "risk_lot": 2400, "label": "29 DEC 1840 PE"},
         "card": card(market="with", rs=-0.6, vwap=1843.0, rvol=1.7)},
    ]


def as_of(rows, ts):
    """Meridian's rows as they looked at time ts (for the demo replay): later events not yet happened."""
    out = []
    for r in rows:
        if r["picked_at"] > ts:
            continue
        r = dict(r)
        for k in ("triggered_at", "t1_at", "exit_at"):
            if r.get(k) and r[k] > ts:
                r[k] = None
        if not r.get("exit_at"):
            r["exit"] = None
        r["status"] = ("Waiting for trigger" if not r.get("triggered_at") else "T1 hit · stop moved to cost" if r.get("t1_at")
                       else "Triggered") if not r.get("exit_at") else r["status"]
        out.append(r)
    return out


def demo_chain(row):
    """Demo chains: room to T1 for TATAMOTORS and INFY, a call wall right below T1 for HDFCBANK."""
    if row["symbol"] == "HDFCBANK":
        return {"call_wall": 1720.0, "put_wall": 1680.0, "dce": 4.1e5, "dpe": 2.2e5, "pcr": 0.8}
    bull = row["side"] == "bull"
    return {"call_wall": row["t2"] + 20 if bull else row["entry"] + 40, "put_wall": row["entry"] - 40 if bull else row["t2"] - 20,
            "dce": 1.0e5 if bull else 3.0e5, "dpe": 3.0e5 if bull else 1.0e5, "pcr": 1.2 if bull else 0.7}
