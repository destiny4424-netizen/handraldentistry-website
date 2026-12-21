"""HTF-KLB Day (owner, 21 Dec 2026): NIFTY's direction at 9:25, top gainers / losers, the strongest sector, then a
5-minute candle clear of the green (red) line after crossing it; SL its low (high), 1:2, cost at 1:1.
    cd _trade && python3 -m unittest discover tests
"""
import os
import sys
import tempfile
import unittest
from datetime import datetime
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("MT_DATA_DIR", tempfile.mkdtemp())
import klbday as kd  # noqa: E402

IST = kd.IST
D_PREV = datetime(2026, 12, 18).date()          # Friday
D0 = datetime(2026, 12, 21).date()              # Monday


def ts(d, hm):
    h, m = map(int, hm.split(":"))
    return int(datetime(d.year, d.month, d.day, h, m, tzinfo=IST).timestamp())


def prev_day(hi_pm=100.0, lo_pm=96.0, close=98.0):
    """Friday's 75 five-minute candles: the 1:15-3:30 part between lo_pm and hi_pm, the last close `close`."""
    out = []
    for i in range(75):
        t = ts(D_PREV, "09:15") + 300 * i
        pm = kd._hm(t) >= "13:15"
        h, l = (hi_pm, lo_pm) if pm and i in (60, 61) else (98.5, 97.5)
        out.append({"t": t, "o": 98.0, "h": h, "l": l, "c": 98.0 if i < 74 else close, "v": 1000})
    return out


def today(rows):
    """Monday's candles from 9:15: rows of (o, h, l, c)."""
    return [{"t": ts(D0, "09:15") + 300 * i, "o": o, "h": h, "l": l, "c": c, "v": 1000} for i, (o, h, l, c) in enumerate(rows)]


START = ts(D0, "09:25")


class Picks(unittest.TestCase):
    SECTOR = {"A1": "Banks", "A2": "Banks", "A3": "Banks", "B1": "IT", "B2": "IT", "C1": "Metals", "C2": "Metals"}

    def sec(self, s):
        return self.SECTOR.get(s, "Others")

    def test_bias(self):
        self.assertEqual(kd.day_bias(0.5), "BUY")
        self.assertEqual(kd.day_bias(-0.62), "SELL")
        self.assertIsNone(kd.day_bias(0.49))
        self.assertIsNone(kd.day_bias(None))

    def test_flat_nifty_no_trades(self):
        s = kd.select({"A1": 2.0}, {"A1": True}, 0.3, self.sec)
        self.assertIsNone(s["side"])
        self.assertEqual(s["picks"], [])

    def test_buying_day_strongest_sector_in_the_top_list(self):
        moves = {"A1": 1.0, "A2": 0.8, "A3": 0.9, "B1": 3.0, "B2": -2.5, "C1": 2.0, "C2": 1.8}
        liq = {k: True for k in moves}
        s = kd.select(moves, liq, 0.7, self.sec, top=3)
        self.assertEqual(s["side"], "BUY")
        self.assertEqual([x["sym"] for x in s["list"]], ["B1", "C1", "C2"])
        self.assertEqual(s["sector"]["name"], "Metals")         # Metals +1.9% avg beats IT +0.25% and Banks +0.9%
        self.assertEqual([x["sym"] for x in s["picks"]], ["C1", "C2"])

    def test_low_liquidity_left_out(self):
        moves = {"A1": 1.0, "A2": 0.8, "C1": 5.0, "C2": 4.0}
        s = kd.select(moves, {"A1": True, "A2": True, "C1": False, "C2": False}, 0.6, self.sec)
        self.assertEqual(s["sector"]["name"], "Banks")
        self.assertNotIn("C1", [x["sym"] for x in s["list"]])

    def test_selling_day_takes_losers(self):
        moves = {"A1": -1.0, "A2": -1.4, "B1": 0.5, "B2": 0.2}
        s = kd.select(moves, {k: True for k in moves}, -0.8, self.sec)
        self.assertEqual(s["side"], "SELL")
        self.assertEqual([x["sym"] for x in s["list"]], ["A2", "A1"])
        self.assertEqual(s["sector"]["name"], "Banks")

    def test_pct_at_925(self):
        bars = prev_day(close=100.0) + today([(100, 100.5, 99.8, 100.2), (100.2, 101, 100.1, 101.0), (101, 102, 101, 102)])
        pct, pc, px = kd.pct_at(bars, D0)
        self.assertEqual((pc, px), (100.0, 101.0))               # the 9:20 candle's close, not the 9:25 one
        self.assertAlmostEqual(pct, 1.0)


