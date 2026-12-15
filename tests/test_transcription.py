"""Exercise the wrapper, not speech quality. The subprocess is a test double."""

import argparse
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import wave

from agent_extensions import perception, transcription as asr


def sample():
    return {
        "systeminfo": "system details should not leave the adapter",
        "params": {"model": "/private/path/to/weights"},
        "result": {"language": "en"},
        "transcription": [
            {"offsets": {"from": 10, "to": 260}, "text": "fixture words",
             "tokens": [{"text": "secret debug metadata"}]},
        ],
    }


class ParseTests(unittest.TestCase):
    def parse(self, data, text=False, **kwargs):
        encoded = data if isinstance(data, bytes) else json.dumps(data).encode()
        return asr._parse(encoded, language="en", origin_s=0.600063,
                          rate=16000, samples=8000, include_text=text, **kwargs)

    def test_original_timeline_and_allowlisted_fields(self):
        output = [{"start_s": 0.610063, "end_s": 0.860063}]
        self.assertEqual(self.parse(sample()), output)
        self.assertEqual(self.parse(sample(), True), [{**output[0], "text": "fixture words"}])

    def test_no_segments_are_not_an_assertion_of_silence(self):
        self.assertEqual(self.parse({**sample(), "transcription": []}), [])

    def test_malformed_json_and_private_or_unknown_schema(self):
        for invalid in [b"\xff", b"[", b'{"duplicate": 0,"duplicate":1}', b"NaN", b"1e9999",
                        [{}, {}], {}, {**sample(), "result": {"language": "fr"}},
                        {**sample(), "transcription": [{}]}]:
            with self.subTest(invalid=repr(invalid)[:36]), self.assertRaises(asr.MediaError):
                self.parse(invalid)

    def test_offsets_and_content_validation(self):
        for a, b in [(True, 5), (0, False), (-1, 8), (9, 7), (0, 0), (8.0, 9),
                     (1, 501), ("0", 20), (0, 10**22)]:
            item = sample()
            item["transcription"][0]["offsets"] = {"from": a, "to": b}
            with self.subTest(a=a, b=b), self.assertRaises(asr.MediaError):
                self.parse(item)
        for content in [None, "", "  ", "\x1b[3m", "bidi\u202e", "\ud800", "a" * 65537]:
            item = sample()
            item["transcription"][0]["text"] = content
            with self.subTest(size=len(content or "")), self.assertRaises(asr.MediaError):
                self.parse(item)
        item = sample()
        item["transcription"] *= 2
        with self.assertRaises(asr.MediaError):
            self.parse(item)
        item["transcription"] = [deepcopy(sample()["transcription"][0]) for _ in range(257)]
        with self.assertRaises(asr.MediaError):
            self.parse(item)

    def test_preflight_before_launch(self):
        with patch.object(asr.subprocess, "Popen", side_effect=AssertionError):
            for kw in ({"start": -1}, {"seconds": 61}, {"seconds": float("nan")},
                       {"include_text": 1}, {"language": "--help"}, {"cli_sha256": "not-pinned"}):
                options = {"whisper_cli": "/invalid/whisper-cli", "cli_sha256": "0" * 64,
                           "model": "/invalid/model.bin", "model_sha256": "1" * 64, "language": "en"}
                with self.subTest(kw=kw), self.assertRaises(asr.MediaError):
                    asr.transcribe("unused.wav", **{**options, **kw})

    def test_invalid_audio_index_reads_no_pins_media_or_recognizer(self):
        options = {"whisper_cli": "/not-to-read/whisper-cli", "cli_sha256": "0" * 64,
                   "model": "/not-to-read/model.bin", "model_sha256": "1" * 64, "language": "en"}
        with patch.object(asr, "_pin", side_effect=AssertionError), \
                patch.object(asr, "inspect_media", side_effect=AssertionError), \
                patch.object(asr, "_run_cli", side_effect=AssertionError):
            for value in (True, False, "1", 1.0, -1, 16, 2**100):
                with self.subTest(value=value), self.assertRaisesRegex(
                        asr.MediaError, "global input stream index"):
                    asr.transcribe("not-to-read.wav", audio_stream=value, **options)

    def test_invalid_relative_or_repository_executable(self):
        with self.assertRaises(asr.MediaError):
            asr._pin("whisper-cli", "a" * 64, executable=True)
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / ".git").mkdir()
            weights = root / "model.bin"
            weights.write_bytes(b"fixture")
            with patch.object(Path, "cwd", return_value=root), self.assertRaisesRegex(
                asr.MediaError, "outside the current project"
            ):
                asr._pin(weights, sha256(b"fixture").hexdigest())


