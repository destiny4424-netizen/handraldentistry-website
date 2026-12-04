"""Mutual funds: reading AMFI's files, measuring and scoring funds, the fund plan and the fund endpoints/alerts."""
import os
import sys
import tempfile
import unittest
from datetime import date, timedelta

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import demofunds  # noqa: E402
import fundplan  # noqa: E402
import funds  # noqa: E402

NAVALL = """Scheme Code;ISIN Div Payout/ ISIN Growth;ISIN Div Reinvestment;Scheme Name;Net Asset Value;Date

Open Ended Schemes(Equity Scheme - Large Cap Fund)

Alpha Mutual Fund

100001;INF000A01;-;Alpha Bluechip Fund - Direct Plan - Growth;52.1234;02-Dec-2026
100002;INF000A02;-;Alpha Bluechip Fund - Regular Plan - Growth;48.0000;02-Dec-2026
100003;INF000A03;INF000A04;Alpha Bluechip Fund - Direct Plan - IDCW;20.5;02-Dec-2026

Open Ended Schemes(Other Scheme - Index Funds)

Beta Mutual Fund

100010;INF000B01;-;Beta Nifty 50 Index Fund - Growth Option - Direct Plan;15.5;02-Dec-2026
100011;INF000B02;-;Beta Nifty 50 ETF;250.1;02-Dec-2026

Open Ended Schemes(Other Scheme - Other  ETFs)

Beta Mutual Fund

100012;INF000B03;-;Beta Gold ETF - Direct;60.1;02-Dec-2026

Open Ended Schemes(Debt Scheme - Corporate Bond Fund)

Beta Mutual Fund

100020;INF000B05;-;Beta Corporate Bond Fund - Direct Plan - Growth Option;30.2;N.A.
100021;INF000B06;-;Beta Corporate Bond Fund - Direct Plan - Growth Option;30.2;01-Dec-2026

Close Ended Schemes(Debt Scheme - Fixed Maturity Plan)

Beta Mutual Fund

100030;INF000B07;-;Beta FMP Series 9 - Direct Plan - Growth;11.0;02-Dec-2026
"""


def walk(years, yearly, start=10.0, wobble=0.0):
    """A NAV series rising `yearly`% a year on weekdays, ending today."""
    end = date(2026, 12, 2)
    d = end - timedelta(days=int(365.25 * years))
    out, nav = [], start
    i = 0
    while d <= end:
        if d.weekday() < 5:
            nav *= (1 + yearly / 100) ** (1 / 252) * (1 + (wobble if i % 2 else -wobble))
            out.append((d.toordinal(), nav))
            i += 1
        d += timedelta(days=1)
    return out


class Reading(unittest.TestCase):
    def test_navall(self):
        got = funds.parse_navall(NAVALL)
        self.assertEqual(sorted(got), ["100001", "100010", "100021"])
        a = got["100001"]
        self.assertEqual((a["name"], a["house"], a["asset"], a["category"]),
                         ("Alpha Bluechip Fund", "Alpha Mutual Fund", "Equity", "Large Cap Fund"))
        self.assertAlmostEqual(a["nav"], 52.1234)
        self.assertEqual(got["100010"]["name"], "Beta Nifty 50 Index Fund")
        self.assertEqual(funds.group_of(got["100010"]), "Index: Nifty 50")
        self.assertEqual(funds.asset_class(got["100021"]), "Debt")

    def test_history(self):
        s = funds.parse_history({"data": [{"date": "02-12-2026", "nav": "11.5"}, {"date": "01-12-2026", "nav": "11.0"},
                                          {"date": "bad", "nav": "1"}, {"date": "30-11-2026", "nav": "0"}]})
        self.assertEqual([v for _, v in s], [11.0, 11.5])

    def test_names(self):
        for raw, want in [("X Flexi Cap Fund - Direct Plan - Growth", "X Flexi Cap Fund"),
                          ("X Mid-Cap Fund - Growth Option - Direct Plan", "X Mid-Cap Fund"),
                          ("X Liquid Fund Direct Growth", "X Liquid Fund"),
                          ("X Small Cap Fund (Direct Plan - Growth)", "X Small Cap Fund")]:
            self.assertEqual(funds.clean_name(raw), want)
        self.assertFalse(funds.keep("X Fund - Regular Plan - Growth"))
        self.assertFalse(funds.keep("X Fund - Direct Plan - IDCW Monthly"))


