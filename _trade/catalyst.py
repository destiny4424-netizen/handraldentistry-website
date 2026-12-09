"""News radar (8 Dec 2026): every F&O stock's news, sorted into what moves a stock, and a news score for each.

Two sources, read by the desk on its own:
  NSE announcements  what the companies file themselves ("Bagging/Receiving of orders/contracts", results,
                     buyback, ...), with the filing's summary text: the surest way to catch an order win.
                     Every 10 minutes, market hours too (one request).
  Google News        headlines for each F&O stock (last 3 days). The full sweep runs outside market hours
                     (before 9:00, after 15:45, weekends), one stock every couple of seconds.

Each story gets a type and a weight (good + / bad -), the order or deal size in crore when it says, and how
fresh it is. A stock's news score adds its types (the strongest story of each type, so ten outlets repeating one
order count once), full weight for a day and half for the two days after, between -10 and +10.
"""
import json
import os
import re
import threading
import time
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))
KEEP_H = 72                                             # stories older than 3 days are dropped
BIG_ORDER_CR = 1000                                     # an order this size or bigger is "big" (and alerted)
USD_INR = 88.0

# (type, label, weight, pattern) - the first that matches a story is its type
RULES = [
    ("fraud", "SEBI / probe / fraud", -7, r"\b(sebi (order|bars|bans|penalty|probe|notice|show.?cause)|probe|raid|raids|"
                                          r"(accounting|financial|alleged|corporate|promoter|loan) fraud|fraud (case|probe|charges?|"
                                          r"allegations?) (against|at)|"
                                          r"enforcement directorate|\bed\b (raid|searches)|income.?tax (raid|search)|forensic audit|"
                                          r"default(s|ed)? on|insolvency|nclt admits)"),
    ("fda_bad", "USFDA warning / import alert", -6, r"(warning letter|import alert|form 483|483 observations|oai status)"),
    ("results_bad", "Weak results", -6, r"(profit|earnings|ebitda|pat)\s+(falls?|drops?|declines?|slumps?|plunges?|tanks?|dips?|"
                                        r"down|misses|halves|shrinks)|(net )?loss widens|swings? to (a )?loss|misses estimates|"
                                        r"(posts?|reports?) (a )?(net )?loss"),
    ("guidance_cut", "Guidance cut", -5, r"(cuts?|lowers?|slashes?) (its )?(fy\d* )?(revenue |growth |margin )?guidance"),
    ("exit", "Top exit", -4, r"\b(ceo|cfo|md|managing director|chairman|auditor|whole.?time director)\b.{0,30}\bresign"),
    ("downgrade", "Downgrade / target cut", -4, r"\bdowngrade[sd]?\b|target (price )?(cut|lowered|reduced)|cuts? (the )?target"),
    ("stake_sell", "Promoter / big holder selling", -3, r"(promoter|founder|parent|stake).{0,40}\b(sells?|offloads?|trims?|"
                                                        r"pares|divests?)\b|\b(sells?|offloads?|trims?|pares) (\S+ ){0,3}stake|block deal|"
                                                        r"\bofs\b|offer for sale|pledge"),
    ("disruption", "Plant shutdown / fire / strike", -4, r"(plant|factory|unit|facility).{0,30}(shut|fire|blast|halt)|"
                                                         r"\b(fire|blast|explosion) at\b|\bstrike\b.{0,20}(workers|plant)"),
    ("tax", "Tax demand / penalty", -2, r"\b(gst|tax|income.?tax|customs|excise|penalty|demand)\b.{0,25}\b(notice|order|demand|"
                                        r"penalty)s?\b|penalty of|show.?cause notice|assessment order"),
    ("order", "Order win", 6, r"\b(bag(s|ged|ging)?|win(s|ning)?|won|secure[sd]?|securing|receive[sd]?|receiving|gets?|"
                              r"lands|landed|clinch(es|ed)?|award(ed)?|signs?|signed|inks?|inked)\b.{0,60}\b(orders?|contracts?|"
                              r"deal|project)\b|"
                              r"\b(big|major|large|fresh|new|mega|huge|repeat) (export )?orders?\b|letter of (award|intent|acceptance)|\bloa\b|order (worth|of|inflow|book)|"
                              r"orders?/contracts?"),
    ("results_good", "Strong results", 5, r"(profit|earnings|ebitda|pat|revenue)\s+(jumps?|rises?|surges?|soars?|climbs?|grows?|"
                                          r"up|beats?|doubles?|zooms?|spurts?|jumped|rose|surged)|beats? (street |analyst )?"
                                          r"estimates|record (quarterly )?(profit|revenue)"),
    ("guidance_up", "Guidance raised", 4, r"(raises?|ups?|hikes?|lifts?) (its )?(fy\d* )?(revenue |growth |margin )?guidance"),
    ("upgrade", "Upgrade / target raised", 4, r"\bupgrade[sd]?\b.{0,40}\b(to (buy|add|accumulate|outperform|overweight|neutral|"
                                              r"hold)|rating|stock|shares)\b|rating upgrade|upgraded by|(brokerage|analysts?|jefferies|"
                                              r"morgan stanley|goldman|clsa|nomura|citi|jp ?morgan|ubs|macquarie|bernstein|motilal|"
                                              r"kotak|nuvama|emkay|hsbc|bofa)\b.{0,40}\bupgrade|target (price )?(raised|hiked|increased)|"
                                              r"raises? (the |its )?target"),
    ("buyback", "Buyback", 4, r"buy.?back"),
    ("approval", "Approval", 3, r"(usfda|fda|dcgi|regulatory|government|cabinet|cci|rbi|sebi|nod|final) (approval|nod|clearance)|"
                                r"gets? (the )?(nod|approval|clearance)|approval for"),
    ("stake_buy", "Promoter / big holder buying", 3, r"(promoter|founder|parent).{0,40}\b(buys?|raises?|hikes?|increases?|ups?)\b"
                                                     r".{0,15}stake|(buys?|picks? up|acquires?) (\S+ ){0,3}stake in (the )?company"),
    ("bonus", "Bonus / split", 3, r"\bbonus (issue|shares?)\b|stock split|sub.?division of (equity )?shares"),
    ("expansion", "Capacity / expansion / capex", 2, r"(capacity|expansion|commission(s|ed|ing)?|new plant|capex|greenfield|"
                                                       r"brownfield|approves? .{0,40}(project|investment))"),
    ("deal", "Acquisition / merger", 2, r"\b(acquire[sd]?|acquisition|takeover|merger|amalgamation|demerger|joint venture|\bjv\b)"),
    ("dividend", "Dividend", 1, r"\b(special |interim |final )?dividend\b"),
    ("fundraise", "Fund raising (dilution)", -1, r"\b(qip|fund.?rais|rights issue|preferential (issue|allotment)|ncd)"),
]
LABEL = {t: l for t, l, _w, _p in RULES}
_RX = [(t, w, re.compile(p, re.I)) for t, _l, w, p in RULES]
_AMT = re.compile(r"(rs\.?|₹|inr|\$|usd|us\$)\s*([\d,]+(?:\.\d+)?)\s*-?\s*(lakh crore|lakh cr|crores?|cr\b|billion|bn\b|million|mn\b)?", re.I)
RULES_V = 3                                             # bump when the rules change: stored stories are sorted again
_TRIVIAL = re.compile(r"cyber.?fraud|customer|consumer (forum|commission)|refund|compensation|as fraud|borrower|"
                      r"\bfraudsters?\b|online fraud|phishing|(flags|reports|declares|classifies|tags) .{0,40}fraud", re.I)           # a bank's customer case isn't the bank's fraud
