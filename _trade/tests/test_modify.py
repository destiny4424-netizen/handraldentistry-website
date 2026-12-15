"""Changing an order (owner, 15 Dec 2026: "Basic Validation Failed" whenever the stop-loss was trailed or an order
changed): the change is checked first and explained in plain words; an option's "market" change goes as a limit.
    cd _trade && python3 -m unittest discover tests
"""
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
os.environ.setdefault("MT_DATA_DIR", tempfile.mkdtemp())

import mockdhan                                          # noqa: E402

PORT = int(os.environ.setdefault("MT_TEST_PORT", "3097"))
if mockdhan.M is None:
    mockdhan.serve(PORT, tick_every=3600)
os.environ.setdefault("MT_DHAN_API", f"http://127.0.0.1:{PORT}/v2")
os.environ.setdefault("MT_MASTER_URL", f"http://127.0.0.1:{PORT}/scrip-master.csv")
import trade                                             # noqa: E402

OPT = {"key": "NSE_FNO:1", "seg": "NSE_FNO", "id": "1", "opt": "PE", "lot": 200, "tick": 0.05}
STK = {"key": "NSE_EQ:2", "seg": "NSE_EQ", "id": "2", "lot": 1, "tick": 0.05}


def order(**kw):
    o = {"orderId": "9", "orderStatus": "PENDING", "orderType": "LIMIT", "transactionType": "BUY", "quantity": 400,
         "price": 51.55, "triggerPrice": 0, "exchangeSegment": "NSE_FNO", "validity": "DAY"}
    o.update(kw)
    return o


class Plan(unittest.TestCase):
    def test_option_market_goes_as_a_limit_past_the_price(self):
        body, err = trade.modify_plan(order(), {"type": "MARKET", "qty": 400, "price": 51.55}, OPT, ltp=50.0)
        self.assertIsNone(err)
        self.assertEqual((body["orderType"], body["price"], body["triggerPrice"]), ("LIMIT", 51.5, 0.0))
        self.assertIn("limit", body["_note"])
        sell, _ = trade.modify_plan(order(transactionType="SELL"), {"type": "MARKET", "qty": 400}, OPT, ltp=50.0)
        self.assertEqual(sell["price"], 48.5)

    def test_option_market_without_a_price_is_refused(self):
        _, err = trade.modify_plan(order(), {"type": "MARKET", "qty": 400}, OPT, ltp=0)
        self.assertIn("price", err)

    def test_stock_market_stays_market_with_no_price(self):
        body, err = trade.modify_plan(order(exchangeSegment="NSE_EQ", quantity=10), {"type": "MARKET", "qty": 10, "price": 100}, STK, 100)
        self.assertIsNone(err)
        self.assertEqual((body["orderType"], body["price"], body["triggerPrice"]), ("MARKET", 0.0, 0.0))

    def test_stop_needs_a_trigger_on_the_right_side(self):
        _, err = trade.modify_plan(order(), {"type": "STOP_LOSS", "qty": 400, "price": 52}, OPT, 50)
        self.assertIn("trigger", err)
        _, err = trade.modify_plan(order(), {"type": "STOP_LOSS", "qty": 400, "price": 51, "trigger": 52}, OPT, 50)
        self.assertIn("at or above", err)                                 # a buy stop-limit's price under its trigger
        _, err = trade.modify_plan(order(), {"type": "STOP_LOSS_MARKET", "qty": 400, "trigger": 49}, OPT, 50)
        self.assertIn("already below", err)                               # it would trigger at once
        body, err = trade.modify_plan(order(), {"type": "STOP_LOSS", "qty": 400, "price": 53, "trigger": 52.5}, OPT, 50)
        self.assertIsNone(err)
        self.assertEqual((body["price"], body["triggerPrice"]), (53.0, 52.5))

    def test_lots_fills_and_finished_orders(self):
        self.assertIn("multiple of 200", trade.modify_plan(order(), {"type": "LIMIT", "qty": 300, "price": 50}, OPT, 50)[1])
        self.assertIn("already filled", trade.modify_plan(order(filledQty=200), {"type": "LIMIT", "qty": 200, "price": 50}, OPT, 50)[1])
        self.assertIn("traded", trade.modify_plan(order(orderStatus="TRADED"), {"type": "LIMIT", "qty": 400, "price": 50}, OPT, 50)[1])

    def test_a_triggered_stop_cant_be_moved(self):
        _, err = trade.modify_plan(order(orderStatus="TRIGGERED", orderType="STOP_LOSS"),
                                   {"type": "STOP_LOSS", "qty": 400, "price": 53, "trigger": 52}, OPT, 50)
        self.assertIn("already triggered", err)

    def test_limit_needs_a_price(self):
        self.assertIn("price", trade.modify_plan(order(), {"type": "LIMIT", "qty": 400, "price": 0}, OPT, 50)[1])


if __name__ == "__main__":
    unittest.main()
