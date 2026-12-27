import os
import sys
import unittest
from unittest import mock
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import openbreak as ob  # noqa: E402

IST = ob.IST


def ts(d, hm):
    h, m = map(int, hm.split(":"))
    return int(datetime(d.year, d.month, d.day, h, m, tzinfo=IST).timestamp())


def day5(d, closes, start_px=100.0, v=1000):
    """5-minute candles from 9:15 with these closes (open = previous close, high/low just around)."""
    out, px = [], start_px
    for i, c in enumerate(closes):
        t = ts(d, "09:15") + 300 * i
        out.append({"t": t, "o": px, "h": max(px, c) + 0.05, "l": min(px, c) - 0.05, "c": c, "v": v})
        px = c
    return out


def daily(days, hi=100.0, lo=95.0, v=2_000_000, c=98.0):
    return [{"t": ts(d, "09:15"), "o": c, "h": hi, "l": lo, "c": c, "v": v} for d in days]


D0 = datetime(2026, 12, 7).date()             # Monday
PREV = [D0 - timedelta(days=k) for k in (5, 4, 3)]   # Wed, Thu, Fri before



def setUpModule():
    """These tests check the hold-and-release logic on 10:00 times; the rule itself takes any cutoff. The live
    cutoff (9:45 from 27 Dec 2026) is checked in test_given.Cutoff."""
    global _pins
    import given as _g
    _pins = [mock.patch.object(_g, "QUIET_UNTIL", (10, 0)), mock.patch.object(_g, "QUIET_HM", "10:00")]
    for p in _pins:
        p.start()


def tearDownModule():
    for p in _pins:
        p.stop()


class Signal(unittest.TestCase):
    def lv(self):
        return ob.two_day(daily(PREV, v=3_000_000, c=98), D0)

    def test_two_day_levels_and_volume(self):
        lv = ob.two_day(daily(PREV), D0)
        self.assertEqual((lv["hi2"], lv["lo2"], lv["pc"]), (100.0, 95.0, 98.0))
        self.assertFalse(lv["liquid"])                       # 20 lakh × ₹98 = ₹19.6 crore a day: thin
        self.assertTrue(ob.two_day(daily(PREV, v=30_000_000), D0)["liquid"])
        self.assertIsNone(ob.two_day(daily(PREV[:1]), D0))

    def test_both_candles_close_above_the_2_day_high(self):
        today = day5(D0, [100.6, 101.0], start_px=100.2)
        s = ob.signal("X", today, self.lv(), usual915=500)
        self.assertEqual(s["side"], "BUY")
        self.assertEqual(s["entry"], 101.0)
        self.assertLess(s["sl"], 100.15)                     # just under the opening low
        self.assertAlmostEqual(s["t1"], 101 + 2 * (101 - s["sl"]), places=1)
        self.assertEqual(s["vol_x"], 2.0)
        self.assertTrue(s["vol_ok"])
        self.assertNotIn("skip", s)

    def test_tiny_opening_range_stop_at_least_03pct(self):
        today = day5(D0, [100.6, 100.62], start_px=100.58)
        today[0]["l"], today[1]["l"] = 100.57, 100.59
        s = ob.signal("X", today, self.lv())
        self.assertAlmostEqual(s["risk_pct"], 0.3, places=2)

    def test_only_one_candle_above_is_not_the_setup(self):
        self.assertIsNone(ob.signal("X", day5(D0, [100.6, 99.8], start_px=100.2), self.lv()))
        self.assertIsNone(ob.signal("X", day5(D0, [99.9, 100.5], start_px=99.5), self.lv()))

    def test_sell_mirror_and_wide_stop_skipped(self):
        s = ob.signal("X", day5(D0, [94.6, 94.2], start_px=94.8), self.lv())
        self.assertEqual(s["side"], "SELL")
        self.assertGreater(s["sl"], s["entry"])
        wide = ob.signal("X", day5(D0, [101.0, 104.0], start_px=100.1), self.lv())
        self.assertIn("skip", wide)


