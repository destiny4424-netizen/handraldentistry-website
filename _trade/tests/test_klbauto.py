"""The HTF-KLB intraday bot (klbauto.py): entry rules, stock choice, exits, paper/live trading and the day-wise backtest."""
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import klbauto  # noqa: E402

IST = timezone(timedelta(hours=5, minutes=30))
DAY, PREV = "2026-12-22", "2026-12-21"          # a Tuesday and the Monday before


def ts(day, h, m):
    return int(datetime.strptime(f"{day} {h:02d}:{m:02d}", "%Y-%m-%d %H:%M").replace(tzinfo=IST).timestamp())


def bar(day, h, m, o, h_, l, c, v=1000):
    return {"t": ts(day, h, m), "o": o, "h": h_, "l": l, "c": c, "v": v}


def session(day, upto, px=100.0, hi=100.2, lo=99.8):
    """Flat candles from 9:15 until (h, m) (not included)."""
    out, t = [], datetime.strptime(day + " 09:15", "%Y-%m-%d %H:%M")
    while (t.hour, t.minute) < upto:
        out.append(bar(day, t.hour, t.minute, px, hi, lo, px))
        t += timedelta(minutes=5)
    return out


def long_day(cross=True):
    """Yesterday flat at 100. Today's first hour 100-100.75 (green line 100.75 from 10:15). 10:15 crosses it (low 100.6,
    close 100.85); 10:20 stays wholly above it, low 100.8 (entry 101.3, stop 100.8, risk 0.5): target 102.3, 1:1 at 101.8."""
    bars = session(PREV, (15, 30))
    first = session(DAY, (10, 15), px=100.5, hi=100.75, lo=100.0)
    bars += first
    bars.append(bar(DAY, 10, 15, 100.7, 100.9, 100.6, 100.85))
    if cross:
        bars.append(bar(DAY, 10, 20, 100.85, 101.35, 100.8, 101.3))
    else:
        bars.append(bar(DAY, 10, 20, 100.9, 100.95, 100.7, 100.75))
    return bars


def short_day():
    bars = session(PREV, (15, 30))
    bars += session(DAY, (10, 15), px=99.5, hi=100.0, lo=99.25)
    bars.append(bar(DAY, 10, 15, 99.3, 99.4, 99.1, 99.15))
    bars.append(bar(DAY, 10, 20, 99.15, 99.2, 98.65, 98.7))
    return bars


class Lines(unittest.TestCase):
    def test_previous_hourly_candle(self):
        b = long_day()
        lv = klbauto.lines(b)
        self.assertEqual(lv[-1], (100.75, 100.0))           # 10:20 is in the 10:15 hour: the 9:15 hour's high/low
        i = next(i for i, x in enumerate(b) if x["t"] == ts(DAY, 9, 15))
        self.assertEqual(lv[i], (100.2, 99.8))             # 9:15 hour: yesterday's last hourly candle


