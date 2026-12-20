"""A pretend Claude Messages API for the tests: answers any document with a 5 EMA short strategy.

    python3 tests/fakeclaude.py 3071     then run the server with OPT_CLAUDE_URL=http://127.0.0.1:3071
Only the key "good-key" is accepted. The last request is kept in LAST for the tests to check.
"""
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LAST = {}
ANSWER = {
    "summary": "Sell when price stretches above the 5 EMA and a later candle breaks the alert candle's low.",
    "assumptions": ["No time window given: used 09:20 to 14:55."],
    "not_testable": ["Volume confirmation (the index has no volume)."],
    "strategy": {
        "name": "5 EMA short", "notes": "From the PDF.", "tf": 5, "side": "short",
        "conditions": [{"kind": "price_ema", "period": 5, "op": "above", "price": "low"},
                       {"kind": "candle", "color": "red", "body_pct": 0},
                       {"kind": "made_up_rule", "value": 3}],
        "entry": {"mode": "break", "valid": 2, "from": "09:20", "until": "14:55"},
        "stop": {"type": "signal", "buffer": 0},
        "target": {"type": "r", "value": 3},
        "manage": {"breakeven_r": 0, "trail": "none"},
        "session": {"square_off": "15:15", "max_trades": 5},
    },
}


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        req = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
        LAST.clear()
        LAST.update(req=req, headers={k.lower(): v for k, v in self.headers.items()})
        key = self.headers.get("x-api-key") or (self.headers.get("authorization") or "").removeprefix("Bearer ")
        if key != "good-key":
            body = json.dumps({"type": "error", "error": {"type": "authentication_error", "message": "invalid x-api-key"}}).encode()
            self.send_response(401)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        text = "Here it is:\n```json\n" + json.dumps(ANSWER) + "\n```"
        events = [
            ("message_start", {"type": "message_start", "message": {
                "id": "msg_fake", "type": "message", "role": "assistant", "content": [], "model": req["model"],
                "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 10, "output_tokens": 1}}}),
            ("content_block_start", {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}}),
            ("content_block_delta", {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": text[:30]}}),
            ("content_block_delta", {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": text[30:]}}),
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
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 3071
    print(f"Pretend Claude API on http://127.0.0.1:{port}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()
