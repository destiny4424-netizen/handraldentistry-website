"""The server on demo candles, with the pretend NVIDIA API."""
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
TMP = tempfile.mkdtemp()
os.environ.update(NEMO_DATA_DIR=TMP, NEMO_DEMO="1", NEMO_SHARED_SETTINGS=os.path.join(TMP, "none.json"))
os.environ.pop("NVIDIA_API_KEY", None)
import fakenvidia  # noqa: E402
import server  # noqa: E402


class Server(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fake, server.BASE_URL = fakenvidia.start()
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.fake.shutdown()

    def call(self, path, body=None):
        req = urllib.request.Request(self.base + path, data=json.dumps(body).encode() if body is not None else None,
                                     method="POST" if body is not None else "GET",
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                raw = r.read()
                return r.status, (json.loads(raw) if r.headers["Content-Type"] == "application/json" else raw)
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def wait(self, cond):
        for _ in range(200):
            s = self.call("/api/state")[1]
            if cond(s):
                return s
            time.sleep(0.05)
        self.fail("timed out")

    def test_flow(self):
        self.assertEqual(self.call("/healthz"), (200, b"ok"))
        self.assertIn(b"Nemotron", self.call("/")[1])
        self.assertEqual(self.call("/api/scan", {"mode": "weekly"})[0], 400)
        self.assertEqual(self.call("/api/review", {"mode": "swing"})[0], 400)    # nothing scanned yet

        # No key: demo rules review the list.
        self.assertEqual(self.call("/api/scan", {"mode": "swing"})[0], 202)
        s = self.wait(lambda s: not s["running"] and s["results"].get("swing", {}).get("review"))
        res = s["results"]["swing"]
        self.assertTrue(s["demo"] and res["demo"] and res["review"]["demo"])
        self.assertFalse(s["ai"])
        self.assertTrue(res["picks"])
        self.assertEqual(res["scanned"], len(server.demodata.SYMBOLS))

        # A wrong key: the error is shown, the list stays.
        self.call("/api/settings", {"nvidia_key": "bad", "model": "nvidia/test-model"})   # reviews again by itself
        s = self.wait(lambda s: s["results"]["swing"].get("review_error"))
        self.assertIn("rejected", s["results"]["swing"]["review_error"])

        # The right key: Nemotron's verdicts, never the key itself.
        self.call("/api/settings", {"nvidia_key": "good-key"})
        s = self.wait(lambda s: not s["results"]["swing"].get("review_error")
                      and not s["results"]["swing"]["review"].get("demo"))
        self.assertEqual(self.call("/api/review", {"mode": "swing"})[0], 429)   # Nemotron answered just now
        rv = s["results"]["swing"]["review"]
        self.assertEqual(rv["model"], "nvidia/test-model")
        self.assertEqual(rv["market"], "Longs lead.")
        self.assertEqual(set(rv["picks"]), {p["sym"] for p in s["results"]["swing"]["picks"]})
        self.assertTrue(s["ai"])
        self.assertNotIn("good-key", json.dumps(s))
        self.assertEqual(json.loads(Path(TMP, "settings.json").read_text())["nvidia_key"], "good-key")

        # A model the key can't use: the server moves to one it can, and remembers it.
        self.call("/api/settings", {"model": "nvidia/nemotron-3-super-120b-a12b"})   # reviews again by itself
        s = self.wait(lambda s: s["model"] == "nvidia/nemotron-3-nano-30b-a3b"
                      and s["results"]["swing"]["review"]["model"] == "nvidia/nemotron-3-nano-30b-a3b")
        self.assertNotIn("review_error", s["results"]["swing"])

        # Intraday scan, and results survive on disk.
        self.call("/api/scan", {"mode": "intraday"})
        s = self.wait(lambda s: not s["running"] and s["results"].get("intraday", {}).get("review"))
        self.assertFalse(s["results"]["intraday"]["review"]["demo"])
        saved = json.loads(Path(TMP, "results.json").read_text())
        self.assertEqual(set(saved), {"swing", "intraday"})

        # Removing the key goes back to demo rules.
        self.call("/api/settings", {"nvidia_key": ""})
        self.assertFalse(self.call("/api/state")[1]["ai"])

    def test_cloud_blocks_dhan_keys(self):
        server.CLOUD = True
        try:
            self.assertEqual(self.call("/api/settings", {"client_id": "1", "access_token": "t"})[0], 403)
        finally:
            server.CLOUD = False


class Universe(unittest.TestCase):
    def test_fno_list_from_scrip_master(self):
        cache = Path(TMP, "scrip-master.csv")
        cache.write_text(
            "SEM_EXM_EXCH_ID,SEM_SEGMENT,SEM_SMST_SECURITY_ID,SEM_INSTRUMENT_NAME,SEM_TRADING_SYMBOL,SEM_SERIES\n"
            "NSE,D,1,FUTSTK,SBIN-Dec2026-FUT,\nNSE,E,3045,EQUITY,SBIN,EQ\nNSE,E,99,EQUITY,ZOMATO,EQ\n"
            "NSE,D,2,FUTSTK,011NSETEST-Dec2026-FUT,\nNSE,E,5,EQUITY,011NSETEST,EQ\nBSE,E,7,EQUITY,SBIN,A\n")
        self.assertEqual(server.fno_stocks(), {"SBIN": "3045"})

    def test_rows_of(self):
        d = {"timestamp": [1, 2], "open": [1, 2], "high": [2, 3], "low": [0, 1], "close": [1.5, 2.5], "volume": [9, 8]}
        self.assertEqual(server.rows_of(d)[1], {"t": 2, "o": 2, "h": 3, "l": 1, "c": 2.5, "v": 8})
        self.assertEqual(server.rows_of({}), [])


if __name__ == "__main__":
    unittest.main()
