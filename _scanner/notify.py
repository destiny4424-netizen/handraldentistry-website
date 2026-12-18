"""Phone alerts: ntfy push notifications (recommended) or WhatsApp through CallMeBot.

ntfy (https://ntfy.sh): install the free ntfy app, subscribe to your private topic name (shown in Settings),
and alerts arrive as phone notifications within seconds. No account. Anyone who knows the topic name can read
it, so the scanner makes a long random one.
CallMeBot (WhatsApp): free but often slow to answer; kept as a second choice.

Messages go out one at a time from a background thread, so a slow or failed send never holds up a scan.
Settings (topic, number, key) stay in the settings file on the server.
"""
import json
import os
import queue
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

WA_URL = os.environ.get("OBS_WA_URL") or "https://api.callmebot.com/whatsapp.php"
NTFY = os.environ.get("OBS_NTFY_URL") or "https://ntfy.sh"
GAP = 2                                                # seconds between messages
_Q = queue.Queue()
LOG = []                                               # last few sends: (time, ok, text or error)


def new_topic():
    return "obs-" + secrets.token_urlsafe(12).replace("_", "x").replace("-", "y")


def clean_topic(t):
    t = str(t or "").strip()
    return t if 6 <= len(t) <= 64 and all(ch.isalnum() or ch in "-_" for ch in t) else None


def clean_phone(p):
    """'+91 98765 43210' -> '+919876543210' (None if it doesn't look like a phone number)."""
    p = "".join(ch for ch in str(p or "") if ch.isdigit() or ch == "+")
    if p and not p.startswith("+"):
        p = "+91" + p[-10:] if len(p) == 10 else "+" + p
    return p if 11 <= len(p) <= 16 and p[1:].isdigit() else None


def _post(url, data, headers, timeout):
    req = urllib.request.Request(url, data=data, headers=dict({"User-Agent": "scanner-alerts"}, **headers))
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, r.read(4000).decode("utf-8", "replace")


def send_ntfy(cfg, text, priority=3, timeout=15, extra=None):
    """Push one notification to the ntfy topic. Returns (ok, detail)."""
    server = (cfg.get("server") or NTFY).rstrip("/")
    lines = text.split("\n")
    one = len(lines) == 1
    msg = {"topic": cfg["topic"], "title": "Bank Nifty options" if one else lines[0][:120],
           "message": text if one else "\n".join(lines[1:]),
           "priority": priority}                       # 3 = normal: no priority arrows on the notification
    if cfg.get("click"):
        msg["click"] = cfg["click"]
    if extra:
        msg.update(extra)                              # action buttons, click link
    try:
        st, body = _post(server + "/", json.dumps(msg).encode("utf-8"), {"Content-Type": "application/json"}, timeout)
    except urllib.error.HTTPError as e:
        return False, f"ntfy answered {e.code}: {e.read(200).decode('utf-8', 'replace')}"
    except Exception as e:
        return False, f"couldn't reach ntfy: {e}"
    return (True, "sent") if st == 200 and '"id"' in body else (False, f"ntfy answered: {body[:160]}")


def send_whatsapp(cfg, text, timeout=20):
    """One WhatsApp message through CallMeBot. Returns (ok, detail)."""
    q = urllib.parse.urlencode({"phone": cfg["phone"], "text": text, "apikey": cfg["key"]})
    try:
        with urllib.request.urlopen(urllib.request.Request(f"{WA_URL}?{q}", headers={"User-Agent": "scanner-alerts"}),
                                    timeout=timeout) as r:
            body = r.read(2000).decode("utf-8", "replace")
    except Exception as e:
        return False, f"couldn't reach CallMeBot: {e}"
    low = body.lower()
    if "queued" in low or "sent" in low or "success" in low:
        return True, "sent"
    if "apikey" in low and ("invalid" in low or "wrong" in low or "not" in low):
        return False, "CallMeBot says the API key is wrong for this number"
    return False, "CallMeBot answered: " + " ".join(body.replace("<", " <").split())[:160]


def send_now(cfg, text, priority=3, extra=None):
    return send_ntfy(cfg, text, priority, extra=extra) if cfg.get("via") == "ntfy" else send_whatsapp(cfg, text)


def _worker(get_cfg):
    while True:
        text, priority, extra = _Q.get()
        cfg = get_cfg()
        if cfg:
            ok, detail = False, ""
            for attempt in range(3):
                ok, detail = send_now(cfg, text, priority, extra)
                if ok or "key is wrong" in detail:
                    break
                time.sleep(5 * (attempt + 1))
            LOG.append((time.time(), ok, text.split("\n")[0][:60] if ok else detail))
            del LOG[:-20]
        time.sleep(GAP)


def start(get_cfg):
    """get_cfg() -> the alert settings dict when alerts are on, else None."""
    threading.Thread(target=_worker, args=(get_cfg,), daemon=True).start()


def send(text, priority=3, extra=None):
    _Q.put((text, priority, extra))


