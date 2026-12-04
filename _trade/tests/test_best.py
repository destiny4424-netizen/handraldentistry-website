"""Best setups (best.py): every scan merged, every check applied, only the plain fields shown.
    cd _trade && python3 -m unittest discover tests
"""
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(HERE)), "_scanner"))
import best                                              # noqa: E402

IST = timezone(timedelta(hours=5, minutes=30))
TODAY = datetime(2026, 12, 2, tzinfo=IST)                # a Wednesday
NOW = TODAY.replace(hour=11, minute=2)


def trend(step, days=12, base=100.0):
    """15-minute candles: `days` sessions before today plus today up to 10:45, moving `step` per candle."""
    dates, d = [], TODAY - timedelta(days=1)
    while len(dates) < days:
        if d.weekday() < 5:
            dates.append(d)
        d -= timedelta(days=1)
    out, px = [], base
    for day in list(reversed(dates)) + [TODAY]:
        for k in range(25 if day != TODAY else 7):
            o, c = px, px + step + (0.15 if k % 2 else -0.1)
            out.append({"t": int(day.replace(hour=9, minute=15).timestamp()) + 900 * k, "o": o,
                        "h": max(o, c) + 0.2, "l": min(o, c) - 0.2, "c": c, "v": 1000})
            px = c
    return out


UP = trend(0.05)
LAST = UP[-1]["c"]


def meridian(*rows, swing=()):
    return {"ok": True, "intraday": {"rows": list(rows)}, "swing": {"rows": list(swing)}}


def pick(sym, side="BUY", last=None, **kw):
    e = round(last or LAST, 2)
    r = {"sym": sym, "key": f"NSE_EQ:{sym}", "side": side, "entry": e, "sl": round(e - 1.5, 2) if side == "BUY" else round(e + 1.5, 2),
         "t1": round(e + 3, 2) if side == "BUY" else round(e - 3, 2), "t2": round(e + 4.5, 2) if side == "BUY" else round(e - 4.5, 2),
         "status": "Waiting for trigger", "r": None, "score": 72, "flags": [], "news": [],
         "opt": {"label": "30 DEC 100 CE", "key": "NSE_FNO:1", "entry": 5, "sl": 4, "t1": 7, "t2": 8, "lot": 500}}
    r.update(kw)
    return r


def run(view, klb=None, retest=(), c15=None, ban=(), ltp=None):
    return best.build(view, klb or {}, list(retest), c15 or {}, [], set(ban), lambda k: ltp, NOW)


class Best(unittest.TestCase):
    def test_shows_only_the_plain_fields(self):
        v = run(meridian(pick("SBIN")), c15={"SBIN": ("NSE_EQ:SBIN", UP)})
        self.assertEqual([r["sym"] for r in v["intraday"]], ["SBIN"])
        r = v["intraday"][0]
        self.assertEqual(set(r), {"sym", "key", "side", "entry", "sl", "t1", "t2", "opt", "score"})
        self.assertEqual(set(r["opt"]), {"label", "key", "entry", "sl", "t1", "t2", "lot"})

    def test_dropped_ban_results_chasing_finished(self):
        c15 = {s: ("NSE_EQ:" + s, UP) for s in ("A", "B", "C", "D")}
        v = run(meridian(pick("A"), pick("B", flags=[{"ok": False, "results": True, "text": "Results tomorrow"}]),
                         pick("C", status="SL hit", r=-1), pick("D")), c15=c15, ban={"A"})
        self.assertEqual([r["sym"] for r in v["intraday"]], ["D"])
        self.assertEqual(v["dropped"].get("ban"), 1)
        self.assertEqual(v["dropped"].get("results"), 1)
        chased = run(meridian(pick("D")), c15=c15, ltp=LAST + 1.2)            # 0.8R past the entry already
        self.assertEqual(chased["intraday"], [])
        self.assertEqual(chased["dropped"].get("chasing"), 1)

    def test_timeframes_must_agree(self):
        down = trend(-0.05)
        v = run(meridian(pick("X", last=down[-1]["c"])), c15={"X": ("NSE_EQ:X", down)})   # a buy in a falling stock
        self.assertEqual(v["intraday"], [])
        self.assertEqual(v["dropped"].get("timeframes disagree"), 1)

    def test_sources_merge_and_agreement_ranks_higher(self):
        c15 = {s: ("NSE_EQ:" + s, UP) for s in ("ONE", "TWO")}
        rt = [{"sym": "TWO", "key": "NSE_EQ:TWO", "side": "BUY", "status": "confirmed", "entry": LAST, "sl": LAST - 1.5, "tgt": LAST + 3}]
        v = run(meridian(pick("ONE", score=75), pick("TWO", score=70)), retest=rt, c15=c15)
        self.assertEqual([r["sym"] for r in v["intraday"]], ["TWO", "ONE"])   # two scans agree on TWO: +10
        self.assertEqual(len(v["intraday"]), 2)                               # one row per stock

    def test_scans_disagreeing_means_no_trade(self):
        rt = [{"sym": "Y", "key": "NSE_EQ:Y", "side": "SELL", "status": "confirmed", "entry": LAST, "sl": LAST + 1.5, "tgt": LAST - 3}]
        v = run(meridian(pick("Y")), retest=rt, c15={"Y": ("NSE_EQ:Y", UP)})
        self.assertEqual(v["intraday"], [])

    def test_bad_news_costs_ten_and_a_weak_pick_is_not_shown(self):
        c15 = {"Z": ("NSE_EQ:Z", UP)}
        plain = run(meridian(pick("Z")), c15=c15)["intraday"][0]["score"]
        bad = run(meridian(pick("Z", news=[{"tone": "bad"}])), c15=c15)["intraday"][0]["score"]
        self.assertEqual(plain - bad, 10)
        self.assertEqual(run(meridian(pick("Z", score=20)), c15=c15)["intraday"], [])   # under 60 after everything

    def test_option_found_for_a_setup_without_one(self):
        rt = [{"sym": "K", "key": "NSE_EQ:K", "side": "BUY", "status": "confirmed", "entry": LAST, "sl": LAST - 1.5, "tgt": LAST + 3}]
        got = []

        def opt(sym, side, c):
            got.append(sym)
            return {"label": "30 DEC 110 CE", "key": "NSE_FNO:9", "entry": 3, "sl": 2, "t1": 5, "t2": 6, "lot": 100, "wall": LAST + 1}
        v = best.build({}, {}, rt, {"K": ("NSE_EQ:K", UP)}, [], set(), lambda k: None, NOW, option_for=opt)
        self.assertEqual(got, ["K"])
        self.assertEqual(v["intraday"][0]["opt"]["label"], "30 DEC 110 CE")

    def test_swing_from_meridian(self):
        v = run(meridian(swing=[pick("S", score=65)]), c15={"S": ("NSE_EQ:S", UP)})
        self.assertEqual([r["sym"] for r in v["swing"]], ["S"])

    def test_cpr(self):
        ctx = best.day_context(UP)
        self.assertLess(ctx["cpr_lo"], ctx["cpr_hi"] + 1e-9)
        self.assertGreater(ctx["last"], ctx["cpr_hi"])                        # a rising stock above yesterday's CPR


if __name__ == "__main__":
    unittest.main()
