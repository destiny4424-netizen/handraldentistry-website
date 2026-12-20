"""Editing and deleting the Backtest tab's strategies (btconfig.py and server.bt_change).
    cd _options && python3 -m unittest discover tests
"""
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import btconfig  # noqa: E402
import daysetup  # noqa: E402
import ema5  # noqa: E402
import videotest  # noqa: E402


class Params(unittest.TestCase):
    def test_every_param_exists_and_its_default_is_inside_its_limits(self):
        for st in btconfig.STRATEGIES:
            base = btconfig.defaults(st["id"])
            for p in st["params"]:
                self.assertTrue(p["min"] <= base[p["key"]] <= p["max"], (st["id"], p["key"], base[p["key"]]))

    def test_times_are_shown_as_the_candle_close(self):
        self.assertEqual(btconfig.defaults("ds")["LAST_ENTRY"], 14 * 60 + 30)        # module: the 14:25 candle
        self.assertEqual(btconfig.defaults("em")["LAST_ENTRY"], 14 * 60 + 55)        # ema5: shift 0

    def test_clean(self):
        kept, err = btconfig.clean("vt", {"STOP": "40", "MAX_TRADES": 2, "BOGUS": 1})
        self.assertEqual((kept, err), ({"STOP": 40.0}, []))                         # the unchanged default is dropped
        _, err = btconfig.clean("vt", {"STOP": 1})
        self.assertIn("between 5 and 300", err[0])
        _, err = btconfig.clean("ds", {"LAST_ENTRY": 300})
        self.assertIn("between 09:30 and 15:05", err[0])
        _, err = btconfig.clean("em", {"T1": 3})
        self.assertEqual(err, ["Target 1 and target 2 must differ."])
        self.assertEqual(btconfig.clean("ds", {"MAX_TRADES": 2.6})[0], {"MAX_TRADES": 3})
        self.assertEqual(btconfig.clean("nope", {})[1], ["Unknown strategy."])

    def test_an_edited_run_uses_a_private_copy(self):
        self.assertIs(btconfig.module("ds", {}), daysetup)
        m = btconfig.module("ds", {"LAST_ENTRY": 13 * 60, "STOP_WIDTHS": 0.5})
        self.assertIsNot(m, daysetup)
        self.assertEqual((m.LAST_ENTRY, m.STOP_WIDTHS), (12 * 60 + 55, 0.5))
        self.assertEqual((daysetup.LAST_ENTRY, daysetup.STOP_WIDTHS), (14 * 60 + 25, 1.0))   # the live module: untouched
        v = btconfig.module("vt", {"STOP": 40})
        self.assertEqual((v.STOP, v.TARGETS, videotest.STOP), (40, (80, 60), 30.0))

    def test_edits_change_the_result(self):
        days = videotest.demo_days(140)
        a = ema5.run(days, 75, 120)
        b = btconfig.module("em", {"T1": 1.0, "MAX_TRADES": 1}).run(days, 75, 120)
        self.assertNotEqual(a["rows"][0]["trades"], b["rows"][0]["trades"])
        self.assertIn("target 1×", b["rows"][0]["name"])
        self.assertEqual(btconfig.describe("em", {"T1": 1.0}), ["Target 1 (× the risk): 1 (was 2)"])
        self.assertEqual(btconfig.describe("ds", {"LAST_ENTRY": 780}), ["Last entry (candle closing at): 13:00 (was 14:30)"])


class ServerSide(unittest.TestCase):
    def test_save_delete_restore(self):
        tmp = tempfile.mkdtemp()
        os.environ.update(OPT_DATA_DIR=tmp, OPT_SHARED_SETTINGS=os.path.join(tmp, "none.json"))
        sys.modules.pop("server", None)
        import server as s
        code, out = s.bt_change({"id": "em", "action": "save", "params": {"T1": 1.5, "PERIOD": 9}})
        self.assertEqual(code, 200)
        em = next(x for x in out["strategies"] if x["id"] == "em")
        self.assertEqual({p["key"]: p["value"] for p in em["params"]}["T1"], 1.5)
        mod, edits = s.bt_mod("em")
        self.assertEqual((mod.T1, mod.PERIOD, len(edits)), (1.5, 9, 2))
        code, out = s.bt_change({"id": "em", "action": "save", "params": {"T1": 99}})
        self.assertEqual(code, 400)
        s.em_file("NIFTY").write_text(json.dumps({"rows": []}))                   # a saved result
        s.EM["NIFTY"]["report"] = {"rows": []}
        code, out = s.bt_change({"id": "em", "action": "delete"})
        self.assertEqual(code, 200)
        self.assertTrue(next(x for x in out["strategies"] if x["id"] == "em")["hidden"])
        self.assertFalse(s.em_file("NIFTY").exists())
        self.assertIsNone(s.EM["NIFTY"]["report"])
        self.assertEqual(s.bt_mod("em")[1], [])                                    # its edits went with it
        code, out = s.bt_change({"id": "em", "action": "restore"})
        self.assertFalse(next(x for x in out["strategies"] if x["id"] == "em")["hidden"])
        s.EM["NIFTY"]["running"] = True
        self.assertEqual(s.bt_change({"id": "em", "action": "delete"})[0], 409)   # not while its test runs
        s.EM["NIFTY"]["running"] = False
        self.assertEqual(s.bt_change({"id": "x", "action": "delete"})[0], 400)


if __name__ == "__main__":
    unittest.main()
