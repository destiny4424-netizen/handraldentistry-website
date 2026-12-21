"""The whole app: a link to a test video goes in, an illustrated report comes out (pretend Claude API)."""
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
TMP = tempfile.mkdtemp()
os.environ.update(VN_DATA_DIR=TMP, VN_ALLOW_LOCAL="1")
os.environ.pop("ANTHROPIC_API_KEY", None)
import fakeclaude  # noqa: E402
import server  # noqa: E402

try:
    import anthropic  # noqa: F401
    import yt_dlp  # noqa: F401
    READY = bool(shutil.which("ffmpeg"))
except ImportError:
    READY = False


class Restart(unittest.TestCase):
    def test_interrupted_jobs(self):
        """After a restart a half-done video is started again, but not one that already stopped the server twice."""
        for jid, tries in (("old-once", 1), ("old-twice", 2)):
            d = Path(TMP) / "jobs" / jid
            d.mkdir(parents=True, exist_ok=True)
            (d / "job.json").write_text(json.dumps({"id": jid, "url": "https://example.com/v", "status": "working",
                                                    "created": "2000-01-01T00:00:00", "tries": tries}))
        server.load_jobs()
        self.assertEqual(server.JOBS["old-once"]["status"], "queued")
        self.assertEqual(server.JOBS["old-twice"]["status"], "error")
        self.assertIn("memory", server.JOBS["old-twice"]["error"])
        for jid in ("old-once", "old-twice"):
            server.JOBS.pop(jid)
            shutil.rmtree(Path(TMP) / "jobs" / jid)

    def test_guide_waiting_when_the_server_stopped(self):
        """A playlist whose guide was queued (or never written) when the server stopped gets it written after."""
        import queue
        cases = {"pl-old": {"want_guide": False},                     # from before guide_due existed
                 "pl-due": {"want_guide": False, "guide_due": True, "guide": {"title": "older guide"}},
                 "pl-writing": {"writing": True, "guide": {"title": "older guide"}},
                 "pl-done": {"guide": {"title": "Guide"}},
                 "pl-failed": {"guide_error": "Claude declined"}}
        orig, server.WORK = server.WORK, queue.Queue()
        try:
            for cid, extra in cases.items():
                d = Path(TMP) / "playlists" / cid
                d.mkdir(parents=True, exist_ok=True)
                (d / "playlist.json").write_text(json.dumps({"id": cid, "url": "https://youtube.com/playlist?list=x",
                                                             "title": cid, "created": "2000-01-01", "jobs": [], **extra}))
            server.load_colls()
            queued = sorted(server.WORK.get_nowait() for _ in range(server.WORK.qsize()))
            self.assertEqual(queued, ["guide:pl-due", "guide:pl-old", "guide:pl-writing"])
            self.assertTrue(server.COLLS["pl-old"]["guide_due"])                  # remembered on disk this time
            self.assertTrue(json.loads((Path(TMP) / "playlists" / "pl-old" / "playlist.json").read_text())["guide_due"])
        finally:
            server.WORK = orig
            for cid in cases:
                server.COLLS.pop(cid, None)
                shutil.rmtree(Path(TMP) / "playlists" / cid)

    def test_speech_to_text_default(self):
        import pipeline
        mb = pipeline.memory_mb()
        self.assertEqual(server.DEFAULTS["whisper_model"], "base" if mb and mb < 3000 else "small")
        orig = pipeline.memory_mb
        try:
            pipeline.memory_mb = lambda: 961                    # a 1 GB droplet
            self.assertEqual(pipeline.default_whisper(), "base")
            pipeline.memory_mb = lambda: 8000
            self.assertEqual(pipeline.default_whisper(), "small")
        finally:
            pipeline.memory_mb = orig

    def test_backtest_address(self):
        """The Backtest button goes to the Index Options Lab, at the address its installer would have chosen."""
        orig = server.socket.gethostbyname
        try:
            server._BT.clear()
            server.socket.gethostbyname = lambda h: "1.2.3.4"
            self.assertEqual(server.backtest_url("video.1-2-3-4.sslip.io"), "https://options.handraldentistry.com")
            self.assertEqual(server.backtest_url("video.5-6-7-8.sslip.io"), "https://options.5-6-7-8.sslip.io")
            self.assertEqual(server.backtest_url("localhost:3100"), "")
            server.save_settings(backtest_url="https://lab.example.com")
            self.assertEqual(server.state("localhost")["settings"]["backtest_auto"], "https://lab.example.com")
        finally:
            server.socket.gethostbyname = orig
            server.save_settings(backtest_url=None)


