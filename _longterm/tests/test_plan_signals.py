"""Buy/exit signals, the planner, and the Interact endpoints (in process, demo data)."""
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import demo  # noqa: E402
import fundamentals as F  # noqa: E402
import planner  # noqa: E402
import scoring as S  # noqa: E402
import signals  # noqa: E402
import technicals as T  # noqa: E402

DAY = 86400


def series(closes, vols=None, lows=None):
    return [{"t": 1_700_000_000 + i * DAY, "c": c, "h": c * 1.005, "l": (lows[i] if lows else c * 0.995),
             "v": (vols[i] if vols else 1000)} for i, c in enumerate(closes)]


def kinds(closes, **kw):
    return {s["kind"] for s in signals.detect(series(closes, **kw))}


class Signals(unittest.TestCase):
    def test_uptrend_start(self):
        closes = [100 - i * 0.12 for i in range(100)] + [87.5] * 200 + [90.0]    # fall, a long flat base, a jump
        self.assertIn("uptrend", kinds(closes))
        self.assertNotIn("uptrend", kinds(closes[:-1] + [87.4]))

    def test_breakout_needs_volume(self):
        closes = [100 + (i % 10) * 0.1 for i in range(300)] + [103.0]
        self.assertNotIn("breakout", kinds(closes))
        vols = [1000] * 300 + [2500]
        self.assertIn("breakout", kinds(closes, vols=vols))

    def test_support_bounce(self):
        closes = [100 * 1.002 ** i for i in range(300)]
        d50 = sum(closes[-50:]) / 50
        lows = [c * 0.995 for c in closes]
        for j in range(-4, -1):                                   # dip to the 50-day average, closes hold above
            closes[j] = d50 * 1.01
            lows[j] = d50 * 1.005
        closes[-1] = d50 * 1.04                                   # back above yesterday's high
        self.assertIn("support", kinds(closes, lows=lows))

    def test_breakdown_and_death(self):
        closes = [100 * 1.001 ** i for i in range(300)] + [100 * 1.001 ** 300 * 0.8]
        self.assertIn("breakdown", kinds(closes))
        self.assertEqual(signals.detect(series(closes[:100])), [])

    def test_stretched(self):
        closes = [100.0] * 260 + [100 * 1.04 ** i for i in range(1, 15)]
        hits = [signals.detect(series(closes[:n])) for n in range(261, len(closes) + 1)]
        self.assertEqual(sum(1 for h in hits if any(s["kind"] == "stretched" for s in h)), 1)   # fires once

    def test_holding_trailing_stop(self):
        cs = series([100, 120, 150, 140, 115])
        v = signals.holding_view(cs, 100, cs[0]["t"], "3-5")
        self.assertEqual(v["peak"], 150)
        self.assertEqual(v["stop"], 120)                           # 20% under the highest close
        self.assertTrue(v["stop_hit"] and v["stop_hit_today"])
        self.assertEqual(v["gain_pct"], 15.0)


def demo_rows():
    idx = [c["c"] for c in demo.index_candles()]
    rows = []
    for sym, name, _ in demo.universe():
        d = demo.fundamentals(sym, name)
        m = F.metrics(d)
        t = T.analyse(demo.candles(sym, d["top"]["price"], d["kind"]), idx)
        mc = m["market_cap"]
        cap = "large" if mc >= 100000 else "mid" if mc >= 33000 else "small" if mc >= 10000 else "micro"
        rows.append({"sym": sym, "name": name, "m": m, "t": t, "s": S.score(m, t), "cap": cap, "sector": d["industry"]})
    return rows


