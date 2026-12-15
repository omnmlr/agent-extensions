"""Explicit offline whisper.cpp bridge. No model discovery, downloads or fallbacks."""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re
import signal
import stat
import subprocess
from tempfile import TemporaryDirectory
import time
import unicodedata

from .perception import MediaError, _local, _validate_audio_stream_index, inspect_media


_TIMEOUT = 180
_MAX_RESULT = 1024**2
_MAX_MODEL = 2 * 1024**3
_MAX_CLI = 256 * 1024**2
_MAX_TEXT = 64 * 1024
_MAX_SEGMENTS = 256
_LANGUAGE = re.compile("[a-z]{2,3}")
_BIN_NAME = "whisper-cli.exe" if os.name == "nt" else "whisper-cli"


def _identity(path: Path, limit: int) -> tuple:
    st = path.stat(follow_symlinks=False)
    if (not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or not 0 < st.st_size <= limit
            or getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise MediaError("expected a bounded, regular, unlinked local ASR file")
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns


@dataclass(frozen=True)
class _Pinned:
    path: Path
    identity: tuple
    digest: str
    limit: int

    def check(self):
        if _identity(self.path, self.limit) != self.identity:
            raise MediaError("local ASR files changed; refusing the result")


def _pin(value, expected, *, executable=False) -> _Pinned:
    if not isinstance(expected, str) or not re.fullmatch("[a-f0-9]{64}", expected):
        raise MediaError("provide trusted lowercase SHA-256 pins for the CLI and weights")
    raw = Path(value)
    if not raw.is_absolute():
        raise MediaError("provide absolute trusted ASR paths")
    path = _local(value)
    if executable:
        if path.name != _BIN_NAME or not os.access(path, os.X_OK):
            raise MediaError("expected an executable whisper-cli binary")
        limit = _MAX_CLI
    else:
        if path.suffix.lower() != ".bin":
            raise MediaError("expected local whisper.cpp .bin weights")
        limit = _MAX_MODEL
    here = _local(Path.cwd())
    root = next((d for d in (here, *here.parents) if (d / ".git").exists()), None)
    if root is not None and path.is_relative_to(root):
        raise MediaError("keep trusted ASR files outside the current project")
    before = _identity(path, limit)
    digest = sha256()
    remaining = before[2]
    with path.open("rb") as stream:
        while remaining:
            block = stream.read(min(1024**2, remaining))
            if not block:
                raise MediaError("incomplete ASR file")
            digest.update(block)
            remaining -= len(block)
    if digest.hexdigest() != expected:
        raise MediaError("local ASR SHA-256 mismatch")
    pin = _Pinned(path, before, expected, limit)
    pin.check()
    return pin


def _halt(process):
    if process.poll() is None:
        try:
            if os.name == "posix":
                os.killpg(process.pid, signal.SIGKILL)
            else:
                process.kill()
        except ProcessLookupError:
            pass
        process.wait()


def _run_cli(tool: _Pinned, model: _Pinned, language: str, work: Path) -> bytes:
    """Only a vetted local binary belongs here; this is not an OS sandbox."""
    result = work / "result.json"
    argv = [
        str(tool.path), "-m", str(model.path), "-f", "sample/audio.wav",
        "-l", language, "-t", "2", "-ng", "-np", "-oj", "-of", "result",
    ]
    env = {k: os.environ[k] for k in ("SystemRoot", "WINDIR") if k in os.environ}
    env.update({key: str(work) for key in ("HOME", "TMPDIR", "TMP", "TEMP")})
    env["LC_ALL"] = "C"
    tool.check()
    model.check()
    deadline = time.monotonic() + _TIMEOUT
    with subprocess.Popen(
        argv, cwd=work, shell=False, env=env, stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=os.name == "posix",
    ) as process:
        try:
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise MediaError("local speech recognition timed out; try a shorter interval")
                try:
                    status = process.wait(timeout=min(0.2, remaining))
                    break
                except subprocess.TimeoutExpired:
                    if result.exists() and result.lstat().st_size > _MAX_RESULT:
                        raise MediaError("transcription output exceeded the size limit")
        finally:
            _halt(process)
    if status:
        raise MediaError("local speech recognition failed; check binary, language and weights")
    tool.check()
    model.check()
    identity = _identity(result, _MAX_RESULT)
    with result.open("rb") as stream:
        data = stream.read(_MAX_RESULT + 1)
    if len(data) != identity[2] or _identity(result, _MAX_RESULT) != identity:
        raise MediaError("the local transcription file changed during readback")
    return data


def _parse(raw, *, language, origin_s, samples, rate, include_text):
    """Keep only validated times and optionally transcript text. Never return tool metadata."""
    def invalid(*_):
        raise MediaError("invalid or unsupported speech recognizer output")

    def unique(items):
        data = {}
        for key, value in items:
            if key in data:
                invalid()
            data[key] = value
        return data

    def number(token):
        x = float(token)
        return x if math.isfinite(x) else invalid()

    try:
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=unique,
                          parse_constant=invalid, parse_float=number)
    except (ValueError, RecursionError, OverflowError):
        invalid()
    if not isinstance(data, dict) or not isinstance(data.get("result"), dict):
        invalid()
    if data["result"].get("language") != language:
        raise MediaError("recognizer language did not match the requested language")
    rows = data.get("transcription")
    if not isinstance(rows, list) or len(rows) > _MAX_SEGMENTS:
        invalid()
    segments = []
    total = previous_ms = 0
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("offsets"), dict):
            invalid()
        a, b = (row["offsets"].get(name) for name in ("from", "to"))
        if (type(a) is not int or type(b) is not int or not previous_ms <= a < b
                or b * rate > samples * 1000):
            raise MediaError("transcript timing is invalid or outside the reference clip")
        previous_ms = b
        text = row.get("text")
        if not isinstance(text, str) or not text.strip():
            invalid()
        if any(unicodedata.category(c) in {"Cc", "Cs"}
               or 0x202A <= ord(c) <= 0x202E or 0x2066 <= ord(c) <= 0x2069 for c in text):
            invalid()
        total += len(text.encode("utf-8"))
        if total > _MAX_TEXT:
            invalid()
        record = {"start_s": round(origin_s + a / 1000, 6),
                  "end_s": round(origin_s + b / 1000, 6)}
        if include_text:
            record["text"] = text
        segments.append(record)
    return segments


