"""Generate the 11 s speech-free controls and manifest for a local ASR smoke test."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import math
from pathlib import Path
import wave

from agent_extensions.perception import MediaError, _local
from agent_extensions.transcription import _identity

RATE = 16_000
DURATION = 11
CONTROL_HASHES = {
    "silence.wav": "1a092b23d9dfe64d53943d18262c0a49eaf32c5ab5f2b016cd8edd16ec9440dd",
    "tones.wav": "6f3aca32a0641516176382664935e320e7e467110168d5c7f07c1df14862ce93",
}


def _bytes(path, limit: int) -> bytes:
    path = _local(path)
    before = _identity(path, limit)
    with path.open("rb") as source:
        data = source.read(limit + 1)
    if len(data) != before[2] or before != _identity(path, limit):
        raise ValueError
    return data


def _wav(pcm: bytes) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as output:
        output.setparams((1, 2, RATE, 0, "NONE", "raw"))
        output.writeframes(pcm)
    return buffer.getvalue()


def _controls() -> dict[str, bytes]:
    # These constants, expression grouping and integer truncation preserve the
    # two fixtures from the Linux CPU qualification. Verify on this platform.
    count = DURATION * RATE
    period = RATE // 2
    notes = (261.626, 329.628, 391.995, 523.251, 391.995, 329.628, 293.665)
    tone = bytearray()
    for k in range(count):
        onset, hz = k % period, notes[k // period % len(notes)]
        envelope = math.sin(math.pi * onset / period) ** 2
        sample = envelope * sum(math.sin(2 * math.pi * hz * h * onset / RATE) / h
                                for h in (1, 2, 3))
        tone += int(sample * 2600).to_bytes(2, "little", signed=True)
    return {"silence.wav": _wav(b"\0\0" * count), "tones.wav": _wav(tone)}


def build(speech, reference, destination, *, start_ms: int, end_ms: int) -> dict:
    """Preserve user WAV bytes; never publish to an existing path."""
    output = _local(destination)
    if output.exists() or not output.parent.is_dir():
        raise MediaError("choose a new output directory inside an existing, trusted parent")
    audio = _bytes(speech, 2 * 1024**2)
    text = _bytes(reference, 64 * 1024).decode("utf-8").strip()
    if not 1 <= len(text.split()) <= 256:
        raise MediaError("provide a UTF-8 transcript containing 1 to 256 words")
    with wave.open(io.BytesIO(audio), "rb") as source:
        if source.getparams()[:3] != (1, 2, RATE):
            raise MediaError("provide a mono 16-bit, 16 kHz PCM WAV")
        samples = source.getnframes()
        if (not 800 <= samples <= 60 * RATE or type(start_ms) is not int
                or type(end_ms) is not int or not 0 <= start_ms < end_ms
                or end_ms * RATE > samples * 1000):
            raise MediaError("use 50 ms to 60 s of audio and speech bounds within the clip")
        pcm = source.readframes(samples)
        if len(pcm) != 2 * samples:
            raise MediaError("the WAV payload is truncated")
        if not any(pcm):
            raise MediaError("the supplied speech WAV has no nonzero samples")
    controls = _controls()
    if any(hashlib.sha256(content).hexdigest() != CONTROL_HASHES[name]
           for name, content in controls.items()):
        raise MediaError("control waveform differs on this platform; refusing to label it an exact reproduction")
    with wave.open(io.BytesIO(controls["tones.wav"]), "rb") as pitch:
        if pcm == pitch.readframes(pitch.getnframes()):
            raise MediaError("the supplied speech WAV is identical to the arpeggio control")
    rows = [
        {"file": "speech.wav", "group": "speech", "reference": text,
         "start_ms": start_ms, "end_ms": end_ms},
        {"file": "silence.wav", "group": "silence"},
        {"file": "tones.wav", "group": "music"},
    ]
    files = {"speech.wav": audio, **controls,
             "plan.json": json.dumps(rows).encode("utf-8")}
    if len(files["plan.json"]) > 128 * 1024:
        raise MediaError("the encoded manifest exceeds 128 KiB")
    # New directory and exclusive files: never overwrite an existing artifact.
    # A partial new directory may remain after an I/O error; no success report.
    output.mkdir(mode=0o700, exist_ok=False)
    for name, content in files.items():
        with (output / name).open("xb") as target:
            target.write(content)
    return {"sample_rate_hz": RATE, "control_audio_s": DURATION,
            "speech_audio_s": samples / RATE, "exact_controls": True,
            "sha256": {name: hashlib.sha256(content).hexdigest()
                       for name, content in files.items()}}


class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, "Invalid arguments; see --help.\n")


def main(argv=None):
    parser = Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("speech", metavar="SPEECH_WAV")
    parser.add_argument("reference", metavar="REFERENCE_TXT")
    parser.add_argument("destination", metavar="NEW_OUTPUT_DIRECTORY")
    parser.add_argument("--start-ms", type=int, required=True)
    parser.add_argument("--end-ms", type=int, required=True)
    parser.add_argument("--authorized-local-inputs", action="store_true", required=True,
                        help="Confirm permission to copy this audio and its reference locally.")
    args = parser.parse_args(argv)
    try:
        value = build(args.speech, args.reference, args.destination,
                      start_ms=args.start_ms, end_ms=args.end_ms)
    except MediaError as exc:
        value = {"error": str(exc)}
    except (ValueError, OSError, RuntimeError, EOFError, wave.Error):
        value = {"error": "check the local inputs and output permissions; do not use partial outputs"}
    except KeyboardInterrupt:
        value = {"error": "fixture generation cancelled; do not use partial outputs"}
    print(json.dumps(value, allow_nan=False))
    return 2 if "error" in value else 0


if __name__ == "__main__":
    raise SystemExit(main())
