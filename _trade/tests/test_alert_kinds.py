"""Alert kinds added after the settings were saved are on (8 Dec 2026: retest alerts were silently off).
    cd _trade && python3 -m unittest discover tests
"""
import json
import os
import shutil
import sys
import tempfile
import unittest
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import alerts                                            # noqa: E402


class Push:
    def __init__(self):
        self.sent, self.urls = [], []

    def send(self, title, body, tag="", url="/", extra=None):
        self.sent.append(title)
        self.urls.append(url)


class Kinds(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.d)

    def make(self, settings=None):
        if settings is not None:
            with open(os.path.join(self.d, "alerts.json"), "w") as f:
                json.dump({"settings": settings}, f)
        p = Push()
        return alerts.Alerts(self.d, p, datetime.now), p

    def test_saved_before_retest_existed(self):
        a, p = self.make({"kinds": ["orders", "pnl", "bot", "rules", "routine", "klb"], "loss_step": 5000})
        self.assertIn("retest", a.cfg()["kinds"])
        self.assertIn("sector", a.cfg()["kinds"])
        a.notify("retest", "Retest confirmed: HAL", "x")
        self.assertEqual(p.sent, ["Retest confirmed: HAL"])

    def test_switched_off_stays_off(self):
        a, p = self.make()
        a.update_settings({"kinds": ["orders", "klb"]})
        b, p2 = self.make()                              # after a restart
        self.assertEqual(b.cfg()["kinds"], ["orders", "klb"])
        b.notify("retest", "Retest confirmed: HAL", "x")
        self.assertEqual(p2.sent, [])

    def test_nothing_saved_means_everything_on(self):
        a, _ = self.make()
        self.assertEqual(a.cfg()["kinds"], list(alerts.KINDS))
        self.assertNotIn("known", a.cfg())


    def test_order_alert_opens_that_order(self):
        a, p = self.make()
        a.primed = True                                  # after the first poll (earlier orders never alert)
        a.check_orders([{"orderId": "52411", "orderStatus": "TRADED", "transactionType": "BUY", "filledQty": 10,
                         "averageTradedPrice": 812.5}], {"52411": "SBIN"})
        self.assertEqual(p.urls, ["/#orders/52411"])

    def test_no_repeat_after_midnight(self):
        """12 Dec 2026: at 12:01 AM every order of the day came again (the list was cleared at midnight while
        Dhan still shows the day's order book)."""
        clock = [datetime(2026, 12, 11, 11, 0)]
        p = Push()
        a = alerts.Alerts(self.d, p, lambda: clock[0])
        a.primed = True
        book = [{"orderId": "1", "orderStatus": "TRADED", "transactionType": "BUY", "filledQty": 65, "averageTradedPrice": 135.9,
                 "updateTime": "2026-12-11 10:59:00"},
                {"orderId": "2", "orderStatus": "REJECTED", "transactionType": "BUY", "updateTime": "2026-12-11 11:00:00"}]
        a.check_orders(book, {})
        self.assertEqual(len(p.urls), 2)
        clock[0] = datetime(2026, 12, 12, 0, 1)                   # midnight: the same order book
        a.check_orders(book, {})
        self.assertEqual(len(p.urls), 2)
        a2 = alerts.Alerts(self.d, p, lambda: clock[0])          # and after a restart, with nothing remembered
        a2.s["seen_orders"] = {}
        a2.primed = True
        a2.check_orders(book, {})
        self.assertEqual(len(p.urls), 2)
        clock[0] = datetime(2026, 12, 16, 10, 0)                  # forgotten after 3 days
        a.check_orders([], {})
        self.assertEqual(a.s["seen_orders"], {})

    def test_old_saved_list_is_kept(self):
        a, p = self.make()
        a.s["seen_orders"] = {"_day": datetime.now().strftime("%Y-%m-%d"), "7": "TRADED"}
        a.primed = True
        a.check_orders([{"orderId": "7", "orderStatus": "TRADED", "transactionType": "BUY"}], {})
        self.assertEqual(p.urls, [])


class Links(unittest.TestCase):
    def test_trade_alert_links_carry_the_stock(self):
        import trade
        self.assertEqual(trade.alert_url("retest", "SBIN"), "/#retest/SBIN")
        self.assertEqual(trade.alert_url("news", "M&M"), "/#news/M%26M")
        self.assertEqual(trade.alert_url("sector", "PSU Banks"), "/#sector/PSU%20Banks")


if __name__ == "__main__":
    unittest.main()
