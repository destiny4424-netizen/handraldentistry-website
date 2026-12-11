"""Ortho Assess by email.

The doctor sends or forwards a scan-centre report PDF (lateral ceph / OPG) to their own Gmail
address. Every few minutes this watcher reads the account's *Sent* folder (so only mail the
doctor really sent can start an assessment, and only mail addressed to the doctor's own
address), and for each report PDF:

  1. drops it in the doctor's Ortho Assess inbox (filed into the case on the next sync),
  2. takes out the ceph and OPG (poppler: pdfimages / pdftoppm / pdftotext),
  3. asks Claude to place the cephalometric landmarks and stage the cervical vertebrae,
  4. computes the measurements here (same definitions and norms as Ortho Assess),
  5. asks Claude for the OPG findings, diagnosis and treatment plan,
  6. writes a report PDF (reportlab, Pillow) and emails it back as a reply.

Needs poppler-utils, python3-pil and python3-reportlab on the droplet (update.sh installs them),
a Gmail app password, and the Claude key saved in the clinic app's Settings.
"""
import base64
import email
import email.policy
import html
import imaplib
import io
import json
import math
import os
import re
import shutil
import smtplib
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
from email.message import EmailMessage
from email.utils import getaddresses, make_msgid, parseaddr

ANTHROPIC_URL = os.environ.get("CLINIC_ANTHROPIC_URL", "https://api.anthropic.com/v1/messages")
MODEL = os.environ.get("CLINIC_ORTHO_MODEL", "claude-opus-5-5")
IMAP_HOST = os.environ.get("CLINIC_IMAP_HOST", "imap.gmail.com")
SMTP_HOST = os.environ.get("CLINIC_SMTP_HOST", "smtp.gmail.com")
POLL = int(os.environ.get("CLINIC_MAIL_POLL", "180"))
MAX_TRIES = 3
REPLY_HEADER = "X-Ortho-Assess"

# ── geometry and measurements (ported from Ortho Assess) ────────────────────
LMS = [
    ("S", "Sella", "Centre of the sella turcica"), ("N", "Nasion", "Most anterior point of the fronto-nasal suture"),
    ("Or", "Orbitale", "Lowest point on the inferior orbital margin"), ("Po", "Porion", "Top of the external auditory meatus"),
    ("Co", "Condylion", "Most postero-superior point on the condyle"),
    ("Ar", "Articulare", "Where the back of the ramus crosses the base of the skull"),
    ("ANS", "ANS", "Tip of the anterior nasal spine"), ("PNS", "PNS", "Tip of the posterior nasal spine"),
    ("A", "Point A", "Deepest point on the anterior maxilla"), ("B", "Point B", "Deepest point on the anterior mandible"),
    ("Pog", "Pogonion", "Most anterior point of the bony chin"), ("Gn", "Gnathion", "Midway between pogonion and menton"),
    ("Me", "Menton", "Lowest point of the symphysis"), ("Go", "Gonion", "Most outward point on the angle of the mandible"),
    ("U1T", "U1 tip", "Incisal edge of the most prominent upper incisor"), ("U1A", "U1 apex", "Root apex of the upper incisor"),
    ("L1T", "L1 tip", "Incisal edge of the most prominent lower incisor"), ("L1A", "L1 apex", "Root apex of the lower incisor"),
    ("Mo", "Molar contact", "Where the first molars meet (posterior occlusal plane point)"),
    ("Prn", "Pronasale", "Tip of the nose"), ("Cm", "Columella", "Lowest point on the columella of the nose"),
    ("Sn", "Subnasale", "Where the columella meets the upper lip"), ("Ls", "Upper lip", "Most anterior point of the upper lip"),
    ("Li", "Lower lip", "Most anterior point of the lower lip"), ("PogS", "Soft pogonion", "Most anterior point of the soft-tissue chin"),
]
LINES = [("S", "N"), ("N", "A"), ("N", "B"), ("Po", "Or"), ("Go", "Me"), ("ANS", "PNS"), ("U1A", "U1T"), ("L1A", "L1T"),
         ("Prn", "PogS"), ("N", "Pog"), ("S", "Gn")]


def _sub(a, b): return (a[0] - b[0], a[1] - b[1])
def _dot(a, b): return a[0] * b[0] + a[1] * b[1]
def _len(a): return math.hypot(a[0], a[1])
def _cr(a, b): return a[0] * b[1] - a[1] * b[0]
def _mid(a, b): return ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)


def _nrm(a):
    n = _len(a) or 1
    return (a[0] / n, a[1] / n)


def _ang(u, v):
    d = (_len(u) * _len(v)) or 1
    return math.degrees(math.acos(max(-1.0, min(1.0, _dot(u, v) / d))))


def _lineang(u, v):
    a = _ang(u, v)
    return min(a, 180 - a)


def _sign(x): return 1 if x > 0 else -1 if x < 0 else 0


