"""Liquidity sweep + order flow (flowsweep.py): the levels, the sweep rules, entry / stop / target, the live desk.
    cd _options && python3 -m unittest discover tests
"""
import json
import os
import sys
import tempfile
import unittest
from datetime import date

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import flowsweep as fs  # noqa: E402
import orderflow  # noqa: E402

OPEN = 9 * 60 + 15
TODAY = date(2026, 12, 9)
SPEC = fs.SPEC["NIFTY"]


def c5(t, o, h, l, c, delta=0, vol=1000, rows=None):
    return {"t": t, "at": fs.hhmm(t), "o": o, "h": h, "l": l, "c": c, "delta": delta, "vol": vol, "rows": rows or []}


def flat(n, start=OPEN, px=25000.0, rng=4.0):
    """n quiet 5-min candles from `start`, all inside px ± rng."""
    return [c5(start + 5 * i, px, px + rng, px - rng, px, delta=0) for i in range(n)]


def minutes(path, start):
    """1-minute candles from `start`: path = [(h, l)] in order."""
    return [{"t": start + i, "o": (h + l) / 2, "h": h, "l": l, "c": (h + l) / 2} for i, (h, l) in enumerate(path)]


class Levels(unittest.TestCase):
    def test_prev_levels_from_yesterdays_file(self):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "NIFTY-2026-12-08.json"), "w") as fh:
                json.dump({"bars": {"555": {"h": 25100, "l": 25010}, "556": {"h": 25120, "l": 25000}}}, fh)
            with open(os.path.join(d, "NIFTY-2026-12-09.json"), "w") as fh:    # today's own file is not yesterday
                json.dump({"bars": {"555": {"h": 99999, "l": 1}}}, fh)
            self.assertEqual(fs.prev_levels(d, "NIFTY", "2026-12-09"), {"high": 25120, "low": 25000})
            self.assertIsNone(fs.prev_levels(d, "BANKNIFTY", "2026-12-09"))
        self.assertIsNone(fs.prev_levels(None, "NIFTY", "2026-12-09"))


