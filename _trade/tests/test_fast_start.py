"""Start-up uses the saved instrument list even when it's old, so the server answers within the updater's health
check (21 Dec 2026: Monday's first start spent its 20 seconds downloading the list and the update was rolled back).
    cd _trade && python3 -m unittest discover tests
"""
import os
import shutil
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import instruments                                       # noqa: E402

CSV = ("SEM_EXM_EXCH_ID,SEM_SEGMENT,SEM_SMST_SECURITY_ID,SEM_INSTRUMENT_NAME,SEM_EXPIRY_CODE,SEM_TRADING_SYMBOL,"
       "SEM_LOT_UNITS,SEM_CUSTOM_SYMBOL,SEM_EXPIRY_DATE,SEM_STRIKE_PRICE,SEM_OPTION_TYPE,SEM_TICK_SIZE,"
       "SEM_EXPIRY_FLAG,SEM_EXCH_INSTRUMENT_TYPE,SEM_SERIES,SM_SYMBOL_NAME\n"
       "NSE,E,2885,EQUITY,0,RELIANCE,1,Reliance Industries,,0,,0.05,NA,ES,EQ,RELIANCE INDUSTRIES LTD\n")


class FastStart(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.inst = instruments.Instruments(self.d, url="http://127.0.0.1:1/never.csv")
        with open(self.inst.cache, "w") as f:
            f.write(CSV)
        old = time.time() - 3 * 86400                      # three days old: normally downloaded again first
        os.utime(self.inst.cache, (old, old))

    def tearDown(self):
        shutil.rmtree(self.d)

    def test_stale_ok_uses_the_saved_list_without_downloading(self):
        calls = []
        real = instruments.urllib.request.urlopen
        instruments.urllib.request.urlopen = lambda *a, **k: calls.append(a) or real(*a, **k)
        try:
            self.assertTrue(self.inst.load(stale_ok=True))
        finally:
            instruments.urllib.request.urlopen = real
        self.assertEqual(calls, [])
        self.assertTrue(self.inst.by_key)

    def test_normal_load_still_tries_to_download_an_old_list(self):
        calls = []
        real = instruments.urllib.request.urlopen
        instruments.urllib.request.urlopen = lambda *a, **k: calls.append(a) or real(*a, **k)
        try:
            self.inst.load()
        finally:
            instruments.urllib.request.urlopen = real
        self.assertEqual(len(calls), 1)


if __name__ == "__main__":
    unittest.main()
