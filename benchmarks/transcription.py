"""Opt-in evaluation on a user-prepared, private set. See docs/transcription-benchmark.md."""

import argparse
import hashlib
import json
from pathlib import Path
import re
import statistics
import time
from typing import NamedTuple
import unicodedata
import wave

from agent_extensions import transcription as asr
from agent_extensions.perception import MediaError, _local

_GROUPS = ("speech", "silence", "music")
_RATE = 16000


class Case(NamedTuple):
    clip: Path
    identity: tuple
    samples: int
    group: str
    reference: list[str]
    onset_s: float | None
    offset_s: float | None


def words(text):
    """Preserve punctuation and diacritics; casefold and split on whitespace."""
    return unicodedata.normalize("NFC", text.casefold()).split()


def edits(reference, candidate):
    """Unit-cost Levenshtein alignment. Ties prefer substitution, deletion, insertion."""
    prev = [(0, 0, j) for j in range(len(candidate) + 1)]
    for i, token in enumerate(reference, 1):
        row = [(0, i, 0)]
        for j, other in enumerate(candidate, 1):
            if token == other:
                row.append(prev[j - 1])
                continue
            a, b, c = prev[j - 1]
            d, e, f = prev[j]
            g, h, k = row[-1]
            row.append(min((a + 1, b, c), (d, e + 1, f), (g, h, k + 1), key=sum))
        prev = row
    return prev[-1]


def _unique(pairs):
    item = dict(pairs)
    if len(item) != len(pairs):
        raise ValueError
    return item


def load_cases(manifest: str | Path) -> list[Case]:
    path = _local(manifest)
    identity = asr._identity(path, 128 * 1024)
    with path.open("rb") as data:
        raw = data.read(128 * 1024 + 1)
    if len(raw) != identity[2] or identity != asr._identity(path, 128 * 1024):
        raise ValueError
    rows = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
    if not isinstance(rows, list) or not 1 <= len(rows) <= 8:
        raise ValueError

    seen = set()
    cases = []
    for row in rows:
        if not isinstance(row, dict) or row.get("group") not in _GROUPS:
            raise ValueError
        name, group = row.get("file"), row["group"]
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,62}\.wav", name):
            raise ValueError
        clip = _local(path.parent / name)
        if clip.parent != path.parent:
            raise ValueError
        signature = asr._identity(clip, 2 * 1024**2)
        with wave.open(str(clip), "rb") as source:
            if (source.getnchannels(), source.getsampwidth(), source.getframerate()) != (1, 2, _RATE):
                raise ValueError
            samples = source.getnframes()
            if not 800 <= samples <= 60 * _RATE:
                raise ValueError
            audio = source.readframes(samples)
        fingerprint = hashlib.sha256(audio).digest()
        if len(audio) != samples * 2 or fingerprint in seen:
            raise ValueError
        seen.add(fingerprint)
        required = {"file", "group"}
        reference, onset, offset = [], None, None
        if group == "speech":
            required.update(("reference", "start_ms", "end_ms"))
            text, a, b = row.get("reference"), row.get("start_ms"), row.get("end_ms")
            if (not isinstance(text, str) or type(a) is not int or type(b) is not int
                    or not 0 <= a < b or b * _RATE > samples * 1000):
                raise ValueError
            reference = words(text)
            if not 1 <= len(reference) <= 256:
                raise ValueError
            onset, offset = a / 1000, b / 1000
        if set(row) != required:
            raise ValueError
        cases.append(Case(clip, signature, samples, group, reference, onset, offset))
    return cases


def _ratio(n, d):
    return n / d if d else None


