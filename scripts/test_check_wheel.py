"""Regression tests for the CI packager. No provider access or user files."""

from contextlib import redirect_stderr, redirect_stdout
import hashlib
from io import StringIO
import json
import os
from pathlib import Path
import tempfile
import unittest
import zipfile

from unittest.mock import patch

import check_wheel as ci
import run_wheel_tests as fixtures


class StagingChecks(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        folder = Path(temporary.name)
        self.root, self.source, self.run = folder / "project", folder / "build", folder / "run"
        self.module = Path("agent_extensions/evidence/detection.py")
        self.wheel = folder / "example.whl"
        for name in (*ci._METADATA, *ci._RUN_FILES):
            self.write(name, b"fixture")
        for test in ci._TESTS:
            self.write(f"tests/test_{test}.py", b"fixture")
        for path in ci._SOURCES:
            self.write("src" / path, b"current\r\n")

    def write(self, path, content):
        target = self.root / path
        target.parent.mkdir(exist_ok=True, parents=True)
        target.write_bytes(content)
        return target

    def populate(self, override):
        with zipfile.ZipFile(self.wheel, "w") as archive:
            for path in ci._SOURCES:
                archive.writestr(path.as_posix(), override if path == self.module else b"current\r\n")

    def test_stale_cache_and_unrelated_files_stay_outside_stage(self):
        stale = self.write("build/lib" / self.module, b"stale version")
        os.utime(stale, (2_000_000_000, 2_000_000_000))
        for name in ("src/agent_extensions/private.py", "src/agent_extensions.egg-info/PKG-INFO",
                     "src/agent_extensions/__pycache__/old.pyc", "tests/local-address.txt",
                     ".env", "examples/evidence/private.jsonl"):
            self.write(name, b"not for the build")
        ci.stage(self.root, self.source, self.run)
        self.assertEqual(stale.read_bytes(), b"stale version")
        self.assertEqual((self.source / "src" / self.module).read_bytes(), b"current\r\n")
        self.assertFalse((self.run / "src").exists())
        for tree in (self.source, self.run):
            for path in tree.rglob("*"):
                if path.is_file():
                    self.assertIn(path.read_bytes(), {b"current\r\n", b"fixture"})

    def test_same_length_changed_bytes_are_detected(self):
        ci.stage(self.root, self.source, self.run)
        self.populate(b"changed\r\n")
        with self.assertRaisesRegex(RuntimeError, "Stale wheel"):
            ci.verify_wheel(self.source, self.wheel)
        self.populate(b"current\r\n")
        result = ci.verify_wheel(self.source, self.wheel)
        self.assertEqual(result["package_bytes"], len(ci._SOURCES) * len(b"current\r\n"))
        self.assertEqual(result["wheel_sha256"], hashlib.sha256(self.wheel.read_bytes()).hexdigest())

    def test_normalized_rebuild_checks_archive_bytes_not_only_importable_contents(self):
        ci.stage(self.root, self.source, self.run)
        self.populate(b"current\r\n")
        first = ci.verify_wheel(self.source, self.wheel)
        ci.require_same_archive(self.wheel.name, first, self.wheel.name, first)
        with zipfile.ZipFile(self.wheel, "a") as archive:
            archive.comment = b"different archive envelope, identical payloads"
        second = ci.verify_wheel(self.source, self.wheel)
        self.assertEqual(first["source_index_sha256"], second["source_index_sha256"])
        self.assertNotEqual(first["wheel_sha256"], second["wheel_sha256"])
        with self.assertRaisesRegex(RuntimeError, "identical archives"):
            ci.require_same_archive(self.wheel.name, first, self.wheel.name, second)

    def test_linked_source_directory_is_refused_before_copy(self):
        moved = self.root / "copy"
        original = self.root / "src"
        original.rename(moved)
        try:
            original.symlink_to(moved, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("Creating directory links is not available")
        with self.assertRaisesRegex(RuntimeError, "non-linked"):
            ci.stage(self.root, self.source, self.run)
        self.assertFalse((self.source / "src").exists())


class MediaQualification(unittest.TestCase):
    @staticmethod
    def fixture(*, skip=False):
        def sample(self):
            if skip:
                self.skipTest("synthetic missing dependency")

        cls = type("RealMediaTests", (unittest.TestCase,), {
            "__module__": "test_perception", "test_sample": sample,
        })
        return unittest.TestSuite([cls("test_sample")])

    def qualify(self, suite, *, require_media):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = fixtures.run(suite, require_media=require_media)
        return code, json.loads(out.getvalue()), err.getvalue()

    def test_required_coverage_must_be_selected_and_pass(self):
        code, report, _ = self.qualify(self.fixture(), require_media=True)
        self.assertEqual((code, report["real_media_selected"], report["real_media_passed"]), (0, 1, 1))
        for suite, count in ((self.fixture(skip=True), 1), (unittest.TestSuite(), 0)):
            code, report, err = self.qualify(suite, require_media=True)
            self.assertEqual((code, report["real_media_selected"], report["real_media_passed"]), (1, count, 0))
            self.assertIn("Required media coverage incomplete", err)

    def test_optional_coverage_reports_skips_without_failing(self):
        code, report, _ = self.qualify(self.fixture(skip=True), require_media=False)
        self.assertEqual((code, report["skipped"], report["real_media_passed"]), (0, 1, 0))

    def test_required_tools_fail_before_fixture_discovery(self):
        with patch.object(fixtures.shutil, "which", side_effect=(None, "/test/ffprobe")), \
                patch.object(fixtures.unittest.defaultTestLoader, "discover", side_effect=AssertionError), \
                redirect_stderr(StringIO()) as err:
            self.assertEqual(fixtures.main(["--require-media"]), 2)
        self.assertIn("missing from PATH: ffmpeg", err.getvalue())
