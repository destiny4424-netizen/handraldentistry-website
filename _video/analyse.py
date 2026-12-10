"""The report: Claude reads what is said (with times) and looks at the pictures, and writes illustrated notes.

The video's own language can be anything; the report is written in the language chosen in Settings
(English by default). Claude picks which pictures go with each part and captions them, and copies out
(translated) any text shown on screen. Without a Claude key, a plain report stands in: the transcript cut
into parts at the pictures, with no summary.
"""
import base64
import json
from pathlib import Path

from pipeline import fmt_time

DEFAULT_MODEL = "claude-opus-5-5"
MAX_TOKENS = 32000

SYSTEM = """You turn a video into illustrated written notes, so someone can understand the video fully without watching it.

You get the video's details, a transcript with times (in whatever language it is spoken, possibly with speech-to-text \
mistakes), and pictures taken from the video at the times given. Write the whole report in {language}, translating \
anything said or shown in another language.

- summary: what the video is about and its main message, in {summary} sentences.
- sections: the video in order, split where the topic or scene changes. {pace} For each: start and end in seconds, a short heading, and text that tells what is said and what is shown, \
in full sentences, with the important details, numbers, names, steps and examples kept. Quote short key lines.
- frames in a section: the ids of the pictures that best show that part (0-{per}), each with a caption saying what it \
shows. Use each picture at most once and skip pictures that add nothing (blank, blurred or repeats). Use only ids you \
were given.
- key_points: the main takeaways, one sentence each.
- on_screen_text: important text shown on screen (titles, slides, captions, signs, prices), translated, without repeats.
- language: the language spoken in the video (in {language}); "none" if nothing is said.

If there is no transcript, describe from the pictures what happens and say that the notes are from the pictures only. \
Don't invent what isn't in the transcript or pictures."""

SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "language": {"type": "string"},
        "summary": {"type": "string"},
        "sections": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "start": {"type": "number"},
                "end": {"type": "number"},
                "heading": {"type": "string"},
                "text": {"type": "string"},
                "frames": {"type": "array", "items": {
                    "type": "object",
                    "properties": {"id": {"type": "string"}, "caption": {"type": "string"}},
                    "required": ["id", "caption"], "additionalProperties": False}},
            },
            "required": ["start", "end", "heading", "text", "frames"], "additionalProperties": False}},
        "key_points": {"type": "array", "items": {"type": "string"}},
        "on_screen_text": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["title", "language", "summary", "sections", "key_points", "on_screen_text"],
    "additionalProperties": False,
}


def system_prompt(info, language):
    """Short videos (reels, shorts: most of them) are told scene by scene with most of their pictures;
    long ones in parts of a few minutes."""
    if (info.get("duration") or 0) <= 90:
        pace = ("This is a short video: make one section per scene or step (often every 3-10 seconds), so that "
                "most pictures are shown; one section is fine if it is a single shot.")
        return SYSTEM.format(language=language, pace=pace, per=4, summary="2-4")
    pace = "Make about one section per 1-3 minutes."
    return SYSTEM.format(language=language, pace=pace, per=3, summary="3-6")


class AnalyseError(Exception):
    pass


def transcript_text(segments, limit=400_000):
    lines = [f"[{fmt_time(s['start'])}] {s['text']}" for s in segments]
    text = "\n".join(lines)
    return text if len(text) <= limit else text[:limit] + "\n[... transcript cut here: too long]"


def build_content(info, tr, frames, frames_dir):
    head = {k: info.get(k) for k in ("title", "uploader", "channel", "upload_date", "webpage_url") if info.get(k)}
    if info.get("duration"):
        head["duration"] = fmt_time(info["duration"])
    parts = [f"Video details:\n{json.dumps(head, ensure_ascii=False, indent=1)}"]
    if info.get("description"):
        parts.append(f"Description from the website:\n{info['description']}")
    if tr.get("segments"):
        how = "the website's subtitles" if tr.get("source") == "subtitles" else "speech-to-text"
        parts.append(f"Transcript (from {how}; language code: {tr.get('language') or 'unknown'}):\n"
                     + transcript_text(tr["segments"]))
    else:
        parts.append("Transcript: none (no speech found, or speech-to-text is not available).")
    content = [{"type": "text", "text": "\n\n".join(parts)}]
    if frames:
        content.append({"type": "text", "text": f"Pictures from the video ({len(frames)}):"})
    for f in frames:
        data = base64.standard_b64encode((Path(frames_dir) / f["file"]).read_bytes()).decode()
        content.append({"type": "text", "text": f"{f['id']} at {fmt_time(f['t'])}"})
        content.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": data}})
    content.append({"type": "text", "text": "Write the report."})
    return content