_FAKE_CLI = r"""
import json, os, sys, time, wave
from pathlib import Path
args = sys.argv[1:]
assert args[:1] == ["-m"]
assert args[2:] == ["-f", "sample/audio.wav", "-l", "en", "-t", "2",
                    "-ng", "-np", "-oj", "-of", "result"]
assert sys.stdin.buffer.read() == b""
assert "DUMMY_PRIVATE_TOKEN" not in os.environ
with wave.open(args[3], "rb") as stream:
    assert stream.getnchannels() == 1 and stream.getframerate() == 16000
    assert stream.getsampwidth() == 2 and stream.getnframes() > 4000
    all_zero = not any(stream.readframes(stream.getnframes()))
print("raw recognizer output: do not forward", file=sys.stderr)
mode = Path(args[1]).read_text("ascii")
if mode in ("expect_zero", "expect_nonzero"):
    assert all_zero == (mode == "expect_zero")
    mode = "normal"
if mode == "wait":
    time.sleep(20)
if mode == "fail":
    sys.exit(3)
if mode == "malformed":
    Path("result.json").write_text("{", "ascii")
elif mode == "overflow":
    Path("result.json").write_bytes(b"0" * (1024 * 1024 + 1))
elif mode == "symlink":
    Path("result.json").symlink_to("sample/audio.wav")
else:
    result = {"systeminfo": "private debug", "params": {"model": args[1]},
              "result": {"language": "en"}, "transcription": [
                {"offsets":{"from": 10, "to": 250}, "text": "fixture words"}
              ] if mode == "normal" else []}
    Path("result.json").write_text(json.dumps(result), "utf-8")
"""


@unittest.skipUnless(os.name == "posix" and " " not in sys.executable
                     and shutil.which("ffprobe") and shutil.which("ffmpeg"),
                     "integration fixture needs POSIX shebang support and FFmpeg tools")
