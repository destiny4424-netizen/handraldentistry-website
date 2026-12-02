"""Company fundamentals: read a Screener.in company page and work out the numbers the picker scores.

Screener's company page (www.screener.in/company/<SYMBOL>/consolidated/) holds, in plain HTML:
  - the top ratios (Market Cap, Current Price, High / Low, Stock P/E, Book Value, Dividend Yield, ROCE, ROE),
  - ten-plus years of annual results (#profit-loss), balance sheets (#balance-sheet), cash flows (#cash-flow),
    efficiency ratios (#ratios), recent quarters (#quarters) and shareholding by quarter (#shareholding),
  - the compounded growth tables (sales, profit, stock price, ROE over 10 / 5 / 3 years),
  - the sector and industry, and its own machine-written pros and cons.

parse(html) turns the page into plain data; metrics(data) works out the ratios the scoring uses. The parser
reads tables by their row labels, not by position, so it survives small changes to the page. Anything it
can't find comes out as None and the criterion that needs it is shown as "no data", never as a pass.
"""
import re
from html.parser import HTMLParser

SECTIONS = ("quarters", "profit-loss", "balance-sheet", "cash-flow", "ratios", "shareholding")


def num(text):
    """'1,23,456' -> 123456.0, '12%' -> 12.0, '-5.2' -> -5.2, '' / '--' -> None."""
    if text is None:
        return None
    t = str(text).replace(",", "").replace("₹", "").replace("%", "").replace("Cr.", "").replace("\xa0", " ").strip()
    m = re.search(r"-?\d+(?:\.\d+)?", t)
    return float(m.group()) if m else None


def label(text):
    """Row label without Screener's '+' expanders and odd spaces: 'Sales\xa0+' -> 'Sales'."""
    t = re.sub(r"\s+", " ", (text or "").replace("\xa0", " ")).strip()
    return re.sub(r"\s*\+$", "", t).strip()


LEVELS = ("Broad Sector", "Sector", "Broad Industry", "Industry")


