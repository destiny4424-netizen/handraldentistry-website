"""NIFTY / BANK NIFTY setups (indexsetup.py) and the odds grade (odds.grade).
    cd _trade && python3 -m unittest discover tests
"""
import os
import random
import sys
import unittest
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import indexsetup                                        # noqa: E402
import odds                                              # noqa: E402

IST = timezone(timedelta(hours=5, minutes=30))
TODAY = datetime(2026, 12, 11, tzinfo=IST)               # a Friday


def history(days=20, seed=4, base=100.0, swing=0.0015):
    """`days` weekday sessions of 75 five-minute candles before TODAY (a random walk)."""
    rnd, out, px, d, dates = random.Random(seed), [], base, TODAY - timedelta(days=1), []
    while len(dates) < days:
        if d.weekday() < 5:
            dates.append(d)
        d -= timedelta(days=1)
    for day in reversed(dates):
        for k in range(75):
            o = px
            c = o * (1 + rnd.gauss(0, swing))
            out.append({"t": int(day.replace(hour=9, minute=15).timestamp()) + 300 * k, "o": o,
                        "h": max(o, c) * 1.0005, "l": min(o, c) * 0.9995, "c": c, "v": 0})
            px = c
    return out, px


def today(path, start=(9, 15)):
    """Today's 5-minute candles from (o, h, l, c) tuples."""
    t0 = int(TODAY.replace(hour=start[0], minute=start[1]).timestamp())
    return [{"t": t0 + 300 * i, "o": o, "h": h, "l": l, "c": c, "v": 0} for i, (o, h, l, c) in enumerate(path)]


def breakout_day(p):
    """Opening range p–p+1 (9:15–9:30), a 15-min close above it (9:45), a dip back to it that holds (10:00),
    a close above the dip's high (10:15): break -> retest -> confirm of the opening range high."""
    hi = p + 1
    path = [(p, p + 0.6, p - 0.05, p + 0.5), (p + 0.5, hi, p + 0.3, p + 0.7), (p + 0.7, p + 0.9, p + 0.2, p + 0.8),   # 9:15 OR
            (p + 0.8, hi + 0.3, p + 0.8, hi + 0.2), (hi + 0.2, hi + 0.5, hi + 0.1, hi + 0.4), (hi + 0.4, hi + 0.6, hi + 0.3, hi + 0.5),  # 9:30 break
            (hi + 0.5, hi + 0.5, hi + 0.02, hi + 0.1), (hi + 0.1, hi + 0.3, hi + 0.0, hi + 0.2), (hi + 0.2, hi + 0.4, hi + 0.1, hi + 0.3),  # 9:45 retest
            (hi + 0.3, hi + 0.8, hi + 0.3, hi + 0.7), (hi + 0.7, hi + 1.0, hi + 0.6, hi + 0.9), (hi + 0.9, hi + 1.0, hi + 0.8, hi + 0.95)]  # 10:00 confirm
    return today(path)


