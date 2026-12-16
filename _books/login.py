"""Sign-in for Handral Books: Face ID / fingerprint (passkeys), a password, and "forgot password"
by email. Sessions last 30 days on each device and are renewed while it is used.

Requests that reach the app straight from the droplet itself (127.0.0.1, not through Caddy)
need no sign-in, so the updater, backups and tests work as before. Everything that comes
through Caddy from the internet needs a session; if no password is set up yet, it is refused.
"""
import base64
import hashlib
import hmac
import imaplib
import json
import os
import secrets
import threading
import time
from datetime import datetime
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

SESSION_DAYS = 30
COOKIE = "hb_session"
MIN_PASSWORD = 10
LOCK = threading.Lock()
FAILS = {}            # ip -> times of recent failed sign-ins
CHALLENGES = {}       # challenge -> (purpose, expires)
_connect = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS login_sessions(
  hash TEXT PRIMARY KEY, created REAL, expires REAL, seen REAL, device TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS passkeys(
  id TEXT PRIMARY KEY, name TEXT DEFAULT '', spki BLOB, alg INTEGER, sign_count INTEGER DEFAULT 0,
  added TEXT DEFAULT '', used TEXT DEFAULT '');
"""


def setup(connect):
    """connect() returns a sqlite3 connection to the books database."""
    global _connect
    _connect = connect
    con = connect()
    con.executescript(SCHEMA)
    con.commit()
    con.close()
    import_env_password()


def _get(con, key, default=""):
    r = con.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return r[0] if r else default


def _put(con, key, value):
    con.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", (key, value))


def b64u(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def unb64u(s):
    s = str(s)
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


# ---------- password ----------

def hash_password(pw, salt=None, iters=310000):
    salt = salt or secrets.token_bytes(16)
    h = hashlib.pbkdf2_hmac("sha256", pw.encode(), salt, iters)
    return f"pbkdf2${iters}${salt.hex()}${h.hex()}"


def check_password(pw, stored):
    try:
        _, iters, salt, h = stored.split("$")
        got = hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), int(iters))
        return hmac.compare_digest(got.hex(), h)
    except (ValueError, AttributeError):
        return False


def ready():
    """True once a password is set (sign-in is then required through Caddy)."""
    con = _connect()
    try:
        return bool(_get(con, "login_hash"))
    finally:
        con.close()


def import_env_password():
    """The droplet's setup (web.sh) hands the password over in BOOKS_LOGIN_PASSWORD. A new one
    there (sudo BOOKS_NEW_PASSWORD=1 handral-books-web) replaces the app's and signs everyone out."""
    pw = os.environ.get("BOOKS_LOGIN_PASSWORD", "")
    if not pw:
        return
    sha = hashlib.sha256(pw.encode()).hexdigest()
    con = _connect()
    with LOCK:
        if _get(con, "login_env_sha") != sha:
            _put(con, "login_hash", hash_password(pw))
            _put(con, "login_env_sha", sha)
            con.execute("DELETE FROM login_sessions")
            con.commit()
    con.close()


def set_password(pw):
    if len(pw or "") < MIN_PASSWORD:
        raise ValueError(f"Use at least {MIN_PASSWORD} characters.")
    con = _connect()
    with LOCK:
        _put(con, "login_hash", hash_password(pw))
        con.execute("DELETE FROM login_sessions")
        con.commit()
    con.close()


def too_many(ip):
    now = time.time()
    with LOCK:
        recent = [t for t in FAILS.get(ip, []) if now - t < 900]
        FAILS[ip] = recent
        everyone = sum(1 for v in FAILS.values() for t in v if now - t < 3600)
    return len(recent) >= 8 or everyone >= 60


def failed(ip):
    with LOCK:
        FAILS.setdefault(ip, []).append(time.time())


def password_login(pw, ip, device):
    if too_many(ip):
        raise PermissionError("Too many tries. Wait 15 minutes, or use Forgot password.")
    con = _connect()
    stored = _get(con, "login_hash")
    con.close()
    if not stored or not check_password(pw or "", stored):
        failed(ip)
        raise PermissionError("That password is not right.")
    return new_session(device)


# ---------- sessions ----------

def _h(token):
    return hashlib.sha256(token.encode()).hexdigest()


def new_session(device=""):
    token = secrets.token_urlsafe(32)
    now = time.time()
    con = _connect()
    with LOCK:
        con.execute("DELETE FROM login_sessions WHERE expires<?", (now,))
        con.execute("INSERT INTO login_sessions VALUES(?,?,?,?,?)",
                    (_h(token), now, now + SESSION_DAYS * 86400, now, (device or "")[:120]))
        con.commit()
    con.close()
    return token


def check_session(token):
    if not token:
        return False
    now = time.time()
    con = _connect()
    r = con.execute("SELECT expires, seen FROM login_sessions WHERE hash=?", (_h(token),)).fetchone()
    ok = bool(r) and r[0] > now
    if ok and now - r[1] > 3600:  # renew while in use
        with LOCK:
            con.execute("UPDATE login_sessions SET seen=?, expires=? WHERE hash=?",
                        (now, now + SESSION_DAYS * 86400, _h(token)))
            con.commit()
    con.close()
    return ok


def end_session(token, everywhere=False):
    con = _connect()
    with LOCK:
        if everywhere:
            con.execute("DELETE FROM login_sessions")
        elif token:
            con.execute("DELETE FROM login_sessions WHERE hash=?", (_h(token),))
        con.commit()
    con.close()


# ---------- passkeys (Face ID, Touch ID, fingerprint, Windows Hello) ----------

def cbor(data, i=0):
    """Decode one CBOR item (enough for WebAuthn). Returns (value, next index)."""
    b = data[i]
    major, info = b >> 5, b & 31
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
    if major == 2:
        return bytes(data[i:i + n]), i + n
    if major == 3:
        return data[i:i + n].decode(), i + n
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
            v, i = cbor(data, i)
            out[k] = v
        return out, i
    if major == 7:
        return {20: False, 21: True, 22: None}.get(info), i
    raise ValueError("Unsupported CBOR")


def _challenge(purpose):
    c = b64u(secrets.token_bytes(32))
    now = time.time()
    with LOCK:
        for k in [k for k, v in CHALLENGES.items() if v[1] < now]:
            del CHALLENGES[k]
        CHALLENGES[c] = (purpose, now + 300)
    return c


def _use_challenge(c, purpose):
    with LOCK:
        v = CHALLENGES.pop(c, None)
    if not v or v[0] != purpose or v[1] < time.time():
        raise PermissionError("This Face ID request has expired. Try again.")


def _client_data(raw, kind, origin):
    cd = json.loads(raw)
    if cd.get("type") != kind:
        raise PermissionError("Unexpected Face ID response.")
    if cd.get("origin") != origin:
        raise PermissionError("Face ID was set up for a different web address.")
    return cd


def _auth_data(ad, rp_id):
    if ad[:32] != hashlib.sha256(rp_id.encode()).digest():
        raise PermissionError("Face ID was set up for a different web address.")
    flags = ad[32]
    if not flags & 1 or not flags & 4:  # user present and verified (Face ID / fingerprint / PIN)
        raise PermissionError("The device did not check your face or fingerprint.")
    return flags, int.from_bytes(ad[33:37], "big")


def register_options(rp_id, rp_name="Handral Books"):
    con = _connect()
    ids = [r[0] for r in con.execute("SELECT id FROM passkeys")]
    con.close()
    return dict(challenge=_challenge("register"), rp=dict(id=rp_id, name=rp_name),
                user=dict(id=b64u(b"handral-books-owner"), name="Handral Books", displayName="Handral Books"),
                pubKeyCredParams=[dict(type="public-key", alg=-7), dict(type="public-key", alg=-257)],
                authenticatorSelection=dict(authenticatorAttachment="platform", userVerification="required",
                                            residentKey="preferred"),
                excludeCredentials=[dict(type="public-key", id=i) for i in ids],
                attestation="none", timeout=120000)


def _public_key(cose):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec, rsa
    alg = cose.get(3)
    if cose.get(1) == 2 and alg == -7:
        key = ec.EllipticCurvePublicNumbers(int.from_bytes(cose[-2], "big"), int.from_bytes(cose[-3], "big"),
                                            ec.SECP256R1()).public_key()
    elif cose.get(1) == 3 and alg == -257:
        key = rsa.RSAPublicNumbers(int.from_bytes(cose[-2], "big"), int.from_bytes(cose[-1], "big")).public_key()
    else:
        raise ValueError("This device's key type is not supported.")
    return key.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo), alg


