"""Pivot levels and the trend line on the chart.
    cd _scanner && python3 -m unittest discover tests
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pivots                                            # noqa: E402

DAY = 86400
OPEN = 9 * 3600 + 15 * 60 - 19800                        # 9:15 IST in UTC seconds of the day


def bar(t, o, h, l, c):
    return {"t": t, "o": o, "h": h, "l": l, "c": c, "v": 1000}


def intraday(days, per_day=75, start=100.0, step=0.0):
    out, p = [], start
    for d in range(days):
        base = (20000 + d) * DAY + OPEN
        for i in range(per_day):
            o = p
            p = p + step
            out.append(bar(base + i * 300, o, max(o, p) + .5, min(o, p) - .5, p))
    return out


class Pivots(unittest.TestCase):
    def test_floor_pivots(self):
        lv = {x["name"]: x["price"] for x in pivots.floor_pivots(110, 90, 100)}
        self.assertEqual(lv["P"], 100)
        self.assertEqual((lv["R1"], lv["S1"]), (110, 90))
        self.assertEqual((lv["R2"], lv["S2"]), (120, 80))
        self.assertEqual((lv["R3"], lv["S3"]), (130, 70))
        self.assertEqual((lv["R4"], lv["S4"], lv["R5"], lv["S5"]), (150, 50, 170, 30))
        self.assertEqual([x["name"] for x in pivots.floor_pivots(110, 90, 100)], pivots.ORDER)

    def test_intraday_uses_previous_day(self):
        c = intraday(2)
        prev = c[:75]
        prev[10]["h"], prev[20]["l"] = 130, 70
        basis, lv = pivots.pivot_levels(c)
        self.assertEqual(basis, "Day")
        P = next(x["price"] for x in lv if x["name"] == "P")
        self.assertAlmostEqual(P, round((130 + 70 + prev[-1]["c"]) / 3, 2))

    def test_daily_uses_previous_week(self):
        # Mon 5 Jan 2026 = day 20458; two weeks of daily candles
        c = [bar((20458 + d) * DAY + OPEN, 100, 100 + d, 90, 95 + d) for d in range(12) if (20458 + d + 3) % 7 < 5]
        basis, lv = pivots.pivot_levels(c)
        self.assertEqual(basis, "Week")
        first_week = [k for k in c if pivots._week(k["t"]) == pivots._week(c[0]["t"])]
        h, l, cl = max(k["h"] for k in first_week), min(k["l"] for k in first_week), first_week[-1]["c"]
        self.assertAlmostEqual(lv[pivots.ORDER.index("P")]["price"], round((h + l + cl) / 3, 2))

    def test_no_previous_period(self):
        self.assertEqual(pivots.pivot_levels(intraday(1)), (None, []))

    def test_where(self):
        lv = pivots.floor_pivots(110, 90, 100)
        self.assertEqual(pivots.where(105, lv), "between P and R1")
        self.assertEqual(pivots.where(500, lv), "above R5")
        self.assertEqual(pivots.where(1, lv), "below S5")


class Trend(unittest.TestCase):
    def test_turns_up_then_down(self):
        c = intraday(1, 40, 100, -1) + []
        last = c[-1]["c"]
        t0 = c[-1]["t"]
        for i in range(40):                              # rally, then fall again
            o = last; last += 1.5
            c.append(bar(t0 + (i + 1) * 300, o, last + .5, o - .5, last))
        for i in range(40):
            o = last; last -= 1.5
            c.append(bar(t0 + (41 + i) * 300, o, o + .5, last - .5, last))
        st = pivots.supertrend(c)
        self.assertFalse(st[5]["up"])
        ind = pivots.indicator(c)
        self.assertEqual([f["up"] for f in ind["flips"]], [True, False])
        self.assertFalse(ind["state"]["up"])
        self.assertEqual(ind["state"]["since"], ind["flips"][-1]["t"])
        for x in st:                                     # the line sits under price going up, over it going down
            k = next(q for q in c if q["t"] == x["t"])
            self.assertTrue(x["v"] <= k["c"] if x["up"] else x["v"] >= k["c"])

    def test_since_trims_to_the_view(self):
        c = intraday(3, 75, 100, .2)
        ind = pivots.indicator(c, c[-90]["t"])
        self.assertEqual(ind["trend"][0]["t"], c[-90]["t"])
        self.assertEqual(len(ind["trend"]), 90)
        self.assertEqual(ind["basis"], "Day")
        self.assertTrue(ind["state"]["up"])

    def test_short_history(self):
        self.assertEqual(pivots.supertrend(intraday(1, 5)), [])
        self.assertIsNone(pivots.indicator([]))


if __name__ == "__main__":
    unittest.main()