class FindEntry(unittest.TestCase):
    def test_long_about_to_cross_then_green(self):
        sig, why = klbauto.find_entry(long_day(), "long")
        self.assertEqual(why, "")
        self.assertEqual((sig["line"], sig["entry"], sig["stop"], sig["risk"]), (100.75, 101.3, 100.8, 0.5))
        self.assertEqual((sig["setup"], sig["candle"]), ("10:15", "10:20"))

    def test_next_candle_must_be_green_above(self):
        sig, why = klbauto.find_entry(long_day(cross=False), "long")
        self.assertIsNone(sig)
        self.assertIn("green", why)

    def test_next_candle_clear_of_the_line_any_colour(self):
        """Owner, 22 Dec 2026: "independent of green or red" means the green / red LINE, not the candle's colour."""
        b = long_day()
        b[-1] = bar(DAY, 10, 20, 101.4, 101.45, 100.8, 101.0)       # a red candle, wholly above 100.75: taken
        sig, why = klbauto.find_entry(b, "long")
        self.assertEqual((why, sig["entry"], sig["stop"]), ("", 101.0, 100.8))
        b[-1] = bar(DAY, 10, 20, 100.8, 101.35, 100.7, 101.3)       # a green candle that dips to the line: not taken
        sig, why = klbauto.find_entry(b, "long")
        self.assertIsNone(sig)
        self.assertIn("wholly above the green line", why)

    def test_too_far_below(self):
        b = long_day()
        b[-2] = dict(b[-2], c=100.2)                       # 0.79% under the line
        sig, why = klbauto.find_entry(b, "long")
        self.assertIsNone(sig)
        self.assertIn("from the green line", why)

    def test_already_crossed_but_not_too_long_ago(self):
        b = long_day()
        b[-2] = dict(b[-2], c=101.1, h=101.15)             # the setup candle already above: fresh crossing
        self.assertIsNotNone(klbauto.find_entry(b, "long")[0])
        b = b[:-2] + [bar(DAY, 10, m, 101.05, 101.15, 101.0, 101.1) for m in (15, 20, 25, 30)]   # 4 candles above
        b.append(bar(DAY, 10, 35, 101.1, 101.55, 101.0, 101.5))                                   # then green: too late
        sig, why = klbauto.find_entry(b, "long")
        self.assertIsNone(sig)
        self.assertIn("too late", why)

    def test_short_mirror(self):
        sig, why = klbauto.find_entry(short_day(), "short")
        self.assertEqual(why, "")
        self.assertEqual((sig["line"], sig["entry"], sig["stop"]), (99.25, 98.7, 99.2))
        self.assertIsNone(klbauto.find_entry(short_day(), "long")[0])

    def test_stop_too_tight_or_wide(self):
        b = long_day()
        b[-1] = dict(b[-1], l=101.28)
        self.assertIn("only", klbauto.find_entry(b, "long")[1])
        b[-1] = dict(b[-1], c=103.0, h=103.1, l=100.9)       # clear of the line, but 2% away
        self.assertIn("more than", klbauto.find_entry(b, "long")[1])


class Pick(unittest.TestCase):
    snap = {"sectors": [{"name": "Banks", "pct": 1.2}, {"name": "IT", "pct": 0.4}, {"name": "Metals", "pct": -0.9}],
            "gainers": [{"sym": "TCS", "pct": 2.0, "sector": "IT", "good": True},
                        {"sym": "SBIN", "pct": 1.8, "sector": "Banks", "good": False},
                        {"sym": "HDFCBANK", "pct": 1.5, "sector": "Banks", "good": True},
                        {"sym": "ICICIBANK", "pct": 1.1, "sector": "Banks", "good": None}],
            "losers": [{"sym": "TATASTEEL", "pct": -2.0, "sector": "Metals", "good": True}]}

    def test_leading_sector_good_volume(self):
        sec, rows = klbauto.pick(self.snap, "long")
        self.assertEqual(sec["name"], "Banks")
        self.assertEqual([r["sym"] for r in rows], ["HDFCBANK", "ICICIBANK"])   # SBIN: thin volume

    def test_second_sector_when_first_has_none(self):
        snap = dict(self.snap, gainers=[self.snap["gainers"][0]])
        sec, rows = klbauto.pick(snap, "long")
        self.assertEqual((sec["name"], [r["sym"] for r in rows]), ("IT", ["TCS"]))

    def test_short(self):
        sec, rows = klbauto.pick(self.snap, "short")
        self.assertEqual((sec["name"], [r["sym"] for r in rows]), ("Metals", ["TATASTEEL"]))


