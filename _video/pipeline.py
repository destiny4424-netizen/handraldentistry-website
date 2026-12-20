"""Getting a video ready for the report: download, frames, transcript.

1. fetch(): yt-dlp reads the link (YouTube, Instagram, Facebook, X, Vimeo, most websites with a video,
   or a plain .mp4 link) and downloads the video at 720p or less. It also gets the site's own subtitles
   when there are any, in the language the video is spoken in.
2. frames(): ffmpeg picks the frames where the picture changes (a new scene, a new slide), plus one at
   least every so often, so a moving picture is never missed. At most MAX_FRAMES, 640 pixels wide.
3. transcript(): the site's subtitles if it had any, else speech-to-text on the droplet with
   faster-whisper (any language; it detects which). Without faster-whisper: no transcript, frames only.
"""
import ipaddress
import math
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import parse_qs, urlparse

MAX_FRAMES = 36
RETRY_WAIT = 20             # seconds before trying a link a second time
SCENE = 0.3                 # ffmpeg scene-change score that counts as a new picture
SAME = 6.0                  # mean difference (0-255) of two 16x16 grey thumbnails under which they're one picture


class _Quiet:
    """yt-dlp's messages go nowhere; errors come back as exceptions."""
    def debug(self, msg):
        pass

    warning = info = error = debug


class VideoError(Exception):
    """A problem worth showing to the person as it is."""


def fmt_time(s):
    s = int(max(0, s or 0))
    h, m, sec = s // 3600, s // 60 % 60, s % 60
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"


