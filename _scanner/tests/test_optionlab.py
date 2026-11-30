"""Tests for the NIFTY Options Lab maths.  Run from _scanner/:  python3 -m unittest discover tests"""
import math
import os
import sys
import unittest
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import optionlab as o  # noqa: E402

NOW = datetime(2026, 11, 26, 10, 0, tzinfo=o.IST)       # Thursday: 5 days to the Tuesday expiry
EXP = o.next_weekly_expiry(NOW.date()).isoformat()


class Pricing(unittest.TestCase):
    def test_put_call_parity(self):
        s, k, t = 26000, 26100, 5 / 365
        c, p = o.price(s, k, t, 12, "CE"), o.price(s, k, t, 12, "PE")
        self.assertAlmostEqual(c - p, s - k * math.exp(-o.R * t), places=6)

    def test_implied_vol_round_trip(self):
        for iv in (8, 13.3, 25):
            px = o.price(26000, 26200, 3 / 365, iv, "CE")
            self.assertAlmostEqual(o.implied_vol(px, 26000, 26200, 3 / 365, "CE"), iv, places=1)
        self.assertIsNone(o.implied_vol(0.0, 26000, 26200, 3 / 365, "CE"))

    def test_greeks_match_finite_differences(self):
        s, k, t, iv = 26000, 26050, 4 / 365, 12
        g = o.greeks(s, k, t, iv, "PE")
        h = 1.0
        delta = (o.price(s + h, k, t, iv, "PE") - o.price(s - h, k, t, iv, "PE")) / (2 * h)
        gamma = (o.price(s + h, k, t, iv, "PE") - 2 * o.price(s, k, t, iv, "PE") + o.price(s - h, k, t, iv, "PE")) / h ** 2
        theta = o.price(s, k, t - 1 / 365, iv, "PE") - o.price(s, k, t, iv, "PE")
        vega = o.price(s, k, t, iv + 1, "PE") - o.price(s, k, t, iv, "PE")
        self.assertAlmostEqual(g["delta"], delta, places=4)
        self.assertAlmostEqual(g["gamma"], gamma, places=5)
        self.assertAlmostEqual(g["theta"], theta, delta=abs(theta) * 0.15)
        self.assertAlmostEqual(g["vega"], vega, delta=abs(vega) * 0.05)

    def test_atm_straddle_rule_of_thumb(self):
        s, t, iv = 26000, 5 / 365, 12
        straddle = o.price(s, s, t, iv, "CE") + o.price(s, s, t, iv, "PE")
        self.assertAlmostEqual(straddle, 0.8 * s * iv / 100 * math.sqrt(t), delta=straddle * 0.03)


class Probabilities(unittest.TestCase):
    def test_one_sigma_range_is_about_68_percent(self):
        s, t, iv = 26000, 5 / 365, 12
        sd = s * iv / 100 * math.sqrt(t)
        self.assertAlmostEqual(o.prob_between(s, s - sd, s + sd, t, iv), 0.683, delta=0.01)

    def test_touch_is_about_twice_finish(self):
        s, t, iv = 26000, 5 / 365, 12
        self.assertAlmostEqual(o.prob_touch(s, 26300, t, iv), 2 * (1 - o.prob_below(s, 26300, t, iv)))

    def test_option_is_fairly_priced_under_its_own_iv(self):
        s, k, t, iv = 26000, 26100, 5 / 365, 12
        ev = o.expected_value(lambda x: max(0.0, x - k), s, t, iv)
        self.assertAlmostEqual(ev, o.price(s, k, t, iv, "CE"), delta=0.05)

    def test_realised_vol(self):
        closes = o.demo_closes(26000, n=400, vol=12)
        self.assertAlmostEqual(o.realised_vol(closes, 399), 12, delta=1.5)
        self.assertIsNone(o.realised_vol([1, 2]))


