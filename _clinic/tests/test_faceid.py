"""Face ID sign-in and one-time set-up links on a real server, with a pretend phone that signs like a real one."""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from cryptography.hazmat.primitives import hashes  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import ec  # noqa: E402
from faceid import b64u  # noqa: E402

SERVER = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "server.py")
PORT, SITE = 3271, "https://handraldentistry.com"


def cb(v):
    """Just enough CBOR writing for a pretend phone."""
    def head(m, n):
        return bytes([m << 5 | n]) if n < 24 else bytes([m << 5 | 24, n]) if n < 256 else bytes([m << 5 | 25]) + n.to_bytes(2, "big")
    if isinstance(v, int):
        return head(0, v) if v >= 0 else head(1, -1 - v)
    if isinstance(v, bytes):
        return head(2, len(v)) + v
    if isinstance(v, str):
        return head(3, len(v)) + v.encode()
    return head(5, len(v)) + b"".join(cb(k) + cb(x) for k, x in v.items())


class Phone:
    def __init__(self):
        self.key, self.id, self.count = ec.generate_private_key(ec.SECP256R1()), os.urandom(16), 0

    def data(self, flags):
        self.count += 1
        return hashlib.sha256(b"handraldentistry.com").digest() + bytes([flags]) + self.count.to_bytes(4, "big")

    def client(self, kind, options, origin):
        return json.dumps({"type": "webauthn." + kind, "challenge": options["challenge"], "origin": origin}).encode()

    def create(self, options, origin=SITE):
        n = self.key.public_key().public_numbers()
        cose = {1: 2, 3: -7, -1: 1, -2: n.x.to_bytes(32, "big"), -3: n.y.to_bytes(32, "big")}
        ad = self.data(0x45) + bytes(16) + len(self.id).to_bytes(2, "big") + self.id + cb(cose)
        return {"name": "iPhone", "clientDataJSON": b64u(self.client("create", options, origin)),
                "attestationObject": b64u(cb({"fmt": "none", "attStmt": {}, "authData": ad}))}

    def get(self, options, origin=SITE, flags=5):
        ad, raw = self.data(flags), self.client("get", options, origin)
        return {"id": b64u(self.id), "clientDataJSON": b64u(raw), "authenticatorData": b64u(ad),
                "signature": b64u(self.key.sign(ad + hashlib.sha256(raw).digest(), ec.ECDSA(hashes.SHA256())))}


