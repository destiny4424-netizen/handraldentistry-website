"""keep_imports in every app's updater: puts back web addresses cut out of Caddy's main file (5 Dec 2026).
Runs the real bash function from each update.sh against a made-up /etc/caddy with stand-in caddy and systemctl.
    cd _trade && python3 -m unittest discover tests
"""
import os
import re
import shutil
import subprocess
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
UPDATERS = ["_books/deploy/update.sh", "_clinic/deploy/update.sh", "_longterm/deploy/update.sh",
            "_nemotron/deploy/update.sh", "_options/deploy/update.sh", "_scanner/deploy/update.sh",
            "_trade/deploy/update.sh", "_trade/deploy/zerodha/update.sh"]
APPS = ["meridian-trade", "handral-books", "orderblock-scanner", "long-term-picks"]


def read(p):
    with open(p) as f:
        return f.read()


def function(path):
    s = read(os.path.join(ROOT, path))
    m = re.search(r"^keep_imports\(\) \{\n.*?^\}\n", s, re.M | re.S)
    return m.group(0) if m else None


class KeepImports(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.dir = os.path.join(self.tmp, "caddy")
        self.bin = os.path.join(self.tmp, "bin")
        os.makedirs(self.dir)
        os.makedirs(self.bin)
        for a in APPS:
            open(os.path.join(self.dir, a + ".caddy"), "w").write(f"{a}.example {{\n\treverse_proxy 127.0.0.1:1\n}}\n")
        self.calls = os.path.join(self.tmp, "calls")
        # caddy validate fails when the main file holds BROKEN; systemctl just records what it was asked
        open(os.path.join(self.bin, "caddy"), "w").write(
            f'#!/bin/sh\necho "caddy $*" >> {self.calls}\ngrep -q BROKEN "$3" && exit 1\nexit 0\n')
        open(os.path.join(self.bin, "systemctl"), "w").write(f'#!/bin/sh\necho "systemctl $*" >> {self.calls}\n')
        for b in ("caddy", "systemctl"):
            os.chmod(os.path.join(self.bin, b), 0o755)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def run_fn(self, path):
        script = 'log() { echo "$*"; }\n' + function(path) + "keep_imports\n"
        env = dict(os.environ, PATH=self.bin + ":" + os.environ["PATH"], CADDY_DIR=self.dir,
                   CADDY_LOCK=os.path.join(self.tmp, "lock"))
        return subprocess.run(["bash", "-c", script], env=env, capture_output=True, text=True, timeout=20)

    def main_file(self, text=None):
        p = os.path.join(self.dir, "Caddyfile")
        if text is not None:
            open(p, "w").write(text)
        return read(p)

    def calls_made(self):
        return read(self.calls) if os.path.exists(self.calls) else ""

    def test_every_updater_has_the_same_repair(self):
        fns = {p: function(p) for p in UPDATERS}
        self.assertTrue(all(fns.values()), [p for p, f in fns.items() if not f])
        self.assertEqual(len(set(fns.values())), 1)
        for p in UPDATERS:
            s = read(os.path.join(ROOT, p))
            self.assertRegex(s, r"\n\s*keep_imports\n\s*watchdog\n", p)          # called on every run

    def test_puts_back_what_was_cut_out(self):
        for p in UPDATERS:
            with self.subTest(p):
                self.main_file("bot.example.com {\n\treverse_proxy localhost:8080\n}\n\nimport %s/long-term-picks.caddy\n" % self.dir)
                if os.path.exists(self.calls):
                    os.remove(self.calls)
                r = self.run_fn(p)
                cf = self.main_file()
                for a in APPS:
                    self.assertEqual(cf.count(f"import {self.dir}/{a}.caddy"), 1, a)   # each once, none twice
                self.assertIn("bot.example.com", cf)                                  # the other site is kept
                self.assertIn("systemctl reload caddy", self.calls_made())
                self.assertIn("put back", r.stdout)

    def test_nothing_to_do_means_no_reload(self):
        self.main_file("".join(f"import {self.dir}/{a}.caddy\n" for a in APPS))
        before = self.main_file()
        self.run_fn(UPDATERS[0])
        self.assertEqual(self.main_file(), before)
        self.assertEqual(self.calls_made(), "")

    def test_invalid_result_is_undone(self):
        self.main_file("BROKEN site {\n}\n")
        r = self.run_fn(UPDATERS[-1])
        self.assertEqual(self.main_file(), "BROKEN site {\n}\n")                    # left as it was
        self.assertNotIn("reload", self.calls_made())
        self.assertIn("not valid", r.stdout)

    def test_no_caddy_on_the_machine_does_nothing(self):
        os.remove(os.path.join(self.dir, "Caddyfile")) if os.path.exists(os.path.join(self.dir, "Caddyfile")) else None
        r = self.run_fn(UPDATERS[0])
        self.assertEqual(r.returncode, 0)


if __name__ == "__main__":
    unittest.main()
