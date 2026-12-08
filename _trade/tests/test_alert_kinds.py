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
        self.sent = []

    def send(self, title, body, tag="", url="/"):
        self.sent.append(title)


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


if __name__ == "__main__":
    unittest.main()