def register(d, rp_id, origin):
    cd = _client_data(unb64u(d["clientDataJSON"]), "webauthn.create", origin)
    _use_challenge(cd.get("challenge"), "register")
    att, _ = cbor(unb64u(d["attestationObject"]))
    ad = att["authData"]
    flags, count = _auth_data(ad, rp_id)
    if not flags & 64:
        raise ValueError("The device sent no key.")
    n = int.from_bytes(ad[53:55], "big")
    cred_id = b64u(ad[55:55 + n])
    cose, _ = cbor(ad, 55 + n)
    spki, alg = _public_key(cose)
    con = _connect()
    with LOCK:
        con.execute("INSERT OR REPLACE INTO passkeys(id,name,spki,alg,sign_count,added) VALUES(?,?,?,?,?,?)",
                    (cred_id, (d.get("name") or "This device")[:60], spki, alg, count,
                     datetime.now().strftime("%Y-%m-%d %H:%M")))
        con.commit()
    con.close()
    return dict(id=cred_id)


def login_options(rp_id):
    con = _connect()
    ids = [r[0] for r in con.execute("SELECT id FROM passkeys")]
    con.close()
    return dict(challenge=_challenge("login"), rpId=rp_id, userVerification="required", timeout=120000,
                allowCredentials=[dict(type="public-key", id=i) for i in ids], any=bool(ids))


