"""The builder's indicators, levels and patterns (custom.py): each one checked on prices made for it."""
import json
import os
import sys
import unittest
from datetime import date

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import custom  # noqa: E402
import videotest  # noqa: E402

OPEN = custom.OPEN
D1, D2 = date(2026, 1, 5), date(2026, 1, 6)


def bars(rows, vol=None):
    """(o, h, l, c) rows → 5-minute candles from 09:15 (with volume if given)."""
    out = []
    for j, r in enumerate(rows):
        b = (OPEN + 5 * j,) + tuple(float(x) for x in r)
        if vol is not None:
            b += (float(vol[j]),)
        out.append(b)
    return out


def line(closes, wick=0.2):
    out, prev = [], closes[0]
    for c in closes:
        out.append((prev, max(prev, c) + wick, min(prev, c) - wick, c))
        prev = c
    return out


def series(rows, vol=None):
    return custom.Series({D1: bars(rows, vol)}, 5)


def hold(cond, S, i, lv=None, day=None):
    c = custom.clean_condition(cond, [])
    return custom.holds(c, S, i, lv or {}, day or {"hi": None, "lo": None, "avg": None, "avg_prev": None})


class EveryKind(unittest.TestCase):
    def test_clean_describe_mirror(self):
        for k in custom.KINDS:
            errs = []
            c = custom.clean_condition({"kind": k, "periods": [9, 21]} if k == "ema_order" else {"kind": k}, errs)
            self.assertEqual(errs, [], k)
            self.assertEqual(c["kind"], k)
            self.assertTrue(custom.say(c), k)
            self.assertTrue(custom.say(custom.mirror(c)), k)
            self.assertEqual(custom.mirror(custom.mirror(c)), c, k)
        self.assertEqual(sorted(sum((g[1] for g in custom.KIND_GROUPS), [])), sorted(custom.KINDS))
        self.assertEqual(set(custom.PATTERN_LABELS), set(custom.PATTERNS))
        self.assertEqual(set(custom.CHART_LABELS), set(custom.CHARTS))

    def test_mirrors(self):
        m = custom.mirror
        st = custom.clean_condition({"kind": "stoch", "op": "cross_up", "value": 20}, [])
        self.assertEqual((m(st)["op"], m(st)["value"]), ("cross_down", 80))
        adx = custom.clean_condition({"kind": "adx", "op": "above", "value": 25, "di": "up"}, [])
        self.assertEqual((m(adx)["op"], m(adx)["di"]), ("above", "down"))      # strength has no side; +DI ↔ −DI
        self.assertEqual(m(custom.clean_condition({"kind": "breakout", "level": "r1"}, []))["level"], "s1")
        self.assertEqual(m(custom.clean_condition({"kind": "breakout", "level": "cpr_top"}, []))["level"], "cpr_bottom")
        self.assertEqual(m(custom.clean_condition({"kind": "pattern", "name": "hammer"}, []))["dir"], "down")

    def test_every_kind_runs_both_sides(self):
        days = videotest.demo_days(60, seed=9, volume=True)
        for k in custom.KINDS:
            s = dict(custom.TEMPLATE, conditions=[{"kind": k}], stop={"type": "atr", "value": 1})
            rep = custom.run(s, days, 75, 40)
            self.assertEqual(rep["sessions"], 40, k)
            self.assertTrue(rep["verdict"], k)

    def test_words(self):
        c = custom.clean_condition({"kind": "price_ema", "ma": "sma", "period": 50}, [])
        self.assertEqual(custom.say(c), "Candle closes above SMA 50")
        s = custom.clean(dict(custom.TEMPLATE, conditions=[{"kind": "rsi"}, {"kind": "macd"}, {"kind": "chart"}]))[0]
        lines = custom.describe(s)
        self.assertTrue(lines[2].startswith("and MACD 12/26/9"))
        self.assertTrue(lines[3].startswith("and Chart pattern: double bottom"))
        self.assertEqual(custom.clean_condition({"kind": "fib", "ratio": "61.8"}, [])["ratio"], "0.618")


