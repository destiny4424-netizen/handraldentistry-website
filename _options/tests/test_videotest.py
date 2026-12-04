"""The YouTube PDH/PDL strategy test on hand-made days.  Run from _options/:  python3 -m unittest discover tests"""
import unittest
from datetime import date

import videotest as v


def day(path, start=9 * 60 + 15, wick=2.0):
    """Candles from a list of closes: each opens at the previous close, wicks `wick` points past the body."""
    bars, o = [], path[0]
    for j, c in enumerate(path):
        bars.append((start + 5 * j, o, max(o, c) + wick, min(o, c) - wick, c))
        o = c
    return bars


def pad(bars, n=75):
    m, _, _, _, c = bars[-1]
    return bars + [(m + 5 * (k + 1), c, c + 1, c - 1, c) for k in range(n - len(bars))]


class Signals(unittest.TestCase):
    PDH, PDL = 25000.0, 24800.0

    def test_pullback_needs_touch_and_pullback(self):
        # below PDH, touch at 24995, pull back to 24975, break above 25000 and the touch high
        bars = pad(day([24950, 24970, 24995, 24985, 24975, 24990, 25010, 25030, 25080]))
        sig = v.signals(bars, self.PDH, self.PDL, 10)
        self.assertIn((6, 1, "pullback"), sig)
        t = v.replay_day(date(2026, 1, 5), bars, self.PDH, self.PDL, 10, 60, only="pullback")
        self.assertEqual((t[0]["side"], t[0]["entry"], t[0]["why"], t[0]["pts"]), ("BUY", 25010, "target", 60))

    def test_no_entry_on_first_direct_break(self):
        bars = pad(day([24950, 24980, 25020, 25060, 25100]))
        self.assertNotIn("pullback", [s[2] for s in v.signals(bars, self.PDH, self.PDL, 10)])

    def test_retest_after_break(self):
        bars = pad(day([24950, 24980, 25020, 25030, 25008, 25015]))
        sig = v.signals(bars, self.PDH, self.PDL, 10)
        self.assertIn("retest", [s[2] for s in sig if s[1] == 1])

    def test_drive_short_side(self):
        # opens below PDL, first candle a strong red one
        bars = pad([(555, 24780, 24782, 24740, 24742)] + day([24742, 24735, 24730], start=560)[1:])
        sig = v.signals(bars, self.PDH, self.PDL, 20)
        self.assertEqual(sig[0], (0, -1, "drive"))

    def test_stop_counted_when_one_candle_hits_both(self):
        bars = [(555, 24950, 24952, 24948, 24950), (560, 24950, 24952, 24948, 24950)]
        bars += [(565, 24950, 24997, 24948, 24995), (570, 24995, 24996, 24970, 24975), (575, 24975, 25012, 24974, 25010),
                 (580, 25010, 25100, 24970, 25000)]
        t = v.replay_day(date(2026, 1, 5), pad(bars), self.PDH, self.PDL, 10, 60, only="pullback")
        self.assertEqual((t[0]["why"], t[0]["pts"]), ("stop", -30))

    def test_at_most_two_trades(self):
        days = v.demo_days(120)
        rep = v.run(days, 75, 100)
        per_day = {}
        for t in rep["trades"]:
            per_day[t["date"]] = per_day.get(t["date"], 0) + 1
        self.assertLessEqual(max(per_day.values()), 2)
        self.assertEqual(len(rep["rows"]["1:2"]), 4)
        self.assertTrue(rep["verdict"])

    def test_parse_and_costs(self):
        rows = v.parse({"open": [1, 2], "high": [2, 3], "low": [0, 1], "close": [1.5, 2.5], "timestamp": [1767585900, 1767586200000]})
        self.assertEqual(rows[1][0], 1767586200)
        self.assertEqual(v.parse({"data": {}}), [])
        c = v.costs(25000, 25030, 75)
        self.assertTrue(500 < c < 900, c)


if __name__ == "__main__":
    unittest.main()
