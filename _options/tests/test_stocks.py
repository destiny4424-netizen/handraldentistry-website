"""Intraday stocks: the entry checklist, both paper books and Meridian's picks.
    cd _options && python3 -m unittest discover tests
"""
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import paper  # noqa: E402
import stocks  # noqa: E402

DAY = "2026-12-07"
T0 = datetime(2026, 12, 7, 9, 0, tzinfo=stocks.IST)


def at(h, m):
    return datetime(2026, 12, 7, h, m, tzinfo=stocks.IST).timestamp()


def row(symbol="TATAMOTORS", side="bull", entry=742.5, sl=736.0, t1=754.0, t2=764.5, picked=(9, 45), **kw):
    r = {"symbol": symbol, "side": side, "picked_at": at(*picked), "score": 72, "sector": kw.pop("sector", "Auto"),
         "entry": entry, "sl": sl, "t1": t1, "t2": t2, "status": "Waiting for trigger", "triggered_at": None,
         "t1_at": None, "exit_at": None, "exit": None,
         "option": {"kind": "CE" if side == "bull" else "PE", "strike": round(entry / 10) * 10, "expiry": "2026-12-29",
                    "lot": 550, "entry": 18.0, "risk_lot": 2200, "label": "29 DEC CE"},
         "card": {"market": "with", "rs": 0.8 if side == "bull" else -0.8, "vwap_ok": True, "vwap": entry - 3,
                  "rvol": 2.0, "flags": [], "news": []}}
    r.update(kw)
    return r


ROOM = {"call_wall": 800.0, "put_wall": 700.0, "dce": 1e5, "dpe": 3e5, "pcr": 1.2}
BOOK = {"open": 0, "sectors": {}, "losses": 0}


def books(tmp):
    now = lambda: T0
    eq = paper.Paper(os.path.join(tmp, "eq.json"), now=now, defaults={"capital": 1e6, "max_lots": 100000, "indices": []},
                     fee_fn=stocks.equity_costs, margin=True, leverage=5.0, accept_all=True, unit="share", slots=3)
    so = paper.Paper(os.path.join(tmp, "so.json"), now=now, defaults={"capital": 1e6, "max_lots": 10, "indices": []}, accept_all=True,
                     slots=3)
    return eq, so


class Costs(unittest.TestCase):
    def test_equity_costs(self):
        c = stocks.equity_costs(500, 505, 1000)               # ₹5 lakh each way
        self.assertGreater(c, 40 * 1.18)                       # at least brokerage
        self.assertLess(c, 0.001 * 1_005_000)                  # under 0.1% of turnover
        small = stocks.equity_costs(100, 101, 10)              # tiny order: 0.03% beats ₹20
        self.assertLess(small, 2)


class ChainView(unittest.TestCase):
    def test_walls_and_tilt(self):
        oc = {f"{k:.6f}": {"ce": {"oi": oi_c, "previous_oi": oi_c - dc}, "pe": {"oi": oi_p, "previous_oi": oi_p - dp}}
              for k, oi_c, oi_p, dc, dp in ((720, 100, 900, 0, 50), (740, 300, 400, 10, 60), (760, 800, 200, 40, 5), (780, 500, 50, 5, 0))}
        v = stocks.chain_view({"oc": oc}, 745)
        self.assertEqual((v["call_wall"], v["put_wall"]), (760.0, 720.0))
        self.assertEqual((v["dce"], v["dpe"]), (55, 115))