class Measuring(unittest.TestCase):
    def test_cagr_and_drawdown(self):
        m = funds.measure(walk(6, 12))
        self.assertAlmostEqual(m["cagr_3y"], 12, delta=0.5)
        self.assertAlmostEqual(m["cagr_5y"], 12, delta=0.5)
        self.assertIsNone(m["cagr_10y"])
        self.assertGreater(m["max_dd"], -1)
        self.assertTrue(all(abs(v - 12) < 1 for v in m["roll3"].values()))

    def test_capture_vs_market(self):
        mkt = walk(6, 10, wobble=0.01)
        calm = [(d, v * 0.5 + 5) for d, v in mkt]           # moves half as much as the market
        m = funds.measure(calm, mkt)
        self.assertLess(m["down_capture"], 80)
        self.assertLess(m["beta"], 0.8)

    def test_dip(self):
        s = walk(2, 10)
        hi = s[-30][1]
        s = s[:-29] + [(d, hi * (1 - 0.004 * (i + 1))) for i, (d, _) in enumerate(s[-29:])]
        below, crossed, _ = funds.dip(s)
        self.assertAlmostEqual(below, 11.6, delta=0.2)
        self.assertIsNone(crossed)                           # crossed 10% days ago, not today
        s2 = s[:-4] + [(s[-4][0], hi * 0.905), (s[-3][0], hi * 0.85), (s[-2][0], hi * 0.91), (s[-1][0], hi * 0.89)]
        self.assertEqual(funds.dip(s2)[1], 10)