class Indicators(unittest.TestCase):
    def test_sma_and_ma_cross(self):
        S = series(line([100] * 10 + [101, 102, 103, 104, 105]))
        self.assertAlmostEqual(S.sma(5)[-1], 103)
        self.assertTrue(hold({"kind": "price_ema", "ma": "sma", "period": 10}, S, 14))
        S2 = series(line([110 - i for i in range(20)] + [95, 100, 108]))
        self.assertTrue(hold({"kind": "ema_cross", "ma": "sma", "fast": 2, "slow": 5, "dir": "up", "within": 2}, S2, 22))

    def test_macd(self):
        S = series(line([100 - i * 0.5 for i in range(40)] + [80 + i * 2 for i in range(15)]))
        line_, sig, hist = S.macd(12, 26, 9)
        self.assertLess(line_[39], 0)
        self.assertGreater(line_[-1], sig[-1])
        i = next(j for j in range(40, 55) if line_[j] > sig[j])
        self.assertTrue(hold({"kind": "macd", "mode": "cross", "dir": "up"}, S, i))
        self.assertFalse(hold({"kind": "macd", "mode": "cross", "dir": "up"}, S, i + 3))
        self.assertTrue(hold({"kind": "macd", "mode": "cross", "dir": "up", "within": 5}, S, i + 3))

    def test_supertrend(self):
        S = series(line([100 + i for i in range(30)] + [129 - 3 * i for i in range(20)]))
        _, trend = S.supertrend(10, 3)
        self.assertEqual(trend[29], 1)
        self.assertEqual(trend[-1], -1)
        flip = next(j for j in range(30, 50) if trend[j] == -1)
        self.assertTrue(hold({"kind": "supertrend", "mode": "flip", "dir": "down"}, S, flip))
        self.assertTrue(hold({"kind": "supertrend", "mode": "trend", "dir": "up"}, S, 29))

    def test_bollinger(self):
        S = series(line([100, 101] * 15 + [100.5] * 10 + [110]))
        mid, up, lo = S.bollinger(20, 2)
        self.assertTrue(hold({"kind": "bollinger", "mode": "breakout", "dir": "up"}, S, 40))
        self.assertTrue(hold({"kind": "bollinger", "mode": "squeeze", "n": 10}, S, 39))
        self.assertGreater(up[40], mid[40])

    def test_stoch_and_adx(self):
        S = series(line([100 + i * 2 for i in range(40)]))
        k, d = S.stoch(14, 3, 3)
        self.assertGreater(k[-1], 80)
        self.assertTrue(hold({"kind": "stoch", "op": "above", "value": 80}, S, 39))
        adx, pdi, mdi = S.adx(14)
        self.assertGreater(adx[-1], 40)
        self.assertGreater(pdi[-1], mdi[-1])
        self.assertTrue(hold({"kind": "adx", "value": 25, "di": "up"}, S, 39))
        self.assertFalse(hold({"kind": "adx", "value": 25, "di": "down"}, S, 39))
        # %K crossing %D up from below 20, after a fall
        S2 = series(line([200 - i * 2 for i in range(30)] + [142, 146, 150]))
        k2, d2 = S2.stoch(14, 3, 3)
        i = next(j for j in range(30, 33) if k2[j] > d2[j])
        self.assertTrue(hold({"kind": "stoch", "op": "cross_up", "value": 20}, S2, i))

    def test_volume_and_vwap(self):
        rows = line([100] * 10 + [100, 103])
        vol = [100] * 10 + [100, 500]
        S = series(rows, vol)
        self.assertTrue(S.has_volume)
        self.assertTrue(hold({"kind": "volume", "mult": 3, "n": 10}, S, 11))
        self.assertFalse(hold({"kind": "volume", "mult": 6, "n": 10}, S, 11))
        self.assertTrue(hold({"kind": "volume", "mult": 6}, series(rows), 11))   # no volume (index): not checked
        # VWAP weights by volume: a heavy candle at 95 pulls it down, so later closes at 99 are above it; the plain
        # average (the index's stand-in) stays near 100, so they are below that
        s = custom.clean(dict(custom.TEMPLATE, tf=5, side="long", conditions=[{"kind": "vwap", "op": "above"}],
                              stop={"type": "points", "value": 5}, entry={"mode": "close", "from": "09:15", "until": "15:00"}))[0]
        closes = [100] * 20 + [95] + [99] * 20
        vols = [1] * 20 + [100000] + [10] * 20
        got = custom.replay_day(s, custom.Series({D1: bars(line(closes), vols)}, 5), D1, {"open": 100})
        self.assertTrue(got)
        self.assertGreaterEqual(got[0]["time"], "11:00")
        self.assertEqual(custom.replay_day(s, custom.Series({D1: bars(line(closes))}, 5), D1, {"open": 100}), [])


