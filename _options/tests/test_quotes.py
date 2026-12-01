"""Live option prices for the Trade plans tab.  Run from _options/:  python3 -m unittest discover tests"""
import os
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))


class Quotes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.mkdtemp()
        os.environ.update(OPT_DATA_DIR=tmp, OPT_SHARED_SETTINGS=os.path.join(tmp, "none.json"))
        sys.modules.pop("server", None)
        import server
        cls.s = server

    def setUp(self):
        s = self.s
        s.demo = lambda: False                                 # pretend there are keys
        s._quote_cache.clear()
        s._cache.clear()
        s.OPT_IDS.clear()
        s.OPT_IDS.update({("BANKNIFTY", "2026-12-29", 59000.0, "CE"): "70001", ("BANKNIFTY", "2026-12-29", 58800.0, "PE"): "70002"})
        s._cache[("lab", "BANKNIFTY", "2026-12-29")] = (time.time() - 30, {"strikes": [
            {"k": 59000.0, "ce": {"ltp": 410.0}, "pe": {"ltp": 380.0}},
            {"k": 59200.0, "ce": {"ltp": 320.0}, "pe": {"ltp": 490.0}}]})
        self.calls = []

        def post(path, body, retries=3):
            self.calls.append((path, body))
            return {"data": {"NSE_FNO": {"70001": {"last_price": 415.5}, "70002": {"last_price": 0}}}, "status": "success"}
        s.dhan_post = post

    def test_one_feed_call_for_all_legs_and_chain_fallback(self):
        q = self.s.quotes("BANKNIFTY", "2026-12-29", ["59000CE", "58800PE", "59200PE", "junk"])
        self.assertEqual(self.calls, [("/marketfeed/ltp", {"NSE_FNO": [70001, 70002]})])
        self.assertEqual(q["59000CE"], {"ltp": 415.5, "src": "live"})
        self.assertNotIn("58800PE", q)                         # no trade and not in the chain read: nothing shown
        self.assertEqual((q["59200PE"]["ltp"], q["59200PE"]["src"]), (490.0, "chain"))   # id unknown: chain price
        self.assertNotIn("junk", q)

    def test_cached_for_two_seconds(self):
        self.s.quotes("BANKNIFTY", "2026-12-29", ["59000CE"])
        self.s.quotes("BANKNIFTY", "2026-12-29", ["59000CE"])
        self.assertEqual(len(self.calls), 1)

    def test_dhan_error_falls_back_to_chain(self):
        def bad(path, body, retries=3):
            raise self.s.DhanError("Dhan error 500", fatal=False)
        self.s.dhan_post = bad
        q = self.s.quotes("BANKNIFTY", "2026-12-29", ["59000CE"])
        self.assertEqual((q["59000CE"]["ltp"], q["59000CE"]["src"]), (410.0, "chain"))

    def test_parse_leg(self):
        self.assertEqual(self.s.parse_leg("59000ce"), (59000.0, "CE"))
        with self.assertRaises(ValueError):
            self.s.parse_leg("59000XX")


if __name__ == "__main__":
    unittest.main()
