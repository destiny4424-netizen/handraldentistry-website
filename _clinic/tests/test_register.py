"""Reading a register page: what the server makes of Claude's answer."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import server  # noqa: E402


class ReadEntries(unittest.TestCase):
    def test_whole_list(self):
        self.assertEqual(server.read_entries('```json\n[{"name":"A","due":500},{"name":"B [x] {y}"}]\n```'), [{"name": "A", "due": 500}, {"name": "B [x] {y}"}])

    def test_cut_off_list_keeps_what_came_before(self):
        self.assertEqual(server.read_entries('[{"name":"A"},{"name":"B"},{"name":"C","pho'), [{"name": "A"}, {"name": "B"}])

    def test_nothing(self):
        for t in ("", "I can't read this page.", "[]"):
            self.assertEqual(server.read_entries(t), [])

    def test_prompt_fills_in(self):
        self.assertIn("Known patients: Asha", server.AI_PROMPT.format(today="2026-01-01", names="Asha"))


if __name__ == "__main__":
    unittest.main()
