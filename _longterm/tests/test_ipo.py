"""IPOs: the apply/hold/exit rules, reading NSE's IPO JSON, and the IPO endpoints and alerts."""
import os
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import ipo  # noqa: E402
import ipoadvice as A  # noqa: E402

STRONG_BIZ = {"rev_growth": 25, "profit_growth": 30, "roe": 20, "de": 0.2, "pe": 30, "peer_pe": 40, "ofs_pct": 30}
FAIR_BIZ = {"rev_growth": 12, "profit_growth": 15, "roe": 12, "de": 0.8, "pe": 45, "peer_pe": 40, "ofs_pct": 60}
WEAK_BIZ = {"rev_growth": 4, "profit_growth": -3, "roe": 6, "de": 2, "pe": 80, "peer_pe": 35, "ofs_pct": 100}
HOT = {"qib": 80, "nii": 50, "retail": 12, "total": 45}


def j(subs, x=None, sme=False, status="closed"):
    return A.judge({"price_hi": 100, "sme": sme, "status": status, "subs": subs}, x or {})


class Rules(unittest.TestCase):
    def test_matrix(self):
        self.assertEqual(j(HOT, STRONG_BIZ)["key"], "apply_long")
        self.assertEqual(j(HOT, FAIR_BIZ)["key"], "apply_split")
        self.assertEqual(j(HOT, WEAK_BIZ)["key"], "apply_listing")
        self.assertEqual(j(HOT)["key"], "apply_listing")                       # business unknown
        mid = {"qib": 3, "total": 3}
        self.assertEqual(j(mid, STRONG_BIZ)["key"], "apply_quiet")
        self.assertEqual(j(mid, FAIR_BIZ)["key"], "skip")
        weak = j({"qib": 0.8, "total": 1.1}, STRONG_BIZ)
        self.assertEqual(weak["key"], "avoid")
        self.assertTrue(any("after listing" in p for p in weak["plan"]))

    def test_wait_before_numbers(self):
        r = j({}, dict(STRONG_BIZ, gmp=30), status="open")
        self.assertEqual(r["key"], "wait")
        self.assertIn("strong grey-market interest", " ".join(r["plan"]))
        self.assertEqual(r["gmp_pct"], 30)

    def test_gmp_counts(self):
        self.assertEqual(j({}, {"gmp": 30})["demand"], "strong")
        self.assertEqual(j({}, {"gmp": 12})["demand"], "good")
        self.assertEqual(j({}, {"gmp": 1})["demand"], "weak")
        self.assertEqual(j({"qib": 2, "total": 3}, {"gmp": 30})["demand"], "moderate")   # GMP alone can't beat QIB

    def test_sme_is_listing_only(self):
        self.assertEqual(j(HOT, STRONG_BIZ, sme=True)["key"], "apply_listing")
        self.assertEqual(j({"qib": 6, "total": 8}, STRONG_BIZ, sme=True)["key"], "skip")

    def test_allotment(self):
        self.assertIn("1 in 12", j(HOT)["allotment"])
        self.assertIn("every valid", A.allotment({"retail": 0.7}))

    def test_after_listing(self):
        def cs(open_, lows, closes):
            return [{"t": i, "o": open_ if i == 0 else c, "l": lo, "h": c * 1.01, "c": c} for i, (lo, c) in enumerate(zip(lows, closes))]
        hold = A.after_listing(100, cs(130, [125] + [128] * 60, [132] + [140] * 60), "strong")
        self.assertEqual(hold["tone"], "good")
        self.assertEqual(hold["listing_gain"], 30)
        broke = A.after_listing(100, cs(130, [125, 118], [132, 120]), "fair")
        self.assertTrue(broke["below_listing_low"])
        self.assertEqual(broke["tone"], "bad")
        under = A.after_listing(100, cs(95, [90, 89, 88], [96, 92, 88.5]), "fair")
        self.assertEqual(under["tone"], "bad")
        booked = A.after_listing(100, cs(150, [140, 150], [155, 160]), "weak")
        self.assertIn("Book", booked["advice"])


class Nse(unittest.TestCase):
    def test_issue_rows(self):
        r = ipo.parse_issue({"symbol": "abcl", "companyName": "ABC Ltd", "series": "EQ", "issueStartDate": "01-Dec-2026",
                             "issueEndDate": "03-Dec-2026", "issuePrice": "Rs.95 to Rs.100", "noOfTime": "2.35", "lotSize": "150"})
        self.assertEqual((r["symbol"], r["price_lo"], r["price_hi"], r["lot"], r["sme"]), ("ABCL", 95, 100, 150, False))
        self.assertEqual(r["listing"], "2026-12-08")                           # T+3 working days
        self.assertEqual(r["subs"]["total"], 2.35)
        self.assertTrue(ipo.parse_issue({"symbol": "X", "series": "SME", "issueEndDate": "2026-12-03"})["sme"])
        self.assertIsNone(ipo.parse_issue({"companyName": "no symbol"}))

    def test_subscription(self):
        obj = {"dataList": [
            {"srNo": "1", "category": "Qualified Institutional Buyers(QIBs)", "noOfShareOffered": "100", "noOfSharesBid": "4500",
             "noOfTotalMeant": "45.00"},
            {"category": "Non Institutional Investors", "noofshareoffered": "50", "noofsharesbid": "1000"},
            {"category": "Retail Individual Investors(RIIs)", "noOfTotalMeant": "7.5"},
            {"category": "Total", "noOfTotalMeant": "21.3"}]}
        self.assertEqual(ipo.parse_subs(obj), {"qib": 45.0, "nii": 20.0, "retail": 7.5, "total": 21.3})