class Scoring(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        F = demofunds.funds()
        mkt = demofunds.market()
        cls.fs = {c: {"info": f["info"], "m": funds.measure(f["series"], mkt)} for c, f in F.items()}
        funds.score_all(cls.fs)

    def test_within_category(self):
        lc = [f for f in self.fs.values() if f["g"] == "Large Cap Fund"]
        best = max(lc, key=lambda f: f["s"]["score"] or -1)
        self.assertGreaterEqual(best["s"]["score"], 60)
        self.assertEqual(sum(p["max"] for p in best["s"]["parts"]), 100)

    def test_new_fund_not_scored(self):
        new = [f for f in self.fs.values() if f["m"]["age"] < 3]
        self.assertTrue(new)
        self.assertTrue(all(f["s"]["score"] is None and f["s"]["verdict"] == "Too new to judge" for f in new))

    def test_lagging_flagged(self):
        lag = [f for f in self.fs.values() if f["s"]["lagging"]]
        self.assertTrue(lag)
        self.assertTrue(all(any(x["level"] == "serious" for x in f["s"]["flags"]) for f in lag))

    def test_screens(self):
        idx = [f for f in self.fs.values() if funds.in_screen("index", f)]
        self.assertTrue(idx and all(f["g"].startswith("Index:") for f in idx))
        self.assertTrue(all(funds.asset_class(f["info"]) == "Debt" for f in self.fs.values() if funds.in_screen("debt", f)))

    def test_plan(self):
        allf = list(self.fs.values())
        p = fundplan.build(allf, {"mode": "sip", "amount": 20000, "horizon": "5+", "risk": "medium", "tax": True})
        self.assertEqual(p["equity_pct"], 75)
        self.assertEqual(sum(x["amount"] for x in p["picks"]), 20000)
        self.assertIn("ELSS", [x["group"] for x in p["picks"]])
        self.assertTrue(all(x["fund"] and x["fund"]["score"] is not None for x in p["picks"]))
        small = fundplan.build(allf, {"mode": "sip", "amount": 1000, "horizon": "1-3", "risk": "low"})
        self.assertTrue(all(x["amount"] >= 500 for x in small["picks"]))
        lump = fundplan.build(allf, {"mode": "lump", "amount": 500000, "horizon": "3-5", "risk": "high", "index": True})
        self.assertEqual(lump["equity_pct"], 75)
        self.assertIn("Index: Nifty 50", [x["group"] for x in lump["picks"]])
        self.assertTrue(any("STP" in h for h in lump["how"]))
        self.assertEqual(fundplan.clean({"mode": "x", "amount": "abc"})["amount"], 500)


class Endpoints(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.env = dict(os.environ)
        os.environ.update(LT_DATA_DIR=cls.tmp.name, LT_DEMO="1", LT_SHARED_SETTINGS=os.path.join(cls.tmp.name, "x.json"))
        import importlib.util                                    # a private copy: other tests keep their own server
        spec = importlib.util.spec_from_file_location("server_funds_test", os.path.join(HERE, "server.py"))
        cls.srv = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.srv)

    @classmethod
    def tearDownClass(cls):
        os.environ.clear()
        os.environ.update(cls.env)

    def test_flow(self):
        srv, mf, dev = self.srv, self.srv.mf, "fund-device-0001"
        rows = mf.screen("best")
        self.assertEqual(len({r["group"] for r in rows}), len(rows))
        self.assertTrue(mf.search("mid cap"))
        rep = mf.fund(rows[0]["code"])
        self.assertEqual(rep["rank"], 1)
        self.assertIn("error", mf.fund("123"))
        code, plan = srv.post_me("/api/mfplan", {"device": dev, "mode": "sip", "amount": 10000, "horizon": "3-5", "risk": "low"})
        self.assertEqual((code, plan["equity_pct"]), (200, 40))
        lag = next(c for c, f in mf.scored().items() if f["s"]["lagging"] and f["s"]["score"] is not None)
        self.assertEqual(srv.post_me("/api/me/fund", {"device": dev, "code": lag, "amount": 50000, "units": 1000})[0], 200)
        self.assertEqual(srv.post_me("/api/me/fund", {"device": dev, "code": lag, "amount": "x"})[0], 400)
        me = srv.me(dev)["funds"]
        self.assertEqual(me["plan"]["prefs"]["risk"], "low")
        h = me["holdings"][0]
        self.assertEqual((h["code"], h["tone"]), (lag, "bad"))
        self.assertIn("switching", h["advice"])
        self.assertTrue(any(x["code"] == lag for x in me["alerts"]))
        srv.post_me("/api/me/fund", {"device": dev, "code": lag, "remove": True})
        self.assertEqual(srv.me(dev)["funds"]["holdings"], [])

    def test_alerts_only_to_holders(self):
        srv, mf = self.srv, self.srv.mf
        sent = []
        srv.PUSH.send = lambda title, body, tag="", url="/", only=None: sent.append((title, only))
        lag = next(c for c, f in mf.scored().items() if f["s"]["lagging"] and f["s"]["score"] is not None)
        a = srv.device("fund-phone-a-1")
        a.update(endpoint="https://push.example/fa", mf={"holdings": [{"code": lag, "amount": 1000, "units": 0}]})
        srv.device("fund-phone-b-1").update(endpoint="https://push.example/fb", mf={})
        new = [x for x in mf.EVENTS["history"] if x["code"] == lag]
        srv.notify_funds(new)
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0][1], ["https://push.example/fa"])
        self.assertTrue(sent[0][0].startswith("Switch?"))
        srv.notify_funds(new)                                      # never twice
        self.assertEqual(len(sent), 1)


if __name__ == "__main__":
    unittest.main()
