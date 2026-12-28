"""Patient assistant for Handral Dentistry: answers patients on WhatsApp and Instagram,
gives prices and free times, books appointments, sends next-day reminders and offers
cancelled slots to the waiting list. Runs inside the clinic server (server.py).

How it fits together
  * Meta (WhatsApp Cloud API / Instagram messaging) POSTs each patient message to
    /api/meta/webhook. The signature is checked with the Meta app secret.
  * Claude reads the conversation together with the clinic's price list and free
    times, and may use tools: book, cancel, confirm, waiting list, hand over to staff.
    The tools write to the same records the clinic app shows (appointments, waitlist).
  * Every conversation is kept as a "chats" record so the staff see it in the app, can
    reply themselves and can pause the assistant for that patient.
  * A background loop sends reminders for tomorrow's appointments and moves a
    cancelled slot to the next person on the waiting list when an offer runs out.

Settings live in the "settings/assistant" record (doctor's login only); the Meta keys
are kept in the server's meta table and never sent back to the app.
"""
import hashlib
import hmac
import json
import os
import re
import secrets
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))
GRAPH = os.environ.get("CLINIC_GRAPH_URL", "https://graph.facebook.com/v21.0").rstrip("/")
ANTHROPIC = os.environ.get("CLINIC_ANTHROPIC_URL", "https://api.anthropic.com").rstrip("/")
MODEL = os.environ.get("CLINIC_ASSISTANT_MODEL", "claude-opus-5-5")
CLINICS = {"bagalkot": "Bagalkot Main (Opp. Dhanush Hospital, Bagalkot 587101)",
           "vidyagiri": "Vidyagiri", "navanagar": "Navanagar"}
SHORT = {"bagalkot": "Bagalkot Main", "vidyagiri": "Vidyagiri", "navanagar": "Navanagar"}
DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
KEEP_MESSAGES = 60
SECRET_KEYS = ("wa_token", "wa_phone_id", "ig_token", "meta_app_secret")

DEFAULTS = {
    "on": False,               # answer patients automatically
    "webBook": True,           # website: reply with free times and let the patient book one (webbook.py)
    "webFrom": "2027-01-01",   # ... from this day on; before it, requests are call-backs
    "open": "09:00", "close": "19:00",
    "breakFrom": "", "breakTo": "",
    "days": [1, 2, 3, 4, 5, 6],  # ISO weekdays the clinics open (Mon=1)
    "slot": 30,                # minutes per appointment
    "chairs": 1,               # patients that can be booked at the same time per clinic
    "daysAhead": 14,           # how far ahead patients may book
    "doctor": "Dr. RAVICHANDRA K HANDRAL",
    "clinics": ["bagalkot", "vidyagiri", "navanagar"],
    "prices": [],              # [{"name": "Root canal (RCT)", "from": 6500, "note": "per tooth"}]
    "extra": "",               # anything else the assistant should know
    "remind": True, "remindAt": "18:00",
    "remindTemplate": "", "offerTemplate": "", "templateLang": "en",
    "offerHours": 2,
    "staffPhone": "",
}

# Injected by server.py
_db = None
_lock = None
_meta_get = None
_meta_set = None


def setup(db, lock, meta_get, meta_set):
    global _db, _lock, _meta_get, _meta_set
    _db, _lock, _meta_get, _meta_set = db, lock, meta_get, meta_set
    con = _db()
    con.execute("CREATE TABLE IF NOT EXISTS assistant_seen(id TEXT PRIMARY KEY, at REAL NOT NULL)")
    if not _meta_get(con, "meta_verify"):
        _meta_set(con, "meta_verify", secrets.token_urlsafe(18))
    con.commit()
    con.close()


def log(*a):
    print("assistant:", *a, file=sys.stderr, flush=True)


def now_ist():
    return datetime.now(IST)


# ── Records ─────────────────────────────────────────────────────────────────
def docs(con, col):
    return [json.loads(r[0]) for r in con.execute("SELECT data FROM docs WHERE col=? AND deleted=0", (col,))]


def doc(con, col, did):
    r = con.execute("SELECT data FROM docs WHERE col=? AND id=? AND deleted=0", (col, did)).fetchone()
    return json.loads(r[0]) if r else None


def put(con, col, data, by="Assistant"):
    """Save a record the way the app's /api/save does, so every device sees the change."""
    data["id"] = str(data.get("id") or (col[0] + secrets.token_hex(6)))
    data["updatedAt"] = int(time.time() * 1000)
    data["updatedBy"] = by
    js = json.dumps(data, separators=(",", ":"))
    with _lock:
        rev = con.execute("SELECT COALESCE(MAX(rev),0) FROM docs").fetchone()[0] + 1
        t = time.time()
        con.execute(
            "INSERT INTO docs(col,id,data,deleted,rev,updated,updated_by) VALUES(?,?,?,0,?,?,?) "
            "ON CONFLICT(col,id) DO UPDATE SET data=excluded.data, deleted=0, rev=excluded.rev, "
            "updated=excluded.updated, updated_by=excluded.updated_by", (col, data["id"], js, rev, t, by))
        con.execute("INSERT INTO history(rev,col,id,data,deleted,at,by) VALUES(?,?,?,?,0,?,?)",
                    (rev, col, data["id"], js, t, by))
        con.commit()
    return data


