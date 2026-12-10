"""Option selling (optionsell.py): when it sells, how each leg is bought back, the backtest, the live desk,
the selling paper account and a full day through the server.
    cd _options && python3 -m unittest discover tests
"""
import os
import sys
import tempfile
import unittest
from datetime import date, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import optionbacktest as bt  # noqa: E402
import optionlab as ol  # noqa: E402
import optionsell as S  # noqa: E402
import paper  # noqa: E402

OPEN = 9 * 60 + 15
DAY = date(2026, 12, 9)              # a Wednesday
EXP = date(2026, 12, 15)
STEP = 50


def m_of(h, m):
    return h * 60 + m


def day_bars(path, day=DAY, exp=EXP, start=25000.0, iv=15.0):
    """75 bars (m, spot, chain) with a ±12-strike chain priced by Black-Scholes at `iv`."""
    out = []
    for i in range(75):
        m = OPEN + 5 * i
        s = round(start * (1 + path(i)), 2)
        t = bt.t_years(day, m, exp)
        atm = round(s / STEP) * STEP
        ch = {}
        for j in range(-12, 13):
            k = atm + j * STEP
            ch[k] = {kind: {"c": max(0.05, round(ol.price(s, k, t, iv, kind), 2)), "oi": 1000.0, "iv": iv} for kind in ("CE", "PE")}
        out.append((m, s, ch))
    return out


def quiet(i):
    return 0.0004 * (1 if i % 2 else -1)


def hist_candles(n=14, start=25000.0):
    """Earlier days as (m, o, h, l, c): each 5-minute close 0.3% from the open, so the noise area is ±0.3%."""
    return [[(OPEN + 5 * i, start, 0, 0, start * (1 + (0.003 if i % 2 else -0.003))) for i in range(75)] for _ in range(n)]


def ctx(rv=8.0, blocked=(), open_=25000.0, prev=25000.0):
    return S.context(hist_candles(), prev, open_, rv, blocked)


class WhenItSells(unittest.TestCase):
    def test_range_day_sells_both_sides_and_keeps_the_decay(self):
        legs, why = S.replay_sell(DAY, day_bars(quiet), EXP, 75, STEP, ctx())
        self.assertIsNone(why)
        self.assertEqual(sorted(L["kind"] for L in legs), ["CE", "PE"])
        for L in legs:
            self.assertEqual((L["in"], L["out"], L["why"]), ("09:45", "15:15", "15:15"))
            self.assertGreater(L["pts"], 0)                    # time decay: bought back cheaper
            self.assertEqual(L["stop"], round(L["px_in"] * 2, 2))
            g = ol.greeks(L["spot_in"], L["strike"], bt.t_years(DAY, L["m_in"], EXP), 15.0, L["kind"])
            self.assertLessEqual(abs(g["delta"]), S.DELTA)
        ce = next(L for L in legs if L["kind"] == "CE")
        self.assertGreater(ce["strike"], 25000)

    def test_skips(self):
        cases = [(dict(rv=20.0), "options not expensive"), (dict(blocked=[(600, 700)]), "RBI / Budget day"),
                 (dict(open_=25400.0), "opened with a gap")]
        for kw, words in cases:
            legs, why = S.replay_sell(DAY, day_bars(quiet), EXP, 75, STEP, ctx(**kw))
            self.assertEqual(legs, [])
            self.assertTrue(why.startswith(words), why)
        legs, why = S.replay_sell(DAY, day_bars(quiet, exp=DAY), DAY, 75, STEP, ctx())
        self.assertEqual((legs, why), ([], "expiry day"))

        def early_trend(i):
            return 0.0 if i < 3 else 0.005
        legs, why = S.replay_sell(DAY, day_bars(early_trend), EXP, 75, STEP, ctx())
        self.assertEqual(why, "already trending by 9:45")

    def test_breakout_buys_back_that_side_only(self):
        def rally(i):
            m = OPEN + 5 * i
            return quiet(i) if m <= m_of(10, 30) else min(0.006, 0.0005 * (i - 15))
        legs, _ = S.replay_sell(DAY, day_bars(rally), EXP, 75, STEP, ctx())
        ce = next(L for L in legs if L["kind"] == "CE")
        pe = next(L for L in legs if L["kind"] == "PE")
        self.assertEqual(ce["why"], "noise")                   # out as soon as the index left the noise area upwards
        self.assertLessEqual(ce["m_out"], m_of(11, 0))
        self.assertEqual(pe["why"], "15:15")                   # the put kept decaying
        self.assertGreater(pe["pts"], 0)

    def test_stop_without_the_noise_exit(self):
        def rally(i):
            m = OPEN + 5 * i
            return quiet(i) if m <= m_of(10, 30) else min(0.012, 0.001 * (i - 15))
        legs, _ = S.replay_sell(DAY, day_bars(rally), EXP, 75, STEP, ctx(), "nonoise")
        ce = next(L for L in legs if L["kind"] == "CE")
        self.assertIn(ce["why"], ("stop", "both"))
        self.assertGreaterEqual(ce["px_out"], ce["stop"])      # bought back at or past the stop, with slippage

    def test_straddle_and_hedged(self):
        legs, _ = S.replay_sell(DAY, day_bars(quiet), EXP, 75, STEP, ctx(), "straddle920")
        self.assertEqual({L["in"] for L in legs}, {"09:20"})
        self.assertEqual(len({L["strike"] for L in legs}), 1)  # the same at-the-money strike
        legs, _ = S.replay_sell(DAY, day_bars(quiet), EXP, 75, STEP, ctx(), "hedged")
        for L in legs:
            self.assertEqual(abs(L["hedge"] - L["strike"]), S.HEDGE_STEPS * STEP)
            self.assertAlmostEqual(L["pts"], L["px_in"] - L["px_out"] + L["h_out"] - L["h_in"], places=1) if "h_out" in L else None
        naked, _ = S.replay_sell(DAY, day_bars(quiet), EXP, 75, STEP, ctx())
        self.assertLess(sum(L["net"] for L in legs), sum(L["net"] for L in naked))   # the hedge costs a little


