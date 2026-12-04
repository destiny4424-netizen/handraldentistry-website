"""Made-up candles for demo mode (no Dhan keys, or --demo). The same symbol always gets the same candles."""
import random
from datetime import datetime, time, timedelta

from scan import IST

SYMBOLS = ["RELIANCE", "HDFCBANK", "ICICIBANK", "INFY", "TCS", "SBIN", "BHARTIARTL", "LT", "ITC", "AXISBANK",
           "KOTAKBANK", "HINDUNILVR", "BAJFINANCE", "MARUTI", "SUNPHARMA", "TATAMOTORS", "TITAN", "ULTRACEMCO",
           "NTPC", "POWERGRID", "ONGC", "COALINDIA", "TATASTEEL", "JSWSTEEL", "HINDALCO", "ADANIENT", "WIPRO",
           "HCLTECH", "TECHM", "M&M", "DRREDDY", "CIPLA", "DIVISLAB", "EICHERMOT", "HEROMOTOCO", "BPCL", "IOC",
           "DLF", "TRENT", "VEDL"]


def _last_session():
    d = datetime.now(IST).date()
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d


def _walk(rng, n, start, drift, vol):
    """n (o, h, l, c) candles of a random walk."""
    out, p = [], start
    for _ in range(n):
        o = p
        c = o * (1 + rng.gauss(drift, vol))
        h = max(o, c) * (1 + abs(rng.gauss(0, vol / 2)))
        l = min(o, c) * (1 - abs(rng.gauss(0, vol / 2)))
        out.append((o, h, l, c))
        p = c
    return out


def daily(sym, n=300):
    rng = random.Random("d" + sym)
    drift = rng.choice([0.0018, 0.0012, 0.0, -0.0012, -0.0018])
    days, d = [], _last_session()
    while len(days) < n:
        if d.weekday() < 5:
            days.append(d)
        d -= timedelta(days=1)
    days.reverse()
    bars = _walk(rng, n, rng.uniform(200, 3000), drift, 0.015)
    rows = []
    for i, (day, (o, h, l, c)) in enumerate(zip(days, bars)):
        v = rng.uniform(0.6, 1.4) * 1e6 * (2.2 if i == n - 1 and rng.random() < 0.5 else 1)
        t = int(datetime.combine(day, time(0, 0), IST).timestamp())
        rows.append({"t": t, "o": round(o, 2), "h": round(h, 2), "l": round(l, 2), "c": round(c, 2), "v": int(v)})
    return rows


def intraday(sym, sessions=5, today_bars=30):
    """5-minute candles of the last few sessions; the last session stops after today_bars candles."""
    rng = random.Random("i" + sym)
    drift = rng.choice([0.0006, 0.0003, 0.0, 0.0, -0.0003, -0.0006])
    days, d = [], _last_session()
    while len(days) < sessions:
        if d.weekday() < 5:
            days.append(d)
        d -= timedelta(days=1)
    days.reverse()
    rows, p = [], rng.uniform(200, 3000)
    for k, day in enumerate(days):
        last = k == len(days) - 1
        n = today_bars if last else 75
        bars = _walk(rng, n, p, drift if last else rng.gauss(0, 0.0003), 0.0025)
        boost = 2.0 if last and rng.random() < 0.5 else 1.0
        start = datetime.combine(day, time(9, 15), IST)
        for i, (o, h, l, c) in enumerate(bars):
            v = rng.uniform(0.6, 1.4) * 40000 * boost * (2 if i < 3 else 1)
            rows.append({"t": int((start + timedelta(minutes=5 * i)).timestamp()), "o": round(o, 2),
                         "h": round(h, 2), "l": round(l, 2), "c": round(c, 2), "v": int(v)})
        p = bars[-1][3]
    return rows
