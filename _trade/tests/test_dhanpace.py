"""The Dhan speed limit shared by the scanner and the Trading Desk (dhanpace.py).
    cd _trade && python3 -m unittest discover tests
"""
import filecmp
import os
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

import dhanpace                                          # noqa: E402

TWO_APPS = r"""
import sys, time
sys.path.insert(0, sys.argv[1])
import dhanpace
dhanpace.DIR = sys.argv[2]
for _ in range(6):
    dhanpace.wait("/charts/intraday")
    print(time.time(), flush=True)
"""


class Pace(unittest.TestCase):
    def setUp(self):
        self.old = dhanpace.DIR
        dhanpace.DIR = tempfile.mkdtemp()

    def tearDown(self):
        dhanpace.DIR = self.old

    def test_groups(self):
        self.assertEqual(dhanpace.group_of("/charts/historical"), "data")
        self.assertEqual(dhanpace.group_of("/optionchain"), "chain")
        self.assertEqual(dhanpace.group_of("/marketfeed/ltp"), "quote")
        self.assertIsNone(dhanpace.group_of("/orders"))          # orders are never held back

    def test_two_apps_share_one_limit(self):
        """Two processes (as the scanner and the Desk) asking at full speed: together at most ~4.5 a second."""
        procs = [subprocess.Popen([sys.executable, "-c", TWO_APPS, ROOT, dhanpace.DIR], stdout=subprocess.PIPE, text=True)
                 for _ in range(2)]
        times = sorted(float(t) for p in procs for t in p.communicate(timeout=30)[0].split())
        self.assertEqual(len(times), 12)
        gaps = [b - a for a, b in zip(times, times[1:])]
        self.assertGreater(min(gaps), dhanpace.GAPS["data"] - 0.03)

    def test_penalty_holds_everyone(self):
        dhanpace.penalty("/charts/intraday", 0.6)
        t = time.time()
        dhanpace.wait("/charts/intraday")
        self.assertGreater(time.time() - t, 0.5)
        t = time.time()
        dhanpace.wait("/orders")
        self.assertLess(time.time() - t, 0.05)

    def test_same_file_in_both_apps(self):
        self.assertTrue(filecmp.cmp(os.path.join(ROOT, "dhanpace.py"),
                                    os.path.join(os.path.dirname(ROOT), "_scanner", "dhanpace.py"), shallow=False),
                        "_trade/dhanpace.py and _scanner/dhanpace.py must stay identical")


if __name__ == "__main__":
    unittest.main()