def config(con):
    c = dict(DEFAULTS)
    c.update(doc(con, "settings", "assistant") or {})
    return c


def clinic_settings(con):
    return doc(con, "settings", "clinic") or {}


def secrets_set(con):
    return {k: bool(_meta_get(con, k)) for k in SECRET_KEYS}


def ten(phone):
    d = re.sub(r"\D", "", str(phone or ""))
    return d[-10:] if len(d) >= 10 else d


def hm(t):
    """'9:5' / '09:05' / '9.30 am' -> minutes after midnight, or None."""
    m = re.match(r"\s*(\d{1,2})[:.](\d{2})\s*(am|pm)?", str(t or ""), re.I)
    if not m:
        return None
    h, mi = int(m.group(1)), int(m.group(2))
    if m.group(3):
        h = h % 12 + (12 if m.group(3).lower() == "pm" else 0)
    return h * 60 + mi if 0 <= h < 24 and 0 <= mi < 60 else None


def hm_or(t, default):
    v = hm(t)
    return default if v is None else v


def hhmm(mins):
    return "%02d:%02d" % (mins // 60, mins % 60)


def nice_time(t):
    m = hm(t)
    if m is None:
        return t or ""
    h = m // 60
    return "%d:%02d %s" % (h % 12 or 12, m % 60, "PM" if h >= 12 else "AM")


def nice_date(d):
    try:
        x = datetime.strptime(d, "%Y-%m-%d")
    except (TypeError, ValueError):
        return d or ""
    return "%s %d %s" % (DAYS[x.weekday()], x.day, x.strftime("%b"))


# ── Free times ──────────────────────────────────────────────────────────────
def free_slots(con, cfg, clinic, date, appts=None, waitlist=None, now=None):
    """Bookable start times (HH:MM) at a clinic on a date (YYYY-MM-DD)."""
    now = now or now_ist()
    try:
        d = datetime.strptime(date, "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return []
    if clinic not in cfg["clinics"] or d < now.date() or d > now.date() + timedelta(days=int(cfg["daysAhead"])):
        return []
    if d.isoweekday() not in [int(x) for x in cfg["days"]]:
        return []
    step = max(10, int(cfg["slot"] or 30))
    o, c = hm_or(cfg["open"], 540), hm_or(cfg["close"], 1140)
    bf, bt = hm(cfg["breakFrom"]), hm(cfg["breakTo"])
    earliest = now.hour * 60 + now.minute + 60 if d == now.date() else -1
    appts = appts if appts is not None else docs(con, "appointments")
    waitlist = waitlist if waitlist is not None else docs(con, "waitlist")
    busy = []
    for a in appts:
        if a.get("date") == date and a.get("clinic") == clinic and a.get("status") != "cancelled":
            s = hm(a.get("time"))
            if s is not None:
                busy.append(s)
    held = time.time()
    for w in waitlist:   # a slot offered to someone on the waiting list stays held until the offer runs out
        of = w.get("offer") or {}
        if w.get("status") == "offered" and of.get("date") == date and of.get("clinic") == clinic and of.get("until", 0) > held:
            s = hm(of.get("time"))
            if s is not None:
                busy.append(s)
    chairs = max(1, int(cfg["chairs"] or 1))
    out = []
    t = o
    while t + step <= c:
        if not (bf is not None and bt is not None and t < bt and t + step > bf) and t >= earliest:
            if sum(1 for b in busy if b < t + step and b + step > t) < chairs:
                out.append(hhmm(t))
        t += step
    return out


def slots_summary(con, cfg, days=4):
    appts, wl = docs(con, "appointments"), docs(con, "waitlist")
    lines = []
    d0 = now_ist().date()
    for i in range(days):
        d = (d0 + timedelta(days=i)).isoformat()
        for cl in cfg["clinics"]:
            s = free_slots(con, cfg, cl, d, appts, wl)
            lines.append("%s %s, %s: %s" % (nice_date(d), d, cl, " ".join(s) if s else "no free times"))
    return "\n".join(lines)


# ── Sending ─────────────────────────────────────────────────────────────────
def _post(url, body, token):
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST", headers={
        "Content-Type": "application/json", "Authorization": "Bearer " + token})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read()).get("error", {}).get("message", "")
        except Exception:
            msg = ""
        raise RuntimeError("Meta said %s %s" % (e.code, msg))
    except OSError as e:
        raise RuntimeError("Could not reach Meta: %s" % e)