class Backtest(unittest.TestCase):
    def test_report(self):
        days = bt.demo_days(80)
        rep = S.run(days, 75, 60)
        self.assertEqual([r["key"] for r in rep["rows"]], list(S.VARIANTS))
        self.assertEqual(rep["limit"], 20000)
        self.assertTrue(rep["skips"])
        for t in rep["trades"]:
            self.assertEqual(t["variant"], "strangle")
        self.assertTrue(rep["verdict"])

    def test_calm_days_with_rich_options_make_money(self):
        days, d, level = {}, date(2026, 6, 1), 25000.0
        while len(days) < 40:
            d += timedelta(days=1)
            if d.weekday() >= 5:
                continue
            level *= 1.008 if len(days) % 5 == 0 else 0.9995          # a big day now and then: realised vol ~6%, IV 15%
            days[d] = day_bars(lambda i: 0.0, day=d, exp=d + timedelta(days=6), start=level)
        rep = S.run(days, 75, 25)
        r = next(x for x in rep["rows"] if x["key"] == "strangle")
        self.assertGreater(r["days"], 15)
        self.assertGreater(r["net"], 0)
        self.assertEqual(r["stops"], 0)


class SellingAccount(unittest.TestCase):
    def test_short_leg_sized_by_margin_risk_and_stress(self):
        with tempfile.TemporaryDirectory() as tmp:
            P = paper.Paper(os.path.join(tmp, "s.json"), defaults={"capital": 1e6, "max_lots": 10, "deploy_pct": 75.0},
                            margin=True, slots=2)
            t = {"date": "2026-12-09", "setup": "ssc", "in": "09:45", "m_in": 580, "leg": "SELL 25300 CE", "px_in": 40.0,
                 "sl": 80.0, "target": None, "risk_lot": 3800, "side": -1, "cap_lot": 190000, "lots_cap": 1}
            P.on_alert("NIFTY", {"kind": "entry", "trade": t}, 75)
            self.assertEqual(P.last["did"], "short")
            self.assertEqual(paper.action_text(P.last, "NIFTY"), "SOLD SHORT 1 lot NIFTY 25300 CE @ ₹40.00")
            self.assertEqual(P.day_status()["deployed"], 190000)          # margin is what's tied up
            P.on_alert("NIFTY", {"kind": "exit", "trade": dict(t, px_out=20.0, out="15:15", m_out=910, why="bought back at 15:15")}, 75)
            c = P.report()["closed"][0]
            self.assertEqual(c["gross"], 1500)                            # sold 40, bought back 20, 75 units
            self.assertEqual(P.last["did"], "cover")
            t2 = dict(t, **{"in": "09:50", "lots_cap": 0})
            P.on_alert("NIFTY", {"kind": "entry", "trade": t2}, 75)
            self.assertIn("stress test", P.report()["skipped"][0]["why"])