# ── Links ────────────────────────────────────────────────────────────────────────────────────
def check_url(url, allow_local=False):
    """The link, tidied, or VideoError. Links to this server's own network (127.0.0.1, 10.x, ...) are refused,
    so the app can't be used to reach the other apps on the droplet."""
    url = (url or "").strip()
    m = re.search(r"https?://\S+", url)          # a pasted share text: "Look at this! https://..."
    if m:
        url = m.group(0).rstrip(").,;!\"'")
    p = urlparse(url)
    if p.scheme not in ("http", "https") or not p.hostname:
        raise VideoError("Paste a full link that starts with https://")
    if allow_local:
        return url
    try:
        addrs = {a[4][0] for a in socket.getaddrinfo(p.hostname, p.port or 443)}
    except socket.gaierror:
        raise VideoError(f"Can't find the website {p.hostname}. Check the link.") from None
    for a in addrs:
        ip = ipaddress.ip_address(a.split("%")[0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast \
                or ip.is_unspecified:
            raise VideoError("That link points inside a private network, which this app doesn't open.")
    return url


# ── Download ─────────────────────────────────────────────────────────────────────────────────
def _ydl_opts(folder, cookies=None):
    o = {"quiet": True, "no_warnings": True, "noprogress": True, "noplaylist": True, "logger": _Quiet(),
         "outtmpl": str(Path(folder) / "video.%(ext)s"),
         "format": "bv*[height<=720]+ba/b[height<=720]/bv*+ba/b",
         "merge_output_format": "mp4", "max_filesize": 1500 * 1024 * 1024,
         "socket_timeout": 30, "retries": 3, "playlist_items": "1"}
    if cookies and Path(cookies).exists():
        o["cookiefile"] = str(cookies)
    deno = deno_path()
    if deno:                                        # YouTube's player needs JavaScript run to give out videos
        o["js_runtimes"] = {"deno": {"path": deno}}
    return o


def deno_path():
    """The Deno installed next to this Python (pip package 'deno'), else one on the PATH, else None."""
    p = Path(sys.executable).parent / "deno"
    return str(p) if p.exists() else shutil.which("deno")


def _site(url):
    h = (urlparse(url).hostname or "").lower()
    for name in ("instagram", "facebook", "youtube", "tiktok", "twitter", "x.com", "vimeo"):
        if name in h or (name == "youtube" and "youtu.be" in h):
            return {"x.com": "X", "twitter": "X"}.get(name, name.capitalize())
    return h.removeprefix("www.") or "that website"


def _friendly(e, url=""):
    """What went wrong, in words the person can act on, with yt-dlp's own short reason where it helps."""
    t = re.sub(r"\x1b\[[0-9;]*m", "", str(e)).replace("ERROR: ", "")
    t = t.split("; please report this issue")[0].split(" Use --cookies")[0].strip()
    reason = re.sub(r"^\[[^\]]+\] [\w-]+: ", "", t)[:160]
    low, site = t.lower(), _site(url)
    if "sign in to confirm" in low or "not a bot" in low:
        return ("YouTube wants this server to be signed in before it shows videos (it does this to servers in data "
                "centres). Paste YouTube cookies in Settings (⚙︎ → Cookies; the README says how), then tap Try again. "
                "If cookies are already there, they may have run out: export them again.")
    if site == "Instagram" and ("rate-limit" in low or "empty media response" in low or "login" in low
                                or "http error 401" in low or "http error 403" in low or "http error 429" in low
                                or "not granting access" in low):
        return ("Instagram refused to show this reel to the server without a sign-in (it limits servers after a few "
                "videos). Add Instagram cookies in Settings, or try again in an hour. (" + reason + ")")
    if "http error 429" in low or "too many requests" in low or "rate-limit" in low:
        return f"{site} is limiting this server for now. Try again in an hour, or add its cookies in Settings."
    if "login" in low or "log in" in low or "private" in low or "cookies" in low or "registered users" in low:
        return f"This video needs a sign-in to watch. Add {site} cookies in Settings and try again. ({reason})"
    if "unsupported url" in low or "no video" in low:
        return "No video found at that link."
    if "http error 404" in low or "not found" in low:
        return "That page or video doesn't exist (any more)."
    if "is live" in low or "live event" in low:
        return "This is a live stream. Try again once it has ended."
    if "unable to download" in low or "urlopen error" in low or "timed out" in low:
        return f"Couldn't open {site} just now. Try again later. ({reason})"
    return t[:400]


def _retryable(msg):
    low = msg.lower()
    return any(k in low for k in ("couldn't open", "timed out", "limiting this server", "try again in an hour"))


def _extract(url, opts, download):
    """yt-dlp's extract_info, tried twice (20 seconds apart) when the site was slow or briefly refused.
    The full error goes to the server log (journalctl -u video-notes)."""
    import yt_dlp
    for attempt in (1, 2):
        try:
            with yt_dlp.YoutubeDL(opts) as y:
                return y.extract_info(url, download=download)
        except Exception as e:  # noqa: BLE001 (yt-dlp raises many kinds)
            print(f"yt-dlp ({'download' if download else 'read'}, try {attempt}) {url}: {e}", flush=True)
            msg = _friendly(e, url)
            if attempt == 2 or not _retryable(msg):
                raise VideoError(msg) from None
            time.sleep(RETRY_WAIT)


MAX_PLAYLIST = 200


def looks_like_playlist(url):
    """A link that names a list of videos (YouTube's list=..., a /playlist page)."""
    return bool(re.search(r"[?&]list=[\w-]+|/playlists?(/|\?|\.|$)", url or ""))


def playlist(url, cookies=None, allow_local=False):
    """The videos in a playlist, without downloading anything:
    {title, url, videos: [{url, title, duration}], single: is one video named in the link too}.
    Returns None when the link isn't a list of more than one video."""
    q = parse_qs(urlparse(url).query)
    single = bool(q.get("v")) or "youtu.be/" in url
    target = url
    if q.get("list") and re.search(r"(youtube\.com|youtu\.be)/", url):
        target = f"https://www.youtube.com/playlist?list={q['list'][0]}"
    opts = _ydl_opts("/tmp", cookies)
    opts.update(noplaylist=False, extract_flat="in_playlist", playlistend=MAX_PLAYLIST, skip_download=True)
    opts.pop("playlist_items", None)
    info = _extract(target, opts, False)
    if info.get("_type") != "playlist":
        return None
    videos = []
    for e in info.get("entries") or []:
        if not e or len(videos) >= MAX_PLAYLIST:
            continue
        link = e.get("url") or e.get("webpage_url") or ""
        if e.get("ie_key") == "Youtube" and e.get("id") and not link.startswith("http"):
            link = f"https://www.youtube.com/watch?v={e['id']}"
        if (e.get("title") or "") in ("[Private video]", "[Deleted video]"):
            continue
        try:
            link = check_url(link, allow_local)
        except VideoError:
            continue
        videos.append({"url": link, "title": e.get("title") or "", "duration": e.get("duration")})
    if len(videos) < 2:                             # one video: just make its notes
        return None
    return {"title": info.get("title") or "Playlist", "url": info.get("webpage_url") or target,
            "videos": videos, "single": single}


def pick_subtitles(info):
    """(language key, is it the site's own subtitles?) for the language the video is spoken in, or (None, None)."""
    lang = (info.get("language") or "").split("-")[0].lower()
    manual = {k: v for k, v in (info.get("subtitles") or {}).items() if k != "live_chat" and v}
    auto = {k: v for k, v in (info.get("automatic_captions") or {}).items() if v}
    if manual:
        for k in manual:
            if lang and k.split("-")[0].lower() == lang:
                return k, True
        if len(manual) == 1 or not lang:
            return next(iter(manual)), True
    for k in auto:                                  # YouTube marks the spoken language "<lang>-orig"
        if k.endswith("-orig"):
            return k, False
    if lang and lang in auto:
        return lang, False
    return None, None


def fetch(url, folder, cookies=None, max_minutes=90, progress=lambda s: None):
    """Downloads the video into folder. Returns {info, video, subs} (subs: path of a .vtt or None)."""
    try:
        import yt_dlp
    except ImportError:
        raise VideoError("yt-dlp is not installed on the server (pip install yt-dlp).") from None
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    progress("Reading the link")
    info = _extract(url, _ydl_opts(folder, cookies), False)
    if info.get("_type") == "playlist":
        entries = [e for e in (info.get("entries") or []) if e]
        if not entries:
            raise VideoError("No video found at that link.")
        info = entries[0]
    if info.get("is_live"):
        raise VideoError("This is a live stream. Try again once it has ended.")
    dur = info.get("duration") or 0
    if max_minutes and dur > max_minutes * 60:
        raise VideoError(f"The video is {fmt_time(dur)} long; this app takes up to {max_minutes} minutes "
                         "(change it in Settings).")
    sub_key, _ = pick_subtitles(info)
    opts = _ydl_opts(folder, cookies)
    if sub_key:
        opts.update(writesubtitles=True, writeautomaticsub=True, subtitleslangs=[sub_key],
                    subtitlesformat="vtt/best")
    progress(f"Downloading the video{' (' + fmt_time(dur) + ')' if dur else ''}")
    info = _extract(info.get("webpage_url") or url, opts, True)
    if info.get("_type") == "playlist":
        info = next(e for e in info.get("entries") or [] if e)
    videos = [p for p in folder.glob("video.*") if p.suffix not in (".vtt", ".srt", ".part", ".json", ".ytdl")]
    if not videos:
        raise VideoError("The download didn't produce a video file.")
    subs = next(iter(sorted(folder.glob("video.*.vtt"))), None)
    keep = ("title", "uploader", "channel", "duration", "upload_date", "description", "webpage_url",
            "extractor_key", "language", "thumbnail", "view_count")
    meta = {k: info.get(k) for k in keep if info.get(k) is not None}
    meta["description"] = (meta.get("description") or "")[:4000]
    video = max(videos, key=lambda p: p.stat().st_size)
    if not meta.get("duration"):
        meta["duration"] = round(probe_duration(video), 1) or None
        if max_minutes and (meta["duration"] or 0) > max_minutes * 60:
            raise VideoError(f"The video is {fmt_time(meta['duration'])} long; this app takes up to {max_minutes} "
                             "minutes (change it in Settings).")
    meta["subtitle_lang"] = sub_key if subs else None
    return {"info": meta, "video": video, "subs": subs}


# ── Frames ───────────────────────────────────────────────────────────────────────────────────
def probe_duration(video):
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", str(video)],
                             capture_output=True, text=True, timeout=60).stdout
        return float(json.loads(out)["format"]["duration"])
    except (ValueError, KeyError, subprocess.SubprocessError, OSError):
        return 0.0


def has_video_stream(video):
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v", "-show_entries", "stream=codec_type",
                              "-of", "csv=p=0", str(video)], capture_output=True, text=True, timeout=60).stdout
        return "video" in out
    except (subprocess.SubprocessError, OSError):
        return False