class Follow(unittest.TestCase):
    def test_target(self):
        b = [bar(DAY, 10, 25, 101.3, 101.9, 101.2, 101.8), bar(DAY, 10, 30, 101.8, 102.4, 101.7, 102.3)]
        self.assertEqual(klbauto.follow(b, "long", 101.3, 100.8)[:3], (102.3, "target 1:2", "10:35"))

    def test_one_to_one_then_back_to_cost(self):
        b = [bar(DAY, 10, 25, 101.3, 101.85, 101.2, 101.6), bar(DAY, 10, 30, 101.6, 101.7, 101.2, 101.25)]
        ex, why, at, cost = klbauto.follow(b, "long", 101.3, 100.8)
        self.assertEqual((ex, why, cost), (101.3, "stop at cost", True))

    def test_stop_first_and_square_off(self):
        b = [bar(DAY, 10, 25, 101.3, 102.5, 100.7, 101.0)]
        self.assertEqual(klbauto.follow(b, "long", 101.3, 100.8)[1], "stop")
        b = [bar(DAY, 15, 10, 98.7, 98.8, 98.6, 98.65)]
        self.assertEqual(klbauto.follow(b, "short", 98.7, 99.2)[:2], (98.65, "15:15 square-off"))


def nifty_day(move):
    b = session(PREV, (15, 30), px=24000, hi=24010, lo=23990)
    b += session(DAY, (15, 30), px=24000 * (1 + move / 100), hi=24000 * (1 + move / 100) + 5, lo=24000 * (1 + move / 100) - 5)
    return b


class Screen(unittest.TestCase):
    """The Screener's HTF-KLB list on the bot's rules (owner, 22 Dec 2026: 1-hour lines in both)."""
    def test_signal_then_target(self):
        b = long_day() + [bar(DAY, 10, 25, 101.3, 101.9, 101.2, 101.8), bar(DAY, 10, 30, 101.8, 102.4, 101.7, 102.3)]
        res = klbauto.screen(b, step=300)
        self.assertEqual(len(res["trades"]), 1)
        t = res["trades"][0]
        self.assertEqual((t["dir"], t["entry"], t["stop0"], t["tgt"], t["rr"], t["status"], t["level"]),
                         (1, 101.3, 100.8, 102.3, 2.0, "TARGET", 100.75))
        self.assertAlmostEqual(t["r"], 2.0 - 2 * 0.0472 / 100 * 101.3 / 0.5, places=2)
        sig = [x for x in res["crosses"] if x["why"] == "signal"]
        self.assertEqual([x["i"] for x in sig], [t["i"]])
        self.assertEqual(b[t["i"]]["t"], ts(DAY, 10, 20))             # the clear candle
        crossing = [x for x in res["crosses"] if x["why"] != "signal" and x["dir"] == 1]
        self.assertEqual(b[crossing[0]["i"]]["t"], ts(DAY, 10, 15))  # the 10:15 candle crossed the line

    def test_open_today_and_cost(self):
        res = klbauto.screen(long_day(), step=300)
        self.assertEqual((res["trades"][0]["status"], res["trades"][0]["r"]), ("OPEN", None))
        b = long_day() + [bar(DAY, 10, 25, 101.3, 101.85, 101.4, 101.6), bar(DAY, 10, 30, 101.6, 101.6, 101.2, 101.25)]
        t = klbauto.screen(b, step=300)["trades"][0]
        self.assertEqual((t["status"], t["stop"]), ("COST", 101.3))
        self.assertLess(t["r"], 0)

    def test_crossing_that_touches_again_is_not_a_signal(self):
        res = klbauto.screen(long_day(cross=False), step=300)
        self.assertEqual(res["trades"], [])
        self.assertIn("wholly above the green line", [x for x in res["crosses"] if x["dir"] == 1][0]["why"])


