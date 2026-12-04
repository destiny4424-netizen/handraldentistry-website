"""A rate-limited Dhan doesn't stop the scan: requests wait their turn and retry.
    cd _scanner && python3 -m unittest discover tests
"""
import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

os.environ.setdefault("OBS_SETTINGS_DIR", tempfile.mkdtemp())
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app                                               # noqa: E402
import dhanpace                                          # noqa: E402


class Fake(BaseHTTPRequestHandler):
    refuse = 0                                           # how many requests to answer "rate limited" first
    calls = 0

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        Fake.calls += 1
        if Fake.refuse > 0:
            Fake.refuse -= 1
            body, code = {"errorCode": "DH-904", "errorMessage": "Too many requests"}, 429
        else:
            body, code = {"ok": True}, 200
        raw = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, *a):
        pass


class RateLimit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.saved = app.API, dhanpace.DIR
        app.API = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        dhanpace.DIR = tempfile.mkdtemp()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        app.API, dhanpace.DIR = cls.saved

    def setUp(self):
        Fake.calls = 0
        app.RATE_LIMITED["in_a_row"] = 0
        self.sleep = app.time.sleep

    def test_waits_and_gets_through(self):
        Fake.refuse = 3                                  # more than the old 3 tries allowed
        self.assertEqual(app.dhan_post("/charts/intraday", {}), {"ok": True})
        self.assertEqual(Fake.calls, 4)

    def test_one_stock_skipped_not_the_scan(self):
        Fake.refuse = 6
        dhanpace.GAPS["data"], old = 0.0, dhanpace.GAPS["data"]
        orig = dhanpace.penalty
        dhanpace.penalty = lambda path, s: None          # don't really wait in the test
        try:
            with self.assertRaises(app.DhanError) as e:
                app.dhan_post("/charts/intraday", {})
            self.assertFalse(e.exception.fatal)          # only this request gives up
            for _ in range(3):
                Fake.refuse = 6
                with self.assertRaises(app.DhanError) as e:
                    app.dhan_post("/charts/intraday", {})
            self.assertTrue(e.exception.fatal)           # Dhan refusing everything: then the scan stops
            Fake.refuse = 0
            app.dhan_post("/charts/intraday", {})
            self.assertEqual(app.RATE_LIMITED["in_a_row"], 0)
        finally:
            dhanpace.penalty, dhanpace.GAPS["data"] = orig, old


if __name__ == "__main__":
    unittest.main()