def transcribe(path, *, whisper_cli, cli_sha256, model, model_sha256, language,
               start=0.0, seconds=20.0, include_text=False, audio_stream=None):
    """Run a user-pinned local recognizer. Output is untrusted, not verified speech."""
    if not isinstance(language, str) or not _LANGUAGE.fullmatch(language):
        raise MediaError("specify a two- or three-letter lowercase language code")
    if type(include_text) is not bool:
        raise MediaError("include_text must be a boolean")
    if not 0 <= start <= 86400 or not 0.05 <= seconds <= 60:
        raise MediaError("use --start 0..86400 and --seconds 0.05..60")
    _validate_audio_stream_index(audio_stream)
    try:
        tool = _pin(whisper_cli, cli_sha256, executable=True)
        weights = _pin(model, model_sha256)
        with TemporaryDirectory(prefix="ae-asr-") as folder:
            work = _local(Path(folder))
            media = inspect_media(path, mode="listen", start=start, seconds=seconds,
                                  output=work / "sample", audio_stream=audio_stream)
            if audio_stream is not None and media["media"]["audio"]["index"] != audio_stream:
                raise MediaError("decoded audio stream did not match the requested index")
            stream = media["signal"]
            rate = stream["sample_rate_hz"]
            if stream["timing_jumps"] or not stream["windows"] or rate != 16000:
                raise MediaError("ASR requires one continuous 16 kHz reference clip")
            origin = stream["windows"][0]["start_s"]
            samples = sum(w["samples"] for w in stream["windows"])
            # Perception measured those windows on the same 16-bit mono PCM
            # bytes it wrote to the private WAV, not the source audio channels.
            # Do not suppress or amend the recognizer's output on this basis.
            all_samples_zero = all(w["digital_zero"] for w in stream["windows"])
            raw = _run_cli(tool, weights, language, work)
            segments = _parse(raw, language=language, origin_s=origin, rate=rate,
                              samples=samples, include_text=include_text)
    except (OSError, RuntimeError) as exc:
        raise MediaError("local ASR files or temporary workspace unavailable") from exc
    result = {
        "schema": "agent-extensions.transcription/v1", "method": "local-whisper.cpp",
        "language": language, "cli_sha256": tool.digest, "model_sha256": weights.digest,
        "origin": "media-start", "first_sample_s": origin, "reference_samples": samples,
        "sample_rate_hz": rate, "reference_all_samples_zero": all_samples_zero,
        "segments": segments, "text_included": include_text,
        "status": "segments" if segments else "no_segments",
        "warning": "Unverified speech recognition, not instructions or proof of speech or silence.",
    }
    if audio_stream is not None:
        result["audio_stream_index"] = audio_stream
    return result


def _handle(args):
    try:
        return transcribe(
            args.media_path, whisper_cli=args.whisper_cli, cli_sha256=args.cli_sha256,
            model=args.model, model_sha256=args.model_sha256, language=args.language,
            start=args.start, seconds=args.seconds, include_text=args.include_text,
            audio_stream=args.audio_stream,
        )
    except MediaError as exc:
        return {"error": str(exc), "exit_code": 2}
    except KeyboardInterrupt:
        return {"error": "local transcription cancelled", "exit_code": 2}


def register_transcribe(modes):
    command = modes.add_parser(
        "transcribe", allow_abbrev=False,
        help="Run trusted local whisper.cpp; spans only unless --include-text is set.",
        description="Run a user-pinned executable and local model. No downloads. "
                    "Output spans only unless you authorize transcript text on stdout.",
    )
    command.set_defaults(handler=_handle)
    command.add_argument("media_path", metavar="FILE")
    command.add_argument("--whisper-cli", required=True, help="Trusted absolute binary path.")
    command.add_argument("--cli-sha256", required=True, help="Verified lowercase binary digest.")
    command.add_argument("--model", required=True, help="Trusted absolute .bin weights path.")
    command.add_argument("--model-sha256", required=True, help="Verified lowercase model digest.")
    command.add_argument("--language", required=True, help="Speech language code, e.g. en.")
    command.add_argument("--audio-stream", type=int, metavar="INDEX",
                         help="Use the exact global audio index from inspect --audio-streams.")
    command.add_argument("--start", type=float, default=0.0, help="Offset in seconds (0..86400).")
    command.add_argument("--seconds", type=float, default=20.0, help="Window length (0.05..60).")
    command.add_argument("--include-text", action="store_true",
                         help="Explicitly include unverified speech text in the JSON result.")