def measure(p, mmpp, sex=""):
    """Measurements from landmark pixels p {key: (x, y)}; mm need mmpp (mm per pixel)."""
    out = []
    f = (_sign(p["N"][0] - p["S"][0]) or 1) if "S" in p and "N" in p else 1
    ant = (f, 0)

    def sgn_ang(ref, v): return _ang(ref, v) * (_sign(_cr(ref, v)) or 1) * (_sign(_cr(ref, ant)) or 1)

    def perp(P, A, B):
        d = _sub(B, A)
        n = _nrm((-d[1], d[0]))
        if _dot(n, ant) < 0:
            n = (-n[0], -n[1])
        return _dot(_sub(P, A), n)

    def at(a, v, b): return _ang(_sub(p[a], p[v]), _sub(p[b], p[v]))

    def opd():
        d = _nrm(_sub(_mid(p["U1T"], p["L1T"]), p["Mo"]))
        return d if _dot(d, ant) >= 0 else (-d[0], -d[1])

    M = sex == "M"

    def add(g, key, name, ks, fn, unit, norm, sd, lo, hi):
        v = None
        if all(k in p for k in ks):
            try:
                v = fn()
                if unit == "mm":
                    v = v * mmpp
            except (ZeroDivisionError, ValueError, KeyError):
                v = None
        out.append(dict(g=g, key=key, name=name, unit=unit, norm=norm, sd=sd, lo=lo, hi=hi, v=v))

    add("Skeletal – sagittal", "SNA", "SNA", ["S", "N", "A"], lambda: at("S", "N", "A"), "°", 82, 3, "Retrusive maxilla", "Protrusive maxilla")
    add("Skeletal – sagittal", "SNB", "SNB", ["S", "N", "B"], lambda: at("S", "N", "B"), "°", 80, 3, "Retrusive mandible", "Protrusive mandible")
    add("Skeletal – sagittal", "ANB", "ANB", ["S", "N", "A", "B"], lambda: at("S", "N", "A") - at("S", "N", "B"), "°", 2, 2, "Class III tendency", "Class II tendency")
    add("Skeletal – sagittal", "Wits", "Wits appraisal", ["A", "B", "U1T", "L1T", "Mo"], lambda: _dot(_sub(p["A"], p["B"]), opd()), "mm", -1 if M else 0, 2, "Class III tendency", "Class II tendency")
    add("Skeletal – sagittal", "NAPog", "Angle of convexity (N-A-Pog)", ["N", "A", "Pog"], lambda: (180 - at("N", "A", "Pog")) * (1 if perp(p["A"], p["N"], p["Pog"]) >= 0 else -1), "°", 0, 5, "Concave (Class III) profile", "Convex (Class II) profile")
    add("Skeletal – sagittal", "FacAng", "Facial angle (FH–NPog)", ["Po", "Or", "N", "Pog"], lambda: _ang(_sub(p["Po"], p["Or"]), _sub(p["Pog"], p["N"])), "°", 87, 3, "Retrognathic chin", "Prognathic chin")
    add("Skeletal – sagittal", "CoA", "Co–A (midface length)", ["Co", "A"], lambda: _len(_sub(p["A"], p["Co"])), "mm", 99 if M else 91, 4, "Short midface", "Long midface")
    add("Skeletal – sagittal", "CoGn", "Co–Gn (mandibular length)", ["Co", "Gn"], lambda: _len(_sub(p["Gn"], p["Co"])), "mm", 134 if M else 120, 5, "Short mandible", "Long mandible")
    add("Skeletal – vertical", "FMA", "FMA (FH–MP)", ["Po", "Or", "Go", "Me"], lambda: _lineang(_sub(p["Or"], p["Po"]), _sub(p["Me"], p["Go"])), "°", 25, 5, "Low angle (hypodivergent)", "High angle (hyperdivergent)")
    add("Skeletal – vertical", "SNMP", "SN–GoGn", ["S", "N", "Go", "Gn"], lambda: _lineang(_sub(p["N"], p["S"]), _sub(p["Gn"], p["Go"])), "°", 32, 5, "Low angle", "High angle")
    add("Skeletal – vertical", "PPMP", "PP–MP", ["ANS", "PNS", "Go", "Me"], lambda: _lineang(_sub(p["ANS"], p["PNS"]), _sub(p["Me"], p["Go"])), "°", 25, 5, "Low angle", "High angle")
    add("Skeletal – vertical", "Yax", "Y-axis (FH–SGn)", ["Po", "Or", "S", "Gn"], lambda: _ang(_sub(p["Or"], p["Po"]), _sub(p["Gn"], p["S"])), "°", 59, 4, "Horizontal growth", "Vertical growth")
    add("Skeletal – vertical", "Jar", "Jarabak ratio (S-Go / N-Me)", ["S", "Go", "N", "Me"], lambda: _len(_sub(p["Go"], p["S"])) / _len(_sub(p["Me"], p["N"])) * 100, "%", 63.5, 2.5, "Vertical (clockwise) pattern", "Horizontal (counter-clockwise) pattern")
    add("Skeletal – vertical", "LAFH", "Lower face height (ANS-Me / N-Me)", ["ANS", "Me", "N"], lambda: _len(_sub(p["Me"], p["ANS"])) / _len(_sub(p["Me"], p["N"])) * 100, "%", 55, 2, "Reduced lower face", "Increased lower face")
    add("Skeletal – vertical", "Gon", "Gonial angle (Ar–Go–Me)", ["Ar", "Go", "Me"], lambda: at("Ar", "Go", "Me"), "°", 130, 7, "Horizontal growth", "Vertical growth")
    add("Dental", "U1SN", "U1 – SN", ["U1T", "U1A", "S", "N"], lambda: _ang(_sub(p["U1T"], p["U1A"]), _sub(p["S"], p["N"])), "°", 103, 6, "Retroclined upper incisors", "Proclined upper incisors")
    add("Dental", "U1NAa", "U1 – NA (angle)", ["U1T", "U1A", "N", "A"], lambda: sgn_ang(_sub(p["A"], p["N"]), _sub(p["U1T"], p["U1A"])), "°", 22, 5, "Retroclined", "Proclined")
    add("Dental", "U1NAm", "U1 – NA (mm)", ["U1T", "N", "A"], lambda: perp(p["U1T"], p["N"], p["A"]), "mm", 4, 2, "Retrusive", "Protrusive")
    add("Dental", "L1NBa", "L1 – NB (angle)", ["L1T", "L1A", "N", "B"], lambda: sgn_ang(_sub(p["N"], p["B"]), _sub(p["L1T"], p["L1A"])), "°", 25, 5, "Retroclined", "Proclined")
    add("Dental", "L1NBm", "L1 – NB (mm)", ["L1T", "N", "B"], lambda: perp(p["L1T"], p["N"], p["B"]), "mm", 4, 2, "Retrusive", "Protrusive")
    add("Dental", "IMPA", "IMPA (L1–MP)", ["L1T", "L1A", "Go", "Me"], lambda: _ang(_sub(p["L1T"], p["L1A"]), _sub(p["Go"], p["Me"])), "°", 90, 5, "Retroclined lower incisors", "Proclined lower incisors")
    add("Dental", "II", "Inter-incisal angle", ["U1T", "U1A", "L1T", "L1A"], lambda: _ang(_sub(p["U1A"], p["U1T"]), _sub(p["L1A"], p["L1T"])), "°", 131, 6, "Bimaxillary proclination", "Retroclined incisors (deep-bite tendency)")
    add("Soft tissue", "ULE", "Upper lip to E-line", ["Ls", "Prn", "PogS"], lambda: perp(p["Ls"], p["Prn"], p["PogS"]), "mm", -4, 2, "Retrusive upper lip", "Protrusive upper lip")
    add("Soft tissue", "LLE", "Lower lip to E-line", ["Li", "Prn", "PogS"], lambda: perp(p["Li"], p["Prn"], p["PogS"]), "mm", -2, 2, "Retrusive lower lip", "Protrusive lower lip")
    add("Soft tissue", "NLA", "Nasolabial angle", ["Cm", "Sn", "Ls"], lambda: at("Cm", "Sn", "Ls"), "°", 102, 8, "Acute (protrusive)", "Obtuse (retrusive)")
    for m in out:
        v = m["v"]
        m["flag"] = "" if v is None else (m["lo"] if v < m["norm"] - m["sd"] else m["hi"] if v > m["norm"] + m["sd"] else "Within normal")
    return out