@unittest.skipUnless(READY, "needs ffmpeg, yt-dlp and anthropic")
class App(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import testvideo
        cls.video, cls.video_url = testvideo.serve()
        cls.fake, server.BASE_URL = fakeclaude.start()
        threading.Thread(target=server.worker, daemon=True).start()
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        for s in (cls.srv, cls.fake, cls.video):
            s.shutdown()

    def call(self, path, body=None, raw=False):
        req = urllib.request.Request(self.base + path, data=json.dumps(body).encode() if body is not None else None,
                                     method="POST" if body is not None else "GET",
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                data = r.read()
                return r.status, (data.decode() if raw else json.loads(data))
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def wait(self, jid):
        for _ in range(240):
            st, j = self.call(f"/api/jobs/{jid}")
            if j["status"] in ("done", "error"):
                return j
            time.sleep(0.5)
        self.fail("job never finished")

    def test_flow(self):
        self.assertEqual(self.call("/healthz", raw=True), (200, "ok"))
        st, s = self.call("/api/state")
        self.assertFalse(s["settings"]["has_key"])
        self.assertEqual(self.call("/api/jobs", {"url": "nope"})[0], 400)
        self.assertEqual(self.call("/api/settings", {"backtest_url": "javascript:alert(1)"})[0], 400)
        self.assertEqual(self.call("/api/settings", {"backtest_url": "https://lab.example.com/"})[0], 200)
        self.assertEqual(self.call("/api/state")[1]["settings"]["backtest_url"], "https://lab.example.com")
        self.call("/api/settings", {"backtest_url": ""})

        # No key: the plain report
        st, j = self.call("/api/jobs", {"url": self.video_url})
        self.assertEqual(st, 202)
        j = self.wait(j["id"])
        self.assertEqual(j["status"], "done", j.get("error"))
        st, page = self.call(f"/api/jobs/{j['id']}/report", raw=True)
        self.assertIn("plain (no Claude key)", page)
        self.assertEqual(page.count("<img"), 4)
        self.assertFalse(list((Path(TMP) / "jobs" / j["id"]).glob("download*")))   # the video isn't kept

        # With a key: Claude writes it again from the kept pictures
        self.assertEqual(self.call("/api/settings", {"anthropic_key": "good-key", "report_language": "Kannada"})[0], 200)
        self.assertNotIn("good-key", json.dumps(self.call("/api/state")[1]))
        self.assertEqual(self.call(f"/api/jobs/{j['id']}/reanalyse", {})[0], 202)
        j = self.wait(j["id"])
        self.assertEqual(j["status"], "done", j.get("error"))
        self.assertIn("Kannada", fakeclaude.LAST["req"]["system"])
        st, page = self.call(f"/api/jobs/{j['id']}/report", raw=True)
        self.assertIn("Coloured test card", page)
        self.assertIn("&lt;b&gt;not html&lt;/b&gt;", page)                   # Claude's text is escaped
        self.assertIn("Picture F2", page)
        st, text = self.call(f"/api/jobs/{j['id']}/text", raw=True)
        self.assertIn("SUMMARY", text)
        st, dl = self.call(f"/api/jobs/{j['id']}/download", raw=True)
        self.assertIn("data:image/jpeg;base64,", dl)
        st, img = 200, urllib.request.urlopen(self.base + f"/api/jobs/{j['id']}/frames/f001.jpg").read()
        self.assertEqual(img[:2], b"\xff\xd8")
        self.assertEqual(self.call(f"/api/jobs/{j['id']}/frames/../../settings.json")[0], 404)

        self.assertEqual(server.time_link("https://youtube.com/shorts/abc_D-1?si=x", 7),
                         "https://www.youtube.com/watch?v=abc_D-1&t=7s")

        # Rename: shown in the list, the report and the download; empty goes back to the video's title
        st, sm = self.call(f"/api/jobs/{j['id']}/rename", {"title": "  My   reel <b> "})
        self.assertEqual((st, sm["title"]), (200, "My reel <b>"))
        self.assertIn("<h1>My reel &lt;b&gt;</h1>", self.call(f"/api/jobs/{j['id']}/report", raw=True)[1])
        self.assertTrue(self.call(f"/api/jobs/{j['id']}/text", raw=True)[1].startswith("My reel <b>\n"))
        self.assertEqual(self.call(f"/api/jobs/{j['id']}/rename", {"title": ""})[1]["title"], "Coloured test card")
        self.assertEqual(self.call("/api/jobs/nope/rename", {"title": "x"})[0], 404)

        # Deleting a note while it is being made doesn't stop the next one
        st, gone = self.call("/api/jobs", {"url": self.video_url})
        time.sleep(0.3)
        self.assertEqual(self.call(f"/api/jobs/{gone['id']}/delete", {})[0], 200)
        st, nxt = self.call("/api/jobs", {"url": self.video_url})
        self.assertEqual(self.wait(nxt["id"])["status"], "done")
        self.assertFalse((Path(TMP) / "jobs" / gone["id"]).exists())
        self.call(f"/api/jobs/{nxt['id']}/delete", {})

        # Wrong key: a clear error, and Try again works once fixed
        self.call("/api/settings", {"anthropic_key": "bad"})
        self.call(f"/api/jobs/{j['id']}/reanalyse", {})
        j = self.wait(j["id"])
        self.assertEqual(j["status"], "error")
        self.assertIn("key", j["error"])

        # Daily limit, then delete
        self.call("/api/settings", {"daily_limit": 1})
        self.assertEqual(self.call("/api/jobs", {"url": self.video_url})[0], 429)
        self.assertEqual(self.call(f"/api/jobs/{j['id']}/delete", {})[0], 200)
        self.assertFalse((Path(TMP) / "jobs" / j["id"]).exists())
        self.assertEqual(self.call(f"/api/jobs/{j['id']}")[0], 404)

    def wait_pl(self, cid):
        for _ in range(480):
            st, c = self.call(f"/api/playlists/{cid}")
            if c["status"] in ("done", "error"):
                return c
            time.sleep(0.5)
        self.fail("playlist never finished")

    def test_playlist(self):
        """A page with two videos: notes for each, then one guide from both (runs after test_flow)."""
        pl_url = self.video_url.replace("test.mp4", "playlist.html")
        self.call("/api/settings", {"daily_limit": 1, "anthropic_key": "good-key", "report_language": "English"})
        st, peek = self.call("/api/peek", {"url": "Watch " + pl_url})
        self.assertEqual(st, 200)
        self.assertEqual((peek["url"], peek["playlist"]["count"], peek["playlist"]["single"]), (pl_url, 2, False))
        self.assertEqual(peek["playlist"]["title"], "Colour strategy course")
        self.assertIsNone(self.call("/api/peek", {"url": self.video_url})[1]["playlist"])   # one video: no question
        st, err = self.call("/api/jobs", {"url": pl_url, "playlist": True})
        self.assertEqual(st, 429)
        self.assertIn("Videos a day", err["error"])
        self.call("/api/settings", {"daily_limit": 50})

        st, c = self.call("/api/jobs", {"url": pl_url, "playlist": True})
        self.assertEqual((st, c["kind"], c["count"]), (202, "playlist", 2))
        c = self.wait_pl(c["id"])
        self.assertEqual((c["status"], c["done"]), ("done", 2), c.get("error"))
        self.assertIn("playlist", fakeclaude.LAST["req"]["system"])
        sent = fakeclaude.LAST["req"]["messages"][0]["content"][0]["text"]
        self.assertIn("=== V2:", sent)
        self.assertIn("V1-F1", sent)
        st, full = self.call(f"/api/playlists/{c['id']}")
        self.assertEqual([v["n"] for v in full["videos"]], [1, 2])
        self.assertTrue(all(v["playlist"] == c["id"] for v in full["videos"]))
        st, s = self.call("/api/state")
        self.assertEqual([p["id"] for p in s["playlists"]], [c["id"]])

        st, page = self.call(f"/api/playlists/{c['id']}/guide", raw=True)
        self.assertIn("Colour strategy guide", page)
        self.assertIn("Step by step", page)
        self.assertIn("Where the videos differ", page)
        self.assertEqual(page.count("<img"), 2)                              # made-up pictures left out
        self.assertNotIn("made up", page)
        self.assertIn(f'href="#/job/{full["videos"][1]["id"]}"', page)         # V2 opens its notes
        st, text = self.call(f"/api/playlists/{c['id']}/text", raw=True)
        self.assertIn("STEP BY STEP\n1. Wait for red.", text)
        st, dl = self.call(f"/api/playlists/{c['id']}/download", raw=True)
        self.assertIn("data:image/jpeg;base64,", dl)
        self.assertNotIn("#/job/", dl)                                       # the download links to the videos
        st, r = self.call(f"/api/playlists/{c['id']}/rename", {"title": "My strategy"})
        self.assertEqual(r["title"], "My strategy")

        # write the guide again; then delete one video, then the whole playlist
        self.assertEqual(self.call(f"/api/playlists/{c['id']}/guide", {})[0], 202)
        self.assertEqual(self.wait_pl(c["id"])["status"], "done")
        v1, v2 = full["videos"]
        self.assertEqual(self.call(f"/api/jobs/{v1['id']}/delete", {})[0], 200)
        self.assertEqual(self.call(f"/api/playlists/{c['id']}")[1]["count"], 1)
        self.assertEqual(self.call(f"/api/playlists/{c['id']}/delete", {})[0], 200)
        self.assertEqual(self.call(f"/api/playlists/{c['id']}")[0], 404)
        self.assertEqual(self.call(f"/api/jobs/{v2['id']}")[0], 404)
        self.assertFalse((Path(TMP) / "jobs" / v2["id"]).exists())
        self.assertFalse((Path(TMP) / "playlists" / c["id"]).exists())


if __name__ == "__main__":
    unittest.main()
