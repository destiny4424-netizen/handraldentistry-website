"""BTST / STBT: the checklist, sizing, morning exits, the backtest and the live two-day flow.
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

import btst  # noqa: E402
import optionbacktest as bt  # noqa: E402
import optionlab as ol  # noqa: E402

WED, THU = date(2026, 12, 2), date(2026, 12, 3)
EXP_FAR = date(2026, 12, 10)                                  # 8 days after Wednesday
IV, STEP = 11.0, 50


def chain_at(s, m, up, expiry=EXP_FAR, day=WED, walls=(25850, 26150)):
    """A small chain around s: bell-shaped OI with walls; in the last hour puts are written on a rally (up=True)
    or calls on a fall (up=False)."""
    pw, cw = walls
    k_mid = round(s / STEP) * STEP
    f = max(0, m - btst.OI_FROM) / 60                         # 0 → 1 over the last hour
    f_pe, f_ce = (1 + 0.3 * f, 1 - 0.15 * f) if up else (1 - 0.15 * f, 1 + 0.3 * f)
    t = bt.t_years(day, m, expiry)
    ch = {}
    for i in range(-12, 13):
        k = float(k_mid + STEP * i)
        base = 1e6 * (1.5 if k == cw else 1) / (1 + abs(k - 26000) / 400), 1e6 * (1.5 if k == pw else 1) / (1 + abs(k - 26000) / 400)
        ch[k] = {"CE": {"c": round(ol.price(s, k, t, IV, "CE"), 2), "oi": base[0] * f_ce, "iv": IV},
                 "PE": {"c": round(ol.price(s, k, t, IV, "PE"), 2), "oi": base[1] * f_pe, "iv": IV}}
    return ch


def day_bars(up=True, day=WED):
    """9:15 → 15:15. Up: dips to 25,950 by 10:00, then climbs to close at the day's high 26,250. Down: the mirror."""
    bars = []
    for m in range(9 * 60 + 15, btst.DECIDE + 1, 5):
        if m <= 600:
            s = 26000 - 50 * (m - 555) / 45
        else:
            s = 25950 + 300 * (m - 600) / (btst.DECIDE - 600)
        if not up:
            s = 52000 - s                                     # mirror around 26,000
        bars.append((m, round(s, 2), chain_at(s, m, up, day=day)))
    return bars


def levels_of(bars, day=WED):
    at = next(b for b in bars if b[0] >= bt.LEVELS_AT)
    return bt.levels(at[1], at[2], bt.t_years(day, at[0], EXP_FAR), STEP)


PREV = {"high": 26100, "low": 25900, "close": 26000}


class Checklist(unittest.TestCase):
    def test_strong_close_backed_by_sellers_buys_a_call(self):
        bars = day_bars(True)
        ev = btst.evaluate(bars, PREV, levels_of(bars), 8, IV, WED.weekday(), 1, STEP)
        self.assertEqual(ev["signal"], "CE", [c for c in ev["common"] + ev["bull"] if not c["ok"]])
        self.assertTrue(ev["final"])
        self.assertEqual(ev["at"], "15:20")

    def test_weak_close_buys_a_put(self):
        bars = day_bars(False)
        ev = btst.evaluate(bars, {"high": 26100, "low": 25900, "close": 26000}, levels_of(bars), 8, IV, WED.weekday(), 1, STEP)
        self.assertEqual(ev["signal"], "PE", [c for c in ev["common"] + ev["bear"] if not c["ok"]])

    def test_blocked_by_calendar_expiry_iv_and_chop(self):
        bars = day_bars(True)
        lv = levels_of(bars)
        self.assertIsNone(btst.evaluate(bars, PREV, lv, 8, IV, 4, 3, STEP)["signal"])          # Friday
        self.assertIsNone(btst.evaluate(bars, PREV, lv, 8, IV, 2, 2, STEP)["signal"])          # holiday tomorrow
        self.assertIsNone(btst.evaluate(bars, PREV, lv, 3, IV, 2, 1, STEP)["signal"])          # expiry too near
        self.assertIsNone(btst.evaluate(bars, PREV, lv, 8, 8.0, 2, 1, STEP)["signal"])         # IV 11 vs RV 8: rich
        flat = [(m, 26000 + (5 if i % 2 else -5), ch) for i, (m, _, ch) in enumerate(bars)]
        ev = btst.evaluate(flat, PREV, lv, 8, IV, 2, 1, STEP)
        self.assertIsNone(ev["signal"])
        self.assertFalse(next(c for c in ev["common"] if c["name"] == "Trend day")["ok"])

    def test_before_the_last_hour_the_oi_check_waits(self):
        bars = [b for b in day_bars(True) if b[0] <= btst.OI_FROM]
        ev = btst.evaluate(bars, PREV, levels_of(bars), 8, IV, 2, 1, STEP)
        self.assertFalse(ev["final"])
        self.assertFalse(next(c for c in ev["bull"] if c["name"].startswith("Sellers"))["ok"])


