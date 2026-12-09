"""News radar (catalyst.py): stories sorted into what moves a stock, the news score, alerts, NSE filings.
    cd _trade && python3 -m unittest discover tests
"""
import os
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(HERE)), "_scanner"))
import catalyst                                          # noqa: E402
import best                                              # noqa: E402


class Classify(unittest.TestCase):
    def test_types_and_amounts(self):
        cases = {
            "HAL bags ₹15,000 crore AMCA development contract from defence ministry": ("order", 9, 15000),
            "BEL wins orders worth Rs 572 cr": ("order", 6, 572),
            "Adani Ports wins $1.2 billion contract": ("order", 9, 10560),
            "L&T secures 'mega' order in Middle East": ("order", 9, None),
            "Tata Motors Q2 results: net profit falls 30%": ("results_bad", -6, None),
            "Infosys Q3 profit rises 8%, beats estimates": ("results_good", 5, None),
            "Jefferies upgrades Zomato, raises target": ("upgrade", 4, None),
            "SEBI bars promoters of XYZ": ("fraud", -7, None),
            "Dr Reddy's gets USFDA warning letter for Hyderabad unit": ("fda_bad", -6, None),
            "Promoter sells 2% stake via block deal": ("stake_sell", -3, None),
            "TCS board approves buyback of ₹18,000 crore": ("buyback", 4, 18000),
            "Mankind Pharma Receives GST Penalty Order for FY2020-21": ("tax", -2, None),
            "Mankind Pharma receives Rs 2.05-crore GST penalty notice; to appeal order": ("tax", -2, 2.0),
            "In order to grow, company plans hiring": (None, 0, None),
            "Nifty ends higher; IT stocks gain": (None, 0, None),
        }
        for text, want in cases.items():
            with self.subTest(text):
                self.assertEqual(catalyst.classify(text), want)

    def test_whose_order_it_is(self):
        self.assertEqual(catalyst.classify("Tata Projects Wins Rs 40 Billion POWERGRID Contract", "POWERGRID",
                                           "Power Grid Corporation of India Ltd")[0], None)
        self.assertEqual(catalyst.classify("Power Grid Approves ₹373.86 Crore OPGW Fibre Project to Upgrade Northern Region Grid",
                                           "POWERGRID", "Power Grid Corporation of India Ltd")[:2], ("expansion", 2))
        self.assertEqual(catalyst.classify("Malappuram shop loses ₹10 lakh to cyber fraud; PNB told to refund money",
                                           "PNB", "Punjab National Bank")[0], None)
        self.assertEqual(catalyst.classify("Bagging/Receiving of orders/contracts: secured orders worth Rs 572 crore",
                                           "BEL", "Bharat Electronics Ltd", own=True), ("order", 6, 572))

    def test_mentions_keeps_other_companies_out(self):
        self.assertTrue(catalyst.mentions("HAL bags AMCA contract", "HAL", "Hindustan Aeronautics Ltd"))
        self.assertTrue(catalyst.mentions("Hindustan Aeronautics shares jump", "HAL", "Hindustan Aeronautics Ltd"))
        self.assertFalse(catalyst.mentions("Hindustan Unilever profit rises", "HAL", "Hindustan Aeronautics Ltd"))
        self.assertFalse(catalyst.mentions("Tata Motors Q2", "TATASTEEL", "Tata Steel Ltd"))

    def test_nse_filings(self):
        raw = [{"symbol": "BEL", "desc": "Bagging/Receiving of orders/contracts", "sort_date": "2026-12-08 18:45:12",
                "attchmntText": "Bharat Electronics Limited has informed the Exchange that it has secured orders worth Rs. 572 crore.",
                "attchmntFile": "https://nsearchives.nseindia.com/x.pdf"},
               {"symbol": "", "desc": "junk"}, {"symbol": "X", "desc": "no date"}]
        rows = catalyst.nse_rows(raw)
        self.assertEqual(len(rows), 1)
        sym, title, ts, link, text = rows[0]
        self.assertEqual(sym, "BEL")
        self.assertEqual(catalyst.classify(title + " " + text), ("order", 6, 572))
        self.assertEqual(catalyst.fetch_nse(lambda url: (_ for _ in ()).throw(OSError("blocked"))), [])


class RadarScore(unittest.TestCase):
    def setUp(self):
        self.r = catalyst.Radar(os.path.join(tempfile.mkdtemp(), "r.json"))
        self.t = time.time()

    def test_one_story_many_outlets_counts_once_and_fades(self):
        self.r.add("HAL", "HAL bags ₹15,000 crore AMCA contract", self.t - 3600, "A")
        self.r.add("HAL", "HAL bags ₹15,000 crore AMCA contract", self.t - 3000, "B")          # the same headline
        self.r.add("HAL", "Hindustan Aeronautics wins big order from defence ministry", self.t - 1800, "C")
        self.assertEqual(self.r.score("HAL"), 9)                                               # one order, the biggest
        self.assertEqual(self.r.score("HAL", at=self.t + 30 * 3600), 4.5)                      # a day later: half
        self.r.add("HAL", "HAL Q2 profit jumps 20%", self.t - 600, "D")
        self.assertEqual(self.r.score("HAL"), 10)                                              # capped
        self.assertFalse(self.r.add("HAL", "HAL old order", self.t - 80 * 3600, "E"))           # older than 3 days

    def test_table_alerts_and_saved(self):
        self.r.add("HAL", "HAL bags ₹15,000 crore AMCA contract", self.t - 3600, "A")
        self.r.add("INFY", "Infosys cuts revenue guidance", self.t - 3600, "B")
        self.r.add("TCS", "TCS declares dividend", self.t - 3600, "C")
        self.r.add("XYZ", "Nifty ends higher", self.t, "D")                                    # not news that moves it
        self.assertEqual([x["sym"] for x in self.r.table()], ["HAL", "INFY", "TCS"])
        self.assertEqual([a["sym"] for a in self.r.to_alert()], ["HAL"])                       # +9; INFY -5 and TCS +1 aren't
        self.assertEqual(self.r.to_alert(), [])                                                 # once
        self.r.save()
        again = catalyst.Radar(self.r.path)
        self.assertEqual(again.score("HAL"), 9)
        self.assertEqual(again.to_alert(), [])


class InBest(unittest.TestCase):
    def test_news_helps_a_buy_and_hurts_a_sell(self):
        c = {"side": "BUY", "radar": 9}
        self.assertEqual(best._common(c, 1, 70), 79)
        self.assertEqual(best._common(dict(c, radar=-6), 1, 70), 64)
        self.assertEqual(best._common(c, -1, 70), 61)


if __name__ == "__main__":
    unittest.main()