class Lines(unittest.TestCase):
    def test_morning_uses_yesterdays_afternoon_candle(self):
        bars = prev_day(hi_pm=100.0, lo_pm=96.0) + today([(98, 99, 97.8, 98.5)])
        self.assertEqual(kd.lines(bars)[-1], (100.0, 96.0))

    def test_afternoon_uses_this_morning(self):
        rows = [(98, 99 + (i == 10) * 3, 97, 98) for i in range(48)]      # 9:15-13:10: high 102
        bars = prev_day() + today(rows)
        self.assertEqual(kd.lines(bars)[-1][0], 100.0)                    # 13:10 candle: still Friday's afternoon
        bars = prev_day() + today(rows + [(98, 98.5, 97.5, 98)])
        self.assertEqual(kd.lines(bars)[-1], (102.0, 97.0))               # 13:15 candle: this morning's 4 hours


class Trade(unittest.TestCase):
    def run_plan(self, rows, side="BUY", now_ts=None):
        return kd.plan(prev_day(hi_pm=100.0, lo_pm=96.0) + today(rows), D0, side, START, now_ts)

    def test_cross_then_clear_candle_then_target(self):
        rows = [(99, 99.6, 99.0, 99.5),            # 9:15 below the green line 100
                (99.5, 100.4, 99.4, 100.3),        # 9:20 crosses (low under 100, close above)
                (100.3, 101.0, 100.2, 100.8),      # 9:25 wholly above: buy 100.8, SL 100.2 (1R 0.6), target 102.0
                (100.8, 101.5, 100.7, 101.4),      # 1:1 = 101.4 reached: stop to cost
                (101.4, 102.1, 101.2, 102.0)]      # target
        st = self.run_plan(rows)
        self.assertEqual(st["state"], "done")
        self.assertEqual((st["entry"], st["sl0"], st["tgt"]), (100.8, 100.2, 102.0))
        self.assertEqual(st["result"], "Target hit")
        self.assertEqual(st["be_at"], "09:35")
        self.assertAlmostEqual(st["r"], 2.0 - 0.05 / 100 * 100.8 / 0.6, places=2)
        self.assertEqual(st["crossed_at"], "09:25")

    def test_waits_for_a_clear_candle(self):
        rows = [(99.5, 100.4, 99.4, 100.3),        # crosses
                (100.3, 100.6, 99.9, 100.5),       # touches the line again: a new crossing, no entry
                (100.5, 100.9, 100.1, 100.8)]      # clear: entry here
        st = self.run_plan(rows)
        self.assertEqual(st["state"], "trade")
        self.assertEqual((st["entry"], st["sl"]), (100.8, 100.1))

    def test_close_back_below_starts_again(self):
        rows = [(99.5, 100.4, 99.4, 100.3), (100.3, 100.4, 99.5, 99.7), (99.7, 100.6, 100.05, 100.5)]
        st = self.run_plan(rows)
        self.assertEqual(st["state"], "watch")                  # the 9:25 candle closed below: the clear one isn't after a crossing
        self.assertIsNone(st["entry"])

    def test_stop_at_cost_after_one_to_one(self):
        rows = [(99.5, 100.4, 99.4, 100.3), (100.3, 101.0, 100.2, 100.8),
                (100.8, 101.45, 100.9, 101.3),     # 1:1 (101.4) reached: SL -> 100.8
                (101.3, 101.3, 100.7, 100.9)]      # back to cost
        st = self.run_plan(rows)
        self.assertEqual(st["result"], "Stopped at cost")
        self.assertLess(st["r"], 0)
        self.assertGreater(st["r"], -0.2)                       # only the costs

    def test_stop(self):
        rows = [(99.5, 100.4, 99.4, 100.3), (100.3, 101.0, 100.2, 100.8), (100.8, 100.9, 100.1, 100.3)]
        st = self.run_plan(rows)
        self.assertEqual(st["result"], "Stopped")
        self.assertLess(st["r"], -1)

    def test_sell_mirror_on_the_red_line(self):
        rows = [(96.5, 96.6, 95.7, 95.8),          # crosses the red line 96
                (95.8, 95.9, 95.2, 95.3),          # wholly below: sell 95.3, SL 95.9, target 94.1
                (95.3, 95.4, 94.0, 94.2)]
        st = self.run_plan(rows, "SELL")
        self.assertEqual((st["entry"], st["sl0"], st["tgt"]), (95.3, 95.9, 94.1))
        self.assertEqual(st["result"], "Target hit")

    def test_nothing_before_925(self):
        rows = [(99.5, 100.4, 99.4, 100.3), (100.3, 101.0, 100.2, 100.8)]
        st = self.run_plan(rows, now_ts=ts(D0, "09:24"))
        self.assertEqual(st["state"], "crossed")               # the 9:20 candle isn't closed yet
        st = self.run_plan(rows, now_ts=ts(D0, "09:25"))
        self.assertEqual(st["state"], "trade")                 # the clear 9:20 candle closes at 9:25: allowed

    def test_clear_candle_before_the_picks_is_missed(self):
        rows = [(99.5, 100.4, 99.4, 100.3), (100.3, 101.0, 100.2, 100.8), (100.8, 101.0, 100.5, 100.9)]
        st = kd.plan(prev_day() + today(rows), D0, "BUY", ts(D0, "09:30"))
        self.assertIsNone(st["entry"])

    def test_tiny_stop_skipped(self):
        rows = [(99.5, 100.4, 99.4, 100.3), (100.3, 100.36, 100.3, 100.35)]
        st = self.run_plan(rows)
        self.assertIsNone(st["entry"])
        self.assertIn("skipped", st["events"][-1][1])

    def test_no_entry_after_230(self):
        n = 64                                              # 9:15 + 64*5 = 14:35
        rows = [(99, 99.5, 98.8, 99.2)] * (n - 1) + [(99.5, 100.4, 99.4, 100.3), (100.3, 101.0, 100.2, 100.8)]
        st = self.run_plan(rows)
        self.assertIsNone(st["entry"])
        self.assertEqual(st["state"], "late")

    def test_closed_at_315(self):
        rows = [(99.5, 100.4, 99.4, 100.3), (100.3, 101.0, 100.2, 100.8)] + [(100.8, 101.0, 100.6, 100.9)] * 73
        st = self.run_plan(rows)
        self.assertEqual(st["result"], "Closed at 3:15")