class PlanAndExits(unittest.TestCase):
    def test_plan_is_one_strike_in_the_money_and_risk_is_a_gap(self):
        p = btst.plan("CE", 26240, IV, 8, 75, STEP)
        self.assertEqual(p["strike"], 26200)
        q = btst.plan("PE", 26240, IV, 8, 75, STEP)
        self.assertEqual(q["strike"], 26250)
        self.assertGreater(p["risk_lot"], 0)
        self.assertLess(p["risk_pts"], p["px_in"])

    def test_morning_rules(self):
        pos = {"kind": "CE", "px_in": 200.0, "index_in": 26250}
        self.assertIsNone(btst.exit_check(pos, btst.FIRST, 26350, 260, True))           # in profit: held, target open
        self.assertIsNone(btst.exit_check(pos, btst.FIRST, 26260, 195, True))
        self.assertIsNone(btst.exit_check(pos, 12 * 60, 26400, 300, False))             # still running at noon
        self.assertIsNone(btst.exit_check(pos, 9 * 60 + 25, 26240, 190, False))         # a small dip under the entry close: held
        self.assertEqual(btst.stop_level(pos), 26210.6)                                 # half of a 0.3% overnight move below it
        self.assertEqual(btst.exit_check(pos, 9 * 60 + 25, 26200, 170, False), "stop")
        self.assertEqual(btst.exit_check(pos, btst.TIME_EXIT, 26270, 205, False), "15:15")
        # read on each candle: up one gap-width, a higher low, then a close below it -> out at once
        pos = dict(pos, gap=100.0)
        closes = [26250, 26330, 26380, 26340, 26400, 26320]
        self.assertEqual(btst.exit_check(pos, 10 * 60, 26320, 230, False, closes), "higher low broken")
        self.assertIn("26,340", pos["read"])
        self.assertIsNone(btst.exit_check(dict(pos), 10 * 60, 26400, 260, False, closes[:5]))   # trend intact: held
        put = {"kind": "PE", "px_in": 200.0, "index_in": 25750}
        self.assertIsNone(btst.exit_check(put, 9 * 60 + 20, 25760, 190, False))
        self.assertEqual(btst.exit_check(put, 9 * 60 + 20, 25800, 170, False), "stop")


class Backtest(unittest.TestCase):
    def test_report_has_btst(self):
        days = bt.demo_days(80, spot=59000.0, step=100, cycle="MONTH")
        rep = bt.run(days, 35, 80, step=100, cycle="MONTH")
        b = rep["btst"]
        self.assertEqual([r["key"] for r in b["rows"]], ["btst", "stbt", "all"])
        self.assertEqual(b["rows"][-1]["trades"], len(b["trades"]))
        trading = sorted(days)
        for t in b["trades"]:
            d = date.fromisoformat(t["date"])
            self.assertEqual(t["out_date"], trading[trading.index(d) + 1].isoformat())   # sold the next trading day
            self.assertNotEqual(d.weekday(), 4)                                         # never on a Friday
            self.assertLessEqual(t["m_out"], btst.TIME_EXIT)
        self.assertTrue(any("BTST" in v for v in rep["verdict"]))


