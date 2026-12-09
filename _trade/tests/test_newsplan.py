"""A trade for a stock in the news (newsplan.py): is the news big for the company, and at what levels.
    cd _trade && python3 -m unittest discover tests
"""
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import newsplan                                          # noqa: E402

IST = timezone(timedelta(hours=5, minutes=30))
TODAY = datetime(2026, 12, 9, tzinfo=IST)               # a Wednesday


def ts(day, k):
    return int(day.replace(hour=9, minute=15).timestamp()) + k * 900


def history(days=8, base=100.0):
    out, d, dates = [], TODAY - timedelta(days=1), []
    while len(dates) < days:
        if d.weekday() < 5:
            dates.append(d)
        d -= timedelta(days=1)
    for day in reversed(dates):
        for k in range(25):                              # 99.5 - 100.5 every day: yesterday's high 100.5
            out.append({"t": ts(day, k), "o": 100, "h": 100.5, "l": 99.5, "c": 100 + (0.1 if k % 2 else -0.1), "v": 1000})
    return out


def today(*candles):
    return [{"t": ts(TODAY, k), "o": o, "h": h, "l": l, "c": c, "v": 3000} for k, (o, h, l, c) in enumerate(candles)]


class Size(unittest.TestCase):
    def test_order_against_company_value(self):
        st = {"type": "order", "label": "Order win", "cr": 3400}
        self.assertEqual(newsplan.size(st, 9, 20000)[0], "big")                     # NBCC-like: 17%
        w, txt = newsplan.size(dict(st, cr=374), 9, 240000)                        # POWERGRID-like: 0.16%
        self.assertEqual(w, "small")
        self.assertIn("0.2% of the company's value", txt)
        self.assertEqual(newsplan.size(dict(st, cr=3000), 9, 150000)[0], "medium")  # 2%

    def test_no_amount_goes_by_weight(self):
        self.assertEqual(newsplan.size({"type": "fraud", "label": "SEBI"}, -7, 50000)[0], "medium")
        self.assertEqual(newsplan.size({"type": "results_good", "label": "Results"}, 9, None)[0], "big")
        self.assertEqual(newsplan.size({"type": "order", "label": "Order", "cr": 5000}, 9, None)[0], "big")  # no value: weight


class Levels(unittest.TestCase):
    def test_before_the_open_yesterdays_high(self):
        p = newsplan.plan("BUY", history(), TODAY.replace(hour=8, minute=50))
        self.assertEqual((p["entry"], p["status"]), (100.5, "waiting"))
        self.assertIn("yesterday's high", p["note"])
        self.assertLess(p["sl"], p["entry"])
        self.assertAlmostEqual(p["t1"] - p["entry"], 1.5 * (p["entry"] - p["sl"]), delta=0.02)
        s = newsplan.plan("SELL", history(), TODAY.replace(hour=8, minute=50))
        self.assertEqual(s["entry"], 99.5)
        self.assertGreater(s["sl"], s["entry"])

    def test_first_candle_breakout_triggers(self):
        bars = history() + today((101, 101.8, 100.9, 101.5), (101.5, 102.2, 101.4, 102.0))
        p = newsplan.plan("BUY", bars, TODAY.replace(hour=9, minute=46), ltp=102.0)
        self.assertEqual(p["entry"], 101.8)                                         # the first candle's high
        self.assertEqual(p["status"], "triggered")
        self.assertEqual(newsplan.verdict("big", p)[0], "trade")
        self.assertEqual(newsplan.verdict("medium", p)[0], "confirm")
        self.assertEqual(newsplan.verdict("small", p)[0], "no")

    def test_ran_away_and_failed(self):
        bars = history() + today((101, 101.8, 100.9, 101.5), (101.5, 103.5, 101.4, 103.4))
        p = newsplan.plan("BUY", bars, TODAY.replace(hour=9, minute=46), ltp=104.5)
        self.assertEqual(p["status"], "ran")
        self.assertIn("pullback to 101.80", p["note"])
        self.assertEqual(newsplan.verdict("big", p)[0], "wait")
        bad = history() + today((101, 101.8, 100.9, 101.5), (101.4, 101.5, 99.6, 99.8))
        f = newsplan.plan("BUY", bad, TODAY.replace(hour=9, minute=46), ltp=99.8)
        self.assertEqual(f["status"], "failed")
        self.assertEqual(newsplan.verdict("big", f)[0], "no")

    def test_retest_after_the_news(self):
        """Break of the first candle's high, back to it within 2 hours without closing below, then on: confirmed."""
        orc = (101, 101.8, 100.9, 101.5)
        bars = history() + today(orc, (101.5, 102.3, 101.4, 102.1),          # breaks 101.8 (closes 102.1)
                                 (102.1, 102.2, 101.75, 101.9),             # back to 101.8, holds
                                 (101.9, 102.6, 101.85, 102.5))             # closes past the retest high: confirmed
        p = newsplan.plan("BUY", bars, TODAY.replace(hour=10, minute=16))
        self.assertEqual(p["entry"], 101.8)
        w = newsplan.retest_watch("BUY", bars, TODAY.replace(hour=10, minute=16), p["entry"])
        self.assertEqual(w["status"], "confirmed")
        self.assertEqual((w["entry"], w["broke"], w["retested"], w["confirmed"]), (102.5, "09:45", "10:00", "10:15"))
        self.assertLess(w["sl"], 101.75)                                     # past the retest low and the level
        self.assertGreater(w["t2"], w["tgt"] - 1e-9)
        self.assertIn("Retest held", newsplan.retest_say("BUY", w))

    def test_watching_waiting_and_fake_out(self):
        orc = (101, 101.8, 100.9, 101.5)
        at = TODAY.replace(hour=9, minute=46)
        w = newsplan.retest_watch("BUY", history() + today(orc, (101.5, 101.7, 101.2, 101.6)), at, 101.8)
        self.assertEqual(w["status"], "watching")                            # no close above yet
        self.assertIn("You'll get an alert", newsplan.retest_say("BUY", w))
        w = newsplan.retest_watch("BUY", history() + today(orc, (101.5, 102.6, 101.9, 102.5)), at, 101.8)
        self.assertEqual(w["status"], "waiting")                             # broke, no retest yet: no trade yet
        w = newsplan.retest_watch("BUY", history() + today(orc, (101.5, 102.3, 101.4, 102.1), (102.1, 102.2, 101.0, 101.2)),
                                  at.replace(minute=59), 101.8)
        self.assertEqual(w["status"], "fake-out")                            # closed back below

    def test_too_little_history(self):
        self.assertIsNone(newsplan.plan("BUY", history()[:20], TODAY))


if __name__ == "__main__":
    unittest.main()
