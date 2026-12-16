"""No user media, network access, third-party Python modules or paid APIs."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
import wave
import zlib

from agent_extensions import perception as p
from agent_extensions import _perception_output as out


class GuardTests(unittest.TestCase):
    def test_bad_inputs_rejected_before_spawn(self):
        with patch.object(p.subprocess, "Popen", side_effect=AssertionError):
            for name in ("https://example.invalid/a.mp4", "//server/file.wav",
                         r"\\server\file.wav", "pipe:0", "playlist.m3u8", "a.txt"):
                with self.subTest(name=name), self.assertRaises(p.MediaError):
                    p.inspect_media(name)
            for kw in ({"seconds": float("nan")}, {"seconds": 61}, {"start": -1},
                       {"start": float("inf")}, {"frames": 0}, {"frames": 13},
                       {"hz": 9}, {"hz": 2.5}, {"mode": "inspect", "output": "unsafe"},
                       {"mode": "compare"}, {"other": "file.png"}, {"mode": "describe"},
                       {"mode": "listen", "sampling_gaps": True}, {"sampling_gaps": "yes"},
                       {"audio_stream": 0}, {"audio_streams": True},
                       {"mode": "listen", "timeline": True}, {"timeline": "yes"},
                       {"timeline": True, "review_pack": True},
                       {"mode": "listen", "review_pack": True, "output": "not-created"},
                       {"review_pack": "yes"}, {"detail": True}, {"detail": "yes"},
                       {"detail": True, "frames": 4, "output": "not-created"},
                       {"mode": "listen", "detail": True, "frames": 3, "output": "not-created"},
                       {"focus": "0,0,100,100"},
                       {"timeline": True, "focus": "0,0,100,100;invalid"},
                       {"timeline": True, "focus": [0, 0, 49, 800]},
                       {"timeline": True, "focus": [False, 0, 100, 800]},
                       {"timeline": True, "focus": [0, 0, 100, 1001]},
                       {"mode": "listen", "audio_stream": True},
                       {"mode": "listen", "audio_stream": -1},
                       {"mode": "listen", "audio_stream": 16}):
                with self.subTest(kw=kw), self.assertRaises(p.MediaError):
                    p.inspect_media("unknown.mp4", **kw)

    def test_review_pack_requires_descriptor_support_before_decoding(self):
        with tempfile.TemporaryDirectory() as root:
            target = Path(root) / "not-created"
            with patch.object(p, "pinned_outputs_supported", return_value=False), patch.object(
                p.subprocess, "Popen", side_effect=AssertionError
            ), self.assertRaisesRegex(p.MediaError, "checked directory descriptors"):
                p.inspect_media("unknown.mp4", review_pack=True, output=target)
            self.assertFalse(target.exists())

    @unittest.skipUnless(out.pinned_outputs_supported(), "checked directory descriptors required")
    def test_checked_output_rejects_identity_change_without_redirecting_evidence(self):
        for last_write in ("frame-001.png", "focus-before.png", "review.json"):
            with self.subTest(last_write=last_write), tempfile.TemporaryDirectory() as root:
                target = Path(root).resolve() / "evidence"
                retained = target.with_name("retained")
                with self.assertRaisesRegex(OSError, "output identity changed"):
                    with out.output_directory(target, target, require_pinned=True) as writer:
                        original = writer._target
                        def replace_after_check():
                            original()
                            target.rename(retained)
                            target.mkdir(mode=0o700)
                            target.joinpath("unrelated").write_bytes(b"unchanged")
                        with patch.object(writer, "_target") as checked:
                            def once():
                                checked.side_effect = original
                                replace_after_check()
                            checked.side_effect = once
                            writer.write(last_write, b"synthetic")
                self.assertEqual([f.name for f in target.iterdir()], ["unrelated"])
                self.assertEqual(target.joinpath("unrelated").read_bytes(), b"unchanged")
                if last_write == "review.json":
                    self.assertFalse(retained.joinpath(last_write).exists())
                else:
                    self.assertEqual(retained.joinpath(last_write).read_bytes(), b"synthetic")

    @unittest.skipUnless(out.pinned_outputs_supported(), "checked directory descriptors required")
    def test_checked_output_refuses_a_different_prevalidated_parent(self):
        with tempfile.TemporaryDirectory() as root:
            parent = Path(root).resolve() / "parent"
            parent.mkdir()
            expected = parent.lstat()
            parent.rename(parent.with_name("original-parent"))
            parent.mkdir()
            target = parent / "not-created"
            with self.assertRaisesRegex(OSError, "output identity changed"):
                with out.output_directory(target, target, require_pinned=True, expected_parent=expected):
                    self.fail("replacement parent accepted")
            self.assertFalse(target.exists())

    def test_invalid_aligned_options_do_not_open_media(self):
        inputs = {"mode": "compare", "other": "second.mkv"}
        with patch.object(p, "_probe", side_effect=AssertionError):
            for overrides in ({"aligned": True}, {"offset": 0}, {"aligned": "yes"},
                              {"aligned": True, "offset": -1}, {"aligned": True, "offset": float("nan")},
                              {"aligned": True, "offset": 0, "seconds": 21},
                              {"aligned": True, "offset": 0, "regions": 32},
                              {"focus": "0,0,100,100"},
                              {"aligned": True, "offset": 0, "focus": "0,0,49,100"},
                              {"aligned": True, "offset": 0, "focus": "0,0,1001,100"},
                              {"aligned": True, "offset": 0, "mask_output": "uncreated"}):
                with self.subTest(overrides=overrides), self.assertRaises(p.MediaError):
                    p.inspect_media("input.mkv", **inputs, **overrides)

    def test_aligned_ambiguous_pairs_do_not_create_a_visual_bracket(self):
        black = bytes(p._GRID_BYTES)
        white = bytes([255]) * p._GRID_BYTES
        sources = [argparse.Namespace(info={"video": {"width": 160, "height": 90}})] * 2
        with patch.object(p, "_visual_probes", side_effect=[
            ([0, 0.25, 0.5, 0.75], [black, black, white, white]),
            ([1, 1.35, 1.5], [black, black, black]),
        ]):
            report = p._aligned_visual(sources, (0, 1), 1, 0)
        self.assertEqual(report["status"], "partial")
        self.assertEqual(report["difference_brackets"], [])
        self.assertEqual([x["reason"] for x in report["unpaired_buckets"]],
                         ["timestamp-skew", "missing-probe"])
        self.assertFalse(report["pairs"][1]["sampled_rgb_equal"])

    def test_aligned_audio_does_not_pair_gaps_skew_or_partial_blocks(self):
        sources = [argparse.Namespace(info={"audio": {"index": 1}})] * 2

        def block(start, count=p._BLOCK):
            return {"start_s": start, "samples": count, "rms_dbfs": -20, "digital_zero": False}

        with patch.object(p, "_signal", side_effect=[
            {"windows": [block(0), block(0.5), block(1)], "timing_jumps": 0},
            {"windows": [block(1), block(1.502), block(2, 100)], "timing_jumps": 1},
        ]):
            report = p._aligned_audio(sources, (0, 1), 1.5, 0)
        self.assertEqual(report["status"], "partial")
        self.assertEqual([pair["starts_s"] for pair in report["pairs"]], [[0, 1]])
        self.assertEqual(report["reference"]["unpaired_block_starts_s"], [0.5, 1])
        self.assertEqual(report["other"]["unpaired_block_starts_s"], [1.502, 2])

    def test_onset_reinspection_rejects_bad_scope_before_decoding(self):
        for options in ({"mode": "watch", "onset_threshold_dbfs": -30},
                        {"mode": "listen", "onset_threshold_dbfs": -30, "seconds": 8.01},
                        {"mode": "listen", "onset_threshold_dbfs": -30, "output": "not-created"},
                        {"mode": "listen", "onset_threshold_dbfs": float("nan")},
                        {"mode": "listen", "onset_threshold_dbfs": True}):
            with self.subTest(options=options), patch.object(p, "_probe", side_effect=AssertionError):
                with self.assertRaises(p.MediaError):
                    p.inspect_media("unknown.wav", **options)

    def test_onsets_do_not_bridge_runs_or_treat_partial_bins_as_measurements(self):
        length = 160
        raw = [0] * (length * 4) + [8192] * (length * 3) + [0] * length + [8192] * (length + 20)
        report = p._onsets(raw, [(0, length * 4), (1600, length * 5 + 20)], 1, -30)
        self.assertEqual(report["candidates"], [])
        self.assertEqual(report["suppressed_without_quiet_baseline"], 2)
        self.assertEqual(report["runs"], [
            {"start_s": 1, "full_bins_end_s_exclusive": 1.04, "discarded_tail_samples": 0,
             "initial_bin_at_or_above_threshold": False},
            {"start_s": 1.1, "full_bins_end_s_exclusive": 1.15, "discarded_tail_samples": 20,
             "initial_bin_at_or_above_threshold": True},
        ])

    def test_onset_candidate_budget_reports_omissions(self):
        width = 160
        samples = ([0] * (2 * width) + [8192] * width) * 100
        report = p._onsets(samples, [(0, len(samples))], 0, -30)
        self.assertEqual(report["candidate_count"], 100)
        self.assertEqual(report["omitted_candidates"], 36)
        self.assertEqual(len(report["candidates"]), 64)

    def test_typed_error_is_static_and_regular_value_error_is_not_exposed(self):
        parser = argparse.ArgumentParser()
        p.register(parser.add_subparsers(required=True))
        sensitive_name = "sensitive-do-not-echo.m3u8"
        args = parser.parse_args(["perception", "inspect", sensitive_name])
        expected = {"error": "unsupported media suffix; see Perception documentation",
                    "exit_code": 2}
        self.assertEqual(args.handler(args), expected)
        proc = subprocess.run([
            sys.executable, "-m", "agent_extensions.perception", "inspect", sensitive_name,
        ], text=True, capture_output=True, timeout=10)
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(json.loads(proc.stdout), expected)
        self.assertNotIn(sensitive_name, proc.stderr)
        with patch.object(p, "inspect_media", side_effect=ValueError("not a safe error")):
            with self.assertRaises(ValueError):
                args.handler(args)

    def test_audio_inventory_qualifies_only_technical_metadata_limits(self):
        streams = [
            {"index": 0, "codec_type": "audio", "codec_name": "pcm_s16le",
             "channels": 1, "sample_rate": "16000"},
            {"index": 1, "codec_type": "audio", "codec_name": "pcm_s16le",
             "channels": 17, "sample_rate": "48000", "tags": {"title": "not-to-export"}},
            {"index": 2, "codec_type": "audio", "codec_name": "unknown"},
        ]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "probe-only.wav"
            path.write_bytes(b"synthetic metadata test fixture")
            deadline = time.monotonic() + 10

            def current_probe():
                return json.dumps({"format": {"format_name": "wav"}, "streams": streams}).encode(), b""

            with patch.object(p, "_run", side_effect=lambda *_args, **_kw: current_probe()) as tool:
                normal = p._probe(path, deadline).info
                listed = p._probe(path, deadline, audio_streams=True).info
                self.assertNotIn("audio_streams", normal)
                self.assertEqual([s["within_signal_limits"] for s in listed["audio_streams"]],
                                 [True, False, False])
                self.assertIsNone(listed["audio_streams"][2]["sample_rate_hz"])
                self.assertNotIn("not-to-export", json.dumps(listed))
                with self.assertRaisesRegex(p.MediaError, "invalid or excessive audio format"):
                    p._probe(path, deadline, audio_stream=1)
                streams[0]["sample_rate"] = "0"
                with self.assertRaisesRegex(p.MediaError, "invalid or excessive audio format"):
                    p._probe(path, deadline)
                unsupported = p._probe(path, deadline, audio_streams=True).info
                self.assertNotIn("audio", unsupported)
                self.assertFalse(any(row["within_signal_limits"] for row in unsupported["audio_streams"]))
                streams[1]["channels"] = 2
                mixed = p._probe(path, deadline, audio_streams=True).info
                self.assertNotIn("audio", mixed)
                self.assertEqual([row["within_signal_limits"] for row in mixed["audio_streams"]],
                                 [False, True, False])
                alternative = p._probe(path, deadline, audio_stream=1).info["audio"]
                self.assertEqual((alternative["index"], alternative["sample_rate_hz"],
                                  alternative["channels"]), (1, 48000, 2))
                streams[1]["index"] = 0  # Ambiguous probe output cannot be put into an argv map.
                with self.assertRaisesRegex(p.MediaError, "ambiguous stream indices"):
                    p._probe(path, deadline, audio_stream=0)
                self.assertTrue(all(call.args[0] == "ffprobe" for call in tool.call_args_list))

    def test_audio_length_mismatch_is_not_silently_ignored(self):
        marker = b"frame:0 pts:0 pts_time:0\nlavfi.astats.Overall.Number_of_samples=1600.000000\n"
        with self.assertRaisesRegex(p.MediaError, "disagree"):
            p._audio_runs(marker, 1, 1599)

    def test_file_limit_and_direct_symlink(self):
        with tempfile.TemporaryDirectory() as td:
            file = Path(td) / "clip.mp4"
            file.write_bytes(b"data")
            with patch.object(p, "_MAX_BYTES", 3), self.assertRaisesRegex(p.MediaError, "regular"):
                p.inspect_media(file)
            link = Path(td) / "link.mp4"
            try:
                link.symlink_to(file)
            except OSError:
                self.skipTest("symlinks not supported by this user account")
            with self.assertRaisesRegex(p.MediaError, "symlinks"):
                p.inspect_media(link)

    def test_missing_dependencies_clear_and_no_cwd_lookup(self):
        with patch.dict(os.environ, PATH=os.pathsep.join([".", str(Path.cwd())])):
            with self.assertRaisesRegex(p.MediaError, "ffmpeg not found"):
                p._tool("ffmpeg")

    def test_duplicate_out_of_range_or_ambiguous_timing_is_not_repaired(self):
        line = b"frame:0 pts:0 pts_time:0\nae_sample=1\n"
        for malformed in (line + line.replace(b"frame:0", b"frame:1"),
                          line.replace(b"pts:0", b"pts:1"), line + b"diagnostic\n",
                          line.replace(b"ae_sample=1", b"source metadata")):
            with self.subTest(data=malformed), self.assertRaises(p.MediaError):
                p._times(malformed, 0, 1, 1)

    def test_sampling_gaps_resolve_equal_microsecond_intervals_to_first(self):
        gaps = p._sampling_gaps([0.1, 0.2, 0.3], [0.1, 0.3], 0.05, 0.3)
        self.assertEqual(gaps["probes"]["largest_between"],
                         {"after_s": 0.1, "before_s": 0.2, "duration_s": 0.1})
        self.assertEqual(gaps["selected_frames"]["largest_between"]["duration_s"], 0.2)
        self.assertEqual(gaps["probes"]["before_first_seconds"], 0.05)
        self.assertEqual(gaps["probes"]["after_last_seconds"], 0.05)

    def test_runtime_bounds_and_credential_isolation(self):
        original = subprocess.Popen
        for script, reason in (
            ("import sys; sys.stdout.buffer.write(b'x'*100000)", "safety limit"),
            ("import sys; sys.stderr.buffer.write(b'x'*200000)", "safety limit"),
            ("import time; time.sleep(5)", "timed out"),
            ("import sys; sys.exit('private details')", "failed"),
        ):
            def synthetic(command, **kwargs):
                self.assertNotIn("FFREPORT", kwargs["env"])
                self.assertNotIn("PRIVATE_TOKEN", kwargs["env"])
                self.assertFalse(kwargs["shell"])
                self.assertEqual(kwargs["stdin"], subprocess.DEVNULL)
                return original([sys.executable, "-I", "-c", script], **kwargs)

            with self.subTest(reason=reason), patch.object(p, "_tool", return_value="test"), \
                    patch.dict(os.environ, FFREPORT="x", PRIVATE_TOKEN="hidden"), \
                    patch.object(p.subprocess, "Popen", side_effect=synthetic), \
                    self.assertRaisesRegex(p.MediaError, reason) as error:
                deadline = time.monotonic() + (0.1 if reason == "timed out" else 3)
                p._run("ffmpeg", [], 10, deadline)
            self.assertNotIn("private details", str(error.exception))

    def test_early_changes_do_not_hide_the_end(self):
        chosen, _ = p._select(list(range(32)), [0, 1, 0.9, 0.8, 0.7] + [0] * 27, 5)
        self.assertEqual(chosen[0], (0, "first"))
        self.assertEqual(chosen[-1], (31, "coverage"))
        self.assertIn((1, "change"), chosen)

    def test_selection_fills_gaps_and_retains_colour_change(self):
        times = [i / 4 for i in range(10)]
        chosen, candidates = p._select(times, [0] * 5 + [0.6] + [0] * 4, 3)
        self.assertEqual(chosen, [(0, "first"), (5, "change"), (9, "coverage")])
        self.assertEqual(candidates, [5])
        self.assertEqual(p._select(times, [0] + [0.15] * 9, 3)[1], [])


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "requires FFmpeg tools")
class RealMediaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        td = tempfile.TemporaryDirectory()
        cls.addClassCleanup(td.cleanup)
        cls.base = Path(td.name)
        cls.video = cls.base / "red blue;$(ignored).mkv"
        subprocess.run([
            p._tool("ffmpeg"), "-nostdin", "-v", "error",
            "-f", "lavfi", "-i", "color=red:s=160x90:r=10:d=1",
            "-f", "lavfi", "-i", "color=blue:s=160x90:r=10:d=2",
            "-itsoffset", "0.6", "-f", "lavfi", "-i", "sine=frequency=440:duration=2.4:sample_rate=48000",
            "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0[v]",
            "-map", "[v]", "-map", "2:a", "-metadata", "title=PRIVATE_METADATA",
            "-c:v", "ffv1", "-threads", "1", "-c:a", "pcm_s16le", str(cls.video),
        ], check=True, timeout=15)
        cls.wav = cls.base / "sample.wav"
        with wave.open(str(cls.wav), "wb") as wav:
            wav.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
            wav.writeframes(b"\0" * 16000 + struct.pack("<h", 16384) * 8091)
        silent = cls.base / "track-stereo.wav"
        with wave.open(str(silent), "wb") as wav:
            wav.setparams((2, 2, 16000, 0, "NONE", "not compressed"))
            wav.writeframes(bytes(4 * 32000))
        cue = cls.base / "track-cue.wav"
        cls.cue_pcm = struct.pack("<2h", -8192, 8192) * 6000
        with wave.open(str(cue), "wb") as wav:
            wav.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
            wav.writeframes(cls.cue_pcm)
        cls.multi = cls.base / "multi-audio.mkv"
        subprocess.run([
            p._tool("ffmpeg"), "-nostdin", "-v", "error",
            "-f", "lavfi", "-i", "color=blue:size=64x36:rate=20:duration=2",
            "-i", str(silent), "-itsoffset", "0.375", "-i", str(cue),
            "-map", "0:v:0", "-map", "1:a:0", "-map", "2:a:0",
            "-metadata:s:a:1", "title=PRIVATE_SECOND_AUDIO_TITLE",
            "-output_ts_offset", "5", "-c:v", "ffv1", "-threads", "1",
            "-c:a", "pcm_s16le", str(cls.multi),
        ], check=True, timeout=15)

    def test_registered_cli_and_metadata_boundary(self):
        parser = argparse.ArgumentParser()
        p.register(parser.add_subparsers(required=True))
        args = parser.parse_args(["perception", "inspect", str(self.video)])
        result = args.handler(args)
        self.assertNotIn("PRIVATE_METADATA", json.dumps(result))
        self.assertNotIn(str(self.base), json.dumps(result))
        self.assertEqual(result["media"]["video"]["width"], 160)
        self.assertEqual(result["media"]["audio"]["sample_rate_hz"], 48000)
        self.assertNotIn("signal", result)
        self.assertNotIn("visual", result)

    def test_standalone_cli_timestamps_match_exported_images(self):
        target = self.base / "preview"
        proc = subprocess.run([
            sys.executable, "-m", "agent_extensions.perception", "watch", str(self.video),
            "--seconds", "2.36", "--start", "0.33", "--frames", "2", "--output", str(target),
        ], capture_output=True, text=True, timeout=30, check=True)
        result = json.loads(proc.stdout)
        self.assertFalse(result["native_model_analysis"])
        self.assertFalse(result["transcription"])
        frames = result["visual"]["frames"]
        self.assertEqual([f["time_s"] for f in frames], [0.4, 1.1])
        self.assertEqual(frames[1]["reason"], "change")
        self.assertEqual(result["visual"]["strongest_changes"][0]["after_s"], 0.9)
        self.assertEqual(result["signal"]["windows"][0]["start_s"], 0.6)
        self.assertEqual(len(result["signal"]["windows"]), 5)
        for frame, channel in zip(frames, (0, 2)):
            data = (target / frame["file"]).read_bytes()
            self.assertEqual(frame["sha256"], hashlib.sha256(data).hexdigest())
            self.assertEqual(struct.unpack(">II", data[16:24]), (160, 90))
            self.assertNotIn(b"PRIVATE_METADATA", data)
            # Decode the first row directly rather than trusting our own JSON.
            pixel = zlib.decompress(data[41:-16])[1:5]
            self.assertGreater(pixel[channel], 245)
            self.assertEqual(pixel[3], 255)

    def test_detail_cli_redecodes_source_at_higher_resolution(self):
        source = self.base / "detail-native.mkv"
        subprocess.run([
            p._tool("ffmpeg"), "-nostdin", "-v", "error", "-f", "lavfi", "-i",
            "testsrc2=size=1600x900:rate=4:duration=1",
            "-c:v", "ffv1", "-threads", "1", str(source),
        ], check=True, timeout=15)
        outputs = []
        for mode in ("standard", "detail"):
            target = self.base / ("detail-preview-" + mode)
            args = [sys.executable, "-m", "agent_extensions", "perception", "watch",
                    str(source), "--seconds", "0.8", "--frames", "2", "--output", str(target)]
            if mode == "detail":
                args.append("--detail")
            result = json.loads(subprocess.run(
                args, check=True, capture_output=True, text=True, timeout=30,
            ).stdout)
            frames = result["visual"]["frames"]
            for frame in frames:
                png = (target / frame["file"]).read_bytes()
                self.assertEqual(struct.unpack(">II", png[16:24]),
                                 (frame["width"], frame["height"]))
                self.assertEqual(hashlib.sha256(png).hexdigest(), frame["sha256"])
            outputs.append(frames)
        standard, detail = outputs
        self.assertEqual([f["time_s"] for f in standard], [f["time_s"] for f in detail])
        self.assertEqual({(f["width"], f["height"]) for f in standard}, {(960, 540)})
        self.assertEqual({(f["width"], f["height"]) for f in detail}, {(1600, 900)})

    def test_aligned_video_cli_brackets_local_shift_and_measures_audio(self):
        def render(name, flip, tone, gain, audio=True):
            path = self.base / name
            cmd = [p._tool("ffmpeg"), "-nostdin", "-v", "error",
                   "-f", "lavfi", "-i", "color=0x202A44:s=160x90:r=20:d=4"]
            if audio:
                cue = f"aevalsrc={gain}*gte(t,{tone})*lt(t,{tone + 0.5})*sin(2*PI*500*t):d=4:s=16000"
                cmd += ["-f", "lavfi", "-i", cue.replace(",", r"\,")]
            cmd += ["-vf", f"drawbox=x=96:y=45:w=24:h=20:c=yellow:t=fill:enable='gte(t,{flip})'",
                    "-c:v", "ffv1", "-threads", "1", "-c:a", "pcm_s16le", str(path)]
            subprocess.run(cmd, check=True, timeout=15)
            return path

        reference = render("aligned-reference.mkv", 1.0, 1.5, 0.2)
        other = render("aligned-other.mkv", 1.75, 2.0, 0.4)
        quiet = render("aligned-no-audio.mkv", 1.0, 0, 0, audio=False)

        def compare(against, offset, *extra):
            run = subprocess.run([
                sys.executable, "-m", "agent_extensions", "perception", "compare",
                str(reference), str(against), "--seconds", "3", "--aligned", "--offset", str(offset),
                *extra,
            ], check=True, text=True, capture_output=True, timeout=30)
            result = json.loads(run.stdout)
            self.assertFalse(result["native_model_analysis"])
            self.assertFalse(result["transcription"])
            return result["comparison"]

        changed = compare(other, 0.5)
        self.assertEqual(changed["starts_s"], [0, 0.5])
        self.assertEqual(changed["visual"]["status"], "paired")
        differences = [pair for pair in changed["visual"]["pairs"] if not pair["sampled_rgb_equal"]]
        self.assertEqual([pair["times_s"] for pair in differences], [[1, 1.5]])
        self.assertIn("approximate_region_grid_xyxy", differences[0])
        self.assertEqual(changed["visual"]["difference_brackets"], [
            {"last_matching_times_s": [0.75, 1.25], "first_differing_times_s": [1, 1.5]},
        ])
        self.assertEqual(changed["audio"]["status"], "paired")
        self.assertEqual(changed["audio"]["contiguous_run_tolerance_ms"], 2)
        louder = [row for row in changed["audio"]["pairs"] if row["digital_zero"] == [False, False]]
        self.assertEqual(len(louder), 1)
        self.assertEqual(louder[0]["starts_s"], [1.5, 2])
        self.assertAlmostEqual(louder[0]["other_minus_reference_db"], 6.02, places=2)
        focused = compare(other, 0.5, "--region", "575,475,775,750")
        self.assertEqual(focused["audio"], changed["audio"])
        self.assertEqual(focused["visual"]["difference_brackets"], changed["visual"]["difference_brackets"])
        self.assertNotIn("score_scope", changed["visual"])

        control = compare(reference, 0)
        self.assertTrue(all(pair["sampled_rgb_equal"] for pair in control["visual"]["pairs"]))
        self.assertEqual(control["visual"]["difference_brackets"], [])
        self.assertTrue(all(pair["digital_zero"] == [True, True] or pair["other_minus_reference_db"] == 0
                            for pair in control["audio"]["pairs"]))

        absent = compare(quiet, 0)
        self.assertEqual(absent["audio"]["status"], "unpaired")
        self.assertEqual(absent["audio"]["pairs"], [])
        self.assertIsNone(absent["audio"]["other"]["stream_index"])

        no_overlap = compare(reference, 4)
        self.assertEqual(no_overlap["visual"]["status"], "unpaired")
        self.assertEqual(no_overlap["visual"]["pairs"], [])
        self.assertEqual(no_overlap["audio"]["status"], "unpaired")
        self.assertEqual(len(no_overlap["visual"]["unpaired_buckets"]), 12)

    def test_aligned_region_finds_small_control_without_unrelated_motion(self):
        def render(name, flip, distract):
            path = self.base / name
            filters = f"drawbox=x=830:y=350:w=1:h=1:c=yellow:t=fill:enable='gte(t,{flip})'"
            if distract:
                filters += ",drawbox=x=15:y=20:w=100:h=100:c=lime:t=fill:enable='gte(t,0.75)'"
            subprocess.run([
                p._tool("ffmpeg"), "-nostdin", "-v", "error", "-f", "lavfi", "-i",
                "color=blue:s=1280x720:r=20:d=2,format=yuv444p",
                "-vf", filters, "-c:v", "ffv1", "-threads", "1", str(path),
            ], check=True, timeout=15)
            return path

        original = render("control-original.mkv", 1.0, False)
        revised = render("control-revised.mkv", 1.5, True)

        def compare(against, *options):
            run = subprocess.run([
                sys.executable, "-m", "agent_extensions", "perception", "compare",
                str(original), str(against), "--seconds", "2", "--aligned", "--offset", "0",
                *options,
            ], check=True, text=True, capture_output=True, timeout=30)
            return json.loads(run.stdout)["comparison"]["visual"]

        self.assertEqual(compare(revised)["difference_brackets"][0]["first_differing_times_s"], [0.75, 0.75])
        selected = compare(revised, "--region", "600,450,700,550")
        self.assertEqual(selected["probe_focus_per_mille"], [600, 450, 700, 550])
        self.assertEqual(selected["score_scope"], "requested-focus-only")
        self.assertEqual(selected["difference_brackets"], [
            {"last_matching_times_s": [0.75, 0.75], "first_differing_times_s": [1, 1]},
        ])
        differences = [pair["times_s"] for pair in selected["pairs"] if not pair["sampled_rgb_equal"]]
        self.assertEqual(differences, [[1, 1], [1.25, 1.25]])
        unrelated = compare(revised, "--region", "0,0,100,150")
        self.assertEqual(unrelated["difference_brackets"][0]["first_differing_times_s"], [0.75, 0.75])
        self.assertFalse(compare(original, "--region", "600,450,700,550")["difference_brackets"])

    def test_reported_onset_bin_agrees_with_a_fractional_threshold(self):
        clip = self.base / "fractional-threshold.wav"
        with wave.open(str(clip), "wb") as source:
            source.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
            for amplitude in (0, 0, 1038, 1038, 0, 0):
                source.writeframes(struct.pack("<h", amplitude) * 160)
        proc = subprocess.run([
            sys.executable, "-m", "agent_extensions", "perception", "listen", str(clip),
            "--seconds", "0.06", "--onset-threshold-dbfs=-29.986",
        ], check=True, capture_output=True, text=True, timeout=20)
        found = json.loads(proc.stdout)["signal"]["onsets"]
        self.assertEqual(found["candidate_count"], 1)
        self.assertGreaterEqual(found["candidates"][0]["first_at_or_above_bin_rms_dbfs"],
                                found["threshold_dbfs"])

    def test_onset_reinspection_localizes_cue_and_refuses_to_identify_it(self):
        def render(name, amplitude):
            path = self.base / f"cue-{name}.mkv"
            source = f"aevalsrc={amplitude}*sin(2*PI*500*t):d=3:s=16000".replace(",", r"\,")
            subprocess.run([
                p._tool("ffmpeg"), "-nostdin", "-v", "error",
                "-f", "lavfi", "-i", "color=0x202A44:s=160x90:r=40:d=3",
                "-f", "lavfi", "-i", source,
                "-vf", "drawbox=x=90:y=40:w=30:h=18:c=yellow:t=fill:enable='gte(t,2.25)'",
                "-c:v", "ffv1", "-threads", "1", "-c:a", "pcm_s16le", str(path),
            ], check=True, timeout=15)
            return path

        def run(mode, source, *args):
            result = subprocess.run([
                sys.executable, "-m", "agent_extensions", "perception", mode, str(source), *args,
            ], check=True, capture_output=True, text=True, timeout=20)
            return json.loads(result.stdout)

        def recheck(source, start="1.9"):
            report = run("listen", source, "--start", start, "--seconds", "0.6",
                         "--onset-threshold-dbfs=-30")
            self.assertFalse(report["native_model_analysis"])
            self.assertFalse(report["transcription"])
            return report["signal"]["onsets"]

        tone = "0.5*gte(t,2.08)*lt(t,2.11)"
        positive = render("single", tone)
        visual = run("watch", positive, "--seconds", "3", "--timeline", "--hz", "8")
        transition = visual["visual"]["timeline"]["candidates"][0]
        self.assertEqual((transition["after_s"], transition["observed_s"]), (2.125, 2.25))
        shared = transition["overlapping_audio_blocks"][0]
        self.assertEqual((shared["start_s"], shared["end_s_exclusive"]), (2, 2.5))
        self.assertNotIn("onsets", visual["signal"])
        report = recheck(positive)
        self.assertEqual(report["candidate_count"], 1)
        self.assertEqual(report["omitted_candidates"], 0)
        first = report["candidates"][0]
        lo, hi = (first["last_below_bin_s"][0], first["first_at_or_above_bin_s"][1])
        self.assertLessEqual(lo, 2.08)
        self.assertGreater(hi, 2.08)
        self.assertLessEqual(hi - 2.08, 0.011)
        self.assertLess(hi, transition["after_s"])

        if out.pinned_outputs_supported():
            pack = self.base / "cue-sequence"
            combined = run("watch", positive, "--seconds", "3", "--hz", "8",
                           "--review-pack", "--output", str(pack), "--onset-threshold-dbfs=-30")
            index = json.loads((pack / "review.json").read_bytes())
            self.assertEqual(index["audio"]["origin"], "media-start")
            self.assertEqual(index["audio"]["onsets"], combined["signal"]["onsets"])
            self.assertEqual(index["audio"]["onsets"]["candidates"][0]["first_at_or_above_bin_s"],
                             [2.08, 2.09])
            self.assertEqual(index["observations"][0]["last_before_s"], transition["after_s"])
            self.assertFalse(any(item.suffix == ".wav" for item in pack.iterdir()))


        silence = recheck(render("silent", "0"))
        steady = recheck(render("steady", "0.5"))
        ambiguous = recheck(render("two-cues", f"({tone}+0.5*gte(t,2.32)*lt(t,2.35))"))
        self.assertEqual((silence["candidate_count"], steady["candidate_count"]), (0, 0))
        self.assertEqual(steady["suppressed_without_quiet_baseline"], 1)
        self.assertTrue(steady["runs"][0]["initial_bin_at_or_above_threshold"])
        self.assertEqual(ambiguous["candidate_count"], 2)
        self.assertGreater(ambiguous["candidates"][1]["first_at_or_above_bin_s"][0],
                           transition["observed_s"])

    def test_timeline_pairs_local_ui_change_and_measured_audio_on_the_cli(self):
        clip = self.base / "button-error.mkv"
        subprocess.run([
            p._tool("ffmpeg"), "-nostdin", "-v", "error",
            "-f", "lavfi", "-i", "color=0x202A44:s=320x180:r=20:d=6",
            "-f", "lavfi", "-i",
            r"aevalsrc=if(between(t\,2.1\,2.18)\,0.5*sin(2*PI*500*t)\,0):d=6:s=16000",
            "-vf", "drawbox=x=16:y=26:w=288:h=132:c=0xCED4DF:t=fill,"
            "drawbox=x=192:y=90:w=40:h=30:c=0x323D62:t=fill,"
            "drawbox=x=192:y=90:w=40:h=30:c=0xF9E15A:t=fill:enable='gte(t,2.25)'",
            "-c:v", "ffv1", "-threads", "1", "-c:a", "pcm_s16le", str(clip),
        ], check=True, timeout=15)

        def watch(*more):
            run = subprocess.run([
                sys.executable, "-m", "agent_extensions", "perception", "watch",
                str(clip), "--frames", "4", "--seconds", "6", *more,
            ], check=True, text=True, capture_output=True, timeout=30)
            return json.loads(run.stdout)

        baseline = watch()
        self.assertEqual(baseline["visual"]["candidate_count"], 0)
        self.assertNotIn("timeline", baseline["visual"])
        target = self.base / "button-evidence"
        result = watch("--timeline", "--output", str(target))
        self.assertFalse(result["native_model_analysis"])
        self.assertFalse(result["transcription"])
        visual = result["visual"]
        self.assertEqual([x["time_s"] for x in visual["frames"]], [0, 2, 2.25, 5.75])
        timeline = visual["timeline"]
        self.assertEqual(timeline["audio_status"], "measured")
        self.assertEqual(len(timeline["candidates"]), 1)
        event = timeline["candidates"][0]
        self.assertFalse(event["global_candidate"])
        self.assertEqual((event["after_s"], event["observed_s"]), (2.0, 2.25))
        x, y, right, bottom = event["approximate_region_grid"]
        self.assertTrue(x <= 40 < right and y <= 20 < bottom)
        self.assertLess(event["global_score"], 0.12)
        self.assertGreater(event["local_peak_score"], 0.14)
        self.assertEqual(len(event["overlapping_audio_blocks"]), 1)
        block = event["overlapping_audio_blocks"][0]
        self.assertEqual((block["start_s"], block["end_s_exclusive"]), (2, 2.5))
        self.assertFalse(block["digital_zero"])
        for side, color in (("before", 0), ("after", 1)):
            ref = event[f"{side}_frame"]
            data = (target / ref["file"]).read_bytes()
            comparable = visual["frames"][1 + color]
            self.assertEqual(ref["time_s"], comparable["time_s"])
            self.assertEqual(hashlib.sha256(data).hexdigest(), comparable["sha256"])
            pixels = zlib.decompress(data[41:-16])
            sample = pixels[100 * (320 * 4 + 1) + 1 + 200 * 4]
            self.assertEqual(sample > 200, bool(color))
            crop = event["focus_pair"][side]
            self.assertEqual(crop["time_s"], ref["time_s"])
            cropped = (target / crop["file"]).read_bytes()
            self.assertEqual(hashlib.sha256(cropped).hexdigest(), crop["sha256"])
            x0, y0, x1, y1 = crop["preview_bounds"]
            self.assertTrue(x0 < 200 < x1 and y0 < 100 < y1)
            self.assertLess((x1 - x0) * (y1 - y0), 320 * 180 // 2)
            cw, ch = struct.unpack(">II", cropped[16:24])
            self.assertEqual((cw, ch), (x1 - x0, y1 - y0))
            offset = (100 - y0) * (cw * 4 + 1) + 1 + (200 - x0) * 4
            self.assertEqual(zlib.decompress(cropped[41:-16])[offset], sample)

        self.assertNotIn("review_pack", result)
        self.assertFalse((target / "overview.png").exists())
        if not out.pinned_outputs_supported():
            return
        pack = self.base / "button-pack"
        packed = watch("--output", str(pack), "--review-pack")
        explicit_target = self.base / "button-pack-explicit-timeline"
        explicit = watch("--timeline", "--output", str(explicit_target), "--review-pack")
        self.assertEqual(packed["review_pack"], explicit["review_pack"])
        self.assertEqual((pack / "review.json").read_bytes(), (explicit_target / "review.json").read_bytes())
        index_file = (pack / "review.json").read_bytes()
        self.assertEqual(packed["review_pack"],
                         {"file": "review.json", "sha256": hashlib.sha256(index_file).hexdigest()})
        bundle = json.loads(index_file)
        self.assertEqual(bundle["schema"], "agent-extensions.perception/review-pack/v1")
        self.assertEqual(bundle["window"]["origin"], "media-start")
        self.assertEqual(bundle["analysis_grid"], [64, 36])
        self.assertEqual(bundle["audio"], {"status": "measured", "origin": "media-start",
                                          "stream_index": 1, "sample_rate_hz": 16000,
                                          "timing_jumps": 0})
        recalled = bundle["observations"][0]
        self.assertEqual((recalled["last_before_s"], recalled["first_observed_s"]), (2, 2.25))
        self.assertEqual(recalled["overlapping_audio_blocks"], [block])
        self.assertEqual(recalled["approximate_region_grid"], [x, y, right, bottom])
        tiles = {tile["id"]: tile for tile in bundle["tiles"]}
        self.assertEqual(list(tiles), ["F01", "F02", "F03", "F04", "CB", "CA"])
        self.assertEqual(tiles[recalled["before_tile"]]["time_s"], 2.0)
        self.assertEqual(tiles[recalled["after_tile"]]["time_s"], 2.25)
        self.assertEqual(tiles[recalled["focus_tiles"]["before"]]["preview_id"], "F02")
        self.assertEqual(tiles[recalled["focus_tiles"]["after"]]["preview_id"], "F03")
        blob = (pack / bundle["overview"]["file"]).read_bytes()
        self.assertEqual(bundle["overview"]["sha256"], hashlib.sha256(blob).hexdigest())
        sheet_w, sheet_h = struct.unpack(">II", blob[16:24])
        self.assertEqual((sheet_w, sheet_h), (960, 448))
        page = zlib.decompress(blob[41:-16])
        for side, color in (("before", 0), ("after", 1)):
            tile = tiles[recalled["focus_tiles"][side]]
            asset = tile["artifact"]
            self.assertEqual(asset["sha256"], hashlib.sha256((pack / asset["file"]).read_bytes()).hexdigest())
            self.assertEqual((pack / asset["file"]).read_bytes(), (target / asset["file"]).read_bytes())
            xx, yy, _, _ = tile["image_bounds"]
            x0, y0, _, _ = tile["preview_bounds"]
            offset = (yy + 100 - y0) * (sheet_w * 4 + 1) + 1 + (xx + 200 - x0) * 4
            self.assertEqual(page[offset] > 200, bool(color))
        self.assertNotIn(str(clip), json.dumps(bundle))
        self.assertEqual(bundle["sampling"]["probe_count"], visual["probe_count"])
        for call_pack in (False, True):
            with patch.object(p, "_run", wraps=p._run) as decoder:
                p.inspect_media(clip, seconds=6, frames=4, timeline=True, review_pack=call_pack,
                                output=self.base / f"decode-count-{call_pack}")
            args = [(call.args[0], call.args[1]) for call in decoder.call_args_list]
            if call_pack:
                self.assertEqual(args, previous)
            else:
                previous = args

    def test_focus_revisits_subtile_change_and_preserves_full_frame_context(self):
        clip = self.base / "small-indicator.mkv"
        subprocess.run([
            p._tool("ffmpeg"), "-nostdin", "-v", "error",
            "-f", "lavfi", "-i", "color=0x203040:s=320x180:r=20:d=4",
            "-vf", "drawbox=x=200:y=100:w=8:h=6:c=0xFFF050:t=fill:enable='gte(t,1.25)'",
            "-c:v", "ffv1", "-threads", "1", str(clip),
        ], check=True, timeout=15)

        def watch(*more):
            run = subprocess.run([
                sys.executable, "-m", "agent_extensions", "perception", "watch",
                str(clip), "--frames", "4", "--seconds", "4", "--timeline", *more,
            ], check=True, text=True, capture_output=True, timeout=30)
            return json.loads(run.stdout)["visual"]

        full = watch()
        self.assertEqual(full["timeline"]["candidate_count"], 0)
        wrong = watch("--region", "0,0,100,100")
        self.assertEqual(wrong["timeline"]["candidate_count"], 0)
        target = self.base / "indicator-evidence"
        visual = watch("--region", "600,500,720,700", "--output", str(target))
        timeline = visual["timeline"]
        self.assertEqual(timeline["probe_focus_per_mille"], [600, 500, 720, 700])
        self.assertEqual(timeline["score_scope"], "requested-focus-only")
        self.assertEqual(timeline["audio_status"], "missing-track")
        self.assertEqual(full["probe_count"], visual["probe_count"])
        self.assertEqual(timeline["candidate_count"], 1)
        event = timeline["candidates"][0]
        self.assertEqual((event["after_s"], event["observed_s"]), (1.0, 1.25))
        self.assertEqual(event["overlapping_audio_blocks"], [])
        crop = event["focus_pair"]["after"]
        x0, y0, x1, y1 = crop["preview_bounds"]
        self.assertTrue(192 <= x0 <= 200 < x1 <= 231 and 90 <= y0 <= 100 < y1 <= 126)
        full_frame = (target / event["after_frame"]["file"]).read_bytes()
        self.assertEqual(struct.unpack(">II", full_frame[16:24]), (320, 180))
        pixels = zlib.decompress(full_frame[41:-16])
        self.assertGreater(pixels[101 * (320 * 4 + 1) + 1 + 201 * 4], 220)
        cropped = (target / crop["file"]).read_bytes()
        self.assertEqual(hashlib.sha256(cropped).hexdigest(), crop["sha256"])
        cw, ch = struct.unpack(">II", cropped[16:24])
        self.assertEqual((cw, ch), (x1 - x0, y1 - y0))
        offset = (101 - y0) * (cw * 4 + 1) + 1 + (201 - x0) * 4
        self.assertGreater(zlib.decompress(cropped[41:-16])[offset], 220)

    def test_explicit_global_audio_index_preserves_source_spec_and_media_start_timing(self):
        with patch.object(p, "_run", wraps=p._run) as runs:
            default = p.inspect_media(self.multi, mode="inspect")
            discovered = p.inspect_media(self.multi, mode="inspect", audio_streams=True)
            self.assertEqual([x.args[0] for x in runs.call_args_list], ["ffprobe", "ffprobe"])
        cli_discovered = json.loads(subprocess.check_output([
            sys.executable, "-BP", "-m", "agent_extensions", "perception", "inspect",
            str(self.multi), "--audio-streams",
        ], text=True, timeout=15))
        self.assertEqual(cli_discovered, discovered)
        list_audio = discovered["media"].pop("audio_streams")
        self.assertEqual(default, discovered)
        self.assertEqual(list_audio, [
            {"index": 1, "codec": "pcm_s16le", "sample_rate_hz": 16000, "channels": 2,
             "within_signal_limits": True},
            {"index": 2, "codec": "pcm_s16le", "sample_rate_hz": 16000, "channels": 1,
             "within_signal_limits": True},
        ])
        self.assertNotIn("PRIVATE_SECOND_AUDIO_TITLE", json.dumps(list_audio))
        with patch.object(p, "_run", wraps=p._run) as runs:
            normal = p.inspect_media(self.multi, mode="listen", start=0.35, seconds=1.15)
            self.assertEqual([x.args[0] for x in runs.call_args_list], ["ffprobe", "ffmpeg"])
        self.assertTrue(all(w["digital_zero"] for w in normal["signal"]["windows"]))
        before = subprocess.check_output([
            p._tool("ffprobe"), "-v", "error", "-show_entries", "format=start_time",
            "-of", "json", str(self.multi),
        ], timeout=10)
        self.assertEqual(float(json.loads(before)["format"]["start_time"]), 5.0)

        dest = self.base / "cue-output"
        command = [
            sys.executable, "-BP", "-m", "agent_extensions", "perception", "listen", str(self.multi),
            "--audio-stream", "2", "--start", "0.35", "--seconds", "1.15", "--output", str(dest),
        ]
        actual = json.loads(subprocess.check_output(command, text=True, timeout=30))
        self.assertEqual(actual["media"]["audio"]["index"], 2)
        self.assertEqual(actual["media"]["audio"]["channels"], 1)
        self.assertNotIn("audio_streams", actual["media"])
        self.assertNotIn("PRIVATE_SECOND_AUDIO_TITLE", json.dumps(actual))
        samples = actual["signal"]["windows"]
        self.assertEqual([w["start_s"] for w in samples], [0.375, 0.875])
        self.assertEqual([w["samples"] for w in samples], [8000, 4000])
        self.assertTrue(all(not w["digital_zero"] for w in samples))
        with wave.open(str(dest / "audio.wav"), "rb") as wav:
            self.assertEqual(wav.getnchannels(), 1)
            self.assertEqual(wav.getframerate(), 16000)
            self.assertEqual(wav.readframes(12000), self.cue_pcm)
        self.assertEqual(actual["signal"]["clip"]["sha256"],
                         hashlib.sha256((dest / "audio.wav").read_bytes()).hexdigest())

    def test_missing_and_non_audio_index_fail_without_decode_or_output(self):
        for index, reason in [(0, "not an audio stream"), (3, "not present")]:
            with self.subTest(index=index):
                dest = self.base / f"invalid-index-{index}"
                with patch.object(p, "_run", wraps=p._run) as runs, \
                        self.assertRaisesRegex(p.MediaError, reason):
                    p.inspect_media(self.multi, mode="listen", audio_stream=index, output=dest)
                self.assertEqual([x.args[0] for x in runs.call_args_list], ["ffprobe"])
                self.assertFalse(dest.exists())

    def test_selected_stream_cannot_export_when_source_changes_after_probe(self):
        path = self.base / "replaced-audio-selection.mkv"
        shutil.copyfile(self.multi, path)
        dest = self.base / "replaced-audio-output"
        open_probe = p._probe

        def probe_then_change(*args, **kw):
            result = open_probe(*args, **kw)
            with path.open("ab") as stream:
                stream.write(b"changed")
            return result

        with patch.object(p, "_probe", side_effect=probe_then_change), \
                patch.object(p, "_run", wraps=p._run) as runs, \
                self.assertRaisesRegex(p.MediaError, "input changed"):
            p.inspect_media(path, mode="listen", audio_stream=2, output=dest)
        self.assertEqual([x.args[0] for x in runs.call_args_list], ["ffprobe"])
        self.assertFalse(dest.exists())

    def test_actual_audio_not_missing_or_speech(self):
        exported = self.base / "local-sample"
        result = p.inspect_media(self.wav, mode="listen", output=exported)
        clip = result["signal"]["clip"]
        with wave.open(str(exported / clip["file"]), "rb") as wav:
            self.assertEqual((wav.getnchannels(), wav.getframerate(), wav.getnframes()),
                             (1, 16000, 16091))
        self.assertEqual(clip["sha256"], hashlib.sha256((exported / "audio.wav").read_bytes()).hexdigest())
        windows = result["signal"]["windows"]
        self.assertFalse(result["transcription"])
        self.assertTrue(windows[0]["digital_zero"])
        self.assertIsNone(windows[0]["rms_dbfs"])
        self.assertAlmostEqual(windows[1]["rms_dbfs"], -6.02, places=2)
        self.assertEqual(windows[2]["samples"], 91)
        self.assertEqual(windows[2]["start_s"], 1.0)
        with self.assertRaisesRegex(p.MediaError, "no visual"):
            p.inspect_media(self.wav)

    def test_does_not_confuse_missing_audio_with_measured_silence(self):
        result = p.inspect_media(self.video, seconds=0.4)
        self.assertEqual(result["signal"]["windows"], [])
        self.assertIn("warning", result["signal"])
        with self.assertRaisesRegex(p.MediaError, "no audio samples"):
            p.inspect_media(self.video, mode="listen", seconds=0.4)

    def test_one_pixel_alpha_difference_has_exact_coordinates(self):
        a, b, c = (self.base / name for name in ("before.png", "after.png", "small.png"))
        pixels = bytearray([10, 31, 70, 255] * 20)
        a.write_bytes(p._png(5, 4, pixels))
        pixels[(2 * 5 + 3) * 4 + 3] = 252
        b.write_bytes(p._png(5, 4, pixels))
        c.write_bytes(p._png(4, 4, pixels[:64]))
        result = p.inspect_media(a, mode="compare", other=b)["comparison"]
        self.assertEqual(result["changed_pixels"], 1)
        self.assertEqual(result["bounds_xyxy_exclusive"], [3, 2, 4, 3])
        with self.assertRaisesRegex(p.MediaError, "equal decoded"):
            p.inspect_media(a, mode="compare", other=c)

    def test_gap_inside_one_audio_window_is_not_hidden(self):
        path = self.base / "discontinuous.mkv"
        subprocess.run([
            p._tool("ffmpeg"), "-nostdin", "-v", "error",
            "-f", "lavfi", "-i", "color=blue:size=160x90:rate=10:duration=0.4",
            "-f", "lavfi", "-i", "sine=frequency=500:sample_rate=16000:duration=0.4",
            "-af", r"asetnsamples=n=1600:p=0,aselect=eq(n\,0)+eq(n\,3)",
            "-c:a", "pcm_s16le", "-c:v", "ffv1", "-threads", "1", str(path),
        ], check=True, timeout=15)
        signal = p.inspect_media(path)["signal"]
        self.assertEqual(signal["timing_jumps"], 1)
        self.assertIn("discontinuous", signal["warning"])
        self.assertEqual([(w["start_s"], w["samples"]) for w in signal["windows"]],
                         [(0.0, 1600), (0.3, 1600)])
        target = self.base / "not-continuous"
        with self.assertRaisesRegex(p.MediaError, "discontinuous"):
            p.inspect_media(path, mode="listen", output=target)
        self.assertFalse(target.exists())

    def test_variable_frame_times_are_not_replaced_by_an_ideal_grid(self):
        path = self.base / "sparse.mkv"
        subprocess.run([
            p._tool("ffmpeg"), "-nostdin", "-v", "error",
            "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=10:duration=1.5",
            "-vf", r"select=eq(n\,0)+eq(n\,3)+eq(n\,9)+eq(n\,14)",
            "-fps_mode", "vfr", "-c:v", "ffv1", "-threads", "1", str(path),
        ], check=True, timeout=15)
        result = p.inspect_media(path, output=self.base / "variable")
        frames = result["visual"]["frames"]
        self.assertEqual([x["time_s"] for x in frames], [0, 0.3, 0.9, 1.4])
        self.assertEqual([(f["width"], f["height"]) for f in frames], [(960, 540)] * 4)
        self.assertNotIn("signal", result)

    def test_opt_in_sampling_gaps_measure_sparse_timestamps_without_changing_export(self):
        path = self.base / "sparse-gaps.mkv"
        subprocess.run([
            p._tool("ffmpeg"), "-nostdin", "-v", "error",
            "-f", "lavfi", "-i", "color=blue:size=64x36:rate=10:duration=1.5",
            "-vf", r"select=eq(n\,0)+eq(n\,3)+eq(n\,9)+eq(n\,14)",
            "-fps_mode", "passthrough", "-c:v", "ffv1", "-threads", "1", str(path),
        ], check=True, timeout=15)
        base = [
            sys.executable, "-BP", "-m", "agent_extensions", "perception", "watch", str(path),
            "--start", "0.15", "--seconds", "1.65", "--hz", "8", "--frames", "2",
        ]
        destinations = [self.base / "gaps-absent", self.base / "gaps-present"]
        default, augmented = [
            json.loads(subprocess.check_output(
                base + ["--output", str(folder)] + (["--sampling-gaps"] if i else []),
                text=True, timeout=30,
            ))
            for i, folder in enumerate(destinations)
        ]
        self.assertNotIn("sampling_gaps", default["visual"])
        gaps = augmented["visual"].pop("sampling_gaps")
        self.assertEqual(default, augmented)
        self.assertEqual([f["time_s"] for f in augmented["visual"]["frames"]], [0.3, 1.4])
        for frame in default["visual"]["frames"]:
            self.assertEqual((destinations[0] / frame["file"]).read_bytes(),
                             (destinations[1] / frame["file"]).read_bytes())
        self.assertEqual(gaps, {
            "basis": "decoded-frame-timestamps-only",
            "boundary_scope": "requested-window-not-source-extent",
            "requested_start_s": 0.15, "requested_end_s_exclusive": 1.8,
            "probes": {
                "first_s": 0.3, "last_s": 1.4,
                "before_first_seconds": 0.15, "after_last_seconds": 0.4,
                "largest_between": {"after_s": 0.3, "before_s": 0.9, "duration_s": 0.6},
            },
            "selected_frames": {
                "first_s": 0.3, "last_s": 1.4,
                "before_first_seconds": 0.15, "after_last_seconds": 0.4,
                "largest_between": {"after_s": 0.3, "before_s": 1.4, "duration_s": 1.1},
            },
        })
        # Timestamps exactly on the exclusive request end are never counted.
        shorter = p.inspect_media(path, start=0.3, seconds=0.6, hz=8, sampling_gaps=True)
        self.assertEqual(shorter["visual"]["probe_count"], 1)
        self.assertEqual(shorter["visual"]["sampling_gaps"]["probes"], {
            "first_s": 0.3, "last_s": 0.3,
            "before_first_seconds": 0.0, "after_last_seconds": 0.6,
            "largest_between": None,
        })
        with self.assertRaises(p.MediaError):
            p.inspect_media(path, start=2, sampling_gaps=True)

    def test_sampling_gaps_do_not_extend_a_still_image_into_a_video(self):
        path = self.base / "sampling-still.png"
        path.write_bytes(p._png(8, 8, bytes([0, 0, 0, 255]) * 64))
        visual = p.inspect_media(path, seconds=0.5, sampling_gaps=True)["visual"]
        self.assertEqual(visual["probe_count"], 1)
        gaps = visual["sampling_gaps"]
        self.assertEqual(gaps["probes"], gaps["selected_frames"])
        self.assertEqual(gaps["probes"]["first_s"], 0.0)
        self.assertEqual(gaps["probes"]["last_s"], 0.0)
        self.assertIsNone(gaps["probes"]["largest_between"])
        self.assertEqual(gaps["probes"]["after_last_seconds"], 0.5)

    def test_no_overwrite_or_export_if_validation_fails(self):
        sentinel = self.base / "frame-001.png"
        sentinel.write_bytes(b"unchanged")
        with self.assertRaisesRegex(p.MediaError, "new directory"):
            p.inspect_media(self.video, output=self.base)
        self.assertEqual(sentinel.read_bytes(), b"unchanged")
        destination = self.base / "invalid"
        with self.assertRaises(p.MediaError):
            p.inspect_media(self.video, start=8, output=destination)
        self.assertFalse(destination.exists())

    def test_disguised_manifest_is_rejected(self):
        fake = self.base / "not-real.mp4"
        fake.write_text("#EXTM3U\n#EXTINF:1,\nfile:sample.wav\n", encoding="utf8")
        with self.assertRaises(p.MediaError):
            p.inspect_media(fake, mode="inspect")


if __name__ == "__main__":
    unittest.main()
