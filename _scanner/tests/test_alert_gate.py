"""19 Dec 2026, owner (INDIGO triggered, no alert): alert when a pick is given and when it triggers, as before,
and also when the entry is retested and holds. "Only after a proper retest" is now off unless turned on.
    cd _scanner && python3 -m unittest discover tests
"""
import os
import sys
import tempfile
import unittest

os.environ.setdefault("OBS_SETTINGS_DIR", tempfile.mkdtemp())
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app                                               # noqa: E402


class Book:
    def __init__(self, rows):
        self.rows, self.saved = rows, 0

    def save(self):
        self.saved += 1


class Gate(unittest.TestCase):
    def setUp(self):
        self.saved = (app.DEMO, dict(app.SETTINGS), app.alert_on, app.notify.send, app.notify.trade_alerts,
                      app.notify.retest_alert, app.retest.fresh, dict(app.GUARD))
        self.sent = []
        app.DEMO = False
        app.alert_on = lambda kind: True
        app.notify.send = lambda text, *a, **k: self.sent.append(text)
        app.notify.trade_alerts = lambda r, kind: [("new", "NEW " + r["sym"]), ("trig", "TRIG " + r["sym"])]
        app.notify.retest_alert = lambda r, kind, next_open=False: "RETEST " + r["sym"]
        app.retest.fresh = lambda rt, kind, now: True
        app.GUARD.clear()

    def tearDown(self):
        (app.DEMO, s, app.alert_on, app.notify.send, app.notify.trade_alerts,
         app.notify.retest_alert, app.retest.fresh, g) = self.saved
        app.SETTINGS.clear(); app.SETTINGS.update(s)
        app.GUARD.clear(); app.GUARD.update(g)

    def test_off_by_default_even_if_old_setting_was_saved_on(self):
        app.SETTINGS.pop("retest_only_v2", None)
        app.SETTINGS["retest_only"] = True               # saved before 19 Dec, when the box was on by default
        self.assertFalse(app.retest_only())
        app.SETTINGS["retest_only_v2"] = True
        self.assertTrue(app.retest_only())

    def test_pick_trigger_and_retest_all_alerted(self):
        app.SETTINGS.pop("retest_only_v2", None)
        row = {"sym": "INDIGO", "symbol": "INDIGO", "side": "bull", "rt": {"state": app.retest.CONFIRMED}, "exit_at": None}
        book = Book([row])
        app.book_notify(book, "intra")
        self.assertEqual(sorted(self.sent), ["NEW INDIGO", "RETEST INDIGO", "TRIG INDIGO"])
        self.assertTrue(row["rt"].get("sent"))

    def test_retest_only_switch_keeps_just_the_retest_alert(self):
        app.SETTINGS["retest_only_v2"] = True
        row = {"sym": "TRENT", "symbol": "TRENT", "side": "bear", "rt": {"state": app.retest.CONFIRMED}, "exit_at": None}
        app.book_notify(Book([row]), "intra")
        self.assertEqual(self.sent, ["RETEST TRENT"])


if __name__ == "__main__":
    unittest.main()
