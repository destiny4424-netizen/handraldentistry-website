"""Video Notes: paste a link to a video (YouTube, Instagram, Facebook, X, any website), get it back as written
notes with pictures from the video, in English (or another language chosen in Settings), whatever language it is in.

    python3 server.py             http://localhost:3100

Each link is one job, done one at a time in the background:
  1. pipeline.fetch       yt-dlp downloads the video (720p or less) and the site's subtitles, if any
  2. pipeline.frames      ffmpeg takes a picture at each scene change, and at least every so often
  3. pipeline.transcript  the subtitles, else speech-to-text on this machine (faster-whisper, any language)
  4. analyse              Claude reads the transcript, looks at the pictures and writes the report
The video file is deleted once the pictures and transcript are taken; the pictures and the report are kept
(Delete removes them). Without a Claude key, a plain report stands in (transcript cut at the pictures).

Environment:
  VN_HOST / VN_PORT      where to listen (127.0.0.1:3100)
  VN_DATA_DIR            settings, jobs, speech-to-text models (~/.video-notes)
  ANTHROPIC_API_KEY      Claude key, if not saved in Settings
  VN_BASE_URL            Claude API address (testing)
  VN_ALLOW_LOCAL=1       allow links to this machine and private networks (testing only)
Needs: ffmpeg, and the Python packages yt-dlp and anthropic (faster-whisper for speech-to-text).
"""
import base64
import html
import json
import os
import queue
import re
import secrets
import shutil
import sys
import threading
import traceback
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

import analyse
import pipeline
from pipeline import fmt_time

HERE = Path(__file__).resolve().parent
HOST = os.environ.get("VN_HOST", "127.0.0.1")
PORT = int(os.environ.get("VN_PORT", "3100"))
DATA = Path(os.environ.get("VN_DATA_DIR") or Path.home() / ".video-notes")
ALLOW_LOCAL = os.environ.get("VN_ALLOW_LOCAL") == "1"
BASE_URL = os.environ.get("VN_BASE_URL") or None
JOBS_DIR = DATA / "jobs"
SETTINGS_FILE = DATA / "settings.json"
COOKIES = DATA / "cookies.txt"
DEFAULTS = {"model": analyse.DEFAULT_MODEL, "report_language": "English", "max_minutes": 90, "daily_limit": 30,
            "whisper_model": pipeline.default_whisper()}
LANGUAGES = ["English", "Hindi", "Kannada", "Tamil", "Telugu", "Malayalam", "Marathi", "Bengali", "Gujarati",
             "Punjabi", "Urdu", "Arabic", "Spanish", "French", "German", "Portuguese", "Russian", "Chinese",
             "Japanese", "Korean", "Indonesian", "Turkish", "Italian"]

JOBS_DIR.mkdir(parents=True, exist_ok=True)
LOCK = threading.Lock()
JOBS = {}
WORK = queue.Queue()


# ── Settings ─────────────────────────────────────────────────────────────────────────────────
def load_json(p, default):
    try:
        return json.loads(Path(p).read_text())
    except (OSError, ValueError):
        return default


def save_json(p, d):
    p = Path(p)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1))
    os.chmod(tmp, 0o600)
    os.replace(tmp, p)


def settings():
    s = dict(DEFAULTS)
    s.update(load_json(SETTINGS_FILE, {}))
    s["key"] = s.get("anthropic_key") or os.environ.get("ANTHROPIC_API_KEY") or ""
    return s


def save_settings(**changes):
    with LOCK:
        s = load_json(SETTINGS_FILE, {})
        s.update(changes)
        save_json(SETTINGS_FILE, {k: v for k, v in s.items() if v not in (None, "")})


# ── Jobs ─────────────────────────────────────────────────────────────────────────────────────
def job_dir(jid):
    return JOBS_DIR / jid


def save_job(job):
    save_json(job_dir(job["id"]) / "job.json", job)


class Deleted(Exception):
    """The job was deleted while it was being worked on."""


def update(job, **kw):
    with LOCK:
        if job.get("status") == "deleted":
            raise Deleted()
        job.update(kw)
        save_job(job)


def job_title(j):
    """The name the person gave the notes, else the report's title, else the video's."""
    return j.get("title") or (j.get("report") or {}).get("title") or (j.get("info") or {}).get("title") or ""


