#!/usr/bin/env python3
"""Handral Clinic cloud server.

Keeps the clinic app's data (patients, appointments, bills, attendance and so on)
in one SQLite database on the droplet so every tablet, phone and laptop sees the
same records. Standard library only; runs behind Caddy, which adds HTTPS.

The app at https://handraldentistry.com/clinic/ talks to it with:
  POST /api/login            {username, password}            -> {token, user}
  POST /api/logout
  POST /api/face/login-options, /api/face/login         sign in with Face ID / fingerprint (faceid.py)
  POST /api/face/register-options, /api/face/register   turn it on (signed in, or with a one-time link)
  GET  /api/face, POST /api/face/remove                 my phones / remove one
  POST /api/face/link        one-time set-up link for a login (doctor)
  GET  /api/me
  GET  /api/changes?since=N  records changed after revision N
  POST /api/save             {changes: [{col, id, data, deleted}]}
  GET/POST /api/users        staff logins (admin only for changes)
  POST /api/files            upload a photo (raw body) -> {id}
  GET  /api/files/<id>       download it
  GET/POST /api/ai-key       set the Anthropic key (admin; never sent back)
  POST /api/ai/read          read a photo of a register page with Claude
  POST /api/public/request   appointment request from the public website (no login) -> free times (webbook.py)
  POST /api/public/confirm   the patient picks one of them: booked
  GET/POST /api/push         notifications on this phone (push.py); POST /api/push/test, /api/push/remove

Patient assistant (assistant.py): answers patients on WhatsApp and Instagram, books, reminds,
offers cancelled slots to the waiting list:
  GET/POST /api/meta/webhook  Meta's webhook (verify token / signed messages; no login)
  GET  /api/assistant         what is connected (+ webhook verify token for the doctor)
  POST /api/assistant/keys    save the WhatsApp / Instagram / Meta app keys (doctor; never sent back)
  POST /api/assistant/try     practice conversation (nothing booked or sent)
  POST /api/assistant/reply   staff reply to a patient's conversation
  GET  /healthz

Ortho Assess (https://destiny4424-netizen.github.io/ortho-assess/) syncs its cases with the
same logins; each login sees only its own cases (kept in ortho.db next to clinic.db):
  GET/POST /api/ortho/cases         cases changed after a revision / save cases
  GET  /api/ortho/blobs             keys of the photos, scans and X-rays already stored
  GET/POST /api/ortho/blob?k=       download / upload one (uploaded in pieces of up to 8 MB)
  POST /api/ortho/blobs/delete      remove files of deleted cases
  POST /api/ortho/inbox-key         make this login's inbox key (for the iPhone share shortcut)
  POST /api/ortho/inbox             a report PDF from the share shortcut (Bearer <inbox key>)
  GET  /api/ortho/inbox(/file?id=)  waiting reports / download one; POST /api/ortho/inbox/done
  GET/POST /api/ortho/mail          report PDFs emailed to yourself are assessed by Claude and answered
                                    with a report (ortho_mail.py; Gmail app password; doctor's login)

Handral Lab (https://handraldentistry.com/lab/) tracks cases sent to dental labs, with the same
logins and its own records (lab.db next to clinic.db), shared by everyone who signs in:
  GET  /api/lab/changes?since=N     records changed after revision N
  POST /api/lab/save                {changes: [{col, id, data, deleted}]}
  GET  /api/lab/me                  who is signed in (login or private link)
  GET/POST /api/lab/links           private links: list / make one {name} -> {key} (doctor)
  POST /api/lab/links/cancel        {id} (doctor)
A private link signs a device in to Handral Lab only: its key is refused everywhere else.

Settings (environment):
  CLINIC_LAB_DB   Handral Lab database (default lab.db next to CLINIC_DB)
  CLINIC_DB       database file   (default ./clinic.db)
  CLINIC_ORTHO_DB Ortho Assess database (default ortho.db next to CLINIC_DB)
  CLINIC_HOST     listen address  (default 127.0.0.1)
  CLINIC_PORT     listen port     (default 3030)
  CLINIC_ORIGINS  comma-separated web origins allowed to call the API
  CLINIC_ADMIN_PASSWORD  if set and there are no users yet, creates the login
                  "doctor" with this password (the installer does this)
"""
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import assistant  # noqa: E402
import faceid  # noqa: E402
import push  # noqa: E402
import webbook  # noqa: E402

DB_PATH = os.environ.get("CLINIC_DB", os.path.join(os.path.dirname(os.path.abspath(__file__)), "clinic.db"))
HOST = os.environ.get("CLINIC_HOST", "127.0.0.1")
PORT = int(os.environ.get("CLINIC_PORT", "3030"))
ORIGINS = {o.strip().rstrip("/") for o in os.environ.get(
    "CLINIC_ORIGINS", "https://handraldentistry.com,https://www.handraldentistry.com").split(",") if o.strip()}

COLLECTIONS = {
    "patients", "appointments", "invoices", "payments", "transactions", "attendance",
    "staff", "consultants", "consultcases", "photos", "settings", "requests",
    "chats", "waitlist",
    "labcases",  # no longer in the clinic app: still accepted from devices with unsent ones, then moved to Handral Lab
}
CHAT_FIELDS = ("paused", "needsStaff", "staffReason", "unread", "name", "updatedAt", "updatedBy")
MAX_BODY = 25 * 1024 * 1024
MAX_FILE = 15 * 1024 * 1024
SESSION_DAYS = 120
AI_MODEL = os.environ.get("CLINIC_AI_MODEL", "claude-sonnet-5-5")

FACE_ORIGINS = frozenset(ORIGINS)  # Face ID works only on the clinic app's own address

_lock = threading.RLock()
_fails = {}  # ip -> [timestamps of failed logins]
_bookings = {}  # ip -> [timestamps of website booking requests]