class Checklist(unittest.TestCase):
    def names_failed(self, r, chain=ROOM, book=BOOK):
        return [c["name"] for c in stocks.checks(r, chain, book) if not c["ok"]]

    def test_good_pick_passes(self):
        self.assertEqual(self.names_failed(row()), [])
        self.assertEqual(self.names_failed(row(side="bear", entry=742.5, sl=749.0, t1=731.0, t2=723.0),
                                           {"call_wall": 800.0, "put_wall": 700.0, "dce": 3e5, "dpe": 1e5, "pcr": 0.7}), [])

    def test_each_rule(self):
        def card(**kw):
            r = row()
            r["card"] = dict(r["card"], **kw)
            return r
        self.assertIn("Market agrees", self.names_failed(card(market="against")))
        self.assertEqual(self.names_failed(card(market="neutral", rs=0.6)), [])           # sideways but clearly stronger
        self.assertIn("Stronger than NIFTY", self.names_failed(card(rs=-0.2)))
        self.assertIn("Right side of VWAP", self.names_failed(card(vwap_ok=False)))
        self.assertIn("Volume 1.5× usual", self.names_failed(card(rvol=1.2)))
        self.assertIn("Quality score ≥ 60", self.names_failed(row(score=55)))
        self.assertIn("No results or event headwind",
                      self.names_failed(card(flags=[{"ok": False, "results": True, "text": "Results tomorrow"}])))
        self.assertIn("No big-event warning", self.names_failed(card(caution="Big event soon: RBI")))
        self.assertIn("No headline against the trade", self.names_failed(card(news=[{"title": "Broker downgrade", "tone": "bad"}])))
        self.assertIn("Room to run (option chain)", self.names_failed(row(), dict(ROOM, call_wall=750.0)))
        self.assertIn("Option sellers not against it", self.names_failed(row(), dict(ROOM, dce=5e5, dpe=1e5)))
        self.assertIn("Room to run (option chain)", self.names_failed(row(), None))           # chain unreadable: not taken
        self.assertEqual(self.names_failed(row(t2=746.0)), [])                                # open target: no reward:risk check
        self.assertIn("Room in the book", self.names_failed(row(), book={"open": 3, "sectors": {}, "losses": 0}))
        self.assertIn("Room in the book", self.names_failed(row(), book={"open": 1, "sectors": {"Auto": 2}, "losses": 0}))
        self.assertIn("Room in the book", self.names_failed(row(), book={"open": 0, "sectors": {}, "losses": 2}))


