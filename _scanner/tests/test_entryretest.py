import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import notify  # noqa: E402
import entryretest as retest  # noqa: E402
import trades  # noqa: E402

IST = timezone(timedelta(hours=5, minutes=30))
T0 = datetime(2026, 12, 14, 10, 0, tzinfo=IST).timestamp()


def bars(*ohlc, t0=T0, step=300):
    return [{"t": t0 + i * step, "o": o, "h": h, "l": l, "c": c, "v": 1000} for i, (o, h, l, c) in enumerate(ohlc)]


BUY = {"side": "bull", "entry": 100.0, "sl": 98.0, "t1": 104.0, "t2": 106.0, "rt": {"state": "waiting"}}
SELL = {"side": "bear", "entry": 100.0, "sl": 102.0, "t1": 96.0, "t2": 94.0, "rt": {"state": "waiting"}}


class RetestStates(unittest.TestCase):
    def run_(self, row, *ohlc, expired=False):
        r = dict(row, rt=dict(row["rt"]))
        return retest.check(r, bars(*ohlc), expired)

    def test_break_retest_hold_confirms(self):
        st = self.run_(BUY, (99.5, 100.2, 99.4, 99.8),    # wick through: not a break
                       (99.8, 101.0, 99.7, 100.8),          # closes above: broke
                       (100.8, 101.2, 100.6, 101.0),        # stays up
                       (101.0, 101.0, 100.1, 100.3),        # back to the level (red): touched
                       (100.3, 100.9, 100.2, 100.8))        # green close above: hold
        self.assertEqual(st["state"], retest.CONFIRMED)
        self.assertEqual(st["price"], 100.8)
        self.assertEqual(st["low"], 100.1)

    def test_touch_and_hold_in_one_candle(self):
        st = self.run_(BUY, (99.8, 101.0, 99.7, 100.8), (100.5, 101.0, 100.05, 100.7))
        self.assertEqual(st["state"], retest.CONFIRMED)

    def test_no_retest_yet_is_broke(self):
        st = self.run_(BUY, (99.8, 101.0, 99.7, 100.8), (100.8, 101.5, 100.7, 101.4))
        self.assertEqual(st["state"], retest.BROKE)

    def test_runs_to_t1_without_retest(self):
        st = self.run_(BUY, (99.8, 101.0, 99.7, 100.8), (100.8, 104.2, 100.7, 103.9),
                       (103.9, 104.0, 100.1, 100.5), (100.5, 101.0, 100.4, 100.9))
        self.assertEqual(st["state"], retest.RAN)

    def test_close_back_below_fails(self):
        st = self.run_(BUY, (99.8, 101.0, 99.7, 100.8), (100.8, 100.9, 99.3, 99.4))
        self.assertEqual(st["state"], retest.FAILED)

    def test_stop_touch_fails(self):
        st = self.run_(BUY, (99.8, 101.0, 99.7, 100.8), (100.8, 100.9, 97.9, 100.2))
        self.assertEqual(st["state"], retest.FAILED)

    def test_hold_candle_too_far_waits(self):
        # touched, then a green candle closing 1.5 R above the level: too far to chase, keep waiting
        st = self.run_(BUY, (99.8, 101.0, 99.7, 100.8), (100.8, 100.9, 100.1, 100.4), (100.4, 103.1, 100.3, 103.0))
        self.assertEqual(st["state"], retest.TOUCHED)

    def test_red_close_above_is_not_a_hold(self):
        st = self.run_(BUY, (99.8, 101.0, 99.7, 100.8), (100.9, 101.0, 100.1, 100.4))
        self.assertEqual(st["state"], retest.TOUCHED)

    def test_expired(self):
        st = self.run_(BUY, (99.8, 101.0, 99.7, 100.8), expired=True)
        self.assertEqual(st["state"], retest.EXPIRED)

    def test_sell_mirror(self):
        st = self.run_(SELL, (100.2, 100.3, 99.0, 99.2), (99.2, 99.9, 99.1, 99.7), (99.7, 99.8, 99.2, 99.3))
        self.assertEqual(st["state"], retest.CONFIRMED)
        self.assertEqual(st["price"], 99.3)

    def test_finished_state_is_kept(self):
        r = dict(BUY, rt={"state": retest.CONFIRMED, "price": 100.8, "sent": 1})
        retest.check(r, bars((100.0, 100.0, 97.0, 97.5)))
        self.assertEqual(r["rt"]["state"], retest.CONFIRMED)

    def test_old_trade_keeps_its_alerts(self):
        r = {k: v for k, v in BUY.items() if k != "rt"}
        retest.check(r, bars((99.8, 101.0, 99.7, 100.8)))
        self.assertEqual(r["rt"]["state"], retest.OLD)
        self.assertTrue(retest.allowed(r))

    def test_allowed(self):
        self.assertFalse(retest.allowed(dict(BUY, rt={"state": "confirmed"})))
        self.assertTrue(retest.allowed(dict(BUY, rt={"state": "confirmed", "sent": 1})))
        self.assertTrue(retest.allowed(dict(BUY, rt={"state": "ran"}, mine={"entry": 1})))
        self.assertFalse(retest.allowed(dict(BUY, rt={"state": "ran"})))

    def test_fresh(self):
        rt = {"confirm_at": T0}
        self.assertTrue(retest.fresh(rt, "intra", T0 + 600))
        self.assertFalse(retest.fresh(rt, "intra", T0 + 3600))
        self.assertTrue(retest.fresh(rt, "swing", T0 + 5 * 3600))
        self.assertFalse(retest.fresh(rt, "swing", T0 + 86400))