PHONE = """Equity
Monomark Engineering (India) Limited
Equity
02-Dec-2026
04-Dec-2026
Active
Rs.180 to Rs.190
1,89,47,368
2.41
Swara Baby Products Limited
Equity
02-Dec-2026
04-Dec-2026
Active
-
5,33,00,000
Shree Balajee Tapes and Packaging Limited
SME
04-Dec-2026
08-Dec-2026
Forthcoming
Rs.95 to Rs.100
"""
DESK = ("COMPANY NAME\tSECURITY TYPE\tSYMBOL\tISSUE START DATE\tISSUE END DATE\tSTATUS\tPRICE RANGE\tISSUE SIZE\t"
        "NO. OF SHARES OFFERED\tNO. OF SHARES BID FOR\tNO. OF TIMES ISSUE IS SUBSCRIBED\n"
        "Encube Ethicals Limited\tEquity\tENCUBE\t03-Dec-2026\t07-Dec-2026\tActive\tRs.270 to Rs.284\t3,17,00,000\t1,00,00,000\t45,00,000\t0.45\n"
        "Integris Medtech Limited\tEquity\tINTEGRIS\t04-Dec-2026\t08-Dec-2026\tActive\tRs.100 to Rs.105\t1,30,00,000\t50,00,000\t\t\n")
SUBS = ("Sr.No.\tCategory\tNo. of shares offered/reserved\tNo. of shares bid for\tNo. of times of total meant for the category\n"
        "1\tQualified Institutional Buyers (QIBs)\t12,34,000\t5,55,30,000\t45.00\n"
        "2\tNon Institutional Investors\t9,25,500\t1,85,10,000\t20.00\n"
        "2(a)\tNon Institutional Investors (bids above Rs.10 lakh)\t6,17,000\t1,30,00,000\t21.07\n"
        "3\tRetail Individual Investors (RIIs)\t21,59,500\t1,61,96,250\t7.50\n"
        "\tTotal\t43,69,000\t9,03,36,250\t20.68\n"
        "Price Range\tRs.180 to Rs.190\nLot Size\t78\nSymbol\tMONOMARK\n")


class Pasted(unittest.TestCase):
    def test_phone_table(self):
        rows = ipo.parse_paste(PHONE)
        self.assertEqual([r["name"] for r in rows], ["Monomark Engineering (India) Limited", "Swara Baby Products Limited",
                                                     "Shree Balajee Tapes and Packaging Limited"])
        m, s, b = rows
        self.assertEqual((m["symbol"], m["price_lo"], m["price_hi"], m["subs"], m["close"], m["listing"]),
                         ("MONOMARKENGINEERING", 180, 190, {"total": 2.41}, "2026-12-04", "2026-12-09"))
        self.assertTrue(m["guess"])
        self.assertEqual((s["price_hi"], s["subs"]), (None, {}))
        self.assertTrue(b["sme"] and not m["sme"])

    def test_desk_table_with_headers(self):
        e, i = ipo.parse_paste(DESK)
        self.assertEqual((e["symbol"], e["price_hi"], e["subs"]["total"], e["issue_size"]), ("ENCUBE", 284, 0.45, "3,17,00,000"))
        self.assertNotIn("guess", e)
        self.assertEqual((i["symbol"], i["price_lo"], i["subs"]), ("INTEGRIS", 100, {}))
        self.assertEqual(ipo.parse_paste("nothing useful here 12"), [])

    def test_subscription(self):
        got = ipo.parse_detail(SUBS)
        self.assertEqual(got["subs"], {"qib": 45.0, "nii": 20.0, "retail": 7.5, "total": 20.68})
        self.assertEqual((got["price_lo"], got["price_hi"], got["lot"], got["symbol"]), (180, 190, 78, "MONOMARK"))
        phone = SUBS.replace("\t", "\n")                                # one cell per line, serial numbers included
        self.assertEqual(ipo.parse_detail(phone)["subs"], {"qib": 45.0, "nii": 20.0, "retail": 7.5, "total": 20.68})
        self.assertEqual(ipo.parse_detail("QIB\n1,00,000\n45,00,000")["subs"], {"qib": 45.0})   # times from shares

    def test_names(self):
        self.assertEqual(ipo.norm_name("Monomark Engineering (India) Limited"), ipo.norm_name("MONOMARK ENGINEERING (INDIA) LTD"))