class ReplayDay(unittest.TestCase):
    def data(self):
        aaa = long_day() + [bar(DAY, 10, 25, 101.3, 101.9, 101.2, 101.8), bar(DAY, 10, 30, 101.8, 102.4, 101.7, 102.3)]
        bbb = session(PREV, (15, 30)) + session(DAY, (10, 35), px=100.6, hi=100.7, lo=100.5)
        ccc = session(PREV, (15, 30)) + session(DAY, (10, 35), px=99.0, hi=99.1, lo=98.9)
        return {"AAA": ("Banks", aaa), "BBB": ("Banks", bbb), "CCC": ("IT", ccc)}

    def test_trade_on_the_day(self):
        r = klbauto.replay_day(DAY, self.data(), nifty_day(0.6), lots={"AAA": 500})
        self.assertEqual((r["side"], r["side_at"], r["sector"]["name"]), ("long", "09:25", "Banks"))
        self.assertEqual(len(r["trades"]), 1)
        t = r["trades"][0]
        self.assertEqual((t["sym"], t["at"], t["entry"], t["stop"], t["exit"], t["why"], t["r"]),
                         ("AAA", "10:25", 101.3, 100.8, 102.3, "target 1:2", 2.0))
        self.assertEqual(t["option_est"], 0.5 * 1.0 * 500 - 40)

    def test_flat_nifty_no_trades(self):
        r = klbauto.replay_day(DAY, self.data(), nifty_day(0.3))
        self.assertIsNone(r["side"])
        self.assertEqual(r["trades"], [])
        self.assertIn("never moved", r["notes"][0])

    def test_thin_volume_skipped(self):
        r = klbauto.replay_day(DAY, self.data(), nifty_day(0.6), good_fn=lambda s, d, v, f: s != "AAA")
        self.assertEqual(r["trades"], [])

    def test_holiday(self):
        r = klbauto.replay_day("2026-12-25", self.data(), nifty_day(0.6))
        self.assertIn("No NIFTY candles", r["notes"][0])


# ---- the live bot with a pretend Dhan ---------------------------------------------------------------------
class Clock:
    def __init__(self):
        self.t = datetime(2026, 12, 22, 10, 25, 20, tzinfo=IST)

    def __call__(self):
        return self.t


class FakeD:
    def __init__(self):
        self.bars = long_day()
        self.prices = {}
        self.orders = {}

    def intraday(self, sid, seg, kind, interval, frm, to):
        b = self.bars
        return {"timestamp": [x["t"] for x in b], "open": [x["o"] for x in b], "high": [x["h"] for x in b],
                "low": [x["l"] for x in b], "close": [x["c"] for x in b], "volume": [x["v"] for x in b]}

    def quote(self, by_seg, kind="ltp"):
        return {(seg, i): {"last_price": self.prices.get(f"{seg}:{i}", 0)} for seg, ids in by_seg.items() for i in ids}

    def order(self, oid):
        return self.orders[oid]

    def cancel_order(self, oid):
        self.orders[oid] = {"orderStatus": "CANCELLED"}


class FakeInst:
    under = {"AAA": "NSE_EQ:1", "NIFTY": "IDX_I:13"}
    chain = {(100.0, "CE"): "NSE_FNO:11", (100.0, "PE"): "NSE_FNO:12", (102.5, "CE"): "NSE_FNO:13",
             (102.5, "PE"): "NSE_FNO:14", (97.5, "CE"): "NSE_FNO:15"}

    def chain_info(self, ul, now=None):
        return ["2026-12-22", "2026-12-29"]

    def chain_keys(self, ul, exp):
        return self.chain if exp == "2026-12-29" else {}

    def get(self, key):
        return {"lot": 500, "name": {"NSE_FNO:13": "AAA 102.5 CE", "NSE_FNO:11": "AAA 100 CE"}.get(key, key)}


class FakeMovers:
    def __init__(self, pct=0.7):
        self.pct = pct

    def snapshot(self, max_age=15):
        return {"indices": [{"name": "NIFTY", "pct": self.pct}],
                "sectors": [{"name": "Banks", "pct": 1.0}],
                "gainers": [{"sym": "AAA", "pct": 1.3, "sector": "Banks", "good": True}], "losers": []}

    def universe(self):
        return {"AAA": ("NSE_EQ:1", "NSE_FNO:9")}

    def src(self, sym, k, fk):
        return fk, "NSE_FNO", "FUTSTK"