class LiveDesk(unittest.TestCase):
    def test_entries_then_exits_once(self):
        bars = day_bars(quiet)
        with tempfile.TemporaryDirectory() as tmp:
            alerts = []
            for n in range(1, 76):
                if n == 40:
                    desk = None
                desk = desk if n != 1 and n != 40 else S.Desk("NIFTY", tmp, STEP)   # a restart at 12:30
                a, marks = desk.on_bar(DAY, bars[:n], EXP.isoformat(), 75, ctx(), "NIFTY", 1e6)
                alerts += a
            self.assertEqual([a["kind"] for a in alerts], ["entry", "entry", "exit", "exit"])
            e = alerts[0]["trade"]
            self.assertEqual((e["side"], e["setup"][:2], e["in"], e["target"]), (-1, "ss", "09:45", None))
            self.assertTrue(e["leg"].startswith("SELL "))
            self.assertGreater(e["cap_lot"], 0)
            self.assertGreaterEqual(e["lots_cap"], 1)
            self.assertTrue(all(a["book"] == "selling" for a in alerts))
            self.assertIn("bought back at 15:15", alerts[-1]["title"])


class ThroughTheServer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.mkdtemp()
        os.environ.update(OPT_DATA_DIR=tmp, OPT_SHARED_SETTINGS=os.path.join(tmp, "none.json"))
        sys.modules.pop("server", None)
        import server
        cls.s = server

    def test_fresh_start_and_a_range_day(self):
        s = self.s
        for key in ("index", "selling"):
            r = s.BOOKS[key].report()
            self.assertEqual((r["capital"], r["deploy_pct"], r["day_loss_pct"]), (1000000.0, 75.0, 2.0))
        self.assertEqual(s.PAPER_EQ.report()["deploy_pct"], 75.0)
        bars = day_bars(quiet)
        s.demo = lambda: False
        s.expiries = lambda n: [EXP.isoformat()]
        s.prev_day_hlc = lambda n, d: None
        s.daily_closes = lambda n: [25000 * (1 + 0.004 * (-1) ** i) for i in range(30)]   # realised ≈ 10%, IV 15%
        hist = {DAY - timedelta(days=k + 1): [(m, o, max(o, c), min(o, c), c) for m, o, _, _, c in day]
                for k, day in enumerate(hist_candles(15))}
        s.index_candles = lambda n, d, m: {**hist, DAY: [(b[0], 25000.0, b[1], b[1], b[1]) for b in bars if b[0] <= m]}
        now = {}

        def chain_call(path, body):
            sp, ch = now["bar"][1], now["bar"][2]
            return {"data": {"last_price": sp, "oc": {f"{k:.6f}": {kind.lower(): {"last_price": o["c"], "oi": o["oi"],
                                                                                   "implied_volatility": o["iv"]}
                                                                    for kind, o in side.items()} for k, side in ch.items()}}}
        s.chain_call = chain_call
        for b in bars:
            now["bar"] = b
            s.snapshot("NIFTY", DAY, b[0])
        r = s.PAPER_SELL.report()
        self.assertEqual(sorted(c["setup"] for c in r["closed"]), ["ssc", "ssp"])
        self.assertTrue(all(c["side"] == -1 and c["pnl"] > 0 for c in r["closed"]))
        self.assertEqual(r["open"], [])
        h = s.alert_history()
        self.assertEqual(len([x for x in h if x["title"].startswith("SOLD SHORT")]), 2)
        self.assertEqual(len([x for x in h if x["title"].startswith("BOUGHT BACK")]), 2)
        self.assertTrue(any(x["body"].startswith("Stop: premium") for x in h))
        self.assertFalse([c for c in s.PAPER.report()["closed"] if c["setup"] in ("ssc", "ssp")])   # not in the buying book

    def test_selltest_job_in_demo(self):
        s = self.s
        s.demo = lambda: True
        s.selltest_job("NIFTY", 60)
        st = s.selltest_state("NIFTY")
        self.assertIsNone(st["error"])
        self.assertEqual(st["report"]["sessions"], 60)


if __name__ == "__main__":
    unittest.main()