class Follow(unittest.TestCase):
    def sig(self):
        return {"side": "BUY", "entry": 101.0, "sl": 100.0, "t1": 103.0, "t": ts(D0, "09:25")}

    def test_touch_of_the_stop_is_not_out_only_a_close(self):
        today = day5(D0, [100.6, 101.0, 100.3, 100.1, 100.4])
        today[2]["l"] = 99.5                                  # touched below the stop, closed above
        st = ob.follow(self.sig(), today)
        self.assertEqual(st["status"], "In the trade")
        today.append({"t": today[-1]["t"] + 300, "o": 100.4, "h": 100.5, "l": 99.7, "c": 99.8, "v": 1})
        st = ob.follow(self.sig(), today)
        self.assertEqual(st["status"], "SL hit")
        self.assertLess(st["r"], -1)                          # closed past it, minus costs

    def test_half_at_t1_rest_trails_the_9_ema(self):
        closes = [100.6, 101.0] + [101.3 + 0.3 * i for i in range(8)] + [103.6, 102.0]
        st = ob.follow(self.sig(), day5(D0, closes))
        self.assertTrue(st["t1_at"])
        self.assertEqual(st["status"], "Trailed out on the 9 EMA")
        self.assertAlmostEqual(st["r"], (2 + 1.0) / 2 - 0.05 * 101 / 100, places=2)

    def test_closed_at_315(self):
        closes = [100.6, 101.0] + [101.2] * 73
        st = ob.follow(self.sig(), day5(D0, closes))
        self.assertEqual(st["status"], "Closed at 3:15")

    def test_open_trade_has_its_worth_now(self):
        st = ob.follow(self.sig(), day5(D0, [100.6, 101.0, 101.5]))
        self.assertIsNone(st["r"])
        self.assertGreater(st["now_r"], 0)


class Backtest(unittest.TestCase):
    def test_finds_and_scores_the_days(self):
        days = [D0 + timedelta(days=k) for k in range(5) if (D0 + timedelta(days=k)).weekday() < 5]
        bars, dly = {}, {}
        sec = {"A": "Banks", "B": "Banks", "C": "IT"}
        for sym, up in (("A", True), ("B", True), ("C", False)):
            b, d = [], []
            px = 100.0
            for di, day in enumerate(PREV + days):
                if day >= D0:
                    first = [px + 1.5, px + 2.0] if up else [px + 0.1, px - 0.2]
                    cl = first + ([first[-1]] * 7 + [first[-1] + 0.25 * i for i in range(1, 67)] if up else [px] * 73)
                    one = day5(day, cl, start_px=px + 1.2 if up else px)
                    b += one
                    d.append({"t": ts(day, "09:15"), "o": one[0]["o"], "h": max(x["h"] for x in one),
                              "l": min(x["l"] for x in one), "c": one[-1]["c"], "v": 30_000_000})
                    px = one[-1]["c"]
                else:
                    d.append({"t": ts(day, "09:15"), "o": px, "h": px + 1, "l": px - 1, "c": px, "v": 30_000_000})
            bars[sym], dly[sym] = b, d
        res = ob.backtest(bars, dly, lambda s: sec[s])
        self.assertEqual(res["days"], len(days))
        self.assertTrue(res["trades"])
        self.assertTrue(all(t["sym"] in ("A", "B") for t in res["trades"]))
        self.assertTrue(all(t["sector_ok"] for t in res["trades"]))
        st = res["stats"]["All"]
        self.assertEqual(st["n"], len(res["trades"]))
        self.assertEqual(st["t1_pct"], 100)
        self.assertGreater(st["avg_r"], 0)
        self.assertTrue(all(t["noise"] for t in res["trades"]))          # held to 10:00, then given
        self.assertIn(ob.NO_WAIT, res["stats"])

        self.assertEqual(res["stats"]["All"]["r1"]["n"], st["n"])          # both T1s count every trade
        self.assertEqual(len(res["halves"]), 2)

    def test_a_day_whose_candles_stop_early_still_counts(self):
        sig = {"side": "BUY", "entry": 101.0, "sl": 100.0, "t1": 103.0, "t": ts(D0, "09:25")}
        today = day5(D0, [100.6, 101.0, 101.5, 101.8])                    # no 3:15 candle
        self.assertIsNone(ob.follow(sig, today)["r"])
        st = ob.follow(sig, today, final=True)
        self.assertEqual(st["status"], "Closed at the day's last candle")
        self.assertGreater(st["r"], 0)