_VERB = re.compile(r"\b(bag|win|won|secur|receiv|get|land|clinch|award|sign|ink)", re.I)
_BIG_WORDS = re.compile(r"\b(largest|biggest|mega|record|single largest)\b.{0,20}\b(order|contract|deal)", re.I)


def amount_cr(text):
    """The biggest money amount in the text, in crore of rupees (None if it names none)."""
    best = None
    for cur, num, unit in _AMT.findall(text or ""):
        try:
            v = float(num.replace(",", ""))
        except ValueError:
            continue
        unit, usd = (unit or "").lower(), cur.lower() in ("$", "usd", "us$")
        if unit.startswith("lakh"):
            cr = v * 1e5
        elif unit.startswith("cr"):
            cr = v
        elif unit in ("billion", "bn"):
            cr = v * 1e9 / 1e7 * (USD_INR if usd else 1)
        elif unit in ("million", "mn"):
            cr = v * 1e6 / 1e7 * (USD_INR if usd else 1)
        else:
            cr = v / 1e7 * (USD_INR if usd else 1)          # a plain number of rupees
            if cr < 1:
                continue
        best = max(best or 0, cr)
    return round(best, 1) if best else None


def classify(text, sym=None, name=None, own=False):
    """(type, weight, crore) of one story, or (None, 0, crore) when it's none of the types that move a stock.
    With sym (and name): an order counts only when this company is the one that won it, named before the
    verb ("Tata Projects wins POWERGRID contract" is Tata Projects' order, not POWERGRID's). own: the
    company's own filing, which is always about itself."""
    t = " ".join((text or "").split())
    cr = amount_cr(t)
    for typ, w, rx in _RX:
        m = rx.search(t)
        if m:
            if typ == "fraud" and _TRIVIAL.search(t):
                continue
            if typ == "order" and sym and not own and _VERB.match(m.group(0)) and not mentions(t[:m.start()], sym, name):
                continue
            if typ == "order" and ((cr and cr >= BIG_ORDER_CR) or _BIG_WORDS.search(t)):
                w = 9                                   # a big order
            return typ, w, cr
    return None, 0, cr


