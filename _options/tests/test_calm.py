"""The volatility guard: later, confirmed entries and stops outside the noise."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import optionbacktest as bt  # noqa: E402
import stocks  # noqa: E402

L = {"kind": "CE", "entry": 26040, "sl": 25960, "buf": 40}
LV = {"day": 300.0}                     # normal 5-minute swing ≈ 0.8 × 300 / √72 ≈ 28 points


class IndexGuard(unittest.TestCase):
    def test_not_before_the_open_settles(self):
        g = bt.calm_entry([26000, 26010, 26050], 26050, L, LV, 9 * 60 + 30)
        self.assertFalse(g["ok"])
        self.assertIn("first 30 minutes", g["why"])

    def test_too_wild_no_entry(self):
        hist = [26000, 26090, 25990, 26100, 25980, 26110, 26050]          # ~100-point swings, normal ~28
        g = bt.calm_entry(hist, 26050, L, LV, 10 * 60)
        self.assertFalse(g["ok"])
        self.assertIn("too volatile", g["why"])

    def test_stop_moved_outside_the_noise(self):
        hist = [26000, 26030, 26010, 26040, 26020, 26045, 26060]          # ~24-point swings: tradeable
        g = bt.calm_entry(hist, 26060, L, LV, 10 * 60)
        self.assertTrue(g["ok"])
        self.assertLessEqual(g["sl"], 26060 - 2.5 * bt.noise(hist) + 0.1)  # at least 2.5 × the noise away
        quiet = [26000, 26005, 26010, 26015, 26020, 26025, 26050]
        self.assertEqual(bt.calm_entry(quiet, 26050, L, LV, 10 * 60)["sl"], 25960)   # the wall's stop is already further

    def test_replay_entries_are_later_and_never_tighter(self):
        days = bt.demo_days(30, spot=24500.0, step=50, seed=5)
        trading = sorted(days)
        n = 0
        for d in trading:
            exp = bt.expiry_for(d, trading, "WEEK")
            raw, lv = bt.replay_buys(d, days[d], exp, 75, open_target=True, reading=True)
            calm, _ = bt.replay_buys(d, days[d], exp, 75, open_target=True, reading=True, calm=True)
            for t in calm:
                n += 1
                self.assertGreaterEqual(t["m_in"], bt.EARLIEST)
                same = [r for r in raw if r["setup"] == t["setup"]]
                if same:
                    self.assertGreaterEqual(t["m_in"], same[0]["m_in"] + 5)   # waits at least one more candle
                up = t["leg"].endswith("CE")
                lvl = (t["nifty_in"] - t["sl"]) if up else (t["sl"] - t["nifty_in"])
                self.assertGreater(lvl, 0)
        self.assertGreater(n, 5)


class ExpiryDay(unittest.TestCase):
    def test_expiry_day_rules(self):
        days = bt.demo_days(40, spot=24500.0, step=50, seed=5)
        trading = sorted(days)
        n = 0
        for d in trading:
            exp = bt.expiry_for(d, trading, "WEEK")
            calm, _ = bt.replay_buys(d, days[d], exp, 75, open_target=True, reading=True, calm=True)
            for t in calm:
                self.assertEqual(t["expiry_day"], exp == d)
                if exp == d:
                    n += 1
                    self.assertLessEqual(t["m_in"], bt.EXPIRY_LAST)       # no new entry after 13:30
                    if t["why"] == "expiry time stop":
                        self.assertGreaterEqual(t["mins"], bt.EXPIRY_IDLE)
        self.assertGreater(n, 0)

    def test_backtest_reports_expiry_days_apart(self):
        rep = bt.run(bt.demo_days(30, spot=24500.0, step=50, seed=5), 75, 30, step=50)
        sp = rep["expiry_split"]
        self.assertEqual(sp["expiry"][-1]["trades"] + sp["other"][-1]["trades"], rep["buys"]["trend"][-1]["trades"])
        self.assertTrue(any(l.startswith("Live rule on expiry days") for l in rep["verdict"]))


class StockGuard(unittest.TestCase):
    def bars(self, rng, n=30, last=None):
        out = [{"t": i * 900, "o": 100, "h": 100 + rng / 2, "l": 100 - rng / 2, "c": 100} for i in range(n)]
        for b in out[-4:] if last else []:
            b["h"], b["l"] = 100 + last / 2, 100 - last / 2
        return out

    def test_stop_at_least_one_atr(self):
        g = stocks.calm_stop(self.bars(2.0), {"entry": 101.0, "sl": 100.6}, 1)
        self.assertTrue(g["ok"])
        self.assertAlmostEqual(g["sl"], 99.0, places=1)                  # 1 × ATR (2) under the entry, not 0.4
        g = stocks.calm_stop(self.bars(2.0), {"entry": 101.0, "sl": 98.0}, 1)
        self.assertEqual(g["sl"], 98.0)                                   # the retest's stop is already wider

    def test_too_wild(self):
        g = stocks.calm_stop(self.bars(2.0, last=5.0), {"entry": 101.0, "sl": 100.6}, 1)
        self.assertFalse(g["ok"])
        self.assertIn("too volatile", g["why"])


if __name__ == "__main__":
    unittest.main()
