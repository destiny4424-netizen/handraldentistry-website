import os
import sys
import unittest
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import stratbt as sb  # noqa: E402

IST = sb.IST
D0 = datetime(2026, 12, 7).date()


def ts(d, hm):
    h, m = map(int, hm.split(":"))
    return int(datetime(d.year, d.month, d.day, h, m, tzinfo=IST).timestamp())


def candles(d, start, closes, step=900):
    out, px = [], closes[0]
    for i, c in enumerate(closes):
        t = ts(d, start) + step * i
        out.append({"t": t, "o": px, "h": max(px, c) + 0.05, "l": min(px, c) - 0.05, "c": c, "v": 1000})
        px = c
    return out


class Play(unittest.TestCase):
    def test_target_touch(self):
        r, st = sb.play("BUY", 100, 99, 102, candles(D0, "10:00", [100.5, 101.5, 102.1]))
        self.assertEqual(st, "Target hit")
        self.assertAlmostEqual(r, 2 - 0.05, places=2)

    def test_stop_only_on_a_close(self):
        after = candles(D0, "10:00", [100.2, 100.1])
        after[0]["l"] = 98.5                                    # a wick through the stop: still in
        r, st = sb.play("BUY", 100, 99, 102, after)
        self.assertEqual(st, "Closed at the day's last candle")
        r, st = sb.play("BUY", 100, 99, 102, after + candles(D0, "10:30", [98.8]))
        self.assertEqual(st, "SL hit")
        self.assertLess(r, -1)

    def test_sell_and_315(self):
        r, st = sb.play("SELL", 100, 101, 98, candles(D0, "15:00", [99.6, 99.5]))
        self.assertEqual(st, "Closed at 3:15")
        self.assertGreater(r, 0)


class Summary(unittest.TestCase):
    def test_rows_and_halves(self):
        trades = [{"day": f"2026-12-0{d}", "side": "BUY" if d % 2 else "SELL", "r": r, "status": "", "at": "10:00"}
                  for d, r in ((1, 1.0), (2, -1.0), (3, 2.0), (4, -0.5))]
        res = sb.summary(trades, [("Buys", lambda t: t["side"] == "BUY"), ("Nobody", lambda t: False)])
        names = [x["name"] for x in res["rows"]]
        self.assertEqual(names, ["All", "Buys"])               # an empty group is left out
        self.assertEqual(res["rows"][0]["n"], 4)
        self.assertEqual(res["rows"][1]["avg_r"], 1.5)
        self.assertEqual(res["rows"][0]["pf"], 2.0)
        self.assertEqual([h["n"] for h in res["halves"]], [2, 2])
        self.assertEqual((res["from"], res["to"], res["days"]), ("2026-12-01", "2026-12-04", 4))

    def test_level_group(self):
        self.assertEqual(sb.level_group("Swing high (3 Dec)"), "Swing high")
        self.assertEqual(sb.level_group("PDH 812.5"), "PDH")


class News(unittest.TestCase):
    def test_trade_day(self):
        days = [D0, D0 + timedelta(days=1), D0 + timedelta(days=2)]
        self.assertEqual(sb.trade_day(ts(D0, "11:00"), days), D0)
        self.assertEqual(sb.trade_day(ts(D0, "15:20"), days), days[1])      # after 3 PM: the next session
        self.assertEqual(sb.trade_day(ts(D0 - timedelta(days=2), "20:00"), days), D0)   # weekend story
        self.assertIsNone(sb.trade_day(ts(days[2], "18:00"), days))

    def test_small_news_is_not_traded(self):
        st = {"sym": "X", "ts": ts(D0, "10:00"), "type": "order", "label": "Order win", "w": 3, "cr": 10, "title": "t"}
        bars = candles(D0 - timedelta(days=3), "09:15", [100] * 60)
        res = sb.news_bt([st], {"X": bars}, lambda s: 100000)
        self.assertEqual(res["rows"][0]["n"], 0)
        self.assertEqual(res["stories"], 1)


class BestRecord(unittest.TestCase):
    def test_given_trades(self):
        days = {"2026-12-07": [{"sym": "SBIN", "side": "BUY", "entry": 800, "sl": 795, "t1": 810, "r": 1.2, "status": "T2 hit",
                                "src": ["Meridian intraday"], "score": 80, "given_at": ts(D0, "09:40"), "t1_at": 1},
                               {"sym": "TCS", "side": "SELL", "entry": 3000, "sl": 3010, "t1": 2980, "r": None,
                                "src": ["HTF-KLB"], "given_at": ts(D0, "10:00")}],
                "2026-12-08": [{"sym": "INFY", "side": "BUY", "entry": 1500, "sl": 1490, "t1": 1520, "r": -1.0,
                                "status": "SL hit", "src": ["HTF-KLB"], "score": 60, "given_at": ts(D0, "13:00")}]}
        res = sb.best_record(days)
        rows = {x["name"]: x for x in res["rows"]}
        self.assertEqual(rows["All"]["n"], 2)                  # the open trade doesn't count yet
        self.assertEqual(rows["All"]["tgt_pct"], 50)
        self.assertEqual(rows["From HTF-KLB"]["n"], 1)
        self.assertEqual(rows["Score 70+"]["avg_r"], 1.2)


class Retest(unittest.TestCase):
    def test_runs_on_sessions_and_trades_confirmed_setups(self):
        bars, px = [], 100.0
        for k in range(8):
            d = D0 - timedelta(days=12) + timedelta(days=k)
            if d.weekday() >= 5:
                continue
            cl = [px + (0.3 * i if k % 2 else -0.2 * i) for i in range(25)]
            bars += candles(d, "09:15", cl)
            px = cl[-1]
        res = sb.retest_bt({"X": bars}, {}, lambda s: None)
        self.assertEqual(res["rows"][0]["name"], "All")
        self.assertTrue(all(t["r"] is not None and t["status"] for t in res["trades"]))


if __name__ == "__main__":
    unittest.main()
