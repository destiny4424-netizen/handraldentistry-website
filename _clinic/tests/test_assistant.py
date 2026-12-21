"""Tests for the patient assistant, run against the real clinic server with a pretend Claude and Meta.

    cd _clinic && python3 -m unittest discover tests
"""
import hashlib
import hmac
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))

import fakes  # noqa: E402

FAKE_PORT = 3139
TMP = tempfile.mkdtemp()
os.environ.update({"CLINIC_DB": os.path.join(TMP, "clinic.db"), "CLINIC_ADMIN_PASSWORD": "doctor-pw",
                   "CLINIC_ANTHROPIC_URL": "http://127.0.0.1:%d" % FAKE_PORT,
                   "CLINIC_GRAPH_URL": "http://127.0.0.1:%d" % FAKE_PORT,
                   "CLINIC_ASSISTANT_WAIT": "0", "CLINIC_ASSISTANT_TICK": "3600"})

import server  # noqa: E402
import assistant  # noqa: E402
from http.server import ThreadingHTTPServer  # noqa: E402

IST = assistant.IST
SECRET = "app-secret"


def day(n):
    return (datetime.now(IST).date() + timedelta(days=n)).isoformat()


class AssistantTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fakes.serve(FAKE_PORT)
        server.init_db()
        assistant.setup(server.db, server._lock, server.meta_get, server.meta_set)
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.base = "http://127.0.0.1:%d" % cls.srv.server_address[1]
        cls.tok = cls.call("/api/login", {"username": "doctor", "password": "doctor-pw"})["token"]
        cls.call("/api/ai-key", {"key": "sk-ant-good"}, cls.tok)
        cls.call("/api/assistant/keys", {"wa_token": "wa-good", "wa_phone_id": "555", "ig_token": "ig-good",
                                         "meta_app_secret": SECRET}, cls.tok)
        cls.save("settings", "assistant", {"on": True, "days": [1, 2, 3, 4, 5, 6, 7], "open": "09:00", "close": "19:00",
                                           "remindAt": "00:00", "prices": [{"name": "Root canal (RCT)", "from": 6500},
                                                                           {"name": "Teeth whitening", "from": 4000}]})

    @classmethod
    def call(cls, path, body=None, tok=None, raw=None, headers=None):
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        h = {"Content-Type": "application/json"}
        if tok:
            h["Authorization"] = "Bearer " + tok
        h.update(headers or {})
        req = urllib.request.Request(cls.base + path, data=data, headers=h)
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                b = r.read()
                return json.loads(b) if r.headers.get("Content-Type", "").startswith("application/json") else b.decode()
        except urllib.error.HTTPError as e:
            return {"status": e.code, **json.loads(e.read() or b"{}")}

    @classmethod
    def save(cls, col, did, data, deleted=False):
        return cls.call("/api/save", {"changes": [{"col": col, "id": did, "data": data, "deleted": deleted}]}, cls.tok)

    def setUp(self):
        fakes.SENT.clear()
        con = server.db()
        con.execute("UPDATE docs SET deleted=1, data=NULL WHERE col IN ('appointments','chats','waitlist','patients')")
        con.commit()
        con.close()

    def docs(self, col):
        con = server.db()
        try:
            return assistant.docs(con, col)
        finally:
            con.close()

    def whatsapp(self, frm, text, mid=None, name="Aman"):
        body = {"object": "whatsapp_business_account", "entry": [{"changes": [{"value": {
            "contacts": [{"wa_id": frm, "profile": {"name": name}}],
            "messages": [{"from": frm, "id": mid or "wamid.in.%f" % time.time(), "type": "text", "text": {"body": text}}]}}]}]}
        raw = json.dumps(body).encode()
        sig = "sha256=" + hmac.new(SECRET.encode(), raw, hashlib.sha256).hexdigest()
        return self.call("/api/meta/webhook", raw=raw, headers={"X-Hub-Signature-256": sig})

    def wait_sent(self, n=1, timeout=10):
        end = time.time() + timeout
        while time.time() < end and len(fakes.SENT) < n:
            time.sleep(0.05)
        self.assertGreaterEqual(len(fakes.SENT), n, "nothing was sent to the patient")
        return fakes.SENT[n - 1]["body"]

    # ── tests ──
    def test_free_slots(self):
        con = server.db()
        cfg = assistant.config(con)
        d = day(2)
        all_ = assistant.free_slots(con, cfg, "bagalkot", d, appts=[], waitlist=[])
        self.assertEqual(all_[0], "09:00")
        self.assertEqual(all_[-1], "18:30")
        busy = [{"date": d, "clinic": "bagalkot", "time": "10:15", "status": "booked"},
                {"date": d, "clinic": "bagalkot", "time": "12:00", "status": "cancelled"}]
        s = assistant.free_slots(con, cfg, "bagalkot", d, appts=busy, waitlist=[])
        self.assertNotIn("10:00", s)
        self.assertNotIn("10:30", s)
        self.assertIn("12:00", s)
        cfg2 = dict(cfg, breakFrom="13:00", breakTo="14:00", days=[1])
        monday = next(day(i) for i in range(1, 8) if datetime.strptime(day(i), "%Y-%m-%d").isoweekday() == 1)
        s = assistant.free_slots(con, cfg2, "bagalkot", monday, appts=[], waitlist=[])
        self.assertNotIn("13:00", s)
        self.assertNotIn("13:30", s)
        self.assertIn("14:00", s)
        tuesday = next(day(i) for i in range(1, 8) if datetime.strptime(day(i), "%Y-%m-%d").isoweekday() == 2)
        self.assertEqual(assistant.free_slots(con, cfg2, "bagalkot", tuesday, appts=[], waitlist=[]), [])
        self.assertEqual(assistant.free_slots(con, cfg, "bagalkot", day(-1), appts=[], waitlist=[]), [])
        self.assertEqual(assistant.free_slots(con, cfg, "bagalkot", day(40), appts=[], waitlist=[]), [])
        con.close()

    def test_webhook_verify_and_signature(self):
        got = self.call("/api/assistant", tok=self.tok)
        self.assertTrue(all(got["keys"].values()))
        vt = got["verifyToken"]
        ok = self.call("/api/meta/webhook?hub.mode=subscribe&hub.verify_token=%s&hub.challenge=12345" % vt)
        self.assertEqual(ok, "12345")
        bad = self.call("/api/meta/webhook?hub.mode=subscribe&hub.verify_token=nope&hub.challenge=1")
        self.assertEqual(bad["status"], 403)
        r = self.call("/api/meta/webhook", raw=b'{"entry":[]}', headers={"X-Hub-Signature-256": "sha256=00"})
        self.assertEqual(r["status"], 401)

    def test_price_question_on_whatsapp(self):
        self.whatsapp("919876543210", "What is the price of root canal?")
        sent = self.wait_sent()
        self.assertEqual(sent["to"], "919876543210")
        self.assertIn("6,500", sent["text"]["body"])
        chat = self.docs("chats")[0]
        self.assertEqual(chat["phone"], "9876543210")
        self.assertEqual([m["from"] for m in chat["messages"]], ["patient", "assistant"])

    def test_book_then_cancel_fills_from_waiting_list(self):
        d = day(1)
        # Neha is waiting for that day
        self.save("waitlist", "w1", {"name": "Neha", "phone": "9000000001", "channel": "whatsapp", "user": "919000000001",
                                     "clinic": "bagalkot", "from": d, "to": d, "status": "waiting", "added": "2026-01-01T10:00"})
        # Neha wrote recently, so a plain WhatsApp message is allowed
        self.save("chats", "wa-919000000001", {"channel": "whatsapp", "user": "919000000001", "phone": "9000000001",
                                               "name": "Neha", "messages": [], "lastPatientAt": time.time() - 60})
        self.whatsapp("919876543210", "book bagalkot %s 12:30 Aman 9876543210 Root canal" % d)
        self.assertIn("Booked", self.wait_sent()["text"]["body"])
        appts = self.docs("appointments")
        self.assertEqual(len(appts), 1)
        a = appts[0]
        self.assertEqual((a["date"], a["time"], a["clinic"], a["status"], a["source"]), (d, "12:30", "bagalkot", "booked", "whatsapp"))
        # the same time is no longer free
        con = server.db()
        self.assertNotIn("12:30", assistant.free_slots(con, assistant.config(con), "bagalkot", d))
        con.close()
        # Aman cancels; the slot is offered to Neha
        self.whatsapp("919876543210", "cancel please")
        self.wait_sent(3)   # the reply to Aman and the offer to Neha, in either order
        by_to = {s["body"]["to"]: s["body"] for s in fakes.SENT[1:3]}
        self.assertIn("Cancelled", by_to["919876543210"]["text"]["body"])
        offer = by_to["919000000001"]
        self.assertIn("12:30 PM", offer["text"]["body"])
        w = next(x for x in self.docs("waitlist") if x["id"] == "w1")
        self.assertEqual(w["status"], "offered")
        # the offered slot is held for Neha
        con = server.db()
        self.assertNotIn("12:30", assistant.free_slots(con, assistant.config(con), "bagalkot", d))
        con.close()
        # Neha says yes and gets it
        self.whatsapp("919000000001", "Yes")
        self.assertIn("Booked", self.wait_sent(4)["text"]["body"])
        mine = [x for x in self.docs("appointments") if x["phone"] == "9000000001"]
        self.assertEqual([(x["date"], x["time"], x["status"]) for x in mine], [(d, "12:30", "booked")])
        self.assertEqual(next(x for x in self.docs("waitlist") if x["id"] == "w1")["status"], "booked")

    def test_staff_cancel_in_app_offers_slot(self):
        d = day(2)
        self.save("chats", "wa-919000000002", {"channel": "whatsapp", "user": "919000000002", "phone": "9000000002",
                                               "messages": [], "lastPatientAt": time.time() - 60})
        self.save("waitlist", "w2", {"name": "Arjun", "phone": "9000000002", "channel": "whatsapp", "clinic": "vidyagiri",
                                     "from": d, "to": d, "status": "waiting", "added": "2026-01-01"})
        a = {"name": "Rehan", "phone": "9111111111", "date": d, "time": "11:00", "clinic": "vidyagiri", "status": "booked"}
        self.save("appointments", "a9", dict(a))
        self.assertEqual(fakes.SENT, [])
        self.save("appointments", "a9", dict(a, status="cancelled"))
        self.assertIn("11:00 AM", self.wait_sent()["text"]["body"])

    def test_offer_needs_template_outside_24h(self):
        d = day(2)
        self.save("waitlist", "w3", {"name": "Pooja", "phone": "9000000003", "channel": "whatsapp", "clinic": "navanagar",
                                     "from": d, "to": d, "status": "waiting", "added": "2026-01-01"})
        assistant.slot_freed({"date": d, "time": "15:00", "clinic": "navanagar"})
        self.assertEqual(fakes.SENT, [])      # no template set and Pooja has not written: nothing sent
        self.assertEqual(self.docs("waitlist")[0]["status"], "waiting")
        con = server.db()
        s = assistant.config(con)
        con.close()
        s["offerTemplate"] = "slot_available"
        self.save("settings", "assistant", s)
        assistant.slot_freed({"date": d, "time": "15:30", "clinic": "navanagar"})
        sent = self.wait_sent()
        self.assertEqual(sent["type"], "template")
        self.assertEqual(sent["template"]["name"], "slot_available")
        self.assertEqual(sent["template"]["components"][0]["parameters"][0]["text"], "Pooja")
        s["offerTemplate"] = ""
        self.save("settings", "assistant", s)

    def test_reminders(self):
        d = day(1)
        self.save("appointments", "r1", {"name": "Priya", "phone": "9222222222", "date": d, "time": "11:30",
                                         "clinic": "bagalkot", "status": "booked", "treatment": "Cleaning"})
        self.save("appointments", "r2", {"name": "Karan", "phone": "9333333333", "date": d, "time": "14:00",
                                         "clinic": "bagalkot", "status": "booked"})
        self.save("chats", "wa-919222222222", {"channel": "whatsapp", "user": "919222222222", "phone": "9222222222",
                                               "messages": [], "lastPatientAt": time.time() - 3600})
        con = server.db()
        n = assistant.send_reminders(con, assistant.config(con))
        con.close()
        self.assertEqual(n, 1)   # only Priya is inside the 24-hour window and no template is set
        self.assertIn("11:30 AM", fakes.SENT[0]["body"]["text"]["body"])
        r = {x["id"]: x for x in self.docs("appointments")}
        self.assertTrue(r["r1"]["reminderSent"])
        self.assertFalse(r["r2"].get("reminderSent"))
        self.assertTrue(r["r2"]["reminderTried"])
        # Priya replies YES: confirmed
        self.whatsapp("919222222222", "YES")
        self.assertIn("Confirmed", self.wait_sent(2)["text"]["body"])
        self.assertEqual({x["id"]: x for x in self.docs("appointments")}["r1"]["status"], "confirmed")

    def test_waiting_list_and_handover(self):
        d1, d2 = day(1), day(3)
        self.whatsapp("919444444444", "wait navanagar %s %s Sneha 9444444444" % (d1, d2))
        self.wait_sent()
        w = self.docs("waitlist")
        self.assertEqual([(x["name"], x["clinic"], x["from"], x["to"], x["status"]) for x in w],
                         [("Sneha", "navanagar", d1, d2, "waiting")])
        self.whatsapp("919444444444", "urgent, my face is swollen")
        self.wait_sent(2)
        chat = self.docs("chats")[0]
        self.assertTrue(chat["needsStaff"])

    def test_paused_and_staff_reply(self):
        self.save("chats", "wa-919555555555", {"channel": "whatsapp", "user": "919555555555", "phone": "9555555555",
                                               "messages": [], "paused": True})
        self.whatsapp("919555555555", "hello")
        time.sleep(0.5)
        self.assertEqual(fakes.SENT, [])
        chat = self.docs("chats")[0]
        self.assertEqual(chat["messages"][-1]["text"], "hello")
        r = self.call("/api/assistant/reply", {"chat": "wa-919555555555", "text": "Hello, this is the clinic."}, self.tok)
        self.assertEqual(r, {"ok": True})
        self.assertEqual(fakes.SENT[0]["body"]["text"]["body"], "Hello, this is the clinic.")
        self.assertEqual(self.docs("chats")[0]["messages"][-1]["from"], "staff")

    def test_stale_chat_from_app_keeps_messages(self):
        self.whatsapp("919888888888", "price?")
        self.wait_sent()
        chat = self.docs("chats")[0]
        self.save("chats", chat["id"], {"channel": "whatsapp", "messages": [], "paused": True, "needsStaff": False})
        chat = self.docs("chats")[0]
        self.assertTrue(chat["paused"])
        self.assertEqual(len(chat["messages"]), 2)

    def test_duplicate_webhook_answered_once(self):
        self.whatsapp("919666666666", "price?", mid="wamid.same")
        self.whatsapp("919666666666", "price?", mid="wamid.same")
        self.wait_sent()
        time.sleep(0.5)
        self.assertEqual(len(fakes.SENT), 1)

    def test_instagram(self):
        body = {"object": "instagram", "entry": [{"messaging": [
            {"sender": {"id": "1784"}, "recipient": {"id": "99"}, "message": {"mid": "m1", "text": "whitening price"}}]}]}
        raw = json.dumps(body).encode()
        sig = "sha256=" + hmac.new(SECRET.encode(), raw, hashlib.sha256).hexdigest()
        self.call("/api/meta/webhook", raw=raw, headers={"X-Hub-Signature-256": sig})
        self.wait_sent()
        sent = fakes.SENT[0]
        self.assertTrue(sent["path"].endswith("/me/messages"))
        self.assertEqual(sent["body"]["recipient"]["id"], "1784")
        self.assertIn("4,000", sent["body"]["message"]["text"])

    def test_practice_books_nothing(self):
        d = day(1)
        r = self.call("/api/assistant/try", {"messages": [{"from": "patient", "text": "book bagalkot %s 10:00 Test 9999999999 Cleaning" % d}]}, self.tok)
        self.assertIn("practice only", r["reply"])
        self.assertEqual(self.docs("appointments"), [])
        self.assertEqual(fakes.SENT, [])

    def test_off_means_silent(self):
        con = server.db()
        s = assistant.config(con)
        con.close()
        self.save("settings", "assistant", dict(s, on=False))
        try:
            self.whatsapp("919777777777", "price?")
            time.sleep(0.5)
            self.assertEqual(fakes.SENT, [])
            self.assertEqual(len(self.docs("chats")), 1)   # still saved for the staff
        finally:
            self.save("settings", "assistant", s)

    def test_keys_never_returned_and_admin_only(self):
        r = self.call("/api/assistant", tok=self.tok)
        self.assertNotIn("wa-good", json.dumps(r))
        self.call("/api/users", {"name": "Reception", "username": "reception", "password": "front-desk", "role": "staff"}, self.tok)
        st = self.call("/api/login", {"username": "reception", "password": "front-desk"})["token"]
        self.assertEqual(self.call("/api/assistant/keys", {"wa_token": "x"}, st)["status"], 403)
        self.assertNotIn("verifyToken", self.call("/api/assistant", tok=st))
        self.assertEqual(self.save_as(st, "settings", "assistant", {"on": False})["status"], 403)

    def save_as(self, tok, col, did, data):
        return self.call("/api/save", {"changes": [{"col": col, "id": did, "data": data}]}, tok)


if __name__ == "__main__":
    unittest.main()