def passkey_login(d, rp_id, origin, ip, device):
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec, padding
    if too_many(ip):
        raise PermissionError("Too many tries. Wait 15 minutes.")
    raw = unb64u(d["clientDataJSON"])
    cd = _client_data(raw, "webauthn.get", origin)
    _use_challenge(cd.get("challenge"), "login")
    con = _connect()
    r = con.execute("SELECT spki, alg, sign_count FROM passkeys WHERE id=?", (d.get("id"),)).fetchone()
    con.close()
    if not r:
        failed(ip)
        raise PermissionError("This device's Face ID is not set up here (it may have been removed). "
                              "Sign in with the password, then turn Face ID on again.")
    ad = unb64u(d["authenticatorData"])
    _, count = _auth_data(ad, rp_id)
    key = serialization.load_der_public_key(bytes(r[0]))
    signed = ad + hashlib.sha256(raw).digest()
    try:
        if r[1] == -7:
            key.verify(unb64u(d["signature"]), signed, ec.ECDSA(hashes.SHA256()))
        else:
            key.verify(unb64u(d["signature"]), signed, padding.PKCS1v15(), hashes.SHA256())
    except InvalidSignature:
        failed(ip)
        raise PermissionError("Face ID could not be checked. Try again or use the password.")
    if count and r[2] and count <= r[2]:
        raise PermissionError("This Face ID key looks copied; it was refused. Remove it and set it up again.")
    con = _connect()
    with LOCK:
        con.execute("UPDATE passkeys SET sign_count=?, used=? WHERE id=?",
                    (count, datetime.now().strftime("%Y-%m-%d %H:%M"), d["id"]))
        con.commit()
    con.close()
    return new_session(device)


def passkeys():
    con = _connect()
    rows = [dict(id=r[0], name=r[1], added=r[2], used=r[3])
            for r in con.execute("SELECT id, name, added, used FROM passkeys ORDER BY added")]
    con.close()
    return rows


def remove_passkey(pid):
    con = _connect()
    with LOCK:
        con.execute("DELETE FROM passkeys WHERE id=?", (pid,))
        con.commit()
    con.close()


# ---------- forgot password ----------

def mask(addr):
    name, _, dom = addr.partition("@")
    return (name[:2] + "•" * max(len(name) - 2, 1)) + "@" + dom