# ── report PDF: patient details from text / file name ───────────────────────
_HON = re.compile(r"^(mr|mrs|ms|miss|master|mast|baby|bby|kum|kumari|dr|smt|sri|shri)\.?\s+", re.I)


def _title(s):
    s = re.sub(r"\s+", " ", s).strip()
    s = _HON.sub("", s)
    return " ".join(w[:1].upper() + w[1:].lower() for w in s.split())


def report_info(text, fname):
    """Name, age, sex, report date and date of birth from the report text and file name."""
    T = " " + re.sub(r"\s+", " ", text or "") + " "
    stop = r"(?=\s*(?:age|sex|gender|date|dt|ref|referred|id|uhid|reg|mobile|mob|ph|phone|dob|study|exam|\d|[,|/:;(]|$))"
    name = ""
    m = re.search(r"(?:patient'?s?\s*name|pt\.?\s*name|name\s*of\s*(?:the\s*)?patient|p\.?\s*name|\bname)\s*[:\-–.]*\s*"
                  r"((?:(?:mr|mrs|ms|miss|master|baby|kum|dr|smt)\.?\s+)?[A-Za-z][A-Za-z.' ]{1,40}?)" + stop, T, re.I)
    if m:
        name = m.group(1)
    base = re.sub(r"\.[a-z0-9]+$", "", fname or "", flags=re.I)
    if not name and base:
        b = re.sub(r"^\d{5,}-", "", base)
        b = re.sub(r"(lat(eral)?\.?\s*ceph(alo\w*)?|cephalo\w*|\bopg\b|orthopan\w*|panoram\w*|\bdpt\b|x-?ray|xray|report|nagai|"
                   r"scans?|whatsapp|document|\d+|[_\-.()])", " ", b, flags=re.I)
        b = re.sub(r"\b(img|pdf|doc|photo|vid|wa|scan|file|image|ptt|aud)\b", " ", b, flags=re.I)
        b = re.sub(r"\s+", " ", b).strip()
        if re.search(r"[a-z]{3,}", b, re.I) and len(b.split()) <= 5:
            name = b
    am = re.search(r"\bage\s*[:\-–/]?\s*(\d{1,2})\b", T, re.I) or re.search(r"\b(\d{1,2})\s*(?:y|yr|yrs|years?)\b", T, re.I)
    age = am.group(1) if am else ""
    sm = re.search(r"\b(?:sex|gender)\s*[:\-–/]?\s*(male|female|m|f)\b", T, re.I) or re.search(r"\b\d{1,2}\s*(?:y|yrs|years?)?\s*/\s*(m|f|male|female)\b", T, re.I)
    sex = ("F" if sm.group(1)[0].lower() == "f" else "M") if sm else ""
    date = ""
    dm = re.search(r"\b(?:date|dt|study\s*date|exam\s*date|report\s*date)\s*[:\-–]?\s*(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{2,4})", T, re.I)
    if dm:
        d, mo, y = dm.groups()
        if len(y) == 2:
            y = "20" + y
        if int(mo) > 12 >= int(d):
            d, mo = mo, d
        if 1 <= int(d) <= 31 and 1 <= int(mo) <= 12:
            date = "%s-%02d-%02d" % (y, int(mo), int(d))
    dob = ""
    bm = re.search(r"(19\d\d|20\d\d)-(\d\d)-(\d\d)", fname or "")
    if bm and int(bm.group(1)) < time.gmtime().tm_year - 2 and 1 <= int(bm.group(2)) <= 12:
        dob = bm.group(0)
        if not age:
            y, mo, d = map(int, bm.groups())
            now = time.gmtime()
            a = now.tm_year - y - ((now.tm_mon, now.tm_mday) < (mo, d))
            if 3 <= a <= 90:
                age = str(a)
    if age and not 3 <= int(age) <= 90:
        age = ""
    words = T + " " + base.replace("_", " ")
    return dict(name=_title(name) if name else "", age=age, sex=sex, date=date, dob=dob,
                kw_ceph=bool(re.search(r"lat(eral)?\.?\s*ceph|cephalo|lateral\s*(skull|view)", words, re.I)),
                kw_opg=bool(re.search(r"\bopg\b|orthopan|panoram|\bdpt\b", words, re.I)))