class Index(unittest.TestCase):
    def test_fifteen_only_closed(self):
        b5 = today([(1, 2, 0.5, 1.5)] * 7)
        b15 = indexsetup.fifteen(b5, int(TODAY.replace(hour=9, minute=50).timestamp()))
        self.assertEqual(len(b15), 2)                         # 9:15 and 9:30; 9:45 is still forming
        self.assertEqual(b15[0]["h"], 2)

    def test_cpr_and_pivots_from_yesterday(self):
        hist, _ = history(3)
        lv = indexsetup.day_levels(indexsetup.fifteen(hist, 2e9), TODAY.date())
        y = [b for b in hist if datetime.fromtimestamp(b["t"], IST).date() == (TODAY - timedelta(days=1)).date()]
        H, L, C = max(b["h"] for b in y), min(b["l"] for b in y), y[-1]["c"]
        P = (H + L + C) / 3
        self.assertAlmostEqual(lv["pivot"], P, 6)
        self.assertAlmostEqual(lv["r1"], 2 * P - L, 6)
        self.assertGreaterEqual(lv["tc"], lv["bc"])

    def test_opening_range_break_retest_confirm(self):
        hist, last = history()
        bars = hist + breakout_day(round(last, 2))
        v = indexsetup.analyse("NIFTY", bars, TODAY.replace(hour=10, minute=16), odds_n=500)
        r = next(r for r in v["rows"] if "Opening range high" in r["name"])
        self.assertEqual((r["side"], r["status"], r["at"]), ("BUY", "confirmed", "10:15"))
        self.assertLess(r["sl"], r["entry"])
        self.assertGreater(r["t2"], r["t1"])
        self.assertIn(r["verdict"], ("trade", "skip"))
        if r.get("odds"):                                     # the verdict follows the odds grade
            self.assertEqual(r["verdict"] == "skip", r["odds"]["grade"]["word"] == "avoid")
            self.assertEqual(r["odds"]["n"], 500)
        self.assertFalse(any(x["name"] == "Opening range high" and x["side"] == "SELL" for x in v["rows"]))

    def test_stop_only_on_a_five_minute_close_then_done(self):
        hist, last = history()
        p = round(last, 2)
        day = breakout_day(p)
        r0 = next(r for r in indexsetup.analyse("NIFTY", hist + day, TODAY.replace(hour=10, minute=16), odds_n=200)["rows"]
                  if "Opening range high" in r["name"])
        sl = r0["sl"]
        wick = today([(sl + 0.3, sl + 0.4, sl - 0.5, sl + 0.2)], (10, 15))          # through the stop, closes above
        r1 = next(r for r in indexsetup.analyse("NIFTY", hist + day + wick, TODAY.replace(hour=10, minute=21), odds_n=200)["rows"]
                  if "Opening range high" in r["name"])
        self.assertNotEqual(r1["verdict"], "done")
        self.assertTrue(any("Touched the stop" in x["text"] for x in r1["log"]))
        close = today([(sl + 0.3, sl + 0.4, sl - 0.5, sl - 0.2)], (10, 15))         # closes below it
        r2 = next(r for r in indexsetup.analyse("NIFTY", hist + day + close, TODAY.replace(hour=10, minute=21), odds_n=200)["rows"]
                  if "Opening range high" in r["name"])
        self.assertEqual((r2["verdict"], r2["state"]), ("done", "SL hit"))

    def test_no_new_trade_after_three(self):
        hist, last = history()
        day = breakout_day(round(last, 2))
        late = [dict(b, t=b["t"] + int(timedelta(hours=5, minutes=30).total_seconds())) for b in day]   # 14:45–15:45
        v = indexsetup.analyse("NIFTY", hist + day[:3] + late[3:], TODAY.replace(hour=15, minute=29), odds_n=200)
        self.assertFalse(any(r["verdict"] in ("trade", "watch") for r in v["rows"]))

    def test_weekend_shows_the_last_session_not_live(self):
        hist, last = history()
        bars = hist + breakout_day(round(last, 2))
        v = indexsetup.analyse("NIFTY", bars, TODAY.replace(hour=21, minute=30) + timedelta(days=1), odds_n=200)   # Saturday
        self.assertEqual((v["day"], v["live"]), ("2026-12-11", False))
        self.assertTrue(any("Opening range high" in r["name"] for r in v["rows"]))
        self.assertFalse(any(r["verdict"] in ("trade", "watch") for r in v["rows"]))
        live = indexsetup.analyse("NIFTY", bars, TODAY.replace(hour=10, minute=16), odds_n=200)
        self.assertTrue(live["live"])

    def test_alert_note_says_sent_or_why_not(self):
        import trade
        v = {"sym": "NIFTY", "day": "2026-12-11"}
        r = {"name": "CPR top", "side": "BUY", "at": "13:45", "verdict": "done"}
        trade.INDEX_SEEN.clear()
        self.assertIn("wasn't watching", trade.index_alert_note(v, r)["text"])          # went live after the close
        trade.INDEX_SEEN.update({"_from": {"2026-12-11": "14:00"}})
        self.assertIn("before the desk started watching at 14:00", trade.index_alert_note(v, r)["text"])
        trade.INDEX_SEEN["_from"]["2026-12-11"] = "09:15"
        self.assertIn("never passed every check", trade.index_alert_note(v, r)["text"])
        trade.INDEX_SEEN["2026-12-11"] = {"NIFTY|CPR top|BUY|13:45": "13:46"}
        self.assertEqual(trade.index_alert_note(v, r), {"sent": "13:46", "text": "📲 Alert sent 13:46"})
        trade.INDEX_SEEN.clear()

    def test_option_levels_follow_delta(self):
        r = {"entry": 100.0, "sl": 98.0, "t1": 103.0, "t2": 104.5}
        o = indexsetup.option_levels("BUY", r, {"ask": 120.0}, 0.52)
        self.assertEqual((o["entry"], o["sl"], o["t1"], o["t2"]), (120.0, 118.95, 121.55, 122.35))
        self.assertEqual(indexsetup.option_levels("BUY", r, {"ask": 120.0})["delta"], 0.5)   # no delta: 0.5


