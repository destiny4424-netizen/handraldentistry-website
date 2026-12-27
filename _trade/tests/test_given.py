"""Given trades (★ Best): the stop counts only on a 5-minute close, a given trade doesn't vanish, every step is logged.
    cd _trade && python3 -m unittest discover tests
"""
import os
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import best                                              # noqa: E402
import given                                             # noqa: E402

IST = timezone(timedelta(hours=5, minutes=30))
DAY = datetime(2026, 12, 11, tzinfo=IST)


def ts(h, m):
    return int(DAY.replace(hour=h, minute=m).timestamp())


def mins(path, start=(9, 15)):
    """1-minute candles from (open, high, low, close) tuples, one a minute from `start`."""
    t0 = ts(*start)
    return [{"t": t0 + 60 * i, "o": o, "h": h, "l": l, "c": c, "v": 1000} for i, (o, h, l, c) in enumerate(path)]


def five(*bars, start=(9, 30)):
    """5-minute candles as 1-minute ones: each (o, h, l, c) spread over 5 minutes (high and low inside, close last)."""
    out = []
    for o, h, l, c in bars:
        out += [(o, o, o, o), (o, h, o, h), (h, h, l, l), (l, l, l, l), (l, max(l, c), min(l, c), c)]
    return mins(out, start)


TR = {"sym": "INDIGO", "side": "BUY", "entry": 100.0, "sl": 98.0, "t1": 103.0, "t2": 104.5, "given_at": ts(9, 30)}


def run(tr, m, now=(15, 30), ltp=None):
    closed, forming = given.bars5(m, ts(*now))
    return given.follow(tr, closed, forming, ltp, ts(*now))


class Stop(unittest.TestCase):
    def test_bars_on_the_five_minute_grid(self):
        closed, forming = given.bars5(mins([(1, 2, 0.5, 1.5)] * 12, (9, 15)), ts(9, 26))
        self.assertEqual([b["t"] for b in closed], [ts(9, 15), ts(9, 20)])
        self.assertEqual(forming["t"], ts(9, 25))
        self.assertEqual(closed[0]["h"], 2)

    def test_a_touch_that_closes_back_is_not_the_stop(self):
        st = run(TR, five((99.5, 100.5, 99.5, 100.2),       # entry
                          (100.2, 100.4, 97.5, 98.6),         # wick to 97.5, closes 98.6: still in
                          (98.6, 101.0, 98.4, 100.8)))
        self.assertEqual(st["status"], "In the trade")
        self.assertTrue(any("Touched the stop" in e[1] and "still in the trade" in e[1] for e in st["events"]))

    def test_a_five_minute_close_past_the_stop_is(self):
        st = run(TR, five((99.5, 100.5, 99.5, 100.2), (100.2, 100.4, 97.5, 97.8)))
        self.assertEqual(st["status"], "SL hit")
        self.assertEqual(st["exit"], 97.8)                    # out at the close, not at the stop
        self.assertLess(st["r"], -1)
        self.assertIn("CLOSED at 97.80", st["events"][-1][1])
        self.assertEqual(st["events"][-1][0], ts(9, 40))       # logged at the candle's close

    def test_before_entry_only_a_close_cancels(self):
        st = run(TR, five((99.0, 99.5, 97.9, 98.5), (98.5, 100.3, 98.4, 100.1)))
        self.assertEqual(st["status"], "In the trade")
        st = run(TR, five((99.0, 99.5, 97.5, 97.7)))
        self.assertTrue(st["status"].startswith("Cancelled"))

    def test_t1_moves_the_stop_to_cost_then_t2(self):
        st = run(TR, five((99.5, 100.5, 99.5, 100.2), (100.2, 103.2, 100.1, 102.8), (102.8, 102.9, 99.8, 100.4)))
        self.assertEqual(st["status"], "T1 hit · stop at cost")   # touched cost, closed above it
        self.assertEqual(st["stop"], 100.0)
        st = run(TR, five((99.5, 100.5, 99.5, 100.2), (100.2, 103.2, 100.1, 102.8), (102.8, 104.6, 102.5, 104.4)))
        self.assertEqual(st["status"], "T2 hit")
        st = run(TR, five((99.5, 100.5, 99.5, 100.2), (100.2, 103.2, 100.1, 102.8), (102.8, 102.9, 99.5, 99.7)))
        self.assertEqual(st["status"], "Stopped at cost after T1")

    def test_live_price_past_the_stop_waits_for_the_close(self):
        m = five((99.5, 100.5, 99.5, 100.2)) + mins([(99, 99, 97.6, 97.7)], (9, 35))
        st = run(TR, m, now=(9, 36), ltp=97.7)
        self.assertEqual(st["status"], "In the trade")
        self.assertIn("out only if the 5-min candle closes there at 09:40", st["note"])

    def test_sell_mirror(self):
        tr = dict(TR, side="SELL", entry=100.0, sl=102.0, t1=97.0, t2=95.5)
        st = run(tr, five((100.5, 100.5, 99.8, 99.9), (99.9, 102.4, 99.8, 101.6)))
        self.assertEqual(st["status"], "In the trade")
        st = run(tr, five((100.5, 100.5, 99.8, 99.9), (99.9, 102.4, 99.8, 102.2)))
        self.assertEqual(st["status"], "SL hit")

    def test_square_off_and_expiry(self):
        st = run(TR, five((99.5, 100.5, 99.5, 100.2), (100.2, 100.6, 100.0, 100.5), start=(15, 10)))
        self.assertEqual(st["status"], "Closed at 3:15")
        tr = dict(TR, given_at=ts(14, 50))
        st = run(tr, five((99.0, 99.5, 98.5, 99.0), (99.0, 99.5, 98.5, 99.0), start=(14, 55)))
        self.assertEqual(st["status"], "Not triggered by 3:00")