def send_text(con, channel, user, text):
    if channel == "whatsapp":
        tok, pid = _meta_get(con, "wa_token"), _meta_get(con, "wa_phone_id")
        if not tok or not pid:
            raise RuntimeError("WhatsApp is not connected yet")
        return _post("%s/%s/messages" % (GRAPH, pid), {
            "messaging_product": "whatsapp", "recipient_type": "individual", "to": user,
            "type": "text", "text": {"preview_url": False, "body": text[:4000]}}, tok)
    if channel == "instagram":
        tok = _meta_get(con, "ig_token")
        if not tok:
            raise RuntimeError("Instagram is not connected yet")
        return _post("%s/me/messages" % GRAPH, {"recipient": {"id": user}, "message": {"text": text[:1000]}}, tok)
    raise RuntimeError("Unknown channel")


def send_template(con, to, name, lang, params):
    tok, pid = _meta_get(con, "wa_token"), _meta_get(con, "wa_phone_id")
    if not tok or not pid:
        raise RuntimeError("WhatsApp is not connected yet")
    return _post("%s/%s/messages" % (GRAPH, pid), {
        "messaging_product": "whatsapp", "to": to, "type": "template",
        "template": {"name": name, "language": {"code": lang or "en"}, "components": [
            {"type": "body", "parameters": [{"type": "text", "text": str(p)} for p in params]}]}}, tok)


def wa_number(phone):
    d = re.sub(r"\D", "", str(phone or ""))
    if len(d) == 10:
        d = "91" + d
    return d


def in_window(chat):
    """WhatsApp lets a business send ordinary messages for 24 hours after the patient last wrote."""
    return bool(chat) and time.time() - chat.get("lastPatientAt", 0) < 23.5 * 3600


def chat_id(channel, user):
    return ("wa-" if channel == "whatsapp" else "ig-") + re.sub(r"[^A-Za-z0-9_-]", "", str(user))[:60]


def add_message(chat, who, text, by=None):
    m = {"at": int(time.time() * 1000), "from": who, "text": text}
    if by:
        m["by"] = by
    chat["messages"] = (chat.get("messages") or [])[-(KEEP_MESSAGES - 1):] + [m]
    chat["lastAt"] = m["at"]
    if who == "patient":
        chat["lastPatientAt"] = time.time()
        chat["unread"] = int(chat.get("unread") or 0) + 1


def notify_patient(con, phone, text, template, params, cfg):
    """Message a patient on WhatsApp: as plain text inside the 24-hour window, else with an approved template."""
    to = wa_number(phone)
    if len(to) < 12:
        return False, "no phone number"
    chat = doc(con, "chats", chat_id("whatsapp", to))
    try:
        if in_window(chat):
            send_text(con, "whatsapp", to, text)
        elif template:
            send_template(con, to, template, cfg.get("templateLang"), params)
        else:
            return False, "no message template set and the patient has not written in the last 24 hours"
    except RuntimeError as e:
        return False, str(e)
    chat = chat or {"id": chat_id("whatsapp", to), "channel": "whatsapp", "user": to, "phone": ten(to), "name": ""}
    add_message(chat, "assistant", text)
    put(con, "chats", chat)
    return True, ""


# ── Claude ──────────────────────────────────────────────────────────────────
SYSTEM = """You are the WhatsApp and Instagram receptionist of {name}, a dental practice in Bagalkot, Karnataka, India, run by {doctor} (MDS Orthodontics).
You talk to patients and people asking about treatment. Be warm, brief and clear: short messages that read well on a phone, no markdown headings or tables. Reply in the language and script the patient uses (Kannada, Hindi, English or a mix).

Clinics (ids in brackets): {clinics}
Open: {days}, {open} to {close}{brk}. One appointment lasts about {slot} minutes. Phone for anything urgent: {phone}.

Prices (starting prices; the exact cost is told after the check-up):
{prices}
Only quote prices from this list. For anything not listed, say the doctor will give the exact cost after a check-up, before any treatment starts. Never invent prices, discounts or offers.

{extra}
What you can do with the tools:
- Book an appointment at a free time. Before booking you need: the clinic, date, time, the patient's name, a 10-digit mobile number (on WhatsApp you already have it, use it unless they give another) and what it is for. Read the booking back in one line once it is done.
- Cancel or confirm an appointment the patient already has (listed below). When a patient replies YES to a reminder, confirm it.
- If no time suits them, offer to put them on the waiting list for the days they can come; they get a message as soon as a slot opens.
- If a waiting-list slot was offered to them (shown below) and they accept, take it with accept_offered_slot; if they say no, use decline_offered_slot.
- Hand over to the clinic staff (hand_to_staff) for: severe pain, swelling, bleeding, injury or anything urgent (also tell them to call {phone} or come to the clinic now), complaints, questions about bills or insurance, medical questions you cannot answer in general terms, or when they ask for a person.
Never diagnose or prescribe medicine. Give only general, safe advice and suggest a check-up. Never share other patients' details. If something is unclear, ask one short question.
Only offer times from the free list or from get_free_times. Dates are YYYY-MM-DD; times are HH:MM (24-hour) when you call tools, but write them for the patient as e.g. 12:30 PM."""


