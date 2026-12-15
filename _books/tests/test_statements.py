"""Statements from Gmail for every bank, CAS and tax documents, and the Statements vault.

Run from _books/:  python3 -m unittest discover tests
Uses a made-up mailbox; no real email, statement or person is involved.
"""
import email.message
import io
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.request
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
TMP = tempfile.mkdtemp()
os.environ["BOOKS_DB"] = os.path.join(TMP, "books.db")
sys.path.insert(0, os.path.dirname(HERE))
import books  # noqa: E402

books.init()


def make_pdf(lines, password=None):
    from reportlab.lib import pdfencrypt
    from reportlab.pdfgen import canvas
    buf = io.BytesIO()
    enc = pdfencrypt.StandardEncryption(password, canPrint=1) if password else None
    c = canvas.Canvas(buf, encrypt=enc)
    y = 800
    for ln in lines:
        c.drawString(40, y, ln)
        y -= 16
    c.save()
    return buf.getvalue()


SBI_LINES = [
    "State Bank Demo - Statement of Account",
    "Account No : 00000031234567891",
    "Period: 01/04/2025 to 30/04/2025",
    "Opening Balance : 10,000.00",
    "02/04/25 UPI-RAMESH KUMAR-OKSBI 500.00 10,500.00",
    "05/04/25 NEFT-LAB WORKS DENTAL 2,000.00 8,500.00",
    "20/04/25 UPI-SURESH-PAYTM 1,250.00 9,750.00",
]


def mail(sender, subject, files, date="Mon, 05 May 2025 10:00:00 +0530"):
    m = email.message.EmailMessage()
    m["From"], m["Subject"], m["Date"] = sender, subject, date
    m.set_content("Please find attached.")
    for name, data in files:
        m.add_attachment(data, maintype="application", subtype="pdf", filename=name)
    return m


class FakeIMAP:
    """Enough of imaplib.IMAP4_SSL for fetch_statements."""
    messages = []

    def __init__(self, *a, **k):
        pass

    def login(self, user, pw):
        return "OK", []

    def list(self):
        return "OK", [b'(\\HasNoChildren \\All) "/" "[Gmail]/All Mail"']

    def select(self, *a, **k):
        return "OK", []

    def uid(self, cmd, *args):
        if cmd == "SEARCH":
            q = args[-1]
            hits = [str(i + 1).encode() for i, (_, query) in enumerate(self.messages) if query in q]
            return "OK", [b" ".join(hits)]
        n = int(args[0]) - 1
        if "X-GM-MSGID" in args[1]:
            return "OK", [b"1 (X-GM-MSGID %d)" % (9000 + n)]
        return "OK", [(b"1", self.messages[n][0].as_bytes())]

    def logout(self):
        pass


