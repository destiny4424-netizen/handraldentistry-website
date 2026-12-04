"""Page reader, ratios, trend and scorecard.  Run from _longterm/:  python3 -m unittest discover tests"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import demo  # noqa: E402
import fundamentals as F  # noqa: E402
import scoring as S  # noqa: E402
import sectors  # noqa: E402
import technicals as T  # noqa: E402

PAGE = open(os.path.join(os.path.dirname(__file__), "fixture_page.html"), encoding="utf-8").read()


class Parse(unittest.TestCase):
    def setUp(self):
        self.d = F.parse(PAGE)

    def test_top_ratios(self):
        t = self.d["top"]
        self.assertEqual(t["market_cap"], 12345)
        self.assertEqual((t["high"], t["low"]), (1400, 900))
        self.assertEqual(t["pe"], 30.0)
        self.assertEqual(t["roce"], 24.5)
        self.assertEqual(t["div_yield"], 1.2)

    def test_names_and_classes(self):
        self.assertEqual(self.d["name"], "Example Industries Ltd")
        self.assertEqual(self.d["sector"], "Capital Goods")
        self.assertEqual(self.d["industry"], "Heavy Electrical Equipment")
        self.assertEqual(len(self.d["pros"]), 1)
        self.assertEqual(len(self.d["cons"]), 1)

    def test_tables(self):
        pl = self.d["profit-loss"]
        self.assertEqual(pl["cols"][-1], "TTM")
        self.assertEqual(pl["rows"]["Sales"][-1], 470)
        self.assertEqual(pl["rows"]["OPM %"][0], 20)
        self.assertEqual(self.d["balance-sheet"]["rows"]["Borrowings"][-1], 18)
        self.assertEqual(self.d["shareholding"]["rows"]["Promoters"][-1], 54.8)
        self.assertEqual(self.d["ranges"]["Compounded Sales Growth"]["5 Years"], 17)
        self.assertIsNone(self.d["ranges"]["Compounded Sales Growth"]["10 Years"])
        self.assertEqual(self.d["ranges"]["Return on Equity"]["Last Year"], 20)

    def test_market_links_without_titles(self):
        page = PAGE.replace(' title="Broad Sector"', "").replace(' title="Sector"', "").replace(' title="Broad Industry"', "") \
            .replace(' title="Industry"', "").replace('href="/x/"', 'href="/market/IN01/IN0101/IN010101/"') \
            .replace('href="/y/"', 'href="/market/IN01/IN0101/IN010101/IN010101001/"')
        d = F.parse(page)
        self.assertEqual(d["classes"]["Broad Sector"], "Industrials")
        self.assertEqual(d["classes"]["Industry"], "Heavy Electrical Equipment")
        self.assertEqual(sectors.classify(d["industry"]), "Capital goods & defence")

    def test_name_twice(self):
        d = F.parse(PAGE.replace("Example Industries Ltd</h1>", "Example Industries Ltd <span>Example Industries Ltd</span></h1>"))
        self.assertEqual(d["name"], "Example Industries Ltd")
        self.assertEqual(F._dedupe("Bharti Airtel Ltd Bharti Airtel Ltd"), "Bharti Airtel Ltd")
        self.assertEqual(F._dedupe("Tata Tata Ltd"), "Tata Tata Ltd")

    def test_not_a_page(self):
        with self.assertRaises(ValueError):
            F.parse("<html><body>Page not found</body></html>")

    def test_numbers(self):
        self.assertEqual(F.num("1,23,456"), 123456)
        self.assertEqual(F.num("-5.5%"), -5.5)
        self.assertIsNone(F.num(""))
        self.assertEqual(F.label("Sales\xa0+"), "Sales")


class Sectors(unittest.TestCase):
    def test_nse_industries(self):
        cases = {"Iron & Steel": "Metals & Mining", "Aluminium": "Metals & Mining", "Private Sector Bank": "Banks",
                 "Public Sector Bank": "Banks", "Housing Finance Company": "Financial services",
                 "Life Insurance": "Financial services", "Computers - Software & Consulting": "IT",
                 "Pharmaceuticals": "Healthcare & Pharma", "Hospital": "Healthcare & Pharma",
                 "Refineries & Marketing": "Energy (oil, gas, coal)", "Coal": "Energy (oil, gas, coal)",
                 "Gas Transmission/Marketing": "Energy (oil, gas, coal)", "Power Generation": "Power & utilities",
                 "Telecom - Cellular & Fixed line services": "Telecom", "Edible Oil": "FMCG", "Diversified FMCG": "FMCG",
                 "Industrial Gases": "Chemicals & Fertilisers", "Passenger Cars & Utility Vehicles": "Auto & auto parts",
                 "Cement & Cement Products": "Cement & building materials", "Civil Construction": "Construction & infra",
                 "Residential, Commercial Projects": "Realty", "Paints": "Consumer durables", "Airline": "Logistics & transport",
                 "Hotels & Resorts": "Retail & consumer services", "Heavy Electrical Equipment": "Capital goods & defence"}
        for ind, want in cases.items():
            self.assertEqual(sectors.classify(ind), want, ind)

    def test_falls_back_to_broader_levels_and_name(self):
        self.assertEqual(sectors.classify("Unknown thing", None, "Healthcare"), "Healthcare & Pharma")
        self.assertEqual(sectors.classify(None, None, None, None, "ABC Steel Ltd"), "Metals & Mining")
        self.assertEqual(sectors.classify(None), "Other")
        self.assertIn("Other", sectors.SECTORS)


class Metrics(unittest.TestCase):
    def setUp(self):
        self.m = F.metrics(F.parse(PAGE))

    def test_ratios(self):
        m = self.m
        self.assertFalse(m["financial"])
        self.assertAlmostEqual(m["debt_equity"], round(18 / 355, 2))
        self.assertEqual(m["interest_cover"], 50.0)                 # (98 + 2) / 2
        self.assertAlmostEqual(m["cfo_to_profit"], round((30 + 40 + 47 + 62 + 70) / (32 + 39 + 49 + 60 + 73), 2))
        self.assertEqual(m["profit_cagr_5"], 24)
        self.assertEqual(m["peg"], round(30 / 24, 2))
        self.assertEqual(m["loss_years"], 0)
        self.assertEqual((m["profit_up_years"], m["profit_years_seen"]), (5, 5))   # TTM column left out
        self.assertEqual(m["promoter"], 54.8)
        self.assertAlmostEqual(m["promoter_change_3y"], -0.2)
        self.assertAlmostEqual(m["institutions_change_1y"], 1.7)
        self.assertEqual(m["quarter_profit_yoy"], 30.0)            # 13 vs 10 a year before

    def test_piotroski(self):
        f, n, tests = F.piotroski(F.parse(PAGE))
        self.assertEqual(n, 9)
        self.assertTrue(dict(tests)["Profitable"])
        self.assertTrue(dict(tests)["No new shares issued"])

    def test_scorecard(self):
        s = S.score(self.m, None)
        self.assertGreater(s["score"], 70)                          # a clean, growing company
        self.assertEqual([f for f in s["flags"] if f["level"] == "serious"], [])
        self.assertTrue(all(c["points"] is None or 0 <= c["points"] <= c["max"] for c in s["criteria"]))
        self.assertEqual(sum(g for _, _, g in S.GROUPS), 100)

    def test_red_flags(self):
        m = dict(self.m, pledge=35, debt_equity=2.0, last_year_loss=True)
        flags = [f for lvl, f in S.red_flags(m, None) if lvl == "serious"]
        self.assertEqual(len(flags), 3)
        self.assertEqual(S.score(m, None)["verdict"], "Avoid for now")

    def test_missing_data_is_not_a_pass(self):
        s = S.score({"financial": False}, None)
        self.assertEqual(s["verdict"], "Not enough data")
        self.assertTrue(all(c["status"] in (None, "fail") or c["id"] == "noloss" for c in s["criteria"]))


class Technicals(unittest.TestCase):
    def test_uptrend(self):
        c = [{"t": 1_600_000_000 + i * 86400, "c": 100 * 1.001 ** i, "h": 100 * 1.001 ** i, "l": 100 * 1.001 ** i, "v": 1e5}
             for i in range(800)]
        t = T.analyse(c, [x["c"] * 0.9995 ** i for i, x in enumerate(c)])
        self.assertTrue(t["above_200"] and t["dma200_rising"] and t["golden"])
        self.assertEqual(t["from_high_pct"], 0.0)
        self.assertGreater(t["rs_1y"], 0)
        self.assertEqual(t["rsi"], 100.0)
        self.assertEqual(t["drawdown_3y"], 0.0)

    def test_short_history(self):
        self.assertIsNone(T.analyse([{"t": 0, "c": 1}] * 30))

    def test_chart_points(self):
        c = demo.candles("X", 500, "steady")
        pts = T.chart(c)
        self.assertEqual(pts[-1][0], c[-1]["t"])
        self.assertAlmostEqual(pts[-1][1], 500, delta=1)


class Screens(unittest.TestCase):
    def test_demo_screens(self):
        rows = []
        idx = [c["c"] for c in demo.index_candles()]
        for sym, name, _ in demo.universe():
            d = demo.fundamentals(sym, name)
            m = F.metrics(d)
            t = T.analyse(demo.candles(sym, d["top"]["price"], d["kind"]), idx)
            rows.append({"m": m, "t": t, "s": S.score(m, t)})
        self.assertTrue(any(S.in_screen("top", r) for r in rows))
        self.assertTrue(any(S.in_screen("coffee", r) for r in rows))
        magic = S.magic_formula(rows)
        self.assertTrue(magic and all(not r["m"]["financial"] for r in magic))
        banks = [r for r in rows if r["m"]["financial"]]
        self.assertTrue(banks)
        self.assertTrue(all(not any(c["id"] == "debt" for c in r["s"]["criteria"]) for r in banks))


if __name__ == "__main__":
    unittest.main()
