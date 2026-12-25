"""No scans, picks or trades on NSE holidays (owner, 25 Dec 2026: "Today market is closed how u are giving trades").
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

IST = app.IST


class FakeNow(datetime):
    at = None

    @classmethod
    def now(cls, tz=None):
        return cls.at


class Holidays(unittest.TestCase):
    def setUp(self):
        self.saved = (app.DEMO, app.dhan_candles, app.datetime)
        app.DEMO = False
        app.TRADED.clear()
        app.datetime = FakeNow
        self.calls = []

    def tearDown(self):
        app.DEMO, app.dhan_candles, app.datetime = self.saved
        app.TRADED.clear()

    def at(self, y, m, d, hh, mm):
        FakeNow.at = datetime(y, m, d, hh, mm, tzinfo=IST)
        return FakeNow.at

    def candles_on(self, day):
        def fake(*a, **k):
            self.calls.append(a)
            return [{"t": datetime(day.year, day.month, day.day, 9, 15, tzinfo=IST).timestamp(), "o": 1, "h": 1, "l": 1, "c": 1}]
        app.dhan_candles = fake

    def test_christmas_is_closed(self):
        now = self.at(2026, 12, 25, 10, 7)
        self.candles_on(datetime(2026, 12, 24))
        self.assertFalse(app.market_open(now))
        self.assertFalse(app.traded_today())
        self.assertEqual(self.calls, [])                     # on the list: no need to ask Dhan

    def test_weekend_closed_weekday_open(self):
        self.assertFalse(app.market_open(datetime(2026, 12, 26, 11, 0, tzinfo=IST)))
        now = self.at(2026, 12, 28, 11, 0)
        self.candles_on(now)
        self.assertTrue(app.market_open(now))

    def test_unlisted_holiday_is_found_from_nifty(self):
        now = self.at(2027, 3, 22, 10, 30)                   # not on the list
        self.candles_on(datetime(2027, 3, 19))               # NIFTY's last candle: Friday
        self.assertFalse(app.traded_today())
        self.assertFalse(app.market_open(now))
        self.assertEqual(len(self.calls), 1)
        self.assertFalse(app.traded_today())                 # remembered: no new call for 30 minutes
        self.assertEqual(len(self.calls), 1)

    def test_early_morning_counts_as_open_and_rechecks(self):
        self.at(2026, 12, 28, 9, 20)
        self.candles_on(datetime(2026, 12, 24))
        self.assertTrue(app.traded_today())                  # before 9:25: not asked yet
        self.assertEqual(self.calls, [])
        self.at(2026, 12, 28, 9, 26)
        self.assertFalse(app.traded_today())                 # Dhan late with today's first candle
        app.TRADED["t"] = time.time() - 700
        self.at(2026, 12, 28, 9, 37)
        self.candles_on(datetime(2026, 12, 28))
        self.assertTrue(app.traded_today())                  # checked again: open after all

    def test_dhan_down_counts_as_open(self):
        self.at(2026, 12, 28, 11, 0)

        def boom(*a, **k):
            raise RuntimeError("down")
        app.dhan_candles = boom
        self.assertTrue(app.traded_today())


if __name__ == "__main__":
    unittest.main()
