"""The index day setup (daysetup.py): the noise area, the trades it takes, its variants, and the live desk.
    cd _options && python3 -m unittest discover tests
"""
import os
import sys
import tempfile
import unittest
from datetime import date, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import daysetup as ds  # noqa: E402
import videotest  # noqa: E402

OPEN = 9 * 60 + 15
TODAY = date(2026, 12, 9)


def m_of(hh, mm):
    return hh * 60 + mm


def make_day(path, start=25000.0):
    """75 five-minute candles; path(i) is the close as a fraction of the open (candle i starts at 9:15 + 5i)."""
    bars, prev = [], start
    for i in range(75):
        c = round(start * (1 + path(i)), 2)
        bars.append((OPEN + 5 * i, prev, max(prev, c) + 1, min(prev, c) - 1, c))
        prev = c
    return bars


def quiet(i):
    return 0.001 if i % 2 else -0.001                         # every candle 0.1% from the open: sigma is 0.1% everywhere


def history(n=14):
    return [make_day(quiet) for _ in range(n)]


def trend_up(i):
    """Opens flat, breaks out by 10:00, climbs to +0.8% by 12:30, then falls back to the open by 14:00."""
    m = OPEN + 5 * i
    if m < m_of(9, 50):
        return 0.0003 * (i % 2)
    if m <= m_of(12, 25):
        return 0.0015 + 0.0065 * (m - m_of(9, 50)) / (m_of(12, 25) - m_of(9, 50))
    return max(0.0, 0.008 - 0.008 * (m - m_of(12, 25)) / 90)


class NoiseArea(unittest.TestCase):
    def test_sigma_and_boundaries(self):
        sig = ds.noise(history())
        self.assertAlmostEqual(sig[m_of(10, 0)], 0.001)
        self.assertEqual(ds.noise(history(5)), {})                # too little history: no area, no trades
        bars = make_day(trend_up)
        m, up, lo, avg = ds.area(bars, 24900.0, sig)[0]
        self.assertAlmostEqual(up, 25000 * 1.001)                 # the higher of open and yesterday's close
        self.assertAlmostEqual(lo, 24900 * 0.999)                 # the lower of the two

    def test_trend_day_is_held_until_the_trend_ends(self):
        tr = ds.replay_day(make_day(trend_up), history(), 25000.0)
        self.assertEqual(len(tr), 1)
        t = tr[0]
        self.assertEqual((t["side"], t["in"]), (1, "10:00"))      # the first half-hour check after the break
        self.assertEqual((t["why"], t["out"]), ("trend", "13:30"))  # no target: out when back under the day's average
        self.assertGreater(t["pts"], 20)                          # it gives back part of the move: the price of no target
        self.assertLess(t["stop"], t["level"])                    # fixed stop one noise width under the boundary
        self.assertAlmostEqual(t["level"] - t["stop"], 25.0, delta=0.1)

    def test_fixed_target_variant(self):
        nab = ds.replay_day(make_day(trend_up), history(), 25000.0)[0]
        t = ds.replay_day(make_day(trend_up), history(), 25000.0, "t2r")[0]
        self.assertEqual((t["why"], t["r"]), ("target", 2.0))                   # out at 2R, before the trend ended
        self.assertEqual(t["exit"], t["target"])
        self.assertLess(t["m_out"], nab["m_out"])
        self.assertGreaterEqual(nab["best_r"], 3)                                 # the open target was 3.7R up at best
        self.assertLess(nab["r"], 1)                                              # ... and kept 0.56R of it

    def test_stop_to_entry_variant(self):
        def pop(i):                                                               # up 1.5R by 10:15, then back under the entry
            m = OPEN + 5 * i
            if m < m_of(9, 50):
                return 0.0003 * (i % 2)
            if m <= m_of(10, 15):
                return 0.0017 + (0.0025 * (m - m_of(9, 55)) / 20 if m > m_of(9, 55) else 0)
            return 0.0013
        nab = ds.replay_day(make_day(pop), history(), 25000.0)[0]
        be = ds.replay_day(make_day(pop), history(), 25000.0, "be")[0]
        self.assertGreaterEqual(be["best_r"], 1)
        self.assertEqual((be["why"], be["stop"]), ("stop", be["entry"]))         # stop moved to the entry, hit on a close
        self.assertLess(be["m_out"], nab["m_out"])
        self.assertAlmostEqual(be["r"], (be["exit"] - be["entry"]) / (be["entry"] - nab["stop"]), places=2)  # R on the first risk

    def test_quiet_day_takes_nothing(self):
        self.assertEqual(ds.replay_day(make_day(quiet), history(), 25000.0), [])

    def test_mirror_short(self):
        tr = ds.replay_day(make_day(lambda i: -trend_up(i)), history(), 25000.0)
        self.assertEqual((tr[0]["side"], tr[0]["in"], tr[0]["why"]), (-1, "10:00", "trend"))
        self.assertGreater(tr[0]["pts"], 20)

    def test_fixed_stop_on_any_close(self):
        def spike(i):
            m = OPEN + 5 * i
            if m < m_of(9, 55):
                return 0.0
            return 0.0015 if m < m_of(10, 5) else -0.002          # broke out at 10:00, collapsed by 10:05: not a half hour
        tr = ds.replay_day(make_day(spike), history(), 25000.0)
        self.assertEqual((tr[0]["why"], tr[0]["out"]), ("stop", "10:10"))
        self.assertLess(tr[0]["r"], -1)

    def test_square_off_and_open_trade(self):
        def up_all_day(i):
            return 0.0 if OPEN + 5 * i < m_of(9, 50) else 0.002 + 0.0001 * i
        bars = make_day(up_all_day)
        tr = ds.replay_day(bars, history(), 25000.0)
        self.assertEqual((tr[0]["why"], tr[0]["out"]), ("15:15", "15:15"))
        live = ds.replay_day(bars[:30], history(), 25000.0)       # part of the day: the trade is still open
        self.assertEqual((live[0]["why"], live[0]["exit"]), ("open", None))

    def test_at_most_two_trades(self):
        def chop(i):
            m = OPEN + 5 * i
            return 0.003 if (m + 5) // 30 % 2 else -0.003           # crosses both ways every half hour
        tr = ds.replay_day(make_day(chop), history(), 25000.0)
        self.assertEqual(len(tr), ds.MAX_TRADES)


