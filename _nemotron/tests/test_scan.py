import sys
import unittest
from datetime import datetime, time, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import demo  # noqa: E402
import scan  # noqa: E402
from scan import IST  # noqa: E402


def bars(prices, start, step, vol=1000):
    out = []
    for i, p in enumerate(prices):
        prev = prices[i - 1] if i else p
        out.append({"t": int((start + step * i).timestamp()), "o": prev, "h": max(p, prev) * 1.001,
                    "l": min(p, prev) * 0.999, "c": p, "v": vol})
    return out


class Indicators(unittest.TestCase):
    def test_ema_and_rsi(self):
        self.assertEqual(scan.ema([1, 1, 1], 3), [1, 1, 1])
        self.assertAlmostEqual(scan.ema([0, 10], 3)[-1], 5)
        self.assertEqual(scan.rsi(list(range(30))), 100.0)
        self.assertEqual(scan.rsi(list(range(30, 0, -1))), 0.0)
        self.assertEqual(scan.rsi([1, 2]), 50.0)

    def test_vwap_atr_tick(self):
        rows = [{"h": 11, "l": 9, "c": 10, "v": 1}, {"h": 21, "l": 19, "c": 20, "v": 3}]
        self.assertAlmostEqual(scan.vwap(rows), 17.5)
        self.assertAlmostEqual(scan.atr(rows), 11)
        self.assertEqual(scan.tick(100.023), 100.0)
        self.assertEqual(scan.tick(100.03), 100.05)


class Intraday(unittest.TestCase):
    def session(self, today_prices, today_vol):
        day0 = datetime(2026, 12, 1, 9, 15, tzinfo=IST)
        rows = bars([100.0] * 75, day0, timedelta(minutes=5))
        return rows + bars(today_prices, day0 + timedelta(days=1), timedelta(minutes=5), today_vol)

    def test_strong_up_day_is_a_long(self):
        p = scan.intraday("X", self.session([100 + 0.15 * i for i in range(20)], 3000))
        self.assertEqual(p["side"], "LONG")
        self.assertGreaterEqual(p["score"], 80)
        self.assertEqual(p["setup"], "ORB breakout")
        self.assertGreater(p["facts"]["rvol"], 2)
        self.assertTrue(p["stop"] < p["entry"] < p["t1"] < p["t2"])
        risk = p["entry"] - p["stop"]
        self.assertAlmostEqual(p["t1"] - p["entry"], 1.5 * risk, delta=0.1)
        self.assertAlmostEqual(p["t2"] - p["entry"], 2.5 * risk, delta=0.1)
        self.assertGreaterEqual(p["risk_pct"], 0.39)                         # never a hair-trigger stop
        self.assertLessEqual(risk, max(0.6 * p["facts"]["daily_range_avg"], 0.004 * p["entry"]) + 0.06)

    def test_strong_down_day_is_a_short(self):
        p = scan.intraday("X", self.session([100 - 0.15 * i for i in range(20)], 3000))
        self.assertEqual(p["side"], "SHORT")
        self.assertTrue(p["t2"] < p["t1"] < p["entry"] < p["stop"])

    def test_stop_follows_the_daily_range(self):
        # Earlier days swing 4% (96-104); today creeps up in tiny steps. The stop must be at least 0.3 of
        # the 8-rupee daily range away, not the few paise the 5-minute candles would suggest.
        day0 = datetime(2026, 12, 1, 9, 15, tzinfo=IST)
        rows = bars([100 + 4 * ((-1) ** i) for i in range(75)], day0, timedelta(minutes=5))
        rows += bars([100 + 0.15 * i for i in range(20)], day0 + timedelta(days=1), timedelta(minutes=5), 3000)
        p = scan.intraday("X", rows)
        self.assertGreater(p["facts"]["daily_range_avg"], 8)
        self.assertGreaterEqual(p["entry"] - p["stop"], 0.3 * p["facts"]["daily_range_avg"] - 0.05)

    def test_flat_day_and_thin_data_give_nothing(self):
        self.assertIsNone(scan.intraday("X", self.session([100.0] * 20, 1000)))
        self.assertIsNone(scan.intraday("X", self.session([100.0] * 20, 1000)[:10]))


class Swing(unittest.TestCase):
    def daily(self, prices, last_vol=1000):
        rows = bars(prices, datetime.combine(datetime(2026, 1, 1), time(0), IST), timedelta(days=1))
        rows[-1]["v"] = last_vol
        return rows

    def test_breakout_in_uptrend(self):
        prices = [100 + 0.3 * i for i in range(220)] + [166] * 20 + [170]
        p = scan.swing("X", self.daily(prices, 3000))
        self.assertEqual((p["side"], p["setup"]), ("LONG", "20-day breakout"))
        self.assertTrue(any("volume" in r for r in p["reasons"]))
        self.assertTrue(p["stop"] < p["entry"] < p["t1"] < p["t2"])

    def test_trend_without_trigger_is_not_a_pick(self):
        prices = [100 + 0.3 * i for i in range(220)] + [166 + (i % 2) for i in range(20)]
        p = scan.swing("X", self.daily(prices))
        self.assertTrue(p is None or p["setup"] == "Pullback to 20 EMA")

    def test_breakdown_in_downtrend(self):
        prices = [300 - 0.3 * i for i in range(220)] + [234] * 20 + [229]
        p = scan.swing("X", self.daily(prices, 3000))
        self.assertEqual((p["side"], p["setup"]), ("SHORT", "20-day breakdown"))


class Demo(unittest.TestCase):
    def test_demo_candles_scan_and_rank(self):
        ip = [scan.intraday(s, demo.intraday(s)) for s in demo.SYMBOLS]
        sp = [scan.swing(s, demo.daily(s)) for s in demo.SYMBOLS]
        self.assertTrue(any(ip) and any(sp))
        r = scan.rank(ip, 3)
        self.assertLessEqual(len(r), 6)
        longs = [p["score"] for p in r if p["side"] == "LONG"]
        self.assertEqual(longs, sorted(longs, reverse=True))
        self.assertEqual(demo.daily("SBIN"), demo.daily("SBIN"))


if __name__ == "__main__":
    unittest.main()
