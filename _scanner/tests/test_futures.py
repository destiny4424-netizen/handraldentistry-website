"""18 Dec 2026, owner: "use index futures and stock futures instead of equity and index itself".
The intraday scan reads the stock's futures; liquidity and the swing list stay on the stock.
    cd _scanner && python3 -m unittest discover tests
"""
import os
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta

os.environ.setdefault("OBS_SETTINGS_DIR", tempfile.mkdtemp())
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app                                               # noqa: E402

DAY = 86400


def daily(closes, end=None):
    """Daily candles ending yesterday (oldest first)."""
    end = end or (time.time() - DAY)
    n = len(closes)
    return [{"t": int(end - (n - 1 - i) * DAY), "o": c, "h": c + 2, "l": c - 2, "c": c, "v": 2_000_000} for i, c in enumerate(closes)]


class Fetch(unittest.TestCase):
    def setUp(self):
        self.saved = (app.dhan_daily, app.dhan_candles, app.time.sleep, dict(app.FUTURES), dict(app.DAILY))
        self.calls = []
        app.time.sleep = lambda s: None
        app.dhan_daily = lambda sid, seg="NSE_EQ", inst="EQUITY", days=120: (
            self.calls.append(("daily", sid, seg, inst)) or (daily([1000] * 30) if seg == "NSE_EQ" else daily([1005] * 30)))
        app.dhan_candles = lambda sid, interval=app.TIMEFRAME, seg="NSE_EQ", inst="EQUITY": (
            self.calls.append(("candles", sid, seg, inst)) or [])
        app.FUTURES.clear()
        app.DAILY.clear()

    def tearDown(self):
        app.dhan_daily, app.dhan_candles, app.time.sleep = self.saved[:3]
        app.FUTURES.clear(); app.FUTURES.update(self.saved[3])
        app.DAILY.clear(); app.DAILY.update(self.saved[4])
        app.CASH_DAILY.clear(); app.FUT_DAILY.clear()

    def test_reads_the_futures(self):
        app.FUTURES["SBIN"] = "F1"
        _c, _c15, d = app.fetch_stock("SBIN", "E1", False, keep=True)
        self.assertIn(("candles", "F1", "NSE_FNO", "FUTSTK"), self.calls)
        self.assertNotIn(("candles", "E1", "NSE_EQ", "EQUITY"), self.calls)
        self.assertEqual(d[-1]["c"], 1005)                          # the futures' daily levels
        self.assertEqual(app.CASH_DAILY["SBIN"][-1]["c"], 1000)    # the stock's kept for liquidity and swing
        self.assertAlmostEqual(app.fut_basis("SBIN"), 5)

    def test_no_futures_reads_the_stock(self):
        _c, _c15, d = app.fetch_stock("XYZ", "E2", False, keep=True)
        self.assertIn(("candles", "E2", "NSE_EQ", "EQUITY"), self.calls)
        self.assertEqual(d[-1]["c"], 1000)
        self.assertNotIn("XYZ", app.CASH_DAILY)


class Swing(unittest.TestCase):
    def tearDown(self):
        app.CASH_DAILY.clear(); app.FUT_DAILY.clear()

    def test_today_from_the_futures_moved_by_the_premium(self):
        app.CASH_DAILY["SBIN"], app.FUT_DAILY["SBIN"] = daily([1000] * 70), daily([1005] * 70)
        t0 = int(datetime.now(app.IST).replace(hour=9, minute=15, second=0).timestamp())
        c5 = [{"t": t0 + 300 * i, "o": 1010, "h": 1012, "l": 1008, "c": 1011, "v": 100} for i in range(6)]
        d = app.swing_day("SBIN", c5)
        self.assertEqual(len(d), 71)                                 # the stock's 70 days + today
        self.assertEqual((d[-1]["o"], d[-1]["c"], d[-1]["h"]), (1005, 1006, 1007))   # 1010/1011/1012 less 5


class OptionStrikes(unittest.TestCase):
    def test_futures_levels_pick_strikes_by_the_stock(self):
        saved = (app.OPTIONS.get("SBIN"), app.option_chain, app.LOTS.get("SBIN"))
        exp = (datetime.now(app.IST).date() + timedelta(days=20)).isoformat()
        app.OPTIONS["SBIN"] = {exp: {(k, "CE"): str(k) for k in range(950, 1060, 10)}}
        app.LOTS["SBIN"] = 750
        got = []

        def chain(sid, expiry):
            return {"last_price": 1000.0}
        app.option_chain = chain
        real_from = app.options.from_chain
        app.options.from_chain = lambda data, kind, k: got.append(k) or {"ltp": 20.0, "delta": 0.5, "gamma": 0, "oi": 1, "volume": 1}
        try:
            p = app.option_plan("SBIN", "1", "bull", {"entry": 1010, "sl": 1000, "t1": 1030, "t2": 1040}, 1010, False, on_fut=True)
        finally:
            app.options.from_chain = real_from
            app.option_chain = saved[1]
            app.OPTIONS.pop("SBIN", None)
        self.assertEqual(got[0], 1000)                              # futures entry 1010 = stock 1000: ATM 1000
        self.assertEqual(p["entry"], 20.0)                          # entry at the futures' price now: the option now


if __name__ == "__main__":
    unittest.main()