def _dedupe(name):
    """'Bharti Airtel Ltd Bharti Airtel Ltd' -> 'Bharti Airtel Ltd' (the page's heading can hold the name twice)."""
    w = name.split()
    for n in range(1, len(w) // 2 + 1):
        if len(w) % n == 0 and w == w[:n] * (len(w) // n):
            return " ".join(w[:n])
    return name


class _Page(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []                       # (tag, attrs) of open elements
        self.section = None                   # id of the <section> we are in
        self.section_depth = 0
        self.top, self.li = [], None          # top ratios: [(name, value text)]
        self.in_top = False
        self.tables = {}                      # section id -> [table]; table = {"cls", "rows": [[cell text]]}
        self.table = self.row = self.cell = None
        self.h1, self.in_h1 = "", False
        self.classes = {}                     # "Sector" / "Industry" / ... -> text
        self.link_title = None
        self.listing = None                   # "pros" / "cons" while inside those blocks
        self.listing_depth = 0
        self.pros, self.cons, self.item = [], [], None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        cls = a.get("class") or ""
        if tag in ("br", "img", "input", "meta", "link", "hr"):
            return
        self.stack.append(tag)
        depth = len(self.stack)
        if tag == "section" and a.get("id") in SECTIONS:
            self.section, self.section_depth = a["id"], depth
        if tag == "ul" and a.get("id") == "top-ratios":
            self.in_top = True
        if self.in_top and tag == "li":
            self.li = {"name": "", "value": "", "part": None}
        if self.li is not None and tag == "span":
            if "name" in cls.split():
                self.li["part"] = "name"
            elif "value" in cls.split() and self.li["part"] != "value":
                self.li["part"] = "value"
        if tag == "h1":
            self.in_h1 = True
        if tag == "a":
            level = a.get("title") if a.get("title") in LEVELS else None
            m = re.search(r"/market/((?:IN\d+/?)+)", a.get("href") or "")
            if not level and m:                      # /market/IN07/IN0701/IN070101/IN070101001/: depth = level
                depth = len([x for x in m.group(1).split("/") if x])
                level = LEVELS[min(depth, 4) - 1]
            if not level and "/company/compare/" in (a.get("href") or "") and not self.classes.get("Industry"):
                level = "Industry"                   # older pages link the industry to its peer comparison
            if level and not self.classes.get(level):
                self.link_title, self.classes[level] = level, ""
        if tag == "div" and self.listing is None and cls.split() and cls.split()[0] in ("pros", "cons"):
            self.listing, self.listing_depth = cls.split()[0], depth
        if self.listing and tag == "li":
            self.item = ""
        if self.section and tag == "table":
            self.table = {"cls": cls, "rows": []}
            self.tables.setdefault(self.section, []).append(self.table)
        if self.table is not None and tag == "tr":
            self.row = []
            self.table["rows"].append(self.row)
        if self.row is not None and tag in ("td", "th"):
            self.cell = ""

    def handle_endtag(self, tag):
        if tag not in self.stack:
            return
        while self.stack:                     # close anything left open inside (sloppy HTML)
            t = self.stack.pop()
            self._close(t, len(self.stack) + 1)
            if t == tag:
                break

    def _close(self, tag, depth):
        if tag in ("td", "th") and self.cell is not None and self.row is not None:
            self.row.append(re.sub(r"\s+", " ", self.cell.replace("\xa0", " ")).strip())
            self.cell = None
        elif tag == "tr":
            self.row = None
        elif tag == "table":
            self.table = None
        elif tag == "li" and self.li is not None:
            if self.li["name"].strip():
                self.top.append((label(self.li["name"]), re.sub(r"\s+", " ", self.li["value"]).strip()))
            self.li = None
        elif tag == "li" and self.item is not None and self.listing:
            t = re.sub(r"\s+", " ", self.item).strip()
            if t:
                (self.pros if self.listing == "pros" else self.cons).append(t)
            self.item = None
        elif tag == "ul" and self.in_top:
            self.in_top = False
        elif tag == "h1":
            self.in_h1 = False
        elif tag == "a":
            self.link_title = None
        if tag == "div" and self.listing and depth == self.listing_depth:
            self.listing = None
        if tag == "section" and depth == self.section_depth:
            self.section = None

    def handle_data(self, data):
        if self.cell is not None:
            self.cell += data
        if self.li is not None and self.li["part"]:
            self.li[self.li["part"]] += data
        if self.in_h1:
            self.h1 += data
        if self.link_title:
            self.classes[self.link_title] += data
        if self.item is not None:
            self.item += data


def _grid(table):
    """A data table -> {"cols": [...headers], "rows": {label: [numbers]}}."""
    rows = table["rows"]
    if not rows:
        return None
    head = [c for c in rows[0]][1:]
    out = {}
    for r in rows[1:]:
        if len(r) < 2:
            continue
        lab = label(r[0])
        if lab and lab not in out:
            out[lab] = [num(c) for c in r[1:len(head) + 1]]
    return {"cols": head, "rows": out}


def _ranges(tables):
    """The small 'Compounded Sales Growth' tables -> {title: {"10 Years": 11.0, "5 Years": ..., "TTM": ...}}."""
    out = {}
    for t in tables:
        if not t["rows"] or len(t["rows"][0]) != 1 or len(t["rows"]) < 2:
            continue
        title = label(t["rows"][0][0])
        vals = {}
        for r in t["rows"][1:]:
            if len(r) >= 2:
                vals[label(r[0]).rstrip(":").strip()] = num(r[1])
        if vals:
            out[title] = vals
    return out


TOP_KEYS = {"Market Cap": "market_cap", "Current Price": "price", "Stock P/E": "pe", "Book Value": "book_value",
            "Dividend Yield": "div_yield", "ROCE": "roce", "ROE": "roe", "Face Value": "face_value",
            "Pledged percentage": "pledge", "Promoter holding": "promoter", "Debt to equity": "debt_equity"}


def parse(html):
    """A Screener company page -> plain data (see the module notes). Raises ValueError if it isn't one."""
    p = _Page()
    p.feed(html)
    p.close()
    top = {}
    for name, value in p.top:
        if name == "High / Low":
            nums = [num(x) for x in value.split("/")]
            if len(nums) == 2:
                top["high"], top["low"] = nums
        elif name in TOP_KEYS:
            top[TOP_KEYS[name]] = num(value)
    cls = {k: re.sub(r"\s+", " ", v).strip() or None for k, v in p.classes.items()}
    data = {"name": _dedupe(re.sub(r"\s+", " ", p.h1).strip()), "top": top,
            "classes": cls,
            "sector": cls.get("Sector") or cls.get("Broad Sector"),
            "industry": cls.get("Industry") or cls.get("Broad Industry"),
            "pros": p.pros[:8], "cons": p.cons[:8], "ranges": {}}
    for sec in SECTIONS:
        tables = p.tables.get(sec) or []
        grids = [t for t in tables if t["rows"] and len(t["rows"][0]) > 2]
        data[sec] = _grid(grids[0]) if grids else None
        data["ranges"].update(_ranges(tables))
    if not top and not data["profit-loss"]:
        raise ValueError("This doesn't look like a Screener company page.")
    return data


# ── Metrics ──────────────────────────────────────────────────────────────────────────────────
def _row(data, section, *names):
    """Values of the first row whose label matches one of names (annual columns only: TTM dropped)."""
    g = data.get(section)
    if not g:
        return []
    for n in names:
        for lab, vals in g["rows"].items():
            if lab.lower() == n.lower() or lab.lower().startswith(n.lower() + " "):
                cols = g["cols"]
                return [v for c, v in zip(cols, vals) if "TTM" not in c.upper()]
    return []


def _ttm(data, *names):
    g = data.get("profit-loss")
    if not g or not g["cols"] or "TTM" not in g["cols"][-1].upper():
        return None
    for n in names:
        for lab, vals in g["rows"].items():
            if lab.lower() == n.lower() and len(vals) == len(g["cols"]):
                return vals[-1]
    return None


def _last(vals, back=0):
    vals = [v for v in vals]
    i = len(vals) - 1 - back
    return vals[i] if 0 <= i < len(vals) else None


def _avg(vals):
    vals = [v for v in vals if v is not None]
    return sum(vals) / len(vals) if vals else None


def cagr(first, last, years):
    if first is None or last is None or years <= 0 or first <= 0 or last <= 0:
        return None
    return ((last / first) ** (1 / years) - 1) * 100


def years_up(vals, n=10):
    """How many of the last n year-on-year changes were increases (and out of how many)."""
    vals = [v for v in vals if v is not None][-(n + 1):]
    pairs = list(zip(vals, vals[1:]))
    return sum(1 for a, b in pairs if b > a), len(pairs)


def piotroski(d):
    """Piotroski F-score (0-9) from annual data. Screener's page has no gross margin or current ratio, so:
    operating margin stands in for gross margin and other assets / other liabilities for the current ratio.
    Returns (score, out of, [(test, passed)])."""
    np_, assets = _row(d, "profit-loss", "Net Profit"), _row(d, "balance-sheet", "Total Assets")
    cfo = _row(d, "cash-flow", "Cash from Operating Activity")
    debt = _row(d, "balance-sheet", "Borrowings", "Borrowing")
    oa, ol = _row(d, "balance-sheet", "Other Assets"), _row(d, "balance-sheet", "Other Liabilities")
    eq = _row(d, "balance-sheet", "Equity Capital")
    opm = _row(d, "profit-loss", "OPM %", "OPM")
    sales = _row(d, "profit-loss", "Sales", "Revenue")
    tests = []

    def add(name, a, b, ok):
        if a is not None and b is not None:
            tests.append((name, bool(ok(a, b))))

    def ratio(x, y, back):
        a, b = _last(x, back), _last(y, back)
        return a / b if a is not None and b else None
    add("Profitable", _last(np_), 0, lambda a, b: a > b)
    add("Cash from operations positive", _last(cfo), 0, lambda a, b: a > b)
    add("Return on assets rising", ratio(np_, assets, 0), ratio(np_, assets, 1), lambda a, b: a > b)
    add("Cash from operations above profit", _last(cfo), _last(np_), lambda a, b: a > b)
    add("Debt / assets falling", ratio(debt, assets, 0), ratio(debt, assets, 1), lambda a, b: a <= b)
    add("Current ratio rising (approx.)", ratio(oa, ol, 0), ratio(oa, ol, 1), lambda a, b: a >= b)
    add("No new shares issued", _last(eq), _last(eq, 1), lambda a, b: a <= b * 1.001)
    add("Margin rising", _last(opm), _last(opm, 1), lambda a, b: a >= b)
    add("Asset turnover rising", ratio(sales, assets, 0), ratio(sales, assets, 1), lambda a, b: a >= b)
    return sum(1 for _, ok in tests if ok), len(tests), tests


def metrics(d):
    """Plain data from parse() (or the demo) -> the numbers the scoring uses. Missing -> None."""
    top, rng = d.get("top") or {}, d.get("ranges") or {}
    sales = _row(d, "profit-loss", "Sales", "Revenue")
    np_ = _row(d, "profit-loss", "Net Profit")
    pbt = _row(d, "profit-loss", "Profit before tax")
    interest = _row(d, "profit-loss", "Interest")
    opm = _row(d, "profit-loss", "OPM %", "OPM")
    eps = _row(d, "profit-loss", "EPS in Rs", "EPS")
    payout = _row(d, "profit-loss", "Dividend Payout %", "Dividend Payout")
    eq = _row(d, "balance-sheet", "Equity Capital")
    res = _row(d, "balance-sheet", "Reserves")
    debt = _row(d, "balance-sheet", "Borrowings", "Borrowing")
    assets = _row(d, "balance-sheet", "Total Assets")
    cfo = _row(d, "cash-flow", "Cash from Operating Activity")
    cfi = _row(d, "cash-flow", "Cash from Investing Activity")
    roce_s = _row(d, "ratios", "ROCE %", "ROCE")
    debtor = _row(d, "ratios", "Debtor Days")
    ccc = _row(d, "ratios", "Cash Conversion Cycle")
    financial = bool(_row(d, "profit-loss", "Financing Profit") or _row(d, "balance-sheet", "Deposits"))

    m = {"financial": financial, "years": len([v for v in np_ if v is not None])}
    m.update({k: top.get(k) for k in ("market_cap", "price", "pe", "book_value", "div_yield", "roce", "roe",
                                      "high", "low", "pledge")})
    m["pb"] = round(m["price"] / m["book_value"], 2) if m["price"] and m["book_value"] and m["book_value"] > 0 else None
    m["earnings_yield"] = round(100 / m["pe"], 2) if m["pe"] and m["pe"] > 0 else None

    def r(title, key):
        return (rng.get(title) or {}).get(key)
    for yrs in (10, 5, 3):
        m[f"sales_cagr_{yrs}"] = r("Compounded Sales Growth", f"{yrs} Years")
        m[f"profit_cagr_{yrs}"] = r("Compounded Profit Growth", f"{yrs} Years")
        m[f"price_cagr_{yrs}"] = r("Stock Price CAGR", f"{yrs} Years")
        m[f"roe_{yrs}"] = r("Return on Equity", f"{yrs} Years")
        if m[f"sales_cagr_{yrs}"] is None and len(sales) > yrs:
            m[f"sales_cagr_{yrs}"] = cagr(sales[-1 - yrs], sales[-1], yrs)
        if m[f"profit_cagr_{yrs}"] is None and len(np_) > yrs:
            m[f"profit_cagr_{yrs}"] = cagr(np_[-1 - yrs], np_[-1], yrs)
    m["sales_ttm_growth"] = r("Compounded Sales Growth", "TTM")
    m["profit_ttm_growth"] = r("Compounded Profit Growth", "TTM")
    m["roe_last"] = r("Return on Equity", "Last Year")

    networth = [a + b for a, b in zip(eq, res) if a is not None and b is not None]
    if m["roe"] is None and networth and _last(np_) is not None and networth[-1] > 0:
        m["roe"] = round(_last(np_) / networth[-1] * 100, 1)
    if m["roce"] is None and roce_s:
        m["roce"] = _last(roce_s)
    nw, dbt = _last(networth), _last(debt)
    m["debt_equity"] = round(dbt / nw, 2) if dbt is not None and nw and nw > 0 else top.get("debt_equity")
    m["debt_3y_ago"] = _last(debt, 3)
    m["debt_now"] = dbt
    i_last, pbt_last = _last(interest), _last(pbt)
    if i_last is not None and pbt_last is not None:
        m["interest_cover"] = round((pbt_last + i_last) / i_last, 1) if i_last > 0.01 else 999.0
    else:
        m["interest_cover"] = None
    c5, p5 = [v for v in cfo[-5:] if v is not None], [v for v in np_[-5:] if v is not None]
    m["cfo_to_profit"] = round(sum(c5) / sum(p5), 2) if len(c5) >= 3 and len(p5) >= 3 and sum(p5) > 0 else None
    fcf = [a + b for a, b in zip(cfo[-5:], cfi[-5:]) if a is not None and b is not None]
    m["cash_after_investing_5y"] = round(sum(fcf), 1) if len(fcf) >= 3 else None
    m["loss_years"] = sum(1 for v in np_[-10:] if v is not None and v < 0)
    m["last_year_loss"] = (_last(np_) or 0) < 0 if np_ else None
    m["profit_up_years"], m["profit_years_seen"] = years_up(np_)
    m["sales_up_years"], m["sales_years_seen"] = years_up(sales)
    o3, o_prev = _avg(opm[-3:]), _avg(opm[-6:-3])
    m["opm"] = _last(opm)
    m["opm_change"] = round(o3 - o_prev, 1) if o3 is not None and o_prev is not None else None
    m["roa"] = round(_last(np_) / _last(assets) * 100, 2) if np_ and assets and _last(assets) else None
    m["debtor_days"], m["debtor_days_3y_ago"] = _last(debtor), _last(debtor, 3)
    m["cash_cycle"] = _last(ccc)
    m["payout"] = _last(payout)
    m["dividend_years"] = sum(1 for v in payout[-5:] if v and v > 0)
    m["eps"] = _last(eps)

    # Coffee Can test (Saurabh Mukherjea): sales up >= 10% and ROCE >= 15% in every one of the last 10 years.
    ret_series = roce_s if not financial else [a / b * 100 for a, b in zip(np_, networth) if a is not None and b]
    growth = [(b / a - 1) * 100 for a, b in zip(sales, sales[1:]) if a and b is not None and a > 0]
    span = min(10, len(growth), len([v for v in ret_series if v is not None]))
    m["coffee_can_years"] = span
    m["coffee_can"] = span >= 7 and all(g >= 10 for g in growth[-span:]) and \
        all(v is not None and v >= 15 for v in ret_series[-span:]) if span else None
    m["sales_growth_min_10y"] = round(min(growth[-10:]), 1) if growth else None
    m["roce_min_10y"] = round(min(v for v in ret_series[-10:] if v is not None), 1) if any(v is not None for v in ret_series[-10:]) else None

    sh = d.get("shareholding") or {}
    rows = sh.get("rows") or {}

    def holding(*names):
        for n in names:
            for lab, vals in rows.items():
                if lab.lower().startswith(n.lower()):
                    return [v for v in vals if v is not None]
        return []
    prom = holding("Promoters", "Promoter")
    inst = [a + b for a, b in zip(holding("FIIs", "FII"), holding("DIIs", "DII"))]
    m["promoter"] = prom[-1] if prom else top.get("promoter")
    m["promoter_change_3y"] = round(prom[-1] - prom[-min(12, len(prom))], 2) if len(prom) >= 4 else None
    m["institutions"] = round(inst[-1], 2) if inst else None
    m["institutions_change_1y"] = round(inst[-1] - inst[-min(5, len(inst))], 2) if len(inst) >= 3 else None
    holders = holding("No. of Shareholders")
    m["shareholders"] = holders[-1] if holders else None

    q = d.get("quarters") or {}
    qn = []
    for lab, vals in (q.get("rows") or {}).items():
        if lab.lower() == "net profit":
            qn = vals
    m["quarter_profit_yoy"] = round((qn[-1] / qn[-5] - 1) * 100, 1) \
        if len(qn) >= 5 and qn[-1] is not None and qn[-5] and qn[-5] > 0 else None

    g5 = m["profit_cagr_5"] if m["profit_cagr_5"] is not None else m["profit_cagr_3"]
    m["peg"] = round(m["pe"] / g5, 2) if m["pe"] and m["pe"] > 0 and g5 and g5 > 0 else None
    f, n, tests = piotroski(d)
    m["fscore"], m["fscore_of"], m["fscore_tests"] = f, n, tests
    return m


def history(d):
    """Series for the charts: years, sales, profit, ROCE, promoter holding by quarter."""
    pl = d.get("profit-loss") or {}
    cols = [c for c in (pl.get("cols") or []) if "TTM" not in c.upper()]
    sh = d.get("shareholding") or {}
    prom = []
    for lab, vals in (sh.get("rows") or {}).items():
        if lab.lower().startswith("promoter"):
            prom = vals
            break
    return {"years": cols[-12:], "sales": _row(d, "profit-loss", "Sales", "Revenue")[-12:],
            "profit": _row(d, "profit-loss", "Net Profit")[-12:], "roce": _row(d, "ratios", "ROCE %", "ROCE")[-12:],
            "quarters": (sh.get("cols") or [])[-12:], "promoter": prom[-12:]}
