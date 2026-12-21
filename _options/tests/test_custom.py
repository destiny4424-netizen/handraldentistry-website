"""My strategies: the strategy checker and engine (custom.py), Claude reading a PDF (pdfread.py) and the server side."""
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import custom  # noqa: E402
import fakeclaude  # noqa: E402
import pdfread  # noqa: E402
import videotest  # noqa: E402

OPEN = custom.OPEN


def day(closes, start=None, wick=0.5):
    """5-minute candles from a list of closes (each opens at the previous close)."""
    out, prev = [], closes[0] if start is None else start
    for j, c in enumerate(closes):
        o = prev
        out.append((OPEN + 5 * j, o, max(o, c) + wick, min(o, c) - wick, c))
        prev = c
    return out


def flat(px, n=75):
    return day([px] * n, wick=0)


def spec(**kw):
    s = json.loads(json.dumps(custom.TEMPLATE))
    s.update(kw)
    return s


class Clean(unittest.TestCase):
    def test_template_is_clean(self):
        s, errors = custom.clean(custom.TEMPLATE)
        self.assertEqual(errors, [])
        self.assertEqual((s["tf"], s["side"], len(s["conditions"])), (15, "both", 2))

    def test_bad_values(self):
        s, errors = custom.clean({"tf": 12, "side": "sideways", "conditions": [
            {"kind": "ema_cross", "fast": 30, "slow": 10}, {"kind": "nonsense"}, {"type": "rsi", "value": 150}, "x"],
            "stop": {"type": "points"}, "entry": {"from": "14:00", "until": "10:00"}})
        self.assertEqual((s["tf"], s["side"]), (10, "both"))
        self.assertEqual([c["kind"] for c in s["conditions"]], ["ema_cross", "rsi"])
        self.assertLess(s["conditions"][0]["fast"], s["conditions"][0]["slow"])
        self.assertEqual(s["conditions"][1]["value"], 99)
        text = " ".join(errors)
        for bit in ("fast EMA", "RSI value", "Give the stop a size", "ends before it starts"):
            self.assertIn(bit, text)
        self.assertIn("Add at least one entry condition.", custom.clean({"conditions": []})[1])

    def test_mirror(self):
        m = custom.mirror({"kind": "breakout", "level": "orh", "dir": "up", "mode": "cross"})
        self.assertEqual((m["level"], m["dir"]), ("orl", "down"))
        m = custom.mirror({"kind": "rsi", "period": 14, "op": "above", "value": 60})
        self.assertEqual((m["op"], m["value"]), ("below", 40))
        m = custom.mirror({"kind": "price_ema", "period": 5, "op": "above", "price": "low"})
        self.assertEqual((m["op"], m["price"]), ("below", "high"))
        self.assertEqual(custom.mirror({"kind": "streak", "color": "green", "count": 3})["color"], "red")

    def test_describe(self):
        lines = custom.describe(custom.clean(custom.TEMPLATE)[0])
        self.assertIn("EMA 9 crosses above EMA 21", " ".join(lines))
        self.assertTrue(lines[0].startswith("15-minute candles"))