def ladder(sl, t2, entry=None, t1=None, px=None, width=16):
    """Where price is between the stop and the target, as a small bar:
    SL ▕──┃──●───◆────▏ T2   (┃ entry · ◆ T1 · ● price now)."""
    try:
        span = t2 - sl
        if not span:
            return ""
        cells = ["─"] * width
        pos = lambda v: max(0, min(width - 1, round((v - sl) / span * (width - 1))))
        for v, ch in ((entry, "┃"), (t1, "◆"), (px, "●")):
            if v is not None:
                cells[pos(v)] = ch
        return f"SL ▕{''.join(cells)}▏ T2"
    except (TypeError, ZeroDivisionError):
        return ""


def row_ladder(row):
    return ladder(row.get("sl"), row.get("t2"), row.get("entry"), row.get("t1"), row.get("last"))


# ── Bank Nifty option trades → messages ───────────────────────────────────────────────────
def _n(v):
    return f"{v:,.0f}" if v is not None else "—"


def bnf_new(row, pick):
    """The 3 PM setup, locked in."""
    o, p = pick.get("option") or {}, pick["plan"]
    bull = pick["side"] == "bull"
    opt = (f"\nOption: BUY {o['label']} ~{o['entry']:.0f} · SL {o['sl']:.0f} · T1 {o['t1']:.0f} · T2 {o['t2']:.0f}"
           f"\n1 lot ({o.get('lot')}) risks ₹{o.get('risk_lot', 0):,}") if o else ""
    return (f"🏦 BANK NIFTY {'CALL' if bull else 'PUT'} setup confirmed ({p['basis'].split('· ')[-1]}, score {pick['score']:.0f})"
            f"\nEnter when BNF {'breaks above' if bull else 'breaks below'} {_n(p['entry'])} (next 2 sessions, after 9:30)"
            f"\nBNF SL {_n(p['sl'])} · T1 {_n(p['t1'])} (book half, SL to cost) · T2 {_n(p['t2'])}{opt}"
            + (f"\n⚠ {pick['caution']}" if pick.get("caution") else "")
            + "\n" + ladder(p["sl"], p["t2"], p["entry"], p["t1"], pick.get("price")) + "  ● now")


def stages(row):
    """Which stages a trade has reached: trig, t1, rev (intraday target cut), end."""
    return [k for k, v in (("trig", row.get("triggered_at")), ("t1", row.get("t1_at")),
                           ("rev", row.get("revised") and not row.get("exit_at")), ("end", row.get("exit_at"))) if v]


def _p(v):
    return f"{v:,.2f}" if v is not None else "—"


def _name(row, kind):
    if kind == "bnf":
        return "BANK NIFTY " + (row.get("option") or ("CE" if row["side"] == "bull" else "PE")), _n
    word = "BUY" if row["side"] == "bull" else "SELL"
    return f"{ {'swing': 'SWING', 'results': 'RESULTS'}.get(kind, 'INTRADAY')} {word} {row['symbol']}", _p


def trade_alerts(row, kind):
    """Messages for the stages this trade reached since the last alert (marks them sent).
    kind: "bnf" (Bank Nifty option), "swing" (equity swing) or "intra" (intraday).
    A trade from before alerts existed is marked as already sent."""
    if "wa" not in row:
        row["wa"] = stages(row)
        return []
    sent, out = row["wa"], []
    st = row.get("status") or ""
    name, f = _name(row, kind)
    res = row.get("result_r")
    tail = f" · result {res:+.2f}R" if res is not None else ""
    lvl = "BNF" if kind == "bnf" else "price"
    for k in stages(row):
        if k in sent:
            continue
        sent.append(k)
        n0 = len(out)
        if k == "trig":
            what = f"BUY {row.get('option')}" if kind == "bnf" and row.get("option") else name
            out.append(f"🟢 Entry triggered · {what}\n{lvl} crossed {f(row['entry'])} · SL {f(row['sl'])} · "
                       f"T1 {f(row['t1'])} · T2 {f(row['t2'])}")
        elif k == "t1":
            out.append(f"🎯 T1 hit · {name}\nT1 {f(row['t1'])} reached: book half, move the stop to cost ({f(row['entry'])}).")
        elif k == "rev":
            out.append(f"⚠ Momentum slowing · {name}\n{row['revised']}")
        elif st.startswith(("T2 hit", "Target hit")):
            out.append(f"✅ Target hit · {name}\nT2 {f(row['t2'])} reached: exit the rest{tail}")
        elif st.startswith("Stopped at cost"):
            out.append(f"⚪ Back to cost · {name}\nStopped at cost after T1: exit the rest{tail}")
        elif st.startswith("SL hit"):
            out.append(f"🔴 Stop hit · {name}\nStop {f(row['sl'])} hit: exit{tail}")
        elif st.startswith(("Exited", "Booked rest")):
            out.append(f"🟠 Exit now · {name}\n{row.get('revised') or st}{tail}")
        elif st.startswith("Closed at 3:15"):
            out.append(f"⏱ Square off · {name}\n3:15 PM: close the trade{tail}")
        elif st.startswith("Time stop"):
            out.append(f"⏱ Time exit · {name}\n{st}: exit at market{tail}")
        elif st.startswith("Skipped"):
            out.append(f"⏭ Skipped · {name}\nOpened more than half the stop distance past the entry {f(row['entry'])}: "
                       "don't chase it.")
        elif st.startswith("Cancelled"):
            out.append(f"➖ Cancelled · {name}\nThe stop broke before the entry: don't take it.")
        elif st.startswith("Not triggered") and kind != "intra":
            out.append(f"➖ Not triggered · {name}\nEntry {f(row['entry'])} didn't trigger in time: setup cancelled.")
        if len(out) > n0:
            if k in ("trig", "t1", "rev") and row_ladder(row):
                out[-1] += "\n" + row_ladder(row) + "  ● now"
            out[-1] = (k, out[-1])
    return out