def _key(title):
    words = re.findall(r"[a-z0-9]+", (title or "").lower())
    return " ".join(words[:10])


class Radar:
    """Stories per stock, kept for 3 days on disk, and each stock's news score."""

    def __init__(self, path, now_fn=lambda: datetime.now(IST)):
        self.path, self.now = path, now_fn
        self.lock = threading.Lock()
        try:
            with open(path) as f:
                self.s = json.load(f)
        except (OSError, ValueError):
            self.s = {}
        self.s.setdefault("items", {})                  # sym -> [story]
        self.s.setdefault("alerted", [])                # story ids already sent to the phone
        self.s.setdefault("swept", {})                  # sym -> last Google News check (epoch)
        self.s.setdefault("digest", "")                 # the day the pre-market summary went out
        if self.s.get("v") != RULES_V:                   # sorted by older rules: sort again, drop what isn't news now
            for sym, rows in list(self.s["items"].items()):
                keep = []
                for r in rows:
                    typ, w, cr = classify(f"{r['title']} {r.get('text') or ''}", sym, r.get("name"), r.get("own", r.get("source") == "NSE filing"))
                    if typ:
                        keep.append(dict(r, type=typ, label=LABEL[typ], w=w, cr=cr))
                self.s["items"][sym] = keep
            self.s["v"] = RULES_V

    def save(self):
        with self.lock:
            tmp = self.path + ".tmp"
            with open(tmp, "w") as f:
                json.dump(self.s, f)
            os.replace(tmp, self.path)

    def add(self, sym, title, ts, source, link="", text="", name=None, own=False):
        """Keep a story if it's new and one of the types that move a stock; True when added."""
        typ, w, cr = classify(f"{title} {text}", sym, name, own)
        if not typ or time.time() - ts > KEEP_H * 3600:
            return False
        k = _key(title)
        with self.lock:
            rows = self.s["items"].setdefault(sym, [])
            if any(r["key"] == k for r in rows):
                return False
            rows.append({"id": f"{sym}:{k}", "key": k, "type": typ, "label": LABEL[typ], "w": w, "cr": cr,
                         "title": (title or "")[:200], "ts": int(ts), "source": source, "link": link,
                         "text": (text or "")[:400], "name": name, "own": own})
        return True

    def prune(self):
        cut = time.time() - KEEP_H * 3600
        with self.lock:
            for sym in list(self.s["items"]):
                self.s["items"][sym] = [r for r in self.s["items"][sym] if r["ts"] >= cut]
                if not self.s["items"][sym]:
                    del self.s["items"][sym]
            self.s["alerted"] = self.s["alerted"][-500:]

    def score(self, sym, at=None):
        """Between -10 and +10: each type's strongest story, full for a day, half for the two after."""
        at = at or time.time()
        best = {}
        for r in self.s["items"].get(sym, []):
            age = at - r["ts"]
            if age < -3600:
                continue
            v = r["w"] * (1 if age < 24 * 3600 else 0.5)
            if abs(v) > abs(best.get(r["type"], 0)):
                best[r["type"]] = v
        return max(-10, min(10, round(sum(best.values()), 1)))

    def table(self, ltp_of=None, key_of=None):
        """The stocks in the news, strongest score either way first, each with its stories newest first."""
        out = []
        for sym, rows in self.s["items"].items():
            sc = self.score(sym)
            if not sc:
                continue
            rows = sorted(rows, key=lambda r: -r["ts"])
            top = max(rows, key=lambda r: (abs(r["w"]), r["ts"]))
            out.append({"sym": sym, "key": key_of(sym) if key_of else None, "score": sc, "top": top, "items": rows[:5]})
        out.sort(key=lambda x: -abs(x["score"]))
        return out

    def to_alert(self):
        """Stories worth a phone alert that haven't been sent: big orders and the strongest good or bad news."""
        sent, out = set(self.s["alerted"]), []
        for sym, rows in self.s["items"].items():
            for r in rows:
                if r["id"] not in sent and abs(r["w"]) >= 6 and time.time() - r["ts"] < 24 * 3600:
                    out.append(dict(r, sym=sym))
        with self.lock:
            self.s["alerted"] += [r["id"] for r in out]
        out.sort(key=lambda r: (-abs(r["w"]), -r["ts"]))
        return out