class Variants(unittest.TestCase):
    def test_first_half_hour_filter(self):
        def down_then_up(i):
            m = OPEN + 5 * i
            return -0.0008 if m <= m_of(9, 40) else trend_up(i)
        self.assertEqual(ds.replay_day(make_day(down_then_up), history(), 25000.0, "first30"), [])
        self.assertEqual(len(ds.replay_day(make_day(trend_up), history(), 25000.0, "first30")), 1)

    def test_sweep_of_yesterdays_high(self):
        prev = make_day(quiet)                                    # yesterday's high: 25026
        bars = make_day(lambda i: 0.0)
        m, o, h, l, c = bars[10]
        bars[10] = (m, o, 25060.0, l, o - 5)                       # pokes 34 points above, closes back under, red
        tr = ds.replay_day(bars, history(13) + [prev], 25000.0, "sweep")
        self.assertEqual((tr[0]["side"], tr[0]["level"]), (-1, 25026.0))
        self.assertGreater(tr[0]["stop"], 25060)
        self.assertAlmostEqual(tr[0]["entry"] - tr[0]["target"], 2 * (tr[0]["stop"] - tr[0]["entry"]), delta=0.05)

    def test_order_block_waits_for_the_return(self):
        bars = make_day(trend_up)
        self.assertEqual(ds.replay_day(bars, history(), 25000.0, "ob"), [])   # never came back: no trade
        b = list(bars)
        i = (m_of(9, 50) - OPEN) // 5                             # a red candle just before the break...
        m, o, h, l, c = b[i]
        b[i] = (m, c + 10, c + 11, c - 1, c)
        tr = ds.replay_day(b, history(), 25000.0, "ob")           # the slow climb dips back into it at once
        self.assertEqual((tr[0]["setup"], tr[0]["side"]), ("ob", 1))
        self.assertGreater(tr[0]["m_in"], m_of(9, 55))            # after the break, never on it
        self.assertLess(tr[0]["stop"], b[i][3])


