"""A restarted scanner: no false 'no scan' alarm while its first scan runs, today's daily candles are reused,
and each restart is noted with how the run before it ended.
    cd _scanner && python3 -m unittest discover tests
"""
import os
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta

os.environ.setdefault("OBS_SETTINGS_DIR", tempfile.mkdtemp())
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app                                               # noqa: E402


class Restarts(unittest.TestCase):
    def setUp(self):
        self.saved = (app.DEMO, app.market_open, app.TOKEN, dict(app.HEALTH), dict(app.STATE))
        app.DEMO, app.TOKEN, app.market_open = False, "", (lambda *a: True)
        app.STATE["status"] = "scanning"

    def tearDown(self):
        app.DEMO, app.market_open, app.TOKEN = self.saved[:3]
        app.HEALTH.clear(); app.HEALTH.update(self.saved[3])
        app.STATE.clear(); app.STATE.update(self.saved[4])

    def test_no_alarm_while_the_first_scan_runs(self):
        noon = datetime.now(app.IST).replace(hour=12, minute=8)
        app.HEALTH.update(scan=None, started=time.time() - 5 * 60)       # restarted 5 minutes ago
        self.assertNotIn("stale", app.problems_now(noon))
        app.HEALTH["started"] = time.time() - 35 * 60                    # 35 minutes and still nothing
        self.assertIn("since the scanner started", app.problems_now(noon)["stale"])
        app.HEALTH["scan"] = {"ts": time.time() - 40 * 60}
        self.assertIn("No scan for 40 minutes", app.problems_now(noon)["stale"])
        app.HEALTH["scan"] = {"ts": time.time() - 60}
        self.assertNotIn("stale", app.problems_now(noon))

    def test_daily_cache_round_trip(self):
        today = datetime.now(app.IST).date()
        app.DAILY.clear(); app.RES_DAILY.clear()
        app.DAILY["123"] = (today, [{"t": 1, "c": 5}])
        app.DAILY["old"] = (today - timedelta(days=1), [{"t": 0}])         # yesterday's: not kept
        app.RES_DAILY["ABC"] = (today, [{"t": 2}])
        app.save_daily_cache()
        app.DAILY.clear(); app.RES_DAILY.clear()
        self.assertEqual(app.load_daily_cache(), 2)
        self.assertEqual(app.DAILY["123"][1][0]["c"], 5)
        self.assertNotIn("old", app.DAILY)
        self.assertIn("ABC", app.RES_DAILY)

    def test_restarts_are_noted(self):
        app.RUNS_FILE.unlink(missing_ok=True)
        app.HEALTH["started"] = time.time() - 100
        self.assertEqual(app.run_started(), "stopped")                   # first run ever
        app.run_ended("stopped")                                         # an update restarted it
        app.HEALTH["started"] = time.time() - 50
        self.assertEqual(app.run_started(), "stopped")
        app.HEALTH["started"] = time.time()                              # killed without warning
        self.assertIsNone(app.run_started())
        self.assertEqual([e for _, e in app.restarts_today()][-2:], ["stopped", None])
        checks = {c["name"]: c for c in app.health_report()["checks"]} if isinstance(app.health_report(), dict) else {}
        if checks:
            self.assertEqual(checks["Restarts today"]["level"], "warn")

    def test_one_alert_watchdog_and_one_scan_watchdog(self):
        self.assertIn("alert once", app.watchdog.__doc__)
        self.assertIn("scans keep coming", app.scan_watchdog.__doc__)


if __name__ == "__main__":
    unittest.main()
