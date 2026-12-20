"""Links, subtitles, choosing frame times, and (with ffmpeg) the real download and pictures of a test video."""
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
import pipeline  # noqa: E402

try:
    import yt_dlp  # noqa: F401
    HAVE_YTDLP = True
except ImportError:
    HAVE_YTDLP = False


class Links(unittest.TestCase):
    def test_share_text_and_private(self):
        self.assertEqual(pipeline.check_url("Watch this! https://example.com/v?id=1).", allow_local=True),
                         "https://example.com/v?id=1")
        for bad in ("", "not a link", "ftp://x.com/a", "file:///etc/passwd"):
            with self.assertRaises(pipeline.VideoError):
                pipeline.check_url(bad)
        for local in ("http://127.0.0.1:3050/", "http://localhost/", "http://10.0.0.5/x", "http://169.254.169.254/"):
            with self.assertRaises(pipeline.VideoError, msg=local):
                pipeline.check_url(local)
        self.assertEqual(pipeline.check_url("http://127.0.0.1:3050/", allow_local=True), "http://127.0.0.1:3050/")


class Playlists(unittest.TestCase):
    def test_looks_like_playlist(self):
        yes = ["https://www.youtube.com/playlist?list=PLabc-1_x", "https://www.youtube.com/watch?v=x1&list=PLabc",
               "https://youtube.com/playlist?list=PL1&si=z", "http://127.0.0.1:3102/playlist.html"]
        no = ["https://www.youtube.com/watch?v=x1", "https://youtu.be/x1?si=list", "https://www.instagram.com/reel/x/"]
        for u in yes:
            self.assertTrue(pipeline.looks_like_playlist(u), u)
        for u in no:
            self.assertFalse(pipeline.looks_like_playlist(u), u)

    def test_youtube_entries(self):
        """A YouTube playlist read flat: watch links in order, private and deleted videos left out, at most 200."""
        seen = {}

        def fake(url, opts, download):
            seen.update(url=url, opts=opts)
            return {"_type": "playlist", "title": "Strategy", "webpage_url": url, "entries": [
                {"ie_key": "Youtube", "id": "a1", "url": "https://www.youtube.com/watch?v=a1", "title": "One",
                 "duration": 60},
                {"ie_key": "Youtube", "id": "b2", "url": "b2", "title": "Two"},
                {"ie_key": "Youtube", "id": "c3", "url": "https://www.youtube.com/watch?v=c3",
                 "title": "[Private video]"},
                None] + [{"url": f"https://www.youtube.com/watch?v=z{i}", "title": "z"} for i in range(300)]}
        orig = pipeline._extract
        pipeline._extract = fake
        try:
            pl = pipeline.playlist("https://www.youtube.com/watch?v=a1&list=PLx&index=2")
        finally:
            pipeline._extract = orig
        self.assertEqual(seen["url"], "https://www.youtube.com/playlist?list=PLx")
        self.assertEqual(seen["opts"]["extract_flat"], "in_playlist")
        self.assertFalse(seen["opts"]["noplaylist"])
        self.assertNotIn("playlist_items", seen["opts"])
        self.assertTrue(pl["single"])
        self.assertEqual(len(pl["videos"]), 200)
        self.assertEqual([v["url"] for v in pl["videos"][:3]], ["https://www.youtube.com/watch?v=a1",
                         "https://www.youtube.com/watch?v=b2", "https://www.youtube.com/watch?v=z0"])

    def test_not_a_playlist(self):
        orig = pipeline._extract
        pipeline._extract = lambda url, opts, download: {"title": "One video", "id": "x"}
        try:
            self.assertIsNone(pipeline.playlist("https://www.youtube.com/playlist?list=PLone"))
        finally:
            pipeline._extract = orig


class Subtitles(unittest.TestCase):
    def test_rolling_youtube_captions(self):
        vtt = """WEBVTT
Kind: captions
Language: hi

00:00:00.320 --> 00:00:02.990 align:start position:0%
नमस्ते<00:00:00.800><c> दोस्तों</c>

00:00:02.990 --> 00:00:03.000 align:start position:0%
नमस्ते दोस्तों

00:00:03.000 --> 00:00:05.500 align:start position:0%
नमस्ते दोस्तों
आज हम &amp; आप

01:02:03.000 --> 01:02:04.000
last line
"""
        segs = pipeline.parse_vtt(vtt)
        self.assertEqual([s["text"] for s in segs], ["नमस्ते दोस्तों", "आज हम & आप", "last line"])
        self.assertEqual(segs[0]["start"], 0.32)
        self.assertEqual(segs[-1]["start"], 3723.0)

    def test_pick(self):
        self.assertEqual(pipeline.pick_subtitles({"language": "kn", "subtitles": {"en": [1], "kn": [1]}}), ("kn", True))
        self.assertEqual(pipeline.pick_subtitles({"subtitles": {"live_chat": [1]},
                                                  "automatic_captions": {"en": [1], "ta-orig": [1], "ta": [1]}}),
                         ("ta-orig", False))
        self.assertEqual(pipeline.pick_subtitles({"language": "hi", "automatic_captions": {"hi": [1], "en": [1]}}),
                         ("hi", False))
        self.assertEqual(pipeline.pick_subtitles({}), (None, None))