def load_jobs():
    for d in JOBS_DIR.iterdir():
        j = load_json(d / "job.json", None)
        if not isinstance(j, dict) or "id" not in j:
            continue
        if j.get("status") in ("queued", "working"):        # the server stopped part way: start it again,
            if j.get("tries", 0) >= 2:                       # but not a video that stopped it twice already
                j.update(status="error", stage="Stopped", error=(
                    "The server stopped twice while working on this video, perhaps from running out of memory. "
                    "Try again, or try a shorter video, or Fast speech-to-text in Settings."))
                save_job(j)
            else:
                j.update(status="queued", stage="Waiting")
                WORK.put(j["id"])
        JOBS[j["id"]] = j


def today_count():
    day = datetime.now().strftime("%Y-%m-%d")
    return sum(1 for j in JOBS.values() if j.get("created", "").startswith(day))


def summary(j):
    info = j.get("info") or {}
    rep = j.get("report") or {}
    thumb = j["frames"][0]["file"] if j.get("frames") else None
    return {"id": j["id"], "url": j["url"], "created": j.get("created"), "status": j["status"],
            "stage": j.get("stage"), "error": j.get("error"), "title": job_title(j),
            "site": info.get("extractor_key"), "duration": info.get("duration"), "thumb": thumb}


def new_job(url):
    jid = datetime.now().strftime("%y%m%d-%H%M%S-") + secrets.token_hex(3)
    job_dir(jid).mkdir(parents=True)
    j = {"id": jid, "url": url, "created": datetime.now().isoformat(timespec="seconds"), "status": "queued",
         "stage": "Waiting"}
    with LOCK:
        JOBS[jid] = j
        save_job(j)
    WORK.put(jid)
    return j


def run_job(j):
    s = settings()
    folder = job_dir(j["id"])
    progress = lambda text: update(j, stage=text)  # noqa: E731
    update(j, status="working", stage="Starting", error=None, tries=j.get("tries", 0) + 1)
    if not j.get("frames_done"):
        work = folder / "download"
        shutil.rmtree(work, ignore_errors=True)
        shutil.rmtree(folder / "frames", ignore_errors=True)
        try:
            got = pipeline.fetch(j["url"], work, COOKIES, int(s["max_minutes"]), progress)
            update(j, info=got["info"])
            frames = pipeline.frames(got["video"], folder, progress)
            tr = pipeline.transcript(got, s["whisper_model"], DATA / "models", progress)
            update(j, frames=frames, transcript=tr, frames_done=True)
        finally:
            shutil.rmtree(work, ignore_errors=True)       # the video itself isn't kept
    analyse_job(j, s)


def analyse_job(j, s=None):
    s = s or settings()
    tr = j.get("transcript") or {"segments": []}
    if s["key"]:
        update(j, status="working", stage="Claude is writing the notes")
        report = analyse.with_claude(s["key"], j.get("info") or {}, tr, j.get("frames") or [],
                                     job_dir(j["id"]) / "frames", s["model"], s["report_language"], BASE_URL)
    else:
        report = analyse.plain(j.get("info") or {}, tr, j.get("frames") or [])
    update(j, report=report, status="done", stage="Done", tries=0, finished=datetime.now().isoformat(timespec="seconds"))


def worker():
    while True:
        jid = WORK.get()
        j = JOBS.get(jid)
        if not j or j.get("status") == "deleted":
            continue
        try:
            if j.get("reanalyse"):
                update(j, reanalyse=False)
                analyse_job(j)
            else:
                run_job(j)
        except Deleted:
            shutil.rmtree(job_dir(jid), ignore_errors=True)   # anything written after the delete
        except (pipeline.VideoError, analyse.AnalyseError) as e:
            fail(j, str(e))
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            fail(j, f"Something went wrong: {e}"[:400])


def fail(j, error):
    try:
        update(j, status="error", stage="Stopped", error=error)
    except (Deleted, OSError):
        shutil.rmtree(job_dir(j["id"]), ignore_errors=True)