class Levels(unittest.TestCase):
    def test_pivots_cpr_and_week(self):
        mon, tue, wk2 = date(2026, 1, 5), date(2026, 1, 6), date(2026, 1, 12)
        days = {mon: bars([(100, 120, 90, 110)] * 40), tue: bars([(110, 115, 95, 100)] * 40),
                wk2: bars([(100, 101, 99, 100)] * 40)}
        ds = sorted(days)
        lv = custom.day_levels(days, ds, 1, [15])
        P = (120 + 90 + 110) / 3
        self.assertAlmostEqual(lv["pivot"], P)
        self.assertAlmostEqual(lv["r1"], 2 * P - 90)
        self.assertAlmostEqual(lv["s2"], P - 30)
        self.assertAlmostEqual(lv["cpr_bottom"], 105)
        self.assertAlmostEqual(lv["cpr_top"], 2 * P - 105)
        self.assertNotIn("pwh", lv)                                                # Monday has no earlier week here
        lv2 = custom.day_levels(days, ds, 2, [15])
        self.assertEqual((lv2["pwh"], lv2["pwl"]), (120, 90))

    def test_fib_bounce(self):
        S = series(line([100] * 5 + [98, 96.3, 97.5]))
        lv = {"pdh": 110, "pdl": 90}                                              # 0.618 of an up move = 110 − 12.36 = 97.64
        c = {"kind": "fib", "ratio": "0.618", "swing": "pdr", "mode": "bounce", "dir": "up"}
        self.assertFalse(hold(c, S, 6, lv))                                       # closed below it
        S2 = series([(100, 100, 97, 99)])
        self.assertTrue(hold(c, S2, 0, lv))                                       # low 97 touched 97.64, closed 99 above
        self.assertFalse(hold(dict(c, ratio="zone"), S2, 0, lv))                  # low 97 broke 0.618 (97.64): not the zone
        S3 = series([(101, 101, 99, 100.5)])
        self.assertTrue(hold(dict(c, ratio="zone"), S3, 0, lv))
        self.assertFalse(hold(dict(c, ratio="zone"), series([(101, 101, 96, 100.5)]), 0, lv))   # broke 0.618
        self.assertTrue(hold(dict(c, dir="down"), series([(100, 102.5, 100, 101)]), 0, lv))   # 90 + 12.36 = 102.36

    def test_fib_last_swing_needs_the_leg(self):
        up_leg = line([100 + i for i in range(20)] + [112])                      # low first, then high 119: pullback to 112
        c = {"kind": "fib", "ratio": "0.382", "swing": "nswing", "n": 20, "mode": "hold", "dir": "up"}
        self.assertTrue(hold(c, series(up_leg), 20))
        self.assertFalse(hold(c, series(line([120 - i for i in range(20)] + [112])), 20))   # a down leg: no buy


