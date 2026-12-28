"""Face ID / fingerprint sign-in (passkeys) for the clinic app, and one-time links to set it up.

The phone keeps the secret key; the server only stores the public one. A set-up link works once,
for a day: it lets a person turn on Face ID on their phone without ever having a password.
"""
import base64
import hashlib
import json
import secrets
import threading
import time

LINK_HOURS = 24
LOCK = threading.Lock()
CHALLENGES = {}  # challenge -> (purpose, expires)
ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"

SCHEMA = """
CREATE TABLE IF NOT EXISTS passkeys(
  id TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  name TEXT NOT NULL DEFAULT '', spki BLOB NOT NULL, alg INTEGER NOT NULL, sign_count INTEGER NOT NULL DEFAULT 0,
  added REAL NOT NULL, used REAL);
CREATE TABLE IF NOT EXISTS face_links(
  hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, expires REAL NOT NULL);
"""


class FaceError(Exception):
    """Refused; the message is shown to the person."""


def b64u(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def unb64u(s):
    s = str(s)
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def available():
    try:
        import cryptography  # noqa: F401
        return True
    except ImportError:
        return False


# ── One-time set-up links ───────────────────────────────────────────────────
def _hash(key):
    return hashlib.sha256("".join(c for c in str(key).lower() if c.isalnum()).encode()).hexdigest()


def make_link(con, user_id):
    raw = "".join(secrets.choice(ALPHABET) for _ in range(12))
    con.execute("DELETE FROM face_links WHERE user_id=? OR expires<?", (user_id, time.time()))
    con.execute("INSERT INTO face_links VALUES(?,?,?)", (_hash(raw), user_id, time.time() + LINK_HOURS * 3600))
    con.commit()
    return "-".join((raw[:4], raw[4:8], raw[8:]))


def link_user(con, key):
    r = con.execute("SELECT u.* FROM face_links l JOIN users u ON u.id=l.user_id WHERE l.hash=? AND l.expires>? AND u.active=1",
                    (_hash(key), time.time())).fetchone()
    if not r:
        raise FaceError("This link has already been used or is too old. Ask the doctor for a new one.")
    return r


# ── Passkeys ────────────────────────────────────────────────────────────────
def cbor(data, i=0):
    """Decode one CBOR item (enough for WebAuthn). Returns (value, next index)."""
    major, info = data[i] >> 5, data[i] & 31
    i += 1
    if info < 24:
        n = info
    elif info in (24, 25, 26, 27):
        size = 1 << (info - 24)
        n = int.from_bytes(data[i:i + size], "big")
        i += size
    else:
        raise ValueError("Unsupported CBOR")
    if major == 0:
        return n, i
    if major == 1:
        return -1 - n, i
    if major in (2, 3):
        if i + n > len(data):
            raise ValueError("Cut-off CBOR")
        v = bytes(data[i:i + n])
        return (v if major == 2 else v.decode()), i + n
    if major == 4:
        out = []
        for _ in range(n):
            v, i = cbor(data, i)
            out.append(v)
        return out, i
    if major == 5:
        out = {}
        for _ in range(n):
            k, i = cbor(data, i)
            out[k], i = cbor(data, i)
        return out, i
    if major == 7:
        return {20: False, 21: True, 22: None}.get(info), i
    raise ValueError("Unsupported CBOR")


def _challenge(purpose):
    c, now = b64u(secrets.token_bytes(32)), time.time()
    with LOCK:
        for k in [k for k, v in CHALLENGES.items() if v[1] < now]:
            del CHALLENGES[k]
        while len(CHALLENGES) >= 5000:
            del CHALLENGES[next(iter(CHALLENGES))]
        CHALLENGES[c] = (purpose, now + 300)
    return c


def _client_data(raw, kind, origin, purpose):
    cd = json.loads(raw)
    if cd.get("type") != kind or cd.get("origin") != origin:
        raise FaceError("Face ID was set up for a different web address.")
    with LOCK:
        v = CHALLENGES.pop(cd.get("challenge"), None)
    if not v or v[0] != purpose or v[1] < time.time():
        raise FaceError("That took too long. Try again.")


def _auth_data(ad, rp_id):
    if len(ad) < 37 or ad[:32] != hashlib.sha256(rp_id.encode()).digest():
        raise FaceError("Face ID was set up for a different web address.")
    if ad[32] & 5 != 5:  # person present and verified (face, fingerprint or the phone's passcode)
        raise FaceError("The phone did not check your face or fingerprint.")
    return ad[32], int.from_bytes(ad[33:37], "big")


def register_options(con, user, rp_id):
    ids = [r["id"] for r in con.execute("SELECT id FROM passkeys WHERE user_id=?", (user["id"],))]
    return {"challenge": _challenge("register:%d" % user["id"]), "rp": {"id": rp_id, "name": "Handral Clinic"},
            "user": {"id": b64u(b"handral-clinic-%d" % user["id"]), "name": user["username"], "displayName": user["name"]},
            "pubKeyCredParams": [{"type": "public-key", "alg": -7}, {"type": "public-key", "alg": -257}],
            "authenticatorSelection": {"authenticatorAttachment": "platform", "userVerification": "required",
                                       "residentKey": "required", "requireResidentKey": True},
            "excludeCredentials": [{"type": "public-key", "id": i} for i in ids], "attestation": "none", "timeout": 120000}


def _public_key(cose):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec, rsa
    alg = cose.get(3)
    if cose.get(1) == 2 and alg == -7 and cose.get(-1) == 1:
        key = ec.EllipticCurvePublicNumbers(int.from_bytes(cose[-2], "big"), int.from_bytes(cose[-3], "big"),
                                            ec.SECP256R1()).public_key()
    elif cose.get(1) == 3 and alg == -257:
        key = rsa.RSAPublicNumbers(int.from_bytes(cose[-2], "big"), int.from_bytes(cose[-1], "big")).public_key()
    else:
        raise ValueError("key type")
    return key.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo), alg


