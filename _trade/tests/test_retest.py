"""Breakouts confirmed by a retest (retest.py): break -> retest -> confirm, fake-outs, and golden crosses.
    cd _trade && python3 -m unittest discover tests
"""
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import retest                                            # noqa: E402

IST = timezone(timedelta(hours=5, minutes=30))
TODAY = datetime(2026, 12, 2, tzinfo=IST)                # a Wednesday


def ts(day, k):
    return int(day.replace(hour=9, minute=15).timestamp()) + k * 900


def weekdays_before(n):
    d, out = TODAY - timedelta(days=1), []
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d -= timedelta(days=1)
    return list(reversed(out))


def quiet(day, n=25, base=100.0):
    return [{"t": ts(day, k), "o": base - 0.2, "h": base + 0.5, "l": base - 0.5, "c": base + (0.2 if k % 2 else -0.2), "v": 1000}
            for k in range(n)]


def today(events, n=25):
    """Today's 15-minute candles: quiet around 100, with candles k replaced by (o, h, l, c)."""
    out = quiet(TODAY, n)
    for k, (o, h, l, c) in events.items():
        out[k] = {"t": ts(TODAY, k), "o": o, "h": h, "l": l, "c": c, "v": 3000}
    return out


def history():
    return [b for d in weekdays_before(6) for b in quiet(d)]          # highs 100.5, lows 99.5: the key levels


def level_event(evs, side):
    return next(e for e in evs if e["kind"] == "level" and e["dir"] == side and abs(e["level"] - (100.5 if side == 1 else 99.5)) < 1e-6)


class Retest(unittest.TestCase):
    def test_break_retest_confirm(self):
        bars = history() + today({5: (100.4, 101.3, 100.3, 101.2),          # 1. closes above 100.5
                                  6: (101.1, 101.1, 100.55, 100.8),         # 2. back to the level, holds
                                  7: (100.8, 101.5, 100.7, 101.4)}, n=8)   # 3. closes above the retest high
        e = level_event(retest.scan(bars), 1)
        self.assertEqual(e["status"], "confirmed")
        self.assertEqual(e["entry"], 101.4)
        self.assertLess(e["sl"], 100.5)                                     # under the retest low and the level
        self.assertGreater(e["tgt"], e["entry"])
        self.assertEqual((e["break_t"], e["retest_t"], e["confirm_t"]), (ts(TODAY, 5), ts(TODAY, 6), ts(TODAY, 7)))

    def test_fake_out(self):
        bars = history() + today({5: (100.4, 101.0, 100.3, 100.9),          # closes above
                                  6: (100.9, 100.95, 100.0, 100.2)}, n=8)  # ...and closes back below: fake-out
        e = level_event(retest.scan(bars), 1)
        self.assertEqual(e["status"], "fake-out")
        self.assertEqual(e["fail_t"], ts(TODAY, 6))
        self.assertNotIn("entry", e)

    def test_waiting_then_ran_away(self):
        up = {5: (100.4, 101.3, 100.3, 101.2)}
        bars = history() + today(up, n=6)                                   # the breakout is the last candle so far
        self.assertEqual(level_event(retest.scan(bars), 1)["status"], "waiting")     # broke, no retest yet
        for k in range(6, 16):                                              # keeps rising, never comes back
            up[k] = (101 + (k - 5) * 0.5, 101.6 + (k - 5) * 0.5, 100.9 + (k - 5) * 0.5, 101.5 + (k - 5) * 0.5)
        bars = history() + today(up, n=16)
        self.assertEqual(level_event(retest.scan(bars), 1)["status"], "ran away")    # not chased

    def test_retesting(self):
        bars = history() + today({5: (100.4, 101.3, 100.3, 101.2), 6: (101.1, 101.1, 100.55, 100.8)}, n=7)
        self.assertEqual(level_event(retest.scan(bars), 1)["status"], "retesting")

    def test_sell_side(self):
        bars = history() + today({5: (99.6, 99.7, 98.7, 98.8),             # closes below 99.5
                                  6: (98.9, 99.45, 98.9, 99.2),            # back up to it, holds
                                  7: (99.2, 99.3, 98.4, 98.5)}, n=8)       # closes below the retest low
        e = level_event(retest.scan(bars), -1)
        self.assertEqual(e["status"], "confirmed")
        self.assertGreater(e["sl"], 99.5)
        self.assertLess(e["tgt"], e["entry"])

    def test_after_a_fake_out_a_clean_break_counts(self):
        bars = history() + today({5: (100.4, 101.0, 100.3, 100.9), 6: (100.9, 100.95, 100.0, 100.2),
                                  9: (100.3, 101.3, 100.2, 101.2), 10: (101.1, 101.1, 100.55, 100.8),
                                  11: (100.8, 101.5, 100.7, 101.4)}, n=12)
        evs = [e for e in retest.scan(bars) if e["kind"] == "level" and e["dir"] == 1 and abs(e["level"] - 100.5) < 1e-6]
        self.assertEqual([e["status"] for e in evs], ["fake-out", "confirmed"])
        self.assertEqual(retest.best(evs)["status"], "confirmed")

    def test_golden_cross(self):
        bars, px = [], 120.0
        for d in weekdays_before(10):                                       # a long slide, then today a rally
            for k in range(25):
                px -= 0.08
                bars.append({"t": ts(d, k), "o": px + 0.05, "h": px + 0.3, "l": px - 0.3, "c": px, "v": 1000})
        for k in range(25):
            px += 1.2
            bars.append({"t": ts(TODAY, k), "o": px - 1.0, "h": px + 0.3, "l": px - 1.2, "c": px, "v": 3000})
        crosses = [e for e in retest.scan(bars) if e["kind"] == "cross"]
        self.assertTrue(crosses and crosses[0]["dir"] == 1 and crosses[0]["name"].startswith("Golden"))
        self.assertIn(crosses[0]["status"], retest.RANK)