class Classify(unittest.TestCase):
    def test_kinds(self):
        c = books.classify_mail
        self.assertEqual(c("SBI <cbssbi.cas@alerts.sbi.co.in>", "Account Statement for April 2025"),
                         ("Bank statement", "SBI"))
        self.assertEqual(c("ICICI Bank <credit_cards@icicibank.com>", "ICICI Bank Credit Card Statement"),
                         ("Card statement", "ICICI"))
        self.assertEqual(c("HDFC Bank <alerts@hdfcbank.net>", "HDFC Bank Combined Email Statement for March-2025"),
                         ("HDFC", "HDFC"))
        self.assertEqual(c("CAMS <donotreply@camsonline.com>", "Consolidated Account Statement - CAMS"),
                         ("Mutual fund CAS", "CAMS"))
        self.assertEqual(c("NSDL CAS <nsdl-cas@nsdl.co.in>", "NSDL CAS for April 2025")[0], "Demat CAS")
        self.assertEqual(c("Zerodha <no-reply@zerodha.net>", "Tax P&L statement FY 2024-25"),
                         ("Broker P&L", "Zerodha"))
        self.assertEqual(c("HR <hr@example-college.edu.in>", "Form 16 for FY 2024-25")[0], "Form 16")
        self.assertEqual(c("HR <hr@x.in>", "Form 16A - TDS certificate Q4")[0], "TDS certificate")
        self.assertEqual(c("SBI <x@sbi.co.in>", "Interest Certificate FY 2024-25")[0], "Interest certificate")
        self.assertEqual(c("Star Health <a@starhealth.in>", "Premium paid certificate for 80D")[0],
                         "Insurance certificate")
        self.assertEqual(c("Axis <a@axisbank.com>", "Home Loan provisional interest certificate")[0],
                         "Loan certificate")
        self.assertEqual(c("e-Filing <intimations@cpc.incometax.gov.in>", "Intimation u/s 143(1) for AY 2025-26")[0],
                         "Income tax")
        # A broker's other statements are not bank statements.
        self.assertEqual(c("Kotak <service.securities@kotak.com>", "Statement of Funds and Securities")[0], "Other")
        # "Refund" from a shop is not an income-tax mail.
        self.assertEqual(c("Shop <a@shop.in>", "Your refund receipt")[0], "Other")

    def test_year(self):
        f = books.doc_fy
        self.assertEqual(f("Form 16 for AY 2025-26", "2025-06-10", "Form 16"), 2024)
        self.assertEqual(f("Interest certificate F.Y. 2024-2025", "2025-04-20", "Interest certificate"), 2024)
        self.assertEqual(f("Statement from 01 Apr 2025 to 30 Apr 2025", "2025-05-03", "Bank statement"), 2025)
        self.assertEqual(f("Your statement", "2025-04-03", "Bank statement"), 2024)  # March's, sent in April
        self.assertEqual(f("Form 16", "2025-06-10", "Form 16"), 2024)
        self.assertEqual(f("Premium receipt", "2025-11-10", "Insurance certificate"), 2025)

    def test_digits(self):
        d = books.account_digits
        self.assertEqual(d("Statement for A/c XX4567", "", ""), "4567")
        self.assertEqual(d("Card ending 1122 statement", "", ""), "1122")
        self.assertEqual(d("Statement", "Account No : 00000031234567891 Branch", ""), "7891")
        self.assertEqual(d("Statement", "", "stmt_XXXX9988_apr.pdf"), "9988")

    def test_passwords(self):
        con = books.db()
        con.execute("INSERT OR REPLACE INTO settings VALUES('pdf_passwords',?)", ("ABCDE1234F\n15081980\nRAVI1508",))
        con.commit()
        pw = books.mail_settings(con)["pdf_passwords"]
        con.close()
        for p in ("ABCDE1234F", "abcde1234f", "abcde1234f15081980", "ravi1508"):
            self.assertIn(p, pw)