def tools_spec():
    s = lambda props, req: {"type": "object", "properties": props, "required": req, "additionalProperties": False}
    clinic = {"type": "string", "enum": list(CLINICS)}
    date = {"type": "string", "description": "YYYY-MM-DD"}
    return [
        {"name": "get_free_times", "description": "Free appointment start times at a clinic on a date.",
         "input_schema": s({"clinic": clinic, "date": date}, ["clinic", "date"])},
        {"name": "book_appointment", "description": "Book an appointment at a free time.",
         "input_schema": s({"clinic": clinic, "date": date, "time": {"type": "string", "description": "HH:MM 24-hour"},
                            "name": {"type": "string"}, "phone": {"type": "string", "description": "10-digit mobile"},
                            "treatment": {"type": "string"}}, ["clinic", "date", "time", "name", "phone", "treatment"])},
        {"name": "cancel_appointment", "description": "Cancel one of the patient's own upcoming appointments.",
         "input_schema": s({"appointment_id": {"type": "string"}}, ["appointment_id"])},
        {"name": "confirm_appointment", "description": "Mark one of the patient's upcoming appointments as confirmed.",
         "input_schema": s({"appointment_id": {"type": "string"}}, ["appointment_id"])},
        {"name": "join_waiting_list", "description": "Put the patient on the waiting list for a clinic between two dates.",
         "input_schema": s({"clinic": clinic, "from_date": date, "to_date": date, "name": {"type": "string"},
                            "phone": {"type": "string"}, "treatment": {"type": "string"},
                            "times": {"type": "string", "description": "times that suit them, e.g. mornings, or empty"}},
                           ["clinic", "from_date", "to_date", "name", "phone", "treatment", "times"])},
        {"name": "accept_offered_slot", "description": "Book the waiting-list slot that was offered to this patient.",
         "input_schema": s({}, [])},
        {"name": "decline_offered_slot", "description": "The patient does not want the offered slot.",
         "input_schema": s({"stay_on_list": {"type": "boolean"}}, ["stay_on_list"])},
        {"name": "hand_to_staff", "description": "Ask the clinic staff to take over this conversation.",
         "input_schema": s({"reason": {"type": "string"}}, ["reason"])},
    ]


def system_prompt(con, cfg):
    cs = clinic_settings(con)
    prices = "\n".join("- %s: from Rs %s%s" % (p.get("name"), "{:,}".format(int(p["from"])) if str(p.get("from", "")).isdigit() else p.get("from"),
                                                  (" (" + p["note"] + ")") if p.get("note") else "")
                       for p in cfg["prices"] if p.get("name")) or "- (no prices listed yet)"
    brk = ", closed %s to %s for lunch" % (cfg["breakFrom"], cfg["breakTo"]) if cfg["breakFrom"] and cfg["breakTo"] else ""
    return SYSTEM.format(
        name=cs.get("name") or "Handral Dentistry", doctor=cs.get("doctor") or cfg["doctor"],
        clinics="; ".join("%s [%s]" % (CLINICS[c], c) for c in cfg["clinics"] if c in CLINICS),
        days=", ".join(DAYS[int(d) - 1] for d in cfg["days"]), open=nice_time(cfg["open"]), close=nice_time(cfg["close"]),
        brk=brk, slot=cfg["slot"], phone=cfg.get("staffPhone") or cs.get("phone") or "98869 20792",
        prices=prices, extra=("More from the clinic:\n" + cfg["extra"].strip() + "\n") if cfg["extra"].strip() else "")


def context_note(con, cfg, chat, state):
    n = now_ist()
    lines = ["Now: %s %s, %s (India time)." % (DAYS[n.weekday()], n.date().isoformat(), n.strftime("%H:%M")),
             "Channel: %s." % chat["channel"]]
    if chat.get("phone"):
        lines.append("Patient's WhatsApp number: %s. Name on WhatsApp: %s." % (chat["phone"], chat.get("name") or "unknown"))
    up = state["appts"]
    if up:
        lines.append("Their upcoming appointments: " + "; ".join(
            "[%s] %s %s at %s, %s, %s" % (a["id"], nice_date(a["date"]), nice_time(a.get("time")) or "any time",
                                          a.get("clinic"), a.get("treatment") or "visit", a.get("status") or "booked") for a in up))
    else:
        lines.append("They have no upcoming appointments under this number.")
    w = state["offer"]
    if w:
        of = w["offer"]
        lines.append("A waiting-list slot was offered to them: %s %s at %s (%s). It is held until %s." % (
            nice_date(of["date"]), nice_time(of["time"]), of["clinic"], w.get("treatment") or "visit",
            datetime.fromtimestamp(of["until"], IST).strftime("%H:%M")))
    lines.append("Free times (next days):\n" + slots_summary(con, cfg))
    return "\n".join(lines)