class Bot(unittest.TestCase):
    def make(self, pct=0.7, demo=False):
        self.clock, self.D = Clock(), FakeD()
        self.D.prices = {"NSE_EQ:1": 101.9, "NSE_FNO:9": 101.3, "NSE_FNO:13": 2.0, "NSE_FNO:11": 3.0}
        self.sent = []

        def place(b):
            self.sent.append(b)
            oid = str(len(self.sent))
            self.D.orders[oid] = {"orderStatus": "TRADED", "averageTradedPrice": 2.1}
            return 200, {"ok": True, "orders": [{"orderId": oid}]}
        self.alerts = []
        self.bot = klbauto.KlbAuto(tempfile.mkdtemp(), self.D, FakeInst(), {}, self.clock, FakeMovers(pct),
                                   demo=demo, place_fn=place, net_fn=lambda k: 500,
                                   notify_fn=lambda title, body, sym: self.alerts.append((title, body, sym)))
        return self.bot

    def test_phone_alerts_entry_cost_exit(self):
        """Owner, 22 Dec 2026: "give alert after these parameters meet": one when the trade is taken, one at 1:1, one out."""
        b = self.make()
        b.tick()
        self.assertEqual(len(self.alerts), 1)
        title, body, sym = self.alerts[0]
        self.assertIn("HTF-KLB (paper)", title)
        self.assertIn("LONG", title)
        for want in ("NIFTY +0.70%", "leading sector", "wholly above the green line", "Entry 101.30", "SL 100.80 (candle low)",
                     "Target 102.30 (1:2)", "At 1:1 (101.80) the stop moves to cost", "×500"):
            self.assertIn(want, body)
        b.tick()
        self.assertEqual(len(self.alerts), 1)              # once
        self.clock.t += timedelta(minutes=5)
        self.D.prices.update({"NSE_FNO:9": 101.85, "NSE_FNO:13": 2.3})
        b.tick()
        self.assertEqual(self.alerts[1][0], f"HTF-KLB {sym}: 1:1 reached, stop to cost")
        self.assertIn("stop now 101.30 (cost)", self.alerts[1][1])
        self.clock.t += timedelta(minutes=5)
        self.D.prices.update({"NSE_FNO:9": 102.4, "NSE_FNO:13": 2.6})
        b.tick()
        self.assertEqual(self.alerts[2][0], f"HTF-KLB {sym}: out, target 1:2")
        self.assertIn("Paper SELL", self.alerts[2][1])
        self.assertEqual(len(self.alerts), 3)

    def test_alert_problem_never_stops_the_bot(self):
        b = self.make()
        b.notify_fn = lambda *a: 1 / 0
        b.tick()
        self.assertEqual(len(b.s["positions"]), 1)

    def test_alert_kind_listed(self):
        import alerts
        self.assertIn("klbbot", alerts.KINDS)

    def test_paper_trade_to_cost_then_target(self):
        b = self.make()
        self.assertTrue(b.s["armed"])                     # starts on paper by itself
        b.tick()
        self.assertEqual(len(b.s["positions"]), 1, b.s["log"][:3])
        p = b.s["positions"][0]
        self.assertEqual((p["opt"], p["qty"], p["entry"], p["sl"], p["target"], p["prem_in"]),
                         ("NSE_FNO:13", 500, 101.3, 100.8, 102.3, 2.0))     # ATM of the 29 Dec expiry (spot 101.9)
        self.assertEqual(self.sent, [])                   # paper: nothing to Dhan
        self.clock.t += timedelta(minutes=5)
        self.D.prices.update({"NSE_FNO:9": 101.85, "NSE_FNO:13": 2.3})
        b.tick()
        self.assertTrue(p["cost"])
        self.assertEqual(p["sl"], 101.3)
        self.clock.t += timedelta(minutes=5)
        self.D.prices.update({"NSE_FNO:9": 102.4, "NSE_FNO:13": 2.6})
        b.tick()
        self.assertEqual(b.s["positions"], [])
        t = b.s["closed"][0]
        self.assertEqual((t["why"], t["prem_out"], t["gross"]), ("target 1:2", 2.6, 300.0))
        self.assertLess(t["net"], 300)
        self.assertEqual(b.view()["today"]["trades"], 1)
        b.tick()                                          # the same stock isn't taken twice
        self.assertEqual(b.s["positions"], [])

    def test_flat_nifty_waits(self):
        b = self.make(pct=0.3)
        b.tick()
        self.assertEqual(b.s["positions"], [])
        self.assertIsNone(b.s["today"]["side"])
        b.M.pct = -0.6
        b.tick()
        self.assertEqual(b.s["today"]["side"], "short")

    def test_not_before_925_or_paused(self):
        b = self.make()
        self.clock.t = self.clock.t.replace(hour=9, minute=22)
        b.tick()
        self.assertIsNone(b.s["today"].get("side"))
        self.clock.t = self.clock.t.replace(hour=10, minute=25)
        b.arm(False)
        b.tick()
        self.assertEqual(b.s["positions"], [])

    def test_stop_and_square_off(self):
        b = self.make()
        b.tick()
        self.D.prices.update({"NSE_FNO:9": 100.7, "NSE_FNO:13": 1.5})
        self.clock.t += timedelta(minutes=1)
        b.tick()
        self.assertEqual(b.s["closed"][0]["why"], "stop")
        b2 = self.make()
        b2.tick()
        self.clock.t = self.clock.t.replace(hour=15, minute=15)
        b2.tick()
        self.assertEqual(b2.s["closed"][0]["why"], "15:15 square-off")

    def test_max_two_trades(self):
        b = self.make()
        b.s["today"] = dict(b.day_state(), trades=2)
        b.tick()
        self.assertEqual(b.s["positions"], [])

    def test_live_orders(self):
        b = self.make()
        self.clock.t = self.clock.t.replace(hour=16)
        self.assertEqual(b.set_mode("live"), "Type LIVE to confirm.")
        self.assertEqual(b.set_mode("live", "LIVE"), "")
        self.clock.t = self.clock.t.replace(hour=10, minute=25)
        b.tick()
        self.assertEqual(self.sent[0], {"key": "NSE_FNO:13", "side": "BUY", "product": "INTRADAY", "type": "MARKET",
                                        "qty": 500, "bot": "klb"})
        p = b.s["positions"][0]
        self.assertEqual(p["status"], "buying")
        self.D.prices["NSE_FNO:9"] = 101.4
        self.clock.t += timedelta(minutes=1)
        b.tick()
        self.assertEqual((p["status"], p["prem_in"]), ("open", 2.1))
        self.D.prices["NSE_FNO:9"] = 100.5
        self.clock.t += timedelta(minutes=1)
        b.tick()
        self.assertEqual(self.sent[1]["side"], "SELL")
        self.assertEqual(self.sent[1]["qty"], 500)
        self.assertEqual(b.s["closed"][0]["mode"], "live")

    def test_live_refused_on_demo_and_in_market(self):
        b = self.make(demo=True)
        self.clock.t = self.clock.t.replace(hour=16)
        self.assertIn("demo", b.set_mode("live", "LIVE"))
        b = self.make()
        self.assertIn("after the close", b.set_mode("live", "LIVE"))

    def test_backtest_days(self):
        b = self.make()
        days, err = b.sessions(last=5)
        self.assertEqual(days, ["2026-12-15", "2026-12-16", "2026-12-17", "2026-12-18", "2026-12-21"])
        self.assertIn("weekend", b.sessions(day="2026-12-20")[1])
        self.assertIn("hasn't happened", b.sessions(day="2026-12-23")[1])
        self.assertEqual(b.sessions(day="2026-12-22"), (["2026-12-22"], ""))


if __name__ == "__main__":
    unittest.main()