class Engine(unittest.TestCase):
    def test_resample(self):
        bars = day([100 + i for i in range(75)])
        c15 = custom.resample(bars, 15)
        self.assertEqual(len(c15), 25)
        self.assertEqual(c15[0][0], OPEN)
        self.assertEqual(c15[0][1], bars[0][1])
        self.assertEqual(c15[0][4], bars[2][4])
        self.assertEqual(c15[0][2], max(b[2] for b in bars[:3]))

    def pdh_days(self, path):
        return {date(2026, 1, 5): day([100 + (i % 10) for i in range(75)]),    # high 109.5
                date(2026, 1, 6): day(path, start=105)}

    def test_pdh_breakout_to_target(self):
        path = [105] * 20 + [108, 111, 112, 113, 114, 116, 118, 120, 125] + [125] * 46
        s = spec(tf=5, side="long", conditions=[{"kind": "breakout", "level": "pdh", "dir": "up", "mode": "cross"}],
                 stop={"type": "points", "value": 5}, target={"type": "r", "value": 2},
                 entry={"mode": "close", "from": "09:15", "until": "15:00"})
        rep = custom.run(s, self.pdh_days(path), lot=75, sessions=1)
        t = rep["trades"]
        self.assertEqual(len(t), 1)
        self.assertEqual((t[0]["entry"], t[0]["stop"], t[0]["target"]), (111, 106, 121))
        self.assertEqual(t[0]["time"], "11:05")                # the 22nd candle (11:00-11:05) closed at 111
        self.assertEqual((t[0]["why"], t[0]["exit"], t[0]["r"]), ("target", 121, 2.0))
        self.assertLess(t[0]["net"], 10 * 75)                  # costs come off

    def test_stop_counted_when_one_candle_reaches_both(self):
        days = self.pdh_days([105] * 20 + [111] + [111] * 54)
        b = list(days[date(2026, 1, 6)])
        m, o, h, l, c = b[21]
        b[21] = (m, o, 130, 100, 111)                          # next candle: both the stop and the target
        days[date(2026, 1, 6)] = b
        s = spec(tf=5, side="long", conditions=[{"kind": "breakout", "level": "pdh", "dir": "up"}],
                 stop={"type": "points", "value": 5}, target={"type": "r", "value": 2},
                 session={"square_off": "15:15", "max_trades": 1})
        t = custom.run(s, days, 75, 1)["trades"]
        self.assertEqual((t[0]["why"], t[0]["exit"]), ("stop", 106))

    def test_both_sides_mirror_and_square_off(self):
        path = [100] * 20 + [99, 97, 95] + [94] * 52
        days = {date(2026, 1, 5): day([100 + (i % 6) - 2 for i in range(75)]),   # low 97.5
                date(2026, 1, 6): day(path, start=100)}
        s = spec(tf=5, side="both", conditions=[{"kind": "breakout", "level": "pdh", "dir": "up"}],
                 stop={"type": "points", "value": 20}, target={"type": "none", "value": 0})
        t = custom.run(s, days, 75, 1)["trades"]
        self.assertEqual(len(t), 1)
        self.assertEqual((t[0]["side"], t[0]["entry"], t[0]["why"], t[0]["out"]), ("sell", 97, "time", "15:15"))
        self.assertEqual(t[0]["pts"], 3)

    def test_break_entry_and_stop_to_entry(self):
        # a green candle closing above the day's high so far; the next candle breaks its high; price goes 1R up, comes back
        path = [100, 100.5, 100, 100.5, 102, 102.4, 104, 105.5, 104, 103, 102.5] + [102] * 64
        days = {date(2026, 1, 5): flat(100), date(2026, 1, 6): day(path, start=100, wick=0)}
        s = spec(tf=5, side="long", conditions=[{"kind": "breakout", "level": "dayhigh", "dir": "up"},
                                                {"kind": "candle", "color": "green", "body_pct": 50}],
                 entry={"mode": "break", "valid": 2, "from": "09:15", "until": "14:00"},
                 stop={"type": "signal", "buffer": 0}, target={"type": "r", "value": 3},
                 manage={"breakeven_r": 1, "trail": "none"}, session={"square_off": "15:15", "max_trades": 1})
        t = custom.run(s, days, 75, 1)["trades"]
        self.assertEqual(len(t), 1)
        self.assertEqual((t[0]["entry"], t[0]["stop"]), (102, 100.5))          # signal: 100.5 → 102
        self.assertEqual((t[0]["why"], t[0]["exit"]), ("stop at entry", 102))
        self.assertGreaterEqual(t[0]["best_r"], 1)

    def test_ema_cross_and_rsi(self):
        S = custom.Series({date(2026, 1, 5): day([100 - i * 0.2 for i in range(40)] + [92 + i for i in range(35)])}, 5)
        e9, e21 = S.ema(9), S.ema(21)
        i = next(j for j in range(1, len(S.c)) if e9[j - 1] <= e21[j - 1] and e9[j] > e21[j])
        lv = custom.day_levels(S.raw, S.days, 0, [15])
        c = {"kind": "ema_cross", "fast": 9, "slow": 21, "dir": "up", "within": 1}
        self.assertTrue(custom.holds(c, S, i, lv, {"hi": None, "lo": None, "avg": 0}))
        self.assertFalse(custom.holds(c, S, i - 1, lv, {"hi": None, "lo": None, "avg": 0}))
        self.assertGreater(S.rsi(14)[-1], 90)
        self.assertLess(S.rsi(14)[39], 10)

    def test_demo_run(self):
        rep = custom.run(custom.TEMPLATE, videotest.demo_days(80), 75, 60, "NIFTY")
        self.assertEqual(rep["sessions"], 60)
        self.assertEqual([r["key"] for r in rep["rows"]], ["all", "buy", "sell"])
        self.assertEqual(rep["rows"][0]["trades"], rep["rows"][1]["trades"] + rep["rows"][2]["trades"])
        self.assertTrue(rep["verdict"])


