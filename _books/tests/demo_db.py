"""Make a demo database of made-up entries for trying the Tally view:
    BOOKS_DB=/tmp/demo.db python3 tests/demo_db.py && BOOKS_DB=/tmp/demo.db BOOKS_PORT=3029 python3 books.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import books  # noqa: E402

books.init()
con = books.db()
con.execute("INSERT OR IGNORE INTO accounts(name,owner,kind) VALUES('Demo Bank 1234','Self','Bank')")
con.commit()
acct = con.execute("SELECT id FROM accounts WHERE name='Demo Bank 1234'").fetchone()[0]
con.close()
bal, txns = 50000.0, []
for m in range(1, 13):
    y, mo = (2025, m + 3) if m <= 9 else (2026, m - 9)
    for day, nar, dr, cr in ((3, "UPI-PATIENT DEMO-OKAXIS", 0, 18000), (5, "NEFT-DEMO DENTAL LAB", 4000, 0),
                             (7, "RENT DEMO LANDLORD", 12000, 0), (15, "UPI-PATIENT TWO-OKSBI", 0, 9000),
                             (25, "SALARY DEMO STAFF", 8000, 0)):
        bal += cr - dr
        txns.append(dict(date=f"{y}-{mo:02d}-{day:02d}", narration=nar, ref="", debit=float(dr),
                         credit=float(cr), balance=bal))
books.import_txns(acct, txns)
con = books.db()
for pat, cat in (("PATIENT", "Patient receipts"), ("LAB", "Lab charges"), ("RENT", "Rent"),
                 ("SALARY", "Staff salaries")):
    con.execute("UPDATE txns SET category=? WHERE narration LIKE ?", (cat, f"%{pat}%"))
con.commit()
con.close()
books.save_doc(books.db(), "Form 16", "Demo College", "Form 16 for AY 2026-27", "Form16.pdf", b"%PDF-1.4 demo",
               "2026-06-10", fy=2025)
print("demo data in", books.DB)