class Scan(unittest.TestCase):
    def day(self, sweep):
        """Opening range 24996..25004 (9:15-9:25), quiet 9:30-9:40, then `sweep` at 9:45."""
        return flat(6) + [sweep]

    def test_long_on_sweep_of_the_opening_range_low(self):
        cs = self.day(c5(OPEN + 30, 25000, 25003, 24985, 25001, delta=300, vol=1200))
        tr = fs.scan(cs, [], None, SPEC)
        self.assertEqual(len(tr), 1)
        t = tr[0]
        self.assertEqual((t["side"], t["kind"], t["in"]), (1, "orl", "09:50"))
        self.assertEqual(t["entry"], 25001)
        self.assertEqual(t["stop"], 24985 - SPEC["buffer"])
        self.assertEqual(t["target"], 25001 + 2 * (25001 - 24980))
        self.assertEqual(t["why"], "open")

    def test_short_on_sweep_of_yesterdays_high(self):
        cs = flat(6, px=25088) + [c5(OPEN + 30, 25088, 25110, 25085, 25090, delta=-250, vol=1000)]
        tr = fs.scan(cs, [], {"high": 25100, "low": 24800}, SPEC)
        self.assertEqual([(t["side"], t["kind"]) for t in tr], [(-1, "pdh")])
        self.assertEqual(tr[0]["stop"], 25110 + SPEC["buffer"])
        self.assertEqual(tr[0]["target"], 25090 - 2 * 25)

    def test_no_trade_without_the_order_flow(self):
        sweep = c5(OPEN + 30, 25000, 25003, 24985, 25001, delta=-50, vol=1200)        # sellers still winning
        self.assertEqual(fs.scan(self.day(sweep), [], None, SPEC), [])
        weak = c5(OPEN + 30, 25000, 25003, 24985, 25001, delta=50, vol=1200)          # buyers, but only 4% of volume
        self.assertEqual(fs.scan(self.day(weak), [], None, SPEC), [])
        absorbed = dict(weak, rows=[{"p": 24986, "buy": 30, "sell": 2, "bi": True, "si": False}])  # ▲ at the low
        self.assertEqual(len(fs.scan(self.day(absorbed), [], None, SPEC)), 1)

    def test_no_trade_when_it_closes_beyond_the_level_or_weakly(self):
        through = c5(OPEN + 30, 25000, 25003, 24980, 24990, delta=300, vol=1000)      # closed below the low: a breakdown
        self.assertEqual(fs.scan(self.day(through), [], None, SPEC), [])
        low_close = c5(OPEN + 30, 25000, 25030, 24985, 24997.5, delta=300, vol=1000)  # back above but in the bottom half
        self.assertEqual(fs.scan(self.day(low_close), [], None, SPEC), [])
        shallow = c5(OPEN + 30, 25000, 25003, 24994.5, 25001, delta=300, vol=1000)   # under by 1.5 points: no sweep
        self.assertEqual(fs.scan(self.day(shallow), [], None, SPEC), [])

    def test_a_broken_level_is_gone(self):
        broke = c5(OPEN + 15, 25000, 25003, 24990, 24992, delta=-100, vol=900)         # 9:30 breaks the low (no signal)
        cs = flat(3) + [broke] + flat(2, OPEN + 20, 24992, 2) + [c5(OPEN + 30, 24992, 24995, 24984, 24994, delta=300, vol=900)]
        self.assertEqual([t["kind"] for t in fs.scan(cs, [], None, SPEC)], [])

    def test_not_before_930_or_after_1430(self):
        early = flat(2) + [c5(OPEN + 10, 25000, 25003, 24980, 25001, delta=300, vol=900)]
        self.assertEqual(fs.scan(early, [], {"high": 25100, "low": 24990}, SPEC), [])
        late = flat(64) + [c5(OPEN + 320, 25000, 25003, 24985, 25001, delta=300, vol=900)]   # 14:35
        self.assertEqual(fs.scan(late, [], None, SPEC), [])

    def test_risk_limits(self):
        wide = c5(OPEN + 30, 25000, 25060, 24940, 25050, delta=300, vol=1000)          # 115 points of risk: skipped
        self.assertEqual(fs.scan(self.day(wide), [], None, SPEC), [])
        tight = c5(OPEN + 30, 25000, 25002, 24992.5, 25001, delta=300, vol=1000)       # 13.5 points: kept
        t = fs.scan(self.day(tight), [], None, SPEC)[0]
        self.assertEqual(t["risk"], 13.5)
        tiny = c5(OPEN + 30, 24998, 24999, 24992.8, 24998.5, delta=300, vol=1000)      # 10.7 points
        self.assertGreaterEqual(fs.scan(self.day(tiny), [], None, SPEC)[0]["risk"], SPEC["min_risk"])

    def test_swing_low_sweep(self):
        cs = flat(6, px=25050)                                                         # 9:15-9:40 around 25050
        cs += [c5(OPEN + 30, 25050, 25052, 25030, 25035), c5(OPEN + 35, 25035, 25040, 25020, 25025),
               c5(OPEN + 40, 25025, 25032, 25010, 25028), c5(OPEN + 45, 25028, 25040, 25020, 25038),
               c5(OPEN + 50, 25038, 25045, 25025, 25042),                               # 9:55: the 9:55 low confirms 25010
               c5(OPEN + 55, 25042, 25044, 25002, 25030, delta=400, vol=1500)]          # 10:10 runs under 25010 and back
        tr = fs.scan(cs, [], None, SPEC)
        self.assertEqual([(t["kind"], t["level"]) for t in tr], [("sl", 25010)])


