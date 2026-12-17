"""Trade updates: every 5 minutes while a trade is open, the buy price, price now and P&L (owner, 17 Dec 2026).
    cd _trade && python3 -m unittest discover tests
"""
import os
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import alerts                                            # noqa: E402


class Push:
    def __init__(self):
        self.sent = []

    def send(self, title, body, tag="", url="/", extra=None):
        self.sent.append({"title": title, "body": body, "tag": tag, "extra": extra})


OPT = {"name": "NIFTY 23 DEC 24500 CALL", "seg": "NSE_FNO", "qty": 75, "avg": 82.5, "ltp": 95.0, "pnl": 937.5}


class Updates(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.t = [datetime(2026, 12, 17, 10, 1)]           # a Thursday
        self.p = Push()
        self.a = alerts.Alerts(self.d, self.p, lambda: self.t[0])

    def tearDown(self):
        shutil.rmtree(self.d)

    def at(self, h, m):
        self.t[0] = self.t[0].replace(hour=h, minute=m)

    def test_text_one_trade(self):
        title, body = self.a.update_text([OPT], 937.5)
        self.assertEqual(title, "NIFTY 23 DEC 24500 CALL: ₹937.50")
        self.assertEqual(body, "Bought 75 @ ₹82.50 · now ₹95.00 · P&L ₹937.50 (+15.2%)")

    def test_text_short_and_several(self):
        short = {"name": "SBIN", "seg": "NSE_EQ", "qty": -10, "avg": 800, "ltp": 790, "pnl": 100}
        title, body = self.a.update_text([OPT, short], 500)
        self.assertEqual(title, "2 open trades: ₹1,037.50")
        self.assertIn("SBIN: Sold 10 @ ₹800.00 · now ₹790.00 · P&L ₹100.00 (+1.2%)", body)
        self.assertIn("Day P&L (with closed trades): ₹500.00", body)

    def test_every_five_minutes(self):
        self.a.primed = True
        self.a.check_updates([OPT])                          # 10:01, trade just seen: the fill alert covers it
        self.assertEqual(self.p.sent, [])
        self.at(10, 4)
        self.a.check_updates([OPT])
        self.assertEqual(self.p.sent, [])
        self.at(10, 5)
        self.a.check_updates([OPT])
        self.at(10, 7)
        self.a.check_updates([OPT])
        self.assertEqual(len(self.p.sent), 1)
        m = self.p.sent[0]
        self.assertEqual((m["tag"], m["extra"]["renotify"]), ("trade-update", True))
        self.assertEqual(m["extra"]["vibrate"], alerts.UPDATE_BUZZ)  # its own buzz
        self.at(10, 10)
        self.a.check_updates([OPT])
        self.assertEqual(len(self.p.sent), 2)
        self.assertEqual(self.a.s["history"], [])            # not kept in the alert list: it would fill it

    def test_setting_and_switch(self):
        self.assertEqual(self.a.update_settings({"update_every": 15}), "")
        self.assertTrue(self.a.update_settings({"update_every": 0}))
        self.a.check_updates([OPT])
        self.at(10, 14)
        self.a.check_updates([OPT])
        self.assertEqual(self.p.sent, [])
        self.at(10, 15)
        self.a.check_updates([OPT])
        self.assertEqual(len(self.p.sent), 1)
        self.a.update_settings({"kinds": [k for k in alerts.KINDS if k != "updates"]})
        self.at(10, 30)
        self.a.check_updates([OPT])
        self.assertEqual(len(self.p.sent), 1)                # switched off

    def test_market_hours_only(self):
        self.at(15, 31)
        self.a.check_updates([OPT])
        self.at(15, 40)
        self.a.check_updates([OPT])
        self.assertEqual(self.p.sent, [])
        mcx = dict(OPT, seg="MCX_COMM", name="CRUDEOIL")     # MCX runs into the evening
        self.at(20, 1)
        self.a.check_updates([mcx])
        self.at(20, 5)
        self.a.check_updates([mcx])
        self.assertEqual(len(self.p.sent), 1)
        self.t[0] += timedelta(days=2)                     # Saturday
        self.a.check_updates([mcx])
        self.t[0] += timedelta(minutes=5)
        self.a.check_updates([mcx])
        self.assertEqual(len(self.p.sent), 1)

    def test_no_trades_no_update(self):
        self.a.check_updates([])
        self.at(10, 5)
        self.a.check_updates([])
        self.assertEqual(self.p.sent, [])


if __name__ == "__main__":
    unittest.main()
