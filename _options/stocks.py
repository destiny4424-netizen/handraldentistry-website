"""Intraday stocks: Meridian's breakout picks, put through a stricter entry checklist, paper-traded as shares and
as the stock's option.

Candidates come from Meridian (`_scanner/`), which already scans every liquid F&O stock: a 15-minute close through a
key level (yesterday's / last week's high or low, daily swings), 1.5× volume, a strong candle, holding the level,
VWAP and the 15-minute Supertrend agreeing. It locks each pick into `trades-YYYY-MM-DD.json` in its data folder; the
Options Lab reads that file (read-only, same system user).

Entry is NOT on Meridian's trigger. Each pick waits for the trading desk's retest setup (retest.py, a copy of the
desk's Retest tab) on the stock's own 15-minute candles, read from Dhan once per candle:
  1. break     a candle closes beyond the level
  2. retest    within 2 hours price comes back to the level and no candle closes back through it
  3. confirm   a later candle closes beyond the retest candle's high (low, for a sell)
A close back through the level is a fake-out; no pullback within 2 hours = ran away (not chased). Only a
confirmation seen within 15 minutes of its candle closing is traded, and none after 14:45.

Then the checklist, with the retest's own entry and stop (EVERY check must pass):
  market    NIFTY's trend agrees (or is sideways and the stock is ≥ 0.5% stronger/weaker than NIFTY);
            the stock is stronger than NIFTY for a buy, weaker for a sell
  stock     on the right side of VWAP; volume ≥ 1.5× usual for the time of day; Meridian's score ≥ 60
  news      no results within 3 days, no RBI/crude/rupee headwind flag, no big-event caution, no headline against it
  chain     the stock's option chain: the biggest call wall (put wall for a sell) is not between entry and the 1.5R
            point (room to run), and today's near-the-money OI change isn't leaning against the trade
  risk      ≤ 3 open trades, ≤ 2 in one sector, no new trade after 2 losses today. The paper books then apply the
            owner's money rules: 50% of capital, 2% daily loss, size = daily loss ÷ stop; each of the 3 trade
            slots gets a third of the day's loss and of the capital (see paper.py)
Both paper books take it, and the Options Lab manages the trade itself on live prices every 30 seconds, on the
owner's rule for every trade: a fixed stop and an open target.
  shares    MIS at the live price; stop just beyond the retest's low (high), never moved; no target. Each new
            15-minute candle is read (exitread.py) and the trade is closed on the first sign the move is over (higher
            low broken, sharp reversal, rejected at the option wall, option writers building against it); else the
            fixed stop or 15:15
  options   the option Meridian picked from the stock's chain, bought and sold at its live price with the shares
"""
import json
import math
import os
import threading
from datetime import datetime, timedelta, timezone

import exitread
import paper
import retest

IST = timezone(timedelta(hours=5, minutes=30))
SETTINGS = {"min_score": 60, "min_rvol": 1.5, "max_open": 3, "max_sector": 2, "max_losses": 2,
            "late_min": 15, "room_r": 1.5, "stop_atr": 1.0, "wild_x": 2.0, "last_entry": 14 * 60 + 45, "square_off": 15 * 60 + 15}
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


