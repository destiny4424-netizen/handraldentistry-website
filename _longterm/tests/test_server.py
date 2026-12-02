"""The web server in demo mode, as a separate process.  Run from _longterm/:  python3 -m unittest discover tests"""
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class Server(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            cls.port = s.getsockname()[1]
        env = dict(os.environ, LT_DATA_DIR=cls.tmp.name, LT_PORT=str(cls.port), LT_DEMO="1",
                   LT_SHARED_SETTINGS=os.path.join(cls.tmp.name, "none.json"))
        cls.p = subprocess.Popen([sys.executable, os.path.join(HERE, "server.py")], env=env,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(100):
            try:
                if cls.get("/healthz", raw=True) == b"ok":
                    return
            except OSError:
                time.sleep(0.1)
        raise RuntimeError("server didn't start")

    @classmethod
    def tearDownClass(cls):
        cls.p.terminate()
        cls.p.wait()
        cls.tmp.cleanup()

    @classmethod
    def get(cls, path, raw=False, body=None):
        req = urllib.request.Request(f"http://127.0.0.1:{cls.port}{path}",
                                     data=None if body is None else json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                data = r.read()
        except urllib.error.HTTPError as e:
            data = e.read()
        return data if raw else json.loads(data)

    def test_page(self):
        self.assertIn(b"Long Term Picks", self.get("/", raw=True))
        self.assertIn(b"<svg", self.get("/icon.svg", raw=True))

    def test_screens(self):
        for s in self.get("/api/screens")["screens"]:
            rows = self.get("/api/screen?id=" + s["id"])["rows"]
            self.assertIsInstance(rows, list)
        self.assertIn("Metals & Mining", self.get("/api/screens")["sectors"])
        rows = self.get("/api/screen?id=all")["rows"]
        self.assertTrue({"Banks", "IT", "Metals & Mining", "Energy (oil, gas, coal)"} <= {r["sector"] for r in rows})
        self.assertEqual(len(rows), 48)
        self.assertTrue(all(0 <= r["score"] <= 100 for r in rows))

    def test_search_and_stock(self):
        hits = self.get("/api/search?q=aur")["hits"]
        self.assertEqual(hits[0]["sym"], "AURORA")
        st = self.get("/api/stock?symbol=AURORA")
        self.assertEqual(st["sym"], "AURORA")
        self.assertTrue(st["demo"])
        self.assertGreater(len(st["chart"]), 100)
        self.assertIn("verdict", st["score"])
        self.assertTrue(st["entry"])

    def test_bad_symbols(self):
        self.assertIn("error", self.get("/api/stock?symbol=NOPE"))
        self.assertIn("error", self.get("/api/stock?symbol=%3Cscript%3E"))

    def test_status(self):
        s = self.get("/api/status")
        self.assertTrue(s["demo"])
        self.assertEqual(s["universe"], 48)


if __name__ == "__main__":
    unittest.main()