def claude(key, system, messages):
    body = {"model": MODEL, "max_tokens": 4000, "system": system, "messages": messages,
            "tools": tools_spec(), "output_config": {"effort": "low"}, "fallbacks": "default"}
    req = urllib.request.Request(ANTHROPIC + "/v1/messages", data=json.dumps(body).encode(), headers={
        "content-type": "application/json", "x-api-key": key, "anthropic-version": "2023-06-01",
        "anthropic-beta": "server-side-fallback-2026-07-01"})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read()).get("error", {}).get("message", "")
        except Exception:
            msg = ""
        raise RuntimeError("Claude AI error %s %s" % (e.code, msg))
    except OSError as e:
        raise RuntimeError("Could not reach Claude AI: %s" % e)


def history(chat):
    """The chat as alternating user/assistant turns, ending with the patient."""
    out = []
    for m in chat.get("messages") or []:
        role = "user" if m["from"] == "patient" else "assistant"
        text = m["text"] if m["from"] != "staff" else "[clinic staff] " + m["text"]
        if out and out[-1]["role"] == role:
            out[-1]["content"][0]["text"] += "\n" + text
        else:
            out.append({"role": role, "content": [{"type": "text", "text": text}]})
    while out and out[0]["role"] != "user":
        out.pop(0)
    while out and out[-1]["role"] != "user":
        out.pop()
    out = out[-30:]
    while out and out[0]["role"] != "user":
        out.pop(0)
    return out


# ── Tools ───────────────────────────────────────────────────────────────────
def upcoming_for(con, phone):
    p = ten(phone)
    if len(p) != 10:
        return []
    t = now_ist().date().isoformat()
    return sorted([a for a in docs(con, "appointments") if ten(a.get("phone")) == p and (a.get("date") or "") >= t
                   and a.get("status") not in ("cancelled", "done", "noshow")], key=lambda a: (a["date"], a.get("time") or ""))


def open_offer(con, chat):
    for w in docs(con, "waitlist"):
        if w.get("status") == "offered" and w.get("offer", {}).get("until", 0) > time.time() and (
                (w.get("user") and w.get("user") == chat.get("user")) or (ten(w.get("phone")) and ten(w.get("phone")) == chat.get("phone"))):
            return w
    return None


def patient_id(con, phone):
    p = ten(phone)
    for x in docs(con, "patients"):
        if ten(x.get("phone")) == p:
            return x["id"]
    return ""


def make_appt(con, cfg, clinic, date, tm, name, phone, treatment, source, dry):
    if tm not in free_slots(con, cfg, clinic, date):
        return None, "That time is not free. Free times then: " + (" ".join(free_slots(con, cfg, clinic, date)) or "none")
    a = {"patientId": patient_id(con, phone), "name": name.strip()[:80], "phone": ten(phone), "date": date, "time": tm,
         "treatment": (treatment or "").strip()[:80], "doctor": cfg["doctor"], "clinic": clinic, "status": "booked",
         "source": source, "notes": "Booked by the %s assistant" % source}
    if dry:
        return a, "Booked (practice only, not saved)."
    return put(con, "appointments", a), "Booked."


