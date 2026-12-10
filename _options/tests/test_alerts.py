"""Live trade alerts: the watcher, and alerts reaching a phone through the real server code.
    cd _options && python3 -m unittest discover tests
"""
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import livewatch as lw  # noqa: E402
import optionbacktest as bt  # noqa: E402
import webpush  # noqa: E402

try:
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
except ImportError:                                           # notifications are optional on a PC
    ec = None


def day_with_trades(days, name, step, cycle):
    trading = sorted(days)
    for d in trading:
        exp = bt.expiry_for(d, trading, cycle)
        full, _ = bt.replay_buys(d, days[d], exp, 35, step=step, open_target=True, reading=True, calm=True, trend=True)
        if len(full) >= 2:
            return d, exp, full
    raise AssertionError("no demo day with two trades")


class WatcherMatchesBacktest(unittest.TestCase):
    def check(self, name, step, cycle, spot):
        days = bt.demo_days(30, spot=spot, step=step, cycle=cycle, seed=21)
        with tempfile.TemporaryDirectory() as tmp:
            for d in sorted(days):
                exp = bt.expiry_for(d, sorted(days), cycle)
                w, alerts = lw.Watcher(name, tmp, step), []
                for i, (m, s, ch) in enumerate(days[d]):
                    if i == 30:
                        w = lw.Watcher(name, tmp, step)        # server restart mid-morning
                    alerts += w.on_bar(d, m, s, ch, exp.isoformat(), 35)
                alerts += w.on_bar(d, days[d][-1][0], 0, {}, exp.isoformat(), 35)   # a repeated candle adds nothing
                full, _ = bt.replay_buys(d, days[d], exp, 35, step=step, open_target=True, reading=True, calm=True, trend=True)
                self.assertEqual(sorted((a["trade"]["setup"], a["trade"]["in"]) for a in alerts if a["kind"] == "entry"),
                                 sorted((t["setup"], t["in"]) for t in full))
                exits = {(a["trade"]["setup"], a["trade"]["in"]): a["trade"] for a in alerts if a["kind"] == "exit"}
                self.assertEqual(len(exits), len(full))
                for t in full:
                    got = exits[(t["setup"], t["in"])]
                    self.assertEqual((got["why"], got["net"], got["px_out"]), (t["why"], t["net"], t["px_out"]))

    def test_nifty_weekly(self):
        self.check("NIFTY", 50, "WEEK", 24500.0)

    def test_banknifty_monthly(self):
        self.check("BANKNIFTY", 100, "MONTH", 59000.0)

    def test_alert_wording(self):
        days = bt.demo_days(30, spot=59000.0, step=100, cycle="MONTH", seed=21)
        d, exp, full = day_with_trades(days, "BANKNIFTY", 100, "MONTH")
        w, alerts = lw.Watcher("BANKNIFTY", None, 100), []
        for m, s, ch in days[d]:
            alerts += w.on_bar(d, m, s, ch, exp.isoformat(), 35)
        e = next(a for a in alerts if a["kind"] == "entry")
        self.assertTrue(e["title"].startswith("BANK NIFTY · BUY "))
        self.assertIn("Stop: a 5-min close", e["body"])
        x = next(a for a in alerts if a["kind"] == "exit")
        self.assertIn("a lot after costs", x["body"])

    def test_state_reports_todays_walls(self):
        days = bt.demo_days(30, spot=59000.0, step=100, cycle="MONTH", seed=21)
        d = sorted(days)[3]
        exp = bt.expiry_for(d, sorted(days), "MONTH")
        w = lw.Watcher("BANKNIFTY", None, 100)
        for m, s_, ch in days[d][:2]:                         # 9:15 and 9:20 only: walls not read yet
            w.on_bar(d, m, s_, ch, exp.isoformat(), 35)
        self.assertIsNone(w.state(d)["walls"])
        for m, s_, ch in days[d][2:12]:
            w.on_bar(d, m, s_, ch, exp.isoformat(), 35)
        st = w.state(d)
        at = days[d][2]                                       # the 9:25 candle
        lv = bt.levels(at[1], at[2], bt.t_years(d, at[0], exp), 100)
        self.assertEqual((st["walls"]["put"], st["walls"]["call"]), (lv["dpw"], lv["dcw"]))
        self.assertEqual(st["bars"], 12)

    def test_slim_chain(self):
        chain = {"oc": {"59000.000000": {"ce": {"last_price": 210.5, "oi": 1000, "implied_volatility": 14.2},
                                         "pe": {"last_price": 190.0, "oi": 1500, "implied_volatility": 14.8}},
                        "70000.000000": {"ce": {"last_price": 0.05, "oi": 5}}}, "last_price": 59010}
        got = lw.slim_chain(chain, 59010, 100)
        self.assertEqual(list(got), [59000.0])                  # far strikes dropped
        self.assertEqual(got[59000.0]["PE"], {"c": 190.0, "oi": 1500.0, "iv": 14.8})


GOT = []


class Endpoint(BaseHTTPRequestHandler):
    def do_POST(self):
        GOT.append(self.rfile.read(int(self.headers["Content-Length"])))
        self.send_response(201)
        self.end_headers()

    def log_message(self, *a):
        pass


