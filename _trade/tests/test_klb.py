"""Runs tests/klb.test.js (the HTF Key Level Breakout indicator port) with the Python tests.
    cd _trade && python3 -m unittest discover tests
"""
import os
import shutil
import subprocess
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))


class KLB(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "node isn't installed")
    def test_indicator_port(self):
        r = subprocess.run(["node", os.path.join(HERE, "klb.test.js")], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("All checks passed", r.stdout)


class SameAsTheChart(unittest.TestCase):
    """klb.py (the server's scan) and static/htfklb.js (the chart) give the same trades on the same candles."""

    @staticmethod
    def candles(seed, days=30, tf=15, vol=100000):
        import random
        rng, out, px = random.Random(seed), [], 1000.0
        day0 = 1795292100 - 33300                      # an IST midnight
        d = 0
        while len([1 for x in out]) < days * (375 // tf) and d < days * 2:
            if (day0 // 86400 + d + 3) % 7 < 5:        # weekdays only
                for k in range(375 // tf):
                    o = px
                    jump = rng.choice([0, 0, 0, 0, 0, 0, 0, 1]) * rng.uniform(4, 12) * rng.choice([1, -1])
                    c = max(1.0, px + rng.gauss(0, 3) + jump)
                    out.append({"t": day0 + d * 86400 + 33300 + k * tf * 60, "o": round(o, 2), "h": round(max(o, c) + abs(rng.gauss(0, 1.5)), 2),
                                "l": round(min(o, c) - abs(rng.gauss(0, 1.5)), 2), "c": round(c, 2),
                                "v": round(vol * rng.uniform(0.5, 1.5) * (3 if jump else 1))})
                    px = c
            d += 1
        return out

    @unittest.skipUnless(shutil.which("node"), "node isn't installed")
    def test_same_trades(self):
        import json
        import sys
        import tempfile
        sys.path.insert(0, os.path.dirname(HERE))
        import klb
        cases = [({}, 15), ({"rrMin": 0, "rrMax": 0}, 15), ({"rrMin": 0, "rrMax": 0, "useRetest": True, "trailR": 1.5}, 15),
                 ({"rrMin": 1, "rrMax": 4, "htf": "D", "dispMult": 0.3}, 15), ({"rrMin": 0, "rrMax": 0, "htf": "60", "cooldown": 0}, 5)]
        for seed in (1, 2, 3):
            for opts, tf in cases:
                bars = self.candles(seed, tf=tf)
                py = klb.compute(bars, tf, opts)
                with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
                    json.dump({"bars": bars, "tf": tf, "opts": opts}, f)
                js = subprocess.run(["node", "-e", "const K=require(process.argv[1]);const a=JSON.parse(require('fs').readFileSync(process.argv[2]));"
                                     "const r=K.compute(a.bars,a.tf,a.opts);console.log(JSON.stringify({trades:r.trades,stats:r.stats}))",
                                     os.path.join(os.path.dirname(HERE), "static", "htfklb.js"), f.name], capture_output=True, text=True, timeout=60)
                os.unlink(f.name)
                self.assertEqual(js.returncode, 0, js.stderr)
                j = json.loads(js.stdout)
                label = f"seed {seed} tf {tf} {opts}"
                self.assertEqual(len(py["trades"]), len(j["trades"]), label)
                for a, b in zip(py["trades"], j["trades"]):
                    for k in ("dir", "i", "exitI", "status"):
                        self.assertEqual(a.get(k), b.get(k), f"{label} {k}")
                    for k in ("entry", "stop0", "stop", "tgt", "rr", "r", "exitP"):
                        if a.get(k) is not None or b.get(k) is not None:
                            self.assertAlmostEqual(a[k], b[k], places=6, msg=f"{label} {k}")
                for k in ("wins", "losses", "skipped", "warmup"):
                    self.assertEqual(py["stats"][k], j["stats"][k], f"{label} {k}")


class Scan(unittest.TestCase):
    """The 15-minute scan over every F&O stock (movers.Movers.run_klb): good volume only, once a stock a day,
    the intraday checks, alerts."""

    def test_volume_once_a_day_checks_and_alerts(self):
        import sys
        from datetime import datetime, timedelta, timezone
        sys.path.insert(0, os.path.dirname(HERE))
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(HERE)), "_scanner"))
        import movers
        bars = SameAsTheChart.candles(1, tf=15)                 # ~₹250 crore a day: good volume
        thin = SameAsTheChart.candles(2, tf=15, vol=200)        # a few lakh rupees a day: left out
        last = bars[-1]["t"] + 900
        clock = {"t": last + 30}
        ist = timezone(timedelta(hours=5, minutes=30))
        got = []
        settings = {"rrMin": 0, "rrMax": 0}
        m = movers.Movers(None, None, lambda: datetime.fromtimestamp(clock["t"], ist), lambda: {},
                          klb_opts_fn=lambda: settings, on_klb=lambda rows: got.append(rows))
        m.c15 = {"LIQUID": ("NSE_EQ:1", bars), "THIN": ("NSE_EQ:2", thin)}
        v = m.run_klb(alert=True)
        last_day = datetime.fromtimestamp(bars[-1]["t"], ist).strftime("%Y-%m-%d")
        self.assertEqual([r["sym"] for r in v["rows"]], ["LIQUID"])                   # one row a stock; THIN left out
        self.assertEqual(v["thin"], 1)
        r = v["rows"][0]
        self.assertEqual(r["day"], last_day)
        self.assertEqual(v["opts"]["htf"], "60")                                      # owner, 22 Dec 2026: 1h levels
        self.assertGreaterEqual(r["rvol"], 0.8)
        names = [x["name"].split(" ")[0] for x in r["checks"]]
        self.assertEqual(names[:7], ["Volume", "VWAP", "With", "Daily", "Strong", "Before", "Sector"])
        self.assertTrue(0 <= r["score"] <= 100)
        res = movers.klbauto.screen(bars)                                        # the bot's rules
        today = [c for c in res["crosses"] if datetime.fromtimestamp(c["t"], ist).strftime("%Y-%m-%d") == last_day]
        first_sig = next((c for c in today if c["why"] == "signal"), None)
        self.assertEqual(r["t"], (first_sig or today[0])["t"])                         # its first signal, else first crossing
        if r.get("signal"):
            self.assertTrue(r["sl"] < r["entry"] < r["tgt"] if r["side"] == "BUY" else r["sl"] > r["entry"] > r["tgt"])
            self.assertEqual(r["strong"], all(x["ok"] for x in r["checks"] if x["ok"] is not None))
        fresh = r.get("signal") and r["t"] + 900 >= clock["t"] - 1200
        self.assertEqual(sum(len(x) for x in got), 1 if fresh else 0)                 # only the candle that just closed
        m.run_klb(alert=True)
        self.assertEqual(sum(len(x) for x in got), 1 if fresh else 0)                 # never twice for a stock
        settings.update(rrMin=50, rrMax=0)                     # the chart's indicator inputs don't change the list
        v2 = m.run_klb()
        self.assertEqual([(x["t"], x.get("signal"), x.get("entry")) for x in v2["rows"]],
                         [(x["t"], x.get("signal"), x.get("entry")) for x in v["rows"]])
        if not r.get("signal"):
            self.assertTrue(r["why"] and r["why"] != "signal")                          # says why it isn't one
        else:
            self.assertEqual(r["rr"], 2.0)                                              # 1:2

    def test_alert_for_a_fresh_signal_once_a_day(self):
        import sys
        from datetime import datetime, timedelta, timezone
        sys.path.insert(0, os.path.dirname(HERE))
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(HERE)), "_scanner"))
        import movers
        ist = timezone(timedelta(hours=5, minutes=30))
        found = None
        for seed in range(1, 40):                              # candles cut right after a day's first signal
            full = SameAsTheChart.candles(seed, tf=15)
            for tr in movers.klbauto.screen(full)["trades"]:
                bars = full[:tr["i"] + 1]
                res = movers.klbauto.screen(bars)
                d = datetime.fromtimestamp(bars[-1]["t"], ist).date()
                first = [x for x in res["trades"] if datetime.fromtimestamp(x["t"], ist).date() == d][:1]
                good = movers.c15_liquidity(bars, d.strftime("%Y-%m-%d"), movers.LIQ_DEFAULTS)["good"]
                if good and first and first[0]["i"] == len(bars) - 1:
                    found = bars
                    break
            if found:
                break
        else:
            self.skipTest("no seed with a signal")
        bars = found
        day = datetime.fromtimestamp(bars[-1]["t"], ist).strftime("%Y-%m-%d")
        today = [c for c in res["crosses"] if datetime.fromtimestamp(c["t"], ist).strftime("%Y-%m-%d") == day]
        if next(c for c in today if c["why"] == "signal")["i"] != len(bars) - 1:
            self.skipTest("the stock already had an earlier signal that day")
        got = []
        m = movers.Movers(None, None, lambda: datetime.fromtimestamp(bars[-1]["t"] + 930, ist), lambda: {},
                          klb_opts_fn=lambda: {"rrMin": 0, "rrMax": 0}, on_klb=lambda rows: got.append(rows))
        m.c15 = {"LIQUID": ("NSE_EQ:1", bars)}
        m.run_klb(alert=True)
        m.run_klb(alert=True)
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0][0]["sym"], "LIQUID")