class Grade(unittest.TestCase):
    def g(self, target, avg, rr=2.0, open_=5, loss=1.0):
        return odds.grade({"target": target, "avg_r": avg, "rr": rr, "open": open_, "loss_r": loss})

    def test_thresholds_from_break_even(self):
        self.assertEqual(self.g(45, 0.3)["need"], 33)          # 1:2 breaks even at 33%
        self.assertEqual(self.g(45, 0.3)["word"], "good")      # 43%+ and +0.15R
        self.assertEqual(self.g(40, 0.1)["word"], "ok")        # 36–43%
        self.assertEqual(self.g(35, 0.02)["word"], "avoid")    # under 36%
        self.assertEqual(self.g(60, -0.01)["word"], "avoid")   # the average trade loses
        self.assertEqual(self.g(60, 0.4, rr=1)["word"], "good")
        self.assertEqual(self.g(55, 0.1, rr=1)["word"], "ok")

    def test_slow_trade_is_only_ok(self):
        self.assertEqual(self.g(48, 0.3, open_=55)["word"], "ok")

    def test_close_stop_losses_raise_break_even(self):
        self.assertEqual(self.g(40, 0.2, loss=1.3)["need"], 39)     # 1.3 / (2 + 1.3)

    def test_five_minute_close_stop_in_the_replay(self):
        hist, _ = history(20, swing=0.002)
        at = TODAY.replace(hour=10, minute=5)
        touch = odds.simulate(hist, "BUY", 100, 99.6, 100.8, at, n=1500, step=5)
        close = odds.simulate(hist, "BUY", 100, 99.6, 100.8, at, n=1500, step=5, stop_close=True)
        self.assertGreater(close["target"], touch["target"])     # wicks through the stop no longer end the trade
        self.assertGreater(close["loss_r"], 1.0)                 # out at the close, a little past the stop
        self.assertEqual(touch["loss_r"], 1.0)
        self.assertIn(close["grade"]["word"], ("good", "ok", "avoid"))


class NoiseAreaFrom945(unittest.TestCase):
    """Owner, 27 Dec 2026: "Move noise-area momentum to 9:45 too". A close outside the noise area by the 9:40 candle
    (closes 9:45) is taken at 9:45; then every 15 minutes (10:00, 10:15 …); 9:50 / 9:55 closes aren't checks."""
    def run_day(self, jump_at):
        hist, px = history()
        path = []
        for i in range(30):
            c = px * (1.03 if i >= jump_at else 1.0)
            path.append((c, c * 1.0005, c * 0.9995, c))
        bars = hist + today(path)
        out, _ = indexsetup.noise_setup(bars, TODAY.date())
        return [indexsetup._hm(x["end_t"]) for x in out if x["dir"] == 1]

    def test_first_check_at_945(self):
        self.assertEqual(self.run_day(5), ["09:45"])          # outside from the 9:40 candle: taken at 9:45

    def test_after_945_the_half_hours(self):
        self.assertEqual(self.run_day(7), ["10:00"])          # outside only from 9:50: next check is 10:00

    def test_every_15_minutes(self):
        """Owner, 27 Dec 2026: "Make it every 15 min after 9.45"."""
        self.assertEqual(self.run_day(9), ["10:15"])          # outside from 10:00 candle (closes 10:05): 10:15
        self.assertEqual(self.run_day(11), ["10:15"])         # the 10:10 candle closes at 10:15
        self.assertEqual(self.run_day(12), ["10:30"])         # from the 10:15 candle (closes 10:20): 10:30


if __name__ == "__main__":
    unittest.main()


