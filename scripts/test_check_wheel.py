"""Regression tests for the CI packager. No provider access or user files."""

from contextlib import redirect_stderr, redirect_stdout
import hashlib
from io import StringIO
import json
import os
from pathlib import Path
import stat
from subprocess import CompletedProcess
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

    @unittest.skipUnless(os.name == "posix", "POSIX permission modes")
    def test_repeatable_modes_only_touch_copied_build_inputs(self):
        inputs = (*map(Path, ci._METADATA), *("src" / module for module in ci._SOURCES))
        for relative in inputs:
            (self.root / relative).chmod(0o640)
        second = self.source.parent / "second"

        with patch.object(Path, "chmod", autospec=True, side_effect=Path.chmod) as chmod:
            ci.stage(self.root, self.source, self.run, normalize_modes=True)
            ci.stage_source(self.source, second, normalize_modes=True)

        self.assertCountEqual(
            [(call.args[0], call.args[1]) for call in chmod.call_args_list],
            [(stage / relative, 0o644) for stage in (self.source, second) for relative in inputs],
        )
        for relative in inputs:
            self.assertEqual(stat.S_IMODE((self.root / relative).stat().st_mode), 0o640)
            for stage in (self.source, second):
                self.assertEqual(stat.S_IMODE((stage / relative).stat().st_mode), 0o644)
                self.assertEqual((stage / relative).read_bytes(), (self.root / relative).read_bytes())
        for stage in (self.source, second):
            self.assertEqual(stat.S_IMODE(stage.stat().st_mode), 0o700)

    @unittest.skipUnless(os.name == "posix", "POSIX permission modes")
    def test_repeatable_stage_refuses_accessible_stage_parent(self):
        public = self.source.parent / "not-private"
        public.mkdir()
        public.chmod(0o755)
        with self.assertRaisesRegex(RuntimeError, "owned private parent"):
            ci.stage_source(self.root, public / "build", normalize_modes=True)
        self.assertFalse((public / "build").exists())

    def test_only_repeatable_wheel_builds_get_process_overrides(self):
        for repeat in (False, True):
            with self.subTest(repeat=repeat):
                target = self.source.parent / f"actual-{repeat}"
                target.mkdir(mode=0o700)
                observed = []

                def run(args, **options):
                    is_wheel = "wheel" in args
                    observed.append((is_wheel, options["env"]["SOURCE_DATE_EPOCH"], options.get("umask")))
                    if is_wheel:
                        dist = args[args.index("--wheel-dir") + 1]
                        dist.mkdir()
                        with zipfile.ZipFile(dist / "test.whl", "w") as zipfile_:
                            for module in ci._SOURCES:
                                # This fake backend must not sample the ambient wall clock.
                                entry = zipfile.ZipInfo(module.as_posix(), date_time=(2023, 11, 14, 22, 13, 20))
                                zipfile_.writestr(entry, (args[-1] / "src" / module).read_bytes())
                    stdout = None
                    if "capabilities" in args:
                        stdout = json.dumps({"modules": {
                            name: [] for name in (
                                "installer", "perception", "runtime", "memory", "evidence", "skill_inspect",
                            )
                        }}).encode()
                    return CompletedProcess(args, 0, stdout=stdout)

                with patch.object(ci, "ROOT", self.root), patch.object(ci.subprocess, "run", run), \
                        patch.dict(os.environ, SOURCE_DATE_EPOCH="1700000240"), redirect_stdout(StringIO()):
                    self.assertEqual(ci.check(target, require_repeatable=repeat), 0)
                    self.assertEqual(os.environ["SOURCE_DATE_EPOCH"], "1700000240")
                expected_override = 0o022 if repeat and os.name == "posix" else None
                self.assertEqual(
                    [row for row in observed if row[0]],
                    [(True, "1700000000" if repeat else "1700000240", expected_override)] * (2 if repeat else 1),
                )
                self.assertEqual([row for row in observed if not row[0]], [(False, "1700000240", None)] * 7)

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

    def qualify(self, suite, *, require_media=False, require_asr_process=False):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = fixtures.run(suite, require_media=require_media, require_asr_process=require_asr_process)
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


    @staticmethod
    def asr_fixture(*, outcome="pass", fixture_class="FixtureProcessTests"):
        def sample(self):
            if outcome == "skip":
                self.skipTest("synthetic unsupported scratch directory")
            if outcome == "error":
                raise OSError("synthetic process startup failure")

        cls = type(fixture_class, (unittest.TestCase,), {
            "__module__": "test_transcription", "test_sample": sample,
        })
        return unittest.TestSuite([cls("test_sample")])

    def test_asr_process_counts_are_separate_from_real_media(self):
        code, report, _ = self.qualify(unittest.TestSuite([
            self.fixture(), self.asr_fixture(), self.asr_fixture(fixture_class="ParseTests"),
        ]), require_media=True, require_asr_process=True)
        self.assertEqual((code, report["tests_run"]), (0, 3))
        self.assertEqual((report["real_media_required"], report["real_media_selected"],
                          report["real_media_passed"]), (True, 1, 1))
        self.assertEqual((report["asr_process_required"], report["asr_process_selected"],
                          report["asr_process_passed"]), (True, 1, 1))

    def test_required_asr_process_rejects_absence_skip_and_error(self):
        for suite, selected, skipped, errors in (
            (self.asr_fixture(fixture_class="FixtureProcessTestsOther"), 0, 0, 0),
            (self.asr_fixture(outcome="skip"), 1, 1, 0),
            (self.asr_fixture(outcome="error"), 1, 0, 1),
        ):
            with self.subTest(selected=selected, skipped=skipped, errors=errors):
                code, report, err = self.qualify(unittest.TestSuite([self.fixture(), suite]),
                                                 require_media=True, require_asr_process=True)
                self.assertEqual((code, report["asr_process_selected"], report["asr_process_passed"]),
                                 (1, selected, 0))
                self.assertEqual((report["real_media_passed"], report["skipped"], report["errors"]),
                                 (1, skipped, errors))
                self.assertIn("Required ASR process coverage incomplete", err)
                self.assertNotIn("Required media coverage incomplete", err)

    def test_optional_asr_process_skip_does_not_fail_real_media(self):
        code, report, _ = self.qualify(unittest.TestSuite([
            self.fixture(), self.asr_fixture(outcome="skip"),
        ]), require_media=True)
        self.assertEqual((code, report["real_media_passed"], report["skipped"]), (0, 1, 1))
        self.assertEqual((report["asr_process_required"], report["asr_process_selected"],
                          report["asr_process_passed"]), (False, 1, 0))

    def test_asr_process_can_be_required_without_real_media(self):
        with patch.object(fixtures.shutil, "which", return_value="/test/media"), \
                patch.object(fixtures.unittest.defaultTestLoader, "discover",
                             return_value=self.asr_fixture()), \
                redirect_stdout(StringIO()) as out, redirect_stderr(StringIO()):
            self.assertEqual(fixtures.main(["--require-asr-process"]), 0)
        report = json.loads(out.getvalue())
        self.assertEqual((report["asr_process_required"], report["asr_process_passed"],
                          report["real_media_required"], report["real_media_selected"]),
                         (True, 1, False, 0))

    def test_asr_process_requires_tools_before_fixture_discovery(self):
        with patch.object(fixtures.shutil, "which", side_effect=("/test/ffmpeg", None)), \
                patch.object(fixtures.unittest.defaultTestLoader, "discover", side_effect=AssertionError), \
                redirect_stderr(StringIO()) as err:
            self.assertEqual(fixtures.main(["--require-asr-process"]), 2)
        self.assertIn("missing from PATH: ffprobe", err.getvalue())
