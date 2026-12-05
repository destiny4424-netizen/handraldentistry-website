"""Web address watch (webwatch.py): an alert after two misses, once per outage, and one when it's back.
    cd _trade && python3 -m unittest discover tests
"""
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import webwatch                                          # noqa: E402


class Sites(unittest.TestCase):
    def test_site_of(self):
        self.assertEqual(webwatch.site_of("# managed\n\ntrade.1-2-3-4.sslip.io {\n\treverse_proxy x\n}\n"), "trade.1-2-3-4.sslip.io")
        self.assertEqual(webwatch.site_of("https://a.example:443, b.example {\n}"), "a.example")
        self.assertIsNone(webwatch.site_of("import x\n"))

    def test_sites_with_friendly_names(self):
        d = tempfile.mkdtemp()
        try:
            with open(os.path.join(d, "meridian-trade.caddy"), "w") as f:
                f.write("trade.example {\n}\n")
            with open(os.path.join(d, "other-app.caddy"), "w") as f:
                f.write("other.example {\n}\n")
            with open(os.path.join(d, "Caddyfile"), "w") as f:
                f.write("bot.example {\n}\n")                   # the main file isn't one of the apps
            self.assertEqual(webwatch.sites(d), [("Trading Desk", "trade.example"), ("other-app", "other.example")])
        finally:
            shutil.rmtree(d)


class Watch(unittest.TestCase):
    def setUp(self):
        self.sent, self.state = [], {"a.example": "", "b.example": ""}
        self.w = webwatch.Watch(lambda t, b, tag: self.sent.append((t, tag)),
                                lambda: [("A", "a.example"), ("B", "b.example")], lambda h: self.state[h])

    def test_two_misses_one_alert_then_back(self):
        self.state["a.example"] = "no answer"
        self.w.check()
        self.assertEqual(self.sent, [])                          # one miss could be a blip
        self.w.check()
        self.w.check()
        self.assertEqual(self.sent, [("A is not opening", "web-a.example")])   # once per outage
        self.state["a.example"] = ""
        self.w.check()
        self.assertEqual(self.sent[-1], ("A is back", "web-a.example"))
        self.w.check()
        self.assertEqual(len(self.sent), 2)

    def test_a_blip_is_forgotten(self):
        self.state["b.example"] = "no answer"
        self.w.check()
        self.state["b.example"] = ""
        self.w.check()
        self.state["b.example"] = "no answer"
        self.w.check()
        self.assertEqual(self.sent, [])

    def test_probe_of_a_closed_port_says_why(self):
        self.assertIn("no answer", webwatch.probe("x.example", port=1, timeout=2))


if __name__ == "__main__":
    unittest.main()
