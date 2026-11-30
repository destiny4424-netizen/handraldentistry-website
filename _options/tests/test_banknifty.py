"""BANK NIFTY (monthly expiry, 100-point strikes).  Run from _options/:  python3 -m unittest discover tests"""
import os
import sys
import unittest
from datetime import date, datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import optionbacktest as b  # noqa: E402
import optionlab as o  # noqa: E402

NOW = datetime(2026, 12, 2, 10, 0, tzinfo=o.IST)


class Expiries(unittest.TestCase):
    def test_monthly_is_last_tuesday_or_thursday(self):
        self.assertEqual(o.calendar_expiry(date(2026, 12, 2), "MONTH"), date(2026, 12, 29))
        self.assertEqual(o.calendar_expiry(date(2026, 12, 30), "MONTH"), date(2027, 1, 26))
        self.assertEqual(o.calendar_expiry(date(2025, 8, 1), "MONTH"), date(2025, 8, 28))     # Thursday before Sep 2025
        self.assertEqual(o.calendar_expiry(date(2025, 9, 1), "MONTH"), date(2025, 9, 30))

    def test_weekly_switchover(self):
        self.assertEqual(o.calendar_expiry(date(2025, 8, 27)), date(2025, 8, 28))
        self.assertEqual(o.calendar_expiry(date(2025, 8, 29)), date(2025, 9, 2))

    def test_holiday_moves_expiry_back(self):
        trading = [date(2026, 12, 24), date(2026, 12, 28), date(2026, 12, 30)]   # 29 Dec missing = holiday
        self.assertEqual(b.expiry_for(date(2026, 12, 24), trading, "MONTH"), date(2026, 12, 28))

    def test_request_uses_month_flag(self):
        self.assertEqual(b.request_body("25", "ATM", "CE", date(2026, 1, 1), date(2026, 1, 20), cycle="MONTH")["expiryFlag"], "MONTH")


class Live(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        e = o.calendar_expiry(NOW.date(), "MONTH").isoformat()
        cls.a = o.analyse(o.demo_chain(59000, e, NOW, step=100, lot=35), 59000, e, NOW, lot=35,
                          closes=o.demo_closes(59000, vol=14), name="BANKNIFTY")

    def test_step_and_wording(self):
        a = self.a
        self.assertEqual(a["step"], 100)
        self.assertTrue(a["summary"][0].startswith("BANK NIFTY"))
        self.assertNotIn("BANK BANK", " ".join(a["summary"]))
        self.assertGreater(a["t_days"], 20)

    def test_plans_on_100_point_strikes_inside_a_day(self):
        day = self.a["vol"]["day_1sd"]
        for p in self.a["plans"]:
            if p["type"] == "buy":
                self.assertEqual(p["strike"] % 100, 0)
                self.assertLessEqual(abs(p["nifty"]["target"] - p["nifty"]["entry"]), day + 1)
                self.assertGreaterEqual(abs(p["nifty"]["entry"] - p["nifty"]["sl"]), 2 * 30)   # buffer ≥ 30 pts
            else:
                for leg in p["legs"]:
                    self.assertEqual(int(leg.split()[1]) % 100, 0)


class Backtest(unittest.TestCase):
    def test_monthly_demo_run(self):
        days = b.demo_days(60, spot=59000, step=100, cycle="MONTH")
        r = b.run(days, 35, 60, step=100, cycle="MONTH")
        self.assertGreater(r["buys"]["base"][-1]["trades"], 10)
        for t in r["trades"]:
            if "leg" in t:
                self.assertEqual(int(t["leg"].split()[1]) % 100, 0)
            else:
                self.assertEqual(date.fromisoformat(t["expiry"]).weekday(), 1)     # monthly Tuesday

    def test_refused_strikes_are_skipped_not_fatal(self):
        class Refused(Exception):
            fatal = False

        def post(body):
            if body["strike"] in ("ATM+10", "ATM-10"):
                raise Refused("Dhan error 400: strike not available")
            return {"data": {"ce": None, "pe": None}}
        failed = []
        rows = b.fetch(post, "25", 20, date(2026, 11, 30), None, cycle="MONTH", failed=failed)
        self.assertEqual(rows, [])
        self.assertTrue(failed and all("ATM+10" in f or "ATM-10" in f for f in failed))

    def test_fatal_errors_stop_the_fetch(self):
        class Token(Exception):
            fatal = True

        def post(body):
            raise Token("token expired")
        with self.assertRaises(Token):
            b.fetch(post, "25", 20, date(2026, 11, 30), None, cycle="MONTH", failed=[])


if __name__ == "__main__":
    unittest.main()