# ── The report as HTML ───────────────────────────────────────────────────────────────────────
REPORT_CSS = """
.vn-report{font:16px/1.6 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,"Noto Sans",sans-serif;color:#1d1d1f;max-width:820px;margin:0 auto}
.vn-report h1{font-size:1.6em;line-height:1.25;margin:.2em 0 .3em}
.vn-report h2{font-size:1.15em;margin:1.6em 0 .4em;border-top:1px solid #e3e3e8;padding-top:1em}
.vn-report h3{font-size:1.05em;margin:1.6em 0 .2em}
.vn-report .meta{color:#6e6e73;font-size:.9em}
.vn-report .meta a{color:inherit}
.vn-report .time{display:inline-block;font:600 .8em ui-monospace,Menlo,monospace;background:#eef1ff;color:#3346c8;border-radius:6px;padding:1px 6px;margin-right:6px;text-decoration:none}
.vn-report figure{margin:.8em 0 1em;max-width:640px}
.vn-report figure img{width:100%;height:auto;border-radius:10px;display:block;background:#f2f2f5}
.vn-report figcaption{font-size:.88em;color:#55555a;margin-top:.35em}
.vn-report .pics{display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:10px}
.vn-report ul{padding-left:1.2em}
.vn-report details{margin-top:1.5em}
.vn-report .tr p{margin:.2em 0;font-size:.92em}
.vn-report .by{color:#8e8e93;font-size:.8em;margin-top:2em}
@media print{.vn-report figure,.vn-report .pics{break-inside:avoid}.vn-report details{display:none}}
"""


def time_link(url, t):
    """A link that opens the video at that moment (YouTube and Vimeo understand the time in the link)."""
    t = int(t or 0)
    m = re.search(r"youtube\.com/shorts/([\w-]+)", url or "")
    if m:                                           # Shorts can't open at a time; the normal player can
        return f"https://www.youtube.com/watch?v={m.group(1)}&t={t}s"
    if re.search(r"(youtube\.com|youtu\.be)/", url or ""):
        return url + ("&" if "?" in url else "?") + f"t={t}s"
    if "vimeo.com/" in (url or ""):
        return url + f"#t={t}s"
    return url


def report_html(j, inline=False):
    rep, info, e = j.get("report") or {}, j.get("info") or {}, html.escape
    frames = {f["id"]: f for f in j.get("frames") or []}
    url = info.get("webpage_url") or j["url"]

    def img(fid):
        f = frames[fid]
        if inline:
            data = base64.b64encode((job_dir(j["id"]) / "frames" / f["file"]).read_bytes()).decode()
            return f"data:image/jpeg;base64,{data}"
        return f"api/jobs/{j['id']}/frames/{f['file']}"

    meta = [x for x in (info.get("uploader") or info.get("channel"), info.get("extractor_key"),
                        fmt_time(info["duration"]) if info.get("duration") else None,
                        f"spoken in {rep['language']}" if rep.get("language") not in (None, "", "none", "unknown") else None) if x]
    out = [f'<article class="vn-report"><h1>{e(job_title(j) or "Video")}</h1>',
           f'<div class="meta">{" · ".join(e(str(m)) for m in meta)}<br>'
           f'<a href="{e(url)}" target="_blank" rel="noopener">{e(url)}</a></div>']
    if rep.get("summary"):
        out.append(f"<h2>Summary</h2><p>{e(rep['summary'])}</p>")
    if rep.get("key_points"):
        out.append("<h2>Key points</h2><ul>" + "".join(f"<li>{e(p)}</li>" for p in rep["key_points"]) + "</ul>")
    if rep.get("sections"):
        out.append("<h2>The video, part by part</h2>")
    for s in rep.get("sections", []):
        out.append(f'<h3><a class="time" href="{e(time_link(url, s.get("start")))}" target="_blank" rel="noopener">'
                   f'{fmt_time(s.get("start"))}</a>{e(s.get("heading", ""))}</h3>')
        figs = [f for f in s.get("frames", []) if f.get("id") in frames]
        paras = [p for p in re.split(r"\n\s*\n|\n", s.get("text", "")) if p.strip()]
        if figs:
            pics = "".join(f'<figure><img src="{img(f["id"])}" alt="{e(f.get("caption", ""))}" loading="lazy">'
                           f'<figcaption>{e(fmt_time(frames[f["id"]]["t"]))} · {e(f.get("caption", ""))}'
                           f'</figcaption></figure>' for f in figs)
            out.append(f'<div class="pics">{pics}</div>' if len(figs) > 1 else pics)
        out.append("".join(f"<p>{e(p)}</p>" for p in paras))
    if rep.get("on_screen_text"):
        out.append("<h2>Text shown on screen</h2><ul>" +
                   "".join(f"<li>{e(t)}</li>" for t in rep["on_screen_text"]) + "</ul>")
    tr = j.get("transcript") or {}
    if tr.get("segments"):
        how = "the website's subtitles" if tr.get("source") == "subtitles" else "speech-to-text"
        out.append(f'<details><summary>What is said, word for word ({e(tr.get("language") or "")}, from {how})'
                   '</summary><div class="tr">' +
                   "".join(f'<p><span class="time">{fmt_time(x["start"])}</span>{e(x["text"])}</p>'
                           for x in tr["segments"]) + "</div></details>")
    elif tr.get("source") == "none":
        out.append('<p class="meta">No transcript: ' +
                   ("no speech was found." if pipeline.whisper_available() else
                    "the site had no subtitles and speech-to-text isn't installed on the server.") + "</p>")
    out.append(f'<div class="by">Notes by {e(rep.get("by", ""))} · {e(j.get("finished", "")[:16].replace("T", " "))}'
               "</div></article>")
    return "".join(out)


