"""Pretend Claude Messages API and pretend Meta Graph API for the tests.

    python3 tests/fakes.py 3039
then run the server with CLINIC_ANTHROPIC_URL=http://127.0.0.1:3039 CLINIC_GRAPH_URL=http://127.0.0.1:3039
Only the Claude key "sk-ant-good" is accepted. Messages "sent" to patients are kept in SENT (and at /sent).

The pretend Claude reads the patient's last message and acts on a few words:
  "price"                                  -> answers with the price list it was given
  "book <clinic> <date> <time> <name> <phone> <treatment>" -> calls book_appointment
  "cancel"                                 -> cancels the first upcoming appointment it was shown
  "yes"                                    -> accepts an offered slot, or confirms the first appointment
  "wait <clinic> <from> <to> <name> <phone>"   -> joins the waiting list
  "urgent"                                 -> hands over to staff
After a tool call it replies "Done: <tool result>".
"""
import json
import re
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SENT = []
CALLS = []


def last_text(req):
    for m in reversed(req["messages"]):
        if m["role"] == "user":
            for b in m["content"]:
                if b.get("type") == "text":
                    return b["text"]
                if b.get("type") == "tool_result":
                    return None
    return ""


def tool_use(name, inp):
    return {"id": "msg_x", "type": "message", "role": "assistant", "stop_reason": "tool_use",
            "content": [{"type": "text", "text": ""}, {"type": "tool_use", "id": "tu_%d" % len(CALLS), "name": name, "input": inp}]}


def text(t):
    return {"id": "msg_x", "type": "message", "role": "assistant", "stop_reason": "end_turn", "content": [{"type": "text", "text": t}]}


def claude(req):
    CALLS.append(req)
    last = req["messages"][-1]
    if last["role"] == "user" and last["content"] and last["content"][0].get("type") == "tool_result":
        return text("Done: " + last["content"][0]["content"])
    system = "\n".join(b["text"] for b in req["system"])
    t = (last_text(req) or "").strip()
    w = t.split()
    low = t.lower()
    if "price" in low:
        prices = re.findall(r"^- (.+)$", system, re.M)
        return text("Our prices: " + "; ".join(prices))
    if low.startswith("book") and len(w) >= 7:
        return tool_use("book_appointment", {"clinic": w[1], "date": w[2], "time": w[3], "name": w[4], "phone": w[5],
                                             "treatment": " ".join(w[6:])})
    ids = re.findall(r"\[([A-Za-z0-9_-]+)\] ", system)
    if low.startswith("cancel") and ids:
        return tool_use("cancel_appointment", {"appointment_id": ids[0]})
    if low.startswith("yes"):
        if "A waiting-list slot was offered to them:" in system:
            return tool_use("accept_offered_slot", {})
        if ids:
            return tool_use("confirm_appointment", {"appointment_id": ids[0]})
    if low.startswith("wait") and len(w) >= 6:
        return tool_use("join_waiting_list", {"clinic": w[1], "from_date": w[2], "to_date": w[3], "name": w[4],
                                              "phone": w[5], "treatment": "Check-up", "times": ""})
    if "urgent" in low:
        return tool_use("hand_to_staff", {"reason": "pain"})
    return text("Hello! How can we help you?")


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def reply(self, code, obj):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        if self.path == "/sent":
            return self.reply(200, SENT)
        self.reply(404, {})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        if self.path == "/v1/messages":
            if self.headers.get("x-api-key") != "sk-ant-good":
                return self.reply(401, {"error": {"message": "invalid x-api-key"}})
            return self.reply(200, claude(body))
        if self.path.endswith("/messages"):
            if self.headers.get("Authorization") not in ("Bearer wa-good", "Bearer ig-good"):
                return self.reply(401, {"error": {"message": "Invalid OAuth access token"}})
            SENT.append({"path": self.path, "body": body})
            return self.reply(200, {"messages": [{"id": "wamid.%d" % len(SENT)}]})
        self.reply(404, {})


def serve(port):
    srv = ThreadingHTTPServer(("127.0.0.1", port), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


if __name__ == "__main__":
    serve(int(sys.argv[1]) if len(sys.argv) > 1 else 3039)
    print("fakes on", sys.argv[1:] or 3039, flush=True)
    threading.Event().wait()
