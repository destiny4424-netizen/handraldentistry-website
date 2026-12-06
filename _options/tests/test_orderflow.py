"""Order flow: packet parsing, buyer/seller classification, footprint candles, imbalances, the API.
    cd _options && python3 -m unittest discover tests
"""
import json
import os
import socket
import struct
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import orderflow as of  # noqa: E402
import stream  # noqa: E402
import wsclient  # noqa: E402

DAY = datetime(2026, 12, 7, 10, 0, tzinfo=of.IST)        # a Monday, 10:00


def ts(m, s=0):
    return DAY.replace(hour=m // 60, minute=m % 60, second=s).timestamp()


def pkt(ltp, vol, bid, ask, bq=10, aq=10):
    return {"ltp": ltp, "vol": vol, "tbq": bq * 100, "tsq": aq * 100,
            "bids": [[bid - i, bq, 1] for i in range(5)], "asks": [[ask + i, aq, 1] for i in range(5)]}


class Parse(unittest.TestCase):
    def test_full_packet_keeps_trade_and_book_fields(self):
        body = struct.pack("<fhifiiiiiiffff", 26150.5, 75, 1765000000, 26140.0, 123450, 9000, 12000, 5, 6, 4,
                           26100.0, 26090.0, 26200.0, 26050.0)
        depth = b"".join(struct.pack("<iihhff", 100 + k, 200 + k, 3, 4, 26150.0 - k, 26151.0 + k) for k in range(5))
        buf = struct.pack("<BhBi", stream.FULL, 162, 2, 66688) + body + depth
        self.assertEqual(len(buf), 162)
        key, f = stream.parse(buf)[0]
        self.assertEqual(key, "NSE_FNO:66688")
        self.assertEqual((f["ltp"], f["vol"], f["ltq"], f["tbq"], f["tsq"]), (26150.5, 123450, 75, 12000, 9000))
        self.assertEqual(f["bids"][0], [26150.0, 100, 3])
        self.assertEqual(f["asks"][4], [26155.0, 204, 4])


class Classify(unittest.TestCase):
    def test_against_the_previous_book_then_the_tick_rule(self):
        self.assertEqual(of.classify(101, 100, 100, 101, 0), 1)      # at the offer: a buyer
        self.assertEqual(of.classify(100, 101, 100, 101, 0), -1)     # at the bid: a seller
        self.assertEqual(of.classify(100.8, 100, 100, 101, 0), 1)    # nearer the offer
        self.assertEqual(of.classify(100.5, 100, 100, 101, 0), 1)    # the middle: up-tick
        self.assertEqual(of.classify(100.5, 100.5, 100, 101, -1), -1)  # middle, no change: as last time
        self.assertEqual(of.classify(100, None, None, None, 0), 0)    # nothing to go on


class Footprint(unittest.TestCase):
    def setUp(self):
        self.f = of.Flow("NIFTY", 75)

    def feed(self, seq):
        for m, s, p in seq:
            self.f.on_tick(p, ts(m, s))

    def test_volume_is_split_into_buyers_and_sellers_by_price(self):
        m = 10 * 60
        self.feed([(m, 0, pkt(26100, 1000, 26099, 26101)),          # first packet: only a reference
                   (m, 1, pkt(26101, 1000 + 750, 26100, 26102)),     # 750 at the offer = 10 lots bought
                   (m, 2, pkt(26100, 1750 + 300, 26100, 26101)),     # 300 at the bid = 4 lots sold
                   (m, 3, pkt(26100, 2050, 26100, 26101))])          # no new volume: nothing added
        v = self.f.view(1, row=1)
        c = v["candles"][0]
        self.assertEqual((c["buy"], c["sell"], c["delta"], c["cvd"]), (10, 4, 6, 6))
        rows = {r["p"]: r for r in c["rows"]}
        self.assertEqual((rows[26101]["buy"], rows[26100]["sell"]), (10, 4))
        self.assertEqual(c["poc"], 26101)
        self.assertEqual((c["o"], c["h"], c["l"], c["c"]), (26100, 26101, 26100, 26100))

    def test_candles_group_minutes_and_cvd_carries(self):
        seq, vol = [], 0
        for i in range(10):                                         # 10 minutes: buyers, then sellers
            m = 10 * 60 + i
            for s in range(0, 60, 10):
                vol += 75
                up = i < 5
                p = 26100 + i if up else 26110 - i
                seq.append((m, s, pkt(p + (1 if up else 0), vol, p, p + 1)))
        self.feed(seq)
        v = self.f.view(5, row=5)
        self.assertEqual(len(v["candles"]), 2)
        a, b = v["candles"]
        self.assertGreater(a["delta"], 0)
        self.assertLess(b["delta"], 0)
        self.assertEqual(b["cvd"], a["delta"] + b["delta"])
        self.assertEqual((a["at"], b["at"]), ("10:00", "10:05"))
        self.assertEqual(v["delta"], b["cvd"])

    def test_outside_market_hours_volume_is_ignored(self):
        self.feed([(9 * 60 + 5, 0, pkt(26100, 100, 26099, 26101)), (9 * 60 + 5, 1, pkt(26101, 900, 26100, 26101))])
        self.assertEqual(self.f.view(1)["candles"], [])
        self.assertIsNotNone(self.f.view(1)["book"])                # the book still shows pre-open

    def test_imbalances_and_stacks(self):
        rows = [{"p": 104, "buy": 30, "sell": 1}, {"p": 103, "buy": 30, "sell": 2}, {"p": 102, "buy": 25, "sell": 3},
                {"p": 101, "buy": 2, "sell": 8}, {"p": 100, "buy": 1, "sell": 40}]
        of.mark_imbalances(rows)
        self.assertEqual([r["bi"] for r in rows], [True, True, True, False, False])
        self.assertEqual([r["si"] for r in rows], [False, False, False, False, True])  # 40 ≥ 3 × 2 buyers above
        self.assertEqual(of.stacked(rows), [{"side": "buy", "from": 102, "to": 104}])

    def test_new_high_on_selling_is_flagged(self):
        cs = [{"h": 10, "l": 5, "c": 9, "delta": 50}, {"h": 12, "l": 8, "c": 10, "delta": -30}]
        of.mark_divergence(cs)
        self.assertEqual((cs[0]["div"], cs[1]["div"]), (None, "high on selling"))

    def test_profile_value_area(self):
        mins = [(600, {"lv": {"100": [10, 10], "101": [30, 40], "102": [5, 5], "103": [1, 1]}})]
        p = of.profile(mins, 1)
        self.assertEqual(p["poc"], 101)
        self.assertLessEqual(p["val"], 101)
        self.assertGreaterEqual(p["vah"], 101)

    def test_survives_a_restart_in_the_day(self):
        d = tempfile.mkdtemp()
        f = of.Flow("NIFTY", 75, d, save_every=0)
        f.on_tick(pkt(26100, 1000, 26099, 26101), ts(600))
        f.on_tick(pkt(26101, 1750, 26100, 26102), ts(600, 1))
        g = of.Flow("NIFTY", 75, d)
        g.on_tick(pkt(26101, 1750, 26100, 26102), ts(600, 2))
        self.assertEqual(g.view(1)["candles"][0]["buy"], 10)

    def test_demo_day_and_reading(self):
        f = of.demo_flow("BANKNIFTY", 35, 59000.0, until=11 * 60)
        v = f.view(15)
        self.assertEqual(v["count"], (11 * 60 - of.OPEN) // 15)
        self.assertEqual(v["row"], 20)
        self.assertTrue(v["reading"])
        self.assertEqual(v["buy"] - v["sell"], v["delta"])
        json.dumps(v)


def full_packet(sid, ltp, vol, bid, ask):
    body = struct.pack("<fhifiiiiiiffff", ltp, 75, 0, ltp, vol, 900, 1200, 0, 0, 0, ltp, ltp, ltp, ltp)
    depth = b"".join(struct.pack("<iihhff", 75 * (k + 1), 75, 1, 1, bid - k, ask + k) for k in range(5))
    return struct.pack("<BhBi", stream.FULL, 162, 2, sid) + body + depth


class LiveFeed(unittest.TestCase):
    """A pretend Dhan feed on a local socket: the server's own stream subscribes in full mode and the packets land
    in the footprint."""

    def test_stream_to_footprint(self):
        lsock = socket.socket()
        lsock.bind(("127.0.0.1", 0))
        lsock.listen(1)
        got = {}

        def serve():
            c, _ = lsock.accept()
            head = b""
            while b"\r\n\r\n" not in head:
                head += c.recv(1024)
            lines = head.decode().split("\r\n")
            got["path"] = lines[0]
            key = next(ln.split(":", 1)[1].strip() for ln in lines if ln.lower().startswith("sec-websocket-key"))
            c.sendall(("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                       f"Sec-WebSocket-Accept: {wsclient.accept_key(key)}\r\n\r\n").encode())
            _fin, _op, data = wsclient.read_frame(c)
            got["sub"] = json.loads(data)
            for i, (px, vol, bid, ask) in enumerate([(26100, 7500, 26099, 26101), (26101, 7500 + 750, 26100, 26101),
                                                     (26100, 8250 + 150, 26100, 26101)]):
                c.sendall(wsclient.frame(wsclient.BINARY, full_packet(66688, px, vol, bid, ask), False))
            time.sleep(1)
            c.close()

        threading.Thread(target=serve, daemon=True).start()
        flow = of.Flow("NIFTY", 75)
        clock = [ts(600)]

        def on_quote(key, f):
            if key == "NSE_FNO:66688":
                clock[0] += 1
                flow.on_tick(f, clock[0])
        st = stream.Stream(f"ws://127.0.0.1:{lsock.getsockname()[1]}", lambda: ("1100", "tok"), on_quote)
        st.set_keys({"NSE_FNO:66688"})
        threading.Thread(target=st.run, daemon=True).start()
        for _ in range(50):
            if flow.packets >= 3:
                break
            time.sleep(0.1)
        st.enabled = False
        self.assertIn("clientId=1100", got["path"])
        self.assertEqual(got["sub"], {"RequestCode": 21, "InstrumentCount": 1,
                                      "InstrumentList": [{"ExchangeSegment": "NSE_FNO", "SecurityId": "66688"}]})
        c = flow.view(1, row=1)["candles"][0]
        self.assertEqual((c["buy"], c["sell"]), (10, 2))


class Api(unittest.TestCase):
    def test_demo_endpoint(self):
        tmp = tempfile.mkdtemp()
        os.environ.update(OPT_DATA_DIR=tmp, OPT_SHARED_SETTINGS=os.path.join(tmp, "none.json"))
        sys.modules.pop("server", None)
        import server
        v = server.orderflow_view("NIFTY", 5, None, 24)
        self.assertFalse(v["live"])
        self.assertLessEqual(len(v["candles"]), 24)
        self.assertEqual(v["count"], 75)


if __name__ == "__main__":
    unittest.main()
