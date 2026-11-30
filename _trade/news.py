"""News and upcoming events for the stocks the Screener gives (and any stock checked), with the Meridian
scanner's own helpers (_scanner/events.py): the latest headlines from Google News (last 7 days, tagged good /
bad / results / deal: block or bulk deals, stake changes, orders, takeovers, fund raising) and the company's
upcoming corporate events from NSE's event calendar (results, dividend, bonus, split, fund raising…).

Both are optional: if a source can't be reached the lists are just empty. Cached 30 minutes a stock.
"""
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "_scanner"))
import events                                            # noqa: E402  (the scanner's news helpers)

TTL = 1800
_cache, _lock = {}, threading.Lock()


def for_stock(sym, name=None, news_fn=None, cal_fn=None):
    """{"sym", "news": [{title, source, ts, link, tone, deal, results}], "upcoming": [{date, purpose}]}"""
    with _lock:
        hit = _cache.get(sym)
    if hit and time.time() - hit[0] < TTL:
        return hit[1]
    news_fn = news_fn or (lambda n, s: events.stock_news(n, s, n=5, days=7))
    cal_fn = cal_fn or events.event_calendar
    try:
        items = news_fn(name or sym, sym) or []
    except Exception:
        items = []
    try:
        upcoming = (cal_fn() or {}).get(sym, [])[:4]
    except Exception:
        upcoming = []
    out = {"sym": sym, "upcoming": upcoming,
           "news": [{"title": x.get("title"), "source": x.get("source"), "ts": x.get("ts"), "link": x.get("link"),
                     "tone": x.get("tone") or "", "deal": bool(x.get("deal")), "results": bool(x.get("results"))}
                    for x in items]}
    with _lock:
        _cache[sym] = (time.time(), out)
    return out


def for_stocks(pairs, **kw):
    """[(sym, name), …] (at most 20) fetched side by side."""
    pairs = list(pairs)[:20]
    with ThreadPoolExecutor(max_workers=6) as ex:
        return list(ex.map(lambda p: for_stock(p[0], p[1], **kw), pairs))
