"""A pretend Claude Messages API for the tests: streams back a report that uses the pictures it was sent.

    python3 tests/fakeclaude.py 3101        then run the server with VN_BASE_URL=http://127.0.0.1:3101
Only the key "good-key" is accepted. The last request is kept in LAST (and at /last) for the tests to check.
"""
import json
import re
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LAST = {}


def guide_for(req):
    text = " ".join(b.get("text", "") for m in req["messages"] for b in m["content"] if isinstance(b, dict))
    refs = sorted(set(re.findall(r"V\d+-F\d+", text)))
    nums = sorted({int(n) for n in re.findall(r"=== V(\d+):", text)})
    return {"title": "Colour strategy guide", "summary": "How the colours are used, from all the videos.",
            "checklist": ["Wait for red.", "Check the test card.", "Act on blue."],
            "sections": [{"heading": "Reading the colours", "text": "Red comes first.\n\nBlue comes last.",
                          "videos": nums + [99], "frames": [{"ref": r, "caption": f"Picture {r}"} for r in refs[:2]]
                          + [{"ref": "V9-F9", "caption": "made up"}]}],
            "key_points": ["Every video shows three colours."],
            "differences": ["V1 and V2 are the same video."] if len(nums) > 1 else []}


def report_for(req):
    texts = [b.get("text", "") for m in req["messages"] for b in m["content"] if isinstance(b, dict)]
    frames = [(m.group(1), m.group(2)) for t in texts for m in [re.fullmatch(r"(F\d+) at ([\d:]+)", t)] if m]
    secs = []
    for i, (fid, at) in enumerate(frames):
        mm, ss = at.split(":")[-2:]
        secs.append({"start": int(mm) * 60 + int(ss), "end": int(mm) * 60 + int(ss) + 3, "heading": f"Part {i + 1}",
                     "text": f"Here the picture changes ({fid}). <b>not html</b>",
                     "frames": [{"id": fid, "caption": f"Picture {fid}"}, {"id": "F99", "caption": "made up"}]})
    return {"title": "Coloured test card", "language": "none", "summary": "A short test video of coloured screens.",
            "sections": secs, "key_points": ["Three colours are shown."], "on_screen_text": ["TEST"]}


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        body = json.dumps(LAST).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        req = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
        LAST.clear()
        LAST.update(req=req, headers={k.lower(): v for k, v in self.headers.items()})
        key = self.headers.get("x-api-key") or (self.headers.get("authorization") or "").removeprefix("Bearer ")
        if key != "good-key":
            body = json.dumps({"type": "error", "error": {"type": "authentication_error",
                                                          "message": "invalid x-api-key"}}).encode()
            self.send_response(401)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        guide = "playlist" in (req.get("system") if isinstance(req.get("system"), str) else json.dumps(req.get("system")))
        text = json.dumps(guide_for(req) if guide else report_for(req))
        events = [
            ("message_start", {"type": "message_start", "message": {
                "id": "msg_fake", "type": "message", "role": "assistant", "content": [], "model": req["model"],
                "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 10, "output_tokens": 1}}}),
            ("content_block_start", {"type": "content_block_start", "index": 0,
                                     "content_block": {"type": "text", "text": ""}}),
            ("content_block_delta", {"type": "content_block_delta", "index": 0,
                                     "delta": {"type": "text_delta", "text": text[:20]}}),
            ("content_block_delta", {"type": "content_block_delta", "index": 0,
                                     "delta": {"type": "text_delta", "text": text[20:]}}),
            ("content_block_stop", {"type": "content_block_stop", "index": 0}),
            ("message_delta", {"type": "message_delta", "delta": {"stop_reason": "end_turn", "stop_sequence": None},
                               "usage": {"output_tokens": 50}}),
            ("message_stop", {"type": "message_stop"}),
        ]
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for name, data in events:
            self.wfile.write(f"event: {name}\ndata: {json.dumps(data)}\n\n".encode())
        self.wfile.flush()


def start(port=0):
    srv = ThreadingHTTPServer(("127.0.0.1", port), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 3101
    print(f"Pretend Claude API on http://127.0.0.1:{port}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()