class Exits(unittest.TestCase):
    def sweep_day(self):
        return flat(6) + [c5(OPEN + 30, 25000, 25003, 24985, 25001, delta=300, vol=1200)]   # entry 25001, stop 24980, T 25043

    def test_target(self):
        c1 = minutes([(25010, 24995), (25030, 25005), (25044, 25020)], OPEN + 35)
        t = fs.scan(self.sweep_day(), c1, None, SPEC)[0]
        self.assertEqual((t["why"], t["out"], t["exit"]), ("target", "09:53", 25043))

    def test_stop_first_when_both_in_one_minute(self):
        c1 = minutes([(25010, 24995), (25050, 24970)], OPEN + 35)
        t = fs.scan(self.sweep_day(), c1, None, SPEC)[0]
        self.assertEqual((t["why"], t["exit"]), ("stop", 24980))

    def test_square_off_and_minutes_before_entry_ignored(self):
        c1 = minutes([(25100, 24900)], OPEN + 34)                  # the sweep candle's own last minute: not after entry
        c1 += [{"t": 15 * 60 + 15, "o": 25010, "h": 25012, "l": 25008, "c": 25010}]
        t = fs.scan(self.sweep_day(), c1, None, SPEC)[0]
        self.assertEqual((t["why"], t["exit"], t["out"]), ("15:15", 25010, "15:15"))

    def test_one_at_a_time_and_two_a_day(self):
        cs = flat(6)
        cs += [c5(OPEN + 30, 25000, 25003, 24985, 25001, delta=300, vol=1200)]        # long on the OR low (open)
        cs += [c5(OPEN + 35, 25001, 25010, 24999, 25005)]
        cs += [c5(OPEN + 40, 25005, 25020, 25000, 25010), c5(OPEN + 45, 25010, 25012, 25004, 25006),
               c5(OPEN + 50, 25006, 25008, 25001, 25004)]
        cs += [c5(OPEN + 55, 25004, 25026, 25002, 25008, delta=-400, vol=1200)]       # sweeps the 9:55 swing high
        self.assertEqual(len(fs.scan(cs, [], None, SPEC)), 1)                         # still in the first trade
        c1 = minutes([(25003, 24970)], OPEN + 35)                                     # stopped at 9:51
        tr = fs.scan(cs, c1, None, SPEC)
        self.assertEqual([(t["side"], t["kind"]) for t in tr], [(1, "orl"), (-1, "sh")])


class Demo(unittest.TestCase):
    def test_the_planted_demo_sweep_is_found(self):
        for name, lot, spot in (("NIFTY", 75, 26150.0), ("BANKNIFTY", 35, 59000.0)):
            f = orderflow.demo_flow(name, lot, spot, until=11 * 60, sweep=True)
            tr = fs.scan(f.view(5)["candles"], f.view(1)["candles"], None, fs.SPEC[name])
            self.assertTrue(tr and tr[0]["in"] == "09:35" and tr[0]["side"] == 1 and tr[0]["kind"] == "orl", (name, tr))


class DeskTest(unittest.TestCase):
    def test_entry_then_exit_alerts(self):
        with tempfile.TemporaryDirectory() as d:
            desk = fs.Desk("NIFTY", d, 50)
            x = {"in": "09:50", "m_in": 590, "side": 1, "entry": 25001.0, "stop": 24980.0, "target": 25043.0, "risk": 21.0,
                 "level": 24996.0, "kind": "orl", "delta": 300, "vol": 1200, "why": "open", "out": None, "m_out": None, "exit": None}
            px = {"v": 120.0}

            def quote(e, k, kind):
                self.assertEqual((k, kind), (25000, "CE"))
                return px["v"]
            costs = lambda a, b, lot: 50                                             # noqa: E731
            alerts, marks = desk.on_candle(TODAY, [x], 590, 25012.0, "2026-12-15", 75, quote, "NIFTY", costs)
            self.assertEqual([a["kind"] for a in alerts], ["entry"])
            a = alerts[0]
            self.assertEqual((a["trade"]["sl"], a["trade"]["target"], a["trade"]["setup"]), (24980, 25043, "osw"))
            self.assertIn("SL 24,980", a["push"])
            self.assertIn("Target 25,043", a["push"])
            self.assertIn("₹109.5", a["push"])                                       # option stop 120 − 0.5 × 21
            self.assertIn("₹141.0", a["push"])                                       # option target 120 + 0.5 × 42
            self.assertIn("stop-loss 24,980", a["body"])
            self.assertEqual(marks[0]["px_out"], 120.0)
            again, _ = fs.Desk("NIFTY", d, 50).on_candle(TODAY, [x], 595, 25012.0, "2026-12-15", 75, quote, "NIFTY", costs)
            self.assertEqual(again, [])                                              # a restart doesn't send it twice
            px["v"] = 141.5
            done = dict(x, why="target", out="10:05", m_out=605, exit=25043.0)
            alerts, _ = desk.on_candle(TODAY, [done], 605, 25040.0, "2026-12-15", 75, quote, "NIFTY", costs)
            self.assertEqual([a["kind"] for a in alerts], ["exit"])
            self.assertEqual(alerts[0]["trade"]["net"], round(21.5 * 75 - 50))
            self.assertIn("target hit", alerts[0]["title"])
            alerts, _ = desk.on_candle(TODAY, [done], 610, 25040.0, "2026-12-15", 75, quote, "NIFTY", costs)
            self.assertEqual(alerts, [])

    def test_old_or_finished_trades_are_not_chased(self):
        desk = fs.Desk("NIFTY", None, 50)
        x = {"in": "09:50", "m_in": 590, "side": -1, "entry": 25001.0, "stop": 25020.0, "target": 24963.0, "risk": 19.0,
             "level": 25004.0, "kind": "orh", "delta": -300, "vol": 1200, "why": "open", "out": None, "m_out": None, "exit": None}
        q = lambda e, k, kind: 100.0                                                 # noqa: E731
        self.assertEqual(desk.on_candle(TODAY, [x], 620, 25000.0, "2026-12-15", 75, q, "NIFTY", lambda *a: 0)[0], [])
        self.assertEqual(desk.on_candle(TODAY, [dict(x, why="stop")], 595, 25000.0, "2026-12-15", 75, q, "NIFTY",
                                        lambda *a: 0)[0], [])
        a, _ = desk.on_candle(TODAY, [dict(x, in_="x")], 595, 25000.0, "2026-12-15", 75, q, "NIFTY", lambda *a: 0)
        self.assertEqual(a[0]["trade"]["leg"], "BUY 25000 PE")