def run_tool(con, cfg, chat, state, name, inp, dry):
    src = chat["channel"]
    mine = {a["id"]: a for a in state["appts"]}
    if name == "get_free_times":
        s = free_slots(con, cfg, inp.get("clinic"), inp.get("date"))
        return "Free times: " + (" ".join(s) if s else "none (closed, full or outside the booking window)")
    if name == "book_appointment":
        phone = ten(inp.get("phone"))
        if len(phone) != 10:
            return "Need a 10-digit mobile number."
        a, msg = make_appt(con, cfg, inp.get("clinic"), inp.get("date"), inp.get("time"), inp.get("name") or "",
                           phone, inp.get("treatment"), src, dry)
        if a:
            state["appts"].append(a if "id" in a else dict(a, id="practice"))
            if not chat.get("phone"):
                chat["phone"] = phone
            if not chat.get("name"):
                chat["name"] = a["name"]
            state["did"].append("booked %s %s %s" % (a["date"], a["time"], a["clinic"]))
            return "%s %s %s at %s, %s. Appointment id %s." % (msg, nice_date(a["date"]), nice_time(a["time"]), a["clinic"], cfg["doctor"], a.get("id", "practice"))
        return msg
    if name in ("cancel_appointment", "confirm_appointment"):
        a = mine.get(inp.get("appointment_id"))
        if not a:
            return "No such upcoming appointment for this patient."
        if name == "confirm_appointment":
            if not dry:
                a["status"] = "confirmed"
                put(con, "appointments", a)
            state["did"].append("confirmed %s" % a["id"])
            return "Confirmed."
        if not dry:
            a["status"] = "cancelled"
            a["notes"] = ((a.get("notes") or "") + " · Cancelled by patient on " + src).strip(" ·")
            put(con, "appointments", a)
            threading.Thread(target=slot_freed, args=(a,), daemon=True).start()
        state["appts"] = [x for x in state["appts"] if x["id"] != a["id"]]
        state["did"].append("cancelled %s" % a["id"])
        return "Cancelled."
    if name == "join_waiting_list":
        phone = ten(inp.get("phone"))
        w = {"name": (inp.get("name") or "").strip()[:80], "phone": phone, "channel": src, "user": chat["user"],
             "clinic": inp.get("clinic"), "from": inp.get("from_date"), "to": inp.get("to_date"),
             "times": (inp.get("times") or "")[:60], "treatment": (inp.get("treatment") or "")[:80],
             "status": "waiting", "added": now_ist().strftime("%Y-%m-%dT%H:%M")}
        if w["clinic"] not in CLINICS or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", w["from"] or "") or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", w["to"] or ""):
            return "Need a clinic and two dates."
        if not dry:
            put(con, "waitlist", w)
        state["did"].append("waiting list")
        return "Added to the waiting list."
    if name == "accept_offered_slot":
        w = state["offer"]
        if not w:
            return "There is no slot on offer for this patient (it may have run out)."
        of = w["offer"]
        w["status"] = "booking"   # releases the hold so the slot shows as free for this booking
        if not dry:
            put(con, "waitlist", w)
        a, msg = make_appt(con, cfg, of["clinic"], of["date"], of["time"], w.get("name") or chat.get("name") or "",
                           w.get("phone") or chat.get("phone"), w.get("treatment"), src, dry)
        w["status"] = "booked" if a else "waiting"
        w.pop("offer", None)
        if not dry:
            put(con, "waitlist", w)
        state["offer"] = None
        if a:
            state["did"].append("took offered slot")
            return "%s %s %s at %s." % (msg, nice_date(a["date"]), nice_time(a["time"]), a["clinic"])
        return msg
    if name == "decline_offered_slot":
        w = state["offer"]
        if not w:
            return "Nothing on offer."
        of = w.pop("offer")
        w["status"] = "waiting" if inp.get("stay_on_list") else "removed"
        if not dry:
            put(con, "waitlist", w)
            threading.Thread(target=slot_freed, args=({"clinic": of["clinic"], "date": of["date"], "time": of["time"]},),
                             kwargs={"skip": w["id"]}, daemon=True).start()
        state["offer"] = None
        return "Noted."
    if name == "hand_to_staff":
        chat["needsStaff"] = True
        chat["staffReason"] = (inp.get("reason") or "")[:200]
        state["did"].append("handed to staff")
        return "The staff have been told and will reply."
    return "Unknown tool."


def answer(con, chat, dry=False):
    """Ask Claude for the reply to the patient's latest message(s). Returns (reply, actions)."""
    key = _meta_get(con, "anthropic_key")
    if not key:
        raise RuntimeError("Add the Claude AI key in Settings first")
    cfg = config(con)
    state = {"appts": upcoming_for(con, chat.get("phone")), "offer": open_offer(con, chat), "did": []}
    msgs = history(chat)
    if not msgs:
        return "", []
    system = [{"type": "text", "text": system_prompt(con, cfg), "cache_control": {"type": "ephemeral"}},
              {"type": "text", "text": context_note(con, cfg, chat, state)}]
    for _ in range(6):
        res = claude(key, system, msgs)
        if res.get("stop_reason") == "refusal":
            chat["needsStaff"] = True
            chat["staffReason"] = "The assistant could not answer this"
            return "Thank you for your message. Our clinic team will reply to you shortly.", state["did"] + ["handed to staff"]
        content = res.get("content") or []
        calls = [b for b in content if b.get("type") == "tool_use"]
        if res.get("stop_reason") != "tool_use" or not calls:
            text = "\n".join(b.get("text", "") for b in content if b.get("type") == "text").strip()
            return text, state["did"]
        msgs.append({"role": "assistant", "content": content})
        results = []
        for b in calls:
            try:
                out = run_tool(con, cfg, chat, state, b["name"], b.get("input") or {}, dry)
                results.append({"type": "tool_result", "tool_use_id": b["id"], "content": out})
            except Exception as e:  # tell Claude, keep the conversation going
                log("tool %s failed: %r" % (b.get("name"), e))
                results.append({"type": "tool_result", "tool_use_id": b["id"], "content": "Failed: %s" % e, "is_error": True})
        msgs.append({"role": "user", "content": results})
        # Context may have changed (booked, cancelled); later rounds see the update through the tool results.
    chat["needsStaff"] = True
    chat["staffReason"] = "The assistant got stuck"
    return "Thank you. Our clinic team will reply to you shortly.", state["did"] + ["handed to staff"]


# ── Incoming messages ───────────────────────────────────────────────────────
_chat_locks = {}
_chat_locks_guard = threading.Lock()


def _chat_lock(cid):
    with _chat_locks_guard:
        return _chat_locks.setdefault(cid, threading.Lock())


def verify_signature(con, raw, header):
    secret = _meta_get(con, "meta_app_secret")
    if not secret:
        return False
    want = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    return hmac.compare_digest(want, header or "")