def calm_stop(bars, ev, side, cfg=SETTINGS):
    """The volatility guard on a confirmed retest: {"ok", "sl", "why"}.
    - the last 4 fifteen-minute candles average `wild_x` (2) × the stock's ATR(14) or more: too wild, not taken
    - the stop goes no nearer than `stop_atr` (1) × ATR from the entry (the retest's stop if that is further), so one
      ordinary candle can't take it out; the books size on the stop, so the rupee risk stays the same"""
    sl = ev["sl"]
    a = [x for x in retest.atr(bars or []) if x] if bars else []
    if not a:
        return {"ok": True, "sl": sl}
    atr = a[-1]
    usual = a[-5] if len(a) >= 5 else atr                    # the ATR before the last hour (it rises with wild candles)
    recent = [b["h"] - b["l"] for b in bars[-4:]]
    size = sum(recent) / len(recent)
    if size >= cfg["wild_x"] * usual:
        return {"ok": False, "why": f"too volatile: the last hour's candles are {size / usual:.1f}× their usual size"}
    far = cfg["stop_atr"] * atr
    if abs(ev["entry"] - sl) < far:
        sl = ev["entry"] - side * far
    return {"ok": True, "sl": round(sl, 2), "atr": round(atr, 2)}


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
    return {"call_wall": cw, "put_wall": pw, "dce": dce, "dpe": dpe, "pcr": round(pe_t / ce_t, 2) if ce_t else None,
            "ce_oi": ce_t, "pe_oi": pe_t}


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
        out.append(_chk("Room to run (option chain)", not blocked,
                        f"{'call' if bull else 'put'} wall {wall:,.0f}, 1.5R at {t1:,.2f}" if wall else "no wall found"))
        lean = None if chain["dce"] is None else (chain["dpe"] - chain["dce"]) * (1 if bull else -1)
        out.append(_chk("Option sellers not against it", lean is not None and lean >= 0,
                        (f"today near the money: puts {chain['dpe'] / 1e3:+,.0f}k, calls {chain['dce'] / 1e3:+,.0f}k"
                         + (f", PCR {chain['pcr']}" if chain.get("pcr") else "")) if lean is not None else "OI change not known"))
    else:
        out.append(_chk("Room to run (option chain)", False, "the stock's option chain couldn't be read"))
        out.append(_chk("Option sellers not against it", False, "the stock's option chain couldn't be read"))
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

    def step(self, rows, today, now_ts, quote, chain_of, candles_of=None):
        """rows: Meridian's picks for `today`. quote(items) -> {item: price} for ("EQ", sym) and
        ("OPT", sym, expiry, strike, kind) items; chain_of(row) -> chain_view() or None; candles_of(sym) -> the stock's
        closed 15-minute candles (several sessions, oldest first) or None. Returns alerts."""
        with self.lock:
            if self.s["date"] != today:
                for b in (self.eq, self.opt):                 # anything an earlier day left open: closed at its last price
                    b.close_stale(today)
                self.s.update(date=today, seen={}, losses=0)
            alerts = []
            for row in sorted(rows, key=lambda r: r["picked_at"]):
                alerts += self._one(row, today, now_ts, quote, chain_of, candles_of)
            alerts += self._manage(now_ts, quote, chain_of, candles_of)
            self._mark(quote)
            self._save()
            return alerts

    def _one(self, row, today, now_ts, quote, chain_of, candles_of):
        """A pick waits for the desk's retest: a 15-minute close through the level, a pullback to it that holds,
        then a close beyond the pullback candle. Only then the checklist, then both books."""
        k = self.key(row)
        v = self.s["seen"].get(k)
        if v is None:
            v = self.s["seen"][k] = {"symbol": row["symbol"], "side": row["side"], "sector": row.get("sector"),
                                     "picked": hhmm_ts(row["picked_at"]), "entry": row["entry"], "sl": row["sl"],
                                     "t1": row["t1"], "t2": row["t2"], "decision": "watching", "checks": None,
                                     "option": (row.get("option") or {}).get("label"), "retest": "waiting for candles"}
        if v["decision"] != "watching":
            return []
        bull = row["side"] == "bull"
        side = 1 if bull else -1
        if _m(now_ts) >= self.cfg["last_entry"]:
            v.update(decision="not taken", why=f"no retest confirmed before {self.cfg['last_entry'] // 60}:{self.cfg['last_entry'] % 60:02d}")
            return []
        bars = candles_of(row["symbol"]) if candles_of else None
        if not bars:
            v["retest"] = "15-minute candles not read yet"
            return []
        ev = retest.best([e for e in retest.scan(bars) if e["dir"] == side])
        v["retest"] = describe(ev, bull)
        if not ev or ev["status"] != "confirmed":
            if v["checks"] is None:                           # a preview while it waits (chain read once)
                v["checks"] = checks(row, chain_of(row), self._book(), self.cfg)
            return []
        done = ev["confirm_t"] + 900                          # when the confirming candle closed
        if now_ts - done > self.cfg["late_min"] * 60:
            v.update(decision="skipped", why=f"retest confirmed at {hhmm_ts(done)}, too long before it was seen to chase")
            return []
        g = calm_stop(bars, ev, side, self.cfg)
        if not g["ok"]:
            v.update(decision="skipped", why=f"retest confirmed, but {g['why']}")
            return []
        risk = abs(ev["entry"] - g["sl"])
        plan = dict(row, entry=ev["entry"], sl=g["sl"], t1=round(ev["entry"] + side * self.cfg["room_r"] * risk, 2))
        v["checks"] = checks(plan, chain_of(row), self._book(), self.cfg)
        failed = [c["name"] for c in v["checks"] if not c["ok"]]
        if failed:
            v.update(decision="skipped", why="retest confirmed, but failed: " + ", ".join(failed))
            return []
        chain = chain_of(row)
        v["read_from"], v["oi"] = ev["confirm_t"], [(chain["ce_oi"], chain["pe_oi"]) if chain and chain.get("ce_oi") else None]
        v["row"] = {x: row.get(x) for x in ("symbol", "side", "entry", "sl", "t1", "t2", "option", "last")}
        return self._enter(k, v, row, plan, ev, today, now_ts, quote)

    def _enter(self, k, v, row, plan, ev, today, now_ts, quote):
        bull = row["side"] == "bull"
        side = 1 if bull else -1
        sym, o = row["symbol"], row.get("option") or {}
        expiring = bool(o.get("strike")) and str(o.get("expiry", ""))[:10] == today   # it would expire this afternoon
        items = [("EQ", sym)] + ([("OPT", sym, o["expiry"], o["strike"], o["kind"])] if o.get("strike") and not expiring else [])
        px = quote(items)
        eq_px = px.get(("EQ", sym)) or plan["entry"]
        sl = plan["sl"]
        if (eq_px - sl) * side <= 0:
            v.update(decision="skipped", why=f"price ₹{eq_px:,.2f} already back through the stop {sl:,.2f}")
            return []
        risk_sh = abs(eq_px - sl)                             # from the real fill; the stop stays at sl, no target
        at, m_in = hhmm_ts(now_ts), _m(now_ts) - 5
        lines, done = [], []
        t = {"date": today, "setup": "eq_long" if bull else "eq_short", "in": at, "m_in": m_in,
             "leg": f"{'BUY' if bull else 'SELL'} {sym}", "px_in": round(eq_px, 2), "sl": sl, "target": None,
             "risk_lot": round(risk_sh, 2), "side": side}
        line = self.eq.on_alert(sym, {"kind": "entry", "trade": t}, 1)
        if line:
            lines.append("Shares: " + line.replace("Paper account: ", ""))
        if self.eq.last:
            done.append(paper.action_text(self.eq.last))
        if self.eq.key(sym, t) in self.eq.s["open"]:          # bought (a refusal also returns a line)
            v["eq"] = {"key": self.eq.key(sym, t), "px_in": t["px_in"], "trade": t}
        opx = px.get(items[1]) if len(items) > 1 else None
        if opx and o.get("risk_lot") and o.get("lot"):
            m_risk = abs(row["entry"] - row["sl"]) or risk_sh  # Meridian's risk per lot was for its own stop
            scale = (risk_sh / m_risk) * (opx / o["entry"] if o.get("entry") else 1.0)
            t = {"date": today, "setup": "so_call" if o["kind"] == "CE" else "so_put", "in": at, "m_in": m_in,
                 "leg": f"BUY {sym} {o.get('label') or (str(o['strike']) + ' ' + o['kind'])}", "px_in": round(opx, 2),
                 "sl": sl, "target": None, "risk_lot": max(1, round(o["risk_lot"] * scale))}
            line = self.opt.on_alert(sym, {"kind": "entry", "trade": t}, o["lot"])
            if line:
                lines.append("Option: " + line.replace("Paper account: ", ""))
            if self.opt.last:
                done.insert(0, paper.action_text(self.opt.last))
            if self.opt.key(sym, t) in self.opt.s["open"]:
                v["opt"] = {"key": self.opt.key(sym, t), "px_in": t["px_in"], "trade": t, "expiry": o["expiry"],
                            "strike": o["strike"], "kind": o["kind"]}
        elif expiring:
            lines.append("Option: it expires today, not bought (shares only).")
        elif o.get("strike"):
            lines.append("Option: no live price, not taken.")
        if not v.get("eq") and not v.get("opt"):              # the accounts' money rules said no (capital, daily loss)
            v.update(decision="skipped", why="retest confirmed and every check passed, but the paper accounts didn't take it: "
                     + " ".join(x.replace("Paper account skipped it: ", "") for x in lines))
            return []
        v.update(decision="taken", why=f"{ev['name']} {ev['level']:,.2f} broke, retested and held; every check passed",
                 at=at, eq_px=round(eq_px, 2), entry=round(eq_px, 2), sl=sl, stop=sl)
        return [{"title": done[0], "symbol": sym, "kind": "entry",
                 "body": "\n".join(done[1:] + [f"Stop {sym} {sl:,.2f} (fixed) · Target open"]),
                 "detail": f"{v['why']}. {' '.join(lines)}"}]

    def _manage(self, now_ts, quote, chain_of=None, candles_of=None):
        """Open trades, on live prices every step: the fixed stop, or out at 15:15 (no target). And on each new
        15-minute candle the trade is read (exitread.py: higher low broken, sharp reversal, rejected at the wall,
        option writers building against it): out at once on the first sign the move is over."""
        live = [v for v in self.s["seen"].values() if v.get("decision") == "taken" and not v.get("closed")]
        if not live:
            return []
        px = quote([("EQ", v["symbol"]) for v in live])
        out, m = [], _m(now_ts)
        for v in live:
            side = 1 if v["side"] == "bull" else -1
            p = px.get(("EQ", v["symbol"]))
            if m >= self.cfg["square_off"]:
                last = p or (self.eq.s["marks"].get(v["eq"]["key"]) if v.get("eq") else None) or v["eq_px"]
                out += self._exit(v, last, "Closed at 3:15", quote, now_ts)
            elif p is None:
                continue
            elif (p - v["stop"]) * side <= 0:
                out += self._exit(v, p, "Stop hit", quote, now_ts)
            elif candles_of and (r := self._read(v, chain_of, candles_of)):
                out += self._exit(v, p, f"{exitread.WORDS[r['why']]}: {r['text']}", quote, now_ts)
        return out

    def _read(self, v, chain_of, candles_of):
        """Read an open trade once per new 15-minute candle since its entry candle."""
        if "read_from" not in v:
            return None
        bars = [b for b in (candles_of(v["symbol"]) or []) if b["t"] >= v["read_from"]]
        if len(bars) < 2 or bars[-1]["t"] == v.get("read_t"):
            return None
        v["read_t"] = bars[-1]["t"]
        side = 1 if v["side"] == "bull" else -1
        chain = chain_of(v["row"]) if chain_of and v.get("row") else None
        v.setdefault("oi", []).append((chain["ce_oi"], chain["pe_oi"]) if chain and chain.get("ce_oi") else None)
        closes = [b["c"] for b in bars]
        risk = abs(v["eq_px"] - v["sl"])
        buf = 0.25 * risk
        wall = (chain or {}).get("call_wall" if side > 0 else "put_wall")
        if wall is None or (wall - v["eq_px"]) * side <= buf:
            wall = None                                       # nothing in the way
        oi = v["oi"] if len(v["oi"]) == len(closes) else None # a missed candle: OI can't be lined up, so not used
        r = exitread.read(closes, side, risk, oi=oi, wall=wall, buf=buf, sizes=[b["h"] - b["l"] for b in bars])
        if r:
            v["read"] = r["text"]
        return r

    def _exit(self, v, px, why, quote, now_ts):
        v.update(closed=True, exit=round(px, 2), status=why)
        sym, lines, pnl_total, done = v["symbol"], [], 0, []
        now_s = datetime.fromtimestamp(now_ts, IST)
        if v.get("eq"):
            t = dict(v["eq"]["trade"], px_out=round(px, 2), out=now_s.strftime("%H:%M"), m_out=now_s.hour * 60 + now_s.minute,
                     why=why)
            line = self.eq.on_alert(sym, {"kind": "exit", "trade": t}, 1)
            if line:
                lines.append("Shares: " + line.replace("Paper account: ", ""))
            if self.eq.last:
                done.append(paper.action_text(self.eq.last))
                pnl_total += self.eq.last["pnl"]
        o = v.get("opt")
        if o:
            item = ("OPT", sym, o["expiry"], o["strike"], o["kind"])
            opx = quote([item]).get(item) or self.opt.s["marks"].get(o["key"]) or o["px_in"]
            t = dict(o["trade"], px_out=round(opx, 2), out=now_s.strftime("%H:%M"), m_out=now_s.hour * 60 + now_s.minute, why=why)
            line = self.opt.on_alert(sym, {"kind": "exit", "trade": t}, 1)
            if line:
                lines.append("Option: " + line.replace("Paper account: ", ""))
            if self.opt.last:
                done.insert(0, paper.action_text(self.opt.last))
                pnl_total += self.opt.last["pnl"]
        if pnl_total < 0:
            self.s["losses"] += 1
        v["result"] = round(pnl_total)
        if not done:
            return [{"title": f"{sym}: closed ({why})", "symbol": sym, "kind": "exit", "body": "", "detail": " ".join(lines)}]
        return [{"title": done[0], "symbol": sym, "kind": "exit",
                 "body": "\n".join(done[1:] + [f"{why} · total {paper.money(pnl_total)}" if len(done) > 1 else why]),
                 "detail": f"{sym} {why} @ ₹{px:,.2f}. " + " ".join(lines)}]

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