def report_page(j):
    title = html.escape(job_title(j) or "Video notes")
    return (f'<!DOCTYPE html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,'
            f'initial-scale=1"><title>{title}</title><style>body{{margin:24px 16px;background:#fff}}{REPORT_CSS}'
            f'</style></head><body>{report_html(j, inline=True)}</body></html>')


def report_text(j):
    rep = j.get("report") or {}
    lines = [job_title(j), (j.get("info") or {}).get("webpage_url") or j["url"], ""]
    if rep.get("summary"):
        lines += ["SUMMARY", rep["summary"], ""]
    if rep.get("key_points"):
        lines += ["KEY POINTS"] + [f"- {p}" for p in rep["key_points"]] + [""]
    for s in rep.get("sections", []):
        lines += [f"[{fmt_time(s.get('start'))}] {s.get('heading', '')}", s.get("text", ""), ""]
    if rep.get("on_screen_text"):
        lines += ["TEXT ON SCREEN"] + [f"- {t}" for t in rep["on_screen_text"]]
    return "\n".join(lines).strip() + "\n"


# ── Web ──────────────────────────────────────────────────────────────────────────────────────
def state():
    s = settings()
    with LOCK:
        jobs = sorted((summary(j) for j in JOBS.values()), key=lambda j: j["created"], reverse=True)
    return {"settings": {"has_key": bool(s["key"]), "model": s["model"], "report_language": s["report_language"],
                         "max_minutes": s["max_minutes"], "daily_limit": s["daily_limit"],
                         "has_cookies": COOKIES.exists(), "whisper_model": s["whisper_model"]},
            "speech_to_text": pipeline.whisper_available(), "languages": LANGUAGES,
            "memory_mb": pipeline.memory_mb(),
            "today": today_count(), "jobs": jobs}