class Patterns(unittest.TestCase):
    def test_candles(self):
        cases = {
            ("engulfing", "up"): [(100, 101, 99, 100), (101, 101.5, 99.5, 100), (99.8, 101.8, 99.6, 101.5)],
            ("engulfing", "down"): [(100, 101, 99, 100), (100, 101.5, 99.5, 101), (101.2, 101.4, 99.2, 99.6)],
            ("hammer", "up"): [(100, 101, 99, 100), (100, 100.5, 99, 100), (100, 100.2, 97, 100.1)],
            ("hammer", "down"): [(100, 101, 99, 100), (100, 100.5, 99, 100), (100, 103, 99.9, 100.1)],
            ("morning_star", "up"): [(100, 101, 99, 100), (104, 104.2, 99.8, 100), (99.8, 100, 99.4, 99.7), (99.8, 103, 99.7, 102.8)],
            ("piercing", "up"): [(100, 101, 99, 100), (104, 104.2, 99.8, 100), (99.5, 103, 99.4, 102.5)],
            ("three_soldiers", "up"): [(100, 101, 99, 100), (100, 101.1, 99.9, 101), (101, 102.1, 100.9, 102), (102, 103.1, 101.9, 103)],
            ("inside_break", "up"): [(100, 101, 99, 100), (100, 105, 95, 102), (101, 103, 98, 100), (100, 104, 99.5, 103.5)],
            ("marubozu", "down"): [(100, 101, 99, 100), (100, 101, 99, 100), (102, 102, 99, 99)],
            ("tweezer", "up"): [(100, 101, 99, 100), (101, 101.2, 98, 99), (99, 100.5, 98.05, 100.3)],
            ("doji", "up"): [(100, 101, 99, 100), (100, 101, 99, 100), (100, 101, 99, 100.05)],
        }
        for (name, d), rows in cases.items():
            S = series(rows)
            self.assertTrue(hold({"kind": "pattern", "name": name, "dir": d}, S, len(rows) - 1), (name, d))
            if name != "doji":
                self.assertFalse(hold({"kind": "pattern", "name": name, "dir": "down" if d == "up" else "up"}, S, len(rows) - 1), (name, d))
        self.assertFalse(hold({"kind": "pattern", "name": "doji"}, series([(1, 2, 0, 1)] * 3 + [(100, 102, 99, 101.8)]), 3))

    def test_double_bottom(self):
        closes = [110, 108, 106, 104, 102, 100, 102, 104, 106, 107, 106, 104, 102, 100.2, 102, 104, 106, 108]
        S = series(line(closes))
        c = {"kind": "chart", "name": "double_bottom", "dir": "up", "n": 30, "tol": 0.5}
        i = len(closes) - 1                                                        # 108 closes above the 107.2 neckline
        self.assertTrue(hold(c, S, i))
        self.assertFalse(hold(c, S, i - 1))                                        # 106: not yet
        self.assertFalse(hold(dict(c, tol=0.1), S, i))                             # lows 99.8 / 100 too far apart for 0.1%

    def test_range_triangle_flag_trend(self):
        box = line([100, 100.3, 99.8, 100.2, 99.9, 100.1, 100, 100.2, 99.9, 100.1, 101.5])
        S = series(box)
        self.assertTrue(hold({"kind": "chart", "name": "range_breakout", "dir": "up", "n": 10, "tol": 1}, S, 10))
        self.assertFalse(hold({"kind": "chart", "name": "range_breakout", "dir": "up", "n": 10, "tol": 0.2}, S, 10))
        tri = series(line([100, 102, 104, 106, 104.5, 103, 101, 102.5, 104, 105, 103.5, 102.5, 102, 103, 104, 103, 102.6, 103.5, 105.2]))
        self.assertEqual(tri.swings(18, 30), ([(3, 106.2), (9, 105.2), (14, 104.2)], [(6, 100.8), (12, 101.8)]))
        self.assertTrue(hold({"kind": "chart", "name": "triangle", "dir": "up", "n": 30}, tri, 18))      # past 104.2
        self.assertFalse(hold({"kind": "chart", "name": "triangle", "dir": "up", "n": 30}, tri, 17))
        legs, cl = [100, 106, 103, 109, 106, 112, 109, 111], []                   # 3-candle legs: higher highs and lows
        for a, b in zip(legs, legs[1:]):
            cl += [a + (b - a) * t / 3 for t in (1, 2, 3)]
        trend = series(line([100] + cl))
        i = len(cl)
        self.assertTrue(hold({"kind": "chart", "name": "hh_hl", "dir": "up", "n": 30}, trend, i))
        self.assertFalse(hold({"kind": "chart", "name": "hh_hl", "dir": "down", "n": 30}, trend, i))
        flag = line([100] * 16 + [102, 105, 108, 111, 114] + [113, 112.5, 112, 111.8] + [114.5], wick=0.1)
        self.assertTrue(hold({"kind": "chart", "name": "flag", "dir": "up", "n": 20}, series(flag), 25))
        self.assertFalse(hold({"kind": "chart", "name": "flag", "dir": "up", "n": 20}, series(flag[:-1] + [(111.8, 112, 111.5, 111.9)]), 25))


class Verdicts(unittest.TestCase):
    def test_volume_rules_on_the_index(self):
        s = dict(custom.TEMPLATE, conditions=[{"kind": "volume", "mult": 1.2}, {"kind": "candle", "color": "green"}],
                 stop={"type": "atr", "value": 1})
        rep = custom.run(s, videotest.demo_days(50, seed=2), 75, 40, "NIFTY")
        self.assertIn("Volume rules weren't checked: NIFTY has no volume", rep["verdict"][0])
        rep = custom.run_stocks(s, {"AAA": videotest.demo_days(50, seed=2, spot=500.0, wick=0.2, volume=True)}, 100000, 40)
        self.assertTrue(rep["volume"])
        self.assertFalse(any("weren't checked" in x for x in rep["verdict"]))

    def test_supertrend_trail(self):
        s = custom.clean(dict(custom.TEMPLATE, manage={"trail": "supertrend"}, stop={"type": "atr", "value": 3}))[0]
        self.assertIn("Supertrend", custom.describe(s)[-1])
        rep = custom.run(s, videotest.demo_days(80, seed=6), 75, 60)
        self.assertTrue(any(t["why"] == "Supertrend exit" for t in rep["trades"]))

    def test_spec_json_roundtrip(self):
        s = custom.clean(dict(custom.TEMPLATE, conditions=[{"kind": k} for k in list(custom.KINDS)[:12]]))[0]
        self.assertEqual(custom.clean(json.loads(json.dumps(s)))[0], s)


if __name__ == "__main__":
    unittest.main()
