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


class Better(unittest.TestCase):
    """Owner, 14 Dec 2026 ("This odds feature, improvise it"): costs, other targets, a clearer verdict."""
    def test_costs_taken_off(self):
        r = odds.simulate(sessions(20), "SELL", 100, 101.4, 97.2, AT_10, n=2000)
        self.assertAlmostEqual(r["cost_r"], 0.05 / 1.4, places=2)
        self.assertAlmostEqual(r["avg_net"], r["avg_r"] - r["cost_r"], places=1)

    def test_grade_goes_by_the_result_after_costs(self):
        base = {"target": 60, "rr": 1.0, "open": 10, "loss_r": 1.0}
        self.assertNotEqual(odds.grade(dict(base, avg_r=0.2))["word"], "avoid")
        g = odds.grade(dict(base, avg_r=0.2, avg_net=-0.01))
        self.assertEqual(g["word"], "avoid")
        self.assertIn("after costs", g["why"])

    def test_other_targets_on_the_same_replays(self):
        r = odds.simulate(sessions(20), "BUY", 100, 99, 101.5, AT_10, n=3000)
        T = r["targets"]
        self.assertEqual([x["r"] for x in T], [1.0, 1.5, 2.0, 3.0])          # 1.5R is the one asked: not twice
        mine = next(x for x in T if x["mine"])
        self.assertEqual((mine["r"], mine["price"], mine["target"], mine["avg_net"]), (1.5, 101.5, r["target"], r["avg_net"]))
        self.assertEqual(sum(1 for x in T if x.get("best")), 1)
        self.assertEqual(next(x for x in T if x.get("best"))["avg_net"], max(x["avg_net"] for x in T))
        firsts = [x["target"] for x in T]
        self.assertEqual(firsts, sorted(firsts, reverse=True))                # nearer targets come first more often

    def test_neither_by_315_has_its_average(self):
        r = odds.simulate(sessions(20, swing=0.001), "BUY", 100, 90, 115, AT_10, n=1000)
        self.assertGreater(r["open"], 90)
        self.assertIsNotNone(r["open_r"])

    def test_touch_and_close_use_the_same_replays(self):
        a = odds.simulate(sessions(20), "BUY", 100, 99.5, 101, AT_10, n=2000, step=15)
        b = odds.simulate(sessions(20), "BUY", 100, 99.5, 101, AT_10, n=2000, step=15, stop_close=True)
        self.assertGreaterEqual(b["target"], a["target"])                    # only closes stop: never fewer targets


if __name__ == "__main__":
    unittest.main()