class ReadPdf(unittest.TestCase):
    def test_parse_and_check(self):
        obj = pdfread.parse("Sure!\n```json\n" + json.dumps(fakeclaude.ANSWER) + "\n```\nDone.")
        out = pdfread.result(obj, "setup.pdf")
        self.assertEqual(out["spec"]["side"], "short")
        self.assertEqual([c["kind"] for c in out["spec"]["conditions"]], ["price_ema", "candle"])   # the made-up rule is dropped
        self.assertEqual(out["spec"]["source"], "PDF: setup.pdf")
        self.assertEqual(out["not_testable"], ["Volume confirmation (the index has no volume)."])
        with self.assertRaises(pdfread.ReadError):
            pdfread.parse("no json here")

    def test_pdf_ok(self):
        self.assertIsNone(pdfread.pdf_ok(b"%PDF-1.4 ..."))
        self.assertIn("isn't a PDF", pdfread.pdf_ok(b"hello"))
        self.assertIn("empty", pdfread.pdf_ok(b""))

    def test_read_with_pretend_claude(self):
        try:
            import anthropic  # noqa: F401
        except ImportError:
            self.skipTest("anthropic not installed")
        srv, url = fakeclaude.start()
        try:
            out = pdfread.read("good-key", b"%PDF-1.4 fake", "and use 5 minute candles", "reel.pdf", url)
            self.assertEqual(out["spec"]["name"], "5 EMA short")
            req = fakeclaude.LAST["req"]
            self.assertEqual(req["model"], pdfread.MODEL)
            doc = req["messages"][0]["content"][0]
            self.assertEqual((doc["type"], doc["source"]["media_type"]), ("document", "application/pdf"))
            self.assertIn("use 5 minute candles", req["messages"][0]["content"][1]["text"])
            with self.assertRaises(pdfread.ReadError) as e:
                pdfread.read("bad-key", b"%PDF-1.4", "", "x.pdf", url)
            self.assertIn("rejected the API key", str(e.exception))
        finally:
            srv.shutdown()