def register(con, user, d, rp_id, origin):
    try:
        _client_data(unb64u(d["clientDataJSON"]), "webauthn.create", origin, "register:%d" % user["id"])
        ad = cbor(unb64u(d["attestationObject"]))[0]["authData"]
        flags, count = _auth_data(ad, rp_id)
        if not flags & 64:
            raise ValueError("no key")
        n = int.from_bytes(ad[53:55], "big")
        cred = b64u(ad[55:55 + n])
        spki, alg = _public_key(cbor(ad, 55 + n)[0])
    except (KeyError, IndexError, TypeError, ValueError, AttributeError):
        raise FaceError("This phone's Face ID could not be saved. Try again.")
    if con.execute("SELECT 1 FROM passkeys WHERE id=?", (cred,)).fetchone():
        raise FaceError("Face ID is already set up on this phone.")
    con.execute("INSERT INTO passkeys(id,user_id,name,spki,alg,sign_count,added) VALUES(?,?,?,?,?,?,?)",
                (cred, user["id"], str(d.get("name") or "Phone")[:60], spki, alg, count, time.time()))


def login_options(rp_id):
    """The phone itself offers the logins it has, so nothing about them is given out here."""
    return {"challenge": _challenge("login"), "rpId": rp_id, "userVerification": "required", "timeout": 120000}


def check_login(con, d, rp_id, origin):
    """The user whose face or fingerprint this is."""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec, padding
    try:
        raw, ad, sig = unb64u(d["clientDataJSON"]), unb64u(d["authenticatorData"]), unb64u(d["signature"])
        _client_data(raw, "webauthn.get", origin, "login")
        _, count = _auth_data(ad, rp_id)
    except (KeyError, TypeError, ValueError, AttributeError):
        raise FaceError("Face ID could not be checked. Try again.")
    k = con.execute("SELECT * FROM passkeys WHERE id=?", (str(d.get("id")),)).fetchone()
    u = k and con.execute("SELECT * FROM users WHERE id=? AND active=1", (k["user_id"],)).fetchone()
    if not u:
        raise FaceError("This Face ID was removed from the clinic app. Ask the doctor for a new set-up link.")
    key = serialization.load_der_public_key(bytes(k["spki"]))
    signed = ad + hashlib.sha256(raw).digest()
    try:
        if k["alg"] == -7:
            key.verify(sig, signed, ec.ECDSA(hashes.SHA256()))
        else:
            key.verify(sig, signed, padding.PKCS1v15(), hashes.SHA256())
    except InvalidSignature:
        raise FaceError("Face ID could not be checked. Try again.")
    if count and count <= k["sign_count"]:
        raise FaceError("This Face ID key looks copied, so it was refused.")
    con.execute("UPDATE passkeys SET sign_count=?, used=? WHERE id=?", (count, time.time(), k["id"]))
    return u


def devices(con, user_id):
    return [{"id": r["id"], "name": r["name"], "added": r["added"], "used": r["used"]}
            for r in con.execute("SELECT * FROM passkeys WHERE user_id=? ORDER BY added", (user_id,))]
