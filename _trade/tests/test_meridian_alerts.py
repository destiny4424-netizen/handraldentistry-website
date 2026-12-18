"""Meridian intraday picks as Trading Desk alerts: one when the pick is given, one when its entry triggers
(owner, 19 Dec 2026: INDIGO triggered and no alert came).
    cd _trade && python3 -m unittest discover tests
"""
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

    def send(self, title, body, tag="", url="/", extra=None):
        self.sent.append({"title": title, "body": body, "tag": tag, "url": url})


def pick(sym="INDIGO", side="BUY", status="Waiting for trigger", **kw):
    r = {"sym": sym, "side": side, "status": status, "entry": 4520.0, "sl": 4480.0, "t1": 4560.0, "t2": 4600.0,
         "score": 72, "nifty": "with",
         "opt": {"label": "INDIGO 4500 CE", "entry": 120.0, "sl": 100.0, "t1": 140.0, "lot": 150}}
    r.update(kw)
    return r


def view(*rows, **kw):
    return dict({"ok": True, "intraday": {"rows": list(rows)}}, **kw)


class Meridian(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.t = [datetime(2026, 12, 18, 10, 31)]          # a Friday
        self.p = Push()
        self.a = alerts.Alerts(self.d, self.p, lambda: self.t[0])

    def tearDown(self):
        shutil.rmtree(self.d)

    def test_new_pick_then_trigger_each_once(self):
        self.a.check_meridian(view(pick()))
        self.a.check_meridian(view(pick()))
        self.assertEqual(len(self.p.sent), 1)
        s = self.p.sent[0]
        self.assertEqual(s["title"], "Meridian pick: INDIGO ▲ BUY")
        for want in ("Entry 4,520.00", "SL 4,480.00", "T1 4,560.00", "T2 4,600.00", "BUY INDIGO 4500 CE", "Entry ~120.00",
                     "SL 100.00", "lot 150", "crosses above"):
            self.assertIn(want, s["body"])
        self.assertEqual(s["url"], "/#intraday/INDIGO")
        self.a.check_meridian(view(pick(status="Triggered")))
        self.a.check_meridian(view(pick(status="Triggered")))
        self.assertEqual(len(self.p.sent), 2)
        self.assertEqual(self.p.sent[1]["title"], "Meridian triggered: INDIGO ▲ BUY")
        self.assertIn("Entry 4,520.00 crossed", self.p.sent[1]["body"])
        self.a.check_meridian(view(pick(status="T1 hit · stop moved to cost")))
        self.assertEqual(len(self.p.sent), 2)

    def test_first_seen_triggered_sends_the_trigger_alert(self):
        self.a.check_meridian(view(pick("TRENT", "SELL", "Triggered")))
        self.assertEqual([s["title"] for s in self.p.sent], ["Meridian triggered: TRENT ▼ SELL"])

    def test_finished_picks_are_not_sent(self):
        self.a.check_meridian(view(pick(status="SL hit"), pick("TATAELXSI", status="Cancelled: a candle closed past the stop")))
        self.assertEqual(self.p.sent, [])

    def test_morning_noise_holds_until_ten(self):
        self.t[0] = datetime(2026, 12, 18, 9, 45)
        self.assertEqual(self.a.check_meridian(view(pick()), noisy=True), [])
        self.t[0] = datetime(2026, 12, 18, 10, 0)
        self.assertEqual(len(self.a.check_meridian(view(pick()), noisy=False)), 1)

    def test_closed_market_old_rows_weekend_and_switch(self):
        self.t[0] = datetime(2026, 12, 18, 15, 45)
        self.a.check_meridian(view(pick()))
        self.t[0] = datetime(2026, 12, 18, 11, 0)
        self.a.check_meridian(view(pick(), rows_old=True))
        self.a.check_meridian({"ok": False})
        self.t[0] = datetime(2026, 12, 19, 11, 0)          # Saturday
        self.a.check_meridian(view(pick()))
        self.assertEqual(self.p.sent, [])
        self.t[0] = datetime(2026, 12, 18, 11, 0)
        self.a.update_settings({"kinds": [k for k in alerts.KINDS if k != "meridian"]})
        self.a.check_meridian(view(pick()))
        self.assertEqual(self.p.sent, [])

    def test_remembered_after_restart_and_new_day(self):
        self.a.check_meridian(view(pick()))
        b = alerts.Alerts(self.d, self.p, lambda: self.t[0])
        b.check_meridian(view(pick()))
        self.assertEqual(len(self.p.sent), 1)
        self.t[0] = datetime(2026, 12, 21, 10, 30)         # Monday: the same stock picked again is a new pick
        b.check_meridian(view(pick()))
        self.assertEqual(len(self.p.sent), 2)

    def test_on_for_settings_saved_before(self):
        self.a.s["settings"] = {"kinds": ["orders"], "known": [k for k in alerts.KINDS if k != "meridian"]}
        self.assertIn("meridian", self.a.cfg()["kinds"])


if __name__ == "__main__":
    unittest.main()
