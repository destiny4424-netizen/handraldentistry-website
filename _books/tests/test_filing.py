"""The return filing desk: due dates, belated returns, late fee and interest.

Run from _books/:  python3 -m unittest discover tests
Made-up entries only.
"""
import os
import sys
import tempfile
import unittest
from datetime import date

HERE = os.path.dirname(os.path.abspath(__file__))
os.environ.setdefault("BOOKS_DB", os.path.join(tempfile.mkdtemp(), "books.db"))
sys.path.insert(0, os.path.dirname(HERE))
import books  # noqa: E402


class Filing(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.old_db, cls.old_today = books.DB, books.today
        books.DB = os.path.join(tempfile.mkdtemp(), "books.db")
        books.init()
        con = books.db()
        con.execute("INSERT INTO accounts(name,owner,kind) VALUES('Test Bank 4321','Self','Bank')")
        con.commit()
        acct = con.execute("SELECT id FROM accounts WHERE name='Test Bank 4321'").fetchone()[0]
        con.close()
        bal, txns = 0.0, []
        for m in range(12):  # Rs 1,50,000 of patient receipts a month in FY 2025-26, nothing else
            y, mo = (2025, m + 4) if m < 9 else (2026, m - 8)
            bal += 150000
            txns.append(dict(date=f"{y}-{mo:02d}-05", narration="UPI-PATIENT TEST", ref="", debit=0.0,
                             credit=150000.0, balance=bal))
        books.import_txns(acct, txns)
        con = books.db()
        con.execute("UPDATE txns SET category='Patient receipts'")
        con.commit()
        con.close()

    @classmethod
    def tearDownClass(cls):
        books.DB, books.today = cls.old_db, cls.old_today

    def on(self, d):
        books.today = lambda: d

    def test_window(self):
        self.on(date(2026, 7, 1))
        w = books.filing_window(2025)
        self.assertEqual((w["stage"], w["section"], w["due"], w["days_left"]), ("on time", "139(1)", "2026-07-31", 30))
        self.on(date(2026, 12, 15))
        w = books.filing_window(2025)
        self.assertEqual((w["stage"], w["last"], w["days_left"]), ("belated", "2026-12-31", 16))
        self.assertEqual(books.filing_window(2025, on=date(2027, 1, 2))["stage"], "updated")
        self.assertEqual(books.filing_window(2025, on=date(2031, 4, 1))["stage"], "closed")
        self.assertEqual(books.filing_window(2025, audit=True, on=date(2026, 10, 1))["stage"], "on time")
        self.assertEqual(books.months_or_part(date(2026, 8, 1), date(2026, 12, 15)), 5)

    def test_late_return(self):
        q = {"fy": ["2025"], "owner": ["Self"]}
        self.on(date(2026, 7, 15))
        t = books.api_tax(q)
        # 18 lakh receipts, 44ADA: 9 lakh income, under the 12 lakh 87A limit: no tax, no fee.
        self.assertEqual(t["best"]["method"], "44ADA")
        self.assertEqual(t["best"]["due"], 0)
        self.assertFalse(any(o["blocked"] for o in t["options"]))
        self.on(date(2026, 12, 15))
        t = books.api_tax(q)
        self.assertTrue(all(o["blocked"] for o in t["options"] if o["regime"] == "old"))
        self.assertEqual(t["best"]["regime"], "new")
        self.assertEqual(t["best"]["late"]["fee"], 5000)       # income above 5 lakh
        self.assertEqual(t["best"]["balance"], 5000)
        self.assertIn("139(4)", t["notes"][0])
        g = books.itr_guide(q)
        self.assertTrue(any("139(4)" in (r["note"] or "") for r in g["rows"]))
        self.assertTrue(any(r["field"] == "Fee 234F" and r["value"] == 5000 for r in g["rows"]))

    def test_interest(self):
        self.on(date(2026, 12, 15))
        f = dict(tds=0, paid=0)
        win = books.filing_window(2025)
        c = books.late_costs(dict(due=100050, total=2500000, regime="new"), f, 2025, win)
        self.assertEqual((c["months_a"], c["i234a"]), (5, 5000.0))    # 1% a month on 1,00,000 (rounded down)
        self.assertEqual((c["months_b"], c["i234b"]), (9, 9000.0))    # from 1 April 2026
        c = books.late_costs(dict(due=100000, total=2500000, regime="new"), dict(tds=0, paid=95000), 2025, win)
        self.assertEqual(c["i234b"], 0)                               # 90% paid in advance

    def test_desk(self):
        self.on(date(2026, 12, 15))
        d = books.api_filing({"fy": ["2025"], "owner": ["Self"]})
        self.assertEqual(d["ay"], "2026-27")
        self.assertEqual(d["window"]["stage"], "belated")
        self.assertEqual(d["banks"][0]["cells"], ["in"] * 12)
        steps = {s["key"]: s["done"] for s in d["steps"]}
        self.assertFalse(steps["gmail"])
        self.assertTrue(steps["banks"])
        self.assertTrue(steps["sort"])
        self.assertFalse(steps["ais"])
        books.save_filing_settings({"fy": 2025, "due": "2026-12-20", "iea": True})
        self.assertEqual(books.filing_window(2025)["stage"], "on time")
        books.save_filing_settings({"fy": 2025, "due": "", "iea": False})
        self.assertEqual(books.filing_window(2025)["stage"], "belated")


if __name__ == "__main__":
    unittest.main()