class LiveTwoDays(unittest.TestCase):
    """The server's own snapshot() for a Wednesday that closes strong and a Thursday that opens higher."""

    @classmethod
    def setUpClass(cls):
        tmp = tempfile.mkdtemp()
        os.environ.update(OPT_DATA_DIR=tmp, OPT_SHARED_SETTINGS=os.path.join(tmp, "none.json"))
        sys.modules.pop("server", None)
        import server
        server.LEGACY_INDEX = True                            # BTST entries are switched off live; their code is still tested
        server.index_candles = lambda name, day, minute: {}
        cls.s = server

    def test_entry_at_1520_and_exit_next_morning(self):
        s = self.s
        s.demo = lambda: False
        s.expiries = lambda n: ["2026-12-04", EXP_FAR.isoformat()]      # nearest is 2 days away: BTST buys the 10 Dec
        s.daily_closes = lambda n: []
        s.prev_day_hlc = lambda n, d: dict(PREV)
        now = {}
        s.chain_call = lambda path, body: {"data": now["chain"]}

        def dhan(sp, ch):
            return {"last_price": sp, "oc": {f"{k:.6f}": {kind.lower(): {"last_price": o["c"], "oi": o["oi"], "implied_volatility": o["iv"]}
                                                       for kind, o in side.items()} for k, side in ch.items()}}
        for m, sp, ch in day_bars(True):
            now["chain"] = dhan(sp, ch)
            s.snapshot("NIFTY", WED, m)
        st = s.btst_load()
        pos = st["open"]["NIFTY"]
        # the close is exactly 26,250, a strike: the at-the-money call (between strikes it would be one in the money)
        self.assertEqual((pos["kind"], pos["strike"], pos["expiry"], pos["date"]), ("CE", 26250, "2026-12-10", WED.isoformat()))
        self.assertTrue(st["today"]["NIFTY"]["final"])
        entry = next(h for h in s.alert_history() if h["title"].startswith("BOUGHT") and "26250 CE" in h["title"])
        self.assertIn("BTST", entry["detail"])
        self.assertEqual(entry["body"], f"Stop NIFTY {round(btst.stop_level(pos)):,} (fixed) · Target open")
        self.assertLess(btst.stop_level(pos), 26250)                                   # below the entry close, not on it
        # the owner's rule (fixed stop, open target) has no reward:risk gate, so the paper account buys it too
        self.assertEqual(len([p for p in s.PAPER.report()["open"] if p["setup"] == "btst"]), 1)

        # Thursday opens 120 points higher: no profit is booked early (target open), the position is held
        sp = 26250 + 120
        now["chain"] = dhan(sp, chain_at(sp, btst.FIRST, True, day=THU))
        s.snapshot("NIFTY", THU, btst.FIRST)
        self.assertIn("NIFTY", s.btst_load()["open"])
        # still above the entry close (the fixed stop) at 15:15: sold then
        sp = 26250 + 150
        now["chain"] = dhan(sp, chain_at(sp, btst.TIME_EXIT, True, day=THU))
        s.snapshot("NIFTY", THU, btst.TIME_EXIT)
        st = s.btst_load()
        self.assertNotIn("NIFTY", st["open"])
        t = st["history"][0]
        self.assertEqual((t["why"], t["out_date"], t["out"]), ("15:15", THU.isoformat(), "15:15"))
        closed = [c for c in s.PAPER.report()["closed"] if c["setup"] == "btst"]
        self.assertEqual(len(closed), 1)
        ex = next(h for h in s.alert_history() if h["title"].startswith("SOLD") and "26250 CE" in h["title"])
        self.assertIn("15:15", ex["body"])

    def test_view(self):
        v = self.s.btst_view("NIFTY")
        self.assertTrue(v["live"])
        json.dumps(v)                                                 # the page gets plain JSON


if __name__ == "__main__":
    unittest.main()
