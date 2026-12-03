"""A pretend NVIDIA chat API for the tests: answers like Nemotron, with a <think> block and a code fence."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SEEN = []


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        SEEN.append({"auth": self.headers.get("Authorization"), "path": self.path, "body": body})
        if self.headers.get("Authorization") != "Bearer good-key":
            self.send_response(401); self.end_headers(); return
        user = body["messages"][-1]["content"]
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
