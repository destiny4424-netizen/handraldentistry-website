"""The web server, in demo mode, as a separate process.  Run from _options/:  python3 -m unittest discover tests"""
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Server:
    def __init__(self, **env):
        self.tmp = tempfile.TemporaryDirectory()
        self.port = free_port()
        e = dict(os.environ, OPT_DATA_DIR=self.tmp.name, OPT_PORT=str(self.port), OPT_DEMO="1",
                 OPT_SHARED_SETTINGS=os.path.join(self.tmp.name, "none.json"), **env)
        self.p = subprocess.Popen([sys.executable, os.path.join(HERE, "server.py")], env=e,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(50):
            try:
                if self.get("/healthz", raw=True) == b"ok":
                    return
            except OSError:
                time.sleep(0.1)
        raise RuntimeError("server didn't start")

    def req(self, path, body=None, cookie=None, raw=False):
        r = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=None if body is None else json.dumps(body).encode(),
                                   headers={"Content-Type": "application/json", **({"Cookie": cookie} if cookie else {})},
                                   method="GET" if body is None else "POST")
        with urllib.request.urlopen(r, timeout=30) as resp:
            data = resp.read()
            self.last_headers = resp.headers
            return data if raw else json.loads(data)

    def get(self, path, **kw):
        return self.req(path, **kw)

    def close(self):
        self.p.terminate()
        self.p.wait(5)
        self.tmp.cleanup()


class Local(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.s = Server()

    @classmethod
    def tearDownClass(cls):
        cls.s.close()

    def test_both_indices(self):
        n = self.s.get("/api/lab?index=NIFTY")
        bn = self.s.get("/api/lab?index=BANKNIFTY")
        self.assertEqual((n["step"], n["cycle"], n["demo"]), (50, "WEEK", True))
        self.assertEqual(sorted(n["events"]), ["overnight", "paused", "today", "upcoming"])
        self.assertEqual((bn["step"], bn["cycle"]), (100, "MONTH"))
        self.assertGreater(bn["t_days"], n["t_days"] - 7)
        self.assertTrue(bn["summary"][0].startswith("BANK NIFTY"))
        self.assertIn(bn["expiry"], bn["expiries"])

    def test_videotest_job(self):
        self.assertEqual(self.s.req("/api/videotest", {"sessions": 80}), {"ok": True})
        for _ in range(100):
            st = self.s.get("/api/videotest")
            if not st["running"]:
                break
            time.sleep(0.1)
        self.assertIsNone(st["error"])
        rep = st["report"]
        self.assertTrue(rep["demo"])
        self.assertEqual(rep["sessions"], 80)
        self.assertEqual(sorted(rep["rows"]), ["1:1.5", "1:2"])
        self.assertEqual(rep["rows"]["1:2"][-1]["key"], "all")

    def test_backtest_job(self):
        self.assertEqual(self.s.req("/api/backtest", {"index": "BANKNIFTY", "sessions": 30}), {"ok": True})
        for _ in range(100):
            st = self.s.get("/api/backtest?index=BANKNIFTY")
            if not st["running"]:
                break
            time.sleep(0.2)
        self.assertIsNone(st["error"])
        self.assertEqual((st["report"]["index"], st["report"]["sessions"]), ("BANKNIFTY", 30))

    def test_signals_and_push_info(self):
        sig = self.s.get("/api/signals?index=BANKNIFTY")
        self.assertEqual((sig["live"], sig["trades"]), (False, []))
        info = self.s.get("/api/push")
        self.assertEqual(info["indices"], ["NIFTY", "BANKNIFTY", "STOCKS"])   # stock paper trades alert too, by default
        self.assertEqual(self.s.req("/api/push/indices", {"indices": ["BANKNIFTY", "junk"]})["indices"], ["BANKNIFTY"])
        self.assertEqual(self.s.get("/api/push")["indices"], ["BANKNIFTY"])

    def test_paper_reports_the_watcher(self):
        w = self.s.get("/api/paper")["watch"]
        self.assertEqual(sorted(w["indices"]), ["BANKNIFTY", "NIFTY"])
        self.assertEqual(w["indices"]["NIFTY"]["bars"], 0)

    def test_quotes_in_demo(self):
        lab = self.s.get("/api/lab?index=BANKNIFTY")
        legs = [f"{int(p['strike'])}{p['kind']}" for p in lab["plans"] if p["type"] == "buy"]
        q = self.s.get(f"/api/quotes?index=BANKNIFTY&expiry={lab['expiry']}&legs={','.join(legs)}")
        self.assertEqual(sorted(q["quotes"]), sorted(set(legs)))
        self.assertTrue(all(v["src"] == "demo" and v["ltp"] > 0 for v in q["quotes"].values()))

    def test_page_and_bad_requests(self):
        self.assertIn(b"Options Lab", self.s.get("/", raw=True))
        with self.assertRaises(urllib.error.HTTPError) as e:
            self.s.req("/api/keys", {"client_id": "abc", "access_token": "short"})
        self.assertEqual(e.exception.code, 400)


class Cloud(unittest.TestCase):
    def test_no_sign_in_but_keys_locked(self):
        s = Server(OPT_CLOUD="1", OPT_PASSWORD="an-old-password-is-ignored")
        try:
            page = s.get("/", raw=True)
            self.assertIn(b"Options Lab", page)
            self.assertNotIn(b'type="password" autocomplete="current-password"', page)   # straight in, no sign-in page
            self.assertEqual(s.get("/api/lab?index=NIFTY")["index"], "NIFTY")
            self.assertTrue(s.get("/api/status")["cloud"])
            for path in ("/manifest.webmanifest", "/sw.js", "/icon.png", "/apple-touch-icon.png"):
                self.assertGreater(len(s.get(path, raw=True)), 100)
            self.assertEqual(json.loads(s.get("/manifest.webmanifest", raw=True))["short_name"], "Options Lab")
            with self.assertRaises(urllib.error.HTTPError) as e:           # nobody on the web can swap the Dhan keys
                s.req("/api/keys", {"client_id": "1100000000", "access_token": "x" * 40})
            self.assertEqual(e.exception.code, 403)
            for gone in ("/api/login", "/api/logout"):
                with self.assertRaises(urllib.error.HTTPError) as e:
                    s.req(gone, {"password": "an-old-password-is-ignored"})
                self.assertEqual(e.exception.code, 404)
        finally:
            s.close()


if __name__ == "__main__":
    unittest.main()
