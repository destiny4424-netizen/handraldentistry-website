"""Moving the books from another copy (the laptop's books.db) to this server.

Run from _books/:  python3 -m unittest discover tests
Made-up entries only.
"""
import json
import os
import sqlite3
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
os.environ.setdefault("BOOKS_DB", os.path.join(tempfile.mkdtemp(), "books.db"))
sys.path.insert(0, os.path.dirname(HERE))
import books  # noqa: E402
import login  # noqa: E402


def make_laptop_db(path):
    """An older-style books.db with a few entries of its own."""
    old = books.DB
    books.DB = path
    books.init()
    con = books.db()
    con.execute("INSERT INTO accounts(name,owner,kind) VALUES('Laptop Bank 1111','Self','Bank')")
    con.execute("INSERT INTO settings VALUES('mail_user','laptop@example.com')")
    con.commit()
    acct = con.execute("SELECT id FROM accounts").fetchone()[0]
    con.close()
    books.import_txns(acct, [dict(date=f"2025-{m:02d}-10", narration=f"UPI-TEST {m}", ref="", debit=0.0,
                                  credit=1000.0, balance=1000.0 * m) for m in range(4, 10)])
    books.DB = old


class Move(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.old_db = books.DB
        books.DB = os.path.join(tempfile.mkdtemp(), "books.db")
        books.init()
        con = books.db()
        con.execute("INSERT INTO accounts(name,owner,kind) VALUES('Server Bank 2222','Self','Bank')")
        con.commit()
        con.close()
        login.set_password("server-password-1")
        cls.srv = books.ThreadingHTTPServer(("127.0.0.1", 0), books.Handler)
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        books.DB = cls.old_db

    def post(self, path, data, cookie=""):
        h = {"X-Forwarded-For": "203.0.113.5", "Host": "books.example.com"}
        if cookie:
            h["Cookie"] = f"{login.COOKIE}={cookie}"
        req = urllib.request.Request(self.base + path, data=data, headers=h, method="POST")
        try:
            r = urllib.request.urlopen(req)
        except urllib.error.HTTPError as e:
            r = e
        return r.status, json.loads(r.read()), r.headers.get("Set-Cookie") or ""

    def test_move(self):
        laptop = os.path.join(tempfile.mkdtemp(), "books.db")
        make_laptop_db(laptop)
        with open(laptop, "rb") as fh:
            data = fh.read()
        self.assertEqual(self.post("/api/move/upload", data)[0], 401)        # needs sign-in
        tok = self.post("/api/auth/password", json.dumps({"password": "server-password-1"}).encode())[2]
        tok = tok.split(";")[0].partition("=")[2]
        s, d, _ = self.post("/api/move/upload", b"not a database at all", tok)
        self.assertEqual(s, 400)
        s, d, _ = self.post("/api/move/upload", data, tok)
        self.assertEqual((s, d["entries"], d["names"]), (200, 6, ["Laptop Bank 1111"]))
        s, d, _ = self.post("/api/move/apply", b"{}", tok)
        self.assertEqual(s, 200, d)
        self.assertEqual(d["now"]["names"], ["Laptop Bank 1111"])
        self.assertTrue(os.path.exists(os.path.join(os.path.dirname(books.DB), d["backup"])))
        # still signed in, same password, laptop's Gmail address kept
        s, d, _ = self.post("/api/move/apply", b"{}", tok)
        self.assertEqual(s, 400)                                             # nothing uploaded now
        self.assertEqual(self.post("/api/auth/password",
                                   json.dumps({"password": "server-password-1"}).encode())[0], 200)
        con = sqlite3.connect(books.DB)
        self.assertEqual(con.execute("SELECT value FROM settings WHERE key='mail_user'").fetchone()[0],
                         "laptop@example.com")
        con.close()


if __name__ == "__main__":
    unittest.main()
