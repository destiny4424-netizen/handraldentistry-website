"""Automatic Dhan login with the PIN and the authenticator (TOTP) when the token is rejected or runs out
(owner, 21 Dec 2026: Monday 9:02 "Dhan rejected the access token").
    cd _trade && python3 -m unittest discover tests
"""
import os
import sys
import tempfile
import time
import unittest
from datetime import datetime
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
os.environ.setdefault("MT_DATA_DIR", tempfile.mkdtemp())

import mockdhan                                          # noqa: E402

PORT = int(os.environ.setdefault("MT_TEST_PORT", "3097"))
if mockdhan.M is None:                                   # one pretend Dhan for all test files
    mockdhan.serve(PORT, tick_every=3600)
os.environ.setdefault("MT_DHAN_API", f"http://127.0.0.1:{PORT}/v2")
os.environ.setdefault("MT_MASTER_URL", f"http://127.0.0.1:{PORT}/scrip-master.csv")
import trade                                             # noqa: E402
import dhan                                              # noqa: E402

AUTH = f"http://127.0.0.1:{PORT}"


class Totp(unittest.TestCase):
    def test_rfc6238_codes(self):
        key = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"         # RFC 6238's SHA-1 secret "12345678901234567890"
        self.assertEqual(dhan.totp(key, t=59, digits=8), "94287082")
        self.assertEqual(dhan.totp(key.lower(), t=1111111109), "081804")
        self.assertEqual(dhan.totp("gezd gnbv gy3t qojq gezd gnbv gy3t qojq", t=1234567890), "005924")

    def test_bad_key(self):
        for k in ("", "1234", "not a key at all!!", "ABCDEFGH01"):
            with self.assertRaises(ValueError):
                dhan.totp_key(k)


class Generate(unittest.TestCase):
    def tearDown(self):
        mockdhan.TOKENS.add(mockdhan.TOKEN)

    def test_good_login_gives_a_working_token(self):
        tok = dhan.generate_token(mockdhan.CLIENT, mockdhan.PIN, dhan.totp(mockdhan.TOTP_KEY), AUTH)
        self.assertIn(tok, mockdhan.TOKENS)
        dhan.Dhan(mockdhan.CLIENT, tok, AUTH + "/v2").funds()   # accepted

    def test_wrong_pin_never_shows_the_pin(self):
        with self.assertRaises(dhan.DhanError) as c:
            dhan.generate_token(mockdhan.CLIENT, "98765", dhan.totp(mockdhan.TOTP_KEY), AUTH)
        self.assertNotIn("98765", str(c.exception) + c.exception.raw)
        self.assertEqual(c.exception.status, 400)

    def test_rejected_token_is_noted(self):
        d, woke = dhan.Dhan(mockdhan.CLIENT, "old-token", AUTH + "/v2"), []
        d.on_reject = lambda: woke.append(1)
        for _ in range(2):
            with self.assertRaises(dhan.DhanError):
                d.funds()
        self.assertEqual(d.rejected[0], "old-token")
        self.assertEqual(woke, [1])                        # the desk is woken once per token, not on every call


class Desk(unittest.TestCase):
    def setUp(self):
        self.saved = (dict(trade.SETTINGS), trade.D.client_id, trade.D.token, trade.DHAN_AUTH, trade.sync, trade.login_alert,
                      dict(trade.AUTO), trade.KITE)
        self.alerts = []
        trade.DHAN_AUTH = AUTH
        trade.sync = lambda *a, **k: None
        trade.login_alert = lambda t, b: self.alerts.append((t, b))
        trade.AUTO.update(last_try=0.0, next_ok=0.0, window=None, stop="", note="", warned=None, checked=None,
                          renew_at=0.0, no_renew=None, rejected_logins=[], fight_warned=None)
        trade.save_settings(client_id=mockdhan.CLIENT, access_token=mockdhan.TOKEN, dhan_pin=None, dhan_totp=None)
        trade.D.client_id, trade.D.token, trade.D.rejected = mockdhan.CLIENT, mockdhan.TOKEN, None

    def tearDown(self):
        s, trade.D.client_id, trade.D.token, trade.DHAN_AUTH, trade.sync, trade.login_alert, a, trade.KITE = self.saved
        trade.save_settings(**{k: s.get(k) for k in ("client_id", "access_token", "dhan_pin", "dhan_totp")})
        trade.AUTO.clear(); trade.AUTO.update(a)
        trade.D.rejected = None
        mockdhan.TOKENS.add(mockdhan.TOKEN)

    def reject(self):
        mockdhan.TOKENS.discard(mockdhan.TOKEN)
        with self.assertRaises(dhan.DhanError):
            trade.D.funds()

    def test_rejected_token_replaced_by_itself(self):
        trade.save_settings(dhan_pin=mockdhan.PIN, dhan_totp=mockdhan.TOTP_KEY)
        self.reject()
        trade.dhan_token_check()
        self.assertNotEqual(trade.D.token, mockdhan.TOKEN)
        self.assertEqual(trade.SETTINGS["access_token"], trade.D.token)
        trade.D.funds()                                    # the new token works
        self.assertIn("automatically", trade.STATUS["token_note"])
        self.assertEqual(self.alerts, [])
        st = trade.status()
        self.assertTrue(st["auto_login"])
        self.assertNotIn(mockdhan.PIN, str(st))
        self.assertNotIn(mockdhan.TOTP_KEY, str(st))

    def test_wrong_pin_stops_retrying_and_alerts(self):
        trade.save_settings(dhan_pin="9999", dhan_totp=mockdhan.TOTP_KEY)
        self.reject()
        trade.dhan_token_check()
        self.assertEqual(trade.D.token, mockdhan.TOKEN)
        self.assertTrue(trade.AUTO["stop"])
        self.assertEqual(len(self.alerts), 1)
        trade.AUTO["last_try"] = trade.AUTO["next_ok"] = 0.0   # even after the 2 minutes, no new try with the same PIN
        trade.dhan_token_check()
        self.assertEqual(trade.AUTO["last_try"], 0.0)

    def test_wrong_key_shows_the_code_sent(self):
        """Owner, 24 Dec 2026: "Invalid TOTP" twice. The error now says which code was sent, to compare with the app."""
        other = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"
        err = trade.auto_login("set up", mockdhan.CLIENT, mockdhan.PIN, other, force=True)
        self.assertIn("TOTP", err)
        self.assertIn(dhan.totp(other)[:6], err)
        self.assertIn("set up TOTP again", err)
        self.assertNotIn(other, err)
        self.assertNotIn(mockdhan.PIN, err)

    def test_another_app_making_tokens_is_named_once(self):
        """Owner, 25 Dec 2026: "end this access token issue permanently". Dhan keeps one token per account; when
        something else keeps making new ones, the desk logs in again each time and says so once a day."""
        trade.save_settings(dhan_pin=mockdhan.PIN, dhan_totp=mockdhan.TOTP_KEY)
        for i in range(4):
            tok = trade.D.token
            mockdhan.TOKENS.discard(tok)
            with self.assertRaises(dhan.DhanError):
                trade.D.funds()
            trade.AUTO["next_ok"], trade.AUTO["window"] = 0.0, None
            trade.dhan_token_check()
            self.assertNotEqual(trade.D.token, tok)
        fights = [a for a in self.alerts if "Another app" in a[0]]
        self.assertEqual(len(fights), 1)
        self.assertIn("only this desk", fights[0][1])

    def test_removal_report_in_status(self):
        f = trade.DATA / "gemini-removed.txt"
        try:
            f.write_text("25 Dec 2026 10:42 Gemini scanner removed: service stockai.service; deleted /opt/x;\n")
            self.assertIn("Gemini scanner removed", trade.status()["gemini_removed"])
        finally:
            f.unlink()
        self.assertEqual(trade.status()["gemini_removed"], "")

    def test_without_auto_login_one_alert_to_paste(self):
        self.reject()
        trade.dhan_token_check()
        trade.dhan_token_check()
        self.assertEqual(len(self.alerts), 1)
        self.assertIn("Paste a new one", trade.STATUS["token_note"])