# ── taking the X-rays out of the PDF ────────────────────────────────────────
def deps_missing():
    miss = [t for t in ("pdfimages", "pdftotext", "pdftoppm") if not shutil.which(t)]
    try:
        import PIL  # noqa: F401
    except ImportError:
        miss.append("python3-pil")
    try:
        import reportlab  # noqa: F401
    except ImportError:
        miss.append("python3-reportlab")
    return miss


def _look(im):
    from PIL import ImageStat
    s = im.convert("RGB").resize((48, 48))
    px = list(s.getdata())
    col = sum(abs(r - g) + abs(g - b) for r, g, b in px) / len(px)
    dark = sum(1 for r, g, b in px if r + g + b < 150) / len(px)
    return col < 12, dark


def _trim(im):
    """A scanned page: crop to the X-ray (the block of rows, then columns, that are not white paper)."""
    g = im.convert("L")
    k = min(1.0, 300 / max(g.size))
    w, h = max(1, round(g.width * k)), max(1, round(g.height * k))
    s = g.resize((w, h))
    px = s.load()
    rows = [sum(1 for x in range(w) if px[x, y] < 200) for y in range(h)]

    def run(a, m):
        best, st = (0, -1), -1
        for i in range(len(a) + 1):
            on = i < len(a) and a[i] / m > 0.5
            if on and st < 0:
                st = i
            if not on and st >= 0:
                if i - st > best[1] - best[0] + 1:
                    best = (st, i - 1)
                st = -1
        return best
    y0, y1 = run(rows, w)
    if y1 < 0:
        return im
    cols = [sum(1 for y in range(y0, y1 + 1) if px[x, y] < 200) for x in range(w)]
    x0, x1 = run(cols, y1 - y0 + 1)
    if x1 < 0:
        return im
    cw, ch = (x1 - x0 + 1) / k, (y1 - y0 + 1) / k
    if cw * ch > 0.9 * im.width * im.height or cw < 150 or ch < 150:
        return im
    return im.crop((round(x0 / k), round(y0 / k), round(x0 / k + cw), round(y0 / k + ch)))


def extract(pdf_bytes, fname):
    """-> dict(info, ceph (PIL image or None), opg, text)."""
    from PIL import Image
    with tempfile.TemporaryDirectory() as td:
        pdf = os.path.join(td, "in.pdf")
        open(pdf, "wb").write(pdf_bytes)
        text = subprocess.run(["pdftotext", "-layout", "-l", "30", pdf, "-"], capture_output=True, timeout=120).stdout.decode("utf-8", "ignore")
        subprocess.run(["pdfimages", "-all", "-l", "30", pdf, os.path.join(td, "img")], capture_output=True, timeout=300)
        files = sorted(f for f in os.listdir(td) if f.startswith("img"))
        cands = []
        for f in files:
            try:
                im = Image.open(os.path.join(td, f))
                im.load()
                if im.mode not in ("RGB", "L"):
                    im = im.convert("RGB")
                cands.append(im)
            except Exception:
                continue
        if not any(min(c.size) >= 300 for c in cands):
            subprocess.run(["pdftoppm", "-r", "150", "-l", "10", "-png", pdf, os.path.join(td, "page")], capture_output=True, timeout=300)
            for f in sorted(x for x in os.listdir(td) if x.startswith("page")):
                im = Image.open(os.path.join(td, f))
                im.load()
                cands.append(im.convert("RGB"))
    info = report_info(text, fname)
    ceph = opg = None
    for c0 in cands:
        c = _trim(c0)
        grey, dark = _look(c)
        if not grey or min(c.size) < 300 or dark < 0.15:
            continue
        ar = c.width / c.height
        kind = "opg" if ar > 1.6 else "ceph"
        if info["kw_ceph"] and not info["kw_opg"]:
            kind = "opg" if ar > 2.1 else "ceph"
        if info["kw_opg"] and not info["kw_ceph"]:
            kind = "ceph" if ar < 1.15 else "opg"
        area = c.width * c.height
        if kind == "ceph" and (ceph is None or area > ceph.width * ceph.height):
            ceph = c
        if kind == "opg" and (opg is None or area > opg.width * opg.height):
            opg = c
    return dict(info=info, ceph=ceph, opg=opg, text=text)


# ── Claude ──────────────────────────────────────────────────────────────────
def _fit_size(w, h, max_edge=2576, max_tokens=4784):
    """The size Claude Opus 5.5 looks at an image (high-resolution tier); send exactly this size."""
    def fits(a, b):
        return (math.ceil(a / 28) * 28 <= max_edge and math.ceil(b / 28) * 28 <= max_edge
                and math.ceil(a / 28) * math.ceil(b / 28) <= max_tokens)
    if fits(w, h):
        return w, h
    if h > w:
        b, a = _fit_size(h, w, max_edge, max_tokens)
        return a, b
    aspect = w / h
    lo, hi = 1, w
    while lo + 1 < hi:
        mid = (lo + hi) // 2
        if fits(mid, max(round(mid / aspect), 1)):
            lo = mid
        else:
            hi = mid
    return lo, max(round(lo / aspect), 1)


def _jpeg(im):
    w, h = _fit_size(im.width, im.height)
    s = im.convert("RGB").resize((w, h)) if (w, h) != im.size else im.convert("RGB")
    b = io.BytesIO()
    s.save(b, "JPEG", quality=88)
    return base64.b64encode(b.getvalue()).decode(), w, h


