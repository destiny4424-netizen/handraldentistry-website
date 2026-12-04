"""Odds check (odds.py): replays of the rest of the session, target first or stop first.
    cd _trade && python3 -m unittest discover tests
"""
import os
import random
import sys
import unittest
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import odds                                              # noqa: E402

IST = timezone(timedelta(hours=5, minutes=30))
TODAY = datetime(2026, 12, 2, tzinfo=IST)                # a Wednesday


def sessions(days, drift=0.0, swing=0.004, seed=1, base=100.0):
    """`days` weekday sessions of 25 fifteen-minute candles before TODAY, a random walk with a drift per candle."""
    rnd, out, px, d, dates = random.Random(seed), [], base, TODAY - timedelta(days=1), []
    while len(dates) < days:
        if d.weekday() < 5:
            dates.append(d)
        d -= timedelta(days=1)
    for day in reversed(dates):
        for k in range(25):
            o = px
            c = o * (1 + drift + rnd.gauss(0, swing))
            out.append({"t": int(day.replace(hour=9, minute=15).timestamp()) + 900 * k, "o": o,
                        "h": max(o, c) * (1 + swing / 2), "l": min(o, c) * (1 - swing / 2), "c": c, "v": 1000})
            px = c
    return out


AT_10 = TODAY.replace(hour=10, minute=5)


class Odds(unittest.TestCase):
    def test_even_walk_even_odds(self):
        r = odds.simulate(sessions(20), "BUY", 100, 99, 101, AT_10, n=4000)
        self.assertEqual(r["rr"], 1.0)
        for x in (r["target"], r["stop"]):                             # no drift: neither side runs away with it
            self.assertTrue(30 < x < 70, r)
        self.assertAlmostEqual(r["target"] + r["stop"] + r["open"], 100, delta=0.2)
        self.assertEqual(r["from"], "10:15")                           # the candles still to come today
        self.assertEqual(r["candles"], 21)

    def test_a_rising_stock_favours_the_buy(self):
        bars = sessions(20, drift=0.002)
        buy = odds.simulate(bars, "BUY", 100, 99, 101, AT_10, n=3000)
        sell = odds.simulate(bars, "SELL", 100, 101, 99, AT_10, n=3000)
        self.assertGreater(buy["target"], buy["stop"])
        self.assertGreater(sell["stop"], sell["target"])
        self.assertGreater(buy["avg_r"], 0)

    def test_far_target_mostly_open_at_the_close(self):
        r = odds.simulate(sessions(20, swing=0.001), "BUY", 100, 90, 115, AT_10, n=2000)
        self.assertGreater(r["open"], 90)                              # quiet stock: neither in one afternoon

    def test_same_answer_each_time_and_a_fan(self):
        a = odds.simulate(sessions(20), "BUY", 100, 99, 101.5, AT_10, n=2000)
        b = odds.simulate(sessions(20), "BUY", 100, 99, 101.5, AT_10, n=2000)
        self.assertEqual((a["target"], a["stop"]), (b["target"], b["stop"]))
        self.assertEqual(len(a["fan"]), odds.FAN)
        self.assertEqual(a["fan"][0][0], 100)

    def test_both_in_one_candle_counts_as_the_stop(self):
        bars = sessions(10, swing=0.05)                                # every candle spans far more than both levels
        r = odds.simulate(bars, "BUY", 100, 99.9, 100.1, AT_10, n=500)
        self.assertGreater(r["stop"], 95)

    def test_after_the_close_it_replays_the_next_session(self):
        r = odds.simulate(sessions(20), "BUY", 100, 99, 101, TODAY.replace(hour=16), n=500)
        self.assertEqual((r["today"], r["from"], r["candles"]), (False, "09:15", 25))

    def test_bad_input(self):
        self.assertIn("error", odds.simulate(sessions(20), "BUY", 100, 101, 102, AT_10))       # stop above a buy
        self.assertIn("error", odds.simulate(sessions(20), "SELL", 100, 99, 98, AT_10))        # stop below a sell
        self.assertIn("history", odds.simulate(sessions(3), "BUY", 100, 99, 101, AT_10)["error"])
        self.assertIn("already past the target", odds.simulate(sessions(20), "BUY", 102, 99, 101, AT_10)["error"])
        self.assertIn("already past the stop", odds.simulate(sessions(20), "SELL", 102, 101, 98, AT_10)["error"])


if __name__ == "__main__":
    unittest.main()
