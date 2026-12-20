"""The Claude request and reply handling, against the pretend Claude API; and the plain report."""
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
import analyse  # noqa: E402
import fakeclaude  # noqa: E402

JPEG = bytes.fromhex("ffd8ffe000104a46494600010100000100010000ffd9")
INFO = {"title": "Test", "duration": 12, "description": "A test", "webpage_url": "https://example.com/v"}
TR = {"segments": [{"start": 0.5, "end": 3, "text": "ನಮಸ್ಕಾರ"}, {"start": 5, "end": 8, "text": "ಎರಡನೇ ಭಾಗ"}],
      "language": "kn", "source": "speech-to-text"}

try:
    import anthropic  # noqa: F401
    HAVE_SDK = True
except ImportError:
    HAVE_SDK = False


def frames_dir():
    d = Path(tempfile.mkdtemp())
    for i in (1, 2):
        (d / f"f00{i}.jpg").write_bytes(JPEG)
    return d, [{"id": "F1", "t": 1.0, "file": "f001.jpg"}, {"id": "F2", "t": 4.4, "file": "f002.jpg"}]


@unittest.skipUnless(HAVE_SDK, "needs the anthropic package")
class Claude(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv, cls.url = fakeclaude.start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def test_report(self):
        d, frames = frames_dir()
        rep = analyse.with_claude("good-key", INFO, TR, frames, d, language="Hindi", base_url=self.url)
        req = fakeclaude.LAST["req"]
        self.assertEqual(req["model"], "claude-opus-5-5")
        self.assertTrue(req["stream"])
        self.assertEqual(req["fallbacks"], "default")
        self.assertIn("server-side-fallback-2026-07-01", fakeclaude.LAST["headers"]["anthropic-beta"])
        self.assertEqual(req["output_config"]["effort"], "medium")
        self.assertEqual(req["output_config"]["format"]["type"], "json_schema")
        self.assertIn("Hindi", req["system"])
        self.assertIn("short video", req["system"])                      # 12 seconds: scene by scene
        content = req["messages"][0]["content"]
        self.assertEqual(sum(1 for b in content if b["type"] == "image"), 2)
        self.assertIn("[0:00] ನಮಸ್ಕಾರ", content[0]["text"])
        self.assertEqual(rep["title"], "Coloured test card")
        self.assertEqual([[f["id"] for f in s["frames"]] for s in rep["sections"]], [["F1"], ["F2"]])  # F99 dropped
        self.assertTrue(rep["by"].startswith("Claude"))

    def test_bad_key(self):
        d, frames = frames_dir()
        with self.assertRaises(analyse.AnalyseError) as e:
            analyse.with_claude("bad", INFO, TR, frames, d, base_url=self.url)
        self.assertIn("key", str(e.exception))


class Prompt(unittest.TestCase):
    def test_short_and_long(self):
        self.assertIn("(0-4)", analyse.system_prompt({"duration": 45}, "English"))
        long = analyse.system_prompt({"duration": 1200}, "Kannada")
        self.assertIn("1-3 minutes", long)
        self.assertIn("in Kannada", long)
        self.assertNotIn("{", long)


class Plain(unittest.TestCase):
    def test_plain(self):
        _, frames = frames_dir()
        rep = analyse.plain(INFO, TR, frames)
        self.assertEqual(len(rep["sections"]), 2)
        self.assertEqual(rep["sections"][0]["text"], "ನಮಸ್ಕಾರ")
        self.assertEqual(rep["sections"][1]["text"], "ಎರಡನೇ ಭಾಗ")
        self.assertEqual(rep["sections"][1]["frames"][0]["id"], "F2")
        self.assertEqual(len(analyse.plain(INFO, {"segments": []}, [])["sections"]), 1)


if __name__ == "__main__":
    unittest.main()


VIDEOS = [{"n": 1, "title": "Entry rules", "duration": 300, "frames": [{"id": "F1", "t": 3, "file": "f001.jpg"}],
           "report": {"summary": "Buy the retest.", "key_points": ["Wait for the close."],
                      "sections": [{"start": 0, "heading": "Setup", "text": "Mark the level.",
                                    "frames": [{"id": "F1", "caption": "The level"}]}], "on_screen_text": ["RSI 14"]}},
          {"n": 2, "title": "Exits", "duration": 200, "frames": [],
           "report": {"summary": "Exit at 2R.", "key_points": [], "sections": [], "on_screen_text": []}}]


class Guide(unittest.TestCase):
    def test_content(self):
        text = analyse.guide_content("Course", VIDEOS)[0]["text"]
        for want in ("Playlist: Course", "=== V1: Entry rules (5:00) ===", "Pictures: V1-F1: The level",
                     "Text on screen: RSI 14", "=== V2: Exits", "Summary: Exit at 2R."):
            self.assertIn(want, text)
        short = analyse.guide_content("Course", VIDEOS, limit=150)[0]["text"]
        self.assertNotIn("Mark the level", short)                 # too long: summaries only
        self.assertIn("Buy the retest", short)

    def test_clean(self):
        g = {"sections": [{"heading": "a", "text": "", "videos": [1, 7],
                           "frames": [{"ref": "v1:f1", "caption": "x"}, {"ref": "V1-F1", "caption": "again"},
                                      {"ref": "V3-F1", "caption": "made up"}]}]}
        s = analyse.clean_guide(g, {"V1-F1"}, {1, 2})["sections"][0]
        self.assertEqual((s["videos"], s["frames"]), ([1], [{"ref": "V1-F1", "caption": "x"}]))

    def test_plain(self):
        g = analyse.plain_guide("Course", VIDEOS)
        self.assertEqual([s["heading"] for s in g["sections"]], ["V1: Entry rules", "V2: Exits"])
        self.assertIn("• Wait for the close.", g["sections"][0]["text"])

    @unittest.skipUnless(HAVE_SDK, "needs the anthropic package")
    def test_with_claude(self):
        srv, url = fakeclaude.start()
        try:
            g = analyse.guide_with_claude("good-key", "Course", VIDEOS, language="Hindi", base_url=url)
        finally:
            srv.shutdown()
        req = fakeclaude.LAST["req"]
        self.assertIn("Hindi", req["system"])
        self.assertEqual(req["max_tokens"], analyse.GUIDE_MAX_TOKENS)
        self.assertEqual(g["sections"][0]["frames"], [{"ref": "V1-F1", "caption": "Picture V1-F1"}])
        self.assertEqual(g["sections"][0]["videos"], [1, 2])
        self.assertTrue(g["by"].startswith("Claude"))
