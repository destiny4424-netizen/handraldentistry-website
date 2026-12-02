"""A fixed list of sectors, and which one a company belongs to.

Screener files each company under NSE's industry classification (broad sector > sector > broad industry >
industry, e.g. Commodities > Metals & Mining > Ferrous Metals > Iron & Steel). Those names are long and uneven,
so the picker sorts every company into one of the familiar sectors below (the ones NSE's sector indices use),
matching words in its industry first, then in the broader levels, then in the company's own name.
"""
import re

# (sector, words that put a company in it). Checked in this order, so narrower sectors come first
# (Banks before Financial services, Pharma before Chemicals, Oil & gas before Power, ...).
RULES = [
    ("Banks", ["bank"]),
    ("Financial services", ["finance", "financial", "nbfc", "insurance", "asset management", "capital market", "broking",
                            "stockbroking", "exchange", "depositor", "lending", "credit", "investment compan", "holding compan",
                            "fintech", "wealth", "mutual fund", "housing fin"]),
    ("IT", ["information technology", "software", "it enabled", "it - ", "it services", "computer", "internet software", "infotech", "infosystems",
            "digital", "data processing", "technology services", "tech"]),
    ("Healthcare & Pharma", ["pharma", "healthcare", "health care", "hospital", "drug", "diagnostic", "medical", "biotech",
                             "life science", "formulation", "api ", "clinic"]),
    ("Telecom", ["telecom", "telecommunication", "cellular", "tower"]),
    ("Energy (oil, gas, coal)", ["oil", "gas", "petroleum", "refiner", "refinery", "coal", "consumable fuel", "lpg", "lubricant", "gas transmission", "gas distribution", "city gas", "lng",
                                 "exploration"]),
    ("Power & utilities", ["power", "electric utilit", "utilities", "renewable", "solar", "wind energy", "energy",
                           "water supply", "transmission", "electricity"]),
    ("Metals & Mining", ["metal", "steel", "iron", "alumin", "copper", "zinc", "mining", "minerals", "ferro", "alloy",
                         "precious", "ores", "pig iron", "sponge"]),
    ("Auto & auto parts", ["automobile", "auto ", "auto-", "auto parts", "auto components", "tyre", "tire", "vehicle",
                           "tractor", "two wheeler", "motor", "automotive", "ancillar"]),
    ("FMCG", ["fast moving", "fmcg", "food", "beverage", "personal care", "tobacco", "cigarette", "household products",
              "dairy", "tea", "coffee", "edible oil", "packaged", "sugar", "breweries", "distiller", "liquor", "spirits",
              "agricultural products", "rice", "biscuit"]),
    ("Chemicals & Fertilisers", ["chemical", "fertili", "agrochemical", "pesticide", "petrochemical", "dyes", "pigment",
                                 "carbon black", "explosive", "industrial gas", "specialty", "plastic", "polymer"]),
    ("Cement & building materials", ["cement", "construction material", "building material", "ceramic", "tiles", "sanitary",
                                     "glass", "plywood", "laminate", "pipes", "granite", "marble"]),
    ("Realty", ["realty", "real estate", "residential", "commercial projects", "property", "housing"]),
    ("Construction & infra", ["construction", "infrastructure", "engineering & construction", "epc", "civil", "roads",
                              "highway", "dredging"]),
    ("Capital goods & defence", ["capital goods", "industrial", "electrical equipment", "heavy electrical", "engineering",
                                 "machinery", "machine", "defence", "aerospace", "compressor", "pumps", "bearings", "cables",
                                 "transformer", "castings", "forgings", "equipment", "abrasives", "welding", "railway"]),
    ("Consumer durables", ["consumer durable", "paints", "electronics", "appliances", "jewellery", "jewelry", "gems",
                           "footwear", "furniture", "watches", "household appliance", "air condition", "electrical goods",
                           "luggage", "consumer electronic", "kitchen"]),
    ("Retail & consumer services", ["retail", "consumer services", "hotel", "restaurant", "e-commerce", "ecommerce",
                                    "leisure", "travel", "tourism", "education", "quick service", "department store",
                                    "diversified retail", "amusement", "wellness"]),
    ("Media & entertainment", ["media", "entertainment", "broadcast", "film", "television", "publishing", "printing",
                               "advertising", "news", "music", "gaming"]),
    ("Textiles & apparel", ["textile", "apparel", "garment", "yarn", "fabric", "cotton", "spinning", "weaving", "denim",
                            "silk", "fibre", "fiber"]),
    ("Logistics & transport", ["logistic", "shipping", "airline", "aviation", "transport", "port", "courier", "warehous",
                               "freight", "cargo", "shipyard", "marine"]),
    ("Paper, packaging & others", ["paper", "packaging", "forest", "wood", "trading", "commercial services",
                                   "services", "agri", "seeds", "plantation", "leather", "stationery"]),
]
SECTORS = [s for s, _ in RULES] + ["Other"]


def _match(text):
    """The sector whose matching phrase is longest (so "edible oil" beats "oil"); ties go to the earlier rule."""
    t = " " + re.sub(r"[^a-z0-9&]+", " ", (text or "").lower()) + " "
    if not t.strip():
        return None
    best, size = None, 0
    for sector, words in RULES:
        for w in words:
            w2 = re.sub(r"[^a-z0-9&]+", " ", w.lower()).strip()
            if w2 and " " + w2 in t and len(w2) > size:
                best, size = sector, len(w2)
    return best


def classify(industry=None, broad_industry=None, sector=None, broad_sector=None, name=None):
    """The picker's sector for a company: from the narrowest classification that matches, then its name."""
    for text in (industry, broad_industry, sector, broad_sector, name):
        hit = _match(text)
        if hit:
            return hit
    return "Other"
