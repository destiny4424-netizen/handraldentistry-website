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


class FrameTimes(unittest.TestCase):
    def test_scenes_and_fill(self):
        t = pipeline.choose_times([4.0, 4.5, 8.0], 12.0)
        self.assertEqual(t, [1.0, 4.4, 8.4])                 # 4.5 is too close to 4.0
        long = pipeline.choose_times([], 600)                # a long shot still gets pictures every 50 s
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
            self.assertEqual(len(fr), 3, fr)                 # red, test card, blue
            self.assertEqual([f["id"] for f in fr], ["F1", "F2", "F3"])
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