def claude(key, content, schema, max_tokens=16000):
    body = {"model": MODEL, "max_tokens": max_tokens, "fallbacks": "default",
            "output_config": {"effort": "high", "format": {"type": "json_schema", "schema": schema}},
            "messages": [{"role": "user", "content": content}]}
    req = urllib.request.Request(ANTHROPIC_URL, data=json.dumps(body).encode(), headers={
        "content-type": "application/json", "x-api-key": key, "anthropic-version": "2023-06-01",
        "anthropic-beta": "server-side-fallback-2026-07-01"})
    try:
        with urllib.request.urlopen(req, timeout=600) as r:
            res = json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read()).get("error", {}).get("message", "")
        except Exception:
            msg = ""
        raise RuntimeError("Claude AI error %s %s" % (e.code, msg))
    if res.get("stop_reason") == "refusal":
        raise RuntimeError("Claude AI declined this image")
    text = "".join(c.get("text", "") for c in res.get("content", []) if c.get("type") == "text")
    return json.loads(text)


XY = {"type": "object", "properties": {"x": {"type": "number"}, "y": {"type": "number"}}, "required": ["x", "y"], "additionalProperties": False}
CEPH_SCHEMA = {"type": "object", "properties": {
    "is_lateral_ceph": {"type": "boolean"},
    "landmarks": {"type": "array", "items": {"type": "object", "properties": {
        "key": {"type": "string", "enum": [k for k, _, _ in LMS]}, "x": {"type": "number"}, "y": {"type": "number"},
        "confidence": {"type": "string", "enum": ["high", "medium", "low"]}}, "required": ["key", "x", "y", "confidence"], "additionalProperties": False}},
    "ruler": {"type": "object", "properties": {"found": {"type": "boolean"}, "p1": XY, "p2": XY, "mm": {"type": "number"}},
              "required": ["found", "p1", "p2", "mm"], "additionalProperties": False},
    "cvm_stage": {"type": "string", "enum": ["CS1", "CS2", "CS3", "CS4", "CS5", "CS6", "not visible"]},
    "cvm_reason": {"type": "string"}, "note": {"type": "string"}},
    "required": ["is_lateral_ceph", "landmarks", "ruler", "cvm_stage", "cvm_reason", "note"], "additionalProperties": False}


def ceph_landmarks(key, im):
    data, w, h = _jpeg(im)
    prompt = ("This should be a lateral cephalometric radiograph, %d x %d pixels. Locate each landmark below and give its position "
              "in pixels of this image (x from the left edge, y from the top edge). Work carefully: first find the sella, nasion, orbit, "
              "ear rods / porion, maxilla, mandible, incisors, molars and soft-tissue profile, then place each point on the exact anatomical "
              "spot. Where two outlines are visible (gonion, porion, orbitale, articulare, molars) use the midpoint. Give every landmark; "
              "mark ones you cannot see clearly as low confidence.\n\n" % (w, h)
              + "\n".join("- %s: %s — %s" % l for l in LMS)
              + "\n\nruler: if a millimetre scale or ruler is printed on the image, give two of its marks that are a known distance apart "
                "(p1, p2, and that distance in mm); otherwise found=false with zeros.\n"
                "cvm_stage: the cervical vertebral maturation stage (Baccetti CS1–CS6) from the concavities of the lower borders of C2, C3, C4 "
                "and the shapes of the C3 and C4 bodies; explain briefly in cvm_reason.\n"
                "Set is_lateral_ceph to false if the image is not a lateral ceph. In note, mention anything that limits accuracy.")
    o = claude(key, [{"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": data}}, {"type": "text", "text": prompt}], CEPH_SCHEMA)
    if not o.get("is_lateral_ceph"):
        raise RuntimeError("the picture taken as the ceph does not look like a lateral ceph")
    sx, sy = im.width / w, im.height / h
    pts = {l["key"]: (min(max(l["x"], 0), w) * sx, min(max(l["y"], 0), h) * sy) for l in o["landmarks"]}
    conf = {l["key"]: l["confidence"] for l in o["landmarks"]}
    mmpp, est = None, True
    r = o.get("ruler") or {}
    if r.get("found") and r.get("mm", 0) > 0:
        d = math.hypot((r["p2"]["x"] - r["p1"]["x"]) * sx, (r["p2"]["y"] - r["p1"]["y"]) * sy)
        if d > 20:
            mmpp, est = r["mm"] / d, False
    if mmpp is None and "S" in pts and "N" in pts:
        mmpp = 70.0 / _len(_sub(pts["N"], pts["S"]))      # no scale on the film: S–N taken as 70 mm
    return dict(pts=pts, conf=conf, mmpp=mmpp or 0.1, est=est, cvm=o.get("cvm_stage", ""), cvm_reason=o.get("cvm_reason", ""), note=o.get("note", ""))


PLAN_SCHEMA = {"type": "object", "properties": {
    "opg_findings": {"type": "array", "items": {"type": "string"}},
    "skeletal": {"type": "string"}, "dental": {"type": "string"}, "soft_tissue": {"type": "string"}, "growth": {"type": "string"},
    "problem_list": {"type": "array", "items": {"type": "string"}},
    "diagnosis_summary": {"type": "string"},
    "treatment_options": {"type": "array", "items": {"type": "object", "properties": {"name": {"type": "string"}, "details": {"type": "string"}},
                                                    "required": ["name", "details"], "additionalProperties": False}},
    "recommended_plan": {"type": "string"}, "retention": {"type": "string"},
    "records_needed": {"type": "array", "items": {"type": "string"}}, "cautions": {"type": "array", "items": {"type": "string"}}},
    "required": ["opg_findings", "skeletal", "dental", "soft_tissue", "growth", "problem_list", "diagnosis_summary", "treatment_options",
                 "recommended_plan", "retention", "records_needed", "cautions"], "additionalProperties": False}