def clean(report, frames):
    """Keeps only frame ids that exist, each once; sections in order."""
    known, used = {f["id"] for f in frames}, set()
    for s in report.get("sections", []):
        keep = []
        for f in s.get("frames", []):
            if f.get("id") in known and f["id"] not in used:
                used.add(f["id"])
                keep.append(f)
        s["frames"] = keep
    report["sections"] = sorted(report.get("sections", []), key=lambda s: s.get("start", 0))
    return report


def with_claude(key, info, tr, frames, frames_dir, model=DEFAULT_MODEL, language="English", base_url=None):
    try:
        import anthropic
    except ImportError:
        raise AnalyseError("The anthropic package is not installed on the server (pip install anthropic).") from None
    client = anthropic.Anthropic(api_key=key, base_url=base_url or None, max_retries=3, timeout=900)
    try:
        with client.beta.messages.stream(
            model=model,
            max_tokens=MAX_TOKENS,
            system=system_prompt(info, language),
            messages=[{"role": "user", "content": build_content(info, tr, frames, frames_dir)}],
            output_config={"effort": "medium", "format": {"type": "json_schema", "schema": SCHEMA}},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",                       # if a safety check declines, another model writes it
        ) as stream:
            msg = stream.get_final_message()
    except anthropic.AuthenticationError:
        raise AnalyseError("Claude rejected the API key. Check it in Settings.") from None
    except anthropic.PermissionDeniedError as e:
        raise AnalyseError(f"The Claude key isn't allowed to do this: {e.message}") from None
    except anthropic.NotFoundError:
        raise AnalyseError(f"Claude doesn't know the model '{model}'. Change it in Settings.") from None
    except anthropic.RateLimitError:
        raise AnalyseError("Claude is busy or the account's limit is reached. Try again in a few minutes.") from None
    except anthropic.BadRequestError as e:
        msg = e.message
        if "credit" in msg.lower():
            msg = "The Claude account has run out of credit. Add credit at console.anthropic.com."
        raise AnalyseError(f"Claude couldn't take this video: {msg}") from None
    except anthropic.APIStatusError as e:
        raise AnalyseError(f"Claude had a problem ({e.status_code}). Try again later.") from None
    except anthropic.APIConnectionError:
        raise AnalyseError("Couldn't reach Claude. Try again later.") from None
    if msg.stop_reason == "refusal":
        raise AnalyseError("Claude declined to describe this video.")
    if msg.stop_reason == "max_tokens":
        raise AnalyseError("The report came out too long to finish. Try a shorter video.")
    text = next((b.text for b in msg.content if b.type == "text"), "")
    try:
        report = json.loads(text)
    except ValueError:
        raise AnalyseError("Claude's answer couldn't be read. Try again.") from None
    report = clean(report, frames)
    report["by"] = f"Claude · {getattr(msg, 'model', model)}"
    return report


def plain(info, tr, frames):
    """The report without Claude: the transcript cut into parts at the pictures."""
    dur = info.get("duration") or (tr["segments"][-1]["end"] if tr.get("segments") else 0)
    cuts = [f["t"] for f in frames] or [0]
    sections = []
    for i, f in enumerate(frames or [None]):
        start = 0 if i == 0 else cuts[i]
        end = cuts[i + 1] if i + 1 < len(cuts) else max(dur, start)
        said = " ".join(s["text"] for s in tr.get("segments", []) if start <= s["start"] < end or
                        (i + 1 == len(cuts) and s["start"] >= start))
        sections.append({"start": start, "end": end, "heading": fmt_time(start),
                         "text": said or "(nothing said here)",
                         "frames": [{"id": f["id"], "caption": f"At {fmt_time(f['t'])}"}] if f else []})
    return {"title": info.get("title") or "Video", "language": tr.get("language") or "unknown",
            "summary": "Add a Claude API key in Settings for a written summary, translation and captions. "
                       "Below: the pictures from the video with what is said around each one.",
            "sections": sections, "key_points": [], "on_screen_text": [], "by": "plain (no Claude key)"}
