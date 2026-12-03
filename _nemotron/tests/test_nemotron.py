import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import demo  # noqa: E402
import fakenvidia  # noqa: E402
import nemotron  # noqa: E402
import scan  # noqa: E402


def picks():
    return scan.rank([scan.swing(s, demo.daily(s)) for s in demo.SYMBOLS], 3)


class Parse(unittest.TestCase):
    def test_think_fences_and_cleanup(self):
        text = '<think>hmm {not json}</think>```json\n{"market":"ok","picks":[' \
               '{"sym":"sbin","verdict":"take","confidence":9,"why":"w","risk":"r"},' \
               '{"sym":"SBIN","verdict":"SKIP"},{"sym":"FAKE","verdict":"TAKE"},' \
               '{"sym":"TCS","verdict":"maybe","confidence":"x"}]}\n```'
        d = nemotron.parse(text, ["SBIN", "TCS"])
        self.assertEqual(d["market"], "ok")
        self.assertEqual(d["picks"]["SBIN"], {"verdict": "TAKE", "confidence": 5, "why": "w", "risk": "r"})
        self.assertEqual(d["picks"]["TCS"]["verdict"], "WATCH")
        self.assertEqual(d["picks"]["TCS"]["confidence"], 3)
        self.assertNotIn("FAKE", d["picks"])

    def test_cut_off_thinking_and_garbage(self):
        d = nemotron.parse('still thinking</think>{"market":"m","picks":[]}', ["A"])
        self.assertEqual(d["market"], "m")
        for bad in ("no json here", "{broken", "<think>{\"a\":1}</think>"):
            with self.assertRaises(nemotron.NemotronError):
                nemotron.parse(bad, ["A"])

    def test_messages_hold_only_the_numbers(self):
        ps = picks()
        m = nemotron.messages("swing", ps)
        self.assertIn("SWING", m[0]["content"])
        rows = json.loads(m[1]["content"].split("\n", 1)[1])
        self.assertEqual([r["sym"] for r in rows], [p["sym"] for p in ps])
        self.assertIn("rsi", rows[0])
        self.assertNotIn("reasons", rows[0])


class Api(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv, cls.url = fakenvidia.start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def test_review_through_the_api(self):
        ps = picks()
        r, used = nemotron.review("good-key", "nvidia/test-model", "swing", ps, self.url)
        self.assertEqual(used, "nvidia/test-model")
        self.assertEqual(r["market"], "Longs lead.")
        self.assertEqual(set(r["picks"]), {p["sym"] for p in ps})
        self.assertEqual(r["picks"][ps[0]["sym"]]["verdict"], "TAKE")
        self.assertEqual(r["picks"][ps[2]["sym"]]["verdict"], "SKIP")
        req = fakenvidia.SEEN[-1]
        self.assertEqual(req["path"], "/v1/chat/completions")
        self.assertEqual(req["body"]["model"], "nvidia/test-model")

    def test_bad_key(self):
        with self.assertRaisesRegex(nemotron.NemotronError, "rejected the API key"):
            nemotron.review("bad", "nvidia/test-model", "swing", picks(), self.url)

    def test_empty_list_needs_no_call(self):
        n = len(fakenvidia.SEEN)
        self.assertEqual(nemotron.review("good-key", "m", "swing", [], self.url)[0]["picks"], {})
        self.assertEqual(len(fakenvidia.SEEN), n)

    def test_404_moves_to_a_model_the_key_can_use(self):
        r, used = nemotron.review("good-key", "nvidia/nemotron-3-super-120b-a12b", "swing", picks(), self.url)
        self.assertEqual(used, "nvidia/nemotron-3-nano-30b-a3b")
        self.assertEqual(r["market"], "Longs lead.")
        tried = [s["body"]["model"] for s in fakenvidia.SEEN if s["path"].endswith("/chat/completions")]
        self.assertNotIn("nvidia/nv-embedqa-e5-v5", tried)

    def test_404_everywhere_says_what_was_tried(self):
        old = set(fakenvidia.SERVED)
        fakenvidia.SERVED.clear()
        try:
            with self.assertRaisesRegex(nemotron.NemotronError, "Also tried: nvidia/nemotron-3-nano-30b-a3b"):
                nemotron.review("good-key", "nvidia/nemotron-3-super-120b-a12b", "swing", picks(), self.url)
        finally:
            fakenvidia.SERVED.update(old)

    def test_candidates(self):
        c = nemotron.candidates("nvidia/nemotron-3-super-120b-a12b",
                                ["nvidia/nemotron-3-nano-30b-a3b", "nvidia/new-nemotron-x", "nvidia/nemotron-embed-1b"])
        self.assertEqual(c, ["nvidia/nemotron-3-nano-30b-a3b", "nvidia/new-nemotron-x"])
        self.assertEqual(nemotron.candidates("a", [])[0], nemotron.FALLBACKS[0])   # no list: try the known ones

    def test_demo_review(self):
        ps = picks()
        r = nemotron.demo_review("swing", ps)
        self.assertEqual(set(r["picks"]), {p["sym"] for p in ps})
        self.assertTrue(all(v["verdict"] in nemotron.VERDICTS for v in r["picks"].values()))


if __name__ == "__main__":
    unittest.main()
