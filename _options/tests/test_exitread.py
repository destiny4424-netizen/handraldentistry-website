import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import exitread as xr  # noqa: E402


class Reading(unittest.TestCase):
    def test_nothing_while_the_trend_holds(self):
        self.assertIsNone(xr.read([100, 101, 103, 102.5, 104, 106], 1, 4))

    def test_higher_low_broken(self):
        # up 6 (1.5R), higher low 104 at the 4th close, then a close below it
        r = xr.read([100, 102, 105, 104, 106, 103.5], 1, 4)
        self.assertEqual(r["why"], "higher low broken")
        self.assertIn("104", r["text"])

    def test_not_armed_before_half_r(self):
        self.assertIsNone(xr.read([100, 101, 100.5, 101.5, 100.2], 1, 4))   # never 0.5R up: only the stop applies

    def test_sell_is_the_mirror(self):
        r = xr.read([100, 98, 95, 96, 94, 96.5], -1, 4)
        self.assertEqual(r["why"], "lower high broken")

    def test_sharp_reversal_candle(self):
        r = xr.read([100, 100.5, 101, 101.5, 102, 102.4, 99.5], 1, 10)   # 2.9 against, usual 0.5
        self.assertEqual(r["why"], "reversal candle")

    def test_rejected_at_the_wall(self):
        r = xr.read([100, 103, 105.8, 104.5, 103.6], 1, 10, wall=106, buf=1)
        self.assertEqual(r["why"], "rejected at the wall")

    def test_call_writers_building(self):
        closes = [100, 103.5, 103.2, 102.9, 103.1]                       # best at the 2nd close, then stalling
        oi = [(1e6, 1e6), (1e6, 1e6), (1.1e6, 1e6), (1.2e6, 0.98e6), (1.25e6, 0.97e6)]
        r = xr.read(closes, 1, 10, oi=oi)
        self.assertEqual(r["why"], "call writers building")
        self.assertIsNone(xr.read(closes, 1, 10, oi=[(1e6, 1e6)] * 5))   # no OI change: hold

    def test_near_oi_uses_fixed_strikes(self):
        ch = {float(k): {"CE": {"oi": 10}, "PE": {"oi": 20}} for k in range(25800, 26300, 50)}
        self.assertEqual(xr.near_oi(ch, 26000, 50), (50.0, 100.0))
        self.assertIsNone(xr.near_oi({}, 26000, 50))


if __name__ == "__main__":
    unittest.main()
