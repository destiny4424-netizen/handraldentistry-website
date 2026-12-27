"""The morning noise (owner, 12 Dec 2026): nothing is given before 10:00; a setup that confirmed earlier is held
and given at 10:00 only if it still holds (index setups, stock alerts, ★ Best).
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
os.environ.setdefault("MT_DATA_DIR", tempfile.mkdtemp())

import given                                             # noqa: E402
import indexsetup                                        # noqa: E402

IST = timezone(timedelta(hours=5, minutes=30))
DAY = datetime(2026, 12, 11, tzinfo=IST)                 # a Friday


def at(h, m):
    return int(DAY.replace(hour=h, minute=m).timestamp())


def bars(start, closes, bar=300):
    """Candles from start (h, m) with these closes, a little wick each way."""
    t0 = at(*start)
    out, px = [], closes[0]
    for i, c in enumerate(closes):
        out.append({"t": t0 + bar * i, "o": px, "h": max(px, c) + 0.05, "l": min(px, c) - 0.05, "c": c, "v": 0})
        px = c
    return out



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


class AfterNoise(unittest.TestCase):
    """given.after_noise: BUY, entry 100, stop 99, T1 102, confirmed 9:35."""
    def check(self, closes, now=(10, 5)):
        return given.after_noise("BUY", 100.0, 99.0, 102.0, bars((9, 35), closes), at(9, 35), at(*now))

    def test_after_10_nothing_to_do(self):
        self.assertIsNone(given.after_noise("BUY", 100, 99, 102, [], at(10, 0), at(10, 5)))
        self.assertIsNone(given.after_noise("BUY", 100, 99, 102, [], at(11, 30), at(11, 35)))

    def test_held_before_10(self):
        n = self.check([100.1], now=(9, 45))
        self.assertEqual(n["state"], "hold")
        self.assertIn("10:00", n["why"])

    def test_given_at_10_from_the_10_price(self):
        n = self.check([100.1, 100.3, 99.6, 100.2, 100.4])          # 9:35 … 9:55: dipped, held
        self.assertEqual(n["state"], "go")
        self.assertEqual(n["entry"], 100.4)
        self.assertEqual(n["at"], at(10, 0))

    def test_a_close_past_the_stop_in_the_noise(self):
        n = self.check([100.1, 98.9, 100.2, 100.3])
        self.assertEqual(n["state"], "skip")
        self.assertIn("stop", n["why"])

    def test_a_wick_through_the_stop_is_not_out(self):
        b = bars((9, 35), [100.1, 99.5, 100.2])
        b[1]["l"] = 98.5
        n = given.after_noise("BUY", 100, 99, 102, b, at(9, 35), at(10, 5))
        self.assertEqual(n["state"], "go")

    def test_t1_reached_in_the_noise_is_missed(self):
        n = self.check([100.5, 102.1, 100.3])
        self.assertEqual(n["state"], "skip")
        self.assertIn("T1", n["why"])

    def test_ran_away_is_not_chased(self):
        n = self.check([100.5, 100.7, 100.8])
        self.assertEqual(n["state"], "skip")
        self.assertIn("not chased", n["why"])

    def test_too_close_to_the_stop(self):
        n = self.check([99.5, 99.2])
        self.assertEqual(n["state"], "skip")
        self.assertIn("too close", n["why"])

    def test_sell_mirror_and_fifteen_minute_candles(self):
        b = bars((9, 30), [99.9, 99.7], bar=900)               # 9:30 and 9:45 candles; the 9:45 one closes at 10:00
        n = given.after_noise("SELL", 100.0, 101.0, 98.0, b, at(9, 30), at(10, 1), bar=900)
        self.assertEqual((n["state"], n["entry"]), ("go", 99.7))

    def test_noisy(self):
        self.assertTrue(given.noisy(DAY.replace(hour=9, minute=59)))
        self.assertFalse(given.noisy(DAY.replace(hour=10, minute=0)))


class IndexHeld(unittest.TestCase):
    """A setup confirmed at 9:40 on the index: watched until 10:00, then given from the 10:00 price, or not at all."""
    def event(self):
        return [{"kind": "fvg", "name": "BOS + FVG golden pocket", "dir": 1, "level": 100.0, "status": "confirmed",
                 "break_t": at(9, 25), "confirm_t": at(9, 35), "end_t": at(9, 40), "entry": 100.0, "sl": 99.0,
                 "tgt": 103.0, "rr": 3.0}]

    def run_at(self, closes, now):
        b = bars((9, 15), closes)
        with mock.patch.object(indexsetup, "fvg_setups", lambda *a: self.event()):
            v = indexsetup.analyse("NIFTY", b, DAY.replace(hour=now[0], minute=now[1]), odds_n=100)
        return next(r for r in v["rows"] if r["setup"] == "fvg")

    def test_watch_before_10(self):
        r = self.run_at([100.0] * 7, (9, 50))
        self.assertEqual(r["verdict"], "watch")
        self.assertIn("10:00", r["why"])

    def test_given_at_10_rebased(self):
        r = self.run_at([100.0] * 5 + [100.2] * 9 + [100.3] * 2, (10, 20))
        self.assertEqual(r["at"], "10:00")
        self.assertEqual(r["entry"], 100.2)
        self.assertIn("held through the noise", r["noise"])
        self.assertNotEqual(r["verdict"], "watch")

    def test_stopped_in_the_noise(self):
        r = self.run_at([100.0] * 6 + [98.8] + [100.0] * 9, (10, 20))
        self.assertEqual(r["verdict"], "skip")
        self.assertIn("noise", r["why"])


class StockAlertsHeld(unittest.TestCase):
    """Retest / HTF-KLB stock alerts before 10:00 are held, and sent at 10:00 only if they held."""
    @classmethod
    def setUpClass(cls):
        import trade
        cls.trade = trade

    def setUp(self):
        t = self.trade
        self.sent = []
        self.p = [mock.patch.object(t, "ALERTS", mock.Mock(notify=lambda *a, **k: self.sent.append(a))),
                  mock.patch.object(t, "best_option", lambda *a, **k: {"label": "SBIN 800 CE", "entry": 12.0, "sl": 9.0, "t1": 18.0}),
                  mock.patch.object(t, "audit", lambda *a, **k: None),
                  mock.patch.object(t, "odds_gate", lambda rows, kind, tgt="tgt": rows)]
        for p in self.p:
            p.start()
        t.NOISE_HELD.update(day=None, rows=[])

    def tearDown(self):
        for p in self.p:
            p.stop()

    def row(self, sym, confirm):
        return {"sym": sym, "key": "NSE_EQ:1", "side": "BUY", "name": "Opening range high", "level": 99.5, "entry": 100.0,
                "sl": 99.0, "tgt": 103.0, "rr": 3.0, "confirm_t": confirm, "day": DAY.date().isoformat()}

    def test_held_then_sent_at_10_only_if_it_held(self):
        t = self.trade
        with mock.patch.object(t, "now", lambda: DAY.replace(hour=9, minute=46)):
            t.retest_alert([self.row("SBIN", at(9, 30)), self.row("TCS", at(9, 30))])
        self.assertEqual(self.sent, [])                           # held in the noise
        self.assertEqual(len(t.NOISE_HELD["rows"]), 2)
        c15 = {"SBIN": ("NSE_EQ:1", bars((9, 45), [100.3], bar=900)),     # held: 100.3 at 10:00
               "TCS": ("NSE_EQ:2", bars((9, 45), [98.5], bar=900))}       # closed past its stop
        with mock.patch.object(t, "now", lambda: DAY.replace(hour=10, minute=1)), \
                mock.patch.object(t, "MOVERS", mock.Mock(c15=c15)):
            t.noise_release()
        self.assertEqual(len(self.sent), 1)
        kind, title, body = self.sent[0][:3]
        self.assertEqual(kind, "retest")
        self.assertIn("SBIN", title)
        self.assertNotIn("TCS", body)
        self.assertIn("entry 100.30", body)
        self.assertIn("BUY SBIN 800 CE · Entry ~12.00 · Stoploss 9.00 · Target 18.00", body)
        self.assertIn("morning noise", body)
        self.assertEqual(t.NOISE_HELD["rows"], [])

    def test_after_10_sent_at_once_with_the_option(self):
        t = self.trade
        with mock.patch.object(t, "now", lambda: DAY.replace(hour=11, minute=0)):
            t.retest_alert([self.row("SBIN", at(10, 30))])
        self.assertEqual(len(self.sent), 1)
        self.assertIn("Stoploss", self.sent[0][2])


class OddsGate(unittest.TestCase):
    """Stock alerts are not sent when the odds say avoid; the rest carry their odds. The ticket's odds can show the
    setup's real backtest record."""
    @classmethod
    def setUpClass(cls):
        import trade
        cls.trade = trade

    def run_gate(self, word):
        t = self.trade
        o = {"target": 22.1, "grade": {"word": word, "why": "x"}, "avg_net": -0.1 if word == "avoid" else 0.2,
             "targets": [{"r": 1.0, "price": 101, "mine": False, "best": True, "avg_net": 0.4}]}
        with mock.patch.object(t, "odds_bars5", lambda k: []), mock.patch.object(t.odds, "simulate", lambda *a, **k: o), \
                mock.patch.object(t, "ltp_of", lambda k: 100.0), mock.patch.object(t, "audit", lambda *a, **k: None):
            return t.odds_gate([{"sym": "UNIONBANK", "key": "NSE_EQ:1", "side": "SELL", "entry": 202.77, "sl": 204.2,
                                 "tgt": 199.91}], "retest")

    def test_avoid_is_dropped(self):
        self.assertEqual(self.run_gate("avoid"), [])

    def test_ok_is_sent_with_its_odds_and_a_better_target(self):
        r = self.run_gate("ok")
        self.assertEqual(len(r), 1)
        self.assertIn("target first 22.1% · ok · +0.20R a trade after costs", r[0]["odds_line"])
        self.assertIn("a 1.0R target (101.00) pays better", r[0]["odds_line"])

    def test_setup_record(self):
        t = self.trade
        res = {"rows": [{"name": "All", "n": 40, "tgt_pct": 30, "win_pct": 45, "avg_r": -0.1, "pf": 0.8},
                        {"name": "Swing L", "n": 12, "tgt_pct": 50, "win_pct": 58, "avg_r": 0.3, "pf": 1.6},
                        {"name": "Sells", "n": 3, "avg_r": 1.0}]}
        with mock.patch.dict(t.BT, {"retest": {"running": False, "job": "", "error": None, "result": res, "loaded": True}}):
            self.assertEqual(t.setup_record("retest", "Swing L", "SELL")["name"], "Swing L")
            self.assertEqual(t.setup_record("retest", "Swing H (3 Dec)", "SELL")["name"], "All")   # Sells: too few
            self.assertIsNone(t.setup_record("nope"))


if __name__ == "__main__":
    unittest.main()
