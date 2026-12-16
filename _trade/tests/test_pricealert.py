import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pricealert  # noqa: E402


class PriceAlertTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.t = [1000.0]
        self.sent = []
        self.pa = pricealert.PriceAlerts(self.dir, lambda a, title, body: self.sent.append((a, title, body)), lambda: self.t[0])

    def q(self, ltp, age=0):
        return {"NSE_EQ:1": {"ltp": ltp, "t": self.t[0] - age}}

    def test_direction_from_price_now(self):
        a, err = self.pa.add("NSE_EQ:1", "SBIN", 810, 800)
        self.assertEqual((err, a["dir"]), ("", "above"))
        b, _ = self.pa.add("NSE_EQ:1", "SBIN", 790, 800)
        self.assertEqual(b["dir"], "below")

    def test_fires_once_when_reached(self):
        self.pa.add("NSE_EQ:1", "SBIN", 810, 800, "breakout")
        self.assertEqual(self.pa.check(self.q(809.95)), [])
        hit = self.pa.check(self.q(810.4))
        self.assertEqual(len(hit), 1)
        self.assertEqual(len(self.sent), 1)
        self.assertIn("rose to ₹810.00", self.sent[0][2])
        self.assertIn("breakout", self.sent[0][2])
        self.assertEqual(self.pa.check(self.q(812)), [])        # never twice
        self.assertEqual(self.pa.active_keys(), [])
        self.assertEqual(self.pa.list()[0]["sent_px"], 810.4)

    def test_below_alert(self):
        self.pa.add("NSE_EQ:1", "SBIN", 790, 800)
        self.assertEqual(self.pa.check(self.q(795)), [])
        self.assertEqual(len(self.pa.check(self.q(789))), 1)
        self.assertIn("fell to ₹790.00", self.sent[0][2])

    def test_stale_price_ignored(self):
        self.pa.add("NSE_EQ:1", "SBIN", 810, 800)
        self.assertEqual(self.pa.check(self.q(820, age=60)), [])
        self.assertEqual(self.pa.check({}), [])

    def test_refuses_bad_input(self):
        self.assertTrue(self.pa.add("NSE_EQ:1", "SBIN", "", 800)[1])
        self.assertTrue(self.pa.add("NSE_EQ:1", "SBIN", 0, 800)[1])
        self.assertTrue(self.pa.add("NSE_EQ:1", "SBIN", 800, 800)[1])     # the price now: no direction
        self.assertTrue(self.pa.add("NSE_EQ:1", "SBIN", 810, None)[1])    # no live price

    def test_remove_and_saved(self):
        a, _ = self.pa.add("NSE_EQ:1", "SBIN", 810, 800)
        again = pricealert.PriceAlerts(self.dir, lambda *x: None, lambda: self.t[0])
        self.assertEqual(len(again.list("NSE_EQ:1")), 1)
        self.assertTrue(self.pa.remove(a["id"]))
        self.assertFalse(self.pa.remove(a["id"]))
        self.assertEqual(self.pa.list(), [])

    def test_sent_alerts_go_after_two_days(self):
        self.pa.add("NSE_EQ:1", "SBIN", 810, 800)
        self.pa.check(self.q(811))
        self.t[0] += 3 * 86400
        self.assertEqual(self.pa.list(), [])


if __name__ == "__main__":
    unittest.main()
