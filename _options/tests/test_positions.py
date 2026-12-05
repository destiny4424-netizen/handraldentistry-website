"""The open-positions bar: every book, live prices.  Run from _options/:  python3 -m unittest discover tests"""
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))


class Positions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.mkdtemp()
        os.environ.update(OPT_DATA_DIR=tmp, OPT_SHARED_SETTINGS=os.path.join(tmp, "none.json"))
        sys.modules.pop("server", None)
        import server
        cls.s = server

    def test_demo_shows_the_stock_positions(self):
        s = self.s
        s.demo = lambda: True
        v = s.positions_view()
        self.assertEqual(sorted(p["book"] for p in v["positions"]), ["options", "shares"])
        self.assertEqual(v["total"], sum(p["upnl"] for p in v["positions"]))
        json.dumps(v)

    def test_live_index_and_stock_positions(self):
        s = self.s
        s.demo = lambda: False
        s.WATCH["NIFTY"].expiry = "2026-12-08"
        entry = {"date": "2026-12-07", "setup": "bounce", "in": "10:00", "m_in": 600, "leg": "BUY 26200 CE", "px_in": 120.0,
                 "sl": 26150, "target": 26300, "risk_lot": 2000, "rr": 3.0}
        s.PAPER.on_alert("NIFTY", {"kind": "entry", "trade": entry}, 75)
        calls = []

        def quotes(name, exp, legs):
            calls.append((name, exp, tuple(legs)))
            return {"26200CE": {"ltp": 132.5, "src": "live"}}
        s.quotes = quotes
        # a stock short in the shares book, taken by the engine
        t = {"date": "2026-12-07", "setup": "eq_short", "in": "11:20", "m_in": 675, "leg": "SELL INFY", "px_in": 1837.0,
             "sl": 1849.0, "target": 1800.0, "risk_lot": 12.0, "side": -1, "rr": 3.08}
        s.PAPER_EQ.on_alert("INFY", {"kind": "entry", "trade": t}, 1)
        s.STOCK.s["seen"]["INFY|bear|1"] = {"symbol": "INFY", "decision": "taken", "eq": {"key": s.PAPER_EQ.key("INFY", t)}}
        s.stock_quote = lambda items: {("EQ", "INFY"): 1830.0}
        v = s.positions_view()
        by = {p["book"]: p for p in v["positions"]}
        self.assertEqual(calls, [("NIFTY", "2026-12-08", ("26200CE",))])
        idx = by["index"]
        qty = s.PAPER.s["open"][idx["key"]]["qty"]
        self.assertEqual((idx["now"], idx["upnl"], idx["under"]), (132.5, round(12.5 * qty), "NIFTY"))
        self.assertEqual(idx["pct"], round((132.5 / 120 - 1) * 100, 2))
        sh = by["shares"]
        self.assertGreater(sh["upnl"], 0)                                   # short, price fell: a profit
        self.assertEqual(sh["pct"], round(-(1830 / 1837 - 1) * 100, 2))
        self.assertEqual(s.PAPER.s["marks"][idx["key"]], 132.5)             # the live price is kept as the mark
        self.assertEqual(v["total"], idx["upnl"] + sh["upnl"])


if __name__ == "__main__":
    unittest.main()