def plan(key, info, ceph, opg, meas, lm):
    rows = "\n".join("- %s: %s%s (norm %s ± %s) — %s" % (m["name"], "%.1f" % m["v"] if m["v"] is not None else "n/a",
                     "" if m["unit"] in ("°", "%") else " mm", m["norm"], m["sd"], m["flag"]) for m in meas)
    who = ", ".join(x for x in [info.get("name"), info.get("age") and info["age"] + " years", {"M": "male", "F": "female"}.get(info.get("sex"), "")] if x)
    text = ("You are an experienced orthodontist writing a first assessment for a colleague, from a lateral ceph%s.\n"
            "Patient: %s.\nCephalometric values measured from the landmarks (linear values %s):\n%s\n"
            "Cervical vertebral maturation: %s — %s\nLandmark notes: %s\n\n"
            "Write: OPG findings (missing, impacted, supernumerary or unerupted teeth, third molars, root resorption, bone or pathology; "
            "say if no OPG was given), skeletal, dental and soft-tissue diagnosis, growth status, a problem list, the diagnosis in one or two "
            "sentences, realistic treatment options (growth modification, camouflage with or without extractions and which teeth, surgery, "
            "anchorage), the recommended plan with appliances and sequence, retention, records still needed (study models, photos, clinical "
            "exam) and cautions. Be specific and concise; base it on what the images and numbers show and say where they disagree. Occlusion "
            "(molar/canine relation, overjet, overbite, crowding) is not known from these films unless visible — say what must be checked clinically."
            % (" and OPG" if opg is not None else "", who or "not named", "calibrated from the film's scale" if not lm["est"] else "estimated, S–N taken as 70 mm",
               rows, lm["cvm"], lm["cvm_reason"], lm["note"]))
    content = []
    for im in [x for x in (ceph, opg) if x is not None]:
        data, _, _ = _jpeg(im)
        content.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": data}})
    content.append({"type": "text", "text": text})
    return claude(key, content, PLAN_SCHEMA)


# ── report PDF ──────────────────────────────────────────────────────────────
def traced(ceph, pts):
    from PIL import ImageDraw
    im = ceph.convert("RGB").copy()
    d = ImageDraw.Draw(im)
    lw = max(2, round(max(im.size) / 600))
    for a, b in LINES:
        if a in pts and b in pts:
            d.line([pts[a], pts[b]], fill=(56, 189, 248), width=lw)
    if all(k in pts for k in ("Mo", "U1T", "L1T")):
        d.line([pts["Mo"], _mid(pts["U1T"], pts["L1T"])], fill=(167, 139, 250), width=lw)
    r = lw * 2.5
    from PIL import ImageFont
    try:
        font = ImageFont.load_default(size=max(12, round(max(im.size) / 70)))
    except TypeError:          # older Pillow: fixed small font
        font = ImageFont.load_default()
    for k, (x, y) in pts.items():
        d.ellipse([x - r, y - r, x + r, y + r], fill=(244, 63, 94))
        d.text((x + r + 3, y - r - 3), k, fill=(255, 255, 0), font=font, anchor="ls")
    return im