def describe(ev, bull):
    """The retest state of a pick in a few words, for the Stocks tab."""
    if not ev:
        return "no break of a key level yet today"
    hm = lambda t: hhmm_ts(t + 900)
    lv = f"{ev['name']} {ev['level']:,.2f}"
    st = ev["status"]
    if st == "confirmed":
        return f"{lv}: broke {hm(ev['break_t'])}, retested {hm(ev['retest_t'])}, confirmed {hm(ev['confirm_t'])}"
    if st == "retesting":
        return f"{lv}: broke {hm(ev['break_t'])}, back at the level {hm(ev['retest_t'])}; waiting for a close beyond that candle"
    if st == "waiting":
        return f"{lv}: broke {hm(ev['break_t'])}; waiting for price to come back to the level"
    if st == "fake-out":
        return f"{lv}: broke {hm(ev['break_t'])} but closed back through it {hm(ev['fail_t'])} (fake-out)"
    return f"{lv}: broke {hm(ev['break_t'])} and ran away without a retest (not chased)"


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
        {"symbol": "SBIN", "side": "bull", "picked_at": at(9, 30), "score": 70, "sector": "PSU Banks", "entry": 801.5,
         "sl": 796.0, "t1": 808.0, "t2": 818.0, "status": "Triggered", "triggered_at": at(9, 35), "t1_at": None,
         "exit_at": None, "exit": None, "option": {"kind": "CE", "strike": 800, "expiry": "2026-12-29", "lot": 750,
                                                   "entry": 14.0, "risk_lot": 2600, "label": "29 DEC 800 CE"},
         "card": card(vwap=798.0, rs=0.9)},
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