class Endpoints(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.env = dict(os.environ)
        os.environ.update(LT_DATA_DIR=cls.tmp.name, LT_DEMO="1", LT_SHARED_SETTINGS=os.path.join(cls.tmp.name, "x.json"))
        import importlib.util
        spec = importlib.util.spec_from_file_location("server_ipo_test", os.path.join(HERE, "server.py"))
        cls.srv = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.srv)

    @classmethod
    def tearDownClass(cls):
        os.environ.clear()
        os.environ.update(cls.env)

    def test_flow(self):
        srv, dev = self.srv, "ipo-device-0001"
        board = ipo.board()
        self.assertEqual([r["status"] for r in board][:3], ["open"] * 3)
        self.assertEqual(ipo.detail("SARAVANA")["judge"]["key"], "apply_long")
        self.assertIn("error", ipo.detail("NOPE"))
        self.assertEqual(srv.post_me("/api/ipo/inputs", {"device": dev, "symbol": "SARAVANA", "inputs": WEAK_BIZ})[0], 200)
        ins = srv.device(dev)["ipo"]["inputs"]
        self.assertEqual(ipo.detail("SARAVANA", ins)["judge"]["key"], "apply_listing")
        self.assertEqual(srv.post_me("/api/ipo/inputs", {"device": dev, "symbol": "NOPE", "inputs": {}})[0], 400)
        self.assertEqual(srv.post_me("/api/ipo/allot", {"device": dev, "symbol": "ORBITAL", "price": 148, "qty": 101})[0], 200)
        me = srv.me(dev)["ipo"]
        self.assertEqual(me["allotted"][0]["after"]["tone"], "good")
        code, r = srv.post_me("/api/ipo/check", {"device": dev, "price_hi": 100, "qib": 40, "total": 30})
        self.assertEqual(r["key"], "apply_listing")
        self.assertIn("error", srv.post_me("/api/ipo/check", {"device": dev})[1])

    def test_paste(self):
        srv, dev = self.srv, "ipo-paster-0001"
        code, r = srv.post_me("/api/ipo/paste", {"device": dev, "text": PHONE})
        self.assertEqual((code, len(r["added"])), (200, 3))
        code, r = srv.post_me("/api/ipo/paste", {"device": dev, "text": PHONE.replace("2.41", "5.5")})
        self.assertEqual((len(r["added"]), len(r["updated"])), (0, 3))           # pasting again updates, never doubles
        self.assertEqual(ipo.KNOWN["MONOMARKENGINEERING"]["subs"]["total"], 5.5)
        self.assertEqual(srv.post_me("/api/ipo/paste", {"device": dev, "text": "hello"})[0], 400)
        code, r = srv.post_me("/api/ipo/paste", {"device": dev, "symbol": "MONOMARKENGINEERING", "text": SUBS})
        self.assertEqual(code, 200)
        rec = ipo.KNOWN["MONOMARKENGINEERING"]
        self.assertEqual((rec["subs"]["qib"], rec["lot"], rec["ticker"]), (45.0, 78, "MONOMARK"))
        self.assertEqual(ipo.tick(rec), "MONOMARK")
        self.assertEqual(srv.post_me("/api/ipo/paste", {"device": dev, "symbol": "MONOMARKENGINEERING", "text": "x"})[0], 400)
        sb = ipo.KNOWN["SHREEBALAJEETAPESAND"]                            # its NSE symbol found by name once listed
        srv.UNIVERSE["SBTPL"] = {"name": "SHREE BALAJEE TAPES AND PACKAGING LTD", "sid": "1"}
        self.assertEqual(ipo.tick(sb), "SBTPL")
        for k in ("MONOMARKENGINEERING", "SWARABABYPRODUCTS", "SHREEBALAJEETAPESAND"):
            ipo.KNOWN.pop(k)

    def test_alerts(self):
        srv = self.srv
        sent = []
        srv.PUSH.send = lambda title, body, tag="", url="/", only=None: sent.append((title, only))
        a = srv.device("ipo-phone-a-1")
        a.update(endpoint="https://push.example/ia", ipo={"alerts": True})
        srv.device("ipo-phone-b-1").update(endpoint="https://push.example/ib", ipo={})
        rec = ipo.KNOWN["SARAVANA"]
        evening = datetime.combine(date.fromisoformat(rec["close"]), datetime.min.time(), timezone(timedelta(hours=5, minutes=30))) + timedelta(hours=16)
        lines = ipo.alert_lines(a["ipo"], evening)
        self.assertTrue(any(k == "ipo-last-SARAVANA" and "hold for the long term" in t for k, t, _ in lines))
        srv.notify_ipos()
        self.assertTrue(sent and all(o == ["https://push.example/ia"] for _, o in sent))
        n = len(sent)
        srv.notify_ipos()
        self.assertEqual(len(sent), n)
        b = {"allotted": [{"symbol": "BRIGHTEN", "price": 190, "qty": 78}]}
        self.assertTrue(any(k.startswith("ipo-exit-BRIGHTEN") for k, _, _ in ipo.alert_lines(b)))


if __name__ == "__main__":
    unittest.main()