def report_pdf(info, ceph, opg, lm, meas, pl, fname):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Image as RLImage, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    ss = getSampleStyleSheet()
    P = lambda t, st="BodyText": Paragraph(html.escape(str(t)).replace("\n", "<br/>"), ss[st])
    out = io.BytesIO()
    doc = SimpleDocTemplate(out, pagesize=A4, leftMargin=14 * mm, rightMargin=14 * mm, topMargin=12 * mm, bottomMargin=14 * mm,
                            title="Ortho Assess report — " + (info.get("name") or "patient"))
    W = A4[0] - 28 * mm

    def img(im, maxh):
        b = io.BytesIO()
        im.convert("RGB").save(b, "JPEG", quality=85)
        b.seek(0)
        s = min(W / im.width, maxh / im.height)
        return RLImage(b, im.width * s, im.height * s)
    who = " · ".join(x for x in [info.get("name") or "Name not printed", info.get("age") and info["age"] + " y",
                                 {"M": "Male", "F": "Female"}.get(info.get("sex"), ""), info.get("dob") and "DOB " + info["dob"],
                                 info.get("date") and "X-ray " + info["date"]] if x)
    story = [P("Orthodontic assessment — draft for the treating orthodontist", "Title"), P(who, "Heading3"),
             P("From: %s. Landmarks placed by Claude AI, measured by Ortho Assess%s. Check the tracing before relying on any value."
               % (fname, "" if not lm["est"] else "; no scale found on the film, so mm are estimated (S–N = 70 mm)"), "Italic")]
    if ceph is not None:
        story += [Spacer(1, 4), img(traced(ceph, lm["pts"]), 118 * mm)]
    rows = [["Measure", "Value", "Norm", "Interpretation"]]
    styles = [("FONT", (0, 0), (-1, 0), "Helvetica-Bold"), ("FONTSIZE", (0, 0), (-1, -1), 8), ("GRID", (0, 0), (-1, -1), 0.25, colors.grey),
              ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e5e7eb")), ("VALIGN", (0, 0), (-1, -1), "MIDDLE")]
    for m in meas:
        if m["v"] is None:
            continue
        u = "°" if m["unit"] == "°" else "%" if m["unit"] == "%" else " mm"
        rows.append([m["name"], "%.1f%s" % (m["v"], u), "%s ± %s" % (m["norm"], m["sd"]), m["flag"]])
        if m["flag"] != "Within normal":
            styles.append(("TEXTCOLOR", (3, len(rows) - 1), (3, len(rows) - 1), colors.HexColor("#b91c1c")))
    t = Table(rows, colWidths=[W * 0.38, W * 0.14, W * 0.14, W * 0.34], repeatRows=1)
    t.setStyle(TableStyle(styles))
    story += [Spacer(1, 6), t]
    if lm.get("cvm"):
        story += [Spacer(1, 4), Paragraph("<b>Cervical vertebral maturation:</b> %s — %s" % (html.escape(lm["cvm"]), html.escape(lm["cvm_reason"])), ss["BodyText"])]
    story.append(PageBreak())
    if opg is not None:
        story += [P("OPG", "Heading2"), img(opg, 80 * mm)]
    sec = lambda h, body: [P(h, "Heading3"), P(body)] if body else []
    lst = lambda h, items: ([P(h, "Heading3")] + [P("• " + i) for i in items]) if items else []
    story += lst("OPG findings", pl["opg_findings"])
    story += sec("Diagnosis", pl["diagnosis_summary"])
    story += sec("Skeletal", pl["skeletal"]) + sec("Dental", pl["dental"]) + sec("Soft tissue", pl["soft_tissue"]) + sec("Growth", pl["growth"])
    story += lst("Problem list", pl["problem_list"])
    story += [P("Treatment options", "Heading3")] + [Paragraph("<b>%s</b> — %s" % (html.escape(o["name"]), html.escape(o["details"])), ss["BodyText"]) for o in pl["treatment_options"]]
    story += sec("Recommended plan", pl["recommended_plan"]) + sec("Retention", pl["retention"])
    story += lst("Records still needed", pl["records_needed"]) + lst("Cautions", pl["cautions"])
    story += [Spacer(1, 8), P("AI-assisted draft from the radiographs only. The treating orthodontist must confirm the tracing, the clinical "
                              "examination, study models and photographs before any treatment decision.", "Italic")]
    doc.build(story)
    return out.getvalue()


def assess(key, pdf_bytes, fname, x=None):
    """The whole pipeline for one report PDF -> (report pdf bytes, short summary, patient name)."""
    x = x or extract(pdf_bytes, fname)
    info, ceph, opg = x["info"], x["ceph"], x["opg"]
    if ceph is None and opg is None:
        raise RuntimeError("no lateral ceph or OPG found in the PDF")
    lm = dict(pts={}, conf={}, mmpp=0.1, est=True, cvm="", cvm_reason="", note="no lateral ceph in this PDF")
    meas = []
    if ceph is not None:
        lm = ceph_landmarks(key, ceph)
        meas = measure(lm["pts"], lm["mmpp"], info.get("sex", ""))
    pl = plan(key, info, ceph, opg, meas, lm)
    pdf = report_pdf(info, ceph, opg, lm, meas, pl, fname)
    return pdf, pl["diagnosis_summary"], info.get("name") or "", pl


# ── mail ────────────────────────────────────────────────────────────────────
def _sent_box(M):
    typ, boxes = M.list()
    for b in boxes or []:
        s = b.decode("utf-8", "ignore") if isinstance(b, bytes) else str(b)
        m = re.match(r'\((?P<f>[^)]*)\) (?:"[^"]*"|NIL) (?P<n>.+)$', s)
        if m and "\\Sent" in m.group("f"):
            return m.group("n").strip()
    return '"[Gmail]/Sent Mail"'


def check_login(addr, pw):
    M = imaplib.IMAP4_SSL(IMAP_HOST, 993, timeout=30)
    try:
        M.login(addr, pw)
    finally:
        try:
            M.logout()
        except Exception:
            pass


def _pdfs(msg):
    for part in msg.walk():
        if part.is_multipart():
            continue
        fn = part.get_filename() or ""
        if part.get_content_type() == "application/pdf" or fn.lower().endswith(".pdf"):
            data = part.get_payload(decode=True) or b""
            if data[:4] == b"%PDF":
                yield (fn or "report.pdf"), data


class Watcher(threading.Thread):
    """Polls the Sent folder; hooks: cfg() -> dict|None, inbox(owner, name, bytes), ai_key() -> str, store (sqlite path)."""

    def __init__(self, cfg, inbox, ai_key, db_path):
        super().__init__(daemon=True, name="ortho-mail")
        self.cfg, self.inbox, self.ai_key, self.db_path = cfg, inbox, ai_key, db_path
        self.wake = threading.Event()
        self.status = {"last_check": None, "last_error": ""}

    def db(self):
        import sqlite3
        con = sqlite3.connect(self.db_path, timeout=60)
        con.row_factory = sqlite3.Row
        con.execute("CREATE TABLE IF NOT EXISTS mail_log(msgid TEXT PRIMARY KEY, at REAL, subject TEXT, result TEXT, tries INTEGER DEFAULT 0, done INTEGER DEFAULT 0)")
        return con

    def recent(self, n=10):
        con = self.db()
        try:
            return [dict(r) for r in con.execute("SELECT at,subject,result,done FROM mail_log ORDER BY at DESC LIMIT ?", (n,))]
        finally:
            con.close()

    def run(self):
        while True:
            try:
                self.poll()
            except Exception as e:  # pragma: no cover - logged and retried next round
                self.status["last_error"] = str(e)[:300]
            self.wake.wait(POLL)
            self.wake.clear()

    def poll(self):
        c = self.cfg()
        if not c or not c.get("on") or not c.get("email") or not c.get("pw"):
            return
        if deps_missing():
            self.status["last_error"] = "waiting for the PDF tools to be installed: " + ", ".join(deps_missing())
            return
        key = self.ai_key()
        addr = c["email"].strip().lower()
        M = imaplib.IMAP4_SSL(IMAP_HOST, 993, timeout=60)
        todo = []
        try:
            M.login(addr, c["pw"])
            M.select(_sent_box(M), readonly=True)
            since = time.strftime("%d-%b-%Y", time.gmtime(max(c.get("since", 0), time.time() - 14 * 86400)))
            typ, data = M.uid("search", None, "SINCE", since, "TO", '"%s"' % addr)
            uids = (data[0] or b"").split() if typ == "OK" else []
            con = self.db()
            try:
                for uid in uids[-50:]:
                    typ, d = M.uid("fetch", uid, "(BODY.PEEK[HEADER.FIELDS (MESSAGE-ID %s)])" % REPLY_HEADER)
                    raw = b"".join(x[1] for x in d if isinstance(x, tuple))
                    h = email.message_from_bytes(raw, policy=email.policy.default)
                    mid = (h.get("Message-ID") or ("uid-" + uid.decode())).strip()
                    if h.get(REPLY_HEADER):
                        continue
                    r = con.execute("SELECT done,tries FROM mail_log WHERE msgid=?", (mid,)).fetchone()
                    if r and (r["done"] or r["tries"] >= MAX_TRIES):
                        continue
                    typ, d = M.uid("fetch", uid, "(BODY.PEEK[])")
                    raw = b"".join(x[1] for x in d if isinstance(x, tuple))
                    todo.append((mid, email.message_from_bytes(raw, policy=email.policy.default)))
            finally:
                con.close()
        finally:
            try:
                M.logout()
            except Exception:
                pass
        for mid, msg in todo:
            self.handle(c, addr, key, mid, msg)
        self.status["last_check"] = time.time()
        self.status["last_error"] = "" if key else "add the Claude AI key (clinic app Settings) to get reports"

    def handle(self, c, addr, key, mid, msg):
        to = {a.lower() for _, a in getaddresses(msg.get_all("To", []) + msg.get_all("Cc", []))}
        sender = parseaddr(msg.get("From", ""))[1].lower()
        subj = str(msg.get("Subject", ""))[:200]
        con = self.db()
        try:
            if addr not in to or sender != addr:
                con.execute("INSERT OR REPLACE INTO mail_log(msgid,at,subject,result,tries,done) VALUES(?,?,?,?,0,1)", (mid, time.time(), subj, "not sent to yourself — ignored"))
                con.commit()
                return
            # only PDFs that really hold a lateral ceph or OPG; anything else (statements, bills...) is left alone
            pdfs = []
            for fn, data in _pdfs(msg):
                try:
                    x = extract(data, fn)
                except Exception:
                    continue
                if x["ceph"] is not None or x["opg"] is not None:
                    pdfs.append((fn, data, x))
            if not pdfs:
                con.execute("INSERT OR REPLACE INTO mail_log(msgid,at,subject,result,tries,done) VALUES(?,?,?,?,0,1)", (mid, time.time(), subj, "no X-ray report PDF — ignored"))
                con.commit()
                return
            r = con.execute("SELECT tries FROM mail_log WHERE msgid=?", (mid,)).fetchone()
            tries = (r["tries"] if r else 0) + 1
            if tries == 1:
                for fn, data, _ in pdfs:
                    self.inbox(c.get("owner"), fn, data)        # filed into Ortho Assess on its next sync
            results, done = [], True
            for fn, data, x in pdfs:
                if not key:
                    results.append("%s: filed in Ortho Assess; no report (Claude AI key not set)" % fn)
                    continue
                try:
                    pdf, summary, name, pl = assess(key, data, fn, x)
                    self.reply(c, addr, msg, mid, fn, name, summary, pl, pdf)
                    results.append("%s: report sent%s" % (fn, " for " + name if name else ""))
                except Exception as e:
                    err = str(e)[:200]
                    transient = bool(re.search(r"error (429|5\d\d)|timed out|Could not reach|URLError", err))
                    if transient and tries < MAX_TRIES:
                        done = False
                        results.append("%s: will retry — %s" % (fn, err))
                    else:
                        results.append("%s: could not assess — %s" % (fn, err))
                        self.reply(c, addr, msg, mid, fn, "", "Could not assess %s: %s. It is still filed in Ortho Assess." % (fn, err), None, None)
            con.execute("INSERT OR REPLACE INTO mail_log(msgid,at,subject,result,tries,done) VALUES(?,?,?,?,?,?)",
                        (mid, time.time(), subj, "; ".join(results), tries, int(done)))
            con.commit()
        finally:
            con.close()

    def reply(self, c, addr, orig, mid, fn, name, summary, pl, pdf):
        m = EmailMessage()
        m["From"], m["To"] = addr, addr
        m["Subject"] = ("Ortho Assess report — %s" % (name or fn)) if pdf else ("Ortho Assess — could not read %s" % fn)
        m["Message-ID"] = make_msgid(domain="ortho-assess")
        m["In-Reply-To"], m["References"] = mid, mid
        m[REPLY_HEADER] = "report"
        lines = [summary or "", ""]
        if pl:
            lines += ["Recommended plan: " + pl.get("recommended_plan", ""), ""]
        lines += ["The full report (tracing, measurements, OPG findings, options and plan) is attached. The X-rays are also filed in "
                  "Ortho Assess — open it to check the tracing and adjust any landmark.",
                  "", "AI-assisted draft from the radiographs only — confirm clinically before treatment."]
        m.set_content("\n".join(lines))
        if pdf:
            safe = re.sub(r"[^\w .-]+", "", name or "patient").strip() or "patient"
            m.add_attachment(pdf, maintype="application", subtype="pdf", filename="Ortho-Assess-%s.pdf" % safe)
        with smtplib.SMTP_SSL(SMTP_HOST, 465, timeout=60) as s:
            s.login(addr, c["pw"])
            s.send_message(m)