class Errors(unittest.TestCase):
    IG = "https://www.instagram.com/reel/DgSRbR7tcq-/?evlk=MXB4Njd2Z285dnN2Mw=="

    def test_instagram(self):
        for raw in ("ERROR: [Instagram] DgSRbR7tcq-: Instagram sent an empty media response. Check if this post is "
                    "accessible in your browser without being logged-in. If it is not, then use --cookies-from-browser "
                    "or --cookies for the authentication. See  https://github.com/yt-dlp/yt-dlp/wiki/FAQ ; please "
                    "report this issue on https://github.com/yt-dlp/yt-dlp/issues",
                    "ERROR: [Instagram] DgSRbR7tcq-: Unable to download JSON metadata: HTTP Error 401: Unauthorized",
                    "ERROR: [Instagram] DgSRbR7tcq-: The webpage request was redirected to the login page. You have "
                    "exceeded the rate-limit for accessing posts anonymously"):
            msg = pipeline._friendly(Exception(raw), self.IG)
            self.assertIn("Instagram cookies", msg, raw)
            self.assertNotIn("please report", msg)
            self.assertNotIn("ERROR", msg)
            self.assertTrue(pipeline._retryable(msg))

    def test_others(self):
        msg = pipeline._friendly(Exception("ERROR: [generic] x: Unable to download webpage: <urlopen error [Errno -3] "
                                           "Temporary failure in name resolution>"), "https://www.example.com/v")
        self.assertTrue(msg.startswith("Couldn't open example.com just now."), msg)
        self.assertIn("name resolution", msg)                  # the real reason is shown
        self.assertTrue(pipeline._retryable(msg))
        self.assertIn("YouTube cookies", pipeline._friendly(Exception("Sign in to confirm you're not a bot"),
                                                            "https://youtu.be/abc"))
        nf = pipeline._friendly(Exception("ERROR: [generic] HTTP Error 404: Not Found"), "https://a.com/v")
        self.assertEqual(nf, "That page or video doesn't exist (any more).")
        self.assertFalse(pipeline._retryable(nf))
        self.assertEqual(pipeline._site("https://m.facebook.com/x"), "Facebook")

    @unittest.skipUnless(HAVE_YTDLP, "needs yt-dlp")
    def test_retry_once(self):
        import contextlib
        import io
        import socket
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()                                               # nothing listens there: "connection refused"
        pipeline.RETRY_WAIT, wait = 0, pipeline.RETRY_WAIT
        log = io.StringIO()
        try:
            with contextlib.redirect_stdout(log), self.assertRaises(pipeline.VideoError) as e:
                pipeline.fetch(f"http://127.0.0.1:{port}/v.mp4", tempfile.mkdtemp())
        finally:
            pipeline.RETRY_WAIT = wait
        self.assertIn("Couldn't open 127.0.0.1", str(e.exception))
        self.assertIn("try 1", log.getvalue())
        self.assertIn("try 2", log.getvalue())                  # tried twice, both logged


class FrameTimes(unittest.TestCase):
    def test_scenes_and_fill(self):
        t = pipeline.choose_times([4.0, 4.5, 8.0], 12.0)
        self.assertEqual(t, [1.0, 2.7, 4.4, 6.4, 8.4, 10.2])  # 4.5 is too close to 4.0; a picture every ~3 s
        reel = pipeline.choose_times([], 30)                   # a 30-second reel in one shot: every 3 s
        self.assertEqual(len(reel), 10)
        self.assertTrue(all(b - a <= 3.01 for a, b in zip(reel, reel[1:])))
        cuts = pipeline.choose_times([2.0, 3.2, 4.1, 5.5], 8)  # cuts a second apart are kept; 3.2 is under 1 s after 2.4
        self.assertEqual(cuts, [1.0, 2.4, 4.5, 5.9])
        long = pipeline.choose_times([], 600)                  # a long shot still gets pictures every 50 s
        self.assertGreaterEqual(len(long), 10)
        self.assertTrue(all(b - a <= 50.01 for a, b in zip(long, long[1:])))
        many = pipeline.choose_times([i * 3.0 for i in range(1, 400)], 1200)
        self.assertEqual(len(many), pipeline.MAX_FRAMES)
        self.assertEqual(pipeline.choose_times([], 0), [0.0])


@unittest.skipUnless(shutil.which("ffmpeg") and HAVE_YTDLP, "needs ffmpeg and yt-dlp")
class RealVideo(unittest.TestCase):
    def test_download_frames_transcript(self):
        import testvideo
        srv, url = testvideo.serve()
        try:
            work = Path(tempfile.mkdtemp())
            steps = []
            got = pipeline.fetch(url, work / "download", progress=steps.append)
            self.assertTrue(got["video"].exists())
            self.assertAlmostEqual(got["info"]["duration"] or pipeline.probe_duration(got["video"]), 12, delta=1)
            fr = pipeline.frames(got["video"], work, steps.append)
            # red, the test card (it moves, so twice), blue; the repeats of the still red and blue are dropped
            self.assertEqual([(f["id"], f["t"]) for f in fr], [("F1", 1.0), ("F2", 4.4), ("F3", 6.4), ("F4", 8.4)])
            self.assertEqual(len(list((work / "frames").glob("*.jpg"))), 4)
            self.assertTrue(all((work / "frames" / f["file"]).stat().st_size > 500 for f in fr))
            self.assertIn("Reading the link", steps)
            tr = pipeline.transcript({**got, "subs": None})
            self.assertIn(tr["source"], ("none", "speech-to-text"))
            with self.assertRaises(pipeline.VideoError) as e:
                pipeline.fetch(url, work / "d2", max_minutes=0.1)
            self.assertIn("long", str(e.exception))
        finally:
            srv.shutdown()


if __name__ == "__main__":
    unittest.main()
