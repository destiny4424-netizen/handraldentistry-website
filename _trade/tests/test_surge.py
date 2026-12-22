"""Sector surge (surge.py): a whole group moving together on heavy volume, and its one alert a day.
    cd _trade && python3 -m unittest discover tests
"""
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(HERE)), "_scanner"))
import surge                                             # noqa: E402

IST = timezone(timedelta(hours=5, minutes=30))
TODAY = datetime(2026, 12, 8, tzinfo=IST)               # a Tuesday


def bars(move_pct, vol_x=1.0, base=100.0, today_n=6, days=6):
    """`days` quiet sessions, then today's first `today_n` candles drifting to `move_pct` with vol_x the usual volume."""
    dates, d = [], TODAY - timedelta(days=1)
    while len(dates) < days:
        if d.weekday() < 5:
            dates.append(d)
        d -= timedelta(days=1)
    out = []
    for day in reversed(dates):
        for k in range(25):
            out.append({"t": int(day.replace(hour=9, minute=15).timestamp()) + 900 * k, "o": base, "h": base + 0.2,
                        "l": base - 0.2, "c": base, "v": 1000})
    for k in range(today_n):
        c = base * (1 + move_pct / 100 * (k + 1) / today_n)
        out.append({"t": int(TODAY.replace(hour=9, minute=15).timestamp()) + 900 * k, "o": c, "h": c, "l": c, "c": c,
                    "v": 1000 * vol_x})
    return out


SECTOR = {"HAL": "Capital Goods", "BEL": "Capital Goods", "BDL": "Capital Goods", "MAZDOCK": "Capital Goods",
          "LT": "Capital Goods", "SIEMENS": "Capital Goods", "ABB": "Capital Goods", "BHEL": "Capital Goods",
          "TCS": "IT", "INFY": "IT", "WIPRO": "IT"}.get


def c15(**moves):
    return {s: (f"NSE_EQ:{s}", bars(*m) if isinstance(m, tuple) else bars(m)) for s, m in moves.items()}


class Surge(unittest.TestCase):
    def test_defence_rally_seen_while_capital_goods_is_quiet(self):
        c = c15(HAL=(5, 3), BEL=(4, 2.5), BDL=(3.5, 2), MAZDOCK=(2.5, 2), LT=-0.2, SIEMENS=0.1, ABB=-0.3, BHEL=0.2,
                TCS=0.1, INFY=-0.1, WIPRO=0.2)
        got = surge.find(c, SECTOR)
        self.assertEqual([(g["group"], g["side"]) for g in got], [("Defence", "BUY")])
        g = got[0]
        self.assertEqual((g["n"], g["with"]), (4, 4))
        self.assertEqual([x["sym"] for x in g["leaders"]], ["HAL", "BEL", "BDL"])
        self.assertAlmostEqual(g["leaders"][0]["pct"], 5, delta=0.01)
        self.assertAlmostEqual(g["rvol"], 2.38, delta=0.01)

    def test_needs_volume_breadth_and_size(self):
        self.assertEqual(surge.find(c15(TCS=(3, 1), INFY=(3, 1.1), WIPRO=(3, 1)), SECTOR), [])          # quiet volume
        self.assertEqual(surge.find(c15(TCS=(6, 2), INFY=(4, 2), WIPRO=(-1, 2)), SECTOR), [])          # 2 of 3 agree
        self.assertEqual(surge.find(c15(TCS=(1, 3), INFY=(1, 3), WIPRO=(1, 3)), SECTOR), [])           # small move
        self.assertEqual(surge.find(c15(HAL=(5, 3), BEL=(5, 3)), lambda s: None), [])                 # 2 stocks only

    def test_selling_too(self):
        got = surge.find(c15(TCS=(-3, 2), INFY=(-2.5, 2), WIPRO=(-2, 2)), SECTOR)
        self.assertEqual([(g["group"], g["side"], g["leaders"][0]["sym"]) for g in got], [("IT", "SELL", "TCS")])

    def test_alerted_once_a_day_from_the_scan(self):
        import movers
        got = []
        m = movers.Movers(None, None, lambda: TODAY.replace(hour=10, minute=46), lambda: {},
                          liq_fn=lambda: {"min_turnover_cr": 0, "min_avg_lakh": 0, "min_rvol": 0},
                          on_surge=lambda g: got.append(g))
        m.c15 = c15(HAL=(5, 3), BEL=(4, 2.5), BDL=(3.5, 2), MAZDOCK=(2.5, 2))
        m.run_klb(alert=True)
        self.assertEqual([[g["group"] for g in x] for x in got], [["Defence"]])
        self.assertEqual(m.sectors["surges"][0]["group"], "Defence")
        m.run_klb(alert=True)
        self.assertEqual(len(got), 1)


class AlertOnlyInMarketHours(unittest.TestCase):
    """Owner, 22 Dec 2026: Monday's Defence surge came at 12:51, 1:01 and 1:21 AM: every restart of the desk (each
    update) scanned at start-up and the "sent" list was only in memory. Now: weekdays 9:15-3:30 only, today's surges
    only, and once a group a day across restarts."""
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("MT_DATA_DIR", tempfile.mkdtemp())
        import trade
        cls.trade = trade

    def setUp(self):
        self.sent = []
        self.p = [mock.patch.object(self.trade, "ALERTS", mock.Mock(notify=lambda *a, **k: self.sent.append(a))),
                  mock.patch.object(self.trade, "DATA", __import__("pathlib").Path(tempfile.mkdtemp()))]
        for p in self.p:
            p.start()

    def tearDown(self):
        for p in self.p:
            p.stop()

    def group(self, day):
        return {"group": "Defence", "side": "BUY", "pct": 1.6, "n": 8, "with": 7, "rvol": 2.5, "day": day,
                "leaders": [{"sym": "HAL", "pct": 4.0, "last": 5764.5}]}

    def at(self, d, h, m):
        return lambda: datetime(d.year, d.month, d.day, h, m, tzinfo=IST)

    def test_not_at_night_nor_for_yesterday(self):
        t = self.trade
        tue = datetime(2026, 12, 22, tzinfo=IST)
        with mock.patch.object(t, "now", self.at(tue, 0, 51)):
            t.surge_alert([self.group("2026-12-21")])            # Monday's surge after midnight: no
        with mock.patch.object(t, "now", self.at(tue, 9, 30)):
            t.surge_alert([self.group("2026-12-21")])            # still Monday's, in market hours: no
        with mock.patch.object(t, "now", self.at(datetime(2026, 12, 26, tzinfo=IST), 11, 0)):
            t.surge_alert([self.group("2026-12-26")])            # a Saturday: no
        self.assertEqual(self.sent, [])

    def test_once_a_day_even_after_a_restart(self):
        t = self.trade
        tue = datetime(2026, 12, 22, tzinfo=IST)
        with mock.patch.object(t, "now", self.at(tue, 11, 0)):
            t.surge_alert([self.group("2026-12-22")])
            t.surge_alert([self.group("2026-12-22")])            # the next scan, or the desk restarted: saved on disk
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.sent[0][0], "sector")
        self.assertIn("Defence +1.6%", self.sent[0][1])
        with mock.patch.object(t, "now", self.at(tue, 11, 15)):
            t.surge_alert([dict(self.group("2026-12-22"), side="SELL", pct=-1.7)])    # the other way: its own alert
        self.assertEqual(len(self.sent), 2)


if __name__ == "__main__":
    unittest.main()