class Sweep(unittest.TestCase):
    """12 Dec 2026: yesterday's 50% level and a 15-minute liquidity sweep."""
    def bars(self, rows):
        from datetime import datetime as _dt
        out = []
        for d, rs in rows:
            t0 = int(_dt(d.year, d.month, d.day, 9, 15, tzinfo=indexsetup.IST).timestamp())
            for i, (o, h, l, c) in enumerate(rs):
                out.append({"t": t0 + 900 * i, "o": o, "h": h, "l": l, "c": c, "v": 0})
        return out

    def setUp(self):
        from datetime import date
        self.y, self.d = date(2026, 12, 10), date(2026, 12, 11)
        self.yday = [(100, 101, 99, 100)] * 10 + [(100, 110, 100, 105)] + [(105, 106, 90, 95)] + [(95, 96, 94, 95)] * 13
        self.lv = {"pdh": 110, "pdl": 90}

    def test_sell_sweep_of_pdh(self):
        today = [(108, 109, 107, 108.5), (108.5, 111, 108, 109),            # opened under 110, above it, closed back
                 (109, 109.5, 107.5, 107.6), (107.6, 108, 106, 106.5)]       # closes under the sweep's low (108)
        b = self.bars([(self.y, self.yday), (self.d, today)])
        ev = [e for e in indexsetup.sweep_setups(b, self.d, self.lv) if e["name"] == "Sweep of PDH (sell)"][0]
        self.assertEqual(ev["status"], "confirmed")
        self.assertEqual(ev["entry"], 107.6)
        self.assertGreater(ev["sl"], 111)                                     # above the sweep's high
        self.assertEqual(ev["tgt"], 100)                                      # the 50%
        self.assertEqual(ev["t2"], 90)                                        # then PDL

    def test_failed_and_waiting(self):
        failed = [(108, 109, 107, 108.5), (108.5, 111, 108, 109), (109, 112, 108.5, 111.5)]
        b = self.bars([(self.y, self.yday), (self.d, failed)])
        ev = [e for e in indexsetup.sweep_setups(b, self.d, self.lv) if "PDH" in e["name"]][0]
        self.assertEqual(ev["status"], "fake-out")
        waiting = [(108, 109, 107, 108.5), (108.5, 111, 108, 109)]
        b = self.bars([(self.y, self.yday), (self.d, waiting)])
        ev = [e for e in indexsetup.sweep_setups(b, self.d, self.lv) if "PDH" in e["name"]][0]
        self.assertEqual(ev["status"], "swept")

    def test_a_close_above_is_a_breakout_not_a_sweep(self):
        today = [(108, 109, 107, 108.5), (108.5, 112, 108, 111.5)]
        b = self.bars([(self.y, self.yday), (self.d, today)])
        self.assertFalse([e for e in indexsetup.sweep_setups(b, self.d, self.lv) if "PDH" in e["name"]])

    def test_buy_sweep_of_the_50_from_above(self):
        today = [(102, 103, 101, 102), (101.5, 102, 99, 100.8), (100.8, 102.6, 100.5, 102.5)]
        b = self.bars([(self.y, self.yday), (self.d, today)])
        ev = [e for e in indexsetup.sweep_setups(b, self.d, self.lv) if e["name"] == "Sweep of yesterday's 50% (buy)"][0]
        self.assertEqual(ev["status"], "confirmed")
        self.assertEqual(ev["tgt"], 110)
        self.assertLess(ev["sl"], 99)