def scene_times(video):
    """Times (seconds) where the picture changes."""
    cmd = ["ffmpeg", "-hide_banner", "-nostats", "-i", str(video), "-an", "-sn",
           "-vf", f"scale=320:-2,select='gt(scene,{SCENE})',showinfo", "-f", "null", "-"]
    try:
        err = subprocess.run(cmd, capture_output=True, text=True, timeout=1800).stderr
    except subprocess.TimeoutExpired:
        return []
    return [float(t) for t in re.findall(r"pts_time:([0-9.]+)", err)]


def choose_times(scenes, duration, max_frames=MAX_FRAMES):
    """The moments to take a picture of: the start, each scene change (merged when close), and in between one at
    least every `step` seconds, so a shot that keeps moving still gets pictures (pictures that turn out the same
    are dropped later). Short videos (reels, shorts) get one every 3 seconds or so; long ones about 12 in all.
    At most max_frames, spread out."""
    if duration <= 0:
        return [0.0]
    step = max(3.0, duration / 12)
    gap = 1.0 if duration <= 90 else 2.0           # scene changes closer than this are one picture
    times = [min(1.0, duration / 2)]
    for t in sorted(scenes):
        if t - times[-1] >= gap and t < duration - 0.3:
            times.append(t + 0.4)                   # just after the cut, once the new picture has settled
    filled = []
    for a, b in zip(times, times[1:] + [duration]):
        filled.append(a)
        n = math.ceil((b - a) / step) - 1           # evenly spaced points between two pictures
        filled += [a + (b - a) * i / (n + 1) for i in range(1, n + 1)]
    filled = sorted({round(min(t, max(0.0, duration - 0.2)), 2) for t in filled})
    if len(filled) > max_frames:                    # keep max_frames spread evenly through the video
        idx = {round(i * (len(filled) - 1) / (max_frames - 1)) for i in range(max_frames)}
        filled = [filled[i] for i in sorted(idx)]
    return filled


