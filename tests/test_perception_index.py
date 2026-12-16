"""Private synthetic clips; no external media, native agents, or network."""

from contextlib import redirect_stdout
import hashlib
from io import StringIO
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from agent_extensions import __main__ as main
from agent_extensions import _perception_index as nav


def _arguments(root, source, output, *, batch=1, tail=()):
    return [
        "perception", "index", str(source), "--start", "0", "--end", "176", "--window", "60",
        "--overlap", "1", "--hz", "4", "--max-windows", "3", "--batch", str(batch),
        "--output", str(root / output), *tail,
    ]


def _prior(root, report, directory):
    proof = report["checkpoint"]
    file = root / directory / proof["file"]
    assert hashlib.sha256(file.read_bytes()).hexdigest() == proof["sha256"]
    return ["--resume", str(file), "--resume-sha256", proof["sha256"]]


@unittest.skipUnless(nav.pinned_outputs_supported(), "checked output directories required")
class IndexGuardTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.source = self.root / "benign-control.mkv"
        self.source.write_bytes(b"synthetic before decoder")
        algorithms = {key: "c" * 64 for key in ("ffmpeg", "ffprobe", "perception", "index")}
        self.enterContext(patch.object(nav, "_algorithm", return_value=(algorithms, {})))

    def run_local(self, output, *, batch=1, tail=(), code=0):
        text = StringIO()
        with redirect_stdout(text):
            actual = main.main(_arguments(self.root, self.source, output, batch=batch, tail=tail))
        self.assertEqual(actual, code, text.getvalue())
        return json.loads(text.getvalue())

    def test_interrupt_keeps_progress_and_resume_does_not_decode_checkpointed_windows(self):
        first = {"state": "sampled", "first_s": 0, "last_s": 59.75, "probes": 240,
                 "largest_probe_gap_s": [0, 0.25], "candidates": [], "omitted_candidates": 0}
        with patch.object(nav, "_collect", side_effect=[first, KeyboardInterrupt()]) as read:
            interim = self.run_local("first", batch=3, code=130)
            self.assertEqual(read.call_count, 2)
        self.assertEqual(interim["counts"], {"sampled": 1, "failed": 0, "pending": 2})
        prior = _prior(self.root, interim, "first")
        before = Path(prior[1]).read_bytes()
        with patch.object(nav, "_collect", return_value={"state": "failed", "reason": "window_inspection_failed"}) as read:
            again = self.run_local("again", batch=1, tail=prior, code=1)
            self.assertEqual(read.call_args.args[1], [59000, 119000])
        self.assertEqual(again["status"], "partial_failures")
        self.assertEqual(again["counts"], {"sampled": 1, "failed": 1, "pending": 1})
        self.assertEqual(Path(prior[1]).read_bytes(), before)

    def test_changed_algorithm_cannot_reuse_even_a_pinned_checkpoint(self):
        with patch.object(nav, "_collect", return_value={"state": "failed", "reason": "window_inspection_failed"}):
            first = self.run_local("original-policy", code=1)
        prior = _prior(self.root, first, "original-policy")
        with patch.object(nav, "_algorithm", return_value=({"changed": "d" * 64}, {})):
            with patch.object(nav, "_collect", side_effect=AssertionError):
                self.assertIn("does not bind", self.run_local("changed-policy", tail=prior, code=2)["error"])
        self.assertFalse((self.root / "changed-policy").exists())

    def test_bad_plan_or_binding_does_not_create_new_output(self):
        with patch.object(nav, "_collect", return_value={"state": "failed", "reason": "window_inspection_failed"}):
            first = self.run_local("first", code=1)
        prior = _prior(self.root, first, "first")
        with patch.object(nav, "_collect", side_effect=AssertionError):
            self.assertIn("cap", self.run_local("invalid-plan", tail=("--max-windows", "2"), code=2)["error"])
            self.assertIn("SHA", self.run_local("invalid-pin", tail=(*prior[:3], "0" * 64), code=2)["error"])
            self.source.write_bytes(b"changed synthetic source")
            self.assertIn("does not bind", self.run_local("new-source", tail=prior, code=2)["error"])
            self.assertFalse(any((self.root / leaf).exists() for leaf in ("invalid-plan", "invalid-pin", "new-source")))


@unittest.skipUnless(nav.pinned_outputs_supported() and shutil.which("ffmpeg") and shutil.which("ffprobe"),
                     "FFmpeg and checked output directories required")
class IndexMediaTests(unittest.TestCase):
    def test_real_video_index_and_resume_collapse_exact_overlap_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            video = root / "synthetic-cut-and-flash.mkv"
            width, height, fps = 64, 36, 16
            frames = [bytes(c) * (width * height) for c in ((0, 0, 0), (255, 255, 255), (255, 0, 0))]
            raw = bytearray()
            for index in range(176 * fps):
                t = index / fps
                raw.extend(frames[1 if t == 142.0625 else 2 if 118.5 <= t < 120 else 1 if 60 <= t < 118.5 else 0])
            subprocess.run([
                "ffmpeg", "-nostdin", "-v", "error", "-f", "rawvideo", "-pixel_format", "rgb24",
                "-video_size", f"{width}x{height}", "-framerate", str(fps), "-i", "pipe:0",
                "-c:v", "ffv1", "-threads", "1", "-g", str(fps), str(video),
            ], input=bytes(raw), check=True, timeout=20)

            def index(name, *, batch, tail=()):
                run = subprocess.run([sys.executable, "-m", "agent_extensions",
                                      *_arguments(root, video, name, batch=batch, tail=tail)],
                                     check=True, text=True, capture_output=True, timeout=25)
                return json.loads(run.stdout)

            initial = index("scan-first", batch=1)
            self.assertEqual(initial["counts"], {"sampled": 1, "failed": 0, "pending": 2})
            prior = _prior(root, initial, "scan-first")
            old_blob = Path(prior[1]).read_bytes()
            observed = index("scan-rest", batch=3, tail=prior)
            self.assertEqual(observed["processed_this_call"], 2)
            self.assertEqual(observed["counts"], {"sampled": 3, "failed": 0, "pending": 0})
            self.assertEqual(observed["coverage"][0], initial["coverage"][0])
            self.assertEqual(Path(prior[1]).read_bytes(), old_blob)
            self.assertEqual([(r["last_before_s"], r["first_observed_s"], r["source_windows"])
                              for r in observed["candidates"]],
                             [(59.75, 60, [2]), (118.25, 118.5, [2, 3]), (119.75, 120, [3])])
            self.assertFalse(observed["native_model_analysis"])
            self.assertNotIn(str(video), json.dumps(observed))
            self.assertEqual(set(p.suffix for p in (root / "scan-rest").iterdir()), {".json"})