def forgot(origin, user, app_password):
    """Put a one-time reset link (valid 30 minutes) in the owner's Gmail inbox. Gmail's own IMAP
    connection is used (the one that already reads statements), as droplets can't send mail."""
    if not user or not app_password:
        raise ValueError("Gmail is not connected in the app, so no link can be sent. On the droplet run:\n"
                         "sudo BOOKS_NEW_PASSWORD=1 handral-books-web\nIt prints a new password.")
    con = _connect()
    last = float(_get(con, "reset_sent", "0") or 0)
    if time.time() - last < 120:
        con.close()
        return dict(sent=mask(user), again=True)
    token = secrets.token_urlsafe(32)
    with LOCK:
        _put(con, "reset_hash", _h(token))
        _put(con, "reset_expires", str(time.time() + 1800))
        _put(con, "reset_sent", str(time.time()))
        con.commit()
    con.close()
    link = f"{origin}/reset?t={token}"
    msg = EmailMessage()
    msg["From"] = f"Handral Books <{user}>"
    msg["To"] = user
    msg["Subject"] = "Handral Books: reset your password"
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid()
    msg.set_content(f"Someone (hopefully you) asked to reset the Handral Books password.\n\n"
                    f"Open this link within 30 minutes to choose a new one:\n{link}\n\n"
                    f"If it wasn't you, ignore this email; the password stays as it is.\n")
    M = imaplib.IMAP4_SSL("imap.gmail.com", timeout=30)
    try:
        M.login(user, app_password)
        M.append("INBOX", "", imaplib.Time2Internaldate(time.time()), msg.as_bytes())
    finally:
        try:
            M.logout()
        except Exception:
            pass
    return dict(sent=mask(user))


def reset(token, pw, device):
    con = _connect()
    h, exp = _get(con, "reset_hash"), float(_get(con, "reset_expires", "0") or 0)
    con.close()
    if not token or not h or not hmac.compare_digest(_h(token), h) or exp < time.time():
        raise PermissionError("This link has expired or was already used. Ask for a new one.")
    set_password(pw)  # also signs out every device
    con = _connect()
    with LOCK:
        _put(con, "reset_hash", "")
        con.commit()
    con.close()
    return new_session(device)


# ---------- pages ----------