class Backtest(unittest.TestCase):
    def test_report(self):
        rep = ds.run(videotest.demo_days(140), 75, 120)
        self.assertEqual(rep["sessions"], 120)
        self.assertEqual([r["key"] for r in rep["rows"]], list(ds.VARIANTS))
        nab = rep["rows"][0]
        self.assertGreater(nab["trades"], 30)
        for t in rep["trades"]:
            self.assertEqual(t["net"], round(t["pts"] * 75 - videotest.costs(t["entry"], t["exit"], 75)))
        self.assertTrue(rep["verdict"][0].startswith("The setup:"))
        # a random walk has no edge: the honest verdict is not "trade it"
        self.assertFalse(ds.passes(nab) and nab["pf"] > 1.3 and "passes" in rep["verdict"][1])

    def test_trend_days_make_money(self):
        days, d = {}, date(2026, 6, 1)
        for k in range(40):
            d += timedelta(days=1 + (d.weekday() == 4) * 2)
            days[d] = make_day((lambda i: trend_up(i) if i < 40 else max(0.006, trend_up(i))) if k % 2 else (lambda i: 0.0003 * (-1) ** i))
        rep = ds.run(days, 75, 25)
        nab = rep["rows"][0]
        self.assertGreater(nab["net"], 0)
        self.assertEqual(nab["stops"], 0)