class ServerSide(unittest.TestCase):
    def test_save_run_read_delete(self):
        tmp = tempfile.mkdtemp()
        srv, url = fakeclaude.start()
        os.environ.update(OPT_DATA_DIR=tmp, OPT_SHARED_SETTINGS=os.path.join(tmp, "none.json"), OPT_DEMO="1",
                          OPT_CLAUDE_URL=url, OPT_VN_SETTINGS=os.path.join(tmp, "vn.json"))
        os.environ.pop("ANTHROPIC_API_KEY", None)
        sys.modules.pop("server", None)
        try:
            import server as s
            self.assertEqual(s.custom_change({"action": "save", "spec": {"conditions": []}}, "NIFTY")[0], 400)
            code, out = s.custom_change({"action": "save", "spec": custom.TEMPLATE}, "NIFTY")
            self.assertEqual(code, 200)
            sid = out["saved"]
            self.assertEqual(out["strategies"][0]["spec"]["name"], custom.TEMPLATE["name"])
            self.assertFalse(out["key"]["has"])
            (s.DATA / "claude-key.shared").write_text("sk-ant-video\n")              # Video Notes' key, copied by the updater
            self.assertEqual(s.claude_key(), ("sk-ant-video", "Video Notes (the same key)"))
            (s.DATA / "claude-key.shared").unlink()
            s.CU[(sid, "NIFTY")] = {"running": True, "step": "", "done": 0, "total": 0, "error": None, "report": None}
            self.assertTrue(s.any_running())
            s.custom_job(sid, "NIFTY", custom.clean(custom.TEMPLATE)[0], 40)
            st = s.cu_state(sid, "NIFTY")
            self.assertIsNone(st["error"])
            self.assertEqual(st["report"]["sessions"], 40)
            self.assertTrue(s.cu_file(sid, "NIFTY").exists())
            # editing the rules drops the old results
            code, out = s.custom_change({"action": "save", "id": sid, "spec": dict(custom.TEMPLATE, name="Edited")}, "NIFTY")
            self.assertEqual((code, out["saved"], len(out["strategies"])), (200, sid, 1))
            self.assertFalse(s.cu_file(sid, "NIFTY").exists())
            # Claude reads a "PDF"
            self.assertEqual(s.custom_change({"action": "key", "key": "good-key"}, "NIFTY")[1]["key"]["from"], "saved here")
            s.READ.update(running=True)
            s.read_job(b"%PDF-1.4 fake", "", "reel.pdf")
            v = s.custom_view("NIFTY")
            self.assertIsNone(v["reading"]["error"])
            self.assertEqual(v["reading"]["result"]["spec"]["side"], "short")
            self.assertEqual(s.custom_change({"action": "clear_read"}, "NIFTY")[1]["reading"]["result"], None)
            # a PDF sent in pieces
            import base64
            pdf = b"%PDF-1.4 " + bytes(range(256)) * 9000
            parts = [pdf[i:i + 512 * 1024] for i in range(0, len(pdf), 512 * 1024)]
            for i, p in reversed(list(enumerate(parts))):                          # any order
                code, out = s.upload_part({"id": "abcdef12", "i": i, "n": len(parts), "data": base64.b64encode(p).decode()})
                self.assertEqual(code, 200)
            self.assertEqual(s.upload_take("abcdef12"), (pdf, None))
            self.assertEqual(s.upload_part({"id": "abcdef14", "i": "0", "n": "1"}, pdf[:100])[0], 200)   # plain bytes
            self.assertEqual(s.upload_take("abcdef14"), (pdf[:100], None))
            self.assertIsNone(s.upload_take("abcdef12")[0])                         # used once
            s.upload_part({"id": "abcdef13", "i": 0, "n": 2, "data": "JVBE"})
            self.assertIn("didn't arrive", s.upload_take("abcdef13")[1])
            self.assertEqual(s.upload_part({"id": "../x", "i": 0, "n": 1, "data": ""})[0], 400)
            for k in range(7):                                                     # unfinished tries never block a new one
                self.assertEqual(s.upload_part({"id": f"dead000{k}", "i": 0, "n": 3}, b"%PDF")[0], 200)
            self.assertEqual(s.upload_part({"id": "abcdef15", "i": "0", "n": "1"}, pdf[:50])[0], 200)
            self.assertEqual(s.upload_take("abcdef15"), (pdf[:50], None))
            self.assertLessEqual(len(s.UPLOADS), 5)
            # deleting
            code, out = s.custom_change({"action": "delete", "id": sid}, "NIFTY")
            self.assertEqual((code, out["strategies"]), (200, []))
            self.assertEqual(s.custom_change({"action": "delete", "id": sid}, "NIFTY")[0], 400)
        finally:
            srv.shutdown()
            for k in ("OPT_DEMO", "OPT_CLAUDE_URL", "OPT_VN_SETTINGS"):
                os.environ.pop(k, None)


