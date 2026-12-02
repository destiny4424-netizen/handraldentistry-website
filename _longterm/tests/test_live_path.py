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
        server.SCR.update(gap=0.0, crawl_until=0.0, user_until=0.0, strikes=0, ok_run=0, waiting=0)
        for f in os.listdir(os.path.join(_tmp.name, "fund")):
            os.remove(os.path.join(_tmp.name, "fund", f))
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
        self.assertEqual(st["sector"], "Capital goods & defence")
        self.assertEqual(st["industry"], "Heavy Electrical Equipment")
        self.assertTrue(self.urls[0].endswith("/company/EXAMPLE/consolidated/"))
        self.assertIsNotNone(st["tech"])
        self.assertAlmostEqual(st["metrics"]["price"], 1234, delta=1)
        n = len(self.urls)
        server.stock("EXAMPLE")
        self.assertEqual(len(self.urls), n)                      # kept for a week
        rows = server.screen("all")
        self.assertEqual([r["sym"] for r in rows], ["EXAMPLE"])

    def test_old_reader_pages_are_re_read(self):
        server.stock("EXAMPLE")
        rec = server.read("fund", "EXAMPLE")
        rec.pop("v")
        server.write("fund", "EXAMPLE", rec)                     # as stored by the first version
        n = len(self.urls)
        server.stock("EXAMPLE")
        self.assertGreater(len(self.urls), n)
        self.assertEqual(server.read("fund", "EXAMPLE")["v"], server.PARSER)

    def test_symbol_with_ampersand(self):
        server.stock("M&M")
        self.assertIn("/company/M%26M/", self.urls[0])
        self.assertTrue(server._path("fund", "M&M").name.startswith("M%26M"))

    def test_missing_company(self):
        st = server.stock("MISSING")
        self.assertIn("error", st)

    def _reset_pause(self):
        server.SCR.update(gap=0.0, crawl_until=0.0, user_until=0.0, strikes=0, ok_run=0, waiting=0)
        server.STATE["screener_pause_until"] = 0

    def test_rate_limit_shows_price_checks(self):
        self._reset_pause()

        def limited(url):
            raise urllib.error.HTTPError(url, 429, "slow", {"Retry-After": "30"}, None)
        server._get = limited
        st = server.stock("EXAMPLE")
        self.assertNotIn("error", st)                            # price checks only, not an error page
        self.assertTrue(st["partial"])
        self.assertIsNotNone(st["tech"])
        self.assertTrue(any("slow down" in n for n in st["notes"]))
        self.assertTrue(any(c["group"] == "trend" and c["points"] is not None for c in st["score"]["criteria"]))
        self.assertEqual(server.screen("all"), [])               # a partial stock never enters the screens
        # the background reader backs off for 10 minutes; a search only for what Screener asked (45 s minimum)
        self.assertGreater(server.SCR["crawl_until"] - server.SCR["user_until"], 400)
        with self.assertRaises(server.SourceError):
            server.screener_page("EXAMPLE")
        server.SCR["user_until"] = 0                             # time passes for searches
        server._get = lambda url: PAGE
        self.assertEqual(server.screener_page("EXAMPLE", user=True)["name"], "Example Industries Ltd")
        with self.assertRaises(server.SourceError):              # ... while the crawler is still waiting
            server.screener_page("EXAMPLE")
        self._reset_pause()

    def test_backoff_grows(self):
        self._reset_pause()
        server.SCR["gap"] = 6.0
        e = urllib.error.HTTPError("u", 429, "slow", {}, None)
        server._slow_down(e)
        first = server.SCR["crawl_until"]
        server._slow_down(e)
        self.assertGreater(server.SCR["crawl_until"], first + 500)
        self.assertGreater(server.SCR["gap"], 6.0)
        self._reset_pause()

    def test_blocked_server(self):
        self._reset_pause()

        def blocked(url):
            raise urllib.error.HTTPError(url, 403, "no", {}, None)
        server._get = blocked
        st = server.stock("EXAMPLE")
        self.assertTrue(st["partial"])
        self.assertTrue(any("403" in n for n in st["notes"]))

class Caps(unittest.TestCase):
    def test_by_market_cap(self):
        self.assertEqual(server.cap_class(250000), "large")
        self.assertEqual(server.cap_class(50000), "mid")
        self.assertEqual(server.cap_class(12000), "small")
        self.assertEqual(server.cap_class(900), "micro")
        self.assertIsNone(server.cap_class(None))

    def test_by_rank_once_most_are_read(self):
        server.DEMO = False
        server.UNIVERSE.clear()
        server.UNIVERSE.update({f"S{i}": {"name": "x", "sid": str(i)} for i in range(600)})
        rows = [{"sym": f"S{i}", "m": {"market_cap": 1000.0 + i}} for i in range(600)]   # all tiny, but ranked
        server.assign_caps(rows)
        by = {r["sym"]: r["cap"] for r in rows}
        self.assertEqual(by["S599"], "large")                  # biggest
        self.assertEqual(by["S500"], "large")                  # rank 100
        self.assertEqual(by["S499"], "mid")                    # rank 101
        self.assertEqual(by["S350"], "mid")                    # rank 250
        self.assertEqual(by["S349"], "small")
        self.assertEqual(by["S99"], "micro")                   # rank 501
        server.assign_caps(rows[:100])                         # only a sixth read: market cap decides
        self.assertEqual(rows[0]["cap"], "micro")
        server.DEMO = True


if __name__ == "__main__":
    unittest.main()