class ServerPath(unittest.TestCase):
    """server.sweep_step on the demo session's order flow: the paper account buys, the alert carries entry/SL/target."""

    def test_sweep_to_paper_and_alert(self):
        tmp = tempfile.mkdtemp()
        os.environ.update(OPT_DATA_DIR=tmp, OPT_SHARED_SETTINGS=os.path.join(tmp, "none.json"))
        sys.modules.pop("server", None)
        import server as s
        day = date(2026, 12, 4)                                                       # demo_flow's day
        s.demo = lambda: False
        s.FLOW["NIFTY"] = orderflow.demo_flow("NIFTY", s.lot("NIFTY"), 26150.0, sweep=True)
        s.chain_quote = lambda n, e, k, kind: (100.0, None, None)
        s.PAPER.now = lambda: __import__("datetime").datetime(2026, 12, 4, 9, 40, tzinfo=s.IST)
        s.sweep_step("NIFTY", day, 9 * 60 + 30, ["2026-12-09"], None, 26130.0)       # the 9:30 candle has just closed
        pos = [p for p in s.PAPER.report()["open"] if p["setup"] == "osw"]
        self.assertEqual(len(pos), 1, s.PAPER.s["skipped"])
        self.assertEqual(pos[0]["leg"], "BUY 26150 CE")
        h = [x for x in s.alert_history() if x["index"] == "NIFTY"]
        self.assertTrue(h and h[0]["body"].startswith("LONG NIFTY fut "), h)
        self.assertIn("SL ", h[0]["body"])
        self.assertIn("Target ", h[0]["body"])
        s.sweep_step("NIFTY", day, 15 * 60 + 10, ["2026-12-09"], None, 26130.0)      # later: its exit
        self.assertEqual([p for p in s.PAPER.report()["open"] if p["setup"] == "osw"], [])
        self.assertTrue(any(c["setup"] == "osw" for c in s.PAPER.report()["closed"]))
        real = s.datetime

        class After(real):                                                          # the live path reads the clock:
            @classmethod                                                            # pretend the session has closed
            def now(cls, tz=None):
                return real(2026, 12, 4, 15, 35, tzinfo=tz)
        s.datetime = After
        try:
            v = s.orderflow_view("NIFTY", 5, None, None)                             # (demo() patched: the live path)
        finally:
            s.datetime = real
        self.assertEqual(v["sweeps"][0]["in"], "09:35")


if __name__ == "__main__":
    unittest.main()
