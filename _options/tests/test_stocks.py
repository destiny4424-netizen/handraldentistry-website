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
                     fee_fn=stocks.equity_costs, margin=True, leverage=5.0, accept_all=True, unit="share")
    so = paper.Paper(os.path.join(tmp, "so.json"), now=now, defaults={"capital": 1e6, "max_lots": 10, "indices": []}, accept_all=True)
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
        self.assertIn("Room to T1 (option chain)", self.names_failed(row(), dict(ROOM, call_wall=750.0)))
        self.assertIn("Option sellers not against it", self.names_failed(row(), dict(ROOM, dce=5e5, dpe=1e5)))
        self.assertIn("Room to T1 (option chain)", self.names_failed(row(), None))            # chain unreadable: not taken
        self.assertIn("Reward ≥ 3× risk (to T2)", self.names_failed(row(t2=760.0)))           # 1 : 2.7
        self.assertIn("Room in the book", self.names_failed(row(), book={"open": 3, "sectors": {}, "losses": 0}))
        self.assertIn("Room in the book", self.names_failed(row(), book={"open": 1, "sectors": {"Auto": 2}, "losses": 0}))
        self.assertIn("Room in the book", self.names_failed(row(), book={"open": 0, "sectors": {}, "losses": 2}))


class Lifecycle(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.eq, self.so = books(self.tmp)
        self.e = stocks.Engine(os.path.join(self.tmp, "st.json"), self.eq, self.so)
        self.px = {}

    def quote(self, items):
        return {it: self.px[it[0] if it[0] == "OPT" else it] for it in items if (it[0] if it[0] == "OPT" else it) in self.px}

    def step(self, rows, ts):
        return self.e.step(rows, DAY, ts, self.quote, lambda r: ROOM)

    def test_long_through_t1_and_t2(self):
        r = row()
        self.assertEqual(self.step([r], at(9, 46)), [])                   # waiting: a preview only
        self.assertEqual(self.e.view()["candidates"][0]["decision"], "watching")
        r.update(status="Triggered", triggered_at=at(9, 55))
        self.px = {("EQ", "TATAMOTORS"): 743.0, "OPT": 19.0}
        a = self.step([r], at(9, 56))
        self.assertEqual(len(a), 1)
        self.assertIn("all 12 checks passed", a[0]["detail"])
        self.assertRegex(a[0]["title"], r"^BOUGHT \d+ lots TATAMOTORS .+ CE @ ₹19\.00$")      # the option first, plainly
        self.assertEqual(a[0]["body"], "BOUGHT 672 shares of TATAMOTORS @ ₹743.00\nStop TATAMOTORS 736.00 · Target 764.50")
        pos = self.eq.report()["open"][0]
        # size = daily loss ₹20,000 ÷ ₹7 stop = 2,857 shares, but only 50% of ₹10 lakh may be used: ₹5,00,000 ÷ 743
        self.assertEqual((pos["px_in"], pos["qty"]), (743.0, int(500000 // 743.0)))
        opt = self.so.report()["open"][0]
        self.assertEqual(opt["lots"], int(20000 // round(2200 * 19.0 / 18.0)))          # ₹20,000 ÷ risk per lot
        r.update(status="T1 hit · stop moved to cost", t1_at=at(10, 40))
        self.px = {("EQ", "TATAMOTORS"): 754.5, "OPT": 25.0}
        self.assertEqual(self.step([r], at(10, 41))[0]["title"], "TATAMOTORS: stop moved to cost ₹743.00")
        r.update(status="T2 hit", exit_at=at(11, 30), exit=764.5)
        self.px = {("EQ", "TATAMOTORS"): 764.5, "OPT": 30.0}
        out = self.step([r], at(11, 31))
        self.assertRegex(out[0]["title"], r"^SOLD \d+ lots TATAMOTORS .+ CE @ ₹30\.00 · \+₹[\d,]+$")
        self.assertRegex(out[0]["body"], r"^SOLD 672 shares of TATAMOTORS @ ₹764\.50 · \+₹[\d,]+\nT2 hit · total \+₹[\d,]+$")
        c = self.eq.report()["closed"][0]
        self.assertEqual(c["px_out"], 764.5)                               # the full position at T2 (no half at T1: 1:3)
        self.assertEqual(c["pnl"], round((764.5 - 743.0) * c["qty"] - stocks.equity_costs(743.0, 764.5, c["qty"])))
        o = self.so.report()["closed"][0]
        self.assertEqual(o["px_out"], 30.0)
        self.assertEqual(self.e.view()["losses"], 0)

    def test_short_loses_and_counts_a_loss(self):
        r = row(symbol="INFY", side="bear", entry=1838.0, sl=1849.0, t1=1820.0, t2=1800.0, sector="IT",
                status="Triggered", triggered_at=at(11, 20))
        self.px = {("EQ", "INFY"): 1837.0, "OPT": 25.0}
        self.e.step([r], DAY, at(11, 21), self.quote, lambda x: {"call_wall": 1900.0, "put_wall": 1790.0, "dce": 3e5, "dpe": 1e5, "pcr": 0.7})
        self.assertEqual(self.eq.report()["open"][0]["side"], -1)
        r.update(status="SL hit", exit_at=at(11, 50), exit=1849.0)
        self.px = {("EQ", "INFY"): 1849.0, "OPT": 18.0}
        self.e.step([r], DAY, at(11, 51), self.quote, lambda x: None)
        c = self.eq.report()["closed"][0]
        self.assertLess(c["pnl"], 0)
        self.assertAlmostEqual(c["gross"], -(1849.0 - 1837.0) * c["qty"], delta=1)
        self.assertEqual(self.e.view()["losses"], 1)

    def test_guards(self):
        late = row(symbol="A", status="Triggered", triggered_at=at(9, 50))
        done = row(symbol="B", status="SL hit", triggered_at=at(10, 0), exit_at=at(10, 5), exit=736.0, picked=(9, 55))
        far = row(symbol="C", status="Triggered", triggered_at=at(10, 9), picked=(10, 0))
        self.px = {("EQ", "C"): 760.0, "OPT": 19.0}
        self.step([late, done, far], at(10, 10))
        why = {c["symbol"]: c["why"] for c in self.e.view()["candidates"]}
        self.assertIn("more than 15 minutes", why["A"])
        self.assertIn("finished before it was seen", why["B"])
        self.assertIn("already past T1", why["C"])
        self.assertEqual(self.eq.report()["open"], [])

    def test_money_rules_limit_open_trades(self):
        rows = [row(symbol=f"S{i}", sector=f"Sec{i}", picked=(9, 40 + i), status="Triggered", triggered_at=at(10, i)) for i in range(3)]
        self.px = {("EQ", f"S{i}"): 743.0 for i in range(3)}
        self.px["OPT"] = 19.0
        alerts = self.step(rows, at(10, 5))
        dec = [c["decision"] for c in sorted(self.e.view()["candidates"], key=lambda c: c["symbol"])]
        # the first trade uses the 50% capital (shares) and most of the 2% daily loss (options): the next ones can't fit
        self.assertEqual(dec, ["taken", "skipped", "skipped"])
        self.assertEqual(len(alerts), 1)                                   # no alert for what wasn't taken
        why = next(c for c in self.e.view()["candidates"] if c["symbol"] == "S1")["why"]
        self.assertIn("paper accounts didn't take it", why)
        self.assertIn("capital limit", why)

    def test_book_rule_still_applies(self):
        self.e.cfg["max_open"] = 1
        rows = [row(symbol="A", status="Triggered", triggered_at=at(10, 0)),
                row(symbol="B", sector="IT", picked=(9, 50), status="Triggered", triggered_at=at(10, 1))]
        self.px = {("EQ", "A"): 743.0, ("EQ", "B"): 743.0, "OPT": 1.0}
        self.step(rows, at(10, 2))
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
        self.assertEqual(dec, {"TATAMOTORS": "taken", "HDFCBANK": "skipped", "INFY": "watching"})
        self.assertEqual(len(v["books"]["shares"]["open"]), 1)
        json.dumps(v)


if __name__ == "__main__":
    unittest.main()