# Demo 15-minute candles: TATAMOTORS breaks 740 at 9:45, comes back to it at 10:00 and confirms at 10:15;
# HDFCBANK does the same at 1,710 (its chain then blocks it); INFY breaks below 1,845 at 11:00 and runs on with no
# pullback (still waiting at noon; after 2 hours it would be "ran away").
DEMO_LEVELS = {"TATAMOTORS": (740.0, 1, 2, True), "HDFCBANK": (1710.0, 1, 3, True), "INFY": (1845.0, -1, 7, False),
               "SBIN": (800.0, 1, 0, True)}


def demo_candles(sym, today, until_ts, spec=None):
    """Six quiet sessions whose high (low, for a sell) is the level, then today's break at candle k0, back to the level
    on the next candle and (if confirm) a close beyond that candle on the one after. Only candles closed by until_ts.
    spec = (level, side, k0, confirm); default: DEMO_LEVELS[sym]."""
    spec = spec or DEMO_LEVELS.get(sym)
    if not spec:
        return None
    L, side, k0, confirm = spec
    day0 = datetime.strptime(today, "%Y-%m-%d").replace(hour=9, minute=15, tzinfo=IST)
    days, d = [], day0 - timedelta(days=1)
    while len(days) < 6:
        if d.weekday() < 5:
            days.append(d)
        d -= timedelta(days=1)
    w = L * 0.0025                                     # a candle's range
    inner = L - side * 3 * w                           # where the quiet days trade
    bars = []
    for d in reversed(days):
        for k in range(25):
            c = inner + side * (0.6 * w if k % 2 else -0.6 * w)
            h, lo = (L if k == 12 else c + w * 0.5, c - w * 0.5) if side == 1 else (c + w * 0.5, L if k == 12 else c - w * 0.5)
            bars.append({"t": int((d + timedelta(minutes=15 * k)).timestamp()), "o": c, "h": max(h, c), "l": min(lo, c), "c": c, "v": 1000})
    path = {k0: (inner, L + side * 1.2 * w, inner, L + side * w)}            # break: closes beyond the level
    if confirm:                                        # back to the level, then a close beyond that candle
        path[k0 + 1] = (L + side * w, L + side * 1.3 * w, L + side * 0.02 * w, L + side * 0.7 * w)
        path[k0 + 2] = (L + side * 0.7 * w, L + side * 2.2 * w, L + side * 0.5 * w, L + side * 2.0 * w)   # confirmed
    for k in range(25):
        t = int((day0 + timedelta(minutes=15 * k)).timestamp())
        if t + 900 > until_ts:
            break
        if k < k0:
            o, h, lo, c = inner, inner + 0.5 * w, inner - 0.5 * w, inner
        elif k in path:
            o, h, lo, c = path[k]
        else:
            c = L + side * (2.0 + 0.3 * (k - k0 - 2)) * w if confirm else L + side * (1.0 + 0.4 * (k - k0)) * w
            o = c - side * 0.2 * w
            h, lo = max(o, c) + 0.3 * w, min(o, c) - 0.3 * w
        bars.append({"t": t, "o": o, "h": max(o, h, lo, c), "l": min(o, h, lo, c), "c": c, "v": 3000})   # either way round
    return bars
