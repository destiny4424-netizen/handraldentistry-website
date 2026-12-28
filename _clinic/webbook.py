"""Automatic reply to appointment requests from the website: the patient sees the clinic's free times at once,
picks one, and it is booked in the clinic app. The doctor's phone gets a notification (push.py).

The browser that sent the request gets a key for it (30 minutes). With it, one appointment can be booked.
"""
import hashlib
import secrets
import time
from datetime import timedelta

import assistant as A

KEY_MINUTES = 30
MAX_DAYS = 10            # days offered
PER_PHONE = 2            # coming website bookings one number may have
PER_DAY = 40             # website bookings in 24 hours; more looks like spam, so staff phone instead

SCHEMA = """
CREATE TABLE IF NOT EXISTS web_keys(
  hash TEXT PRIMARY KEY, req TEXT NOT NULL, created REAL NOT NULL, used INTEGER NOT NULL DEFAULT 0, told INTEGER NOT NULL DEFAULT 0);
"""


class Refused(Exception):
    pass


def _hash(key):
    return hashlib.sha256(str(key).encode()).hexdigest()


def is_on(cfg):
    return bool(cfg.get("webBook", True)) and A.now_ist().date().isoformat() >= str(cfg.get("webFrom") or "")


def days(con, cfg, clinic):
    """[{date, label, times: [{t, label}]}] for the coming days that have free times."""
    out, d0, appts, wl = [], A.now_ist().date(), A.docs(con, "appointments"), A.docs(con, "waitlist")
    for i in range(int(cfg["daysAhead"]) + 1):
        d = (d0 + timedelta(days=i)).isoformat()
        s = A.free_slots(con, cfg, clinic, d, appts, wl)
        if s:
            out.append({"date": d, "label": "Today" if i == 0 else "Tomorrow" if i == 1 else A.nice_date(d),
                        "times": [{"t": t, "label": A.nice_time(t)} for t in s]})
            if len(out) >= MAX_DAYS:
                break
    return out


def offer(con, req):
    """The automatic reply for a new request: {key, days}, or {} when the staff should call instead."""
    cfg = A.config(con)
    key = secrets.token_urlsafe(24)
    con.execute("INSERT INTO web_keys(hash,req,created) VALUES(?,?,?)", (_hash(key), req["id"], time.time()))
    con.commit()
    if not is_on(cfg) or not req.get("clinic"):
        return {}
    web = [a for a in A.docs(con, "appointments") if a.get("source") == "website" and a.get("status") != "cancelled"]
    today = A.now_ist().date().isoformat()
    if sum(1 for a in web if a.get("phone") == req["phone"] and a.get("date", "") >= today) >= PER_PHONE \
            or sum(1 for a in web if a.get("webAt", 0) > time.time() - 86400) >= PER_DAY:
        return {}
    d = days(con, cfg, req["clinic"])
    return {"key": key, "days": d} if d else {}


def _patient(con, name, phone):
    """The patient's file: same number and same first name (a family may share one phone)."""
    first = lambda n: (str(n or "").lower().replace(".", " ").split() or [""])[0]
    same = [p for p in A.docs(con, "patients") if A.ten(p.get("phone")) == phone and first(p.get("name")) == first(name)]
    return same[0]["id"] if len(same) == 1 else ""


def confirm(con, key, date, tm):
    """Book the time the patient picked. Returns (appointment, None) or (None, fresh days) if it has just gone."""
    with A._lock:   # two patients tapping the same time: only the first gets it
        k = con.execute("SELECT * FROM web_keys WHERE hash=?", (_hash(key),)).fetchone()
        req = k and A.doc(con, "requests", k["req"])
        if not req or k["used"] or k["created"] < time.time() - KEY_MINUTES * 60 or req.get("status") != "new":
            raise Refused("This page is too old to book from. Please send the form again, or call us.")
        cfg = A.config(con)
        if not is_on(cfg):
            raise Refused("Our team will call you to confirm the time.")
        if tm not in A.free_slots(con, cfg, req["clinic"], date):
            return None, days(con, cfg, req["clinic"])
        a = A.put(con, "appointments", {
            "patientId": _patient(con, req["name"], req["phone"]), "name": req["name"], "phone": req["phone"], "date": date, "time": tm,
            "treatment": req.get("treatment", ""), "doctor": cfg["doctor"], "clinic": req["clinic"], "status": "booked",
            "source": "website", "webAt": time.time(), "webNew": True, "notes": req.get("message", "")}, by="Website")
        req.update(status="booked", apptId=a["id"])
        A.put(con, "requests", req, by="Website")
        con.execute("UPDATE web_keys SET used=1, told=1 WHERE hash=?", (k["hash"],))
        con.commit()
        return a, None


def told_text(a):
    return "Confirmed: %s, %s %s" % (a["name"], A.nice_date(a["date"]), A.nice_time(a["time"])), "\n".join(x for x in (
        " · ".join(y for y in (A.SHORT.get(a["clinic"], ""), a.get("treatment")) if y), "Phone " + a["phone"], a.get("notes")) if x)


def left_waiting(con):
    """Requests whose patient did not pick a time: tell the doctor once, so that someone calls."""
    out = []
    for k in con.execute("SELECT * FROM web_keys WHERE told=0 AND created<?", (time.time() - 10 * 60,)).fetchall():
        con.execute("UPDATE web_keys SET told=1 WHERE hash=?", (k["hash"],))
        r = A.doc(con, "requests", k["req"])
        if r and r.get("status") == "new":
            out.append(("Please call: " + r["name"], "\n".join(x for x in (
                "Asked for an appointment on the website but has no time yet.",
                " · ".join(y for y in (A.SHORT.get(r.get("clinic"), ""), r.get("treatment")) if y), "Phone " + r["phone"]) if x)))
    con.execute("DELETE FROM web_keys WHERE created<?", (time.time() - 7 * 86400,))
    con.commit()
    return out
