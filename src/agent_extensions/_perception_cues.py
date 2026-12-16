"""Choose bounded visual review windows from explicitly aligned local captions."""
import hmac
import os
import re

from . import perception as p
from ._perception_index import _ORDINARY_MOVING_MEDIA, _collect, _ms, _read_file

_CAP = 256 * 1024
_LIMIT = 3
_STAMP = r"([0-9]{2}):([0-5][0-9]):([0-5][0-9]),([0-9]{3})"
_RANGE = re.compile(_STAMP + r" --> " + _STAMP)


def _timestamp(values):
    h, m, s, ms = map(int, values)
    return ((h * 60 + m) * 60 + s) * 1000 + ms


def _cues(raw):
    failure = "expected bounded UTF-8 SRT with numbered, ordered cues and plain text"
    try:
        value = raw.decode("utf-8-sig")
    except UnicodeError:
        raise p.MediaError(failure) from None
    value = value.replace("\r\n", "\n").strip("\n")
    if any(ch < " " and ch not in "\n\t" for ch in value):
        raise p.MediaError(failure)
    previous_id, previous_start = 0, -1
    for block in re.split(r"\n{2,}", value):
        lines = block.split("\n")
        if (len(lines) < 3 or not re.fullmatch(r"[1-9][0-9]{0,5}", lines[0])
                or not (timing := _RANGE.fullmatch(lines[1]))):
            raise p.MediaError(failure)
        i = int(lines[0])
        a, b = _timestamp(timing.groups()[:4]), _timestamp(timing.groups()[4:])
        words = " ".join(" ".join(lines[2:]).split())
        if (i <= previous_id or a < previous_start or not 0 < b - a <= 10_000
                or b > 86_400_000 or not words or len(words) > 1024 or "<" in words or ">" in words):
            raise p.MediaError(failure)
        yield i, a, b, words
        previous_id, previous_start = i, a


def _review(args):
    if not hasattr(os, "O_NOFOLLOW") or not hasattr(os, "O_NONBLOCK"):
        raise p.MediaError("caption review requires checked local input support")
    if not re.fullmatch(r"[+-]?[0-9]{1,6}(?:\.[0-9]{1,3})?", args.offset):
        raise p.MediaError("invalid caption offset")
    offset = _ms(args.offset.lstrip("+-"), 0, 86_400_000)
    if args.offset.startswith("-"):
        offset = -offset
    phrase = " ".join(args.phrase.casefold().split())
    if not 1 <= len(phrase) <= 128:
        raise p.MediaError("choose a literal caption phrase from 1 to 128 characters")
    if not re.fullmatch(r"[a-f0-9]{64}", args.captions_sha256):
        raise p.MediaError("provide the reviewed caption SHA-256")
    sidecar = p._local(args.captions)
    if sidecar.suffix.lower() != ".srt":
        raise p.MediaError("caption review requires a local .srt file")
    _, digest, raw = _read_file(sidecar, _CAP, keep=True)
    if not hmac.compare_digest(digest, args.captions_sha256):
        raise p.MediaError("reviewed caption digest did not match")
    windows = []
    matches = 0
    for cue, a, b, words in _cues(raw):
        if phrase not in words.casefold():
            continue
        matches += 1
        if matches <= _LIMIT:
            windows.append((cue, a, b))
    result = {"method": "operator-mapped-caption-review", "caption_sha256": digest,
              "caption_to_media_offset_s": offset / 1000, "caption_text_returned": False,
              "matching_cues": matches, "omitted_matches": max(0, matches - _LIMIT),
              "status": "no_matching_cues", "windows": []}
    if not windows:
        return result
    source = p._local(args.media_path)
    if source.suffix.lower() not in _ORDINARY_MOVING_MEDIA:
        raise p.MediaError("caption review requires a supported local video")
    identity, source_hash, _ = _read_file(source, p._MAX_BYTES)
    meta = p.inspect_media(source, mode="inspect")["media"]
    duration = meta.get("duration_s")
    if not duration or "video" not in meta:
        raise p.MediaError("caption review needs a video with known duration")
    report = []
    for cue, a, b in windows:
        start, end = a + offset, b + offset
        if start < 0 or end > duration * 1000:
            raise p.MediaError("a selected caption maps outside media duration")
        lo, hi = max(0, start - 1000), min(int(duration * 1000), end + 1000)
        report.append((cue, a, b, start, end, lo, hi))
    for cue, a, b, start, end, lo, hi in report:
        result["windows"].append({
            "cue_id": cue, "caption_s": [a / 1000, b / 1000],
            "mapped_media_s": [start / 1000, end / 1000],
            "review_media_s": [lo / 1000, hi / 1000],
            **_collect(source, (lo, hi), 4),
        })
    if _read_file(source, p._MAX_BYTES)[:2] != (identity, source_hash):
        raise p.MediaError("media changed during review")
    complete = all(row["state"] == "sampled" for row in result["windows"])
    result.update(status="reviewed_windows" if complete else "incomplete_review",
                  source_sha256=source_hash)
    return result


def register(modes):
    parser = modes.add_parser("cue-review", help="Find visual review windows using reviewed local captions.",
                              allow_abbrev=False)
    parser.add_argument("media_path", metavar="VIDEO")
    parser.add_argument("--captions", required=True, metavar="FILE.srt")
    parser.add_argument("--captions-sha256", required=True)
    parser.add_argument("--phrase", required=True, help="Literal phrase to match; not returned.")
    parser.add_argument("--offset", required=True, help="Seconds added to caption time to obtain media time.")

    def handle(args):
        try:
            return _review(args)
        except p.MediaError as exc:
            return {"error": str(exc), "exit_code": 2}
        except (OSError, RuntimeError, ValueError):
            return {"error": "caption review unavailable; check trusted local inputs", "exit_code": 2}

    parser.set_defaults(handler=handle)