def thumb(path):
    """A 16x16 grey thumbnail (256 bytes), to tell whether two pictures are the same."""
    try:
        return subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", str(path), "-vf",
                               "scale=16:16,format=gray", "-f", "rawvideo", "-"],
                              capture_output=True, timeout=60).stdout
    except (subprocess.SubprocessError, OSError):
        return b""


def different(a, b):
    if len(a) != 256 or len(b) != 256:
        return True
    return sum(abs(x - y) for x, y in zip(a, b)) / 256 >= SAME


def grab(video, t, out):
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{t:.2f}", "-i", str(video),
                    "-frames:v", "1", "-vf", "scale='min(640,iw)':-2", "-q:v", "4", str(out)],
                   capture_output=True, timeout=120)
    return Path(out).exists() and Path(out).stat().st_size > 0


def frames(video, folder, progress=lambda s: None):
    """[{id, t, file}] pictures from the video, written to folder/frames/."""
    if not shutil.which("ffmpeg"):
        raise VideoError("ffmpeg is not installed on the server.")
    out = Path(folder) / "frames"
    out.mkdir(parents=True, exist_ok=True)
    if not has_video_stream(video):
        return []
    duration = probe_duration(video)
    progress("Finding the pictures")
    times = choose_times(scene_times(video), duration)
    result, last = [], b""
    for t in times:
        name = f"f{len(result) + 1:03d}.jpg"
        if not grab(video, t, out / name):
            continue
        th = thumb(out / name)
        if result and not different(th, last):      # the same picture as the one before: not kept
            (out / name).unlink(missing_ok=True)
            continue
        last = th
        result.append({"id": f"F{len(result) + 1}", "t": t, "file": name})
    return result


