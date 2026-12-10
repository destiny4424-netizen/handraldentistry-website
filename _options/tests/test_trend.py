"""Trend days: no wall setup against the trend, sell on rise / buy on dip, and a trend trade not cut on a rally."""
import os
import sys
import unittest
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import optionbacktest as bt  # noqa: E402
import optionlab as ol  # noqa: E402

DAY, EXP = date(2026, 12, 10), date(2026, 12, 15)
IV = 14.0


def chain(s, m):
    t = bt.t_years(DAY, m, EXP)
    k0 = round(s / 50) * 50
    out = {}
    for i in range(-10, 11):
        k = float(k0 + 50 * i)
        ce_oi = 1e6 * (2.0 if k == 24750 else 1) / (1 + abs(k - 24600) / 300)
        pe_oi = 1e6 * (2.0 if k == 24450 else 1) / (1 + abs(k - 24600) / 300)
        out[k] = {"CE": {"c": round(ol.price(s, k, t, IV, "CE"), 2), "oi": ce_oi, "iv": IV},
                  "PE": {"c": round(ol.price(s, k, t, IV, "PE"), 2), "oi": pe_oi, "iv": IV}}
    return out


def path(points):
    """Straight lines between (minute, price) points, one close per 5 minutes from 9:15 to 15:25."""
    out = []
    for m in range(9 * 60 + 15, 15 * 60 + 30, 5):
        for (m1, p1), (m2, p2) in zip(points, points[1:]):
            if m1 <= m <= m2:
                out.append((m, p1 + (p2 - p1) * (m - m1) / (m2 - m1)))
                break
    return [(m, round(s, 1), chain(s, m)) for m, s in out]


def hm(h, m):
    return h * 60 + m


# a sell-on-rise day: flat open, a slide below the opening range and the put wall, a rally back to the day's average
# that fails, then the fall resumes (with one small rally on the way that a lower-high rule would sell into)
SOR_DAY = path([(hm(9, 15), 24600), (hm(9, 45), 24605), (hm(10, 40), 24420), (hm(11, 30), 24525), (hm(11, 50), 24490),
                (hm(12, 40), 24400), (hm(13, 0), 24425), (hm(14, 30), 24300), (hm(15, 25), 24280)])


class TrendDay(unittest.TestCase):
    def test_day_trend(self):
        closes = [b[1] for b in SOR_DAY]
        self.assertIsNone(bt.day_trend(closes[:7]))                     # too early to say
        self.assertEqual(bt.day_trend(closes[:24]), "down")             # 11:10: below the opening range, average falling
        self.assertEqual(bt.day_trend([-c for c in closes[:24]]), "up")  # the mirror

    def test_sell_on_rise_and_no_calls_against_the_trend(self):
        trades, lv = bt.replay_buys(DAY, SOR_DAY, EXP, 75, open_target=True, reading=True, calm=True, trend=True)
        self.assertIsNotNone(lv)
        calls = [t for t in trades if t["leg"].endswith("CE")]
        self.assertEqual(calls, [])                                     # no call bought on a falling day
        sor = [t for t in trades if t["setup"] == "sor"]
        self.assertTrue(sor)
        t = sor[0]
        self.assertGreaterEqual(t["m_in"], hm(11, 30))                  # after the rally to the average failed
        self.assertGreater(t["net"], 0)
        self.assertNotIn(t["why"], ("lower high broken", "stop"))       # the 12:40 → 13:00 rally didn't shake it out

    def test_without_the_trend_filter_a_call_is_bought(self):
        trades, _ = bt.replay_buys(DAY, SOR_DAY, EXP, 75, open_target=True, reading=True, calm=True)
        bounce = [t for t in trades if t["setup"] == "bounce"]       # the old rules: a call off the put wall, stopped
        self.assertTrue(bounce and bounce[0]["why"] == "stop" and bounce[0]["net"] < 0)
        self.assertFalse(any(t["setup"] == "sor" for t in trades))


if __name__ == "__main__":
    unittest.main()