def one_line(sym, r):
    amt = f" ₹{r['cr']:,.0f} cr" if r.get("cr") else ""
    return f"{'🟢' if r['w'] > 0 else '🔴'} {sym}: {r['label']}{amt} — {r['title'][:110]}"


# -- sources ------------------------------------------------------------------------------------------------
def nse_rows(raw):
    """NSE's corporate announcements JSON -> [(sym, title, ts, link, text)]."""
    out = []
    for row in raw if isinstance(raw, list) else (raw or {}).get("data") or []:
        sym = (row.get("symbol") or "").strip().upper()
        when = row.get("sort_date") or row.get("an_dt") or row.get("dt") or ""
        ts = None
        for fmt in ("%Y-%m-%d %H:%M:%S", "%d-%b-%Y %H:%M:%S", "%d%m%Y%H%M%S"):
            try:
                ts = datetime.strptime(when.strip(), fmt).replace(tzinfo=IST).timestamp()
                break
            except ValueError:
                continue
        if not sym or ts is None:
            continue
        desc = (row.get("desc") or "").strip()
        text = " ".join((row.get("attchmntText") or "").split())
        title = f"{desc}: {text[:160]}" if text else desc
        out.append((sym, title, ts, row.get("attchmntFile") or "", text))
    return out


GENERIC = {"the", "bharat", "tata", "indian", "india", "hindustan", "state", "adani", "bajaj", "national", "power", "oil",
           "bank", "of", "general", "life", "mahindra", "united", "jindal", "jsw", "steel", "larsen", "housing", "finance"}


def mentions(title, sym, name):
    """Does a headline name this company (its symbol, or the distinctive part of its name)? Keeps roundups of
    other companies out of a stock's news."""
    t = " " + re.sub(r"[^a-z0-9&]+", " ", (title or "").lower()) + " "
    if f" {sym.lower()} " in t:
        return True
    words = [w for w in re.sub(r"[^a-z0-9&]+", " ", (name or "").lower()).split() if w not in ("ltd", "limited", "co", "company")]
    if not words:
        return False
    first = next((w for w in words if w not in GENERIC and len(w) >= 3), None)
    if first and f" {first} " in t:
        return True
    return len(words) >= 2 and f" {words[0]} {words[1]} " in t


def nse_json(url, timeout=12):
    """GET a JSON API of nseindia.com (it wants its home page's cookies first)."""
    import http.cookiejar
    import urllib.request
    ua = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"
    op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    hdr = {"User-Agent": ua, "Accept": "*/*", "Accept-Language": "en-US,en;q=0.9",
           "Referer": "https://www.nseindia.com/companies-listing/corporate-filings-announcements"}
    op.open(urllib.request.Request("https://www.nseindia.com/", headers=hdr), timeout=timeout).read()
    return json.loads(op.open(urllib.request.Request(url, headers=hdr), timeout=timeout).read())


def fetch_nse(get_json=nse_json):
    """The latest announcements from NSE (get_json(url) does the cookie dance); [] if NSE can't be reached."""
    try:
        return nse_rows(get_json("https://www.nseindia.com/api/corporate-announcements?index=equities"))
    except Exception:
        return []