class Alerts(unittest.TestCase):
    """One alert when the trade starts (entry, SL, 1:2 target, the option), one when 1:1 is reached; none for a
    trade that started while the desk was off."""
    @classmethod
    def setUpClass(cls):
        import trade
        cls.trade = trade

    def setUp(self):
        t = self.trade
        self.sent = []
        self.p = [mock.patch.object(t, "ALERTS", mock.Mock(notify=lambda *a, **k: self.sent.append((a, k)))),
                  mock.patch.dict(t.KLBD, sel={"side": "BUY", "nifty_pct": 0.72, "sector": {"name": "Metals", "pct": 1.9}})]
        for p in self.p:
            p.start()
        t.KLBD_SEEN.clear()

    def tearDown(self):
        for p in self.p:
            p.stop()

    def row(self, **kw):
        r = {"sym": "TATASTEEL", "side": "BUY", "rank": 2, "pct": 2.4, "line": 150.0, "crossed_at": "10:05",
             "entry": 151.0, "sl": 150.5, "sl0": 150.5, "tgt": 152.0, "trade_t": ts(D0, "10:10"), "be_at": None,
             "opt": {"label": "TATASTEEL 150 CE", "entry": 4.0, "sl": 3.2, "t1": 5.6}}
        r.update(kw)
        return r

    def at(self, hm):
        h, m = map(int, hm.split(":"))
        return datetime(D0.year, D0.month, D0.day, h, m, tzinfo=IST)

    def test_entry_then_cost_each_once(self):
        t = self.trade
        t.klbday_alerts("2026-12-21", [self.row()], self.at("10:11"))
        t.klbday_alerts("2026-12-21", [self.row()], self.at("10:12"))
        self.assertEqual(len(self.sent), 1)
        (kind, title, body), kw = self.sent[0]
        self.assertEqual((kind, title), ("klbday", "▲ BUY TATASTEEL · HTF-KLB Day"))
        for want in ("NIFTY +0.72% at 9:25", "Metals the strongest sector +1.90%", "#2 gainer +2.40%", "green line 150.00",
                     "crossed 10:05", "Entry 151.00", "SL 150.50 (candle low)", "Target 152.00 (1:2)",
                     "At 1:1 (151.50) move the SL to cost", "BUY TATASTEEL 150 CE"):
            self.assertIn(want, body)
        self.assertEqual(kw["url"], "/#klbday/TATASTEEL")
        t.klbday_alerts("2026-12-21", [self.row(be_at="10:20", sl=151.0)], self.at("10:21"))
        t.klbday_alerts("2026-12-21", [self.row(be_at="10:20", sl=151.0)], self.at("10:22"))
        self.assertEqual(len(self.sent), 2)
        self.assertEqual(self.sent[1][0][1], "TATASTEEL: 1:1 reached, move the stop to cost")

    def test_no_backlog_after_a_restart(self):
        t = self.trade
        t.klbday_alerts("2026-12-21", [self.row(be_at="10:20")], self.at("11:30"))
        self.assertEqual(self.sent, [])
        self.assertEqual(t.KLBD_SEEN["2026-12-21"]["TATASTEEL"]["entry"], "missed")

    def test_alert_kind_listed(self):
        import alerts
        self.assertIn("klbday", alerts.KINDS)


if __name__ == "__main__":
    unittest.main()