def retest_alert(row, kind, next_open=False):
    """The trade's entry level broke, price came back to it and held: the one alert to act on."""
    name, f = _name(row, kind)
    rt = row.get("rt") or {}
    bull = row["side"] == "bull"
    lvl = "Bank Nifty" if kind == "bnf" else "price"
    what = f"BUY {row.get('option')}" if kind == "bnf" and row.get("option") else name
    act = (f"Buy at the next open only if it opens {'above' if bull else 'below'} {f(row['entry'])}"
           if next_open else f"{'Buy' if bull else 'Sell'} now near {f(rt.get('price'))}")
    o = row.get("option") if isinstance(row.get("option"), dict) else row.get("opt_plan") or {}
    txt = (f"✅ Retest done · {what}\n{lvl} broke {f(row['entry'])}, came back to {f(rt.get('low'))} and held "
           f"(closed {f(rt.get('price'))}).\n{act} · SL {f(row['sl'])} · T1 {f(row['t1'])} · T2 {f(row['t2'])}")
    if o.get("label"):
        txt += f"\nOption: {o['label']}"
    lad = row_ladder(row)
    return txt + ("\n" + lad + "  ● now" if lad else "")


def bnf_alerts(row):
    return [t for _, t in trade_alerts(row, "bnf")]


def intra_new(pick):
    """A new intraday pick, locked into today's trades."""
    p, z, o = pick["plan"], pick.get("size") or {}, pick.get("option") or {}
    bull = pick["side"] == "bull"
    return (f"📈 Intraday {'BUY' if bull else 'SELL'} · {pick['symbol']}"
            f"\n{'Buy above' if bull else 'Sell below'} {_p(p['entry'])} · SL {_p(p['sl'])} · T1 {_p(p['t1'])} · T2 {_p(p['t2'])}"
            f"\n{p.get('basis') or ''}"
            + (f" · {z['qty']} shares, risk ₹{z['risk']:,}" if z.get("qty") else "")
            + (f"\nOption: {o['label']} ~{o['entry']:.2f} · SL {o['sl']:.2f}" if o.get("label") else "")
            + "\n" + ladder(p["sl"], p["t2"], p["entry"], p["t1"], pick.get("price")) + "  ● now")


def swing_new(pick):
    """The 3 PM swing pick, locked in."""
    p, z = pick["plan"], pick.get("size") or {}
    bull = pick["side"] == "bull"
    return (f"🌙 Swing {'BUY' if bull else 'SELL'} · {pick['symbol']} (score {pick['score']:.0f})"
            f"\n{'Buy above' if bull else 'Sell below'} {_p(p['entry'])} within 3 sessions · SL {_p(p['sl'])} · "
            f"T1 {_p(p['t1'])} · T2 {_p(p['t2'])}"
            f"\n{pick.get('zone_text') or ''} · {pick.get('signal') or ''}"
            + (f"\n{z['qty']} shares, risk ₹{z['risk']:,}" if z.get("qty") else "")
            + "\n" + ladder(p["sl"], p["t2"], p["entry"], p["t1"], pick.get("price")) + "  ● now")


def results_new(pick):
    """A results breakout, locked in at the close."""
    p, z = pick["plan"], pick.get("size") or {}
    return (f"🚀 Results breakout · {pick['symbol']} (score {pick['score']:.0f})"
            f"\nResults {pick['result_day']} {pick['react_pct']:+.1f}% · new 52W high on {pick['breakout_day']} · "
            f"volume {pick['vol_x']}x"
            f"\nBuy above {_p(p['entry'])} within 5 sessions · SL {_p(p['sl'])} ({p['risk_pct']}%) · T1 {_p(p['t1'])} · T2 {_p(p['t2'])}"
            + (f"\n{z['qty']} shares, risk ₹{z['risk']:,}" if z.get("qty") else "")
            + "\n" + ladder(p["sl"], p["t2"], p["entry"], p["t1"], pick.get("price")) + "  ● now")


def priority_of(text):
    """Normal priority for every alert (no red priority arrows); the sound is the ntfy app's default."""
    return 3