class Lifecycle(unittest.TestCase):
    """Entry on the desk's retest (break -> back to the level -> close beyond that candle), then the Options Lab's
    own management on live prices, on the owner's rule: a fixed stop (never moved), no target, out at 15:15."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.eq, self.so = books(self.tmp)
        self.e = stocks.Engine(os.path.join(self.tmp, "st.json"), self.eq, self.so)
        self.px = {}
        self.spec = {"TATAMOTORS": (740.0, 1, 2, True)}           # breaks 740 at 9:45-10:00, back at 10:15, confirmed 10:30

    def quote(self, items):
        return {it: self.px[it[0] if it[0] == "OPT" else it] for it in items if (it[0] if it[0] == "OPT" else it) in self.px}

    extra = ()

    def step(self, rows, ts, chain=ROOM, day=DAY):
        return self.e.step(rows, day, ts, self.quote, lambda r: chain,
                           lambda sym: stocks.demo_candles(sym, day, ts, self.spec.get(sym)) + list(self.extra))

    def test_option_expiring_today_is_not_bought(self):
        r = row()
        r["option"] = dict(r["option"], expiry=DAY)                       # the stock's monthly expiry is today
        self.px = {("EQ", "TATAMOTORS"): 744.0, "OPT": 19.0}
        a = self.step([r], at(10, 31))
        self.assertEqual(len(a), 1)
        self.assertEqual(self.so.report()["open"], [])                    # no option bought
        self.assertEqual(len(self.eq.report()["open"]), 1)                # the shares still are
        self.assertIn("expires today", a[0]["detail"])

    def test_read_after_entry_exits_before_315(self):
        r = row()
        self.px = {("EQ", "TATAMOTORS"): 744.0, "OPT": 19.0}
        self.assertEqual(len(self.step([r], at(10, 31))), 1)              # in on the retest
        c = self.e.view()["candidates"][0]
        stop, t0 = c["stop"], self.e.s["seen"][next(iter(self.e.s["seen"]))]["read_from"]
        risk = 744.0 - stop
        bar = lambda i, cl: {"t": t0 + 900 * i, "o": cl, "h": cl + 0.3, "l": cl - 0.3, "c": cl}
        # up 1R, a higher low, a new high: held (nothing says the move is over)
        self.extra = [bar(1, 744 + risk), bar(2, 744 + 0.7 * risk), bar(3, 744 + 1.4 * risk)]
        self.px = {("EQ", "TATAMOTORS"): round(744 + 1.4 * risk, 2), "OPT": 26.0}
        self.assertEqual(self.step([r], at(11, 16)), [])
        # then a 15-minute close below that higher low: out now, not at 15:15
        self.extra = self.extra + [bar(4, 744 + 0.5 * risk)]
        self.px = {("EQ", "TATAMOTORS"): round(744 + 0.5 * risk, 2), "OPT": 22.0}
        out = self.step([r], at(11, 31))
        self.assertEqual(len(out), 1)
        self.assertIn("Trend broken: closed", out[0]["body"])
        cl = self.eq.report()["closed"][0]
        self.assertTrue(cl["why"].startswith("Trend broken"))
        self.assertEqual(cl["out"], "11:31")
        self.assertGreater(cl["pnl"], 0)
        self.assertEqual(self.eq.report()["open"], [])

    def test_waits_for_the_retest_then_manages_the_trade(self):
        r = row()
        self.px = {("EQ", "TATAMOTORS"): 742.0, "OPT": 18.0}
        self.assertEqual(self.step([r], at(10, 1)), [])                   # broke, no pullback yet: nothing bought
        c = self.e.view()["candidates"][0]
        self.assertEqual(c["decision"], "watching")
        self.assertIn("waiting for price to come back", c["retest"])
        self.assertEqual(self.step([r], at(10, 16)), [])                  # back at the level: still waiting
        self.assertIn("waiting for a close beyond", self.e.view()["candidates"][0]["retest"])
        self.px = {("EQ", "TATAMOTORS"): 744.0, "OPT": 19.0}
        a = self.step([r], at(10, 31))                                    # 10:30 close beyond the retest candle
        self.assertEqual(len(a), 1)
        c = self.e.view()["candidates"][0]
        self.assertEqual(c["decision"], "taken")
        self.assertIn("confirmed 10:30", c["retest"])
        pos = self.eq.report()["open"][0]
        stop = pos["sl"]
        self.assertLess(stop, 740.0)                                      # just under the level and the retest's low
        risk = 744.0 - stop
        self.assertIsNone(pos["target"])                                  # target open
        # each of the 3 slots: a third of the 50% capital (₹1,66,666) and of the 2% daily loss (₹6,666)
        self.assertEqual(pos["qty"], int(1e6 * 0.5 / 3 // 744.0))
        self.assertLessEqual(pos["qty"] * risk, 20000 / 3)
        opt = self.so.report()["open"][0]
        self.assertLessEqual(opt["risk_amt"], 20000 / 3 + 1)
        self.assertRegex(a[0]["title"], r"^BOUGHT \d+ lots TATAMOTORS .+ CE @ ₹19\.00$")
        self.assertEqual(a[0]["body"], f"BOUGHT {pos['qty']} shares of TATAMOTORS @ ₹744.00\n"
                                       f"Stop TATAMOTORS {stop:,.2f} (fixed) · Target open")
        self.assertIn("broke, retested and held", a[0]["detail"])
        far = round(744.0 + 6 * risk, 2)                                  # well past the old 1:3 target: still held
        self.px = {("EQ", "TATAMOTORS"): far, "OPT": 40.0}
        self.assertEqual(self.step([r], at(11, 2)), [])
        self.assertEqual(self.e.view()["candidates"][0]["stop"], stop)    # the stop never moves
        self.assertEqual(len(self.eq.report()["open"]), 1)
        tgt = far
        self.px = {("EQ", "TATAMOTORS"): tgt, "OPT": 30.0}
        out = self.step([r], at(15, 16))                                  # out at 15:15
        self.assertRegex(out[0]["title"], r"^SOLD \d+ lots TATAMOTORS .+ CE @ ₹30\.00 · \+₹[\d,]+$")
        self.assertRegex(out[0]["body"], r"^SOLD \d+ shares of TATAMOTORS @ ₹[\d,.]+ · \+₹[\d,]+\nClosed at 3:15 · total \+₹[\d,]+$")
        c = self.eq.report()["closed"][0]
        self.assertEqual(c["px_out"], tgt)
        self.assertEqual(c["pnl"], round((tgt - 744.0) * c["qty"] - stocks.equity_costs(744.0, tgt, c["qty"])))
        self.assertEqual(self.e.view()["losses"], 0)

    def test_short_stopped_out_counts_a_loss(self):
        self.spec = {"INFY": (1845.0, -1, 2, True)}
        r = row(symbol="INFY", side="bear", entry=1838.0, sl=1849.0, t1=1820.0, t2=1800.0, sector="IT")
        self.px = {("EQ", "INFY"): 1840.0, "OPT": 25.0}
        self.step([r], at(10, 31), chain={"call_wall": 1900.0, "put_wall": 1790.0, "dce": 3e5, "dpe": 1e5, "pcr": 0.7})
        p = self.eq.report()["open"][0]
        self.assertEqual(p["side"], -1)
        self.px = {("EQ", "INFY"): p["sl"] + 0.5, "OPT": 18.0}
        out = self.step([r], at(10, 50))
        self.assertIn("Stop hit", out[0]["body"])
        c = self.eq.report()["closed"][0]
        self.assertLess(c["pnl"], 0)
        self.assertEqual(self.e.view()["losses"], 1)

    def test_square_off_at_315_and_leftovers_closed_next_day(self):
        r = row()
        self.px = {("EQ", "TATAMOTORS"): 744.0, "OPT": 19.0}
        self.step([r], at(10, 31))
        self.px = {("EQ", "TATAMOTORS"): 745.0, "OPT": 19.5}
        out = self.step([r], at(15, 15))
        self.assertIn("Closed at 3:15", out[0]["body"])
        self.assertEqual((self.eq.report()["open"], self.so.report()["open"]), ([], []))
        # a position the engine lost track of (e.g. the server was down at 15:15) is closed on the next day's first step
        self.step([r], at(10, 31))
        self.eq.s["open"]["X|2026-12-07|eq_long|10:31"] = dict(self.eq.s["open"].get(next(iter(self.eq.s["open"]), ""), {}) or
                                                               {"index": "X", "date": DAY, "setup": "eq_long", "leg": "BUY X",
                                                                "lots": 10, "lot": 1, "qty": 10, "px_in": 100.0, "in": "10:31",
                                                                "m_in": 626, "sl": 99.0, "target": 103.0, "risk_lot": 1.0,
                                                                "side": 1, "risk_amt": 10.0, "rr": 3.0})
        self.e.step([], "2026-12-08", at(9, 20) + 86400, self.quote, lambda r: ROOM, lambda s: None)
        self.assertEqual(self.eq.report()["open"], [])
        self.assertIn("next day", self.eq.report()["closed"][0]["why"])

    def test_guards(self):
        self.spec = {"A": (740.0, 1, 2, False), "B": (740.0, 1, 2, True)}
        a, b = row(symbol="A"), row(symbol="B", sector="IT")
        self.px = {("EQ", "A"): 744.0, ("EQ", "B"): 744.0, "OPT": 19.0}
        self.step([a, b], at(12, 16))                                     # B confirmed at 10:30: long ago, not chased
        why = {c["symbol"]: c for c in self.e.view()["candidates"]}
        self.assertEqual(why["A"]["decision"], "watching")
        self.assertIn("ran away without a retest", why["A"]["retest"])     # no pullback in 2 hours: not chased
        self.assertIn("too long before it was seen", why["B"]["why"])
        self.step([a], at(14, 46))
        self.assertIn("no retest confirmed before 14:45", next(c for c in self.e.view()["candidates"] if c["symbol"] == "A")["why"])
        self.assertEqual(self.eq.report()["open"], [])

    def test_three_trades_fit_at_once(self):
        self.spec = {f"S{i}": (740.0, 1, 2, True) for i in range(3)}
        rows = [row(symbol=f"S{i}", sector=f"Sec{i}", picked=(9, 40 + i)) for i in range(3)]
        self.px = {("EQ", f"S{i}"): 744.0 for i in range(3)}
        self.px["OPT"] = 19.0
        alerts = self.step(rows, at(10, 31))
        self.assertEqual(sorted(c["decision"] for c in self.e.view()["candidates"]), ["taken"] * 3)
        self.assertEqual(len(alerts), 3)
        self.assertEqual(len(self.eq.report()["open"]), 3)                # shares in every one (a third of the capital each)
        self.assertLessEqual(self.eq.report()["day"]["deployed"], 500000)

    def test_book_rule_still_applies(self):
        self.e.cfg["max_open"] = 1
        self.spec = {"A": (740.0, 1, 2, True), "B": (740.0, 1, 2, True)}
        rows = [row(symbol="A"), row(symbol="B", sector="IT", picked=(9, 50))]
        self.px = {("EQ", "A"): 744.0, ("EQ", "B"): 744.0, "OPT": 1.0}
        self.step(rows, at(10, 31))
        self.assertIn("Room in the book", next(c for c in self.e.view()["candidates"] if c["symbol"] == "B")["why"])


class Books(unittest.TestCase):
    def test_margin_short_leverage_and_deposit(self):
        eq, so = books(tempfile.mkdtemp())
        t = {"date": DAY, "setup": "eq_short", "in": "10:00", "m_in": 595, "leg": "SELL X", "px_in": 100.0, "sl": 101.0,
             "target": 97.0, "risk_lot": 0.01, "side": -1, "rr": 3.0}              # tiny risk: the capital rule is the limit
        eq.on_alert("X", {"kind": "entry", "trade": t}, 1)
        p = eq.report()["open"][0]
        self.assertLessEqual(p["qty"] * 100.0, 5e5)                                   # at most 50% of equity: no leverage
        self.assertEqual(eq.report()["cash"], 1e6)                                     # margin: nothing paid at entry
        eq.on_alert("X", {"kind": "exit", "trade": dict(t, px_out=99.0, out="10:30", m_out=625, why="T1")}, 1)
        self.assertGreater(eq.report()["closed"][0]["pnl"], 0)                         # short made money on a fall
        eq.deposit(500000)
        r = eq.report()
        self.assertEqual(r["capital"], 1.5e6)
        self.assertAlmostEqual(r["pnl"], eq.report()["closed"][0]["pnl"], delta=1)     # the deposit isn't profit


class Meridian(unittest.TestCase):
    def test_reads_its_trades_file(self):
        tmp = tempfile.mkdtemp()
        with open(os.path.join(tmp, f"trades-{DAY}.json"), "w") as f:
            json.dump([row(), {"symbol": "BAD"}, "junk"], f)
        got = stocks.read_meridian(tmp, DAY)
        self.assertEqual([r["symbol"] for r in got], ["TATAMOTORS"])
        self.assertEqual(stocks.read_meridian(tmp, "2026-12-08"), [])


class ServerSide(unittest.TestCase):
    def test_topup_once_and_apis(self):
        tmp = tempfile.mkdtemp()
        os.environ.update(OPT_DATA_DIR=tmp, OPT_SHARED_SETTINGS=os.path.join(tmp, "none.json"))
        sys.modules.pop("server", None)
        import server
        self.assertEqual(server.PAPER.report()["capital"], 1_000_000)                # ₹5 lakh + the ₹5 lakh top-up
        sys.modules.pop("server", None)
        import server as again                                                     # a restart doesn't add it again
        self.assertEqual(again.PAPER.report()["capital"], 1_000_000)
        self.assertEqual(again.PAPER_EQ.report()["capital"], 1_000_000)
        self.assertEqual(again.PAPER_SO.report()["capital"], 1_000_000)
        again.demo = lambda: True
        v = again.stocks_view()
        dec = {c["symbol"]: c["decision"] for c in v["engine"]["candidates"]}
        self.assertEqual(dec, {"SBIN": "taken", "TATAMOTORS": "taken", "HDFCBANK": "skipped", "INFY": "watching"})
        self.assertEqual(len(v["books"]["shares"]["open"]), 1)                    # TATAMOTORS; SBIN fell through its stop
        self.assertEqual(v["books"]["shares"]["closed"][0]["why"], "Stop hit")
        pos = again.positions_view()                                               # the Positions tab: open, closed, not taken
        self.assertEqual(len(pos["positions"]), 2)
        self.assertEqual(len(pos["day"]["closed"]), 2)
        self.assertEqual([x["what"] for x in pos["day"]["skipped"]], ["HDFCBANK buy"])
        self.assertEqual(pos["day"]["booked"], sum(c["pnl"] for c in pos["day"]["closed"]))
        json.dumps(v)


if __name__ == "__main__":
    unittest.main()