# ── Transcript ───────────────────────────────────────────────────────────────────────────────
def _vtt_time(s):
    parts = s.strip().replace(",", ".").split(":")
    parts = [float(p) for p in parts]
    while len(parts) < 3:
        parts.insert(0, 0.0)
    return parts[0] * 3600 + parts[1] * 60 + parts[2]


def parse_vtt(text):
    """[{start, end, text}] from WebVTT. YouTube's automatic captions repeat each line in the next cue
    ("rolling" captions); the repeats are dropped."""
    segs, last = [], ""
    for block in re.split(r"\n\s*\n", text.replace("\r", "")):
        lines = block.strip().split("\n")
        i = next((n for n, line in enumerate(lines) if "-->" in line), None)
        if i is None:
            continue
        a, b = lines[i].split("-->")[:2]
        try:
            start, end = _vtt_time(a), _vtt_time(b.split()[0])
        except (ValueError, IndexError):
            continue
        new = []
        for line in lines[i + 1:]:
            line = re.sub(r"<[^>]+>", "", line)
            line = (line.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
                    .replace("&nbsp;", " ").replace("&#39;", "'").replace("&quot;", '"')).strip()
            if line and line != last and line not in new:
                new.append(line)
        if not new:
            continue
        last = new[-1]
        segs.append({"start": round(start, 2), "end": round(end, 2), "text": " ".join(new)})
    return segs


def whisper_available():
    try:
        import faster_whisper  # noqa: F401
        return True
    except ImportError:
        return False


def memory_mb():
    """This machine's memory in MB (0 if unknown)."""
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemTotal:"):
                return int(line.split()[1]) // 1024
    except (OSError, ValueError, IndexError):
        pass
    return 0


def default_whisper():
    """'base' (about 300 MB while it runs) on a small server, such as a 1 GB droplet that also runs other apps;
    'small' (about 1 GB, better with Indian languages) when there is room."""
    mb = memory_mb()
    return "base" if mb and mb < 3000 else "small"


def whisper(video, model="base", models_dir=None, progress=lambda s: None, duration=0):
    """(segments, language code) by speech-to-text on this machine. Any language; faster-whisper finds which.
    The model is loaded for each video and let go afterwards, so its memory goes back to the other apps."""
    import gc
    from faster_whisper import WhisperModel
    progress("Loading speech-to-text")
    m = WhisperModel(model, device="cpu", compute_type="int8",
                     download_root=str(models_dir) if models_dir else None, cpu_threads=max(1, os.cpu_count() or 1))
    try:
        return _transcribe(m, video, progress, duration)
    finally:
        del m
        gc.collect()


def _transcribe(m, video, progress, duration):
    segments, info = m.transcribe(str(video), vad_filter=True, beam_size=1)
    out = []
    for s in segments:
        out.append({"start": round(s.start, 2), "end": round(s.end, 2), "text": s.text.strip()})
        if duration:
            progress(f"Writing down what is said ({int(100 * min(1, s.end / duration))}%)")
    return [s for s in out if s["text"]], info.language


def transcript(fetched, model="base", models_dir=None, progress=lambda s: None):
    """{segments, language, source} — source is 'subtitles', 'speech-to-text' or 'none'."""
    subs = fetched.get("subs")
    if subs:
        segs = parse_vtt(Path(subs).read_text(encoding="utf-8", errors="replace"))
        if segs:
            return {"segments": segs, "language": fetched["info"].get("subtitle_lang"), "source": "subtitles"}
    if not whisper_available():
        return {"segments": [], "language": None, "source": "none"}
    progress("Writing down what is said")
    try:
        segs, lang = whisper(fetched["video"], model, models_dir, progress, fetched["info"].get("duration") or 0)
    except Exception as e:  # noqa: BLE001 (no audio track, model download failed, ...)
        return {"segments": [], "language": None, "source": "none", "error": str(e)[:300]}
    return {"segments": segs, "language": lang, "source": "speech-to-text"}