class FromGmail(unittest.TestCase):
    def test_fetch_other_banks_and_documents(self):
        con = books.db()
        for k, v in (("mail_user", "someone@example.com"), ("mail_pass", "app password"),
                     ("pdf_passwords", "DEMO1508"), ("mail_since", "2025-04-01"), ("mail_skip", "4455")):
            con.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", (k, v))
        con.commit()
        con.close()
        sbi = make_pdf(SBI_LINES, "DEMO1508")
        form16 = make_pdf(["FORM NO. 16", "Assessment Year 2025-26", "Total tax deducted 12,000.00"])
        skipped = make_pdf([ln.replace("31234567891", "31234564455") for ln in SBI_LINES])
        FakeIMAP.messages = [
            (mail("SBI <cbssbi.cas@alerts.sbi.co.in>", "e-Account Statement for April 2025",
                  [("AccountStatement.pdf", sbi)]), "sbi.co.in"),
            (mail("Payroll <payroll@college.example.in>", "Form 16 for AY 2025-26",
                  [("Form16.pdf", form16)], "Tue, 10 Jun 2025 10:00:00 +0530"), "Form 16"),
            (mail("SBI <cbssbi.cas@alerts.sbi.co.in>", "e-Account Statement for April 2025 (joint)",
                  [("Stmt.pdf", skipped)], "Tue, 06 May 2025 10:00:00 +0530"), "sbi.co.in"),
        ]
        real = books.imaplib.IMAP4_SSL
        books.imaplib.IMAP4_SSL = FakeIMAP
        try:
            done, errors = books.fetch_statements()
            again = books.fetch_statements()  # nothing new the second time
        finally:
            books.imaplib.IMAP4_SSL = real
        con = books.db()
        log = {r["subject"]: dict(r) for r in con.execute("SELECT * FROM mail_log")}
        self.assertEqual((done, errors), (3, 0), log)
        self.assertEqual(again, (0, 0))
        st = log["e-Account Statement for April 2025"]
        self.assertEqual((st["status"], st["added"], st["account"]), ("ok", 3, "SBI 7891"))
        acct = con.execute("SELECT id, kind FROM accounts WHERE name='SBI 7891'").fetchone()
        self.assertEqual(acct["kind"], "Bank")
        rows = con.execute("SELECT date, debit, credit FROM txns WHERE account_id=? ORDER BY date",
                           (acct["id"],)).fetchall()
        self.assertEqual([tuple(r) for r in rows], [("2025-04-02", 0.0, 500.0), ("2025-04-05", 2000.0, 0.0),
                                                    ("2025-04-20", 0.0, 1250.0)])
        self.assertEqual(log["Form 16 for AY 2025-26"]["status"], "saved")
        self.assertTrue(log["e-Account Statement for April 2025 (joint)"]["detail"].startswith("skipped"))
        self.assertIsNone(con.execute("SELECT id FROM accounts WHERE name LIKE '%4455%'").fetchone())
        docs = {r["filename"]: dict(r) for r in con.execute("SELECT filename, kind, fy, locked, source FROM docs")}
        con.close()
        self.assertEqual((docs["Form16.pdf"]["kind"], docs["Form16.pdf"]["fy"]), ("Form 16", 2024))
        sbi_doc = docs["AccountStatement.pdf"]
        self.assertEqual((sbi_doc["kind"], sbi_doc["fy"], sbi_doc["locked"], sbi_doc["source"]),
                         ("Bank statement", 2025, 1, "SBI"))
        self.assertEqual(docs["Stmt.pdf"]["locked"], 0)
        listed = books.api_docs({"fy": ["2025"]})
        self.assertEqual(len(listed["docs"]), 2)  # both SBI statements (the skipped one's file is kept)
        self.assertIn("Form 16", listed["missing"])
        z = zipfile.ZipFile(io.BytesIO(books.docs_zip({"fy": ["2024"]})))
        self.assertTrue(any(n.startswith("Form 16/") for n in z.namelist()), z.namelist())


class Http(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = books.ThreadingHTTPServer(("127.0.0.1", 0), books.Handler)
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def get(self, path):
        with urllib.request.urlopen(self.base + path) as r:
            return r.status, r.headers.get("Content-Type"), r.read()

    def test_pages_and_vault(self):
        s, ctype, body = self.get("/tally")
        self.assertEqual(s, 200)
        self.assertIn("text/html", ctype)
        self.assertIn(b"Statements vault", body)
        req = urllib.request.Request(self.base + "/api/docs/upload?name=ais.json&kind=AIS%20%2F%2026AS&fy=2023",
                                     data=b'{"demo": true}', method="POST")
        did = json.load(urllib.request.urlopen(req))["id"]
        d = json.loads(self.get("/api/docs?fy=2023")[2])
        self.assertEqual([x["kind"] for x in d["docs"]], ["AIS / 26AS"])
        self.assertEqual(self.get(f"/api/docs/file?id={did}")[2], b'{"demo": true}')
        self.assertEqual(self.get("/statements.zip?fy=2023")[1], "application/zip")
        v = json.loads(self.get("/api/tally/vouchers?fy=2025&ledger=")[2])
        self.assertIn("vouchers", v)
        urllib.request.urlopen(urllib.request.Request(self.base + "/api/docs/delete",
                                                      data=json.dumps({"id": did}).encode(), method="POST"))
        self.assertEqual(json.loads(self.get("/api/docs?fy=2023")[2])["docs"], [])


if __name__ == "__main__":
    unittest.main()
