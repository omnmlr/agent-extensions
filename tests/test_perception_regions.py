"""Synthetic screenshot pairs only; these tests never launch a web browser."""

from contextlib import redirect_stderr, redirect_stdout
import errno
import hashlib
from io import StringIO
import json
import os
from pathlib import Path
import random
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zlib

from agent_extensions import perception as p
from agent_extensions.__main__ import main as agent_extensions_main
from agent_extensions._regions import RegionMap


def _oracle(points, size):
    # Small independent reference: partition individual pixels by their tile's
    # distance from every pixel in the current group. No production code here.
    pending = set(points)
    groups = []
    while pending:
        start = pending.pop()
        group = {start}
        frontier = [start]
        while frontier:
            x, y = frontier.pop()
            nearby = {
                (u, v) for u, v in pending
                if abs(x // size - u // size) + abs(y // size - v // size) <= 1
            }
            pending -= nearby
            group |= nearby
            frontier.extend(nearby)
        xs, ys = zip(*group)
        groups.append((-len(group), min(ys), min(xs), max(ys) + 1, max(xs) + 1))
    return [
        {"changed_pixels": -count, "bounds_xyxy_exclusive": [left, top, right, bottom]}
        for count, top, left, bottom, right in sorted(groups)
    ]


class RegionTests(unittest.TestCase):
    def test_invalid_options_rejected_before_opening_sources(self):
        with patch.object(p, "_probe", side_effect=AssertionError):
            for size in (0, 8, 31, 33, 512, 32.0, "64", True):
                with self.subTest(size=size), self.assertRaises(p.MediaError):
                    p.inspect_media("a.png", mode="compare", other="b.png", regions=size)
            for kwargs in ({"regions": 32}, {"mask_output": "unwanted"}):
                with self.assertRaises(p.MediaError):
                    p.inspect_media("a.png", mode="watch", **kwargs)

    def test_network_mask_output_and_abbreviations_do_not_open_sources(self):
        with patch.object(p, "_probe", side_effect=AssertionError), self.assertRaises(p.MediaError):
            p.inspect_media("a.png", mode="compare", other="b.png", mask_output="//server/dir")
        proc = subprocess.run([
            sys.executable, "-m", "agent_extensions", "perception", "compare",
            "private-before.png", "private-after.png", "--mask", "private-output",
        ], capture_output=True, text=True, timeout=15)
        self.assertEqual(proc.returncode, 2)
        self.assertNotIn("private-", proc.stdout + proc.stderr)
        self.assertEqual(json.loads(proc.stderr)["error"], "Invalid arguments.")

    def test_against_independent_reference(self):
        rng = random.Random(831)
        for size in (32, 64, 128, 256):
            for count in (0, 1, 12, 90, 210):
                points = {(rng.randrange(521), rng.randrange(363)) for _ in range(count)}
                grid = RegionMap(size)
                for y in sorted({v for _, v in points}):
                    grid.add_row(y, sorted(u for u, v in points if v == y))
                expected = _oracle(points, size)
                report = grid.report()
                self.assertEqual(report["regions"], expected[:32])
                self.assertEqual(report["region_count"], len(expected))
                self.assertEqual(report, grid.report())

    def test_large_checkerboard_bounded_report_and_no_lost_pixel_count(self):
        grid = RegionMap(32)
        for row in range(64):
            xs = [32 * col for col in range(row % 2, 256, 2)]
            grid.add_row(32 * row, xs)
        result = grid.report()
        self.assertEqual(result["changed_tiles"], 8192)
        self.assertEqual(result["region_count"], 8192)
        self.assertEqual(len(result["regions"]), 32)
        self.assertEqual(result["omitted_regions"], 8160)
        self.assertEqual(result["omitted_changed_pixels"], 8160)
        self.assertEqual(result["regions"][0]["bounds_xyxy_exclusive"], [0, 0, 1, 1])
        self.assertLess(len(json.dumps(result)), 4096)

    def test_fully_connected_grid_does_not_recurse(self):
        grid = RegionMap(32)
        for y in range(0, 2048, 32):
            grid.add_row(y, list(range(0, 8192, 32)))
        result = grid.report()
        self.assertEqual(result["changed_tiles"], 16384)
        self.assertEqual(result["regions"], [
            {"changed_pixels": 16384, "bounds_xyxy_exclusive": [0, 0, 8161, 2017]},
        ])


def _fixture(path, w, h, changed):
    """Write a PNG independent of the package encoder, including a text tag."""
    def chunk(kind, payload):
        return (struct.pack(">I", len(payload)) + kind + payload
                + struct.pack(">I", zlib.crc32(kind + payload)))

    pixels = bytearray(b"\x00\x17\xb7\xfe" * w * h)
    for x, y, channel in changed:
        pixels[4 * (w * y + x) + channel] ^= 1
    raw = b"".join(b"\x00" + pixels[n:n + 4*w] for n in range(0, len(pixels), 4*w))
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
        + chunk(b"tEXt", b"Comment\x00LOCAL_FIXTURE_TAG") + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "requires FFmpeg tools")
class ScreenshotTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.left = self.base / "private-left.png"
        self.right = self.base / "private-right.png"
        self.mask = self.base / "private-output"
        self.changes = [(0, 0, 0), (31, 0, 1), (32, 0, 2), (63, 0, 2),
                        (127, 62, 3), (128, 62, 0), (160, 96, 3)]
        _fixture(self.left, 161, 97, [])
        _fixture(self.right, 161, 97, self.changes)

    def assert_mask(self, evidence, changes):
        self.assertEqual([f.name for f in self.mask.iterdir()], ["changes.png"])
        payload = (self.mask / "changes.png").read_bytes()
        self.assertEqual(hashlib.sha256(payload).hexdigest(), evidence["sha256"])
        self.assertEqual(evidence["file"], "changes.png")
        self.assertEqual(payload[:8], b"\x89PNG\r\n\x1a\n")
        offset = 8
        chunks = []
        while offset < len(payload):
            length, kind = struct.unpack_from(">I4s", payload, offset)
            data = payload[offset + 8:offset + 8 + length]
            crc, = struct.unpack_from(">I", payload, offset + 8 + length)
            self.assertEqual(zlib.crc32(kind + data), crc)
            chunks.append((kind, data))
            offset += 12 + length
        self.assertEqual([name for name, _ in chunks], [b"IHDR", b"IDAT", b"IEND"])
        self.assertEqual(struct.unpack(">IIBBBBB", chunks[0][1]), (161, 97, 8, 0, 0, 0, 0))
        expected = bytearray(162 * 97)  # filter byte 0 on each row, black otherwise
        for x, y, _ in changes:
            expected[162 * y + 1 + x] = 255
        self.assertEqual(zlib.decompress(chunks[1][1]), expected)

    def test_clip_free_coordinates_and_mask_via_user_cli(self):
        process = subprocess.run([
            sys.executable, "-m", "agent_extensions", "perception", "compare",
            str(self.left), str(self.right), "--regions", "32", "--mask-output", str(self.mask),
        ], check=True, capture_output=True, text=True, timeout=30)
        self.assertNotIn("private-", process.stdout + process.stderr)
        self.assertNotIn("LOCAL_FIXTURE_TAG", process.stdout + process.stderr)
        result = json.loads(process.stdout)["comparison"]
        self.assertEqual(result["changed_pixels"], 7)
        self.assertEqual(result["bounds_xyxy_exclusive"], [0, 0, 161, 97])
        self.assertEqual(result["region_map"]["regions"], [
            {"changed_pixels": 4, "bounds_xyxy_exclusive": [0, 0, 64, 1]},
            {"changed_pixels": 2, "bounds_xyxy_exclusive": [127, 62, 129, 63]},
            {"changed_pixels": 1, "bounds_xyxy_exclusive": [160, 96, 161, 97]},
        ])
        self.assert_mask(result["mask"], self.changes)

    def test_region_size_changes_grouping_not_global_evidence_and_writes_nothing(self):
        ordinary = p.inspect_media(self.left, mode="compare", other=self.right)["comparison"]
        self.assertNotIn("region_map", ordinary)
        self.assertNotIn("mask", ordinary)
        for size, count in ((32, 3), (256, 1)):
            summary = p.inspect_media(self.left, mode="compare", other=self.right,
                                      regions=size)["comparison"]
            self.assertEqual(summary.pop("region_map")["region_count"], count)
            self.assertEqual(ordinary, summary)
        self.assertEqual(set(self.base.iterdir()), {self.left, self.right})

    def test_mask_only_uses_a_new_private_directory_and_cannot_be_replaced(self):
        result = p.inspect_media(self.left, mode="compare", other=self.right,
                                 mask_output=self.mask)["comparison"]
        self.assertNotIn("region_map", result)
        if os.name == "posix":
            self.assertEqual(self.mask.stat().st_mode & 0o077, 0)
        with self.assertRaisesRegex(p.MediaError, "new directory"):
            p.inspect_media(self.left, mode="compare", other=self.left, mask_output=self.mask)
        self.assert_mask(result["mask"], self.changes)

    def test_identical_frames_have_an_explicit_empty_mask_when_requested(self):
        result = p.inspect_media(self.left, mode="compare", other=self.left,
                                 regions=32, mask_output=self.mask)["comparison"]
        self.assertIsNone(result["bounds_xyxy_exclusive"])
        self.assertEqual(result["region_map"]["regions"], [])
        self.assert_mask(result["mask"], [])

    def test_no_overwrite_no_output_for_mismatched_or_changing_sources(self):
        with self.assertRaises(p.MediaError):
            p.inspect_media(self.left, mode="compare", other=self.right, mask_output=self.base)
        tiny = self.base / "private-tiny.png"
        _fixture(tiny, 1, 1, [])
        with self.assertRaisesRegex(p.MediaError, "equal decoded"):
            p.inspect_media(self.left, mode="compare", other=tiny, mask_output=self.mask)
        self.assertFalse(self.mask.exists())
        encoder = p._png

        def changing_source(*args, **kwargs):
            png = encoder(*args, **kwargs)
            _fixture(self.right, 1, 1, [])
            return png

        with patch.object(p, "_png", side_effect=changing_source), self.assertRaisesRegex(
                p.MediaError, "changed during inspection"):
            p.inspect_media(self.left, mode="compare", other=self.right, mask_output=self.mask)
        self.assertFalse(self.mask.exists())

    def test_input_refresh_during_export_leaves_complete_mask_without_receipt(self):
        original = p._write_file

        def finish_then_refresh(destination, name, content):
            result = original(destination, name, content)
            # A local editor can save a new revision while the command is
            # writing the evidence. The CLI must not bless the earlier mask.
            _fixture(self.right, 1, 1, [])
            return result

        with patch.object(p, "_write_file", side_effect=finish_then_refresh):
            result = self.compare_failure_at_cli("changed during inspection")
        complete, = list(self.mask.iterdir())
        content = complete.read_bytes()
        self.assertEqual(content[-12:], b"\x00\x00\x00\x00IEND\xaeB`\x82")
        self.assertEqual(result, {"error": "input changed during inspection; retry with a stable file",
                                  "exit_code": 2})
        with self.assertRaisesRegex(p.MediaError, "new directory"):
            p.inspect_media(self.left, mode="compare", other=self.right, mask_output=self.mask)
        self.assertEqual(complete.read_bytes(), content)
        _fixture(self.right, 161, 97, self.changes)
        fresh = self.base / "fresh-compare"
        result = p.inspect_media(self.left, mode="compare", other=self.right,
                                 mask_output=fresh)["comparison"]
        self.assertEqual(result["mask"]["sha256"], hashlib.sha256(content).hexdigest())

    def test_ordinary_io_error_leaves_partial_mask_without_receipt(self):
        def disk_full(destination, name, content):
            with (destination / name).open("xb") as stream:
                stream.write(content[:24])
                raise OSError(errno.ENOSPC, "private test device name")

        with patch.object(p, "_write_file", side_effect=disk_full):
            result = self.compare_failure_at_cli("output not writable")
        self.assertNotIn("private test device name", json.dumps(result))
        partial, = list(self.mask.iterdir())
        self.assertEqual(partial.name, "changes.png")
        self.assertEqual(len(partial.read_bytes()), 24)
        self.assertEqual(partial.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")

    def compare_failure_at_cli(self, expected_message):
        stdout, stderr = StringIO(), StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            status = agent_extensions_main([
                "perception", "compare", str(self.left), str(self.right),
                "--mask-output", str(self.mask),
            ])
        self.assertEqual(status, 2)
        self.assertEqual(stderr.getvalue(), "")
        self.assertNotIn("private-", stdout.getvalue())
        report = json.loads(stdout.getvalue())
        self.assertEqual(set(report), {"error", "exit_code"})
        self.assertEqual(report["exit_code"], 2)
        self.assertIn(expected_message, report["error"])
        return report