def parse_webhook(body):
    """-> list of (channel, user, name, text, message_id) for each patient message."""
    out = []
    for e in body.get("entry") or []:
        for ch in e.get("changes") or []:   # WhatsApp
            v = ch.get("value") or {}
            names = {c.get("wa_id"): (c.get("profile") or {}).get("name", "") for c in v.get("contacts") or []}
            for m in v.get("messages") or []:
                t = m.get("type")
                text = ((m.get("text") or {}).get("body") if t == "text"
                        else (m.get("button") or {}).get("text") if t == "button"
                        else ((m.get("interactive") or {}).get("button_reply") or (m.get("interactive") or {}).get("list_reply") or {}).get("title") if t == "interactive"
                        else "[sent a %s]" % t)
                if m.get("from") and text:
                    out.append(("whatsapp", m["from"], names.get(m["from"], ""), text, m.get("id") or ""))
        for m in e.get("messaging") or []:   # Instagram
            msg = m.get("message") or {}
            if msg.get("is_echo") or not (m.get("sender") or {}).get("id"):
                continue
            text = msg.get("text") or ("[sent an attachment]" if msg.get("attachments") else "")
            if text:
                out.append(("instagram", m["sender"]["id"], "", text, msg.get("mid") or ""))
    return out


def seen_before(con, mid):
    if not mid:
        return False
    try:
        con.execute("INSERT INTO assistant_seen(id,at) VALUES(?,?)", (mid, time.time()))
        con.commit()
        return False
    except Exception:
        return True


def handle_incoming(channel, user, name, text, mid=""):
    con = _db()
    try:
        if seen_before(con, mid):
            return
        cid = chat_id(channel, user)
        with _chat_lock(cid):
            chat = doc(con, "chats", cid) or {"id": cid, "channel": channel, "user": user,
                                               "phone": ten(user) if channel == "whatsapp" else "", "name": name}
            if name and not chat.get("name"):
                chat["name"] = name
            add_message(chat, "patient", text[:2000])
            put(con, "chats", chat)
            cfg = config(con)
            if not cfg["on"] or chat.get("paused"):
                return
            # Messages that arrive together are answered together.
            time.sleep(float(os.environ.get("CLINIC_ASSISTANT_WAIT", "2")))
            chat = doc(con, "chats", cid)
            try:
                reply, did = answer(con, chat)
            except RuntimeError as e:
                log("could not answer %s: %s" % (cid, e))
                chat["needsStaff"] = True
                chat["staffReason"] = "The assistant is not working: %s" % e
                put(con, "chats", chat)
                return
            fresh = doc(con, "chats", cid) or chat
            for k in ("phone", "name", "needsStaff", "staffReason"):
                if chat.get(k) is not None:
                    fresh[k] = chat[k]
            if reply:
                try:
                    send_text(con, channel, user, reply)
                    add_message(fresh, "assistant", reply)
                except RuntimeError as e:
                    log("send failed %s: %s" % (cid, e))
                    fresh["needsStaff"] = True
                    fresh["staffReason"] = "Reply could not be sent: %s" % e
            if did:
                fresh["lastAction"] = ", ".join(did)
            put(con, "chats", fresh)
    finally:
        con.close()


def try_out(con, history_msgs):
    """Practice conversation from the app: nothing is booked or sent."""
    chat = {"id": "practice", "channel": "whatsapp", "user": "910000000000", "phone": "", "name": "Practice patient",
            "messages": [{"at": 0, "from": m.get("from") if m.get("from") in ("patient", "assistant") else "patient",
                          "text": str(m.get("text") or "")[:2000]} for m in history_msgs[-30:]]}
    reply, did = answer(con, chat, dry=True)
    return {"reply": reply, "did": did, "needsStaff": bool(chat.get("needsStaff"))}


def staff_reply(con, cid, text, by):
    chat = doc(con, "chats", cid)
    if not chat:
        raise RuntimeError("No such conversation")
    if chat["channel"] == "whatsapp" and not in_window(chat):
        raise RuntimeError("WhatsApp only allows replies within 24 hours of the patient's last message. Call or use the WhatsApp app.")
    send_text(con, chat["channel"], chat["user"], text)
    add_message(chat, "staff", text, by)
    chat["needsStaff"] = False
    chat["unread"] = 0
    put(con, "chats", chat, by)
    return chat