# ── Database ────────────────────────────────────────────────────────────────
def db():
    con = sqlite3.connect(DB_PATH, timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA foreign_keys=ON")
    return con


def init_db():
    con = db()
    con.executescript("""
    CREATE TABLE IF NOT EXISTS users(
      id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL COLLATE NOCASE,
      name TEXT NOT NULL, role TEXT NOT NULL DEFAULT 'staff', pw TEXT NOT NULL,
      active INTEGER NOT NULL DEFAULT 1, created REAL NOT NULL);
    CREATE TABLE IF NOT EXISTS sessions(
      token TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
      created REAL NOT NULL, seen REAL NOT NULL, agent TEXT);
    CREATE TABLE IF NOT EXISTS docs(
      col TEXT NOT NULL, id TEXT NOT NULL, data TEXT, deleted INTEGER NOT NULL DEFAULT 0,
      rev INTEGER NOT NULL, updated REAL NOT NULL, updated_by TEXT,
      PRIMARY KEY(col, id));
    CREATE INDEX IF NOT EXISTS docs_rev ON docs(rev);
    CREATE TABLE IF NOT EXISTS history(
      rev INTEGER PRIMARY KEY, col TEXT, id TEXT, data TEXT, deleted INTEGER,
      at REAL, by TEXT);
    CREATE TABLE IF NOT EXISTS files(
      id TEXT PRIMARY KEY, mime TEXT NOT NULL, body BLOB NOT NULL, size INTEGER,
      created REAL NOT NULL, by TEXT);
    CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
    """ + faceid.SCHEMA + push.SCHEMA + webbook.SCHEMA)
    pw = os.environ.get("CLINIC_ADMIN_PASSWORD", "")
    if pw and not con.execute("SELECT 1 FROM users LIMIT 1").fetchone():
        con.execute("INSERT INTO users(username,name,role,pw,created) VALUES(?,?,?,?,?)",
                    ("doctor", "Dr. RAVICHANDRA K HANDRAL", "admin", hash_pw(pw), time.time()))
    con.commit()
    con.close()


def meta_get(con, k, default=None):
    r = con.execute("SELECT v FROM meta WHERE k=?", (k,)).fetchone()
    return r["v"] if r else default


def meta_set(con, k, v):
    con.execute("INSERT INTO meta(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, v))


def hash_pw(pw):
    salt = secrets.token_bytes(16)
    h = hashlib.pbkdf2_hmac("sha256", pw.encode(), salt, 240000)
    return "pbkdf2$240000$" + base64.b64encode(salt).decode() + "$" + base64.b64encode(h).decode()


def check_pw(pw, stored):
    try:
        _, n, salt, h = stored.split("$")
        got = hashlib.pbkdf2_hmac("sha256", pw.encode(), base64.b64decode(salt), int(n))
        return hmac.compare_digest(got, base64.b64decode(h))
    except Exception:
        return False


def token_key(tok):
    return hashlib.sha256(tok.encode()).hexdigest()


def user_public(u):
    return {"id": u["id"], "username": u["username"], "name": u["name"], "role": u["role"],
            "active": bool(u["active"])}


# ── HTTP ────────────────────────────────────────────────────────────────────
class ApiError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


class Handler(BaseHTTPRequestHandler):
    server_version = "HandralClinic"
    sys_version = ""
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        # Paths and status only; never request bodies (patient data).
        sys.stderr.write("%s %s\n" % (self.address_string(), fmt % args))

    def client_ip(self):
        return (self.headers.get("X-Forwarded-For") or self.client_address[0]).split(",")[0].strip()

    # CORS: the app is served from handraldentistry.com; the API lives on its own address.
    def cors(self):
        origin = (self.headers.get("Origin") or "").rstrip("/")
        if origin and (origin in ORIGINS or "*" in ORIGINS):
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Max-Age", "86400")

    def send_json(self, status, obj):
        body = json.dumps(obj, separators=(",", ":")).encode()
        self.send_response(status)
        self.cors()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def read_body(self, limit=MAX_BODY):
        n = int(self.headers.get("Content-Length") or 0)
        if n > limit:
            raise ApiError(413, "Too large")
        return self.rfile.read(n) if n else b""

    def read_json(self):
        raw = self.read_body()
        try:
            return json.loads(raw or b"{}")
        except ValueError:
            raise ApiError(400, "Bad JSON")

    def auth(self, con, admin=False):
        h = self.headers.get("Authorization", "")
        tok = h[7:] if h.startswith("Bearer ") else ""
        if not tok:
            raise ApiError(401, "Please sign in")
        r = con.execute(
            "SELECT u.*, s.seen FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token=?",
            (token_key(tok),)).fetchone()
        if not r or not r["active"] or r["seen"] < time.time() - SESSION_DAYS * 86400:
            raise ApiError(401, "Please sign in again")
        if r["seen"] < time.time() - 300:
            con.execute("UPDATE sessions SET seen=? WHERE token=?", (time.time(), token_key(tok)))
            con.commit()
        if admin and r["role"] != "admin":
            raise ApiError(403, "Only the doctor's login can do this")
        return r

    def do_OPTIONS(self):
        self.send_response(204)
        self.cors()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        self.route("GET")

    def do_POST(self):
        self.route("POST")

    def route(self, method):
        url = urlparse(self.path)
        path = url.path.rstrip("/") or "/"
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        con = None
        try:
            if path == "/healthz":
                return self.send_json(200, {"ok": True})
            if path == "/" and method == "GET":
                return self.send_json(200, {"app": "Handral Clinic server", "ok": True})
            con = db()
            fn = ROUTES.get((method, path))
            if fn:
                return fn(self, con, q)
            m = re.fullmatch(r"/api/files/([A-Za-z0-9_-]{8,64})", path)
            if m and method == "GET":
                return get_file(self, con, m.group(1))
            raise ApiError(404, "Not found")
        except ApiError as e:
            self.send_json(e.status, {"error": e.message})
        except Exception as e:  # pragma: no cover
            sys.stderr.write("error %s: %r\n" % (path, e))
            self.send_json(500, {"error": "Server error"})
        finally:
            if con is not None:
                con.close()


# ── Handlers ────────────────────────────────────────────────────────────────
def check_tries(ip):
    now = time.time()
    with _lock:
        recent = [t for t in _fails.get(ip, []) if t > now - 900]
        _fails[ip] = recent
    if len(recent) >= 10:
        raise ApiError(429, "Too many wrong tries. Wait 15 minutes and try again.")


def wrong_try(ip):
    with _lock:
        _fails.setdefault(ip, []).append(time.time())
    time.sleep(0.5)


def new_session(h, con, u):
    tok, now = secrets.token_urlsafe(32), time.time()
    con.execute("INSERT INTO sessions(token,user_id,created,seen,agent) VALUES(?,?,?,?,?)",
                (token_key(tok), u["id"], now, now, (h.headers.get("User-Agent") or "")[:200]))
    con.commit()
    return {"token": tok, "user": user_public(u)}


def login(h, con, q):
    ip = h.client_ip()
    check_tries(ip)
    b = h.read_json()
    u = con.execute("SELECT * FROM users WHERE username=?", ((b.get("username") or "").strip(),)).fetchone()
    if not u or not u["active"] or not check_pw(b.get("password") or "", u["pw"]):
        wrong_try(ip)
        raise ApiError(401, "Wrong username or password")
    h.send_json(200, new_session(h, con, u))


# Face ID (faceid.py). Refusals are 400, never 401: the app signs out on 401.
def face_site(h):
    """(rp id, origin) of the page asking."""
    origin = (h.headers.get("Origin") or "").rstrip("/")
    if origin not in FACE_ORIGINS:
        raise ApiError(400, "Open the clinic app at handraldentistry.com/clinic to use Face ID")
    if not faceid.available():
        raise ApiError(503, "Face ID is still being installed on the clinic server. Try again in 10 minutes.")
    return re.sub(r"^www\.", "", urlparse(origin).hostname or ""), origin


def face_who(h, con, b):
    """Who is turning Face ID on: the holder of a one-time link, or whoever is signed in."""
    if not b.get("link"):
        return h.auth(con)
    check_tries(h.client_ip())
    try:
        return faceid.link_user(con, b["link"])
    except faceid.FaceError as e:
        wrong_try(h.client_ip())
        raise ApiError(400, str(e))


def face_register_options(h, con, q):
    b = h.read_json()
    rp, _ = face_site(h)
    u = face_who(h, con, b)
    h.send_json(200, {"options": faceid.register_options(con, u, rp), "name": u["name"]})


def face_register(h, con, q):
    b = h.read_json()
    rp, origin = face_site(h)
    u = face_who(h, con, b)
    try:
        faceid.register(con, u, b, rp, origin)
    except faceid.FaceError as e:
        con.rollback()
        raise ApiError(400, str(e))
    if not b.get("link"):
        con.commit()
        return h.send_json(200, {"ok": True})
    # Works once, even if opened on two phones at the same moment
    if not con.execute("DELETE FROM face_links WHERE hash=?", (faceid._hash(b["link"]),)).rowcount:
        con.rollback()
        raise ApiError(400, "This link has already been used. Ask the doctor for a new one.")
    h.send_json(200, new_session(h, con, u))


def face_login_options(h, con, q):
    h.read_json()
    h.send_json(200, {"options": faceid.login_options(face_site(h)[0])})


def face_login(h, con, q):
    b = h.read_json()
    rp, origin = face_site(h)
    check_tries(h.client_ip())
    try:
        u = faceid.check_login(con, b, rp, origin)
    except faceid.FaceError as e:
        con.rollback()
        wrong_try(h.client_ip())
        raise ApiError(400, str(e))
    h.send_json(200, new_session(h, con, u))


def face_list(h, con, q):
    h.send_json(200, {"devices": faceid.devices(con, h.auth(con)["id"])})


def face_remove(h, con, q):
    """Remove one of my phones. Every other phone signed in with this login is signed out too."""
    u = h.auth(con)
    b = h.read_json()
    if con.execute("DELETE FROM passkeys WHERE id=? AND user_id=?", (str(b.get("id")), u["id"])).rowcount:
        con.execute("DELETE FROM sessions WHERE user_id=? AND token<>?",
                    (u["id"], token_key(h.headers.get("Authorization", "")[7:])))
    con.commit()
    face_list(h, con, q)


def face_link(h, con, q):
    h.auth(con, admin=True)
    try:
        uid = int(h.read_json().get("id") or 0)
    except (TypeError, ValueError):
        uid = 0
    r = con.execute("SELECT * FROM users WHERE id=? AND active=1", (uid,)).fetchone()
    if not r:
        raise ApiError(404, "No such login")
    h.send_json(200, {"key": faceid.make_link(con, r["id"]), "name": r["name"], "hours": faceid.LINK_HOURS})


def logout(h, con, q):
    auth = h.headers.get("Authorization", "")
    if auth.startswith("Bearer "):
        con.execute("DELETE FROM sessions WHERE token=?", (token_key(auth[7:]),))
        con.commit()
    h.send_json(200, {"ok": True})


def me(h, con, q):
    u = h.auth(con)
    h.send_json(200, {"user": user_public(u), "ai": bool(meta_get(con, "anthropic_key"))})


def changes(h, con, q):
    h.auth(con)
    try:
        since = int(q.get("since") or 0)
    except ValueError:
        since = 0
    limit = 3000
    rows = con.execute(
        "SELECT col,id,data,deleted,rev,updated,updated_by FROM docs WHERE rev>? ORDER BY rev LIMIT ?",
        (since, limit + 1)).fetchall()
    more = len(rows) > limit
    rows = rows[:limit]
    out = []
    for r in rows:
        out.append({"col": r["col"], "id": r["id"], "rev": r["rev"], "deleted": bool(r["deleted"]),
                    "data": None if r["deleted"] else json.loads(r["data"]),
                    "updated": r["updated"], "by": r["updated_by"]})
    # Only advance to revisions actually sent, so a write landing mid-read is never skipped.
    h.send_json(200, {"docs": out, "rev": rows[-1]["rev"] if rows else since, "more": more})


def save(h, con, q):
    u = h.auth(con)
    b = h.read_json()
    items = b.get("changes")
    if not isinstance(items, list) or len(items) > 2000:
        raise ApiError(400, "Bad changes")
    now = time.time()
    saved = []
    changed_appts = []
    with _lock:
        cur = con.execute("SELECT COALESCE(MAX(rev),0) FROM docs").fetchone()[0]
        for c in items:
            col, did = c.get("col"), str(c.get("id") or "")
            if col not in COLLECTIONS or not did or len(did) > 100:
                raise ApiError(400, "Bad record")
            if col == "settings" and u["role"] != "admin" and did != "ui":
                raise ApiError(403, "Only the doctor's login can change settings")
            deleted = bool(c.get("deleted"))
            data = None if deleted else c.get("data")
            if not deleted and not isinstance(data, dict):
                raise ApiError(400, "Bad record")
            if data is not None:
                data["id"] = did
            if col == "appointments":
                r = con.execute("SELECT data FROM docs WHERE col='appointments' AND id=? AND deleted=0", (did,)).fetchone()
                changed_appts.append((json.loads(r[0]) if r else None, data))
            if col == "chats" and data is not None:
                # The messages belong to the server (patients can write at any moment); the app
                # only changes these fields, so a stale copy from a device never loses a message.
                r = con.execute("SELECT data FROM docs WHERE col='chats' AND id=? AND deleted=0", (did,)).fetchone()
                if r:
                    cur_chat = json.loads(r[0])
                    cur_chat.update({k: data[k] for k in CHAT_FIELDS if k in data})
                    data = cur_chat
            cur += 1
            js = None if data is None else json.dumps(data, separators=(",", ":"))
            con.execute(
                "INSERT INTO docs(col,id,data,deleted,rev,updated,updated_by) VALUES(?,?,?,?,?,?,?) "
                "ON CONFLICT(col,id) DO UPDATE SET data=excluded.data, deleted=excluded.deleted, "
                "rev=excluded.rev, updated=excluded.updated, updated_by=excluded.updated_by",
                (col, did, js, int(deleted), cur, now, u["name"]))
            con.execute("INSERT INTO history(rev,col,id,data,deleted,at,by) VALUES(?,?,?,?,?,?,?)",
                        (cur, col, did, js, int(deleted), now, u["name"]))
            saved.append({"col": col, "id": did, "rev": cur})
        con.commit()
    if any(x["col"] == "labcases" for x in saved):
        move_lab_cases()
    for old, new in changed_appts:
        try:
            assistant.appointment_changed(old, new)
        except Exception as e:  # never let the assistant break saving
            sys.stderr.write("assistant hook: %r\n" % (e,))
    h.send_json(200, {"saved": saved, "rev": cur})


def users_list(h, con, q):
    h.auth(con)
    rows = con.execute("SELECT * FROM users ORDER BY role, name").fetchall()
    h.send_json(200, {"users": [user_public(r) for r in rows]})


def users_save(h, con, q):
    u = h.auth(con)
    b = h.read_json()
    uid = b.get("id")
    # Anyone may change their own password; everything else is for the admin.
    if uid and int(uid) == u["id"] and set(b) <= {"id", "password", "old_password"}:
        if not check_pw(b.get("old_password") or "", u["pw"]):
            raise ApiError(400, "Current password is wrong")
        set_password(con, u["id"], b.get("password") or "")
        con.commit()
        return h.send_json(200, {"ok": True})
    if u["role"] != "admin":
        raise ApiError(403, "Only the doctor's login can manage logins")
    name = (b.get("name") or "").strip()
    username = re.sub(r"\s+", "", (b.get("username") or "").strip().lower())
    role = "admin" if b.get("role") == "admin" else "staff"
    if uid:
        r = con.execute("SELECT * FROM users WHERE id=?", (int(uid),)).fetchone()
        if not r:
            raise ApiError(404, "No such login")
        active = 1 if b.get("active", True) else 0
        if r["id"] == u["id"] and (not active or role != "admin"):
            raise ApiError(400, "You can't remove your own doctor access")
        con.execute("UPDATE users SET name=?, role=?, active=? WHERE id=?",
                    (name or r["name"], role, active, r["id"]))
        if not active:
            for t in ("sessions", "passkeys", "face_links", "push_subs"):
                con.execute("DELETE FROM %s WHERE user_id=?" % t, (r["id"],))
        if b.get("password"):
            set_password(con, r["id"], b["password"])
    else:
        if not name or not re.fullmatch(r"[a-z0-9._-]{3,30}", username):
            raise ApiError(400, "Give a name and a username of 3-30 letters or numbers")
        if con.execute("SELECT 1 FROM users WHERE username=?", (username,)).fetchone():
            raise ApiError(400, "That username is taken")
        pw = b.get("password") or secrets.token_urlsafe(24)  # none given: Face ID only
        if len(pw) < 6:
            raise ApiError(400, "Password must be at least 6 characters")
        con.execute("INSERT INTO users(username,name,role,pw,created) VALUES(?,?,?,?,?)",
                    (username, name, role, hash_pw(pw), time.time()))
    con.commit()
    users_list(h, con, q)


def set_password(con, uid, pw):
    if len(pw) < 6:
        raise ApiError(400, "Password must be at least 6 characters")
    con.execute("UPDATE users SET pw=? WHERE id=?", (hash_pw(pw), uid))


def upload_file(h, con, q):
    u = h.auth(con)
    mime = (h.headers.get("Content-Type") or "").split(";")[0].strip().lower()
    if not re.fullmatch(r"(image/(jpeg|png|webp|heic|heif|gif)|application/pdf)", mime):
        raise ApiError(415, "Only photos and PDFs can be uploaded")
    body = h.read_body(MAX_FILE)
    if not body:
        raise ApiError(400, "Empty file")
    fid = secrets.token_urlsafe(18)
    con.execute("INSERT INTO files(id,mime,body,size,created,by) VALUES(?,?,?,?,?,?)",
                (fid, mime, body, len(body), time.time(), u["name"]))
    con.commit()
    h.send_json(200, {"id": fid})


def get_file(h, con, fid):
    h.auth(con)
    r = con.execute("SELECT mime, body FROM files WHERE id=?", (fid,)).fetchone()
    if not r:
        raise ApiError(404, "Not found")
    h.send_response(200)
    h.cors()
    h.send_header("Content-Type", r["mime"])
    h.send_header("Cache-Control", "private, max-age=31536000, immutable")
    h.send_header("Content-Length", str(len(r["body"])))
    h.end_headers()
    h.wfile.write(r["body"])


def ai_key(h, con, q):
    if h.command == "GET":
        h.auth(con)
        return h.send_json(200, {"set": bool(meta_get(con, "anthropic_key"))})
    h.auth(con, admin=True)
    key = (h.read_json().get("key") or "").strip()
    if key and not key.startswith("sk-ant-"):
        raise ApiError(400, "That doesn't look like an Anthropic key (it starts with sk-ant-)")
    meta_set(con, "anthropic_key", key)
    con.commit()
    h.send_json(200, {"set": bool(key)})


AI_PROMPT = """You are reading a photo of a page from an Indian dental clinic's handwritten register or appointment book.
Today is {today}. Known patients: {names}.
Extract EVERY entry you can see. Return ONLY a JSON array (no markdown), one object per entry with:
 "name" (string), "phone" (digits or null), "age" (number or null), "gender" ("M"/"F"/null),
 "address" (village, town or area, or null), "treatment" (dental procedure or complaint, or null), "amount" (rupees paid that day, number or null),
 "total" (full charge for the treatment, number or null), "due" (balance still to be paid, as written, number or null),
 "payMode" ("Cash"/"UPI"/"Card"/null), "date" (YYYY-MM-DD or null), "time" (HH:MM 24h or null),
 "notes" (anything else, or null), "match" (exact name from Known patients if this is the same person, else null).
The photo may be sideways or upside down: read it the right way up. Ignore faint mirror writing showing through from the other
side of the paper. One patient often takes two or three lines: the name (after a serial number such as "1)", which is not part of
the name), then phone, age/sex and place such as "9000000001, 35/F, Bilagi". That is ONE entry, even under a "Treatment Done"
heading. "treatment" is null if no dental work or complaint is written. Dates are day/month/year: 5/3/26 is 2026-03-05.
"400/-" is 400. A figure in a "Charges" column, often with (UPI) or (Cash) under it, is the "amount" paid, unless a balance or a
separate paid figure is written with it: then it is the "total". Copy phone numbers digit by digit (10 digits).
A date written at the top of the page or above a group of entries is the date of every entry under it.
"total", "amount" and "due" are only what is written on the page: never calculate them. Words like "bal", "due", "pending" or
"baki" mark the balance; "adv", "paid" or "recd" the amount paid. Ditto marks (") repeat the value above.
If a value is unreadable or not written use null rather than guessing."""


APPT_PROMPT = """
This page is from the APPOINTMENT BOOK: every entry is a patient booked to come, usually on a coming day. "treatment" is what they
are coming for. Entries often have no phone, or only a time, a name and a word or two. Clinic hours are about 9 in the morning to
7 or 8 in the evening, so a time without am/pm such as 9.30, 10, 11.15 is in the morning, and 12 to 8 is in the afternoon or evening
(4.30 is 16:30). A time written once, or a bracket, may cover the names beside it. Skip empty time lines. If a name is crossed out,
start its "notes" with "CROSSED OUT". For a day and month without a year, use the year that puts it closest to today."""


def read_entries(text):
    """The entries in Claude's answer. A list cut off in the middle gives the entries before the cut."""
    out, i, dec = [], text.find("["), json.JSONDecoder()
    while i >= 0:
        i = text.find("{", i)
        if i < 0:
            break
        try:
            e, i = dec.raw_decode(text, i)
        except ValueError:
            break
        out.append(e)
    return out


def ai_read(h, con, q):
    h.auth(con)
    key = meta_get(con, "anthropic_key")
    if not key:
        raise ApiError(400, "Add the Claude AI key in Settings first")
    b = h.read_json()
    img = b.get("image") or ""
    mime = b.get("mime") or "image/jpeg"
    if mime not in ("image/jpeg", "image/png", "image/webp", "image/gif") or not img:
        raise ApiError(400, "Send a JPEG or PNG photo")
    names = ", ".join((b.get("names") or [])[:400]) or "none yet"
    prompt = AI_PROMPT.format(today=time.strftime("%Y-%m-%d"), names=names) + (APPT_PROMPT if b.get("kind") == "appt" else "")
    req = urllib.request.Request(
        assistant.ANTHROPIC + "/v1/messages",
        data=json.dumps({"model": AI_MODEL, "max_tokens": 8000, "messages": [{"role": "user", "content": [
            {"type": "image", "source": {"type": "base64", "media_type": mime, "data": img}},
            {"type": "text", "text": prompt}]}]}).encode(),
        headers={"content-type": "application/json", "x-api-key": key, "anthropic-version": "2023-06-01"})
    try:
        with urllib.request.urlopen(req, timeout=170) as r:
            res = json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read()).get("error", {}).get("message", "")
        except Exception:
            msg = ""
        raise ApiError(502, "Claude AI error: " + (msg or str(e.code)))
    except Exception:
        raise ApiError(502, "Could not reach Claude AI. Try again.")
    text = "".join(p.get("text", "") for p in res.get("content", []) if p.get("type") == "text")
    h.send_json(200, {"entries": read_entries(text), "cut": res.get("stop_reason") == "max_tokens"})


def public_request(h, con, q):
    """Appointment request from handraldentistry.com. No login; rate limited."""
    ip = h.client_ip()
    now = time.time()
    with _lock:
        recent = [t for t in _bookings.get(ip, []) if t > now - 3600]
        _bookings[ip] = recent
        if len(recent) >= 6:
            raise ApiError(429, "Too many requests. Please call or WhatsApp the clinic.")
        recent.append(now)
    b = h.read_json()
    if b.get("website"):  # hidden field only bots fill in
        return h.send_json(200, {"ok": True})
    clean = lambda k, n: re.sub(r"[\x00-\x1f]", " ", str(b.get(k) or "")).strip()[:n]
    name, phone = clean("name", 80), re.sub(r"\D", "", clean("phone", 20))
    if len(phone) == 12 and phone.startswith("91"):
        phone = phone[2:]
    if len(name) < 2 or len(phone) != 10:
        raise ApiError(400, "Please enter your name and a 10-digit mobile number.")
    if not b.get("consent"):
        raise ApiError(400, "Please tick the box so we may contact you.")
    clinic = clean("clinic", 20)
    date = clean("date", 10)
    data = {"name": name, "phone": phone, "clinic": clinic if clinic in ("bagalkot", "vidyagiri", "navanagar") else "",
            "date": date if re.fullmatch(r"\d{4}-\d{2}-\d{2}", date) else "", "time": clean("time", 20),
            "treatment": clean("treatment", 60), "message": clean("message", 500), "status": "new",
            "consent": True, "received": time.strftime("%Y-%m-%dT%H:%M:%S")}
    did = "w" + secrets.token_hex(8)
    data["id"] = did
    with _lock:
        cur = con.execute("SELECT COALESCE(MAX(rev),0) FROM docs").fetchone()[0] + 1
        js = json.dumps(data, separators=(",", ":"))
        con.execute("INSERT INTO docs(col,id,data,deleted,rev,updated,updated_by) VALUES('requests',?,?,0,?,?,?)",
                    (did, js, cur, now, "Website"))
        con.execute("INSERT INTO history(rev,col,id,data,deleted,at,by) VALUES(?,?,?,?,0,?,?)",
                    (cur, "requests", did, js, now, "Website"))
        con.commit()
    h.send_json(200, dict(webbook.offer(con, data), ok=True))


def public_confirm(h, con, q):
    """The patient picked one of the free times shown after sending the form."""
    ip, now = h.client_ip(), time.time()
    with _lock:
        recent = [t for t in _bookings.get("c" + ip, []) if t > now - 3600]
        _bookings["c" + ip] = recent + [now]
    if len(recent) >= 20:
        raise ApiError(429, "Too many tries. Please call the clinic.")
    b = h.read_json()
    try:
        a, days = webbook.confirm(con, b.get("key") or "", str(b.get("date") or ""), str(b.get("time") or ""))
    except webbook.Refused as e:
        raise ApiError(400, str(e))
    if not a:
        return h.send_json(409, {"error": "Sorry, that time was just taken. Please pick another.", "days": days})
    push.send_later(db, meta_get, meta_set, *webbook.told_text(a))
    h.send_json(200, {"ok": True, "date": a["date"], "day": assistant.nice_date(a["date"]), "time": assistant.nice_time(a["time"])})


def tell_waiting(con):
    for title, body in webbook.left_waiting(con):
        push.send(con, meta_get, meta_set, title, body)


# Notifications on the staff's phones (push.py)
def push_get(h, con, q):
    h.auth(con)
    if not faceid.available():
        raise ApiError(503, "Notifications are still being installed on the clinic server. Try again in 10 minutes.")
    h.send_json(200, {"key": push.public_key(push.server_key(con, meta_get, meta_set))})


def push_save(h, con, q):
    u = h.auth(con)
    b = h.read_json()
    k = b.get("keys") if isinstance(b.get("keys"), dict) else {}
    if not push.ok_sub(b.get("endpoint") or "", k.get("p256dh") or "", k.get("auth") or ""):
        raise ApiError(400, "This browser's notifications are not supported")
    con.execute("INSERT OR REPLACE INTO push_subs VALUES(?,?,?,?,?)", (b["endpoint"], u["id"], k["p256dh"], k["auth"], time.time()))
    con.commit()
    h.send_json(200, {"ok": True})


def push_remove(h, con, q):
    u = h.auth(con)
    con.execute("DELETE FROM push_subs WHERE endpoint=? AND user_id=?", (str(h.read_json().get("endpoint")), u["id"]))
    con.commit()
    h.send_json(200, {"ok": True})


def push_test(h, con, q):
    u = h.auth(con)
    h.read_json()
    h.send_json(200, {"sent": push.send(con, meta_get, meta_set, "Notifications are on", "You will be told here when a patient confirms an appointment on the website.", u["id"])})



# ── Handral Lab ─────────────────────────────────────────────────────────────
# Its own app (lab/) and its own database, so nothing in it touches the clinic app's records.
LAB_DB = os.environ.get("CLINIC_LAB_DB", os.path.join(os.path.dirname(os.path.abspath(DB_PATH)), "lab.db"))
LAB_COLLECTIONS = {"patients", "cases", "labs"}


def labdb():
    con = sqlite3.connect(LAB_DB, timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    return con


def init_lab_db():
    con = labdb()
    con.executescript("""
    CREATE TABLE IF NOT EXISTS docs(
      col TEXT NOT NULL, id TEXT NOT NULL, data TEXT, deleted INTEGER NOT NULL DEFAULT 0,
      rev INTEGER NOT NULL, updated REAL NOT NULL, updated_by TEXT, PRIMARY KEY(col, id));
    CREATE INDEX IF NOT EXISTS docs_rev ON docs(rev);
    CREATE TABLE IF NOT EXISTS history(
      rev INTEGER PRIMARY KEY, col TEXT, id TEXT, data TEXT, deleted INTEGER, at REAL, by TEXT);
    CREATE TABLE IF NOT EXISTS links(
      id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, keyhash TEXT NOT NULL UNIQUE,
      created REAL NOT NULL, seen REAL);
    """)
    con.commit()
    con.close()


def lab_auth(h, con):
    """A clinic login, or the key of a private link (which works for Handral Lab only)."""
    tok = h.headers.get("Authorization", "")[7:]
    if not tok.startswith("lk_"):
        return user_public(h.auth(con))
    lc = labdb()
    try:
        r = lc.execute("SELECT * FROM links WHERE keyhash=?", (token_key(tok),)).fetchone()
        if not r:
            raise ApiError(401, "This private link was cancelled. Ask the doctor for a new one.")
        now = time.time()
        if (r["seen"] or 0) < now - 300:
            lc.execute("UPDATE links SET seen=? WHERE id=?", (now, r["id"]))
            lc.commit()
    finally:
        lc.close()
    return {"id": 0, "username": "link-%d" % r["id"], "name": r["name"], "role": "link", "active": True}


def lab_me(h, con, q):
    h.send_json(200, {"user": lab_auth(h, con)})


def lab_links(h, con, q):
    h.auth(con, admin=True)
    lc = labdb()
    try:
        rows = lc.execute("SELECT id,name,created,seen FROM links ORDER BY id").fetchall()
    finally:
        lc.close()
    h.send_json(200, {"links": [dict(r) for r in rows]})


def lab_link_make(h, con, q):
    """The key is shown once; only its hash is kept."""
    h.auth(con, admin=True)
    b = h.read_json()
    name = str((b.get("name") if isinstance(b, dict) else "") or "").strip()[:60]
    if not name:
        raise ApiError(400, "Say who or which device the link is for")
    key = "lk_" + secrets.token_urlsafe(32)
    lc = labdb()
    try:
        lc.execute("INSERT INTO links(name,keyhash,created) VALUES(?,?,?)", (name, token_key(key), time.time()))
        lc.commit()
    finally:
        lc.close()
    h.send_json(200, {"key": key, "name": name})


def lab_link_cancel(h, con, q):
    h.auth(con, admin=True)
    b = h.read_json()
    lc = labdb()
    try:
        lc.execute("DELETE FROM links WHERE id=?", (str(b.get("id") if isinstance(b, dict) else ""),))
        lc.commit()
    finally:
        lc.close()
    h.send_json(200, {"ok": True})


def lab_changes(h, con, q):
    lab_auth(h, con)
    try:
        since = int(q.get("since") or 0)
    except ValueError:
        since = 0
    lc = labdb()
    try:
        rows = lc.execute("SELECT col,id,data,deleted,rev FROM docs WHERE rev>? ORDER BY rev LIMIT 3001", (since,)).fetchall()
    finally:
        lc.close()
    more = len(rows) > 3000
    rows = rows[:3000]
    out = [{"col": r["col"], "id": r["id"], "rev": r["rev"], "deleted": bool(r["deleted"]),
            "data": None if r["deleted"] else json.loads(r["data"])} for r in rows]
    h.send_json(200, {"docs": out, "rev": rows[-1]["rev"] if rows else since, "more": more})


def lab_save(h, con, q):
    u = lab_auth(h, con)
    b = h.read_json()
    items = b.get("changes") if isinstance(b, dict) else None
    if not isinstance(items, list) or len(items) > 2000:
        raise ApiError(400, "Bad changes")
    clean = []
    for c in items:   # check everything first: a batch is saved whole or not at all
        if not isinstance(c, dict):
            raise ApiError(400, "Bad record")
        col, did, deleted, data = c.get("col"), str(c.get("id") or ""), bool(c.get("deleted")), c.get("data")
        if not isinstance(col, str) or col not in LAB_COLLECTIONS or not did or len(did) > 100 or (not deleted and not isinstance(data, dict)):
            raise ApiError(400, "Bad record")
        clean.append((col, did, None if deleted else json.dumps(dict(data, id=did), separators=(",", ":")), int(deleted)))
    now = time.time()
    lc = labdb()
    try:
        with _lock:
            rev = lc.execute("SELECT COALESCE(MAX(rev),0) FROM history").fetchone()[0]
            for col, did, js, deleted in clean:
                rev += 1
                lc.execute("INSERT OR REPLACE INTO docs(col,id,data,deleted,rev,updated,updated_by) VALUES(?,?,?,?,?,?,?)",
                           (col, did, js, deleted, rev, now, u["name"]))
                lc.execute("INSERT INTO history(rev,col,id,data,deleted,at,by) VALUES(?,?,?,?,?,?,?)",
                           (rev, col, did, js, deleted, now, u["name"]))
            lc.commit()
    finally:
        lc.close()
    h.send_json(200, {"rev": rev})


LAB_MOVED = "Moved from the clinic app"


def move_lab_cases():
    """Copy the clinic app's old lab cases, with their patients and labs, into Handral Lab.
    Safe to run any time: a case already changed or deleted in Handral Lab is left alone. The clinic
    app's own copies stay in clinic.db."""
    try:
        with _lock:
            con, lc = db(), labdb()
            try:
                _move_lab_cases(con, lc)
                lc.commit()
            finally:
                con.close()
                lc.close()
    except Exception as e:  # the rest of the server runs without it; tried again at the next start
        sys.stderr.write("lab case move: %r\n" % (e,))


def _move_lab_cases(con, lc):
    def digits(p):
        return re.sub(r"\D", "", str(p or ""))[-10:]

    def name_key(n):
        return str(n or "").strip().lower()

    def clinic(col):
        return [json.loads(r[0]) for r in con.execute("SELECT data FROM docs WHERE col=? AND deleted=0", (col,))]

    old = clinic("labcases")
    if not old:
        return
    here = {(r["col"], r["id"]): r for r in lc.execute("SELECT * FROM docs")}
    live = {k: json.loads(r["data"]) for k, r in here.items() if not r["deleted"]}
    pats = {p["id"]: p for p in clinic("patients")}
    today = (datetime.now(timezone.utc) + timedelta(hours=5, minutes=30)).strftime("%Y-%m-%d")
    visits = sorted((a for a in clinic("appointments") if str(a.get("treatment") or "").startswith("Fitting")
                     and str(a.get("date") or "") >= today and a.get("status") not in ("cancelled", "done", "noshow")),
                    key=lambda a: (str(a.get("date")), str(a.get("time") or "")))
    rev = lc.execute("SELECT COALESCE(MAX(rev),0) FROM history").fetchone()[0]
    now = time.time()

    def put(col, d):
        nonlocal rev
        rev += 1
        js = json.dumps(d, separators=(",", ":"))
        lc.execute("INSERT OR REPLACE INTO docs(col,id,data,deleted,rev,updated,updated_by) VALUES(?,?,?,0,?,?,?)",
                   (col, d["id"], js, rev, now, LAB_MOVED))
        lc.execute("INSERT INTO history(rev,col,id,data,deleted,at,by) VALUES(?,?,?,?,0,?,?)", (rev, col, d["id"], js, now, LAB_MOVED))
        live[(col, d["id"])] = d

    def find(col, test):
        return next((d for (c, _), d in live.items() if c == col and test(d)), None)

    for x in old:
        was = here.get(("cases", x["id"]))
        if was and (was["deleted"] or was["updated_by"] != LAB_MOVED):
            continue
        cp = pats.get(x.get("patientId")) or {"id": x.get("patientId") or "p-" + x["id"], "name": x.get("patient"), "clinic": x.get("clinic")}
        p = live.get(("patients", cp["id"])) or find("patients", lambda d: name_key(d.get("name")) == name_key(cp.get("name"))
                                                     and digits(d.get("phone")) == digits(cp.get("phone")))
        no = str(x.get("caseNo") or "").strip()
        if p and no and find("cases", lambda d: d["id"] != x["id"] and d.get("patientId") == p["id"] and str(d.get("caseNo") or "").strip() == no):
            continue   # the same case was already typed into Handral Lab
        if not p:
            p = {"id": cp["id"], "name": cp.get("name") or "Unknown", "phone": cp.get("phone") or "", "clinic": cp.get("clinic") or ""}
            put("patients", p)
        lab_name = str(x.get("lab") or "").strip() or "Unknown lab"
        lab = find("labs", lambda d: name_key(d.get("name")) == name_key(lab_name))
        if not lab:
            lab = {"id": "l-" + x["id"], "name": lab_name, "phone": x.get("labPhone") or ""}
            put("labs", lab)
        elif x.get("labPhone") and not lab.get("phone"):
            put("labs", dict(lab, phone=x["labPhone"]))
        d = {k: v for k, v in x.items() if k != "labPhone"}
        d.update(patientId=p["id"], patient=p["name"], labId=lab["id"], lab=lab["name"])
        v = next((a for a in visits if a.get("patientId") == x.get("patientId")), None)
        if v and x.get("status") not in ("fitted", "cancelled"):
            d.update(fitDate=v["date"], fitTime=v.get("time") or "")
        elif was:   # moved earlier: keep the fitting date it came with
            before = live[("cases", x["id"])]
            d.update({k: before[k] for k in ("fitDate", "fitTime") if k in before})
        if live.get(("cases", x["id"])) != d:
            put("cases", d)


# ── Ortho Assess sync ───────────────────────────────────────────────────────
# Ortho Assess (https://destiny4424-netizen.github.io/ortho-assess/) keeps its cases on the
# device; when the doctor signs in with a clinic login they are also kept here, so every
# phone and computer signed in with that login sees the same cases. Each login sees only
# its own cases. Kept in a separate database (ortho.db) because scans and X-rays are big.
ORTHO_DB = os.environ.get("CLINIC_ORTHO_DB", os.path.join(os.path.dirname(os.path.abspath(DB_PATH)), "ortho.db"))
ORTHO_ORIGIN = "https://destiny4424-netizen.github.io"
ORIGINS.add(ORTHO_ORIGIN)
ORTHO_PART = 8 * 1024 * 1024        # upload pieces stay under the web server's 26 MB request limit
ORTHO_MAX_PARTS = 40                # up to 320 MB per file
ORTHO_KEY = re.compile(r"b:[A-Za-z0-9_-]{4,64}")
ORTHO_ID = re.compile(r"[A-Za-z0-9_-]{4,64}")


def odb():
    con = sqlite3.connect(ORTHO_DB, timeout=60)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    return con


def init_ortho_db():
    con = odb()
    con.executescript("""
    CREATE TABLE IF NOT EXISTS cases(
      owner INTEGER NOT NULL, id TEXT NOT NULL, data TEXT, deleted INTEGER NOT NULL DEFAULT 0,
      updated REAL NOT NULL, rev INTEGER NOT NULL, PRIMARY KEY(owner, id));
    CREATE INDEX IF NOT EXISTS cases_rev ON cases(owner, rev);
    CREATE TABLE IF NOT EXISTS blobs(
      owner INTEGER NOT NULL, k TEXT NOT NULL, mime TEXT NOT NULL, body BLOB NOT NULL,
      size INTEGER NOT NULL, created REAL NOT NULL, PRIMARY KEY(owner, k));
    CREATE TABLE IF NOT EXISTS inbox(
      id TEXT PRIMARY KEY, owner INTEGER NOT NULL, name TEXT NOT NULL, mime TEXT NOT NULL,
      body BLOB NOT NULL, size INTEGER NOT NULL, created REAL NOT NULL);
    CREATE TABLE IF NOT EXISTS inbox_keys(
      owner INTEGER PRIMARY KEY, keyhash TEXT NOT NULL UNIQUE, created REAL NOT NULL);
    CREATE TABLE IF NOT EXISTS parts(
      owner INTEGER NOT NULL, k TEXT NOT NULL, i INTEGER NOT NULL, n INTEGER NOT NULL,
      body BLOB NOT NULL, created REAL NOT NULL, PRIMARY KEY(owner, k, i));
    """)
    con.commit()
    con.close()


def ortho_cases_get(h, con, q):
    u = h.auth(con)
    try:
        since = int(q.get("since") or 0)
    except ValueError:
        since = 0
    oc = odb()
    try:
        rows = oc.execute("SELECT id,data,deleted,updated,rev FROM cases WHERE owner=? AND rev>? ORDER BY rev LIMIT 501",
                          (u["id"], since)).fetchall()
        top = oc.execute("SELECT COALESCE(MAX(rev),0) FROM cases WHERE owner=?", (u["id"],)).fetchone()[0]
    finally:
        oc.close()
    more = len(rows) > 500
    rows = rows[:500]
    out = [{"id": r["id"], "deleted": bool(r["deleted"]), "updated": r["updated"], "rev": r["rev"],
            "data": None if r["deleted"] else json.loads(r["data"])} for r in rows]
    h.send_json(200, {"cases": out, "rev": rows[-1]["rev"] if rows else top, "more": more})


def ortho_cases_post(h, con, q):
    u = h.auth(con)
    items = h.read_json().get("cases")
    if not isinstance(items, list) or len(items) > 200:
        raise ApiError(400, "Bad cases")
    saved, newer = [], []
    oc = odb()
    try:
        with _lock:
            rev = oc.execute("SELECT COALESCE(MAX(rev),0) FROM cases WHERE owner=?", (u["id"],)).fetchone()[0]
            for c in items:
                cid = str(c.get("id") or "")
                if not ORTHO_ID.fullmatch(cid):
                    raise ApiError(400, "Bad case id")
                try:
                    upd = float(c.get("updated") or 0)
                except (TypeError, ValueError):
                    raise ApiError(400, "Bad case time")
                deleted = bool(c.get("deleted"))
                data = None if deleted else c.get("data")
                if not deleted and not isinstance(data, dict):
                    raise ApiError(400, "Bad case")
                old = oc.execute("SELECT updated FROM cases WHERE owner=? AND id=?", (u["id"], cid)).fetchone()
                if old and old["updated"] > upd:      # a newer copy is already here: keep it
                    newer.append(cid)
                    continue
                rev += 1
                oc.execute(
                    "INSERT INTO cases(owner,id,data,deleted,updated,rev) VALUES(?,?,?,?,?,?) "
                    "ON CONFLICT(owner,id) DO UPDATE SET data=excluded.data, deleted=excluded.deleted, "
                    "updated=excluded.updated, rev=excluded.rev",
                    (u["id"], cid, None if deleted else json.dumps(data, separators=(",", ":")), int(deleted), upd, rev))
                saved.append(cid)
            oc.commit()
    finally:
        oc.close()
    h.send_json(200, {"saved": saved, "newer": newer, "rev": rev})


def ortho_blob_keys(h, con, q):
    u = h.auth(con)
    oc = odb()
    try:
        keys = [r["k"] for r in oc.execute("SELECT k FROM blobs WHERE owner=?", (u["id"],))]
    finally:
        oc.close()
    h.send_json(200, {"keys": keys})


def ortho_blob_post(h, con, q):
    u = h.auth(con)
    k, mime = q.get("k") or "", (q.get("mime") or "application/octet-stream")[:100]
    try:
        i, n = int(q.get("i") or 0), int(q.get("n") or 1)
    except ValueError:
        raise ApiError(400, "Bad piece")
    if not ORTHO_KEY.fullmatch(k) or not (0 <= i < n <= ORTHO_MAX_PARTS) or not re.fullmatch(r"[\w.+/-]+", mime):
        raise ApiError(400, "Bad file")
    body = h.read_body(ORTHO_PART + 1024)
    if not body:
        raise ApiError(400, "Empty file")
    oc = odb()
    try:
        with _lock:
            now = time.time()
            oc.execute("DELETE FROM parts WHERE created<?", (now - 86400,))   # half-finished uploads from yesterday
            oc.execute("INSERT OR REPLACE INTO parts(owner,k,i,n,body,created) VALUES(?,?,?,?,?,?)",
                       (u["id"], k, i, n, body, now))
            got = oc.execute("SELECT i, body FROM parts WHERE owner=? AND k=? AND n=? ORDER BY i",
                             (u["id"], k, n)).fetchall()
            done = len(got) == n and [r["i"] for r in got] == list(range(n))
            if done:
                whole = b"".join(r["body"] for r in got)
                oc.execute("INSERT OR REPLACE INTO blobs(owner,k,mime,body,size,created) VALUES(?,?,?,?,?,?)",
                           (u["id"], k, mime, whole, len(whole), now))
                oc.execute("DELETE FROM parts WHERE owner=? AND k=?", (u["id"], k))
            oc.commit()
    finally:
        oc.close()
    h.send_json(200, {"ok": True, "done": done})


def ortho_blob_get(h, con, q):
    u = h.auth(con)
    k = q.get("k") or ""
    if not ORTHO_KEY.fullmatch(k):
        raise ApiError(400, "Bad file")
    oc = odb()
    try:
        r = oc.execute("SELECT mime, body FROM blobs WHERE owner=? AND k=?", (u["id"], k)).fetchone()
    finally:
        oc.close()
    if not r:
        raise ApiError(404, "Not found")
    h.send_response(200)
    h.cors()
    h.send_header("Content-Type", r["mime"])
    h.send_header("Cache-Control", "private, no-store")
    h.send_header("Content-Length", str(len(r["body"])))
    h.end_headers()
    h.wfile.write(r["body"])


# ── Ortho Assess inbox: one tap from the phone's share menu ─────────────────
# An iPhone shortcut ("Send to Ortho Assess") posts a report PDF here with the doctor's
# personal inbox key; Ortho Assess collects it on its next sync and files it into the case.
INBOX_MAX = 25 * 1024 * 1024
_inbox_hits = {}  # ip -> [timestamps]


def ortho_inbox_key(h, con, q):
    """Make (or replace) this login's inbox key. Shown once; only its hash is kept."""
    u = h.auth(con)
    key = "oa_" + secrets.token_urlsafe(30)
    oc = odb()
    try:
        oc.execute("INSERT INTO inbox_keys(owner,keyhash,created) VALUES(?,?,?) "
                   "ON CONFLICT(owner) DO UPDATE SET keyhash=excluded.keyhash, created=excluded.created",
                   (u["id"], token_key(key), time.time()))
        oc.commit()
    finally:
        oc.close()
    h.send_json(200, {"key": key})


def ortho_inbox_post(h, con, q):
    """Receive one PDF (or a ZIP of them) from the share menu. Auth: Bearer <inbox key>."""
    ip = h.client_ip()
    now = time.time()
    with _lock:
        recent = [t for t in _inbox_hits.get(ip, []) if t > now - 3600]
        _inbox_hits[ip] = recent
        if len(recent) >= 300:
            raise ApiError(429, "Too many files this hour")
        recent.append(now)
    auth = h.headers.get("Authorization", "")
    key = auth[7:] if auth.startswith("Bearer ") else (h.headers.get("X-Inbox-Key") or "")
    if not key.startswith("oa_"):
        raise ApiError(401, "Inbox key missing")
    oc = odb()
    try:
        r = oc.execute("SELECT owner FROM inbox_keys WHERE keyhash=?", (token_key(key.strip()),)).fetchone()
        if not r:
            raise ApiError(401, "Inbox key not recognised - make a new one in Ortho Assess")
        body = h.read_body(INBOX_MAX)
        if body[:4] == b"%PDF":
            mime, ext = "application/pdf", ".pdf"
        elif body[:4] == b"PK\x03\x04":
            mime, ext = "application/zip", ".zip"
        else:
            raise ApiError(415, "Send a PDF report (or a ZIP of them)")
        name = re.sub(r"[\x00-\x1f/\\]", " ", (h.headers.get("X-File-Name") or q.get("name") or "").strip())[:120]
        if not name:
            name = "report-" + time.strftime("%Y%m%d-%H%M%S") + ext
        elif not name.lower().endswith(ext):
            name += ext
        iid = secrets.token_hex(10)
        oc.execute("INSERT INTO inbox(id,owner,name,mime,body,size,created) VALUES(?,?,?,?,?,?,?)",
                   (iid, r["owner"], name, mime, body, len(body), now))
        oc.execute("DELETE FROM inbox WHERE created<?", (now - 60 * 86400,))   # never collected: gone after 60 days
        oc.commit()
    finally:
        oc.close()
    h.send_json(200, {"ok": True, "message": "Sent to Ortho Assess"})


def ortho_inbox_list(h, con, q):
    u = h.auth(con)
    oc = odb()
    try:
        rows = oc.execute("SELECT id,name,size,created FROM inbox WHERE owner=? ORDER BY created LIMIT 200", (u["id"],)).fetchall()
        has_key = bool(oc.execute("SELECT 1 FROM inbox_keys WHERE owner=?", (u["id"],)).fetchone())
    finally:
        oc.close()
    h.send_json(200, {"items": [dict(r) for r in rows], "has_key": has_key})


def ortho_inbox_file(h, con, q):
    u = h.auth(con)
    oc = odb()
    try:
        r = oc.execute("SELECT name,mime,body FROM inbox WHERE owner=? AND id=?", (u["id"], q.get("id") or "")).fetchone()
    finally:
        oc.close()
    if not r:
        raise ApiError(404, "Not found")
    h.send_response(200)
    h.cors()
    h.send_header("Content-Type", r["mime"])
    h.send_header("Cache-Control", "private, no-store")
    h.send_header("Content-Length", str(len(r["body"])))
    h.end_headers()
    h.wfile.write(r["body"])


def ortho_inbox_done(h, con, q):
    u = h.auth(con)
    ids = h.read_json().get("ids")
    if not isinstance(ids, list) or len(ids) > 200 or not all(isinstance(i, str) and len(i) <= 40 for i in ids):
        raise ApiError(400, "Bad ids")
    oc = odb()
    try:
        oc.executemany("DELETE FROM inbox WHERE owner=? AND id=?", [(u["id"], i) for i in ids])
        oc.commit()
    finally:
        oc.close()
    h.send_json(200, {"ok": True})


# ── Ortho Assess by email: report PDFs sent to yourself are assessed and answered ──
MAIL = None   # ortho_mail.Watcher, started in main()


def _mail_cfg():
    con = db()
    try:
        v = meta_get(con, "ortho_mail")
        return json.loads(v) if v else None
    finally:
        con.close()


def _mail_inbox(owner, name, data):
    oc = odb()
    try:
        oc.execute("INSERT INTO inbox(id,owner,name,mime,body,size,created) VALUES(?,?,?,?,?,?,?)",
                   (secrets.token_hex(10), owner, (name or "report.pdf")[:120], "application/pdf", data, len(data), time.time()))
        oc.commit()
    finally:
        oc.close()


def _mail_key():
    con = db()
    try:
        return meta_get(con, "anthropic_key") or ""
    finally:
        con.close()


def _mail_state(con):
    import ortho_mail
    c = _mail_cfg() or {}
    return {"email": c.get("email", ""), "on": bool(c.get("on")), "has_password": bool(c.get("pw")),
            "ai_key": bool(meta_get(con, "anthropic_key")), "missing": ortho_mail.deps_missing(),
            "last_check": MAIL.status["last_check"] if MAIL else None, "last_error": MAIL.status["last_error"] if MAIL else "not running",
            "recent": MAIL.recent() if MAIL else []}


def ortho_mail_get(h, con, q):
    h.auth(con, admin=True)
    h.send_json(200, _mail_state(con))


def ortho_mail_post(h, con, q):
    import ortho_mail
    u = h.auth(con, admin=True)
    b = h.read_json()
    old = _mail_cfg() or {}
    addr = (b.get("email") if b.get("email") is not None else old.get("email", "")).strip().lower()
    pw = re.sub(r"\s+", "", b.get("password") or "") or old.get("pw", "")
    on = bool(b.get("on"))
    if on:
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[a-z]{2,}", addr):
            raise ApiError(400, "Enter your Gmail address")
        if not pw:
            raise ApiError(400, "Enter the Gmail app password")
        if b.get("password") or addr != old.get("email"):
            try:
                ortho_mail.check_login(addr, pw)
            except Exception as e:
                raise ApiError(400, "Gmail did not accept this address and app password (%s)" % str(e)[:120])
    since = old.get("since") if old.get("on") and addr == old.get("email") else time.time() - 86400
    meta_set(con, "ortho_mail", json.dumps({"email": addr, "pw": pw, "on": on, "owner": u["id"], "since": since}))
    con.commit()
    if MAIL:
        MAIL.wake.set()
    h.send_json(200, _mail_state(con))


def ortho_blob_delete(h, con, q):
    u = h.auth(con)
    keys = h.read_json().get("keys")
    if not isinstance(keys, list) or len(keys) > 500 or not all(isinstance(k, str) and ORTHO_KEY.fullmatch(k) for k in keys):
        raise ApiError(400, "Bad files")
    oc = odb()
    try:
        oc.executemany("DELETE FROM blobs WHERE owner=? AND k=?", [(u["id"], k) for k in keys])
        oc.commit()
    finally:
        oc.close()
    h.send_json(200, {"ok": True})



# ── Patient assistant (WhatsApp / Instagram) ────────────────────────────────
def meta_webhook_get(h, con, q):
    """Meta checks the webhook address once with the verify token shown in the app."""
    want = meta_get(con, "meta_verify") or ""
    if q.get("hub.mode") != "subscribe" or not want or not hmac.compare_digest(q.get("hub.verify_token", ""), want):
        raise ApiError(403, "Wrong verify token")
    body = q.get("hub.challenge", "").encode()[:200]
    h.send_response(200)
    h.send_header("Content-Type", "text/plain")
    h.send_header("Content-Length", str(len(body)))
    h.end_headers()
    h.wfile.write(body)


def meta_webhook_post(h, con, q):
    raw = h.read_body(2 * 1024 * 1024)
    if not assistant.verify_signature(con, raw, h.headers.get("X-Hub-Signature-256")):
        raise ApiError(401, "Bad signature")
    try:
        body = json.loads(raw or b"{}")
    except ValueError:
        raise ApiError(400, "Bad JSON")
    for item in assistant.parse_webhook(body):
        threading.Thread(target=assistant.handle_incoming, args=item, daemon=True).start()
    h.send_json(200, {"ok": True})


def assistant_get(h, con, q):
    u = h.auth(con)
    out = {"keys": assistant.secrets_set(con), "ai": bool(meta_get(con, "anthropic_key")), "model": assistant.MODEL}
    if u["role"] == "admin":
        out["verifyToken"] = meta_get(con, "meta_verify")
    h.send_json(200, out)


def assistant_keys(h, con, q):
    h.auth(con, admin=True)
    b = h.read_json()
    for k in assistant.SECRET_KEYS:
        v = b.get(k)
        if isinstance(v, str) and v.strip():
            v = v.strip()
            if len(v) > 2000 or re.search(r"\s", v):
                raise ApiError(400, "That key doesn't look right: " + k)
            meta_set(con, k, v)
    for k in b.get("clear") or []:
        if k in assistant.SECRET_KEYS:
            meta_set(con, k, "")
    con.commit()
    h.send_json(200, {"keys": assistant.secrets_set(con)})


def assistant_try(h, con, q):
    h.auth(con)
    msgs = h.read_json().get("messages")
    if not isinstance(msgs, list) or not msgs:
        raise ApiError(400, "Write a message first")
    try:
        h.send_json(200, assistant.try_out(con, msgs))
    except RuntimeError as e:
        raise ApiError(502, str(e))


def assistant_reply(h, con, q):
    u = h.auth(con)
    b = h.read_json()
    text = re.sub(r"[\x00-\x08\x0b-\x1f]", " ", str(b.get("text") or "")).strip()[:2000]
    if not text:
        raise ApiError(400, "Write the reply first")
    try:
        assistant.staff_reply(con, str(b.get("chat") or ""), text, u["name"])
    except RuntimeError as e:
        raise ApiError(400, str(e))
    h.send_json(200, {"ok": True})


ROUTES = {
    ("POST", "/api/public/request"): public_request,
    ("POST", "/api/public/confirm"): public_confirm,
    ("GET", "/api/push"): push_get,
    ("POST", "/api/push"): push_save,
    ("POST", "/api/push/remove"): push_remove,
    ("POST", "/api/push/test"): push_test,
    ("GET", "/api/meta/webhook"): meta_webhook_get,
    ("POST", "/api/meta/webhook"): meta_webhook_post,
    ("GET", "/api/assistant"): assistant_get,
    ("POST", "/api/assistant/keys"): assistant_keys,
    ("POST", "/api/assistant/try"): assistant_try,
    ("POST", "/api/assistant/reply"): assistant_reply,
    ("POST", "/api/login"): login,
    ("POST", "/api/logout"): logout,
    ("POST", "/api/face/login-options"): face_login_options,
    ("POST", "/api/face/login"): face_login,
    ("POST", "/api/face/register-options"): face_register_options,
    ("POST", "/api/face/register"): face_register,
    ("GET", "/api/face"): face_list,
    ("POST", "/api/face/remove"): face_remove,
    ("POST", "/api/face/link"): face_link,
    ("GET", "/api/me"): me,
    ("GET", "/api/changes"): changes,
    ("POST", "/api/save"): save,
    ("GET", "/api/users"): users_list,
    ("POST", "/api/users"): users_save,
    ("POST", "/api/files"): upload_file,
    ("GET", "/api/ai-key"): ai_key,
    ("POST", "/api/ai-key"): ai_key,
    ("POST", "/api/ai/read"): ai_read,
    ("GET", "/api/lab/changes"): lab_changes,
    ("POST", "/api/lab/save"): lab_save,
    ("GET", "/api/lab/me"): lab_me,
    ("GET", "/api/lab/links"): lab_links,
    ("POST", "/api/lab/links"): lab_link_make,
    ("POST", "/api/lab/links/cancel"): lab_link_cancel,
    ("GET", "/api/ortho/cases"): ortho_cases_get,
    ("POST", "/api/ortho/cases"): ortho_cases_post,
    ("GET", "/api/ortho/blobs"): ortho_blob_keys,
    ("GET", "/api/ortho/blob"): ortho_blob_get,
    ("POST", "/api/ortho/blob"): ortho_blob_post,
    ("POST", "/api/ortho/blobs/delete"): ortho_blob_delete,
    ("POST", "/api/ortho/inbox-key"): ortho_inbox_key,
    ("POST", "/api/ortho/inbox"): ortho_inbox_post,
    ("GET", "/api/ortho/inbox"): ortho_inbox_list,
    ("GET", "/api/ortho/inbox/file"): ortho_inbox_file,
    ("POST", "/api/ortho/inbox/done"): ortho_inbox_done,
    ("GET", "/api/ortho/mail"): ortho_mail_get,
    ("POST", "/api/ortho/mail"): ortho_mail_post,
}


def main():
    if len(sys.argv) >= 3 and sys.argv[1] == "set-password":
        # handral-clinic set-password <username>  (password read from stdin)
        init_db()
        pw = sys.stdin.readline().strip()
        con = db()
        r = con.execute("SELECT id FROM users WHERE username=?", (sys.argv[2],)).fetchone()
        if r:
            set_password(con, r["id"], pw)
            con.execute("UPDATE users SET active=1 WHERE id=?", (r["id"],))
        else:
            con.execute("INSERT INTO users(username,name,role,pw,created) VALUES(?,?,?,?,?)",
                        (sys.argv[2], "Dr. RAVICHANDRA K HANDRAL", "admin", hash_pw(pw), time.time()))
        con.commit()
        print("Password set for", sys.argv[2])
        return
    if len(sys.argv) >= 3 and sys.argv[1] == "face-link":
        # face-link <username>: a one-time link to turn on Face ID without a password
        init_db()
        con = db()
        r = con.execute("SELECT id FROM users WHERE username=? AND active=1", (sys.argv[2],)).fetchone()
        if not r:
            sys.exit("No such login: " + sys.argv[2])
        print("\nOpen this on the phone within %d hours (works once):\n\n  https://handraldentistry.com/clinic/#face=%s\n"
              % (faceid.LINK_HOURS, faceid.make_link(con, r["id"])))
        return
    init_db()
    init_ortho_db()
    init_lab_db()
    move_lab_cases()
    assistant.setup(db, _lock, meta_get, meta_set)
    assistant.each_tick.append(tell_waiting)
    assistant.start()
    global MAIL
    try:
        import ortho_mail
        MAIL = ortho_mail.Watcher(_mail_cfg, _mail_inbox, _mail_key, ORTHO_DB)
        MAIL.start()
    except Exception as e:  # the rest of the server runs without it
        print("Ortho Assess email reports not started: %r" % (e,), flush=True)
    srv = ThreadingHTTPServer((HOST, PORT), Handler)
    srv.daemon_threads = True
    print("Handral Clinic server on http://%s:%d (db %s)" % (HOST, PORT, DB_PATH), flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