class FaceId(unittest.TestCase):
    def setUp(self):
        self.env = dict(os.environ, CLINIC_DB=os.path.join(tempfile.mkdtemp(), "clinic.db"), CLINIC_PORT=str(PORT), CLINIC_ADMIN_PASSWORD="doctor-pw")
        self.env.pop("CLINIC_ORIGINS", None)
        self.proc = subprocess.Popen([sys.executable, SERVER], env=self.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(lambda: (self.proc.terminate(), self.proc.wait()))
        for _ in range(100):
            try:
                urllib.request.urlopen("http://127.0.0.1:%d/healthz" % PORT, timeout=2).read()
                break
            except OSError:
                time.sleep(0.05)
        self.doc = self.call("/api/login", {"username": "doctor", "password": "doctor-pw"})[1]["token"]
        self.ip = 0

    def call(self, path, body=None, tok=None, origin=SITE, ip="1.1.1.1"):
        h = {"Content-Type": "application/json", "Origin": origin, "X-Forwarded-For": ip}
        if tok:
            h["Authorization"] = "Bearer " + tok
        r = urllib.request.Request("http://127.0.0.1:%d%s" % (PORT, path), json.dumps(body).encode() if body is not None else None, h)
        try:
            with urllib.request.urlopen(r, timeout=5) as x:
                return x.status, json.loads(x.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def options(self, tok=None, link=None):
        return self.call("/api/face/register-options", {"link": link}, tok)[1]["options"]

    def turn_on(self, phone):
        self.assertEqual(self.call("/api/face/register", phone.create(self.options(self.doc)), self.doc)[0], 200)

    def sign_in(self, phone, **kw):
        return self.call("/api/face/login", phone.get(self.call("/api/face/login-options", {})[1]["options"], **kw))

    def test_sign_in(self):
        phone = Phone()
        self.assertEqual(self.sign_in(phone)[0], 400)  # unknown phone
        self.turn_on(phone)
        st, r = self.sign_in(phone)
        self.assertEqual((st, r["user"]["username"]), (200, "doctor"))
        self.assertEqual(self.call("/api/me", tok=r["token"])[0], 200)

    def test_refusals(self):
        phone, other = Phone(), Phone()
        self.assertEqual(self.call("/api/face/register-options", {})[0], 401)  # not signed in, no link
        self.assertEqual(self.call("/api/face/login-options", {}, origin="https://evil.example")[0], 400)
        self.turn_on(phone)
        self.assertEqual(self.sign_in(phone, origin="https://evil.example")[0], 400)
        self.assertEqual(self.sign_in(phone, flags=1)[0], 400)  # face not checked
        other.id, other.count = phone.id, 50
        self.assertEqual(self.sign_in(other)[0], 400)  # another phone's key
        o = self.call("/api/face/login-options", {})[1]["options"]
        a = phone.get(o)
        self.assertEqual(self.call("/api/face/login", a)[0], 200)
        self.assertEqual(self.call("/api/face/login", a)[0], 400)  # the same answer twice
        self.assertEqual(self.call("/api/face/login", {"id": 5, "clientDataJSON": "!", "signature": None})[0], 400)
        phone.count = 0
        self.assertEqual(self.sign_in(phone)[0], 400)  # copied key
        self.assertEqual(self.call("/api/face/register", Phone().create({"challenge": "made-up"}), self.doc)[0], 400)

    def test_link_for_staff(self):
        users = self.call("/api/users", {"name": "Asha", "username": "asha", "password": "", "role": "staff"}, self.doc)[1]["users"]
        uid = next(u["id"] for u in users if u["username"] == "asha")
        self.assertEqual(self.call("/api/login", {"username": "asha", "password": ""})[0], 401)
        old = self.call("/api/face/link", {"id": uid}, self.doc)[1]["key"]
        key = self.call("/api/face/link", {"id": uid}, self.doc)[1]["key"]
        self.assertEqual(self.call("/api/face/register-options", {"link": old})[0], 400)  # replaced by the newer one
        phone = Phone()
        st, r = self.call("/api/face/register", dict(phone.create(self.options(link=key)), link=key))
        self.assertEqual((st, r["user"]["username"]), (200, "asha"))
        self.assertEqual(self.call("/api/face/register-options", {"link": key})[0], 400)  # works once
        self.assertEqual(self.call("/api/face/link", {"id": 1}, r["token"])[0], 403)  # staff can't make links
        self.assertEqual(self.sign_in(phone)[1]["user"]["username"], "asha")
        self.call("/api/users", {"id": uid, "name": "Asha", "role": "staff", "active": False}, self.doc)
        self.assertEqual(self.sign_in(phone)[0], 400)  # left the clinic
        self.assertEqual(self.call("/api/me", tok=r["token"])[0], 401)

    def test_remove_a_lost_phone(self):
        lost = Phone()
        self.turn_on(lost)
        t = self.sign_in(lost)[1]["token"]
        d = self.call("/api/face", tok=self.doc)[1]["devices"]
        self.assertEqual([x["name"] for x in d], ["iPhone"])
        self.assertEqual(self.call("/api/face/remove", {"id": d[0]["id"]}, self.doc)[1]["devices"], [])
        self.assertEqual((self.call("/api/me", tok=t)[0], self.sign_in(lost)[0], self.call("/api/me", tok=self.doc)[0]), (401, 400, 200))

    def test_link_from_the_server_and_guessing(self):
        out = subprocess.run([sys.executable, SERVER, "face-link", "doctor"], env=self.env, capture_output=True, text=True).stdout
        key = out.split("#face=")[1].split()[0]
        self.assertEqual(self.call("/api/face/register-options", {"link": key})[1]["name"], "Dr. RAVICHANDRA K HANDRAL")
        codes = [self.call("/api/face/register-options", {"link": "aaaa-bbbb-cc%02d" % i}, ip="9.9.9.9")[0] for i in range(11)]
        self.assertEqual((codes[0], codes[-1]), (400, 429))


if __name__ == "__main__":
    unittest.main()