class BooksRunTheCheck(unittest.TestCase):
    def test_intraday_book(self):
        book = trades.TradeBook(None)
        book.save = lambda: None
        pick = {"symbol": "ABC", "side": "bull", "price": 99.5,
                "plan": {"basis": "15m", "entry": 100, "sl": 98, "t1": 104, "t2": 106}}
        book._roll = lambda day: None
        self.assertTrue(book.record(pick, T0 - 60))
        cs = bars((99.8, 101.0, 99.7, 100.8), (100.8, 100.9, 100.1, 100.4), (100.4, 100.9, 100.3, 100.8))
        book.update({"ABC": cs[:2]}, T0 + 600)
        self.assertEqual(book.rows[0]["rt"]["state"], retest.TOUCHED)
        self.assertEqual(book.rows[0]["status"], "Triggered")
        book.update({"ABC": cs}, T0 + 900)
        self.assertEqual(book.rows[0]["rt"]["state"], retest.CONFIRMED)
        msg = notify.retest_alert(book.rows[0], "intra")
        self.assertIn("Retest done", msg)
        self.assertIn("Buy now near 100.80", msg)

    def test_intraday_book_expires_at_1445(self):
        book = trades.TradeBook(None)
        book.save = lambda: None
        book._roll = lambda day: None
        t = datetime(2026, 12, 14, 14, 30, tzinfo=IST).timestamp()
        book.record({"symbol": "ABC", "side": "bull", "price": 99.5,
                     "plan": {"basis": "15m", "entry": 100, "sl": 98, "t1": 104, "t2": 106}}, t)
        cs = bars((99.8, 101.0, 99.7, 100.8), (100.8, 101.4, 100.7, 101.3), (101.3, 101.4, 100.1, 100.4),
                  (100.4, 100.9, 100.3, 100.8), t0=t)
        book.update({"ABC": cs}, t + 1200)
        self.assertEqual(book.rows[0]["rt"]["state"], retest.EXPIRED)

    def test_swing_book_uses_daily_closes(self):
        book = trades.SwingBook(None)
        pick_ts = datetime(2026, 12, 10, 15, 0, tzinfo=IST).timestamp()
        book.record({"symbol": "XYZ", "side": "bull", "price": 99,
                     "plan": {"entry": 100, "sl": 95, "t1": 110, "t2": 115}}, pick_ts)
        day = lambda d: datetime(2026, 12, d, 0, 0, tzinfo=IST).timestamp()
        daily = [{"t": day(11), "o": 99, "h": 102, "l": 98.5, "c": 101.5, "v": 1},     # broke on the close
                 {"t": day(14), "o": 101.5, "h": 102, "l": 100.4, "c": 101.8, "v": 1}]  # retest + green hold (forming)
        book.update({"XYZ": daily}, datetime(2026, 12, 14, 11, 0, tzinfo=IST).timestamp())
        self.assertEqual(book.rows[0]["rt"]["state"], retest.BROKE)               # today's candle still forming
        book.update({"XYZ": daily}, datetime(2026, 12, 14, 15, 22, tzinfo=IST).timestamp())
        self.assertEqual(book.rows[0]["rt"]["state"], retest.CONFIRMED)


if __name__ == "__main__":
    unittest.main()
