"""The paper trading account and the owner's risk rules.  Run from _options/:  python3 -m unittest discover tests

Rules: at most 50% of equity tied up; a 2% daily loss limit (everything closed when it's hit, nothing new that day);
size = the daily loss still available ÷ the loss per lot at the stop; only trades with reward ≥ 3 × risk.
"""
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


def trade(px_in=200.0, risk_lot=3000, setup="bounce", m_in=600, rr=3.0, **kw):
    t = {"date": "2026-12-02", "setup": setup, "in": f"{m_in // 60:02d}:{m_in % 60:02d}", "m_in": m_in, "leg": "BUY 59000 CE",
         "px_in": px_in, "sl": 58900, "target": 59400, "risk_lot": risk_lot, "px_out": px_in, "out": "", "m_out": m_in,
         "why": "day end", "rr": rr}
    t.update(kw)
    return t


def entry(p, name="BANKNIFTY", lot=35, **kw):
    return p.on_alert(name, {"kind": "entry", "trade": trade(**kw)}, lot)


class Account(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.clock = {"t": NOW}
        self.p = paper.Paper(os.path.join(self.dir, "paper.json"), now=lambda: self.clock["t"])
        # ₹5,00,000: daily loss limit ₹10,000 (2%), capital limit ₹2,50,000 (50%)

    def test_size_is_daily_loss_left_over_the_stop(self):
        self.assertIn("bought 8 lots", entry(self.p, risk_lot=1200))         # ₹10,000 ÷ ₹1,200 a lot
        st = self.p.report()["day"]
        self.assertEqual((st["limit"], st["committed"], st["left"]), (10000, 9600, 400))
        line = entry(self.p, risk_lot=1200, setup="reject")                    # the second trade shares the same 2%
        self.assertIn("no daily risk left", line)
        self.assertIn("bought 2 lots", entry(self.p, risk_lot=200, setup="breakout"))   # ₹400 left ÷ ₹200

    def test_capital_limit_is_half_the_equity(self):
        self.p.settings(max_lots=200)
        line = entry(self.p, px_in=1000.0, risk_lot=100)                       # risk allows 100 lots; ₹2,50,000 ÷ ₹35,000 = 7
        self.assertIn("bought 7 lots", line)
        self.assertLessEqual(self.p.report()["day"]["deployed"], 250000)
        self.assertIn("capital limit", entry(self.p, px_in=1000.0, risk_lot=100, setup="reject"))

    def test_open_target_no_reward_gate(self):
        # the owner's rule: fixed stop, open target; any reward:risk (or none at all, BTST) is taken
        self.assertIn("bought", entry(self.p, rr=1.2))
        self.assertIn("bought", entry(self.p, rr=None, setup="btst", risk_lot=500))
        self.p.s["min_rr"] = 3.0                                                # an old file's 1:3 is switched off on load
        self.p._save()
        self.assertEqual(paper.Paper(os.path.join(self.dir, "paper.json"), now=lambda: NOW).s["min_rr"], 0.0)
        self.assertEqual(self.p.report()["skipped"], [])

    def test_daily_loss_limit_closes_everything_and_stops_new_trades(self):
        entry(self.p, risk_lot=500)                                             # 20 lots = 700 units at ₹200
        k = next(iter(self.p.s["open"]))
        self.p.s["marks"][k] = 190.0                                            # −₹7,000: inside the limit
        self.assertIsNone(self.p.enforce_day_limit())
        self.p.s["marks"][k] = 185.0                                            # −₹10,500: past −₹10,000
        line = self.p.enforce_day_limit()
        self.assertIn("Daily loss limit hit", line)
        r = self.p.report()
        self.assertEqual(r["open"], [])
        self.assertIn("daily loss limit", r["closed"][0]["why"])
        self.assertTrue(r["day"]["halted"])
        self.assertIn("no new trades until tomorrow", entry(self.p, risk_lot=100, setup="reject"))
        self.clock["t"] = datetime(2026, 12, 3, 9, 30, tzinfo=ol.IST)           # a new day: a fresh 2% of the new equity
        self.assertIn("bought", entry(self.p, risk_lot=100, setup="breakout", date="2026-12-03"))
        self.assertFalse(self.p.report()["day"]["halted"])

    def test_round_trip_cash_costs_and_marks(self):
        entry(self.p, risk_lot=1000)                                            # 10 lots = 350 units
        q = self.p.report()["open"][0]["qty"]
        self.assertEqual(q, 350)
        self.p.mark("BANKNIFTY", [trade(risk_lot=1000, px_out=230.0, open=True)])
        r = self.p.report()
        self.assertEqual(r["open"][0]["upnl"], round(30 * q))
        self.assertAlmostEqual(r["equity"], 500000 + 30 * q, places=2)
        self.p.on_alert("BANKNIFTY", {"kind": "exit", "trade": trade(risk_lot=1000, px_out=260.0, why="target", m_out=660)}, 35)
        r = self.p.report()
        cost = bt.costs(200.0, 260.0, q)
        self.assertEqual(r["closed"][0]["pnl"], round(60 * q - cost))
        self.assertAlmostEqual(r["cash"], 500000 + 60 * q - cost, places=2)
        self.assertEqual((r["trades"], r["wins"], r["open"]), (1, 1, []))
        self.assertLess(cost, 40 * 1.18 * 2 + q * 1.0 + 200)                    # brokerage once per order, not per lot

    def test_best_price_on_the_way(self):
        entry(self.p, risk_lot=1000)
        q = self.p.report()["open"][0]["qty"]
        for px in (230.0, 255.0, 240.0):
            self.p.mark("BANKNIFTY", [trade(risk_lot=1000, px_out=px, open=True)])
        self.p.on_alert("BANKNIFTY", {"kind": "exit", "trade": trade(risk_lot=1000, px_out=190.0, why="stop", m_out=660)}, 35)
        c = self.p.report()["closed"][0]
        self.assertEqual((c["best"], c["best_pnl"]), (255.0, round(55 * q)))   # was up ₹55 a unit, closed at a loss
        self.assertLess(c["pnl"], 0)

    def test_survives_restart_and_ignores_repeats(self):
        a = {"kind": "entry", "trade": trade(risk_lot=1000)}
        self.p.on_alert("BANKNIFTY", a, 35)
        self.assertIsNone(self.p.on_alert("BANKNIFTY", a, 35))                 # same alert twice: one position
        p2 = paper.Paper(os.path.join(self.dir, "paper.json"), now=lambda: NOW)
        self.assertEqual(len(p2.report()["open"]), 1)

    def test_old_account_gets_the_rules(self):
        self.p.s.pop("deploy_pct")
        self.p.s.pop("min_rr")
        self.p._save()
        p2 = paper.Paper(os.path.join(self.dir, "paper.json"), now=lambda: NOW)
        self.assertEqual((p2.s["deploy_pct"], p2.s["day_loss_pct"], p2.s["min_rr"]), (50.0, 2.0, 0.0))

    def test_index_switched_off(self):
        self.p.settings(indices=["NIFTY"])
        self.assertIsNone(entry(self.p))

    def test_overnight_position_is_not_closed_as_stale(self):
        self.assertIn("bought", entry(self.p, risk_lot=1000, setup="btst", rr=None))
        self.p.close_stale("2026-12-03")                                        # next morning: still held for its exit
        self.assertEqual(len(self.p.report()["open"]), 1)

    def test_stale_position_closed_next_day(self):
        entry(self.p, risk_lot=1000)
        self.p.mark("BANKNIFTY", [trade(risk_lot=1000, px_out=180.0, open=True)])
        self.p.close_stale("2026-12-03")
        r = self.p.report()
        self.assertEqual((len(r["open"]), r["closed"][0]["px_out"]), (0, 180.0))


if __name__ == "__main__":
    unittest.main()