class FakeVideoNotes(BaseHTTPRequestHandler):
    """The Video Notes app's answers: one playlist (guide + two videos, one failed) and one video on its own."""
    PAGES = {
        "/api/state": {"jobs": [
            {"id": "v1", "status": "done", "title": "PDH breakout", "playlist": "p1", "n": 1, "created": "2026-12-20T10:00:01"},
            {"id": "v2", "status": "error", "title": "Broken", "playlist": "p1", "n": 2, "created": "2026-12-20T10:00:02"},
            {"id": "solo", "status": "done", "title": "5 EMA reel", "site": "Instagram", "created": "2026-12-19T09:00:00"},
            {"id": "busy", "status": "working", "title": "Not yet", "created": "2026-12-21T09:00:00"}],
            "playlists": [{"id": "p1", "status": "done", "title": "Breakout course", "done": 1, "created": "2026-12-20T10:00:00"}]},
        "/api/playlists/p1": {"title": "Breakout course", "videos": [{"id": "v1", "n": 1, "status": "done"}, {"id": "v2", "n": 2, "status": "error"}]},
        "/api/playlists/p1/text": "Breakout course\nSTEP BY STEP\n1. Buy above PDH.\n",
        "/api/jobs/v1/text": "PDH breakout\nSUMMARY\nStop 30 points.\n",
        "/api/jobs/solo/text": "5 EMA reel\nSUMMARY\nSell below the alert candle.\n",
    }

    def log_message(self, *a):
        pass

    def do_GET(self):
        page = self.PAGES.get(self.path)
        if page is None:
            self.send_response(404)
            self.end_headers()
            return
        body = (json.dumps(page) if isinstance(page, dict) else page).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class FromVideoNotes(unittest.TestCase):
    def test_list_and_read(self):
        tmp = tempfile.mkdtemp()
        claude, url = fakeclaude.start()
        vn = ThreadingHTTPServer(("127.0.0.1", 0), FakeVideoNotes)
        threading.Thread(target=vn.serve_forever, daemon=True).start()
        os.environ.update(OPT_DATA_DIR=tmp, OPT_SHARED_SETTINGS=os.path.join(tmp, "none.json"), OPT_DEMO="1",
                          OPT_CLAUDE_URL=url, OPT_VN_SETTINGS=os.path.join(tmp, "vn.json"),
                          OPT_VIDEO_NOTES=f"http://127.0.0.1:{vn.server_address[1]}")
        sys.modules.pop("server", None)
        try:
            import server as s
            items = s.video_notes_list()
            self.assertEqual([x["ref"] for x in items], ["job:v1", "playlist:p1", "job:solo"])   # newest first, done only
            self.assertEqual(items[0]["what"], "🎬 V1 of Breakout course")
            self.assertEqual(items[1]["what"], "📚 Guide from 1 videos")
            title, text = s.video_notes_text("playlist:p1")
            self.assertEqual(title, "Breakout course")
            self.assertIn("Buy above PDH", text)
            self.assertIn("=== VIDEO V1 ===", text)
            self.assertNotIn("V2", text)                                       # the failed video has no notes
            self.assertEqual(s.video_notes_text("job:solo")[0], "5 EMA reel")
            for bad in ("job:../../etc", "file:x", "job:gone"):
                with self.assertRaises(s.NotesError):
                    s.video_notes_text(bad)
            s.custom_change({"action": "key", "key": "good-key"}, "NIFTY")
            s.READ.update(running=True)
            s.read_job(None, "", "5 EMA reel", notes=s.video_notes_text("job:solo")[1], source="Video Notes: 5 EMA reel")
            v = s.custom_view("NIFTY")
            self.assertIsNone(v["reading"]["error"])
            self.assertEqual(v["reading"]["result"]["spec"]["source"], "Video Notes: 5 EMA reel")
            sent = fakeclaude.LAST["req"]["messages"][0]["content"]
            self.assertIn("Sell below the alert candle", sent[0]["text"])
            self.assertIn("video notes", sent[1]["text"])
            s.VIDEO_NOTES = "http://127.0.0.1:9"                               # Video Notes not running
            with self.assertRaises(s.NotesError) as e:
                s.video_notes_list()
            self.assertIn("Couldn't reach", str(e.exception))
        finally:
            claude.shutdown()
            vn.shutdown()
            for k in ("OPT_DEMO", "OPT_CLAUDE_URL", "OPT_VN_SETTINGS", "OPT_VIDEO_NOTES"):
                os.environ.pop(k, None)


if __name__ == "__main__":
    unittest.main()


