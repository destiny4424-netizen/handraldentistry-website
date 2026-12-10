"""Scheduled events (RBI, Budget, Fed) in the Options Lab.  Run from _options/:  python3 -m unittest discover tests"""
import os
import sys
import unittest
from datetime import date

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import btst  # noqa: E402
import events  # noqa: E402
import livewatch as lw  # noqa: E402
import optionbacktest as bt  # noqa: E402

RBI_DAY = date(2026, 12, 4)                                   # a Friday


class Calendar(unittest.TestCase):
    def test_reads_meridians_calendar(self):
        m = events._from_meridian()
        self.assertIn("2026-12-04", m["RBI"])                  # the same dates as Meridian's _scanner/events.py
        for k in ("FOMC", "RBI", "BUDGET"):
            self.assertTrue(set(m[k]) <= set(events.DATES[k]))

    def test_rbi_day(self):
        self.assertEqual([e["kind"] for e in events.on(RBI_DAY)], ["RBI"])
        self.assertEqual(events.entry_block(RBI_DAY), [(9 * 60 + 45, 10 * 60 + 30)])
        self.assertEqual(events.entry_block(date(2026, 12, 3)), [])

    def test_overnight(self):
        self.assertIn("RBI", events.overnight_risk(date(2026, 12, 3)))          # Thursday before a Friday RBI
        self.assertIn("Fed", events.overnight_risk(date(2026, 12, 9)))          # FOMC night
        self.assertIsNone(events.overnight_risk(date(2026, 12, 2)))
        self.assertIn("Budget", events.overnight_risk(date(2027, 1, 29)))       # Friday before a Monday Budget
        self.assertEqual(events.on(date(2026, 12, 9))[0]["when"], "12:30 AM IST (after midnight)")   # US winter time


LIVE = {"open_target": True, "reading": True, "calm": True, "trend": True}     # the rules the live watcher uses


class EntriesPause(unittest.TestCase):
    def test_no_entry_inside_the_window_in_backtest_and_live(self):
        days = bt.demo_days(40, spot=59000.0, step=100, cycle="MONTH", seed=21)
        trading = sorted(days)
        found = False
        for d in trading:
            exp = bt.expiry_for(d, trading, "MONTH")
            free, _ = bt.replay_buys(d, days[d], exp, 35, step=100, **LIVE)
            if not free:
                continue
            t = free[0]
            win = [(t["m_in"] - 10, t["m_in"] + 10)]          # an "announcement" right on that entry
            held, _ = bt.replay_buys(d, days[d], exp, 35, step=100, blocked=win, **LIVE)
            self.assertFalse(any(win[0][0] <= x["m_in"] <= win[0][1] for x in held))
            w = lw.Watcher("BANKNIFTY", None, 100, blocked=lambda day: win)
            alerts = []
            for m, s, ch in days[d]:
                alerts += w.on_bar(d, m, s, ch, exp.isoformat(), 35)
            self.assertEqual(sorted(a["trade"]["in"] for a in alerts if a["kind"] == "entry"), sorted(x["in"] for x in held))
            found = True
            break
        self.assertTrue(found)


class BtstEvent(unittest.TestCase):
    def test_event_blocks_btst(self):
        from tests.test_btst import PREV, day_bars, levels_of, IV, STEP
        bars = day_bars(True)
        lv = levels_of(bars)
        self.assertEqual(btst.evaluate(bars, PREV, lv, 8, IV, 2, 1, STEP)["signal"], "CE")
        ev = btst.evaluate(bars, PREV, lv, 8, IV, 2, 1, STEP, event="RBI policy decision tomorrow at 10:00 AM")
        self.assertIsNone(ev["signal"])
        chk = next(c for c in ev["common"] if c["name"] == "No big event overnight")
        self.assertEqual((chk["ok"], chk["detail"]), (False, "RBI policy decision tomorrow at 10:00 AM"))


if __name__ == "__main__":
    unittest.main()