class Handler(BaseHTTPRequestHandler):
    server_version = "VideoNotes"

    def log_message(self, fmt, *args):
        pass

    def send(self, code, body, ctype="application/json", extra=None):
        if not isinstance(body, bytes):
            body = (json.dumps(body, ensure_ascii=False) if ctype == "application/json" else str(body)).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def json_body(self, limit=200_000):
        n = int(self.headers.get("Content-Length") or 0)
        if n > limit:
            return None
        try:
            d = json.loads(self.rfile.read(n) or b"{}")
            return d if isinstance(d, dict) else None
        except ValueError:
            return None

    def job(self, jid):
        j = JOBS.get(jid)
        if not j:
            self.send(404, {"error": "That report is gone."})
        return j

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/healthz":
            return self.send(200, "ok", "text/plain")
        if path == "/":
            return self.send(200, (HERE / "static" / "index.html").read_bytes(), "text/html; charset=utf-8")
        if path == "/report.css":
            return self.send(200, REPORT_CSS, "text/css; charset=utf-8")
        if path == "/api/state":
            return self.send(200, state())
        m = re.fullmatch(r"/api/jobs/([\w-]+)(?:/(report|download|text|frames/(f\d{3}\.jpg)))?", path)
        if not m:
            return self.send(404, {"error": "not found"})
        j = self.job(m.group(1))
        if not j:
            return None
        what = m.group(2)
        if what is None:
            return self.send(200, {**summary(j), "report": j.get("report") is not None})
        if what.startswith("frames/"):
            p = job_dir(j["id"]) / "frames" / m.group(3)
            if not p.exists():
                return self.send(404, {"error": "not found"})
            return self.send(200, p.read_bytes(), "image/jpeg", {"Cache-Control": "max-age=86400"})
        if not j.get("report"):
            return self.send(409, {"error": "The report isn't ready yet."})
        if what == "report":
            return self.send(200, report_html(j), "text/html; charset=utf-8")
        name = re.sub(r"[^\w\- ]+", "", job_title(j) or "video notes")[:60].strip() or "video notes"
        if what == "text":
            return self.send(200, report_text(j), "text/plain; charset=utf-8")
        return self.send(200, report_page(j), "text/html; charset=utf-8",
                         {"Content-Disposition": f'attachment; filename="{name}.html"'})

    def do_POST(self):
        path = urlparse(self.path).path
        if path == "/api/settings":
            d = self.json_body(limit=2_000_000)                # cookies.txt can be large
            if d is None:
                return self.send(400, {"error": "Bad request."})
            return self.post_settings(d)
        d = self.json_body()
        if d is None:
            return self.send(400, {"error": "Bad request."})
        if path == "/api/jobs":
            s = settings()
            if today_count() >= int(s["daily_limit"]):
                return self.send(429, {"error": f"That's {s['daily_limit']} videos today, the daily limit "
                                                "(change it in Settings)."})
            try:
                url = pipeline.check_url(str(d.get("url") or "")[:2000], ALLOW_LOCAL)
            except pipeline.VideoError as e:
                return self.send(400, {"error": str(e)})
            return self.send(202, summary(new_job(url)))
        m = re.fullmatch(r"/api/jobs/([\w-]+)/(retry|reanalyse|delete|rename)", path)
        if not m:
            return self.send(404, {"error": "not found"})
        j = self.job(m.group(1))
        if not j:
            return None
        if m.group(2) == "delete":
            with LOCK:
                j["status"] = "deleted"
                JOBS.pop(j["id"], None)
            shutil.rmtree(job_dir(j["id"]), ignore_errors=True)
            return self.send(200, {"ok": True})
        if m.group(2) == "rename":
            title = " ".join(str(d.get("title") or "").split())[:200]
            try:
                update(j, title=title or None)              # empty: back to the video's own title
            except Deleted:
                return self.send(404, {"error": "That report is gone."})
            return self.send(200, summary(j))
        if j["status"] in ("queued", "working"):
            return self.send(409, {"error": "It's still being worked on."})
        if m.group(2) == "reanalyse":
            if not j.get("frames_done"):
                return self.send(409, {"error": "Use Try again: the video never finished downloading."})
            update(j, status="queued", stage="Waiting", error=None, reanalyse=True, tries=0)
        else:
            update(j, status="queued", stage="Waiting", error=None, frames_done=False, reanalyse=False, tries=0)
        WORK.put(j["id"])
        return self.send(202, summary(j))

    def post_settings(self, d):
        changes = {}
        if "anthropic_key" in d:
            changes["anthropic_key"] = str(d["anthropic_key"] or "").strip()[:300] or None
        if "model" in d:
            changes["model"] = str(d["model"] or "").strip()[:80] or None
        if d.get("report_language") in LANGUAGES:
            changes["report_language"] = d["report_language"]
        for k, lo, hi in (("max_minutes", 1, 300), ("daily_limit", 1, 500)):
            if k in d:
                try:
                    changes[k] = max(lo, min(hi, int(d[k])))
                except (TypeError, ValueError):
                    return self.send(400, {"error": f"{k} must be a number."})
        if d.get("whisper_model") in ("tiny", "base", "small", "medium", "large-v3", "large-v3-turbo"):
            changes["whisper_model"] = d["whisper_model"]
        if "cookies" in d:
            text = str(d["cookies"] or "")
            if text.strip():
                if "\t" not in text:
                    return self.send(400, {"error": "That doesn't look like a cookies.txt file (Netscape format)."})
                COOKIES.write_text(text if text.startswith("# Netscape") else "# Netscape HTTP Cookie File\n" + text)
                os.chmod(COOKIES, 0o600)
            else:
                COOKIES.unlink(missing_ok=True)
        save_settings(**changes)
        return self.send(200, {"ok": True})


def main():
    load_jobs()
    threading.Thread(target=worker, daemon=True).start()
    srv = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"Video Notes on http://{HOST}:{PORT}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    if "--help" in sys.argv:
        print(__doc__)
    else:
        main()