class Planner(unittest.TestCase):
    rows = demo_rows()

    def test_fits_the_money(self):
        for cap in (50000, 300000, 2500000):
            p = planner.build(self.rows, {"capital": cap, "horizon": "3-5", "risk": "medium"})
            self.assertTrue(p["picks"])
            self.assertLessEqual(len(p["picks"]), planner.how_many(cap))
            self.assertLessEqual(p["invested"], cap)
            self.assertEqual(p["invested"] + p["cash"], cap)
            for x in p["picks"]:
                self.assertLessEqual(x["shares"] * x["price"], x["amount"] + 0.01)
                self.assertGreaterEqual(x["score"], 55)
                self.assertTrue(x["exit"] and x["action"])

    def test_risk_sets_sizes(self):
        low = planner.build(self.rows, {"capital": 1e6, "risk": "low"})
        self.assertTrue(all(x["cap"] in ("large", "mid") for x in low["picks"]))
        high = planner.build(self.rows, {"capital": 1e6, "risk": "high"})
        self.assertTrue(any(x["cap"] == "small" for x in high["picks"]))

    def test_sectors_and_spread(self):
        p = planner.build(self.rows, {"capital": 1e6, "sectors": ["FMCG", "Pharma"]})
        self.assertTrue(p["picks"] and all(x["sector"] in ("FMCG", "Pharma") for x in p["picks"]))
        p = planner.build(self.rows, {"capital": 1e7})
        counts = {}
        for x in p["picks"]:
            counts[x["sector"]] = counts.get(x["sector"], 0) + 1
        self.assertLessEqual(max(counts.values()), max(2, -(-planner.how_many(1e7) * 25 // 100)))

    def test_horizon_changes_parts_and_stop(self):
        a = planner.build(self.rows, {"capital": 5e5, "horizon": "1-3"})
        b = planner.build(self.rows, {"capital": 5e5, "horizon": "5+"})
        self.assertEqual((a["parts"], a["trail"]), (2, 15))
        self.assertEqual((b["parts"], b["trail"]), (4, 25))

    def test_bad_input(self):
        p = planner.clean({"capital": "abc", "horizon": "x", "risk": None})
        self.assertEqual((p["capital"], p["horizon"], p["risk"]), (5000.0, "3-5", "medium"))


class Endpoints(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        os.environ.update(LT_DATA_DIR=cls.tmp.name, LT_DEMO="1", LT_SHARED_SETTINGS=os.path.join(cls.tmp.name, "x.json"))
        import importlib
        import server
        cls.srv = importlib.reload(server)
        cls.srv.load_universe()

    def test_flow(self):
        srv, dev = self.srv, "test-device-0001"
        code, plan = srv.post_me("/api/plan", {"device": dev, "capital": 400000, "horizon": "5+", "risk": "low"})
        self.assertEqual(code, 200)
        self.assertTrue(plan["picks"])
        sym = plan["picks"][0]["sym"]
        self.assertEqual(srv.post_me("/api/me/holding", {"device": dev, "sym": sym, "price": 100, "qty": 3})[0], 200)
        self.assertEqual(srv.post_me("/api/me/holding", {"device": dev, "sym": sym, "price": "x"})[0], 400)
        srv.post_me("/api/me/holding", {"device": dev, "sym": sym, "price": 100, "qty": 3})
        srv.post_me("/api/me/watch", {"device": dev, "watch": ["AURORA", "<bad>"]})
        srv.run_signals(notify=False)
        me = srv.me(dev)
        self.assertEqual(me["prefs"]["horizon"], "5+")
        self.assertEqual(me["watch"], ["AURORA"])
        self.assertEqual(me["holdings"][0]["sym"], sym)
        self.assertIn("advice", me["holdings"][0])
        self.assertTrue(me["market"])
        self.assertTrue(all(x["good"] and x["side"] == "buy" for x in me["market"]))
        self.assertFalse(me["push"]["available"])                 # demo: no alerts
        self.assertEqual(srv.post_me("/api/push/subscribe", {"device": dev, "subscription": {}})[0], 400)
        srv.post_me("/api/me/holding", {"device": dev, "sym": sym, "remove": True})
        self.assertEqual(srv.me(dev)["holdings"], [])
        self.assertEqual(srv.post_me("/api/plan", {"device": "x"})[0], 400)
        self.assertTrue(os.path.exists(os.path.join(self.tmp.name, "devices.json")))

    def test_notify_targets_only_that_phone(self):
        srv = self.srv
        sent = []
        srv.PUSH.send = lambda title, body, tag="", url="/", only=None: sent.append((title, only))
        dev = srv.device("phone-a-123456")
        dev.update(endpoint="https://push.example/a", watch=["AURORA"], holdings=[])
        srv.device("phone-b-123456").update(endpoint="https://push.example/b", watch=["BANYAN"])
        today = [{"sym": "AURORA", "kind": "support", "side": "buy", "title": "Bounced off support", "text": "held",
                  "name": "Aurora", "day": "2026-12-01", "good": True, "score": 80}]
        srv.SIGS["day"] = "2026-12-01"
        srv.notify_devices(today, {})
        self.assertEqual(sent, [("Buy signal · AURORA: Bounced off support", ["https://push.example/a"])])
        srv.notify_devices(today, {})                             # never the same alert twice
        self.assertEqual(len(sent), 1)


if __name__ == "__main__":
    unittest.main()
