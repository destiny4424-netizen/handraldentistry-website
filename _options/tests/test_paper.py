"""The paper trading account.  Run from _options/:  python3 -m unittest discover tests"""
import os
import sys
import tempfile
import unittest
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import optionbacktest as bt  # noqa: E402
import optionlab as ol  # noqa: E402
import paper  # noqa: E402

NOW = datetime(2026, 12, 2, 11, 0, tzinfo=ol.IST)


def trade(px_in=200.0, risk_lot=3000, setup="bounce", m_in=600, **kw):
    t = {"date": "2026-12-02", "setup": setup, "in": f"{m_in // 60:02d}:{m_in % 60:02d}", "m_in": m_in, "leg": "BUY 59000 CE",
         "px_in": px_in, "sl": 58900, "target": 59400, "risk_lot": risk_lot, "px_out": px_in, "out": "", "m_out": m_in, "why": "day end"}
    t.update(kw)
    return t


class Account(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.p = paper.Paper(os.path.join(self.dir, "paper.json"), now=lambda: NOW)

    def test_sizes_by_risk_then_cash_then_cap(self):
        # ₹5,00,000 × 1% = ₹5,000 budget; ₹1,200 risk a lot -> 4 lots
        line = self.p.on_alert("BANKNIFTY", {"kind": "entry", "trade": trade(risk_lot=1200)}, 35)
        self.assertIn("bought 4 lots", line)
        self.assertEqual(self.p.report()["cash"], 500000 - 200 * 4 * 35)
        self.p.settings(max_lots=2)
        self.assertIn("bought 2 lots", self.p.on_alert("BANKNIFTY", {"kind": "entry", "trade": trade(risk_lot=1200, setup="reject")}, 35))
        self.p.reset(capital=20000, risk_pct=10, max_lots=20)          # budget ₹2,000, cash for 2 lots at ₹200×35
        self.assertIn("bought 2 lots", self.p.on_alert("BANKNIFTY", {"kind": "entry", "trade": trade(risk_lot=500)}, 35))

    def test_skips_when_one_lot_risks_too_much(self):
        line = self.p.on_alert("NIFTY", {"kind": "entry", "trade": trade(risk_lot=9000)}, 75)
        self.assertIn("skipped", line)
        r = self.p.report()
        self.assertEqual((len(r["open"]), len(r["skipped"]), r["cash"]), (0, 1, 500000))
        self.assertIsNone(self.p.on_alert("NIFTY", {"kind": "exit", "trade": trade(risk_lot=9000, px_out=250, why="target")}, 75))

    def test_round_trip_cash_costs_and_marks(self):
        self.p.on_alert("BANKNIFTY", {"kind": "entry", "trade": trade(risk_lot=1000)}, 35)        # 5 lots = 175 units
        self.p.mark("BANKNIFTY", [trade(risk_lot=1000, px_out=230.0, open=True)])
        r = self.p.report()
        self.assertEqual(r["open"][0]["upnl"], round(30 * 175))
        self.assertAlmostEqual(r["equity"], 500000 + 30 * 175, places=2)
        self.p.on_alert("BANKNIFTY", {"kind": "exit", "trade": trade(risk_lot=1000, px_out=260.0, why="target", m_out=660)}, 35)
        r = self.p.report()
        cost = bt.costs(200.0, 260.0, 175)
        self.assertEqual(r["closed"][0]["pnl"], round(60 * 175 - cost))
        self.assertAlmostEqual(r["cash"], 500000 + 60 * 175 - cost, places=2)
        self.assertEqual((r["trades"], r["wins"], r["open"]), (1, 1, []))
        self.assertLess(cost, 40 * 1.18 * 2 + 175 * 1.0 + 100)        # brokerage once per order, not per lot

    def test_survives_restart_and_ignores_repeats(self):
        a = {"kind": "entry", "trade": trade(risk_lot=1000)}
        self.p.on_alert("BANKNIFTY", a, 35)
        self.assertIsNone(self.p.on_alert("BANKNIFTY", a, 35))         # same alert twice: one position
        p2 = paper.Paper(os.path.join(self.dir, "paper.json"), now=lambda: NOW)
        self.assertEqual(len(p2.report()["open"]), 1)

    def test_index_switched_off(self):
        self.p.settings(indices=["NIFTY"])
        self.assertIsNone(self.p.on_alert("BANKNIFTY", {"kind": "entry", "trade": trade()}, 35))

    def test_stale_position_closed_next_day(self):
        self.p.on_alert("BANKNIFTY", {"kind": "entry", "trade": trade(risk_lot=1000)}, 35)
        self.p.mark("BANKNIFTY", [trade(risk_lot=1000, px_out=180.0, open=True)])
        self.p.close_stale("2026-12-03")
        r = self.p.report()
        self.assertEqual((len(r["open"]), r["closed"][0]["px_out"]), (0, 180.0))


if __name__ == "__main__":
    unittest.main()