class ChainAnalysis(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.a = o.analyse(o.demo_chain(26150, EXP, NOW), 26150, EXP, NOW, lot=65, closes=o.demo_closes(26150))

    def test_walls_and_max_pain(self):
        s = self.a["sellers"]
        self.assertEqual(s["call_wall"], 26350)              # the demo chain puts its walls here
        self.assertEqual(s["put_wall"], 25900)
        self.assertTrue(s["put_wall"] <= s["max_pain"] <= s["call_wall"])
        self.assertTrue(0 < s["p_inside"] < 100)

    def test_buildup_classes(self):
        self.assertEqual(o.buildup(-5, 100), "writing")
        self.assertEqual(o.buildup(5, 100), "buying")
        self.assertEqual(o.buildup(5, -100), "covering")
        self.assertEqual(o.buildup(-5, -100), "unwinding")
        self.assertIsNone(o.buildup(None, 100))

    def test_volatility_block(self):
        v = self.a["vol"]
        self.assertGreater(v["atm_iv"], 5)
        self.assertLess(v["theta_lot"], 0)
        self.assertEqual(v["range_1sd"][0] < self.a["spot"] < v["range_1sd"][1], True)

    def test_buy_plans_have_small_defined_risk(self):
        buys = [p for p in self.a["plans"] if p["type"] == "buy"]
        self.assertEqual(len(buys), 4)
        for p in buys:
            self.assertLess(p["premium"]["sl"], p["premium"]["entry"])
            self.assertGreater(p["premium"]["target"], p["premium"]["entry"])
            self.assertLess(abs(p["nifty"]["entry"] - p["nifty"]["sl"]), 100)     # tight NIFTY stop
            self.assertAlmostEqual(p["p_need"], 100 / (1 + p["rr"]), delta=1)

    def test_intraday_plans_stay_within_a_days_move(self):
        v, sel = self.a["vol"], self.a["sellers"]
        self.assertLess(v["day_1sd"], v["move_1sd"])
        self.assertLessEqual(sel["day_call_wall"] - self.a["spot"], v["day_1sd"] + o.STEP)
        self.assertLessEqual(self.a["spot"] - sel["day_put_wall"], v["day_1sd"] + o.STEP)
        for p in (p for p in self.a["plans"] if p["type"] == "buy"):
            self.assertLessEqual(abs(p["nifty"]["target"] - p["nifty"]["entry"]), v["day_1sd"] + 1)
            self.assertTrue(0 <= p["p_reach"] <= 100)

    def test_far_weekly_walls_dont_set_intraday_targets(self):
        c = o.demo_chain(26150, EXP, NOW)
        for k, row in c["oc"].items():                       # huge OI on far round strikes, like a real chain
            if float(k) == 26700:
                row["ce"]["oi"] *= 20
            if float(k) == 25600:
                row["pe"]["oi"] *= 20
        a = o.analyse(c, 26150, EXP, NOW, lot=65, closes=o.demo_closes(26150))
        self.assertEqual((a["sellers"]["put_wall"], a["sellers"]["call_wall"]), (25600, 26700))
        for p in (p for p in a["plans"] if p["type"] == "buy"):
            self.assertLess(abs(p["nifty"]["entry"] - 26150), 260)
            self.assertLess(abs(p["nifty"]["target"] - p["nifty"]["entry"]), 260)

    def test_spreads_are_fair_at_iv_and_capped(self):
        spreads = [p for p in self.a["plans"] if p["type"] == "spread"]
        self.assertTrue(spreads)
        for p in spreads:
            self.assertGreater(p["max_loss"], 0)
            self.assertGreater(p["credit"], 0)
            self.assertLess(abs(p["ev_iv_lot"]), p["max_loss_lot"] * 0.08)    # about zero at the market's own IV

    def test_expiry_day_spreads_still_collect_credit(self):
        now = datetime(2026, 12, 1, 10, 0, tzinfo=o.IST)
        a = o.analyse(o.demo_chain(26150, "2026-12-01", now), 26150, "2026-12-01", now, lot=65, closes=o.demo_closes(26150))
        for p in (p for p in a["plans"] if p["type"] == "spread"):
            self.assertGreater(p["credit"], 2)

    def test_empty_chain(self):
        self.assertIsNone(o.analyse({}, 26000, EXP, NOW))


if __name__ == "__main__":
    unittest.main()