class Rule(unittest.TestCase):
    def bt(self, f2, f1, buys, sells):
        mk = lambda a2, a1, n: {"n": n, "avg_r": a2, "r1": {"n": n, "avg_r": a1}}
        return {"stats": {"Sector + vol": mk(f2, f1, 80), "Sector + vol, buys": mk(*buys), "Sector + vol, sells": mk(*sells)}}

    def test_no_backtest_yet(self):
        c = ob.choose(None)
        self.assertEqual(c["t1_r"], 2.0)
        self.assertEqual(c["sides"], {"BUY": None, "SELL": None})

    def test_t1_and_sides_from_the_backtest(self):
        c = ob.choose(self.bt(0.44, 0.5, (0.6, 0.7, 50), (-0.3, -0.2, 30)))
        self.assertEqual(c["t1_r"], 1.0)
        self.assertTrue(c["sides"]["BUY"]["ok"])
        self.assertFalse(c["sides"]["SELL"]["ok"])
        self.assertEqual(c["sides"]["SELL"]["avg_r"], -0.2)                # judged at the T1 chosen
        c = ob.choose(self.bt(0.44, 0.1, (0.6, 0.7, 50), (0.1, 0.1, 10)))
        self.assertEqual(c["t1_r"], 2.0)
        self.assertIsNone(c["sides"]["SELL"])                              # 10 trades: too few to judge

    def test_weak(self):
        rule = ob.choose(self.bt(0.44, 0.5, (0.6, 0.7, 50), (-0.3, -0.2, 30)))
        buy, sell = {"side": "BUY", "vol_ok": True}, {"side": "SELL", "vol_ok": True}
        self.assertIsNone(ob.weak(buy, True, rule))
        self.assertIn("sector", ob.weak(buy, False, rule))
        self.assertIn("volume", ob.weak(dict(buy, vol_ok=False), True, rule))
        self.assertIn("sells with sector + volume lost", ob.weak(sell, True, rule))


if __name__ == "__main__":
    unittest.main()


class MorningNoise(unittest.TestCase):
    """Owner, 12 Dec 2026: trades only after the morning noise: the 9:25 signal is given at 10:00 if it held."""
    def sig(self):
        return {"side": "BUY", "entry": 101.0, "sl": 100.0, "t1": 103.0, "t": ts(D0, "09:25")}

    def test_held_before_10(self):
        today = day5(D0, [100.6, 101.0, 101.1])
        w, state, why = ob.wait_noise(self.sig(), today, now_ts=ts(D0, "09:40"))
        self.assertIsNone(w)
        self.assertEqual(state, "hold")
        self.assertIn("10:00", why)

    def test_given_at_10_from_the_10_price(self):
        today = day5(D0, [100.6, 101.0] + [101.2] * 7 + [101.4])
        w, state, why = ob.wait_noise(self.sig(), today, now_ts=ts(D0, "10:06"))
        self.assertEqual(state, "go")
        self.assertEqual(w["entry"], 101.2)
        self.assertEqual(w["t"], ts(D0, "10:00"))
        self.assertAlmostEqual(w["t1"], 101.2 + 2 * 1.2, places=2)      # T1 still 2R away, from the new entry
        self.assertEqual(w["entry_925"], 101.0)

    def test_stopped_in_the_noise_is_no_trade(self):
        today = day5(D0, [100.6, 101.0, 100.5, 99.8] + [101.0] * 5)
        w, state, why = ob.wait_noise(self.sig(), today, now_ts=ts(D0, "10:10"))
        self.assertIsNone(w)
        self.assertEqual(state, "skip")
        self.assertIn("stop", why)

    def test_ran_away_before_10_not_chased(self):
        today = day5(D0, [100.6, 101.0] + [101.8] * 7)
        w, state, why = ob.wait_noise(self.sig(), today, now_ts=ts(D0, "10:10"))
        self.assertEqual(state, "skip")
        self.assertIn("not chased", why)

    def test_after_10_nothing_changes(self):
        sig = dict(self.sig(), t=ts(D0, "10:15"))
        w, state, _ = ob.wait_noise(sig, day5(D0, [100.6, 101.0]), now_ts=ts(D0, "10:20"))
        self.assertEqual((w, state), (sig, "go"))
