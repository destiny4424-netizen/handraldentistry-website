"""A pretend NVIDIA chat API for the tests: answers like Nemotron, with a <think> block and a code fence."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SEEN = []


SERVED = {"nvidia/test-model", "nvidia/nemotron-3-nano-30b-a3b", "nvidia/thinker", "nvidia/strict",
          "nvidia/chatty", "nvidia/prose"}       # what the pretend key may use
RETIRED = {"nvidia/nemotron-3-super-120b-a12b"}                       # answers 410 Gone, as NVIDIA does since Oct 2026
LISTED = ["nvidia/nemotron-3-super-120b-a12b", "nvidia/nemotron-3-nano-30b-a3b", "nvidia/nv-embedqa-e5-v5",
          "nvidia/nemotron-3.5-super-vl-120b-a12b", "meta/llama-3.1-8b-instruct"]


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def reply(self, code, obj):
        data = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path.endswith("/models"):
            return self.reply(200, {"data": [{"id": m} for m in LISTED]})
        self.reply(404, {})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        SEEN.append({"auth": self.headers.get("Authorization"), "path": self.path, "body": body})
        if self.headers.get("Authorization") != "Bearer good-key":
            self.send_response(401); self.end_headers(); return
        if body["model"] in RETIRED:
            return self.reply(410, {"title": "Gone", "status": 410,
                                    "detail": f"model '{body['model']}' has reached its end of life"})
        if body["model"] not in SERVED:
            return self.reply(404, {"detail": "Function not found for account"})
        m, msgs = body["model"], body["messages"]
        no_think = body.get("chat_template_kwargs") == {"enable_thinking": False}
        follow_up = any(x["role"] == "assistant" for x in msgs)
        if m == "nvidia/strict" and "chat_template_kwargs" in body:
            return self.reply(400, {"detail": "Unexpected field chat_template_kwargs"})
        if m == "nvidia/thinker" and not no_think:       # thinks until it runs out of room
            return self.reply(200, {"choices": [{"message": {"content": "<think>Let me look {at} " + "x " * 500},
                                                 "finish_reason": "length"}]})
        if m == "nvidia/prose" or (m == "nvidia/chatty" and not follow_up):
            return self.reply(200, {"choices": [{"message": {"content": "These setups look reasonable overall."},
                                                 "finish_reason": "stop"}]})
        user = next(x["content"] for x in msgs if x["role"] == "user")
        picks = json.loads(user.split("\n", 1)[1].split("\n")[0])
        out = {"market": "Longs lead.", "picks": [
            {"sym": p["sym"], "verdict": ["TAKE", "WATCH", "skip"][i % 3], "confidence": 4 - i % 3,
             "why": f"Reason for {p['sym']}", "risk": "Gap down"} for i, p in enumerate(picks)]}
        text = "<think>checking each pick</think>\n```json\n" + json.dumps(out) + "\n```"
        data = json.dumps({"choices": [{"message": {"role": "assistant", "content": text}}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def start():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}/v1"


if __name__ == "__main__":                              # for the e2e test: python3 tests/fakenvidia.py PORT
    import sys
    s = ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), H)
    s.serve_forever()