class Book(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.t = DAY.replace(hour=9, minute=30)
        self.b = given.Book(os.path.join(self.d, "given.json"), lambda: self.t)

    def tearDown(self):
        shutil.rmtree(self.d)

    ROW = {"sym": "INDIGO", "key": "NSE_EQ:11195", "side": "BUY", "entry": 100.0, "sl": 98.0, "t1": 103.0, "t2": 104.5,
           "score": 71, "src": ["meridian", "klb"], "opt": None}

    def test_given_stays_with_a_reason_and_is_logged(self):
        self.b.sync([self.ROW], ltp_of=lambda k: 99.6)
        self.t += timedelta(minutes=5)
        self.b.sync([], {"INDIGO|BUY": best.WHY["chasing"]})            # INDIGO, 11 Dec: gone after 5 minutes
        v = self.b.view(DAY.strftime("%Y-%m-%d"))
        self.assertEqual(len(v["rows"]), 1)
        r = v["rows"][0]
        self.assertFalse(r["done"])
        self.assertFalse(r["listed"])
        self.assertEqual([x["at"] for x in r["log"]], ["09:30", "09:35"])
        self.assertIn("Given: BUY INDIGO · entry 100.00 · SL 98.00", r["log"][0]["text"])
        self.assertIn("from meridian, klb", r["log"][0]["text"])
        self.assertIn("Off the Best list: price already more than 0.6R past the entry", r["log"][1]["text"])
        self.t += timedelta(minutes=5)
        self.b.sync([self.ROW])
        self.assertIn("Back on the Best list", self.b.view()["rows"][0]["log"][-1]["text"])
        self.assertEqual(len(self.b.view()["rows"]), 1)                    # not given twice

    def test_follows_and_saves(self):
        self.b.sync([self.ROW])
        self.b.update(lambda tr: five((99.5, 100.5, 99.5, 100.2), (100.2, 100.4, 97.5, 97.8)), None, now_ts=ts(10, 0))
        b2 = given.Book(os.path.join(self.d, "given.json"), lambda: self.t)        # after a restart
        r = b2.view()["rows"][0]
        self.assertEqual(r["status"], "SL hit")
        self.assertTrue(r["done"])
        self.assertTrue(any("CLOSED at 97.80" in x["text"] for x in r["log"]))
        self.assertEqual(b2.open_keys(), [])
        b2.sync([self.ROW])                                                # the same levels again: not re-given
        self.assertEqual(len(b2.view()["rows"]), 1)


class Why(unittest.TestCase):
    def test_build_says_why_a_stock_is_not_listed(self):
        view = {"ok": True, "intraday": {"rows": [{"sym": "INDIGO", "side": "BUY", "entry": 100, "sl": 98, "t1": 103,
                                                   "status": "SL hit", "r": -1}]}}
        v = best.build(view, {}, [], {}, [], set(), lambda k: None, DAY.replace(hour=10))
        self.assertIn("SL hit", v["why"]["INDIGO|BUY"])


class Cutoff(unittest.TestCase):
    """Owner, 27 Dec 2026: "cut morning noise to 9:45 ... let scanner provide trade from 9:45 not 10"."""
    def test_trades_given_from_9_45(self):
        import given as g
        from datetime import datetime as dt
        self.assertEqual((g.QUIET_UNTIL, g.QUIET_HM), ((9, 45), "9:45"))
        self.assertTrue(g.noisy(dt(2026, 12, 28, 9, 44)))
        self.assertFalse(g.noisy(dt(2026, 12, 28, 9, 45)))
        self.assertEqual(dt.fromtimestamp(g.quiet_cut(dt(2026, 12, 28).date()), g.IST).strftime("%H:%M"), "09:45")


if __name__ == "__main__":
    unittest.main()
