"""Tests for the Options Lab backtest.  Run from _scanner/:  python3 -m unittest discover tests"""
import json
import os
import sys
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import optionbacktest as b  # noqa: E402
import optionlab as ol  # noqa: E402


def fake_dhan(days):
    """A pretend Dhan /charts/rollingoption built from demo days: answers by label, side and dates."""
    calls = []

    def post(body):
        calls.append(body)
        rel = 0 if body["strike"] == "ATM" else int(body["strike"][3:])
        kind = "CE" if body["drvOptionType"] == "CALL" else "PE"
        a, z = date.fromisoformat(body["fromDate"]), date.fromisoformat(body["toDate"])
        arr = {k: [] for k in ("timestamp", "open", "high", "low", "close", "iv", "volume", "strike", "oi", "spot")}
        for d, bars in days.items():
            if not a <= d <= z:
                continue
            for m, s, ch in bars:
                k = round(s / ol.STEP) * ol.STEP + rel * ol.STEP
                o = (ch.get(k) or {}).get(kind)
                if not o:
                    continue
                t = datetime(d.year, d.month, d.day, m // 60, m % 60, tzinfo=b.IST).timestamp()
                for f, v in (("timestamp", int(t)), ("open", o["c"]), ("high", o["c"]), ("low", o["c"]), ("close", o["c"]),
                             ("iv", o["iv"]), ("volume", 100), ("strike", k), ("oi", o["oi"]), ("spot", s)):
                    arr[f].append(v)
        return {"data": {"ce": arr, "pe": None} if kind == "CE" else {"ce": None, "pe": arr}}
    return post, calls


class Parsing(unittest.TestCase):
    def test_shapes(self):
        arr = {"timestamp": [1700000000], "close": [10.0], "oi": [5], "iv": [0.12], "strike": [26000], "spot": [26010]}
        for resp in ({"data": {"ce": arr, "pe": None}}, {"data": {"CALL": arr}}, {"data": arr}):
            r = b.parse_rolling(resp)
            self.assertEqual(len(r), 1)
            self.assertAlmostEqual(r[0]["iv"], 12.0)          # fractions become percent
        self.assertEqual(b.parse_rolling({"data": {"ce": None, "pe": None}}), [])
        with self.assertRaises(b.FormatError):
            b.parse_rolling({"data": {"weird": {"x": 1}}})

    def test_request_body(self):
        body = b.request_body("13", "ATM+3", "PE", date(2026, 1, 1), date(2026, 1, 25))
        self.assertEqual((body["strike"], body["drvOptionType"], body["expiryFlag"], body["expiryCode"]), ("ATM+3", "PUT", "WEEK", 1))
        self.assertNotEqual(body["expiryCode"], 0)            # Dhan answers 0 with "expiryCode is required"

    def test_stops_early_when_everything_is_refused(self):
        class Refused(Exception):
            fatal = False
        calls = []

        def post(body):
            calls.append(body)
            raise Refused('Dhan error 400: {"errorCode":"DH-905","errorMessage":"expiryCode is required"}')
        with self.assertRaises(b.RefusedError) as e:
            b.fetch(post, "13", 200, date(2026, 11, 30), None, failed=[])
        self.assertEqual(len(calls), len(b.VARIANTS))          # one try of each request form, then stop
        self.assertIn("every request form", str(e.exception))
        self.assertIn("expiryCode is required", str(e.exception))

    def test_finds_and_remembers_the_accepted_form(self):
        class Refused(Exception):
            fatal = False
        calls = []

        def post(body):                                       # a Dhan that only takes the library example's form
            calls.append(body)
            if body["instrument"] != "INDEX" or not isinstance(body["interval"], int) or not isinstance(body["securityId"], int):
                raise Refused('Dhan error 400: {"errorCode":"DH-905","errorMessage":"Missing required fields, bad values"}')
            return {"data": {"ce": None, "pe": None}}
        with tempfile.TemporaryDirectory() as tmp:
            from pathlib import Path
            failed = []
            b.fetch(post, "25", 20, date(2026, 11, 30), Path(tmp), cycle="MONTH", failed=failed)
            self.assertEqual(failed, [])
            self.assertTrue(all(c["instrument"] == "INDEX" for c in calls[4:]))   # 3 refused probes + the good one
            self.assertEqual(json.loads((Path(tmp) / "format.json").read_text())["variant"], 3)
            n = len(calls)
            b.fetch(post, "25", 20, date(2026, 11, 30), Path(tmp), cycle="MONTH", failed=failed)
            self.assertTrue(all(c["instrument"] == "INDEX" for c in calls[n:]))  # no probing the second time
        self.assertEqual(len(b.LABELS), 21)


class Calendar(unittest.TestCase):
    def test_expiry(self):
        self.assertEqual(b.expiry_for(date(2026, 11, 26), []), date(2026, 12, 1))       # Thursday -> next Tuesday
        self.assertEqual(b.expiry_for(date(2025, 6, 2), []), date(2025, 6, 5))          # before Sep 2025: Thursday
        tdays = [date(2026, 11, 23), date(2026, 11, 24)]                                # no Wed... holiday case
        self.assertEqual(b.expiry_for(date(2026, 11, 23), [date(2026, 11, 23), date(2026, 11, 25)]), date(2026, 11, 23))
        self.assertEqual(b.expiry_for(date(2026, 11, 23), tdays), date(2026, 11, 24))

    def test_chunks_are_aligned_and_cover(self):
        w = list(b.chunks(date(2026, 3, 3), date(2026, 6, 1)))
        self.assertLessEqual(w[0][0], date(2026, 3, 3))
        self.assertGreaterEqual(w[-1][1], date(2026, 6, 1))
        self.assertEqual(w, list(b.chunks(w[0][0], date(2026, 6, 1))))


class Replay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.days = b.demo_days(60)
        cls.rep = b.run(cls.days, 65, 60)

    def test_report_shape(self):
        r = self.rep
        self.assertEqual(r["sessions"], 60)
        self.assertEqual([x["key"] for x in r["buys"]["base"]], ["bounce", "reject", "breakout", "breakdown", "all"])
        self.assertGreater(r["buys"]["base"][-1]["trades"], 10)
        self.assertGreater(r["spreads"][-1]["trades"], 10)
        self.assertEqual(r["buys"]["base"][-1]["net"], sum(x["net"] for x in r["buys"]["base"][:-1]))

    def test_trades_follow_the_rules(self):
        for t in (t for t in self.rep["trades"] if "leg" in t):
            self.assertLessEqual(t["in"], "14:30")
            self.assertLessEqual(t["out"], "15:25")
            if t["why"] == "stop":
                up = t["leg"].endswith("CE")
                self.assertTrue(t["nifty_out"] < t["sl"] if up else t["nifty_out"] > t["sl"])
            if t["why"] == "target":                          # the index reached it (the option can still have lost a
                up = t["leg"].endswith("CE")                  # little to time decay, e.g. on expiry day)
                self.assertTrue(t["nifty_out"] >= t["target"] - 0.5 if up else t["nifty_out"] <= t["target"] + 0.5)
        for t in (t for t in self.rep["trades"] if "legs" in t):
            self.assertLessEqual(t["date"], t["expiry"])

    def test_costs(self):
        self.assertGreater(b.costs(100, 100, 65), 65)        # at least the slippage
        self.assertLess(b.costs(100, 100, 65), 250)

    def test_end_to_end_with_pretend_dhan(self):
        days = b.demo_days(30, seed=5)
        today = max(days)
        post, calls = fake_dhan(days)
        with tempfile.TemporaryDirectory() as tmp:
            rows = b.fetch(post, "13", 30, today, Path(tmp))
            n = len(calls)
            self.assertEqual((n - 1) % 42, 0)                 # one format probe, then 21 strikes x 2 sides per window
            b.fetch(post, "13", 30, today, Path(tmp))         # second run: finished windows come from the cache
            self.assertLess(len(calls) - n, n)
        rebuilt = b.assemble(rows)
        self.assertEqual(sorted(rebuilt), sorted(days))
        rep = b.run(rebuilt, 65, 30)
        self.assertGreater(rep["buys"]["base"][-1]["trades"] + rep["spreads"][-1]["trades"], 5)


if __name__ == "__main__":
    unittest.main()
