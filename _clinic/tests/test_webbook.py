"""Automatic reply on the website: free times, booking, limits; and the notification on the doctor's phone."""
import json
import os
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from datetime import timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import assistant as A  # noqa: E402
import push  # noqa: E402
import server  # noqa: E402
import webbook as W  # noqa: E402


class Base(unittest.TestCase):
    def setUp(self):
        self.path = os.path.join(tempfile.mkdtemp(), "c.db")
        self.old, server.DB_PATH = server.DB_PATH, self.path
        server.init_db()
        A.setup(server.db, server._lock, server.meta_get, server.meta_set)
        self.con = server.db()
        self.set(days=[1, 2, 3, 4, 5, 6, 7], webFrom="")
        self.day = (A.now_ist().date() + timedelta(days=2)).isoformat()

    def tearDown(self):
        self.con.close()
        server.DB_PATH = self.old

    def set(self, **k):
        A.put(self.con, "settings", dict(A.doc(self.con, "settings", "assistant") or {}, id="assistant", **k))

    def ask(self, name="Asha One", phone="9000000001", clinic="bagalkot"):
        r = A.put(self.con, "requests", {"name": name, "phone": phone, "clinic": clinic, "treatment": "Tooth pain", "message": "", "status": "new"})
        return r, W.offer(self.con, r)


class Booking(Base):
    def test_free_time_is_booked_once(self):
        A.put(self.con, "appointments", {"name": "X", "date": self.day, "time": "10:00", "clinic": "bagalkot", "status": "booked"})
        r, o = self.ask()
        times = [t["t"] for d in o["days"] if d["date"] == self.day for t in d["times"]]
        self.assertIn("10:30", times)
        self.assertNotIn("10:00", times)
        a, _ = W.confirm(self.con, o["key"], self.day, "10:30")
        self.assertEqual((a["name"], a["phone"], a["clinic"], a["status"], a["webNew"]), ("Asha One", "9000000001", "bagalkot", "booked", True))
        self.assertEqual(A.doc(self.con, "requests", r["id"])["status"], "booked")
        with self.assertRaises(W.Refused):
            W.confirm(self.con, o["key"], self.day, "11:00")

    def test_two_patients_same_moment(self):
        keys = [self.ask("P%d Q" % i, "900000010%d" % i)[1]["key"] for i in range(5)]
        got = []

        def go(k):
            con = server.db()
            got.append(W.confirm(con, k, self.day, "12:00")[0])
            con.close()
        ts = [threading.Thread(target=go, args=(k,)) for k in keys]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual((len(got), sum(1 for g in got if g)), (5, 1))

    def test_refusals(self):
        _, o = self.ask()
        for d, t in ((self.day, "03:00"), ("2020-01-01", "10:00"), ("x", "y")):
            a, days = W.confirm(self.con, o["key"], d, t)
            self.assertIsNone(a)
            self.assertTrue(days)
        with self.assertRaises(W.Refused):
            W.confirm(self.con, "made-up", self.day, "10:00")
        self.con.execute("UPDATE web_keys SET created=created-3600")
        self.con.commit()
        with self.assertRaises(W.Refused):
            W.confirm(self.con, o["key"], self.day, "10:00")

    def test_limits_and_switch(self):
        for t in ("10:00", "11:00"):
            self.assertTrue(W.confirm(self.con, self.ask()[1]["key"], self.day, t)[0])
        self.assertEqual(self.ask()[1], {})                       # third for one number: staff call
        self.assertTrue(self.ask(phone="9000000002")[1])
        self.set(webBook=False)
        self.assertEqual(self.ask(phone="9000000003")[1], {})

    def test_start_day(self):
        _, o = self.ask()
        self.set(webFrom=self.day)
        self.assertEqual(self.ask(phone="9000000004")[1], {})
        with self.assertRaises(W.Refused):
            W.confirm(self.con, o["key"], self.day, "10:00")
        self.set(webFrom=A.now_ist().date().isoformat())
        self.assertTrue(self.ask(phone="9000000005")[1])

    def test_family_phone(self):
        for i, n in (("p1", "Ravi Rao"), ("p2", "Meena Rao")):
            A.put(self.con, "patients", {"id": i, "name": n, "phone": "9000000009"})
        self.assertEqual([W._patient(self.con, n, "9000000009") for n in ("Meena", "Kiran")], ["p2", ""])

    def test_no_time_picked_tells_once(self):
        self.ask()
        self.assertEqual(W.left_waiting(self.con), [])
        self.con.execute("UPDATE web_keys SET created=created-700")
        self.assertEqual([t for t, _ in W.left_waiting(self.con)], ["Please call: Asha One"])
        self.assertEqual(W.left_waiting(self.con), [])


class Push(Base):
    def test_rfc8291_example(self):
        from cryptography.hazmat.primitives.asymmetric import ec
        k = ec.derive_private_key(int.from_bytes(push.unb64u("yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw"), "big"), ec.SECP256R1())
        out = push.encrypt("When I grow up, I want to be a watermelon",
                           "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4",
                           "BTBZMqHH6r4Tts7J_aSIgg", k, push.unb64u("DGv6ra1nlYgDCS1FRnbzlw"))
        self.assertEqual(push.b64u(out), "DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A_"
                         "yl95bQpu6cVPTpK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN")

    def test_signature(self):
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
        key = push.server_key(self.con, server.meta_get, server.meta_set)
        self.assertEqual(push.public_key(key), push.public_key(push.server_key(self.con, server.meta_get, server.meta_set)))
        h, p, s = push.vapid(key, "https://web.push.apple.com/abc").split("t=")[1].split(",")[0].split(".")
        s = push.unb64u(s)
        key.public_key().verify(encode_dss_signature(int.from_bytes(s[:32], "big"), int.from_bytes(s[32:], "big")), (h + "." + p).encode(), ec.ECDSA(hashes.SHA256()))
        c = json.loads(push.unb64u(p))
        self.assertEqual(c["aud"], "https://web.push.apple.com")
        self.assertLess(c["exp"], time.time() + 86400)

    def test_only_real_push_services(self):
        p, a = push.b64u(b"\x04" + b"1" * 64), push.b64u(b"1" * 16)
        self.assertTrue(push.ok_sub("https://web.push.apple.com/x", p, a))
        for e in ("https://127.0.0.1/x", "http://web.push.apple.com/x", "https://web.push.apple.com.evil.com/x", "https://web.push.apple.com:22/x", ""):
            self.assertFalse(push.ok_sub(e, p, a), e)


if __name__ == "__main__":
    unittest.main()