LOGIN_PAGE = r"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="robots" content="noindex">
<title>Handral Books · Sign in</title>
<style>
*{box-sizing:border-box}
body{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;background:#f4f1e6;
font:16px/1.45 -apple-system,"Segoe UI",Roboto,Arial,sans-serif;color:#1d2622;padding:16px}
.card{background:#fffdf6;border:1px solid #cfc8b2;border-radius:10px;max-width:380px;width:100%;padding:24px;box-shadow:0 2px 8px #0001}
h1{font-size:20px;margin:0 0 4px;color:#1d4f5c}
p{margin:6px 0 14px;color:#61706a;font-size:14px}
button,input{font:inherit;width:100%;border-radius:8px;padding:12px;border:1px solid #cfc8b2}
button{background:#1d4f5c;color:#fff;border-color:#1d4f5c;cursor:pointer;font-weight:600;margin-top:8px}
button.alt{background:#fff;color:#1d4f5c}
button:disabled{opacity:.6}
input{background:#fff;margin-top:4px}
label{font-size:14px;color:#61706a;display:block;margin-top:10px}
.or{text-align:center;color:#61706a;font-size:13px;margin:16px 0 4px}
.msg{margin-top:12px;font-size:14px;white-space:pre-line}
.msg.bad{color:#a1261c}.msg.ok{color:#226a3a}
a{color:#1d4f5c;font-size:14px}
.links{display:flex;justify-content:space-between;margin-top:14px}
table{width:100%;border-collapse:collapse;font-size:14px;margin:8px 0}
td{padding:6px 4px;border-bottom:1px solid #eee7d3}
td button{width:auto;padding:4px 10px;margin:0;font-size:13px}
[hidden]{display:none!important}
</style></head><body><div class="card" id="card"></div>
<script>
const $=id=>document.getElementById(id);
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const b2u=b=>btoa(String.fromCharCode(...new Uint8Array(b))).replace(/\+/g,'-').replace(/\//g,'_').replace(/=+$/,'');
const u2b=s=>Uint8Array.from(atob(s.replace(/-/g,'+').replace(/_/g,'/')+'==='.slice((s.length+3)%4)),c=>c.charCodeAt(0));
async function post(p,b){const r=await fetch(p,{method:'POST',body:JSON.stringify(b||{})});
  const d=await r.json().catch(()=>({error:'The server sent something unexpected ('+r.status+')'}));if(!r.ok||d.error)throw new Error(d.error||r.statusText);return d;}
const params=new URLSearchParams(location.search);
const next=(n=>n&&n.startsWith('/')&&!n.startsWith('//')?n:'/')(params.get('next'));
const device=()=>{const u=navigator.userAgent;return /iPhone/.test(u)?'iPhone':/iPad/.test(u)?'iPad':/Android/.test(u)?'Android phone':/Mac/.test(u)?'Mac':/Windows/.test(u)?'Windows laptop':'This device';};
const hasPasskey=async()=>!!(window.PublicKeyCredential&&await PublicKeyCredential.isUserVerifyingPlatformAuthenticatorAvailable().catch(()=>false));
function msg(t,ok){const m=$('msg');m.textContent=t;m.className='msg '+(ok?'ok':'bad');}
async function faceLogin(){try{$('face').disabled=true;const o=await post('/api/auth/passkey/login-options');
    if(!o.any){msg('Face ID is not set up yet. Sign in with the password once; it then offers to turn Face ID on.');return;}
    const c=await navigator.credentials.get({publicKey:{challenge:u2b(o.challenge),rpId:o.rpId,userVerification:'required',timeout:o.timeout,
      allowCredentials:o.allowCredentials.map(x=>({type:'public-key',id:u2b(x.id)}))}});
    await post('/api/auth/passkey/login',{id:c.id,clientDataJSON:b2u(c.response.clientDataJSON),authenticatorData:b2u(c.response.authenticatorData),
      signature:b2u(c.response.signature),device:device()});
    localStorage.setItem('hb_face','1');location.href=next;}
  catch(e){msg(e.name==='NotAllowedError'?'Face ID was cancelled. Try again or use the password.':e.message);}
  finally{$('face').disabled=false;}}
async function turnOn(after){try{const o=await post('/api/auth/passkey/register-options');
    const c=await navigator.credentials.create({publicKey:{challenge:u2b(o.challenge),rp:o.rp,user:Object.assign({},o.user,{id:u2b(o.user.id)}),
      pubKeyCredParams:o.pubKeyCredParams,authenticatorSelection:o.authenticatorSelection,attestation:'none',timeout:o.timeout,
      excludeCredentials:o.excludeCredentials.map(x=>({type:'public-key',id:u2b(x.id)}))}});
    await post('/api/auth/passkey/register',{clientDataJSON:b2u(c.response.clientDataJSON),attestationObject:b2u(c.response.attestationObject),name:device()});
    localStorage.setItem('hb_face','1');after(true);}
  catch(e){msg(e.name==='InvalidStateError'?'Face ID is already on for this device.':e.name==='NotAllowedError'?'Cancelled.':e.message);after(false);}}
async function offerFace(){if(!(await hasPasskey())||localStorage.getItem('hb_face')){location.href=next;return;}
  $('card').innerHTML='<h1>Use Face ID next time?</h1><p>Sign in with your face or fingerprint on this '+esc(device()==='This device'?'device':device())+' instead of typing the password. '+
    'Your face never leaves the device.</p><button id="on">Turn on Face ID</button><button class="alt" id="skip">Not now</button><div id="msg" class="msg"></div>';
  $('on').onclick=()=>turnOn(ok=>{if(ok)location.href=next;});
  $('skip').onclick=()=>{localStorage.setItem('hb_face','skip');location.href=next;};}
async function loginView(){
  $('card').innerHTML='<h1>Handral Books</h1><p>Sign in to your books.</p>'+
    '<button id="face" hidden>Sign in with Face ID</button><div class="or" id="or" hidden>or with the password</div>'+
    '<form id="pf"><input type="text" name="username" value="owner" autocomplete="username" hidden>'+
    '<label for="pw">Password</label><input id="pw" type="password" autocomplete="current-password" required>'+
    '<button type="submit" id="go">Sign in</button></form>'+
    '<div class="links"><a href="#" id="forgot">Forgot password?</a></div><div id="msg" class="msg"></div>';
  if(await hasPasskey()){$('face').hidden=false;$('or').hidden=false;$('face').onclick=faceLogin;}
  $('pf').onsubmit=async e=>{e.preventDefault();$('go').disabled=true;
    try{await post('/api/auth/password',{password:$('pw').value,device:device()});offerFace();}
    catch(er){msg(er.message);}finally{if($('go'))$('go').disabled=false;}};
  $('forgot').onclick=async e=>{e.preventDefault();msg('Sending…',true);
    try{const d=await post('/api/auth/forgot');msg((d.again?'A link was sent a moment ago to ':'A reset link is in the Gmail inbox of ')+d.sent+
      '. Open it within 30 minutes. (Not there? Look in All Mail.)',true);}catch(er){msg(er.message);}};}
function resetView(){
  $('card').innerHTML='<h1>Choose a new password</h1><p>At least 10 characters. Every device is signed out; Face ID stays on.</p>'+
    '<form id="rf"><input type="text" name="username" value="owner" autocomplete="username" hidden>'+
    '<label for="p1">New password</label><input id="p1" type="password" autocomplete="new-password" required minlength="10">'+
    '<label for="p2">Again</label><input id="p2" type="password" autocomplete="new-password" required minlength="10">'+
    '<button type="submit" id="go">Save the new password</button></form><div id="msg" class="msg"></div>';
  $('rf').onsubmit=async e=>{e.preventDefault();if($('p1').value!==$('p2').value){msg('The two passwords are not the same.');return;}
    try{await post('/api/auth/reset',{token:params.get('t'),password:$('p1').value,device:device()});
      history.replaceState(null,'','/login');msg('Saved. Signing you in…',true);setTimeout(offerFace,700);}catch(er){msg(er.message);}};}
async function securityView(){
  const d=await fetch('/api/auth/passkeys').then(r=>r.json());
  if(d.error){location.href='/login?next=/security';return;}
  $('card').innerHTML='<h1>Sign-in and Face ID</h1><p>Devices that sign in with Face ID or fingerprint:</p>'+
    (d.passkeys.length?'<table>'+d.passkeys.map(k=>'<tr><td>'+esc(k.name)+'<br><small style="color:#61706a">added '+esc(k.added)+(k.used?', last used '+esc(k.used):'')+
      '</small></td><td style="text-align:right"><button class="alt" data-rm="'+esc(k.id)+'">Remove</button></td></tr>').join('')+'</table>':'<p>None yet.</p>')+
    '<button id="add" hidden>Turn on Face ID for this device</button>'+
    '<form id="cf"><input type="text" name="username" value="owner" autocomplete="username" hidden>'+
    '<label for="c0">Change password: current</label><input id="c0" type="password" autocomplete="current-password">'+
    '<label for="c1">New (at least 10 characters)</label><input id="c1" type="password" autocomplete="new-password">'+
    '<button type="submit" class="alt">Change password</button></form>'+
    '<button class="alt" id="out">Sign out of this device</button><button class="alt" id="all">Sign out everywhere</button>'+
    '<div class="links"><a href="/">Books app</a><a href="/move">Move books here from the laptop</a><a href="/tally">Tally view</a></div><div id="msg" class="msg"></div>';
  if(await hasPasskey()){$('add').hidden=false;$('add').onclick=()=>turnOn(ok=>{if(ok)securityView();});}
  document.querySelectorAll('[data-rm]').forEach(b=>b.onclick=async()=>{if(!confirm('Remove Face ID for this device?'))return;
    await post('/api/auth/passkeys/remove',{id:b.dataset.rm});localStorage.removeItem('hb_face');securityView();});
  $('cf').onsubmit=async e=>{e.preventDefault();try{await post('/api/auth/change',{current:$('c0').value,password:$('c1').value,device:device()});
    msg('Password changed. Other devices are signed out.',true);$('c0').value=$('c1').value='';}catch(er){msg(er.message);}};
  $('out').onclick=async()=>{await post('/api/auth/logout');location.href='/login';};
  $('all').onclick=async()=>{if(!confirm('Sign out every device, including this one?'))return;await post('/api/auth/logout',{everywhere:true});location.href='/login';};}
if(location.pathname==='/reset')resetView();else if(location.pathname==='/security')securityView();else loginView();
</script></body></html>
"""