class FixtureProcessTests(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.base = Path(td.name)
        here = Path.cwd().resolve()
        root = next((d for d in (here, *here.parents) if (d / ".git").exists()), None)
        if root is not None and self.base.resolve().is_relative_to(root):
            self.skipTest("set TMPDIR to a trusted location outside the current Git project")
        self.cli = self.base / "whisper-cli"
        self.cli.write_text(f"#!{sys.executable} -I\n" + _FAKE_CLI, encoding="utf-8")
        self.cli.chmod(0o700)
        self.model = self.base / "pinned model.bin"
        self.source = self.base / "private A&B.wav"
        with wave.open(str(self.source), "wb") as stream:
            stream.setparams((1, 2, 16000, 0, "NONE", "raw"))
            stream.writeframes(b"\x01\x00" * 16000)

    def argv(self, mode="normal"):
        self.model.write_text(mode, encoding="ascii")
        return [str(self.source), "--whisper-cli", str(self.cli), "--cli-sha256",
                sha256(self.cli.read_bytes()).hexdigest(), "--model", str(self.model),
                "--model-sha256", sha256(self.model.read_bytes()).hexdigest(),
                "--start", "0.25", "--seconds", "0.5", "--language", "en"]

    def execute(self, argv):
        parser = argparse.ArgumentParser()
        perception.register(parser.add_subparsers(required=True))
        args = parser.parse_args(["perception", "transcribe", *argv])
        with patch.object(tempfile, "tempdir", str(self.base)):
            result = args.handler(args)
        self.assertEqual(list(self.base.glob("ae-asr-*")), [])
        self.assertNotIn(str(self.base), json.dumps(result))
        return result

    def test_subprocess_contract_and_default_no_transcript(self):
        env = {**os.environ, "DUMMY_PRIVATE_TOKEN": "not-a-secret", "TMPDIR": str(self.base)}
        for include in (False, True):
            run = subprocess.run([
                sys.executable, "-B", "-m", "agent_extensions.perception",
                "transcribe", *self.argv(), *(["--include-text"] if include else []),
            ], text=True, capture_output=True, timeout=15, env=env)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            self.assertEqual(run.stderr, "")
            self.assertNotIn(str(self.base), run.stdout)
            self.assertNotIn("private debug", run.stdout)
            self.assertEqual("fixture words" in run.stdout, include)
            report = json.loads(run.stdout)
            self.assertEqual(report["text_included"], include)
            self.assertEqual(report["first_sample_s"], 0.25)
            self.assertEqual(report["segments"][0]["start_s"], 0.26)
            self.assertEqual(report["segments"][0]["end_s"], 0.5)
            self.assertEqual(list(self.base.glob("ae-asr-*")), [])

    def test_zero_evidence_is_exact_mono_excerpt_and_does_not_change_hypotheses(self):
        count = 16000
        zeros = b"\0\0" * count
        def one(index):
            return zeros[:2 * index] + b"\x01\x00" + zeros[2 * index + 2:]
        for name, channels, raw, expected, nonzero_count in (
            ("digital zero", 1, zeros, True, 0),
            ("one sample", 1, one(7600), False, 1),
            ("low level", 1, b"\x01\x00" * count, False, 8000),
            ("opposite stereo", 2, b"\x00\x10\x00\xf0" * count, True, 0),
            ("outside excerpt", 1, one(15000), True, 0),
        ):
            with self.subTest(name=name):
                with wave.open(str(self.source), "wb") as stream:
                    stream.setparams((channels, 2, 16000, 0, "NONE", "raw"))
                    stream.writeframes(raw)
                folder = self.base / name
                perception.inspect_media(self.source, mode="listen", start=0.25, seconds=0.5,
                                         output=folder)
                with wave.open(str(folder / "audio.wav"), "rb") as stream:
                    self.assertEqual(stream.getparams()[:4], (1, 2, 16000, 8000))
                    pcm = stream.readframes(stream.getnframes())
                self.assertEqual(not any(pcm), expected)
                self.assertEqual(sum(pcm[i:i + 2] != b"\0\0" for i in range(0, len(pcm), 2)),
                                 nonzero_count)
                argv = self.argv("expect_zero" if expected else "expect_nonzero")
                report = self.execute(argv)
                self.assertIs(report["reference_all_samples_zero"], expected)
                self.assertEqual(report["status"], "segments")
                self.assertEqual(report["segments"], [{"start_s": 0.26, "end_s": 0.5}])
                self.assertFalse(report["text_included"])
                verbose = self.execute([*argv, "--include-text"])
                self.assertEqual(verbose["segments"], [{"start_s": 0.26, "end_s": 0.5,
                                                        "text": "fixture words"}])

    def test_late_audio_in_video_uses_actual_first_sample(self):
        video = self.base / "delayed-audio.mkv"
        subprocess.run([
            "ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i",
            "color=blue:size=160x90:rate=10:duration=1.2", "-itsoffset", "0.6",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=16000:duration=0.6",
            "-map", "0:v", "-map", "1:a", "-c:v", "ffv1", "-threads", "1",
            "-c:a", "pcm_s16le", str(video),
        ], check=True, timeout=10)
        argv = self.argv()
        argv[0] = str(video)
        argv[argv.index("--seconds") + 1] = "0.8"
        report = self.execute(argv)
        self.assertEqual(report["first_sample_s"], 0.6)
        self.assertEqual(report["segments"], [{"start_s": 0.61, "end_s": 0.85}])

    def _multitrack(self, *, gap=False):
        main = self.base / "first-track.wav"
        alternate = self.base / "alternate.wav"
        cue = b"\x00\xe0\x00\x20" * 6000
        for path, pcm in ((main, bytes(64000)), (alternate, cue)):
            with wave.open(str(path), "wb") as stream:
                stream.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
                stream.writeframes(pcm)
        video = self.base / ("gapped-tracks.mkv" if gap else "distinct-tracks.mkv")
        command = [
            perception._tool("ffmpeg"), "-nostdin", "-v", "error",
            "-f", "lavfi", "-i", "color=blue:size=64x36:rate=20:duration=2",
            "-i", str(main), "-itsoffset", "0.375", "-i", str(alternate),
        ]
        if gap:
            command += ["-filter_complex", r"[2:a]asetnsamples=n=1600:p=0,"
                        r"aselect=eq(n\,0)+eq(n\,3)[fragmented]"]
        command += [
            "-map", "0:v:0", "-map", "1:a:0", "-map", "[fragmented]" if gap else "2:a:0",
            "-metadata:s:a:1", "title=NOT_A_TRANSCRIPT_FIELD", "-output_ts_offset", "5",
            "-threads", "1", "-c:v", "ffv1", "-c:a", "pcm_s16le", str(video),
        ]
        subprocess.run(command, check=True, timeout=15)
        return video, cue

    def _multitrack_args(self, video, expectation, *, start="0.35", seconds="1.15"):
        args = self.argv(expectation)
        args[0] = str(video)
        args[args.index("--start") + 1] = start
        args[args.index("--seconds") + 1] = seconds
        return args

    def test_explicit_track_reuses_exact_listen_pcm_and_original_media_clock(self):
        video, cue = self._multitrack()
        original = subprocess.check_output([
            perception._tool("ffmpeg"), "-nostdin", "-v", "error",
            "-ss", "0.35", "-t", "1.15", "-i", str(video), "-map", "0:2",
            "-f", "s16le", "pipe:1",
        ], timeout=15)
        self.assertEqual(original, cue)
        forwarded = []
        boundary = asr._run_cli

        def observe_pcm(tool, model, language, work):
            with wave.open(str(work / "sample/audio.wav"), "rb") as stream:
                forwarded.append(stream.readframes(stream.getnframes()))
            return boundary(tool, model, language, work)

        with patch.object(asr, "_run_cli", side_effect=observe_pcm), \
                patch.object(perception, "_run", wraps=perception._run) as decoder:
            picked = self.execute([*self._multitrack_args(video, "expect_nonzero"), "--audio-stream", "2"])
        self.assertEqual([call.args[0] for call in decoder.call_args_list], ["ffprobe", "ffmpeg"])
        self.assertEqual(forwarded, [cue])
        self.assertEqual(picked["audio_stream_index"], 2)
        self.assertEqual(picked["first_sample_s"], 0.375)
        self.assertEqual(picked["reference_samples"], 12000)
        self.assertFalse(picked["reference_all_samples_zero"])
        self.assertEqual(picked["segments"], [{"start_s": 0.385, "end_s": 0.625}])
        self.assertNotIn("NOT_A_TRANSCRIPT_FIELD", json.dumps(picked))
        self.assertFalse(picked["text_included"])

        normal = self.execute(self._multitrack_args(video, "expect_zero"))
        selected_default = self.execute([*self._multitrack_args(video, "expect_zero"), "--audio-stream", "1"])
        self.assertEqual(selected_default.pop("audio_stream_index"), 1)
        self.assertEqual(normal, selected_default)
        self.assertEqual(normal["reference_samples"], 18400)
        self.assertTrue(normal["reference_all_samples_zero"])
        self.assertNotIn("audio_stream_index", normal)

    def test_missing_wrong_empty_or_fragmented_track_never_invokes_recognizer(self):
        video, _ = self._multitrack()
        fragmented, _ = self._multitrack(gap=True)
        cases = (
            (video, "0", "0.35", "1.15", "not an audio stream"),
            (video, "3", "0.35", "1.15", "not present"),
            (video, "2", "0.05", "0.25", "no audio samples"),
            (fragmented, "2", "0.35", "1.15", "discontinuous audio"),
        )
        for source, index, start, seconds, reason in cases:
            with self.subTest(reason=reason), patch.object(asr, "_run_cli", side_effect=AssertionError):
                args = self._multitrack_args(source, "expect_nonzero", start=start, seconds=seconds)
                result = self.execute([*args, "--audio-stream", index])
                self.assertEqual(result["exit_code"], 2)
                self.assertIn(reason, result["error"])

    def test_decoded_source_index_disagreement_never_invokes_recognizer(self):
        video, _ = self._multitrack()

        def mislabeled(*args, **kwargs):
            result = perception.inspect_media(*args, **kwargs)
            result["media"]["audio"]["index"] = 1
            return result

        with patch.object(asr, "inspect_media", side_effect=mislabeled), \
                patch.object(asr, "_run_cli", side_effect=AssertionError):
            args = self._multitrack_args(video, "expect_nonzero")
            result = self.execute([*args, "--audio-stream", "2"])
        self.assertEqual(result, {"error": "decoded audio stream did not match the requested index",
                                  "exit_code": 2})

    def test_changed_weights_are_rejected_before_running(self):
        def replace_weights(*args, **kwargs):
            report = perception.inspect_media(*args, **kwargs)
            self.model.write_bytes(b"changed fixture")
            return report

        with patch.object(asr, "inspect_media", side_effect=replace_weights):
            result = self.execute(self.argv())
        self.assertEqual(result["exit_code"], 2)
        self.assertIn("files changed", result["error"])

    def test_symlink_and_multiple_links_rejected(self):
        argv = self.argv()
        linked = self.base / "link.bin"
        argv[argv.index("--model") + 1] = str(linked)
        linked.symlink_to(self.model)
        with patch.object(asr.subprocess, "Popen", side_effect=AssertionError):
            self.assertEqual(self.execute(argv)["exit_code"], 2)
            linked.unlink()
            linked.hardlink_to(self.model)
            self.assertEqual(self.execute(argv)["exit_code"], 2)

    def test_rejects_pin_mismatch_before_running_or_decoding(self):
        with patch.object(asr.subprocess, "Popen", side_effect=AssertionError):
            for option in ("--cli-sha256", "--model-sha256"):
                argv = self.argv()
                argv[argv.index(option) + 1] = "0" * 64
                result = self.execute(argv)
                self.assertEqual(result, {"exit_code": 2, "error": "local ASR SHA-256 mismatch"})

    def test_failure_paths_clean_private_directory(self):
        for case in ("malformed", "fail", "overflow", "symlink"):
            with self.subTest(case=case):
                result = self.execute(self.argv(case))
                self.assertEqual(result["exit_code"], 2)
                self.assertNotIn("raw recognizer", result["error"])
        self.assertEqual(self.execute(self.argv("empty"))["status"], "no_segments")

    def test_timeout_terminates_and_cleans(self):
        with patch.object(asr, "_TIMEOUT", 0.1):
            result = self.execute(self.argv("wait"))
        self.assertEqual(result["exit_code"], 2)
        self.assertIn("timed out", result["error"])

    def test_interruption_terminates_child_and_cleans(self):
        original = subprocess.Popen.wait
        interrupted = []

        def wait(child, *args, **kwargs):
            if child.args[0] == str(self.cli) and not interrupted:
                interrupted.append(child)
                raise KeyboardInterrupt
            return original(child, *args, **kwargs)

        with patch.object(subprocess.Popen, "wait", wait):
            result = self.execute(self.argv("wait"))
        self.assertEqual(result["exit_code"], 2)
        self.assertIn("cancelled", result["error"])
        self.assertIsNotNone(interrupted[0].returncode)


if __name__ == "__main__":
    unittest.main()