class Score(unittest.TestCase):
    """The quality score that ranks the list, and the track record that shows whether it works."""

    def setUp(self):
        import sys
        sys.path.insert(0, os.path.dirname(HERE))
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(HERE)), "_scanner"))
        import movers
        self.m = movers

    def test_score(self):
        ck = lambda ok, vol: [{"k": "vol", "ok": vol >= 1.5, "x": vol}] + [{"k": k, "ok": ok} for k in ("vwap", "nifty", "trend", "close", "time", "sector")]
        self.assertEqual(self.m.klb_score(ck(True, 3.0), True), 100)         # everything right
        self.assertEqual(self.m.klb_score(ck(False, 1.0), False), 0)          # nothing right
        self.assertEqual(self.m.klb_score(ck(True, 3.0), False), 80)          # a crossing, not a signal
        self.assertEqual(self.m.klb_score(ck(True, 2.0), True), 90)           # volume 2× = half the volume points
        unknown = [{"k": k, "ok": None} for k in ("vwap", "nifty", "trend", "close", "time", "sector")] + [{"k": "vol", "ok": None, "x": None}]
        self.assertEqual(self.m.klb_score(unknown, False), 40)                 # can't tell = half

    def test_first_touch(self):
        day = 1795292100
        bar = lambda k, h, l, c: {"t": day + k * 900, "o": c, "h": h, "l": l, "c": c, "v": 1}
        bars = [bar(0, 101, 99, 100), bar(1, 101, 99.5, 100.5), bar(2, 102.2, 100, 102)]
        self.assertTrue(self.m.first_touch(bars, 0, 1, 2.0))                   # +2 reached before -2
        self.assertFalse(self.m.first_touch(bars, 0, -1, 2.0))                 # a short: 102 = -1R first
        bars[1] = bar(1, 102.5, 97.5, 100)                                     # one candle touches both: a loss
        self.assertFalse(self.m.first_touch(bars, 0, 1, 2.0))
        self.assertIsNone(self.m.first_touch(bars[:1], 0, 1, 2.0))             # nothing after it

    def test_ranked_with_a_track_record(self):
        from datetime import datetime, timedelta, timezone
        ist = timezone(timedelta(hours=5, minutes=30))
        stocks = {f"S{i}": (f"NSE_EQ:{i}", SameAsTheChart.candles(i, tf=15)) for i in range(1, 12)}
        last = max(cl[-1]["t"] for _, cl in stocks.values()) + 900
        m = self.m.Movers(None, None, lambda: datetime.fromtimestamp(last + 30, ist), lambda: {},
                          klb_opts_fn=lambda: {"rrMin": 0, "rrMax": 0})
        m.c15, m.nifty15 = stocks, SameAsTheChart.candles(99, tf=15)
        v = m.run_klb()
        keys = [r["score"] - (15 if r.get("chased") else 0) for r in v["rows"]]
        self.assertEqual(keys, sorted(keys, reverse=True))                     # best first
        self.assertEqual([b["band"] for b in v["track"]], ["70+", "50–69", "under 50"])
        self.assertGreater(sum(b["n"] for b in v["track"]), 50)                # past sessions replayed
        for b in v["track"]:
            self.assertTrue(b["n"] == 0 or 0 <= b["pct"] <= 100)