# ── Cancelled slots → waiting list ──────────────────────────────────────────
def slot_freed(appt, skip=None):
    """A slot opened up: offer it to the first suitable person on the waiting list."""
    con = _db()
    try:
        cfg = config(con)
        if not cfg["on"]:
            return
        date, tm, clinic = appt.get("date"), appt.get("time"), appt.get("clinic")
        if not date or hm(tm) is None or date < now_ist().date().isoformat():
            return
        tm = hhmm(hm(tm))
        if tm not in free_slots(con, cfg, clinic, date):
            return
        wl = sorted([w for w in docs(con, "waitlist") if w.get("status") == "waiting" and w.get("clinic") == clinic
                     and (w.get("from") or "") <= date <= (w.get("to") or "") and w["id"] != skip
                     and not w.get("tried", {}).get(date + " " + tm)],
                    key=lambda w: w.get("added") or "")
        for w in wl:
            until = time.time() + float(cfg["offerHours"] or 2) * 3600
            text = ("Good news %s! A slot has opened at Handral Dentistry (%s) on %s at %s. "
                    "Reply YES to book it. We will hold it for you until %s.") % (
                w.get("name") or "", SHORT.get(clinic, clinic), nice_date(date), nice_time(tm),
                datetime.fromtimestamp(until, IST).strftime("%I:%M %p").lstrip("0"))
            w.setdefault("tried", {})[date + " " + tm] = True
            if w.get("channel") == "instagram":
                chat = doc(con, "chats", chat_id("instagram", w.get("user")))
                ok, why = False, "outside Instagram's 24-hour window"
                if chat and in_window(chat):
                    try:
                        send_text(con, "instagram", w["user"], text)
                        add_message(chat, "assistant", text)
                        put(con, "chats", chat)
                        ok = True
                    except RuntimeError as e:
                        why = str(e)
            else:
                ok, why = notify_patient(con, w.get("phone"), text, cfg["offerTemplate"],
                                         [w.get("name") or "", nice_date(date), nice_time(tm), SHORT.get(clinic, clinic)], cfg)
            if ok:
                w["status"] = "offered"
                w["offer"] = {"date": date, "time": tm, "clinic": clinic, "until": until}
                put(con, "waitlist", w)
                return
            log("could not offer slot to %s: %s" % (w["id"], why))
            put(con, "waitlist", w)
    except Exception as e:
        log("slot_freed failed: %r" % (e,))
    finally:
        con.close()


def appointment_changed(old, new):
    """Called by server.py after the app saves an appointment."""
    was = (old or {}).get("status")
    if new is None:
        if old and was != "cancelled":
            threading.Thread(target=slot_freed, args=(old,), daemon=True).start()
        return
    if new.get("status") == "cancelled" and was != "cancelled":
        threading.Thread(target=slot_freed, args=(new,), daemon=True).start()
    elif old and was != "cancelled" and (old.get("date"), old.get("time")) != (new.get("date"), new.get("time")):
        threading.Thread(target=slot_freed, args=(old,), daemon=True).start()


# ── Reminders and expired offers ────────────────────────────────────────────
def send_reminders(con, cfg, now=None):
    now = now or now_ist()
    if not cfg["remind"] or now.hour * 60 + now.minute < hm_or(cfg["remindAt"], 1080):
        return 0
    tomorrow = (now.date() + timedelta(days=1)).isoformat()
    today = now.date().isoformat()
    cs = clinic_settings(con)
    n = 0
    for a in docs(con, "appointments"):
        if a.get("date") != tomorrow or a.get("status") in ("cancelled", "done", "noshow") or a.get("reminderSent") or len(ten(a.get("phone"))) != 10:
            continue
        if a.get("reminderTried") == today:
            continue
        text = ("Hello %s, this is a reminder of your appointment at %s (%s) tomorrow, %s at %s%s. "
                "Please reply YES to confirm, or tell us if you need to change or cancel it.") % (
            a.get("name") or "", cs.get("name") or "Handral Dentistry", SHORT.get(a.get("clinic"), a.get("clinic") or ""),
            nice_date(a["date"]), nice_time(a.get("time")) or "your booked time",
            (" with " + a["doctor"]) if a.get("doctor") else "")
        ok, why = notify_patient(con, a["phone"], text, cfg["remindTemplate"],
                                 [a.get("name") or "", nice_date(a["date"]), nice_time(a.get("time")) or "-",
                                  SHORT.get(a.get("clinic"), a.get("clinic") or "")], cfg)
        if ok:
            a["reminderSent"] = today
            a["reminderBy"] = "assistant"
            n += 1
        else:
            a["reminderTried"] = today   # staff still see it under "Remind tomorrow's patients"
            log("reminder not sent for %s: %s" % (a["id"], why))
        put(con, "appointments", a)
    return n


def expire_offers(con):
    for w in docs(con, "waitlist"):
        of = w.get("offer") or {}
        if w.get("status") == "offered" and of.get("until", 0) <= time.time():
            w["status"] = "waiting"
            w.pop("offer", None)
            put(con, "waitlist", w)
            threading.Thread(target=slot_freed, args=(of,), kwargs={"skip": w["id"]}, daemon=True).start()


each_tick = []   # more to do on every round: functions that take a connection


def loop():
    while True:
        con = None
        try:
            con = _db()
            cfg = config(con)
            if cfg["on"]:
                expire_offers(con)
                send_reminders(con, cfg)
            for fn in each_tick:
                fn(con)
            con.execute("DELETE FROM assistant_seen WHERE at<?", (time.time() - 7 * 86400,))
            con.commit()
        except Exception as e:
            log("loop: %r" % (e,))
        finally:
            if con is not None:
                con.close()
        time.sleep(float(os.environ.get("CLINIC_ASSISTANT_TICK", "120")))


def start():
    threading.Thread(target=loop, daemon=True).start()