class OnStocks(unittest.TestCase):
    def test_shares_sized_by_money_and_costs(self):
        path = [105] * 20 + [108, 111, 112, 113, 114, 116, 118, 120, 125] + [125] * 46
        days = Engine.pdh_days(None, path)                             # yesterday's high 109.5
        s = spec(tf=5, side="long", conditions=[{"kind": "breakout", "level": "pdh", "dir": "up", "mode": "cross"}],
                 stop={"type": "pct", "value": 4.5}, target={"type": "r", "value": 2},
                 entry={"mode": "close", "from": "09:15", "until": "15:00"})
        rep = custom.run_stocks(s, {"AAA": days, "BBB": days}, 100000, sessions=1)
        self.assertEqual(rep["kind"], "stocks")
        self.assertEqual(rep["symbols"], ["AAA", "BBB"])
        self.assertEqual([r["key"] for r in rep["rows"]], ["all", "s:AAA", "s:BBB"])
        t = rep["trades"]
        self.assertEqual(len(t), 2)
        self.assertEqual({x["sym"] for x in t}, {"AAA", "BBB"})
        x = t[0]
        self.assertEqual(x["qty"], int(100000 // x["entry"]))
        self.assertGreater(x["cost"], 0)
        self.assertEqual(x["net"], round(x["pts"] * x["qty"] - x["cost"]))
        self.assertEqual((x["entry"], x["why"]), (111, "target"))
        self.assertIn("on ₹100,000 of shares a trade", rep["verdict"][0])

    def test_short_costs_use_exit_as_buy(self):
        import stocks
        days = videotest.demo_days(60, seed=3, spot=500.0, wick=0.2)
        rep = custom.run_stocks(dict(custom.TEMPLATE, side="short"), {"CCC": days}, 50000, sessions=30)
        for x in rep["trades"]:
            self.assertEqual(x["side"], "sell")
            self.assertEqual(x["cost"], stocks.equity_costs(x["exit"], x["entry"], x["qty"]))

    def test_points_warning(self):
        days = videotest.demo_days(60, seed=4, spot=300.0, wick=0.1)
        rep = custom.run_stocks(custom.TEMPLATE, {"DDD": days}, 100000, sessions=40)   # the template's 5-point buffer
        self.assertTrue(rep["verdict"][0].startswith("Careful"))
        s = dict(custom.TEMPLATE, stop={"type": "atr", "value": 1})
        rep = custom.run_stocks(s, {"DDD": days}, 100000, sessions=40)
        self.assertFalse(rep["verdict"][0].startswith("Careful"))


class StocksServer(unittest.TestCase):
    def test_symbols_and_job(self):
        tmp = tempfile.mkdtemp()
        os.environ.update(OPT_DATA_DIR=tmp, OPT_SHARED_SETTINGS=os.path.join(tmp, "none.json"), OPT_DEMO="1")
        sys.modules.pop("server", None)
        import server as s
        self.assertEqual(s.clean_symbols("reliance, tcs ,RELIANCE")[0], ["RELIANCE", "TCS"])
        self.assertIn("Not an NSE stock", s.clean_symbols("RELIANCE, NOPE")[1])
        self.assertIn("at least one", s.clean_symbols(" , ")[1])
        self.assertIn("At most", s.clean_symbols(",".join(sorted(s.DEMO_STOCKS)[:11]))[1])
        s.EQ_IDS.update({"ZEN": "123"})                                         # Dhan's list, once loaded, decides
        self.assertEqual(s.clean_symbols("zen")[0], ["ZEN"])
        self.assertIn("NOPE", s.clean_symbols("NOPE")[1])
        s.EQ_IDS.clear()
        sid = s.custom_change({"action": "save", "spec": custom.TEMPLATE}, "NIFTY")[1]["saved"]
        s.CU[(sid, s.STOCKS_KEY)] = {"running": True, "step": "", "done": 0, "total": 0, "error": None, "report": None}
        self.assertTrue(s.any_running())
        s.custom_stock_job(sid, custom.clean(dict(custom.TEMPLATE, stop={"type": "atr", "value": 1}))[0], ["TCS", "SBIN"], 100000, 40)
        v = s.custom_view("NIFTY")["strategies"][0]
        st = v["stock_test"]
        self.assertIsNone(st["error"])
        self.assertEqual((st["report"]["symbols"], st["report"]["sessions"]), (["TCS", "SBIN"], 40))
        self.assertTrue(st["report"]["demo"])
        self.assertIsNone(v["test"]["report"])                                  # the index result is separate
        self.assertTrue(s.cu_file(sid, s.STOCKS_KEY).exists())
        s.custom_change({"action": "save", "id": sid, "spec": dict(custom.TEMPLATE, name="Edited")}, "NIFTY")
        self.assertFalse(s.cu_file(sid, s.STOCKS_KEY).exists())                 # new rules: old results go
        s.custom_change({"action": "delete", "id": sid}, "NIFTY")
        self.assertEqual(s.strategies(), [])