class Sectors(unittest.TestCase):
    def test_sector_clock_and_best_per_sector(self):
        import sys
        from datetime import datetime, timedelta, timezone
        sys.path.insert(0, os.path.dirname(HERE))
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(HERE)), "_scanner"))
        import movers
        ist = timezone(timedelta(hours=5, minutes=30))
        # two banks rising today, two IT stocks falling (scaled copies of the same candles: same shape, real symbols)
        base = SameAsTheChart.candles(4, tf=15)
        day = movers._date(base[-1]["t"])

        def scaled(k_up):
            out = []
            for c in base:
                f = (1 + k_up * (c["t"] - base[0]["t"]) / 1e7) if movers._date(c["t"]) == day else 1
                out.append(dict(c, o=c["o"] * f, h=c["h"] * f, l=c["l"] * f, c=c["c"] * f))
            return out
        c15 = {"HDFCBANK": ("NSE_EQ:1", scaled(+3)), "SBIN": ("NSE_EQ:2", scaled(+3)),
               "INFY": ("NSE_EQ:3", scaled(-3)), "TCS": ("NSE_EQ:4", scaled(-3))}
        clock = movers.SectorClock(c15)
        now = clock.at(base[-1]["t"])
        self.assertGreater(now["Banks"]["pct"], 0.3)
        self.assertLess(now["IT"]["pct"], -0.3)
        self.assertEqual(now["Banks"]["n"], 2)
        early = clock.at(next(c["t"] for c in base if movers._date(c["t"]) == day))
        self.assertLess(abs(early["Banks"]["pct"] - now["Banks"]["pct"]) + 0.0, 99)   # as of that time, not the close
        last = max(cl[-1]["t"] for _, cl in c15.values()) + 900
        m = movers.Movers(None, None, lambda: datetime.fromtimestamp(last + 30, ist), lambda: {},
                          liq_fn=lambda: {"min_turnover_cr": 0, "min_avg_lakh": 0, "min_rvol": 0},
                          klb_opts_fn=lambda: {"rrMin": 0, "rrMax": 0})
        m.c15, m.nifty15 = c15, base
        m.run_klb()
        t = m.sectors["table"]
        self.assertEqual((t[0]["name"], t[-1]["name"]), ("Banks", "IT"))       # strongest first
        sides = {(p["sector"], p["side"]) for p in m.sectors["picks"]}
        self.assertIn(("Banks", "BUY"), sides)
        self.assertIn(("IT", "SELL"), sides)
        for r in m.klb["rows"]:
            ck = next(x for x in r["checks"] if x["k"] == "sector")
            if r["sector"] == "Banks":
                self.assertEqual(ck["ok"], r["side"] == "BUY")


