"""Tests for explicit caption-to-visual review."""
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from agent_extensions import perception as p


@unittest.skipUnless(hasattr(os, "O_NOFOLLOW") and hasattr(os, "O_NONBLOCK"),
                     "requires checked local input support")
class CueReviewTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.media = self.root / "source.mkv"
        self.captions = self.root / "review.srt"
        self.captions.write_text("1\n00:01:05,000 --> 00:01:06,000\nPRIVATE chronicle\n", encoding="utf-8")

    def run_cli(self, phrase="private chronicle", offset="2", pin=None):
        command = [sys.executable, "-m", "agent_extensions", "perception", "cue-review",
                   str(self.media), "--captions", str(self.captions),
                   "--captions-sha256", pin or sha256(self.captions.read_bytes()).hexdigest(),
                   "--phrase", phrase, "--offset", offset]
        result = subprocess.run(command, text=True, capture_output=True, check=False, timeout=30)
        self.assertNotIn("chronicle", result.stdout + result.stderr)
        return result.returncode, json.loads(result.stdout)

    def test_no_match_does_not_open_missing_video(self):
        code, report = self.run_cli(phrase="not found", offset="-2")
        self.assertEqual((code, report["status"], report["windows"]), (0, "no_matching_cues", []))
        self.assertEqual(report["caption_to_media_offset_s"], -2)

    def test_refuses_bad_pin_and_entire_malformed_sidecar(self):
        code, report = self.run_cli(pin="0" * 64)
        self.assertEqual(code, 2)
        self.assertIn("digest", report["error"])
        self.captions.write_bytes(self.captions.read_bytes() + b"\n2\ninvalid\nSECRET\n")
        code, report = self.run_cli()
        self.assertEqual(code, 2)
        self.assertNotIn("SECRET", str(report))

    def test_correct_offset_isolates_visual_change(self):
        try:
            ffmpeg = p._tool("ffmpeg")
            p._tool("ffprobe")
        except p.MediaError:
            self.skipTest("requires real FFmpeg")
        subprocess.run([ffmpeg, "-nostdin", "-v", "error", "-f", "lavfi", "-i",
                        "color=blue:s=160x90:r=20:d=85", "-vf",
                        "drawbox=x=100:y=40:w=25:h=10:c=yellow:t=fill:enable='gte(t,67.5)',drawbox=x=12:y=15:w=30:h=30:c=white:t=fill:enable='gte(t,3)'",
                        "-c:v", "ffv1", "-threads", "1", str(self.media)],
                       check=True, timeout=15)
        code, report = self.run_cli()
        self.assertEqual(code, 0, report)
        window = report["windows"][0]
        self.assertEqual(window["mapped_media_s"], [67, 68])
        self.assertTrue(any(c[0] <= 67.5 <= c[1] for c in window["candidates"]))
        code, report = self.run_cli(offset="5")
        self.assertEqual(code, 0, report)
        self.assertEqual(report["windows"][0]["candidates"], [])
        code, report = self.run_cli(offset="20")
        self.assertEqual(code, 2, report)
        self.assertIn("outside media", report["error"])


class CueReviewGuardTests(unittest.TestCase):
    def test_unsupported_host_refuses_before_opening_inputs(self):
        from contextlib import redirect_stderr, redirect_stdout
        from io import StringIO
        from unittest.mock import patch

        from agent_extensions import _perception_cues
        from agent_extensions.__main__ import main

        stdout, stderr = StringIO(), StringIO()
        private = "PRIVATE CAPTION SEARCH"
        with patch.object(_perception_cues, "os", object()), patch.object(
            _perception_cues, "_read_file", side_effect=AssertionError("must not read a file"),
        ), redirect_stdout(stdout), redirect_stderr(stderr):
            code = main(["perception", "cue-review", "missing.mkv", "--captions", "missing.srt",
                         "--captions-sha256", "0" * 64, "--phrase", private, "--offset", "0"])
        self.assertEqual(code, 2)
        self.assertNotIn(private, stdout.getvalue() + stderr.getvalue())
        self.assertIn("checked local input support", stdout.getvalue())
