"""News and upcoming events for screener stocks (news.py, on the scanner's events helpers), without the internet.
    cd _trade && python3 -m unittest discover tests
"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import news                                              # noqa: E402
import events                                            # noqa: E402  (from _scanner, put on the path by news)


class News(unittest.TestCase):
    def setUp(self):
        news._cache.clear()

    def test_headlines_deals_and_upcoming(self):
        calls = []

        def fake_news(name, sym):
            calls.append(sym)
            return [{"title": "Tata Steel bags ₹2,000 crore order", "source": "X", "ts": 1, "link": "l", "tone": "good", "deal": True},
                    {"title": "Tata Steel Q2 results today", "source": "Y", "ts": 2, "link": "m", "tone": "", "results": True}]
        cal = lambda: {"TATASTEEL": [{"date": "2026-12-03", "purpose": "Financial Results"}], "SBIN": []}
        v = news.for_stock("TATASTEEL", "Tata Steel", news_fn=fake_news, cal_fn=cal)
        self.assertEqual(v["upcoming"], [{"date": "2026-12-03", "purpose": "Financial Results"}])
        self.assertTrue(v["news"][0]["deal"] and v["news"][1]["results"])
        news.for_stock("TATASTEEL", "Tata Steel", news_fn=fake_news, cal_fn=cal)
        self.assertEqual(calls, ["TATASTEEL"])                                  # cached for 30 minutes

    def test_a_source_down_is_just_empty(self):
        def boom(*a):
            raise OSError("no internet")
        v = news.for_stock("SBIN", "State Bank", news_fn=boom, cal_fn=boom)
        self.assertEqual((v["news"], v["upcoming"]), ([], []))

    def test_many_at_once(self):
        out = news.for_stocks([(s, s) for s in ("A", "B", "C")], news_fn=lambda n, s: [], cal_fn=lambda: {})
        self.assertEqual([x["sym"] for x in out], ["A", "B", "C"])

    def test_deal_words_tag_headlines(self):
        events._CACHE.clear()
        rss = ("<rss><channel>"
               "<item><title>Infosys block deal: 2 crore shares change hands - ET</title><source>ET</source>"
               "<pubDate>Mon, 30 Nov 2026 05:00:00 GMT</pubDate><link>a</link></item>"
               "<item><title>Infosys shares edge higher - BS</title><source>BS</source>"
               "<pubDate>Mon, 30 Nov 2026 04:00:00 GMT</pubDate><link>b</link></item>"
               "</channel></rss>").encode()
        real = events._get
        events._get = lambda url, ttl, headers=None, timeout=12: rss
        try:
            items = events.stock_news("Infosys", "INFY", n=5, days=7)
        finally:
            events._get = real
        self.assertEqual([x["deal"] for x in items], [True, False])
        self.assertEqual(items[0]["title"], "Infosys block deal: 2 crore shares change hands")


if __name__ == "__main__":
    unittest.main()
