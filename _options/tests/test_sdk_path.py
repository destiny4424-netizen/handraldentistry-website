"""Where the anthropic package is found: this app's folder, else Video Notes' folder, ahead of system copies."""
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SNIP = """
import sys; sys.path.insert(0, %r)
import pdfread
try:
    a = pdfread._sdk(); print("OK", a.WHO)
except pdfread.ReadError as e:
    print("ERR", e)
"""


def venv(root, who=None, broken=False):
    sp = os.path.join(root, "lib", "python3.99", "site-packages")
    os.makedirs(os.path.join(sp, "anthropic"))
    with open(os.path.join(sp, "anthropic", "__init__.py"), "w") as f:
        f.write("import helper_mod\nWHO = helper_mod.WHO\n" if not broken else "raise ImportError('half made')\n")
    if who:
        with open(os.path.join(sp, "helper_mod.py"), "w") as f:
            f.write(f"WHO = {who!r}\n")
    return root


class SdkPath(unittest.TestCase):
    def run_with(self, first, second, shadow=None):
        env = dict(os.environ, OPT_PYLIB_VENV=first, OPT_PYLIB_VENV2=second)
        if shadow:                                        # an older copy of a dependency on the normal path
            env["PYTHONPATH"] = shadow
        # -S: no site-packages, so an anthropic installed in this machine's Python doesn't hide the folders
        out = subprocess.run([sys.executable, "-S", "-c", SNIP % HERE], env=env, capture_output=True, text=True)
        return out.stdout.strip() + out.stderr.strip()

    def test_video_notes_folder_used_when_own_is_missing(self):
        with tempfile.TemporaryDirectory() as t:
            out = self.run_with(os.path.join(t, "none"), venv(os.path.join(t, "vn"), "video-notes"))
            self.assertEqual(out, "OK video-notes")

    def test_own_folder_first(self):
        with tempfile.TemporaryDirectory() as t:
            out = self.run_with(venv(os.path.join(t, "own"), "own"), venv(os.path.join(t, "vn"), "video-notes"))
            self.assertEqual(out, "OK own")

    def test_half_made_folder_skipped(self):
        with tempfile.TemporaryDirectory() as t:
            out = self.run_with(venv(os.path.join(t, "own"), broken=True), venv(os.path.join(t, "vn"), "video-notes"))
            self.assertEqual(out, "OK video-notes")

    def test_folder_beats_older_system_copy(self):
        with tempfile.TemporaryDirectory() as t:
            old = os.path.join(t, "system"); os.makedirs(old)
            with open(os.path.join(old, "helper_mod.py"), "w") as f:
                f.write("WHO = 'old system copy'\n")
            out = self.run_with(venv(os.path.join(t, "own"), "own"), os.path.join(t, "none"), shadow=old)
            self.assertEqual(out, "OK own")

    def test_nothing_says_why(self):
        with tempfile.TemporaryDirectory() as t:
            out = self.run_with(venv(os.path.join(t, "own"), broken=True), os.path.join(t, "none"))
            self.assertTrue(out.startswith("ERR The Claude package isn't installed"), out)
            self.assertIn("half made", out)


if __name__ == "__main__":
    unittest.main()
