"""The live-data path (Screener page + Dhan candles) with both sources faked, in process."""
import os
import sys
import tempfile
import unittest
import urllib.error

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
_tmp = tempfile.TemporaryDirectory()
os.environ.update(LT_DATA_DIR=_tmp.name, LT_SHARED_SETTINGS=os.path.join(_tmp.name, "none.json"), LT_FUND_GAP="0")
import demo  # noqa: E402
import server  # noqa: E402

PAGE = open(os.path.join(HERE, "tests", "fixture_page.html"), encoding="utf-8").read()


class Live(unittest.TestCase):
    def setUp(self):
        self.urls = []
        server.DEMO = False
        server.UNIVERSE.clear()
        server.UNIVERSE.update({"EXAMPLE": {"name": "EXAMPLE INDUSTRIES", "sid": "123"},
                                "M&M": {"name": "MAHINDRA & MAHINDRA", "sid": "456"}})
        server.ROWS.clear()
        server._screen_cache.update(at=0, rows=None)

        def get(url):
            self.urls.append(url)
            if "MISSING" in url:
                raise urllib.error.HTTPError(url, 404, "nf", None, None)
            return PAGE
        server._get = get
        server.dhan_daily = lambda sid, *a, **k: demo.candles("EX" + sid, 1234, "compounder")
        server.nifty_closes = lambda: [c["c"] for c in demo.index_candles()]

    def tearDown(self):
        server.DEMO = True

    def test_stock_fetches_then_caches(self):
        st = server.stock("example")
        self.assertNotIn("error", st)
        self.assertEqual(st["name"], "Example Industries Ltd")
        self.assertEqual(st["basis"], "consolidated")
        self.assertTrue(self.urls[0].endswith("/company/EXAMPLE/consolidated/"))
        self.assertIsNotNone(st["tech"])
        self.assertAlmostEqual(st["metrics"]["price"], 1234, delta=1)
        n = len(self.urls)
        server.stock("EXAMPLE")
        self.assertEqual(len(self.urls), n)                      # kept for a week
        rows = server.screen("all")
        self.assertEqual([r["sym"] for r in rows], ["EXAMPLE"])

    def test_symbol_with_ampersand(self):
        server.stock("M&M")
        self.assertIn("/company/M%26M/", self.urls[0])
        self.assertTrue(server._path("fund", "M&M").name.startswith("M%26M"))

    def test_missing_company(self):
        st = server.stock("MISSING")
        self.assertIn("error", st)

    def test_screener_rate_limit_pauses(self):
        def limited(url):
            raise urllib.error.HTTPError(url, 429, "slow", None, None)
        server._get = limited
        server.STATE["screener_pause_until"] = 0
        st = server.stock("EXAMPLE")
        self.assertIn("slow down", st["error"])
        self.assertGreater(server.STATE["screener_pause_until"], 0)
        server.STATE["screener_pause_until"] = 0


if __name__ == "__main__":
    unittest.main()