def _summary(group, trials):
    # A valid empty result counts as observed. Failed trials never count as silence.
    valid = [(case, segments, elapsed) for case, segments, elapsed in trials if segments is not None]
    elapsed = sum(t for _, _, t in trials)
    duration = sum(c.samples for c, _, _ in valid) / _RATE
    result = {
        "clips": len(trials), "completed": len(valid), "failed": len(trials) - len(valid),
        "audio_s": sum(c.samples for c, _, _ in trials) / _RATE,
        "completed_audio_s": duration, "elapsed_s": elapsed,
        "elapsed_per_completed_audio_second": _ratio(sum(t for _, _, t in valid), duration),
    }
    if group != "speech":
        nonempty = sum(bool(segments) for _, segments, _ in valid)
        return {**result, "nonempty_outputs": nonempty,
                "nonempty_rate_completed": _ratio(nonempty, len(valid))}
    sub = delete = insert = n = 0
    onsets, offsets = [], []
    for case, segments, _ in valid:
        candidate = words(" ".join(segment["text"] for segment in segments))
        s, d, i = edits(case.reference, candidate)
        sub, delete, insert, n = sub + s, delete + d, insert + i, n + len(case.reference)
        if segments:
            onsets.append(abs(segments[0]["start_s"] - case.onset_s))
            offsets.append(abs(segments[-1]["end_s"] - case.offset_s))
    total = sum(len(case.reference) for case, _, _ in trials)
    errors = sub + delete + insert
    return {
        **result, "reference_words": total, "completed_reference_words": n,
        "substitutions": sub, "deletions": delete, "insertions": insert,
        "wer_completed": _ratio(errors, n),
        "wer_if_failures_empty": _ratio(errors + total - n, total),
        "scored_envelopes": len(onsets),
        "median_abs_onset_error_s": statistics.median(onsets) if onsets else None,
        "median_abs_offset_error_s": statistics.median(offsets) if offsets else None,
    }


def evaluate(cases, options):
    trials = {name: [] for name in _GROUPS}
    for case in cases:
        start = time.perf_counter()
        try:
            if asr._identity(case.clip, 2 * 1024**2) != case.identity:
                raise MediaError("recording changed")
            result = asr.transcribe(case.clip, seconds=case.samples / _RATE, include_text=True, **options)
            segments = result["segments"]
            if (result["first_sample_s"] != 0 or result["reference_samples"] != case.samples
                    or result["sample_rate_hz"] != _RATE or result["text_included"] is not True
                    or sum(len(words(row["text"])) for row in segments) > 512
                    or asr._identity(case.clip, 2 * 1024**2) != case.identity):
                raise MediaError("invalid reference audio or excessive transcription")
        except (MediaError, OSError):
            segments = None
        trials[case.group].append((case, segments, time.perf_counter() - start))
    return {
        "schema": "agent-extensions.asr-benchmark/v1",
        "settings": {key: options[key] for key in ("language", "cli_sha256", "model_sha256")},
        "groups": {name: _summary(name, rows) for name, rows in trials.items()},
    }


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, "Invalid arguments; see --help.\n")


def main():
    parser = _Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("manifest")
    parser.add_argument("--authorized-local-inputs", action="store_true", required=True,
                        help="Confirm authorization to process every listed local clip and reference.")
    for option in ("whisper-cli", "cli-sha256", "model", "model-sha256", "language"):
        parser.add_argument("--" + option, required=True)
    options = vars(parser.parse_args())
    options.pop("authorized_local_inputs")
    try:
        cases = load_cases(options.pop("manifest"))
        if not re.fullmatch("[a-z]{2,3}", options["language"]):
            raise ValueError
        # Fail configuration before including any measurements. Each measured
        # invocation still checks both pins because the application does too.
        asr._pin(options["whisper_cli"], options["cli_sha256"], executable=True)
        asr._pin(options["model"], options["model_sha256"])
        report = evaluate(cases, options)
    except (ValueError, OSError, RuntimeError, EOFError, wave.Error, OverflowError):
        print(json.dumps({"error": "Check the manifest, local WAV files and trusted tool/model pins."}))
        return 2
    except KeyboardInterrupt:
        print(json.dumps({"error": "Benchmark cancelled; no aggregate reported."}))
        return 2
    print(json.dumps(report, allow_nan=False))
    return int(any(row["failed"] for row in report["groups"].values()))


if __name__ == "__main__":
    raise SystemExit(main())
