"""Score synthetic statements and controlled failures, never real speech or credentials."""

import importlib.util
import itertools
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import wave

SCRIPT = Path(__file__).resolve().parents[1] / "benchmarks" / "transcription.py"
_spec = importlib.util.spec_from_file_location("ae_speech_eval", SCRIPT)
bench = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bench)


def oracle(a, b):
    """Independent scalar distance over all possible leading edits of small strings."""
    if not a or not b:
        return len(a) + len(b)
    return min(1 + oracle(a[1:], b), 1 + oracle(a, b[1:]),
               int(a[0] != b[0]) + oracle(a[1:], b[1:]))


class AlignmentTests(unittest.TestCase):
    def test_exhaustive_short_sequences_and_accounting(self):
        samples = [seq for n in range(4) for seq in itertools.product(("a", "b"), repeat=n)]
        for ref, hyp in itertools.product(samples, repeat=2):
            s, d, i = bench.edits(ref, hyp)
            self.assertEqual(s + d + i, oracle(ref, hyp))
            self.assertEqual(len(ref) - d + i, len(hyp))

    def test_normalization_and_tie_breaking(self):
        self.assertEqual(bench.words("  CAFÉ   tea\n"), bench.words("cafe\u0301 TEA"))
        self.assertNotEqual(bench.words("word"), bench.words("word."))
        self.assertEqual(bench.edits(["a", "b"], ["b", "a"]), (2, 0, 0))
        self.assertEqual(bench.edits([], ["a", "b"]), (0, 0, 2))
        self.assertEqual(bench.edits(["a"], []), (0, 1, 0))


def speech(filename, text):
    return {"file": filename, "group": "speech", "reference": text,
            "start_ms": 100, "end_ms": 400}


def answer(words="", start=0.1, end=0.4):
    return {
        "sample_rate_hz": 16000, "reference_samples": 8000, "first_sample_s": 0.0,
        "text_included": True, "segments": (
            [{"text": words, "start_s": start, "end_s": end}] if words else []
        ),
    }


class BenchmarkTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.manifest = self.base / "samples.json"
        self.options = {"language": "en", "cli_sha256": "a" * 64, "model_sha256": "b" * 64,
                        "whisper_cli": "private-cli", "model": "private-weights"}
        for k in range(1, 8):
            with wave.open(str(self.base / f"file{k}.wav"), "wb") as stream:
                stream.setparams((1, 2, 16000, 0, "NONE", "raw"))
                stream.writeframes(bytes([k, 0]) * 8000)

    def cases(self, rows):
        self.manifest.write_text(json.dumps(rows), encoding="utf-8")
        return bench.load_cases(self.manifest)

    def test_known_wer_denominators_timing_and_privacy(self):
        cases = self.cases([
            speech("file1.wav", "a b c d"), speech("file2.wav", "e f"),
            speech("file3.wav", "g h"), speech("file4.wav", "i"),
            {"file": "file5.wav", "group": "silence"},
            {"file": "file6.wav", "group": "silence"},
            {"file": "file7.wav", "group": "music"},
        ])
        failed = bench.MediaError("private error")
        outputs = [answer("a b X d EXTRA", 0.15, 0.35), answer("e", 0.20, 0.4),
                   failed, answer(), answer("unexpected words"), failed, answer()]
        with patch.object(bench.asr, "transcribe", side_effect=outputs) as recognizer, \
                patch.object(bench.time, "perf_counter", side_effect=range(14)):
            report = bench.evaluate(cases, self.options)
        for call in recognizer.call_args_list:
            self.assertEqual(call.kwargs["seconds"], 0.5)
            self.assertTrue(call.kwargs["include_text"])
        for private in ["private", "unexpected", "EXTRA", "file1.wav", str(self.base)]:
            self.assertNotIn(private, json.dumps(report))
        group = report["groups"]["speech"]
        self.assertEqual((group["reference_words"], group["completed_reference_words"]), (9, 7))
        self.assertEqual((group["substitutions"], group["deletions"], group["insertions"]), (1, 2, 1))
        self.assertEqual(group["wer_completed"], 4 / 7)
        self.assertEqual(group["wer_if_failures_empty"], 6 / 9)
        self.assertEqual(group["scored_envelopes"], 2)
        self.assertAlmostEqual(group["median_abs_onset_error_s"], 0.075)
        self.assertAlmostEqual(group["median_abs_offset_error_s"], 0.025)
        self.assertEqual(group["audio_s"], 2.0)
        self.assertEqual(group["completed_audio_s"], 1.5)
        self.assertEqual(group["elapsed_s"], 4)
        self.assertEqual(group["elapsed_per_completed_audio_second"], 2)
        silence = report["groups"]["silence"]
        self.assertEqual((silence["completed"], silence["failed"]), (1, 1))
        self.assertEqual(silence["nonempty_rate_completed"], 1)
        self.assertEqual(report["groups"]["music"]["nonempty_rate_completed"], 0)

    def test_empty_group_zero_denominator_and_failed_trials(self):
        cases = self.cases([{"file": "file1.wav", "group": "silence"}])
        with patch.object(bench.asr, "transcribe", side_effect=bench.MediaError("failed")):
            groups = bench.evaluate(cases, self.options)["groups"]
        self.assertIsNone(groups["speech"]["wer_completed"])
        self.assertIsNone(groups["speech"]["wer_if_failures_empty"])
        self.assertIsNone(groups["silence"]["nonempty_rate_completed"])
        self.assertIsNone(groups["music"]["elapsed_per_completed_audio_second"])
        cases = self.cases([speech("file1.wav", "hello"), speech("file2.wav", "one two")])
        with patch.object(bench.asr, "transcribe", side_effect=[
            {**answer("ok"), "reference_samples": 7999}, answer("word " * 513),
        ]):
            scores = bench.evaluate(cases, self.options)["groups"]["speech"]
        self.assertIsNone(scores["wer_completed"])
        self.assertEqual(scores["wer_if_failures_empty"], 1)
        self.assertIsNone(scores["median_abs_onset_error_s"])
        self.assertEqual(scores["failed"], 2)

    def test_rejection_of_ambiguous_or_unbounded_sources_and_labels(self):
        row = speech("file1.wav", "word")
        duplicate = self.base / "duplicate.wav"
        duplicate.write_bytes((self.base / "file1.wav").read_bytes())
        for rows in [[], [row] * 9, [row, {**row, "file": duplicate.name}],
                     [{**row, "file": "../file1.wav"}], [{**row, "file": "http://example/x.wav"}],
                     [{**row, "group": "music"}], [{**row, "reference": " "}],
                     [{**row, "reference": "w " * 257}], [{**row, "start_ms": True}],
                     [{**row, "end_ms": 501}], [{**row, "model": "unexpected"}]]:
            with self.subTest(n=len(rows)), self.assertRaises(ValueError):
                self.cases(rows)
        self.manifest.write_text('[{"file":"a","file":"b"}]', encoding="utf-8")
        with self.assertRaises(ValueError):
            bench.load_cases(self.manifest)

    def test_audio_changed_after_manifest_check(self):
        cases = self.cases([speech("file1.wav", "ok")])
        cases[0].clip.write_bytes(b"changed")
        with patch.object(bench.asr, "transcribe", side_effect=AssertionError):
            report = bench.evaluate(cases, self.options)
        self.assertEqual(report["groups"]["speech"]["failed"], 1)

    def test_omitting_consent_does_not_echo_arguments(self):
        proc = subprocess.run([
            sys.executable, "-B", str(SCRIPT), "private-samples.json", "--language", "en",
            "--whisper-cli", "private-cli", "--model", "private-model",
            "--model-sha256", "a" * 64, "--cli-sha256", "b" * 64,
        ], text=True, capture_output=True, timeout=15)
        self.assertEqual(proc.returncode, 2, proc.stderr)
        self.assertNotIn("private", proc.stdout + proc.stderr)


if __name__ == "__main__":
    unittest.main()
