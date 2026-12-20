"""The "5 EMA Short" from the Instagram reel (ema5.py): the EMA, the alert candle, entry, stop, target, limits.
    cd _options && python3 -m unittest discover tests
"""
import os
import sys
import unittest
from datetime import date

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import ema5  # noqa: E402
import videotest  # noqa: E402

OPEN = 9 * 60 + 15
DAY = date(2026, 12, 9)


def bars_from(rows, start=OPEN):
    """rows [(o, h, l, c)] -> 5-minute candles from `start`."""
    return [(start + 5 * i, o, h, l, c) for i, (o, h, l, c) in enumerate(rows)]


def setup_rows():
    """A climb (green candles well above the EMA), a red alert candle, then a break of its low."""
    rows = [(100, 101, 99, 100)] * 4                              # flat: the EMA settles at 100
    rows += [(100, 103, 100.5, 102.5), (102.5, 105, 102.6, 104.5), (104.5, 107, 104.6, 106.5)]   # three greens above it
    rows += [(106.5, 107, 105, 105.5)]                            # red, closes above the EMA: the alert (high 107, low 105)
    return rows


def run_day(rows, trend=False, mult=2.0):
    b = bars_from(rows)
    days = {DAY: b}
    return ema5.replay_day(DAY, b, ema5.emas(days)[DAY], trend, mult)


class Ema(unittest.TestCase):
    def test_ema_carries_on_across_days(self):
        days = {date(2026, 12, 8): bars_from([(1, 1, 1, 10)] * 3), DAY: bars_from([(1, 1, 1, 16)])}
        e = ema5.emas(days)
        self.assertEqual(e[date(2026, 12, 8)], [10, 10, 10])
        self.assertAlmostEqual(e[DAY][0], 10 + (16 - 10) / 3)    # k = 2 / (5 + 1)


class Rules(unittest.TestCase):
    def test_sell_on_the_break_stop_at_the_high_target_2r(self):
        rows = setup_rows() + [(105.5, 105.6, 104, 104.2), (104.2, 104.3, 100, 100.5)]
        t = run_day(rows)
        self.assertEqual(len(t), 1)
        t = t[0]
        self.assertEqual((t["side"], t["entry"], t["stop"], t["risk"]), ("Short", 105, 107, 2))
        self.assertEqual(t["target"], 101)
        self.assertEqual((t["why"], t["exit"], t["pts"], t["r"]), ("target", 101, 4, 2.0))

    def test_gap_below_the_low_fills_at_the_open(self):
        t = run_day(setup_rows() + [(104, 104.5, 103, 103.5)])[0]
        self.assertEqual((t["entry"], t["risk"]), (104, 3))

    def test_stop_and_same_candle_rules(self):
        t = run_day(setup_rows() + [(105.5, 107.2, 104.5, 106)])[0]   # breaks the low and runs to the stop in one candle
        self.assertEqual((t["why"], t["exit"], t["r"]), ("stop", 107, -1.0))
        t = run_day(setup_rows() + [(105.5, 105.6, 104, 104.2), (104, 108, 100, 104)])[0]   # stop and target in one candle
        self.assertEqual(t["why"], "stop")

    def test_no_alert_without_two_greens_above_the_ema(self):
        rows = [(100, 101, 99, 100)] * 4 + [(100, 103, 99.5, 102.5), (102.5, 105, 102.6, 104.5)]   # first green dips into the EMA
        rows += [(104.5, 105, 103.5, 104), (104, 104.1, 102, 102.5)]
        self.assertEqual(run_day(rows), [])
        rows = setup_rows()[:4] + [(100, 103, 100.5, 102.5)] + [(102.5, 103, 101, 101.5)]   # one green only
        self.assertEqual(run_day(rows + [(101.5, 101.6, 99, 99.5)]), [])

    def test_alert_expires_after_two_candles(self):
        rows = setup_rows() + [(105.5, 106, 105.2, 105.8)] * 2 + [(105.5, 105.6, 104, 104.2)]
        self.assertEqual(run_day(rows), [])

    def test_square_off_and_target_3(self):
        rows = setup_rows() + [(105.5, 105.6, 104, 104.2)] + [(104.2, 104.5, 103.5, 104)] * 70
        t = run_day(rows)[0]
        self.assertEqual((t["why"], t["out"]), ("15:15", "15:20"))
        t = run_day(setup_rows() + [(105.5, 105.6, 104, 104.2), (104.2, 104.3, 100, 100.5)], mult=3.0)[0]
        self.assertEqual(t["target"], 99)
        self.assertNotEqual(t["why"], "target")

    def test_trend_filter_needs_close_under_the_days_average(self):
        self.assertEqual(run_day(setup_rows() + [(105.5, 105.6, 104, 104.2)], trend=True), [])   # a rising day: no short
        down = [(110, 111, 109, 110)] * 4 + [(110, 110, 100, 100)] * 4                         # a falling day, average ~104
        down += [(100, 100.5, 99.5, 99.8)] * 4                                                 # the EMA comes down to ~100
        down += [(100.5, 101.5, 100.6, 101.3), (101.3, 102.5, 101.4, 102.3), (102.3, 103, 101.8, 102)]   # greens, then red
        down += [(102, 102.1, 100.5, 101)]
        t = run_day(down, trend=True)
        self.assertEqual(len(t), 1)

    def test_at_most_five_a_day(self):
        cycle = [(100, 103, 100.5, 102.5), (102.5, 105, 102.6, 104.5), (104.5, 107, 104.6, 106.5), (106.5, 107, 105, 105.5),
                 (105.5, 107.5, 104, 105)]                           # alert, break and stop: one losing trade
        rows = [(100, 101, 99, 100)] * 4 + [r for _ in range(8) for r in [(100, 100.5, 99.5, 100)] * 6 + cycle]
        self.assertEqual(len(run_day(rows)), 5)


class Report(unittest.TestCase):
    def test_run_on_demo_days(self):
        days = videotest.demo_days(140)
        rep = ema5.run(days, 75, 120, "NIFTY")
        self.assertEqual([r["key"] for r in rep["rows"]], list(ema5.VARIANTS))
        b = rep["rows"][0]
        self.assertGreater(b["trades"], 30)
        self.assertEqual(rep["sessions"], 120)
        t = rep["trades"][0]
        self.assertAlmostEqual(t["net_r"], t["net"] / (t["risk"] * 75), places=2)
        self.assertEqual(b["at_2000"], round(sum(x["net_r"] for x in ema5.run(days, 75, 120)["trades"]) * 2000)
                         if b["trades"] <= 400 else b["at_2000"])
        self.assertTrue(rep["verdict"][0].startswith("The reel's basic rules on NIFTY"))


if __name__ == "__main__":
    unittest.main()