class NoRenewForTotpTokens(Desk):
    """Owner, 22 Dec 2026: "Renewing failed ... Renewal of token not allowed for this token type". Dhan doesn't renew
    tokens made with the PIN + TOTP: with automatic login on the desk logs in again instead of renewing."""
    def expiring(self, secs, at=None):
        base = at.timestamp() if at else time.time()
        p = [mock.patch.object(trade.dhanlib, "token_expiry", lambda tok: base + secs if tok == mockdhan.TOKEN
                               else base + 86400),
             mock.patch.object(trade.D, "renew", mock.Mock(side_effect=dhan.DhanError(
                 'Dhan said no. Dhan says: {"errorCode":"INVALID_REQUEST",'
                 '"errorMessage":"Renewal of token not allowed for this token type"}', status=400)))]
        if at:
            p.append(mock.patch.object(trade, "now", lambda: at))
        for x in p:
            x.start()
            self.addCleanup(x.stop)
        return p[1].new

    def test_auto_login_on_never_renews_and_logs_in_in_the_last_hour(self):
        trade.save_settings(dhan_pin=mockdhan.PIN, dhan_totp=mockdhan.TOTP_KEY)
        renew = self.expiring(3 * 3600, datetime(2026, 12, 22, 15, 5, tzinfo=trade.IST))
        trade.dhan_token_check()
        self.assertEqual((renew.call_count, trade.D.token), (0, mockdhan.TOKEN))   # 3 hours left: nothing yet
        self.assertNotIn("Renewing failed", trade.STATUS["token_note"] or "")
        renew2 = self.expiring(40 * 60, datetime(2026, 12, 22, 15, 5, tzinfo=trade.IST))
        trade.dhan_token_check()
        self.assertEqual(renew2.call_count, 0)
        self.assertNotEqual(trade.D.token, mockdhan.TOKEN)                         # a fresh token by itself
        self.assertIn("automatically", trade.STATUS["token_note"])
        trade.D.funds()

    def test_fresh_token_before_the_market_when_it_would_run_out_in_the_session(self):
        trade.save_settings(dhan_pin=mockdhan.PIN, dhan_totp=mockdhan.TOTP_KEY)
        self.expiring(5 * 3600, datetime(2026, 12, 22, 8, 50, tzinfo=trade.IST))   # would stop at ~1:50 PM
        trade.dhan_token_check()
        self.assertNotEqual(trade.D.token, mockdhan.TOKEN)
        self.assertIn("fresh token for the day", trade.STATUS["token_note"])

    def test_auto_login_off_says_so_once_without_dhans_error(self):
        renew = self.expiring(3 * 3600, datetime(2026, 12, 22, 15, 5, tzinfo=trade.IST))
        trade.dhan_token_check()
        note = trade.STATUS["token_note"]
        self.assertIn("doesn't renew this kind of token", note)
        self.assertIn("automatic login", note)
        self.assertNotIn("INVALID_REQUEST", note)
        trade.AUTO["renew_at"] = 0.0
        trade.dhan_token_check()
        self.assertEqual(renew.call_count, 1)                                      # not asked again for this token


if __name__ == "__main__":
    unittest.main()