class InTheScan(unittest.TestCase):
    """The 15-minute scan (movers.run_klb) lists them and alerts each confirmation once."""

    def test_listed_and_alerted_once(self):
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "_scanner"))
        import movers
        ok = history() + today({5: (100.4, 101.3, 100.3, 101.2), 6: (101.1, 101.1, 100.55, 100.8),
                                7: (100.8, 101.5, 100.7, 101.4)}, n=8)
        fake = history() + today({5: (100.4, 101.0, 100.3, 100.9), 6: (100.9, 100.95, 100.0, 100.2)}, n=8)
        got = []
        m = movers.Movers(None, None, lambda: datetime.fromtimestamp(ts(TODAY, 8) + 30, IST), lambda: {},
                          liq_fn=lambda: {"min_turnover_cr": 0, "min_avg_lakh": 0, "min_rvol": 0},
                          on_retest=lambda rows: got.append(rows))
        m.c15 = {"GOOD": ("NSE_EQ:1", ok), "FAKE": ("NSE_EQ:2", fake)}
        m.run_klb(alert=True)
        rows = {r["sym"]: r for r in m.retest["rows"]}
        self.assertEqual(rows["GOOD"]["status"], "confirmed")
        # its breakout failed; the close back below is itself a breakdown, now being retested from below
        self.assertEqual((rows["FAKE"]["status"], rows["FAKE"]["side"]), ("retesting", "SELL"))
        self.assertEqual(m.retest["rows"][0]["sym"], "GOOD")                 # confirmed first
        self.assertEqual([r["sym"] for x in got for r in x], ["GOOD"])       # one alert, the confirmation only
        m.run_klb(alert=True)
        self.assertEqual(len(got), 1)                                        # never twice for a stock

    def test_scan_now_checks_the_candle_still_forming(self):
        """Retest "Scan now" (8 Dec 2026): candles that closed since the last scan are taken in as usual, and the
        candle still forming is checked as if it closed now and kept apart; a confirmation on it alerts once."""
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "_scanner"))
        import movers
        bars = history() + today({5: (100.4, 101.3, 100.3, 101.2), 6: (101.1, 101.1, 100.55, 100.8),
                                  7: (100.8, 101.5, 100.7, 101.4)}, n=8)
        mins = []                                    # each 15-minute candle as 15 one-minute ones: o, h, l, ..., c
        for b in bars:
            if b["t"] < ts(TODAY, 0):
                continue
            for m in range(15 if b["t"] < ts(TODAY, 7) else 5):              # candle 7: 5 minutes in, still forming
                px = b["o"] if m == 0 else b["h"] if m == 1 else b["l"] if m == 2 else b["c"]
                mins.append({"t": b["t"] + 60 * m, "o": px, "h": px, "l": px, "c": px, "v": 100})

        class FakeDhan:
            calls = 0

            def intraday(self, sid, seg, inst, interval, a, b):
                FakeDhan.calls += 1
                assert interval == "1"
                return {k: [c[x] for c in mins] for k, x in (("timestamp", "t"), ("open", "o"), ("high", "h"),
                                                             ("low", "l"), ("close", "c"), ("volume", "v"))}
        got = []
        m = movers.Movers(FakeDhan(), None, lambda: datetime.fromtimestamp(ts(TODAY, 7) + 300, IST), lambda: {},
                          liq_fn=lambda: {"min_turnover_cr": 0, "min_avg_lakh": 0, "min_rvol": 0},
                          on_retest=lambda rows: got.append(rows))
        m.c15 = {"GOOD": ("NSE_EQ:1", bars[:-2])}            # the last scan saw the breakout (candle 5) only
        m.run_klb(alert=True)
        self.assertEqual(m.retest["rows"][0]["status"], "waiting")
        self.assertTrue(m.scan_now())
        self.assertEqual(FakeDhan.calls, 1)
        self.assertEqual(m.c15["GOOD"][1][-1]["t"], ts(TODAY, 6))           # candle 6 closed: taken in; 7 isn't
        self.assertEqual(m.retest["rows"][0]["status"], "retesting")        # the usual list moved on
        live = m.live["rows"]
        self.assertEqual([(r["sym"], r["status"], r["live"]) for r in live], [("GOOD", "confirmed", True)])
        self.assertEqual((live[0]["entry"], m.live["closes"]), (101.4, "11:15"))
        self.assertEqual([[(r["sym"], r["live"], r["closes"]) for r in x] for x in got], [[("GOOD", True, "11:15")]])
        self.assertEqual(m.job, "")
        self.assertTrue(m.scan_now())
        self.assertEqual(len(got), 1)                                        # "confirming now": once a stock a day
        m.scan_lock.acquire()
        self.assertFalse(m.scan_now())                                       # one scan at a time
        m.scan_lock.release()


if __name__ == "__main__":
    unittest.main()
