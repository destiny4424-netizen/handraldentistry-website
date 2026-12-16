"""Sign-in: password, sessions, Face ID (passkeys) and forgot password.

Run from _books/:  python3 -m unittest discover tests
A made-up key stands in for the phone; no real account or email is used.
"""
import base64
import hashlib
import json
import os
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

from cryptography.hazmat.primitives import hashes  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import ec  # noqa: E402

RP, ORIGIN = "books.example.com", "https://books.example.com"


def b64u(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def cbor_enc(v):
    def head(major, n):
        if n < 24:
            return bytes([major << 5 | n])
        for info, size in ((24, 1), (25, 2), (26, 4), (27, 8)):
            if n < 1 << (8 * size):
                return bytes([major << 5 | info]) + n.to_bytes(size, "big")
    if isinstance(v, bool):
        return bytes([0xf5 if v else 0xf4])
    if isinstance(v, int):
        return head(0, v) if v >= 0 else head(1, -1 - v)
    if isinstance(v, bytes):
        return head(2, len(v)) + v
    if isinstance(v, str):
        return head(3, len(v.encode())) + v.encode()
    if isinstance(v, dict):
        return head(5, len(v)) + b"".join(cbor_enc(k) + cbor_enc(x) for k, x in v.items())
    raise TypeError(v)


class Phone:
    """A pretend authenticator with Face ID."""
    def __init__(self, rp=RP):
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.cred = os.urandom(16)
        self.count = 0
        self.rp = rp

    def create(self, challenge, origin=ORIGIN):
        n = self.key.public_key().public_numbers()
        cose = cbor_enc({1: 2, 3: -7, -1: 1, -2: n.x.to_bytes(32, "big"), -3: n.y.to_bytes(32, "big")})
        ad = (hashlib.sha256(self.rp.encode()).digest() + bytes([1 | 4 | 64]) + (0).to_bytes(4, "big") +
              bytes(16) + len(self.cred).to_bytes(2, "big") + self.cred + cose)
        cd = json.dumps({"type": "webauthn.create", "challenge": challenge, "origin": origin}).encode()
        return dict(clientDataJSON=b64u(cd), attestationObject=b64u(cbor_enc({"fmt": "none", "attStmt": {},
                                                                               "authData": ad})), name="iPhone")

    def get(self, challenge, origin=ORIGIN, flags=1 | 4):
        self.count += 1
        ad = hashlib.sha256(self.rp.encode()).digest() + bytes([flags]) + self.count.to_bytes(4, "big")
        cd = json.dumps({"type": "webauthn.get", "challenge": challenge, "origin": origin}).encode()
        sig = self.key.sign(ad + hashlib.sha256(cd).digest(), ec.ECDSA(hashes.SHA256()))
        return dict(id=b64u(self.cred), clientDataJSON=b64u(cd), authenticatorData=b64u(ad), signature=b64u(sig))


class FakeIMAP:
    sent = []

    def __init__(self, *a, **k):
        pass

    def login(self, user, pw):
        pass

    def append(self, box, flags, when, msg):
        FakeIMAP.sent.append(msg)

    def logout(self):
        pass


class Login(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.old_db = books.DB
        books.DB = os.path.join(tempfile.mkdtemp(), "books.db")
        books.init()
        cls.srv = books.ThreadingHTTPServer(("127.0.0.1", 0), books.Handler)
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        books.DB = cls.old_db

    def setUp(self):
        login.FAILS.clear()

    def call(self, path, body=None, cookie="", proxied=True):
        h = {"Host": RP, "X-Forwarded-Proto": "https"}
        if proxied:
            h["X-Forwarded-For"] = "203.0.113.7"
        if cookie:
            h["Cookie"] = f"{login.COOKIE}={cookie}"
        req = urllib.request.Request(self.base + path, headers=h, method="GET" if body is None else "POST",
                                     data=None if body is None else json.dumps(body).encode())

        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *a, **k):
                return None
        try:
            r = urllib.request.build_opener(NoRedirect).open(req)
        except urllib.error.HTTPError as e:
            r = e
        data = r.read()
        set_cookie = r.headers.get("Set-Cookie") or ""
        tok = set_cookie.split(";")[0].partition("=")[2] if set_cookie else ""
        return r.status, r.headers, data, tok

    def test_1_not_set_up_refuses_internet(self):
        books.auth.end_session("", everywhere=True)
        con = books.db()
        con.execute("DELETE FROM settings WHERE key='login_hash'")
        con.commit()
        con.close()
        self.assertEqual(self.call("/api/state")[0], 503)
        self.assertEqual(self.call("/api/state", proxied=False)[0], 200)   # from the droplet itself
        self.assertFalse(json.loads(self.call("/healthz")[2])["login"])

    def test_2_password_session_and_lockout(self):
        os.environ["BOOKS_LOGIN_PASSWORD"] = "first-password-123"
        login.import_env_password()
        del os.environ["BOOKS_LOGIN_PASSWORD"]
        s, h, _, _ = self.call("/tally")
        self.assertEqual((s, h["Location"]), (302, "/login?next=%2Ftally"))
        self.assertEqual(self.call("/api/state")[0], 401)
        self.assertEqual(self.call("/login")[0], 200)
        self.assertEqual(self.call("/api/auth/password", {"password": "wrong"})[0], 403)
        s, h, _, tok = self.call("/api/auth/password", {"password": "first-password-123"})
        self.assertEqual(s, 200)
        self.assertIn("HttpOnly", h["Set-Cookie"])
        self.assertIn("Secure", h["Set-Cookie"])
        self.assertEqual(self.call("/api/state", cookie=tok)[0], 200)
        self.assertEqual(self.call("/api/state", cookie="made-up")[0], 401)
        for _ in range(8):
            self.call("/api/auth/password", {"password": "wrong"})
        self.assertIn("Too many", json.loads(self.call("/api/auth/password",
                                                       {"password": "first-password-123"})[2])["error"])
        login.FAILS.clear()
        self.call("/api/auth/logout", {}, cookie=tok)
        self.assertEqual(self.call("/api/state", cookie=tok)[0], 401)

    def test_3_face_id(self):
        login.set_password("second-password-456")
        tok = self.call("/api/auth/password", {"password": "second-password-456"})[3]
        self.assertEqual(self.call("/api/auth/passkey/register-options", {})[0], 401)   # needs sign-in
        o = json.loads(self.call("/api/auth/passkey/register-options", {}, cookie=tok)[2])
        self.assertEqual(o["rp"]["id"], RP)
        phone = Phone()
        s, _, data, _ = self.call("/api/auth/passkey/register", phone.create(o["challenge"]), cookie=tok)
        self.assertEqual(s, 200, data)
        o = json.loads(self.call("/api/auth/passkey/login-options", {})[2])
        self.assertTrue(o["any"])
        s, _, data, tok2 = self.call("/api/auth/passkey/login", phone.get(o["challenge"]))
        self.assertEqual(s, 200, data)
        self.assertEqual(self.call("/api/state", cookie=tok2)[0], 200)
        # the same challenge can't be used twice, and another key or site is refused
        self.assertEqual(self.call("/api/auth/passkey/login", phone.get(o["challenge"]))[0], 403)
        o = json.loads(self.call("/api/auth/passkey/login-options", {})[2])
        bad = phone.get(o["challenge"], origin="https://evil.example")
        self.assertEqual(self.call("/api/auth/passkey/login", bad)[0], 403)
        o = json.loads(self.call("/api/auth/passkey/login-options", {})[2])
        thief = Phone()
        thief.cred = phone.cred
        self.assertEqual(self.call("/api/auth/passkey/login", thief.get(o["challenge"]))[0], 403)
        o = json.loads(self.call("/api/auth/passkey/login-options", {})[2])
        self.assertEqual(self.call("/api/auth/passkey/login", phone.get(o["challenge"], flags=1))[0], 403)  # no face check
        keys = json.loads(self.call("/api/auth/passkeys", cookie=tok2)[2])["passkeys"]
        self.assertEqual([k["name"] for k in keys], ["iPhone"])
        self.call("/api/auth/passkeys/remove", {"id": keys[0]["id"]}, cookie=tok2)
        self.assertEqual(json.loads(self.call("/api/auth/passkeys", cookie=tok2)[2])["passkeys"], [])

    def test_4_forgot_password(self):
        login.set_password("third-password-789")
        con = books.db()
        con.execute("DELETE FROM settings WHERE key IN ('mail_user','mail_pass','reset_sent')")
        con.commit()
        con.close()
        d = json.loads(self.call("/api/auth/forgot", {})[2])
        self.assertIn("handral-books-web", d["error"])        # no Gmail: the droplet command
        books.save_mail_settings({"user": "owner@example.com", "password": "app-pass"})
        old = login.imaplib.IMAP4_SSL
        login.imaplib.IMAP4_SSL = FakeIMAP
        try:
            d = json.loads(self.call("/api/auth/forgot", {})[2])
        finally:
            login.imaplib.IMAP4_SSL = old
        self.assertEqual(d["sent"], "ow•••@example.com")
        body = FakeIMAP.sent[-1].decode()
        link = next(w for w in body.split() if w.startswith(ORIGIN + "/reset?t="))
        token = link.split("t=")[1]
        self.assertEqual(self.call("/api/auth/reset", {"token": token, "password": "short"})[0], 400)
        s, _, _, tok = self.call("/api/auth/reset", {"token": token, "password": "brand-new-password"})
        self.assertEqual(s, 200)
        self.assertEqual(self.call("/api/state", cookie=tok)[0], 200)
        self.assertEqual(self.call("/api/auth/reset", {"token": token, "password": "another-password"})[0], 403)
        self.assertEqual(self.call("/api/auth/password", {"password": "brand-new-password"})[0], 200)

    def test_cbor(self):
        v = {"a": [1, -2, b"\x00", True, None], 1: {"x": 1000000}}
        enc = cbor_enc({"a": 1}) + b""
        self.assertEqual(login.cbor(enc)[0], {"a": 1})
        self.assertEqual(login.cbor(cbor_enc({1: {"x": 1000000}}))[0], {1: {"x": 1000000}})
        self.assertTrue(v)


if __name__ == "__main__":
    unittest.main()
