"""Offline fixture-builder tests. No recognizer, weights or network needed."""

import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import wave
from unittest.mock import patch

BENCH = Path(__file__).resolve().parents[1] / "benchmarks"
BUILDER = BENCH / "transcription_fixture.py"


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


fixture = load(BUILDER, "fixture_builder")
scorer = load(BENCH / "transcription.py", "transcription_benchmark")


class FixtureBuilderTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source, self.ref = self.root / "private.wav", self.root / "refs.txt"
        self.dest = self.root / "out"
        self.audio = fixture._wav(b"\x01\x00" * 8000)
        self.source.write_bytes(self.audio)
        self.ref.write_text(" Distinctive reference text.\n", encoding="utf-8")

    def prepare(self, **kwargs):
        options = {"start_ms": 25, "end_ms": 425, **kwargs}
        return fixture.build(self.source, self.ref, self.dest, **options)

    def test_control_hashes_and_manifest_accepted_by_existing_scorer(self):
        from hashlib import sha256

        result = self.prepare()
        self.assertEqual(result["speech_audio_s"], 0.5)
        self.assertEqual(result["control_audio_s"], 11)
        self.assertTrue(result["exact_controls"])
        self.assertEqual((self.dest / "speech.wav").read_bytes(), self.audio)
        for name in fixture.CONTROL_HASHES:
            raw = (self.dest / name).read_bytes()
            self.assertEqual(sha256(raw).hexdigest(), result["sha256"][name])
            self.assertEqual(sha256(raw).hexdigest(), fixture.CONTROL_HASHES[name])
            with wave.open(io.BytesIO(raw)) as w:
                self.assertEqual(w.getparams()[:4], (1, 2, 16000, 176000))
                self.assertEqual(any(w.readframes(176000)), name != "silence.wav")
        cases = scorer.load_cases(self.dest / "plan.json")
        self.assertEqual([c.group for c in cases], ["speech", "silence", "music"])
        self.assertEqual(cases[0].reference, ["distinctive", "reference", "text."])
        self.assertEqual((cases[0].onset_s, cases[0].offset_s), (0.025, 0.425))
        self.assertNotIn("reference text", json.dumps(result))
        self.assertNotIn(str(self.root), json.dumps(result))

    def test_uncalibrated_waveform_refused(self):
        with patch.dict(fixture.CONTROL_HASHES, {"tones.wav": "0" * 64}), \
                self.assertRaisesRegex(fixture.MediaError, "differs on this platform"):
            self.prepare()
        self.assertFalse(self.dest.exists())

    def test_existing_dest_and_invalid_bounds_do_not_write(self):
        for a, b in ((0, 501), (True, 100), (100, 100), (-1, 100)):
            with self.subTest(start=a, end=b), self.assertRaises(fixture.MediaError):
                self.prepare(start_ms=a, end_ms=b)
            self.assertFalse(self.dest.exists())
        self.dest.mkdir()
        sentinel = self.dest / "speech.wav"
        sentinel.write_bytes(b"do not overwrite")
        with self.assertRaises(fixture.MediaError):
            self.prepare()
        self.assertEqual(sentinel.read_bytes(), b"do not overwrite")

    def test_unusable_input_refused_before_output(self):
        self.ref.write_text(" ", encoding="utf-8")
        with self.assertRaises(fixture.MediaError):
            self.prepare()
        self.ref.write_text("test words")
        self.source.write_bytes(fixture._wav(b"\0\0" * 8000))
        with self.assertRaises(fixture.MediaError):
            self.prepare()
        self.source.write_bytes(self.audio[:-8])
        with self.assertRaises(fixture.MediaError):
            self.prepare()
        self.assertFalse(self.dest.exists())

    def test_consent_required_and_no_private_paths_in_errors(self):
        argv = [sys.executable, "-B", str(BUILDER), str(self.source),
                str(self.ref), str(self.dest), "--start-ms", "5", "--end-ms", "500"]
        result = subprocess.run(argv, capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 2)
        self.assertFalse(self.dest.exists())
        self.assertNotIn(str(self.root), result.stdout + result.stderr)
        self.ref.write_bytes(b"\xffinvalid")
        result = subprocess.run([*argv, "--authorized-local-inputs"], capture_output=True,
                                text=True, timeout=10)
        self.assertEqual(result.returncode, 2)
        self.assertIn("error", json.loads(result.stdout))
        self.assertNotIn(str(self.root), result.stdout + result.stderr)
        self.assertFalse(self.dest.exists())


if __name__ == "__main__":
    unittest.main()