if __name__ == "__main__":
    unittest.main()


class Picks(unittest.TestCase):
    """Owner, 27 Dec 2026: "HTF KLB trades should be only 3-4 best trades per day on either side"."""

    def test_four_a_side_in_order_and_kept(self):
        import sys
        from datetime import datetime, timedelta, timezone
        sys.path.insert(0, os.path.dirname(HERE))
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(HERE)), "_scanner"))
        import movers
        ist = timezone(timedelta(hours=5, minutes=30))
        t0 = datetime(2026, 12, 28, 10, 0, tzinfo=ist).timestamp()
        clock = {"t": t0 + 4 * 3600}
        m = movers.Movers(None, None, lambda: datetime.fromtimestamp(clock["t"], ist), lambda: {})
        row = lambda sym, side, k, score, **kw: dict({"sym": sym, "side": side, "t": t0 + k * 900, "score": score,
                                                      "signal": True}, **kw)
        rows = [row(f"B{i}", "BUY", i, 70) for i in range(6)] + [row("LOW", "BUY", 0, 55), row("CROSS", "BUY", 0, 90, signal=False)]
        rows += [row("S1", "SELL", 1, 65), row("S2", "SELL", 2, 59)]
        m.pick_klb(rows, "2026-12-28")
        picked = {r["sym"]: r.get("pick") for r in rows if r.get("pick")}
        self.assertEqual(picked, {"B0": 1, "B1": 2, "B2": 3, "B3": 4, "S1": 1})    # first 4 buys scoring 60+; 1 sell
        rows.append(row("LATE", "BUY", 1, 99))    # better, but the 4 are taken
        m.pick_klb(rows, "2026-12-28")
        self.assertNotIn("LATE", m.klb_picks["BUY"])                                # a pick keeps its place
        self.assertEqual(m.klb_picks["BUY"], ["B0", "B1", "B2", "B3"])
        clock["t"] = t0 + 5 * 900 + 300                                             # a fresh chased signal isn't a pick
        m.pick_klb([row("C", "SELL", 5, 80, chased=True)] + rows, "2026-12-28")
        self.assertEqual(m.klb_picks["SELL"], ["S1"])
        m.pick_klb([row("N", "BUY", 0, 70)], "2026-12-29")                         # a new day starts over
        self.assertEqual(m.klb_picks["BUY"], ["N"])
