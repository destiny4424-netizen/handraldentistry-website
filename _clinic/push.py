"""Notifications on the staff's phones (Web Push), e.g. "Asha confirmed Fri 1 Jan, 10:30 AM".

A phone that turns them on gives an address at Apple / Google / Mozilla / Microsoft; messages are encrypted
for that phone (RFC 8291), so those companies cannot read them. Needs python3-cryptography.
"""
import base64
import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.request
from urllib.parse import urlparse

HOSTS = re.compile(r"(web\.push\.apple\.com|fcm\.googleapis\.com|updates\.push\.services\.mozilla\.com|[a-z0-9.-]+\.notify\.windows\.com)")
TEST_HOST = os.environ.get("CLINIC_PUSH_TEST_HOST", "")  # tests only: host:port of a pretend push service

SCHEMA = """
CREATE TABLE IF NOT EXISTS push_subs(
  endpoint TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  p256dh TEXT NOT NULL, auth TEXT NOT NULL, added REAL NOT NULL);
"""


def b64u(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def unb64u(s):
    s = str(s)
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _point(pub):
    from cryptography.hazmat.primitives import serialization as s
    return pub.public_bytes(s.Encoding.X962, s.PublicFormat.UncompressedPoint)


def server_key(con, meta_get, meta_set):
    """This server's own signing key, made the first time."""
    from cryptography.hazmat.primitives.asymmetric import ec
    v = meta_get(con, "push_key")
    if not v:
        v = str(ec.generate_private_key(ec.SECP256R1()).private_numbers().private_value)
        meta_set(con, "push_key", v)
        con.commit()
    return ec.derive_private_key(int(v), ec.SECP256R1())


def public_key(key):
    return b64u(_point(key.public_key()))


def ok_sub(endpoint, p256dh, auth):
    u = urlparse(str(endpoint))
    good = (u.scheme == "https" and u.port in (None, 443) and HOSTS.fullmatch(u.hostname or "")) or (TEST_HOST and u.netloc == TEST_HOST)
    try:
        return bool(good) and len(endpoint) < 1000 and len(unb64u(p256dh)) == 65 and len(unb64u(auth)) == 16
    except (ValueError, TypeError):
        return False


def encrypt(text, p256dh, auth, _key=None, _salt=None):
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    hkdf = lambda salt, info, n, ikm: HKDF(algorithm=hashes.SHA256(), length=n, salt=salt, info=info).derive(ikm)
    theirs = unb64u(p256dh)
    key, salt = _key or ec.generate_private_key(ec.SECP256R1()), _salt or os.urandom(16)
    mine = _point(key.public_key())
    shared = key.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), theirs))
    ikm = hkdf(unb64u(auth), b"WebPush: info\0" + theirs + mine, 32, shared)
    cek, nonce = hkdf(salt, b"Content-Encoding: aes128gcm\0", 16, ikm), hkdf(salt, b"Content-Encoding: nonce\0", 12, ikm)
    return salt + (4096).to_bytes(4, "big") + bytes([len(mine)]) + mine + AESGCM(cek).encrypt(nonce, text.encode() + b"\x02", None)


def vapid(key, endpoint):
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
    u = urlparse(endpoint)
    j = lambda d: b64u(json.dumps(d, separators=(",", ":")).encode())
    head = j({"typ": "JWT", "alg": "ES256"}) + "." + j({"aud": "%s://%s" % (u.scheme, u.netloc), "exp": int(time.time()) + 12 * 3600,
                                                        "sub": "https://handraldentistry.com"})
    r, s = decode_dss_signature(key.sign(head.encode(), ec.ECDSA(hashes.SHA256())))
    return "vapid t=%s.%s, k=%s" % (head, b64u(r.to_bytes(32, "big") + s.to_bytes(32, "big")), public_key(key))


def send(con, meta_get, meta_set, title, body, user_id=None):
    """Send to every phone that turned notifications on (or one user's). Returns how many were accepted."""
    rows = con.execute("SELECT p.* FROM push_subs p JOIN users u ON u.id=p.user_id WHERE u.active=1" +
                       (" AND p.user_id=?" if user_id else ""), (user_id,) if user_id else ()).fetchall()
    if not rows:
        return 0
    key, n = server_key(con, meta_get, meta_set), 0
    msg = json.dumps({"title": title[:120], "body": body[:600]})
    for r in rows:
        try:
            req = urllib.request.Request(r["endpoint"], data=encrypt(msg, r["p256dh"], r["auth"]), method="POST", headers={
                "Authorization": vapid(key, r["endpoint"]), "Content-Encoding": "aes128gcm", "Content-Type": "application/octet-stream",
                "TTL": "86400", "Urgency": "high"})
            with urllib.request.urlopen(req, timeout=15):
                n += 1
        except urllib.error.HTTPError as e:
            if e.code in (404, 410):  # turned off on that phone
                con.execute("DELETE FROM push_subs WHERE endpoint=?", (r["endpoint"],))
                con.commit()
            else:
                print("push: refused %s" % e.code, file=sys.stderr, flush=True)
        except Exception as e:
            print("push: %r" % (e,), file=sys.stderr, flush=True)
    return n


def send_later(db, meta_get, meta_set, title, body):
    """Without making the patient's page wait."""
    def run():
        con = db()
        try:
            send(con, meta_get, meta_set, title, body)
        except Exception as e:
            print("push: %r" % (e,), file=sys.stderr, flush=True)
        finally:
            con.close()
    threading.Thread(target=run, daemon=True).start()
