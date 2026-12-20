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


if __name__ == "__main__":
    unittest.main()