class Fvg(unittest.TestCase):
    """12 Dec 2026: break of structure + Fibonacci golden pocket + fair value gap (5-minute)."""
    def make(self, today_rows):
        from datetime import date, datetime as _dt
        self.d = date(2026, 12, 11)
        out = []
        t0 = int(_dt(2026, 12, 10, 9, 15, tzinfo=indexsetup.IST).timestamp())
        for i in range(40):
            out.append({"t": t0 + 300 * i, "o": 100, "h": 100.2, "l": 99.8, "c": 100, "v": 0})
        t1 = int(_dt(2026, 12, 11, 9, 15, tzinfo=indexsetup.IST).timestamp())
        for i, (o, h, l, c) in enumerate(today_rows):
            out.append({"t": t1 + 300 * i, "o": o, "h": h, "l": l, "c": c, "v": 0})
        return out

    ROWS = [(100, 100.5, 99.5, 100), (100, 101, 99.8, 100.8), (100.8, 102, 100.6, 101.8), (101.8, 101.9, 100.5, 100.7),
            (100.7, 100.9, 99.6, 99.8), (99.8, 99.9, 98.2, 98.4), (98.4, 98.5, 97.8, 98.0), (98.0, 98.9, 97.9, 98.8),
            (98.8, 99.6, 98.7, 99.5), (99.5, 101.8, 99.4, 101.6), (101.6, 102.6, 100.2, 102.5),    # BOS over 102, FVG 99.6-100.2
            (102.5, 103.5, 102.4, 103.4), (103.4, 103.6, 103.0, 103.1), (103.1, 103.2, 102.0, 102.1), (102.1, 102.2, 101.2, 101.3)]

    def test_waiting_then_entry_at_0618(self):
        ev = [e for e in indexsetup.fvg_setups(self.make(self.ROWS), self.d) if e["dir"] == 1]
        self.assertEqual(ev[0]["status"], "waiting")
        self.assertIn("0.618", ev[0]["why"])
        rows = self.ROWS + [(101.3, 101.4, 99.95, 100.4)]
        ev = [e for e in indexsetup.fvg_setups(self.make(rows), self.d) if e["dir"] == 1][0]
        self.assertEqual(ev["status"], "confirmed")
        self.assertAlmostEqual(ev["entry"], 103.6 - 0.618 * (103.6 - 97.8), places=1)
        self.assertLess(ev["sl"], 99.6)                                         # just below the FVG
        self.assertEqual(ev["tgt"], 103.6)                                      # the leg's high
        self.assertGreaterEqual(ev["rr"], 1.5)

    def test_close_through_the_fvg_first_is_off(self):
        rows = self.ROWS + [(101.3, 101.4, 99.0, 99.1)]                          # filled at 0.618 but closed under the stop
        ev = [e for e in indexsetup.fvg_setups(self.make(rows), self.d) if e["dir"] == 1][0]
        self.assertEqual(ev["status"], "fake-out")

    def test_no_bos_no_setup(self):
        flat = [(100, 100.3, 99.7, 100)] * 20
        self.assertEqual([e for e in indexsetup.fvg_setups(self.make(flat), self.d) if e["dir"] == 1], [])


class DayFit(unittest.TestCase):
    def test_rule_until_the_backtest_has_enough(self):
        trend, rng, normal = {"type": "trend"}, {"type": "range"}, {"type": "normal"}
        self.assertTrue(indexsetup.fits("fvg", trend)["ok"])
        self.assertFalse(indexsetup.fits("sweep", trend)["ok"])
        self.assertTrue(indexsetup.fits("sweep", rng)["ok"])
        self.assertFalse(indexsetup.fits("level", rng)["ok"])
        self.assertTrue(indexsetup.fits("sweep", normal)["ok"])
        table = {"trend": {"sweep": {"n": 12, "avg_r": 0.3}, "fvg": {"n": 4, "avg_r": -1}}}
        f = indexsetup.fits("sweep", trend, table)
        self.assertTrue(f["ok"])
        self.assertEqual(f["src"], "backtest")
        self.assertEqual(indexsetup.fits("fvg", trend, table)["src"], "rule")   # 4 trades: too few, the rule stays

    def test_day_type_from_the_open(self):
        from datetime import date, datetime as _dt
        bars = []
        for k in range(22):
            d = date(2026, 11, 2) + __import__("datetime").timedelta(days=k)
            t0 = int(_dt(d.year, d.month, d.day, 9, 15, tzinfo=indexsetup.IST).timestamp())
            w = 1 + (k % 5)
            for i in range(25):
                bars.append({"t": t0 + 900 * i, "o": 100, "h": 100 + w, "l": 100 - w, "c": 100, "v": 0})
        today = date(2026, 11, 2) + __import__("datetime").timedelta(days=21)
        lv = indexsetup.day_levels(bars, today)
        self.assertEqual(indexsetup.day_type(bars, today, dict(lv, open=lv["pdh"] + 5))["type"], "trend")   # opened above PDH
        dt = indexsetup.day_type(bars, today, lv)
        self.assertIn(dt["type"], ("trend", "range", "normal"))
        self.assertTrue(dt["why"])