class LiveDesk(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.px = {}

    def quote(self, e, k, kind):
        return self.px.get("now")

    def feed(self, desk, bars, upto=None):
        alerts, marks = [], []
        for n in range(1, (upto or len(bars)) + 1):
            self.px["now"] = 100.0 + (bars[n - 1][4] - 25000)       # the call moves with the index
            a, mk = desk.on_candle(TODAY, history(), 25000.0, bars[:n], "2026-12-15", 75, self.quote, "NIFTY",
                                   lambda a, b, lot: 50.0)
            alerts += a
            marks = mk
        return alerts, marks

    def test_entry_then_exit(self):
        bars = make_day(trend_up)
        alerts, _ = self.feed(ds.Desk("NIFTY", self.tmp, 50), bars)
        self.assertEqual([a["kind"] for a in alerts], ["entry", "exit"])
        e, x = alerts[0]["trade"], alerts[1]["trade"]
        self.assertEqual((e["setup"], e["leg"], e["in"], e["target"]), ("nab", "BUY 25050 CE", "10:00", None))
        self.assertIn("Noise-area breakout", alerts[0]["body"])
        self.assertIn("Target open", alerts[0]["body"])
        self.assertEqual(x["why"], "trend")
        self.assertEqual(x["net"], round((x["px_out"] - e["px_in"]) * 75 - 50))
        self.assertTrue(alerts[1]["title"].endswith("trend over"))

    def test_restart_sends_nothing_twice_and_marks_the_open_trade(self):
        bars = make_day(trend_up)
        a1, marks = self.feed(ds.Desk("NIFTY", self.tmp, 50), bars, 25)
        self.assertEqual([a["kind"] for a in a1], ["entry"])
        self.assertTrue(marks and marks[0]["open"])
        a2, _ = self.feed(ds.Desk("NIFTY", self.tmp, 50), bars)     # a new desk reads the day's file
        self.assertEqual([a["kind"] for a in a2], ["exit"])

    def test_a_late_start_does_not_chase(self):
        bars = make_day(trend_up)
        desk = ds.Desk("NIFTY", self.tmp, 50)
        self.px["now"] = 150.0
        a, _ = desk.on_candle(TODAY, history(), 25000.0, bars[:40], "2026-12-15", 75, self.quote, "NIFTY", lambda *x: 0)
        self.assertEqual(a, [])                                    # entered at 10:00, it's now 12:35: not bought late

    def test_no_price_waits_for_the_next_candle(self):
        bars = make_day(trend_up)
        desk = ds.Desk("NIFTY", self.tmp, 50)
        n = (m_of(9, 55) - OPEN) // 5 + 1
        self.px["now"] = None
        a, _ = desk.on_candle(TODAY, history(), 25000.0, bars[:n], "2026-12-15", 75, self.quote, "NIFTY", lambda *x: 0)
        self.assertEqual(a, [])
        self.px["now"] = 120.0
        a, _ = desk.on_candle(TODAY, history(), 25000.0, bars[:n + 1], "2026-12-15", 75, self.quote, "NIFTY", lambda *x: 0)
        self.assertEqual([x["kind"] for x in a], ["entry"])


class Group(unittest.TestCase):
    def test_group_and_split(self):
        from datetime import datetime
        rows = []
        for d, day in ((date(2026, 12, 8), make_day(quiet)), (TODAY, make_day(trend_up)[:10])):
            for m, o, h, l, c in day:
                t = int(datetime(d.year, d.month, d.day, m // 60, m % 60, tzinfo=ds.IST).timestamp())
                rows.append((t, o, h, l, c))
        days = ds.group(rows, now_ts=rows[-1][0] + 299)            # the last candle hasn't closed yet
        hist, pc, bars = ds.split(days, TODAY)
        self.assertEqual((len(hist), len(bars)), (1, 9))
        self.assertEqual(pc, hist[-1][-1][4])


class ThroughTheServer(unittest.TestCase):
    """The server's own snapshot() with a pretend Dhan: only the day setup trades, on paper and in the alerts."""

    @classmethod
    def setUpClass(cls):
        tmp = tempfile.mkdtemp()
        os.environ.update(OPT_DATA_DIR=tmp, OPT_SHARED_SETTINGS=os.path.join(tmp, "none.json"))
        sys.modules.pop("server", None)
        import server
        cls.s = server

    def test_a_trend_day(self):
        s, bars = self.s, make_day(trend_up)
        self.assertFalse(s.LEGACY_INDEX)
        hist = {TODAY - timedelta(days=k + 1): day for k, day in enumerate(history(15))}
        s.demo = lambda: False
        s.expiries = lambda n: [TODAY.isoformat(), "2026-12-16"]          # expiry day: the option bought is next week's
        s.prev_day_hlc = lambda n, d: None
        s.daily_closes = lambda n: []
        s.index_candles = lambda n, d, m: {**hist, TODAY: [b for b in bars if b[0] <= m]}
        now, asked = {}, []

        def chain_call(path, body):
            asked.append(body["Expiry"])
            sp = now["spot"]
            return {"data": {"last_price": sp, "oc": {f"{k:.6f}": {"ce": {"last_price": max(5.0, 120 + sp - k), "oi": 1000, "implied_volatility": 12},
                                                                     "pe": {"last_price": max(5.0, 120 + k - sp), "oi": 1000, "implied_volatility": 12}}
                                                    for k in range(int(sp) // 50 * 50 - 500, int(sp) // 50 * 50 + 550, 50)}}}
        s.chain_call = chain_call
        for m, o, h, l, c in bars:
            now["spot"] = c
            s.snapshot("NIFTY", TODAY, m)
        self.assertIn("2026-12-16", asked)
        r = s.PAPER.report()
        self.assertEqual([c["setup"] for c in r["closed"]], ["nab"])      # the old setups are not traded any more
        self.assertEqual(r["open"], [])
        c = r["closed"][0]
        self.assertEqual((c["leg"], c["in"]), ("BUY 25050 CE", "10:00"))
        self.assertGreater(c["pnl"], 0)
        hist_a = s.alert_history()
        self.assertEqual(len([h for h in hist_a if h["title"].startswith("BOUGHT")]), 1)
        self.assertEqual(len([h for h in hist_a if h["title"].startswith("SOLD")]), 1)
        self.assertFalse(any(h["title"].startswith("Not taken") for h in hist_a))
        self.assertEqual(s.btst_load()["open"], {})                       # no BTST entry at 15:20
        st = s.daysetup_state("NIFTY")
        self.assertIsInstance(st["today"], list)

    def test_backtest_job_in_demo(self):
        s = self.s
        s.demo = lambda: True
        s.daysetup_job("BANKNIFTY", 80)
        st = s.daysetup_state("BANKNIFTY")
        self.assertIsNone(st["error"])
        self.assertEqual((st["report"]["sessions"], st["report"]["index"], st["report"]["demo"]), (80, "BANK NIFTY", True))


if __name__ == "__main__":
    unittest.main()
