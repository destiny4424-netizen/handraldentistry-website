"""The scan loop never stops, and the watchdog keeps scans coming in market hours.
    cd _scanner && python3 -m unittest discover tests
"""
import os
import sys
import tempfile
import threading
import time
import unittest

os.environ.setdefault("OBS_SETTINGS_DIR", tempfile.mkdtemp())
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app                                               # noqa: E402

SLEEP = time.sleep


class Watchdog(unittest.TestCase):
    def setUp(self):
        self.saved = (app.DEMO, app.market_open, app._scanner_loop, dict(app.HEALTH), dict(app.STATE))

    def tearDown(self):
        app.DEMO, app.market_open, app._scanner_loop = self.saved[:3]
        app.HEALTH.clear(); app.HEALTH.update(self.saved[3])
        app.STATE.clear(); app.STATE.update(self.saved[4])

    def test_loop_survives_an_error(self):
        calls = []

        def flaky():
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError("boom")
            SLEEP(30)
        app._scanner_loop = flaky
        t = threading.Thread(target=app.scanner, daemon=True)
        t.start()
        SLEEP(11)
        self.assertEqual(len(calls), 2)
        self.assertTrue(t.is_alive())

    def test_watchdog(self):
        app.DEMO, app.market_open = False, (lambda *a: True)
        app._scanner_loop = lambda: SLEEP(60)
        app.SCAN_THREAD[0] = None
        self.assertEqual(app.watchdog_once(), "restarted thread")
        self.assertTrue(app.SCAN_THREAD[0].is_alive())
        now = time.time()
        app.HEALTH.update(scan={"ts": now - 26 * 60}, started=now - 3600)
        app.STATE["status"] = "live"
        app.WAKE.clear()
        self.assertEqual(app.watchdog_once(now), "scan now")
        self.assertTrue(app.WAKE.is_set())
        app.STATE["status"] = "scanning"
        self.assertEqual(app.watchdog_once(now), "")                  # a scan is under way: leave it
        app.HEALTH["scan"] = {"ts": now - 50 * 60}
        code = []
        self.assertEqual(app.watchdog_once(now, exit_fn=code.append), "restart")
        self.assertEqual(code, [3])
        app.HEALTH["scan"] = {"ts": now - 5 * 60}
        self.assertEqual(app.watchdog_once(now), "")
        app.market_open = lambda *a: False
        app.HEALTH["scan"] = {"ts": now - 300 * 60}
        self.assertEqual(app.watchdog_once(now), "")

    def test_nse_test_stocks_skipped(self):
        for s in ("011NSETEST", "101NSETEST"):
            self.assertTrue(app.TEST_SYMBOL.search(s))
        for s in ("RELIANCE", "TATASTEEL", "PERSISTENT", "POLICYBZR", "TITAN"):
            self.assertFalse(app.TEST_SYMBOL.search(s))


if __name__ == "__main__":
    unittest.main()