@unittest.skipIf(ec is None, "python3-cryptography not installed")
class AlertsReachThePhone(unittest.TestCase):
    """The server's own snapshot() with a pretend Dhan, and a pretend phone that decrypts what arrives."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        os.environ.update(OPT_DATA_DIR=cls.tmp, OPT_SHARED_SETTINGS=os.path.join(cls.tmp, "none.json"))
        sys.modules.pop("server", None)
        import server
        server.LEGACY_INDEX = True                            # the old setups' alert plumbing (now switched off live)
        cls.server = server
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), Endpoint)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def phone(self):
        key = ec.generate_private_key(ec.SECP256R1())
        pub = key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
        auth = os.urandom(16)

        def decrypt(body):
            salt, idlen = body[:16], body[20]
            as_pub = body[21:21 + idlen]
            shared = key.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), as_pub))
            h = lambda s, k, info, n: HKDF(algorithm=hashes.SHA256(), length=n, salt=s, info=info).derive(k)
            ikm = h(auth, shared, b"WebPush: info\x00" + pub + as_pub, 32)
            cek, nonce = h(salt, ikm, b"Content-Encoding: aes128gcm\x00", 16), h(salt, ikm, b"Content-Encoding: nonce\x00", 12)
            return json.loads(AESGCM(cek).decrypt(nonce, body[21 + idlen:], None)[:-1])
        return {"p256dh": webpush.b64u(pub), "auth": webpush.b64u(auth)}, decrypt

    def feed(self, name, step, cycle, spot):
        s = self.server
        days = bt.demo_days(30, spot=spot, step=step, cycle=cycle, seed=21)
        d, exp, full = day_with_trades(days, name, step, cycle)
        chains = iter({"last_price": sp, "oc": {f"{k:.6f}": {kind.lower(): {"last_price": o["c"], "oi": o["oi"], "implied_volatility": o["iv"]}
                                                           for kind, o in side.items()} for k, side in ch.items()}}
                      for _, sp, ch in days[d])
        s.expiries = lambda n: [exp.isoformat()]
        last = {}

        def chain_call(path, body):                           # one chain per candle; extra reads (BTST) get the last one
            last["c"] = next(chains, last.get("c"))
            return {"data": last["c"]}
        s.chain_call = chain_call
        for m, _, _ in days[d]:
            s.snapshot(name, d, m)
        return full

    def wait(self, n):
        for _ in range(100):
            if len(GOT) >= n:
                return
            time.sleep(0.05)

    def test_entries_and_exits_arrive_encrypted(self):
        s = self.server
        keys, decrypt = self.phone()
        self.assertEqual(s.PUSH.subscribe({"endpoint": f"http://127.0.0.1:{self.srv.server_port}/p", "keys": keys}, "iPhone"), "")
        GOT.clear()
        s.save_settings(alert_indices=["BANKNIFTY"])
        s.PAPER.settings(min_rr=0)                            # (so the demo day's trades are all bought here)
        full = self.feed("BANKNIFTY", 100, "MONTH", 59000.0)
        taken = len([c for c in s.PAPER.report()["closed"] if c["index"] == "BANKNIFTY"])
        self.assertGreater(taken, 0)
        self.wait(2 * taken)
        msgs = [decrypt(b) for b in GOT]
        # only what the paper account actually did reaches the phone, in plain words
        self.assertEqual(len(msgs), 2 * taken)
        self.assertTrue(all(m["url"] == "/?tab=pos" for m in msgs))
        entries = [m for m in msgs if m["title"].startswith("BOUGHT ")]
        exits = [m for m in msgs if m["title"].startswith("SOLD ")]
        self.assertEqual((len(entries), len(exits)), (taken, taken))
        self.assertRegex(entries[0]["title"], r"^BOUGHT \d+ lots? BANK NIFTY \d+ (CE|PE) @ ₹[\d,]+\.\d\d$")
        self.assertTrue(all(m["body"].startswith("Stop BANK NIFTY ") for m in entries))
        self.assertRegex(exits[0]["title"], r"^SOLD \d+ lots? BANK NIFTY \d+ (CE|PE) @ ₹[\d,.]+ · [+−]₹[\d,]+$")
        self.assertTrue(all("Paper account" not in m["body"] and len(m["body"]) < 90 for m in msgs))   # one short line, with the reason
        hist = [h for h in s.alert_history() if h["index"] == "BANKNIFTY"]
        self.assertEqual(len(hist), 2 * len(full))            # every signal is still kept in the history
        self.assertEqual(len([h for h in hist if h["sent"]]), 2 * taken)
        self.assertTrue(all(h["detail"] for h in hist))
        s.PAPER.settings(min_rr=3)

        GOT.clear()                                           # NIFTY alerts switched off: recorded, not sent
        full_n = self.feed("NIFTY", 50, "WEEK", 24500.0)
        time.sleep(0.5)
        self.assertEqual(GOT, [])
        hist_n = [h for h in s.alert_history() if h["index"] == "NIFTY"]
        intraday = [h for h in hist_n if "BTST" not in h["detail"] and "STBT" not in h["detail"]]   # (a 15:20 BTST may fire too)
        self.assertEqual(len(intraday), 2 * len(full_n))
        self.assertFalse(any(h["sent"] for h in hist_n))

        r = s.PAPER.report()                                  # the paper account traded both indices
        night = ("btst", "stbt")                              # a 15:20 BTST may be bought and held overnight
        taken_i = [c for c in r["closed"] if c["setup"] not in night]
        skipped_i = [x for x in s.PAPER.s["skipped"] if x["setup"] not in night]
        self.assertEqual(len(taken_i) + len(skipped_i), len(full) + len(full_n))   # every entry: taken or skipped
        self.assertEqual([p for p in r["open"] if p["setup"] not in night], [])
        self.assertAlmostEqual(r["equity"], r["capital"] + sum(c["pnl"] for c in r["closed"]) + sum(p["upnl"] for p in r["open"]),
                               delta=len(r["closed"]) + 1)


if __name__ == "__main__":
    unittest.main()
