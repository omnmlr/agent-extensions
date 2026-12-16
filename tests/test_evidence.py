"""All logs and benchmark cases are synthetic. No provider traffic or real histories."""

import copy
from contextlib import redirect_stderr
from hashlib import sha256
from io import StringIO
import json
import math
import os
from pathlib import Path, PureWindowsPath
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, Mock, patch

from agent_extensions import _paths
from agent_extensions.evidence import _input, benchmark, detect, register, usage, verify
from agent_extensions.evidence.__main__ import Parser
from agent_extensions.evidence.detection import _sign_test, compare

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples" / "evidence"


def cli(*args):
    result = subprocess.run(
        [sys.executable, "-B", "-m", "agent_extensions.evidence", *args],
        cwd=ROOT, env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
        capture_output=True, text=True, check=False, timeout=10,
    )
    if result.stderr:
        raise AssertionError(result.stderr)
    data = json.loads(result.stdout)
    if result.returncode != data["exit_code"]:
        raise AssertionError("exit status disagrees with the report")
    return data


class TempCase(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def write(self, value, path="manifest.json"):
        file = self.root / path
        file.write_text(value if isinstance(value, str) else json.dumps(value), encoding="utf-8")
        return file


class FileSnapshotTests(unittest.TestCase):
    @staticmethod
    def snapshot(**changes):
        return SimpleNamespace(**{
            "st_dev": 1, "st_ino": 2, "st_mode": stat.S_IFREG | 0o644, "st_nlink": 1,
            "st_size": 3, "st_mtime_ns": 11, "st_ctime_ns": 7,
            "st_birthtime_ns": 7, "st_file_attributes": 0, **changes,
        })

    def read_with_stats(self, before, opened, after, *, os_name):
        path = Path("fixture")
        self.stream = MagicMock()
        self.stream.__enter__.return_value = self.stream
        self.stream.fileno.return_value = 123
        self.stream.read.return_value = b"abc"
        with (
            patch.object(_input.os, "name", os_name),
            patch.object(_input.os, "stat", return_value=before),
            patch.object(_input.os, "open", return_value=123),
            patch.object(_input.os, "fdopen", return_value=self.stream),
            patch.object(_input.os, "fstat", side_effect=[opened, after]),
        ):
            return _input._read_at(path, 3, None, True)

    def test_windows_path_birthtime_and_descriptor_ctime_can_differ(self):
        # CPython #157671: same NTFS file, path ctime is creation time and handle
        # ctime is metadata change time. Keep each stability comparison meaningful.
        before = self.snapshot()
        opened = self.snapshot(st_ctime_ns=13)
        self.assertEqual(self.read_with_stats(before, opened, opened, os_name="nt"), b"abc")
        del before.st_birthtime_ns
        del opened.st_birthtime_ns
        self.assertEqual(self.read_with_stats(before, opened, opened, os_name="nt"), b"abc")

    def test_initial_snapshot_catches_different_metadata_before_read(self):
        before = self.snapshot()
        for name, field, value in (
            ("nt", "st_dev", 9), ("nt", "st_ino", 9),
            ("nt", "st_size", 9), ("nt", "st_mtime_ns", 9),
            ("nt", "st_birthtime_ns", 9), ("posix", "st_ctime_ns", 9),
            ("nt", "st_nlink", 2), ("nt", "st_file_attributes", stat.FILE_ATTRIBUTE_REPARSE_POINT),
        ):
            with self.subTest(name=name, field=field):
                opened = self.snapshot(**{field: value})
                with self.assertRaises(_input.InputError):
                    self.read_with_stats(before, opened, opened, os_name=name)
                self.stream.read.assert_not_called()

    def test_same_descriptor_snapshot_still_checks_read_consistency(self):
        opened = self.snapshot()
        for field, value in (
            ("st_mtime_ns", 9), ("st_ctime_ns", 9), ("st_size", 9), ("st_nlink", 2),
        ):
            with self.subTest(field=field):
                after = self.snapshot(**{field: value})
                with self.assertRaisesRegex(_input.InputError, "file changed during read"):
                    self.read_with_stats(opened, opened, after, os_name="nt")
                self.stream.read.assert_called_once_with(4)


class EvidencePathTests(unittest.TestCase):
    def test_cli_explicit_paths_are_checked_before_normalization(self):
        parser = Parser()
        register(parser.add_subparsers(required=True))
        for raw in ("///synthetic/no-access", r"\\synthetic\no-access", r"\\.\NUL"):
            for args in (
                ("verify", raw, "--root", "."), ("verify", "manifest", "--root", raw),
                ("usage", raw, "--format", "codex"),
                ("benchmark", raw, "--root", ".", "--run", "a", "--recorded-at", "2026-01-01T00:00:00Z"),
                ("benchmark", "plan", "--root", raw, "--run", "a", "--recorded-at", "2026-01-01T00:00:00Z"),
                ("detect", raw, "candidate"), ("detect", "baseline", raw),
            ):
                # Parsing-only test: no filesystem or network access.
                with self.subTest(args=args), redirect_stderr(StringIO()) as err:
                    with self.assertRaises(SystemExit) as error:
                        parser.parse_args(args)
                    self.assertEqual(error.exception.code, 2)
                    self.assertEqual(json.loads(err.getvalue()), {
                        "error": "Invalid arguments.", "exit_code": 2,
                    })

    def test_windows_redirected_ancestor_is_not_followed(self):
        target, child = Path("capture"), Path("item.json")
        directory = SimpleNamespace(st_mode=stat.S_IFDIR | 0o700)
        redirect = SimpleNamespace(
            st_mode=stat.S_IFDIR, st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT,
        )
        for artifact in (False, True):
            fake = SimpleNamespace(
                name="nt", fsdecode=os.fsdecode, getcwd=Mock(return_value=r"C:\fixture"),
                lstat=Mock(side_effect=[directory, redirect, AssertionError]),
            )
            with (
                self.subTest(artifact=artifact),
                patch.object(_paths, "os", fake),
                patch.object(_input, "_read_at") as reading,
                self.assertRaises(_input.InputError),
            ):
                if artifact:
                    _input.read_file(child, 32, root=target)
                else:
                    _input.read_file(target, 32)
            self.assertEqual([call.args[0] for call in fake.lstat.call_args_list],
                             [PureWindowsPath("C:/"), PureWindowsPath(r"C:\fixture")])
            reading.assert_not_called()


class VerificationTests(TempCase):
    def evaluate(self, *checks):
        return verify(self.write({"schema": "ae.verify.v1", "checks": checks}), self.root)

    def rule(self, **kwargs):
        return {"file": "record.json", "id": "score", "at": ["answer", 0], "equals": True, **kwargs}

    def test_documented_argv(self):
        manifest = EXAMPLES / "manifest.json"
        result = cli("verify", manifest, "--root", EXAMPLES / "output",
                     "--pin", sha256(manifest.read_bytes()).hexdigest())
        self.assertEqual((result["exit_code"], result["verdict"]), (0, "pass"))
        self.assertEqual([c["verdict"] for c in result["checks"]], ["pass", "pass"])

    def test_receipt_identifies_exact_bytes_without_rereading(self):
        first = b'{"answer":[true]}'
        second = b'three'
        paths = (("alpha.json", first), ("beta.txt", second))
        b_digest = sha256(second).hexdigest()
        manifest = self.write({"schema": "ae.verify.v1", "checks": [
            {"file": "beta.txt", "id": "raw", "sha256": b_digest},
            self.rule(file="alpha.json"),
            {"file": "alpha.json", "id": "array", "at": ["answer"], "array_length": 1},
        ]})
        spec = json.loads(manifest.read_bytes())
        pin = sha256(manifest.read_bytes()).hexdigest()
        alias = self.root / "another-export"
        alias.mkdir()
        for name, data in paths:
            (self.root / name).write_bytes(data)
            (alias / name).write_bytes(data)
        original = cli("verify", manifest, "--root", self.root, "--pin", pin)
        with patch("agent_extensions.evidence.verification.read_file", wraps=_input.read_file) as reads:
            report = verify(manifest, self.root, pin, evidence_digest=True)
        observed_paths = [call.args[0] for call in reads.call_args_list]
        self.assertEqual(observed_paths, [manifest, Path("beta.txt"), Path("alpha.json")])
        receipt = report.pop("evidence")
        expected = sha256(b"ae.verify.artifacts.v1\0alpha.json\0" + sha256(first).digest() +
                          b"beta.txt\0" + sha256(second).digest()).hexdigest()
        self.assertEqual(receipt, {"scheme": "ae.verify.artifacts.v1", "coverage": "complete",
                                  "sha256": expected, "expected": 2, "read": 2,
                                  "not_found": 0, "unavailable": 0})
        self.assertEqual(report, original)
        self.assertEqual(report["exit_code"], 0)
        self.assertEqual(cli("verify", manifest, "--root", alias, "--pin", pin,
                             "--evidence-digest")["evidence"], receipt)
        with (alias / "alpha.json").open("ab") as target:
            target.write(b" ")
        changed = cli("verify", manifest, "--root", alias, "--pin", pin, "--evidence-digest")
        self.assertNotEqual(changed.pop("evidence")["sha256"], expected)
        self.assertEqual(changed, original)
        # The absolute root does not identify the snapshot; a selected logical name does.
        (alias / "alpha.json").write_bytes(first)
        (alias / "alpha.json").rename(alias / "renamed.json")
        for check in spec["checks"][1:]:
            check["file"] = "renamed.json"
        self.write(spec)
        renamed = cli("verify", manifest, "--root", alias, "--evidence-digest")
        self.assertEqual(renamed["exit_code"], 0)
        self.assertNotEqual(renamed["evidence"]["sha256"], expected)

    def test_expected_receipt_matches_one_read_and_rejects_a_semantically_equivalent_edit(self):
        first = b'{"answer":[true],"shipment":"a"}'
        second = b'{"checks":["lint"]}'
        manifest = self.write({"schema": "ae.verify.v1", "checks": [
            self.rule(file="b.json", id="checks", at=["checks", 0], equals="lint"),
            self.rule(file="a.json"), self.rule(file="a.json", id="repeated"),
        ]})
        pin = sha256(manifest.read_bytes()).hexdigest()
        expected = sha256(b"ae.verify.artifacts.v1\0a.json\0" + sha256(first).digest() +
                          b"b.json\0" + sha256(second).digest()).hexdigest()
        copy_root = self.root / "copied-exports"
        copy_root.mkdir()
        for root in (self.root, copy_root):
            (root / "a.json").write_bytes(first)
            (root / "b.json").write_bytes(second)
        with patch("agent_extensions.evidence.verification.read_file", wraps=_input.read_file) as reads:
            report = verify(manifest, self.root, pin, expect_evidence_sha256=expected)
        self.assertEqual([call.args[0] for call in reads.call_args_list],
                         [manifest, Path("b.json"), Path("a.json")])
        self.assertEqual((report["verdict"], report["criteria_verdict"],
                          report["evidence_match"], report["exit_code"]), ("pass", "pass", "match", 0))
        self.assertEqual(report["evidence"], verify(manifest, self.root, pin, evidence_digest=True)["evidence"])
        args = ("verify", manifest, "--pin", pin, "--expect-evidence-sha256", expected)
        self.assertEqual(cli(*args, "--root", copy_root), report)
        self.assertEqual(cli(*args, "--root", copy_root, "--evidence-digest"), report)
        (copy_root / "a.json").write_bytes(first.replace(b'"a"', b'"b"'))
        changed = cli(*args, "--root", copy_root)
        self.assertEqual(changed["checks"], report["checks"])
        self.assertEqual((changed["verdict"], changed["criteria_verdict"],
                          changed["evidence_match"], changed["exit_code"]), ("fail", "pass", "mismatch", 1))
        serialized = json.dumps(changed)
        for private in (str(copy_root), "a.json", "b.json", "shipment", expected):
            self.assertNotIn(private, serialized)

    def test_expected_receipt_preserves_unknown_coverage_and_definite_failures(self):
        paths = ("record.json", "other.json")
        manifest = self.write({"schema": "ae.verify.v1", "checks": [
            self.rule(), self.rule(file=paths[1], id="other"),
        ]})
        pin = sha256(manifest.read_bytes()).hexdigest()
        output = self.write({"answer": [True]}, paths[0])
        self.write({"answer": [True]}, paths[1])
        expected = verify(manifest, self.root, pin, evidence_digest=True)["evidence"]["sha256"]
        (self.root / paths[1]).unlink()
        unknown = verify(manifest, self.root, pin, expect_evidence_sha256=expected)
        self.assertEqual((unknown["verdict"], unknown["criteria_verdict"],
                          unknown["evidence_match"], unknown["exit_code"]), ("unknown", "unknown", "unavailable", 2))
        self.assertIsNone(unknown["evidence"]["sha256"])

        output.write_bytes(b'{"answer":[false]}')
        failed = verify(manifest, self.root, pin, expect_evidence_sha256=expected)
        self.assertEqual((failed["verdict"], failed["criteria_verdict"],
                          failed["evidence_match"], failed["exit_code"]), ("fail", "fail", "unavailable", 1))
        self.write({"answer": [True]}, paths[1])
        same_bytes = verify(manifest, self.root, pin, evidence_digest=True)["evidence"]["sha256"]
        failed_matching = verify(manifest, self.root, pin, expect_evidence_sha256=same_bytes)
        self.assertEqual((failed_matching["verdict"], failed_matching["criteria_verdict"],
                          failed_matching["evidence_match"], failed_matching["exit_code"]),
                         ("fail", "fail", "match", 1))

    def test_expected_receipt_malformed_or_unpinned_precedes_artifact_read(self):
        manifest = self.write({"schema": "ae.verify.v1", "checks": [self.rule()]})
        pin = sha256(manifest.read_bytes()).hexdigest()
        with patch("agent_extensions.evidence.verification.read_file", wraps=_input.read_file) as reads:
            for syntax, supplied_pin in (("", pin), ("A" * 64, pin), ("a" * 63, pin),
                                         ("a" * 64, None), ("a" * 64, "invalid")):
                with self.subTest(syntax=syntax, pin=supplied_pin), self.assertRaises(_input.InputError):
                    verify(manifest, self.root, supplied_pin, expect_evidence_sha256=syntax)
            reads.assert_not_called()
            with self.assertRaisesRegex(_input.InputError, "manifest pin mismatch"):
                verify(manifest, self.root, "b" * 64, expect_evidence_sha256="a" * 64)
            reads.assert_called_once_with(manifest, _input.MIB)
        for args in (("--expect-evidence-sha256", "a" * 64),
                     ("--expect-evidence-sha256", "bad", "--pin", pin)):
            invalid = cli("verify", manifest, "--root", self.root, *args)
            self.assertEqual(set(invalid), {"error", "exit_code"})
            self.assertEqual(invalid["exit_code"], 2)

    def test_receipt_marks_missing_and_unavailable_without_partial_digest(self):
        manifest = self.write({"schema": "ae.verify.v1", "checks": [
            self.rule(),
            self.rule(file="absent.json", id="missing"),
            self.rule(file="folder.json", id="not-regular"),
        ]})
        self.write({"answer": [True]}, "record.json")
        (self.root / "folder.json").mkdir()
        result = cli("verify", manifest, "--root", self.root, "--evidence-digest")
        self.assertEqual(result["exit_code"], 2)
        self.assertEqual(result["evidence"], {
            "scheme": "ae.verify.artifacts.v1", "coverage": "partial", "sha256": None,
            "expected": 3, "read": 1, "not_found": 1, "unavailable": 1,
        })
        self.assertNotIn("absent.json", json.dumps(result))
        self.assertNotIn("folder.json", json.dumps(result))
        self.assertNotIn(json.dumps(str(self.root))[1:-1], json.dumps(result))
        missing_root = self.root / "absent-root"
        result = cli("verify", manifest, "--root", missing_root, "--evidence-digest")
        self.assertEqual(result["exit_code"], 2)
        self.assertEqual(result["evidence"], {
            "scheme": "ae.verify.artifacts.v1", "coverage": "none", "sha256": None,
            "expected": 3, "read": 0, "not_found": 0, "unavailable": 3,
        })

    def test_receipt_respects_byte_limits_and_does_not_replace_verdict(self):
        a = self.write("good", "a.bin")
        b = self.write("bad", "b.bin")
        manifest = self.write({"schema": "ae.verify.v1", "checks": [
            {"file": a.name, "id": "a", "sha256": sha256(b"good").hexdigest()},
            {"file": b.name, "id": "b", "sha256": sha256(b"ok").hexdigest()},
        ]})
        with patch("agent_extensions.evidence.verification._MAX_TOTAL", 4):
            partial = verify(manifest, self.root, evidence_digest=True)
        self.assertEqual((partial["verdict"], partial["exit_code"]), ("unknown", 2))
        self.assertEqual(partial["evidence"], {
            "scheme": "ae.verify.artifacts.v1", "coverage": "partial", "sha256": None,
            "expected": 2, "read": 1, "not_found": 0, "unavailable": 1,
        })
        full = verify(manifest, self.root, evidence_digest=True)
        self.assertEqual((full["verdict"], full["exit_code"]), ("fail", 1))
        self.assertEqual(full["evidence"]["coverage"], "complete")
        self.assertEqual(len(full["evidence"]["sha256"]), 64)

    def test_rejected_root_is_unknown_and_only_manifest_is_opened(self):
        manifest = self.write({"schema": "ae.verify.v1", "checks": [self.rule()]})
        with (
            patch.object(_input, "windows_path_ok", side_effect=lambda path: path == manifest),
            patch.object(_input, "_read_at", wraps=_input._read_at) as reading,
        ):
            result = verify(manifest, self.root)
        self.assertEqual((result["verdict"], result["exit_code"]), ("unknown", 2))
        self.assertEqual(result["checks"][0]["reason"], "unavailable_or_unsafe")
        reading.assert_called_once_with(manifest, _input.MIB, None, False)

    def test_bad_pin_fails_before_readback(self):
        result = cli("verify", EXAMPLES / "manifest.json", "--root", self.root, "--pin", "e" * 64)
        self.assertEqual(result["exit_code"], 2)
        self.assertNotIn("checks", result)

    def test_missing_and_mismatch_are_distinct(self):
        self.assertEqual(self.evaluate(self.rule())["verdict"], "unknown")
        self.write({"answer": [1]}, "record.json")  # 1 == True in Python, not here.
        result = self.evaluate(self.rule(), self.rule(id="other", file="missing.json"))
        self.assertEqual([c["verdict"] for c in result["checks"]], ["fail", "unknown"])
        self.assertEqual(result["exit_code"], 1)

    def test_sha_in_addition_to_readback(self):
        artifact = self.write({"answer": [True]}, "record.json")
        rule = self.rule(sha256=sha256(artifact.read_bytes()).hexdigest())
        self.assertEqual(self.evaluate(rule)["verdict"], "pass")
        self.write({"answer": [True], "other": 2}, "record.json")
        self.assertEqual(self.evaluate(rule)["checks"][0]["reason"], "digest_mismatch")

    def test_decimal_is_not_rounded_into_equality(self):
        self.write('{"answer":[0.10000000000000001]}', "record.json")
        self.assertEqual(self.evaluate(self.rule(equals=0.1))["verdict"], "fail")

    def test_pinned_number_range_rejects_false_completion_then_accepts_correction(self):
        artifacts = self.root / "artifacts"
        artifacts.mkdir()
        path = artifacts / "metrics.json"
        manifest = self.write({"schema": "ae.verify.v1", "checks": [
            {"id": "state", "file": "metrics.json", "at": ["claimed_complete"], "equals": True},
            {"id": "failure-budget", "file": "metrics.json", "at": ["metrics", "failure_rate"],
             "number_range": {"min": 0, "max": 0.05}},
        ]})
        pin = sha256(manifest.read_bytes()).hexdigest()
        args = ("verify", manifest, "--root", artifacts, "--pin", pin, "--evidence-digest")
        path.write_bytes(b'{"claimed_complete":true,"metrics":{"failure_rate":0.050000000000000001},'
                         b'"private":"do-not-print"}')
        rejected = cli(*args)
        self.assertTrue(rejected["manifest_pinned"])
        self.assertEqual((rejected["verdict"], rejected["exit_code"]), ("fail", 1))
        self.assertEqual(rejected["checks"], [
            {"id": "state", "verdict": "pass", "reason": "matched"},
            {"id": "failure-budget", "verdict": "fail", "reason": "number_above_max"},
        ])
        report = json.dumps(rejected)
        for private_value in ("do-not-print", "0.050000000000000001", "failure_rate",
                              "metrics.json", str(artifacts)):
            self.assertNotIn(private_value, report)
        path.write_bytes(b'{"claimed_complete":true,"metrics":{"failure_rate":5e-2}}')
        corrected = cli(*args)
        self.assertEqual((corrected["verdict"], corrected["exit_code"]), ("pass", 0))
        self.assertEqual(corrected["manifest_sha256"], rejected["manifest_sha256"])
        self.assertNotEqual(corrected["evidence"]["sha256"], rejected["evidence"]["sha256"])
        path.unlink()
        unavailable = cli(*args)
        self.assertEqual((unavailable["verdict"], unavailable["exit_code"]), ("unknown", 2))

    def test_number_range_accepts_exact_endpoints_and_one_sided_bounds(self):
        for raw, bounds, verdict, reason in [
            ("2.0", {"min": 2}, "pass", "matched"),
            ("2", {"max": 2.0}, "pass", "matched"),
            ("1", {"min": 2}, "fail", "number_below_min"),
            ("3", {"max": 2}, "fail", "number_above_max"),
            ("true", {"min": 0, "max": 2}, "fail", "not_number"),
            ('"1"', {"min": 0}, "fail", "not_number"),
            ("null", {"min": 0}, "fail", "not_number"),
            ("[]", {"min": 0}, "fail", "not_number"),
            ("{}", {"min": 0}, "fail", "not_number"),
            ("Infinity", {"min": 0}, "fail", "invalid_json"),
        ]:
            with self.subTest(raw=raw, bounds=bounds):
                self.write(raw, "record.json")
                rule = {"id": "range", "file": "record.json", "at": [], "number_range": bounds}
                self.assertEqual(self.evaluate(rule)["checks"], [
                    {"id": "range", "verdict": verdict, "reason": reason},
                ])

    def test_bad_number_ranges_fail_before_reading_any_artifacts(self):
        malformed = ({}, [], None, True, {"min": True}, {"max": "1"}, {"min": []},
                     {"min": 2, "max": 1}, {"min": 1, "exclusive": True})
        for bounds in malformed:
            with self.subTest(bounds=bounds):
                rule = {"id": "range", "file": "record.json", "at": [], "number_range": bounds}
                with (patch("agent_extensions.evidence.verification.read_file",
                            wraps=_input.read_file) as reads, self.assertRaises(_input.InputError)):
                    self.evaluate(self.rule(), rule)
                self.assertEqual(reads.call_count, 1)  # manifest only
        with self.assertRaises(_input.InputError):
            self.evaluate({"id": "range", "file": "record.json", "at": [],
                           "number_range": {"min": 0}, "equals": 1})

    def test_invalid_or_missing_readback_never_passes(self):
        for raw in ['{"answer":[true],"answer":[true]}', "{}", '{"answer":[NaN]}',
                    "null", "[]", "[" * 2000 + "]" * 2000]:
            with self.subTest(raw=raw[:30]):
                self.write(raw, "record.json")
                self.assertEqual(self.evaluate(self.rule())["verdict"], "fail")

    def test_unsafe_paths_and_unknown_operators_rejected(self):
        for rule in [self.rule(file=f) for f in ("../r", "a/b", "a\\b", ".env", "/tmp/out", "C:x")] + [
            self.rule(command="untrusted"), self.rule(at=[False]), self.rule(at=[-1]),
            self.rule(at=["key"], equals={}), self.rule(id=""),
        ]:
            with self.subTest(rule=rule), self.assertRaises(ValueError):
                self.evaluate(rule)
        with self.assertRaises(ValueError):
            self.evaluate()
        with self.assertRaises(ValueError):
            self.evaluate(self.rule(), self.rule())

    def test_symlinks_and_hardlinks_are_not_read(self):
        target = self.write({"answer": [True]}, "outside")
        alias = self.root / "record.json"
        try:
            alias.symlink_to(target)
            (self.root / "alias").hardlink_to(target)
        except (OSError, NotImplementedError):
            self.skipTest("links unavailable on test volume")
        self.assertEqual(self.evaluate(self.rule())["verdict"], "unknown")
        self.assertEqual(self.evaluate(self.rule(file="alias"))["verdict"], "unknown")

    @unittest.skipUnless(hasattr(os, "mkfifo"), "requires FIFO support")
    def test_fifo_fails_closed(self):
        os.mkfifo(self.root / "record.json")
        self.assertEqual(self.evaluate(self.rule())["verdict"], "unknown")

    def test_oversized_json_artifact_is_unknown(self):
        self.write(" " * (1 << 20) + '{"answer":[true]}', "record.json")
        self.assertEqual(self.evaluate(self.rule())["checks"][0]["reason"], "json_limit")

    def test_error_and_result_do_not_echo_artifact_payload(self):
        self.write({"answer": ["do-not-print"]}, "record.json")
        self.assertNotIn("do-not-print", json.dumps(self.evaluate(self.rule())))
        outcome = cli("verify", self.write('{"do-not-print":invalid}'), "--root", self.root)
        self.assertNotIn("do-not-print", json.dumps(outcome))
        self.assertEqual(outcome["exit_code"], 2)


class UsageTests(TempCase):
    def events(self, fmt):
        return [json.loads(line) for line in (EXAMPLES / f"{fmt}.jsonl").read_text(
            encoding="utf-8"
        ).splitlines()]

    def summary(self, fmt, rows, **kwargs):
        return usage(self.write("\n".join(json.dumps(row) for row in rows)), fmt, **kwargs)

    def test_provider_arithmetic_fixtures_and_no_billing_inference(self):
        for fmt in ("codex", "claude-code", "opencode"):
            with self.subTest(fmt=fmt):
                report = cli("usage", EXAMPLES / f"{fmt}.jsonl", "--format", fmt,
                             "--token-budget", "44", "--elapsed-ms", "4000")
                self.assertEqual(report["observed_tokens"]["total"], 44)
                self.assertEqual(report["observed_tokens"]["input"], 35)
                self.assertEqual(report["observed_tokens"]["output"], 9)
                self.assertEqual(report["observed_tokens_per_hour"], 39600)
                self.assertEqual(report["budget"], "within_observed")
                self.assertIsNone(report["billing_usd"])
                self.assertNotIn("Synthetic", json.dumps(report))

    def public_usage_cli(self, path, fmt, budget, *, explain=False):
        state = self.root / "unused-state"
        argv = [sys.executable, "-B", "-m", "agent_extensions", "--state-dir", str(state),
                "usage", str(path), "--format", fmt, "--token-budget", str(budget)]
        if explain:
            argv.append("--explain-scope")
        result = subprocess.run(
            argv, cwd=self.root, env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
            stdin=subprocess.DEVNULL, capture_output=True, text=True, check=False, timeout=10,
        )
        self.assertFalse(state.exists())
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.returncode, json.loads(result.stdout)["exit_code"])
        return result.stdout

    def test_explain_scope_labels_three_formats_without_changing_legacy_output(self):
        for fmt, token_scope, cost_scope in (
            ("codex", "codex_completed_turn_usage", "not_reported"),
            ("claude-code", "claude_code_main_agent_loop",
             "claude_code_pipeline_estimate_may_include_restored_session_totals"),
            ("opencode", "opencode_selected_session_finished_steps",
             "opencode_sum_of_reported_selected_session_step_costs"),
        ):
            with self.subTest(fmt=fmt):
                path = EXAMPLES / f"{fmt}.jsonl"
                prior_report = usage(path, fmt, 44)
                prior_stdout = json.dumps(prior_report, allow_nan=False) + "\n"
                self.assertEqual(self.public_usage_cli(path, fmt, 44), prior_stdout)
                detail = json.loads(self.public_usage_cli(path, fmt, 44, explain=True))
                self.assertEqual(detail.pop("scope"), {
                    "observed_tokens": token_scope,
                    "budget": "retrospective_threshold_on_observed_tokens_only",
                    "coverage": "recognized_usage_in_supplied_export",
                    "observed_tokens_per_hour": "observed_tokens_per_elapsed_hour",
                    "reported_cost_usd": cost_scope,
                    "billing_usd": "unknown",
                })
                self.assertEqual(detail, prior_report)

    def test_scope_separates_claude_main_tokens_and_potentially_restored_estimate(self):
        rows = self.events("claude-code")
        root = {"inputTokens": 18, "outputTokens": 9, "cacheReadInputTokens": 15,
                "cacheCreationInputTokens": 2}
        worker = {"inputTokens": 40, "outputTokens": 13, "cacheReadInputTokens": 10,
                  "cacheCreationInputTokens": 3}
        cases = [
            ({"fixture-private-main": root, "fixture-private-worker": worker}, 110,
             0.0003, "0.0003"),
            ({"fixture-private-main": {key: 2 * n for key, n in root.items()},
               "fixture-private-worker": worker}, 154, 0.0004, "0.0004"),
        ]
        for ledger, ledger_total, estimate, expected_estimate in cases:
            with self.subTest(ledger_total=ledger_total):
                self.assertEqual(sum(sum(model.values()) for model in ledger.values()), ledger_total)
                result = dict(rows[-1], modelUsage=ledger, total_cost_usd=estimate)
                path = self.write("\n".join(map(json.dumps, [*rows[:-1], result])))
                raw = self.public_usage_cli(path, "claude-code", 70, explain=True)
                report = json.loads(raw)
                self.assertEqual(report["exit_code"], 0)
                self.assertEqual(report["budget"], "within_observed")
                self.assertEqual(report["observed_tokens"]["total"], 44)
                self.assertEqual(report["reported_cost_usd"], expected_estimate)
                self.assertIsNone(report["billing_usd"])
                self.assertEqual(report["scope"]["observed_tokens"], "claude_code_main_agent_loop")
                self.assertEqual(
                    report["scope"]["reported_cost_usd"],
                    "claude_code_pipeline_estimate_may_include_restored_session_totals",
                )
                self.assertNotIn("fixture-private-", raw)
                self.assertNotIn("modelUsage", raw)

    def test_scope_distinguishes_absent_cost_and_does_not_fill_in_incomplete_usage(self):
        for fmt, partial_cost, partial_scope in (
            ("claude-code", None, "not_reported"),
            ("opencode", "0.00002", "opencode_sum_of_reported_selected_session_step_costs"),
        ):
            with self.subTest(fmt=fmt):
                rows = self.events(fmt)[:-1]
                path = self.write("\n".join(map(json.dumps, rows)))
                report = json.loads(self.public_usage_cli(path, fmt, 100, explain=True))
                self.assertEqual(report["exit_code"], 2)
                self.assertEqual(report["budget"], "unknown")
                self.assertEqual(report["reported_cost_usd"], partial_cost)
                self.assertEqual(report.pop("scope")["reported_cost_usd"], partial_scope)
                self.assertEqual(report, usage(path, fmt, 100))
        rows = self.events("opencode")
        del rows[-1]["part"]["cost"]
        path = self.write("\n".join(map(json.dumps, rows)))
        report = json.loads(self.public_usage_cli(path, "opencode", 100, explain=True))
        self.assertEqual(report["exit_code"], 0)
        self.assertIsNone(report["reported_cost_usd"])
        self.assertEqual(report.pop("scope")["reported_cost_usd"], "not_reported")
        self.assertEqual(report, usage(path, "opencode", 100))

    def test_codex_subsets_not_additive(self):
        events = self.events("codex")
        result = self.summary("codex", events, token_budget=43)
        self.assertEqual(result["exit_code"], 1)
        self.assertIsNone(result["reported_cost_usd"])
        self.assertIsNone(result["observed_tokens_per_hour"])
        events[-1]["usage"]["cached_input_tokens"] = 36
        with self.assertRaises(ValueError):
            self.summary("codex", events)

    def test_claude_cumulative_snapshots_not_summed(self):
        header, partial, final = self.events("claude-code")
        result = self.summary("claude-code", [header, partial, partial, final])
        self.assertEqual(result["usage_records"], 1)
        self.assertEqual(result["observed_tokens"]["total"], 44)
        self.assertEqual(result["reported_cost_usd"], "0.0001")
        self.assertEqual(result["elapsed_source"], "result")
        del final["usage"]["cache_creation_input_tokens"]
        with self.assertRaises(ValueError):
            self.summary("claude-code", [final])

    def test_opencode_steps_add_and_missing_price_is_not_zero(self):
        rows = self.events("opencode")
        report = self.summary("opencode", rows)
        self.assertEqual(report["usage_records"], 2)
        self.assertEqual(report["observed_tokens"]["reasoning"], 3)
        self.assertEqual(float(report["reported_cost_usd"]), 0.0001)
        del rows[1]["part"]["cost"]
        self.assertIsNone(self.summary("opencode", rows)["reported_cost_usd"])

    def test_repeated_terminal_or_step_cannot_inflate_totals(self):
        for fmt in ("codex", "claude-code", "opencode"):
            rows = self.events(fmt)
            with self.subTest(fmt=fmt), self.assertRaises(ValueError):
                self.summary(fmt, rows + [rows[-1]])

    def test_repeated_opencode_message_different_event_id(self):
        rows = self.events("opencode")
        replay = copy.deepcopy(rows[1])
        replay["part"]["id"] = "new-id"
        with self.assertRaises(ValueError):
            self.summary("opencode", rows[:2] + [replay] + rows[2:])

    def test_opencode_final_stop_cannot_be_counted_twice(self):
        rows = self.events("opencode")
        second = copy.deepcopy(rows[-1])
        second["part"].update(id="p5", messageID="m3")
        with self.assertRaises(ValueError):
            self.summary("opencode", rows + [second])

    def test_malformed_budget_and_missing_invocation_boundary(self):
        rows = self.events("claude-code")
        with self.assertRaises(ValueError):
            self.summary("claude-code", rows, token_budget=-1)
        with self.assertRaises(ValueError):
            self.summary("claude-code", rows, elapsed_ms=0)
        with self.assertRaises(ValueError):
            self.summary("claude-code", rows[:1] + rows)

    def test_known_events_after_completion_are_not_silently_accepted(self):
        for fmt in ("codex", "claude-code"):
            rows = self.events(fmt)
            report = self.summary(fmt, rows + [rows[-2]])
            self.assertEqual(report["exit_code"], 2)

    def test_failed_truncated_or_unknown_events_never_claim_coverage(self):
        for fmt in ("codex", "opencode", "claude-code"):
            rows = self.events(fmt)
            for variant in [[], rows[:-1], rows + [{"type": "new"}], rows + [{"type": "error"}]]:
                with self.subTest(fmt=fmt, size=len(variant)):
                    report = self.summary(fmt, variant, token_budget=500)
                    self.assertEqual(report["exit_code"], 2)
                    self.assertEqual(report["budget"], "unknown")
                    self.assertIsNone(report["observed_tokens_per_hour"])

    def test_invalid_counts_and_private_data_are_not_echoed(self):
        rows = self.events("codex")
        for invalid in [-1, True, 1.0, "do-not-print", 2**53]:
            rows[-1]["usage"]["input_tokens"] = invalid
            with self.assertRaisesRegex(ValueError, "invalid count"):
                self.summary("codex", rows)
        result = cli("usage", self.write('{"type":"do-not-print","type":"secret"}'),
                     "--format", "codex")
        self.assertNotIn("do-not-print", json.dumps(result))
        self.assertNotIn("secret", json.dumps(result))
        self.assertEqual(result["exit_code"], 2)


class DetectionTests(TempCase):
    @classmethod
    def setUpClass(cls):
        temp = TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.demo = Path(temp.name) / "demo"
        subprocess.run([sys.executable, "-B", EXAMPLES / "make_fixture.py", cls.demo],
                       check=True, timeout=10)
        cls.plan = cls.demo / "plan.json"
        cls.before = cli("benchmark", cls.plan, "--run", "a", "--root", cls.demo / "before",
                         "--recorded-at", "2026-01-01T00:00:00Z")
        cls.after = cli("benchmark", cls.plan, "--run", "b", "--root", cls.demo / "after",
                        "--recorded-at", "2026-01-02T00:00:00Z")

    def test_end_to_end_injected_regression(self):
        self.assertEqual((self.before["exit_code"], self.after["exit_code"]), (0, 1))
        a, b = self.write(self.before, "a.json"), self.write(self.after, "b.json")
        result = cli("detect", a, b)
        self.assertEqual(result, detect(a, b))
        self.assertEqual(result["verdict"], "observed_regression")
        self.assertEqual(result["cause"], "unknown")
        self.assertEqual(result["kind"], "fixture")
        self.assertEqual((result["losses"], result["gains"], result["ties"]), (8, 0, 4))
        self.assertAlmostEqual(result["pass_rate_delta"], -8 / 36)
        self.assertEqual(result["p_two_sided"], 2 / 2**8)
        self.assertEqual(result["loss_share_ci95"][1], 1)
        self.assertEqual(result["exit_code"], 1)

    def test_planned_family_changes_only_alert_threshold_not_observed_result(self):
        a, b = self.write(self.before, "before.json"), self.write(self.after, "after.json")
        base = detect(a, b)
        self.assertEqual(base, cli("detect", a, b, "--planned-comparisons", "1"))
        report = cli("detect", a, b, "--planned-comparisons", "10")
        self.assertEqual(report, detect(a, b, planned_comparisons=10))
        self.assertEqual(report["planned_family"]["planned_comparisons"], 10)
        self.assertEqual(report["alpha"], 0.005)
        self.assertEqual(report["minimum_non_tied_for_alpha"], 9)
        self.assertEqual((report["verdict"], report["exit_code"]), ("no_signal", 0))
        for key in ("p_two_sided", "pass_rate_delta", "loss_share_ci95", "paired_timing"):
            self.assertEqual(report[key], base[key])

    def test_invalid_planned_comparisons_fail_before_reading(self):
        with patch("agent_extensions.evidence.detection.read_file", side_effect=AssertionError):
            for size in (0, -1, 1001, True, 10.0, "10"):
                with self.subTest(size=size), self.assertRaises(ValueError):
                    detect(Path("baseline"), Path("candidate"), planned_comparisons=size)

    def test_predeclared_family_can_still_alert_with_enough_matching_tasks(self):
        before = self.before["report"]
        after = copy.deepcopy(self.after["report"])
        for case in after["cases"][:9]:
            case["trials"][0]["status"] = "fail"
        result = compare(before, after, planned_comparisons=10)
        self.assertEqual(result["p_two_sided"], 2 / 2**9)
        self.assertEqual(result["verdict"], "observed_regression")

    def test_family_distinguishes_missing_data_small_suites_and_many_ties(self):
        before = copy.deepcopy(self.before["report"])
        after = copy.deepcopy(self.after["report"])
        self.assertEqual(compare(before, after, planned_comparisons=10)["verdict"], "no_signal")
        before["cases"], after["cases"] = before["cases"][:8], after["cases"][:8]
        self.assertEqual(compare(before, after, planned_comparisons=10)["verdict"],
                         "insufficient_tasks")
        after["cases"][0]["trials"][0]["status"] = "unknown"
        self.assertEqual(compare(before, after, planned_comparisons=10)["verdict"], "incomplete")

    def test_repeated_trials_not_independent_tasks(self):
        a, b = copy.deepcopy(self.before["report"]), copy.deepcopy(self.after["report"])
        for report in (a, b):
            report["cases"] = report["cases"][:1]
            report["repetitions"] = 90
            report["cases"][0]["trials"] *= 30
        result = compare(a, b)
        self.assertEqual(result["verdict"], "insufficient_tasks")
        self.assertEqual(result["p_two_sided"], 1)

    def test_identical_outcomes_not_equivalence(self):
        a, b = self.before["report"], copy.deepcopy(self.after["report"])
        b["cases"] = a["cases"][::-1]
        result = compare(a, b)
        self.assertEqual(result["verdict"], "no_signal")
        self.assertEqual(result["ties"], 12)
        self.assertIsNone(result["p_two_sided"])

    def test_missing_or_rate_limited_is_not_zero(self):
        a, b = self.before["report"], copy.deepcopy(self.after["report"])
        for special in ["unknown", "limited"]:
            b["cases"][0]["trials"][0]["status"] = special
            result = compare(a, b)
            self.assertEqual(result["verdict"], "incomplete")
            self.assertIsNone(result["candidate"]["pass_rate"])
            self.assertNotIn("p_two_sided", result)
        b["cases"][0]["trials"].pop()
        with self.assertRaises(ValueError):
            compare(a, b)

    def test_all_settings_are_matched(self):
        a = self.before["report"]
        for key in a["settings"]:
            b = copy.deepcopy(self.after["report"])
            b["settings"][key] = "0" * 64 if key.endswith("_sha256") else "other"
            with self.subTest(key=key):
                result = compare(a, b)
                self.assertEqual(result["verdict"], "incomparable")
                self.assertEqual(result["mismatches"], [key])
                self.assertNotIn("p_two_sided", result)

    def test_prompt_context_or_case_identity_mismatch(self):
        a = self.before["report"]
        for key in ("prompt_sha256", "context_sha256", "id"):
            b = copy.deepcopy(self.after["report"])
            b["cases"][0][key] = "c" * 64
            self.assertEqual(compare(a, b)["exit_code"], 2)
        b["cases"][0] = b["cases"][1]
        with self.assertRaises(ValueError):
            compare(a, b)

    def test_wrong_order_unpinned_or_mixed_provenance(self):
        a, b = copy.deepcopy(self.before["report"]), copy.deepcopy(self.after["report"])
        self.assertEqual(compare(b, a)["verdict"], "incomparable")
        b["kind"] = "measurement"
        self.assertEqual(compare(a, b)["kind"], "mixed")
        b["kind"] = "fixture"
        a["settings"]["model_version"] = b["settings"]["model_version"] = "latest"
        self.assertEqual(compare(a, b)["mismatches"], ["unpinned_model_version"])

    def test_explicit_floating_selectors_are_not_pinned_snapshots(self):
        for alias in ("example-latest", "provider/model:latest", "model@LATEST", "sdk/default",
                      "provider.current", "name_rolling", "auto", "floating", "unpinned"):
            with self.subTest(alias=alias):
                a, b = copy.deepcopy(self.before["report"]), copy.deepcopy(self.after["report"])
                a["settings"]["model_version"] = b["settings"]["model_version"] = alias
                report = compare(a, b)
                self.assertEqual(report["mismatches"], ["unpinned_model_version"])
                self.assertEqual(report["exit_code"], 2)
                self.assertNotIn("p_two_sided", report)
        a["settings"]["model_version"] = b["settings"]["model_version"] = "stable-model-2026-01"
        self.assertEqual(compare(a, b)["verdict"], "observed_regression")
        a["settings"]["model"] = b["settings"]["model"] = "vendor:latest"
        self.assertEqual(compare(a, b)["mismatches"], ["unpinned_model_version"])

    def test_capture_digest_relation_preserves_verdict_and_reads_only_selected_reports(self):
        left = self.write(self.before, "before.json")
        repeated = benchmark(self.plan, self.demo / "before", "repeated", "2026-01-02T00:00:00Z")
        right = self.write(repeated, "repeated.json")
        before = cli("detect", left, right)
        self.assertNotIn("reported_capture_digest_relation", before)
        self.assertEqual(before["verdict"], "no_signal")
        self.assertNotEqual(before["baseline_sha256"], before["candidate_sha256"])
        with patch("agent_extensions.evidence.detection.read_file", wraps=_input.read_file) as reads:
            report = detect(left, right, capture_digest_relation=True)
        self.assertEqual([call.args[0] for call in reads.call_args_list], [left, right])
        self.assertEqual(report, cli("detect", left, right, "--capture-digest-relation"))
        self.assertNotIn(repeated["evidence_sha256"], json.dumps(report))
        self.assertEqual(report.pop("reported_capture_digest_relation"), "same")
        self.assertEqual(report, before)

        duplicate = cli("detect", left, left, "--capture-digest-relation")
        self.assertEqual(duplicate["reported_capture_digest_relation"], "same")
        self.assertEqual((duplicate["exit_code"], duplicate["verdict"]), (2, "incomparable"))
        self.assertEqual(duplicate["mismatches"], ["run_order"])
        changed = self.write(self.after, "losses.json")
        different = cli("detect", left, changed, "--capture-digest-relation")
        self.assertEqual(different.pop("reported_capture_digest_relation"), "different")
        self.assertEqual(different, cli("detect", left, changed))
        self.assertEqual(different["verdict"], "observed_regression")

    def test_capture_digest_relation_unknown_for_other_suite_raw_and_incomplete(self):
        left = self.write(self.before, "before.json")
        bare = self.write(self.after["report"], "raw.json")
        for lhs, rhs in ((left, bare), (self.write(self.before["report"], "left-raw.json"), bare)):
            result = cli("detect", lhs, rhs, "--capture-digest-relation")
            self.assertEqual(result.pop("reported_capture_digest_relation"), "unknown")
            self.assertEqual(result, cli("detect", lhs, rhs))

        plan_variant = self.root / "plan-whitespace.json"
        plan_variant.write_bytes(self.plan.read_bytes() + b"\n")
        slightly_different = benchmark(plan_variant, self.demo / "before", "other-plan",
                                       "2026-01-02T00:00:00Z")
        self.assertEqual(slightly_different["evidence_sha256"], self.before["evidence_sha256"])
        result = cli("detect", left, self.write(slightly_different), "--capture-digest-relation")
        self.assertEqual(result["reported_capture_digest_relation"], "unknown")
        self.assertEqual(result["mismatches"], ["suite_sha256"])

        empty = self.root / "empty"
        mostly_present = self.root / "mostly-present"
        empty.mkdir()
        mostly_present.mkdir()
        for existing in (self.demo / "before").iterdir():
            if existing.name != "sum-0.1.json":
                (mostly_present / existing.name).write_bytes(existing.read_bytes())
        empty_a = benchmark(self.plan, empty, "missing-a", "2026-01-01T00:00:00Z")
        empty_b = benchmark(self.plan, empty, "missing-b", "2026-01-02T00:00:00Z")
        one_missing = benchmark(self.plan, mostly_present, "partial", "2026-01-02T00:00:00Z")
        self.assertEqual(empty_a["evidence_sha256"], empty_b["evidence_sha256"])
        self.assertEqual((empty_b["counts"]["unknown"], one_missing["counts"]["unknown"]), (36, 1))
        for lhs, rhs in ((self.write(empty_a, "empty-a.json"), self.write(empty_b, "empty-b.json")),
                         (left, self.write(one_missing, "partial.json"))):
            result = cli("detect", lhs, rhs, "--capture-digest-relation")
            self.assertEqual(result.pop("reported_capture_digest_relation"), "unknown")
            self.assertEqual(result, cli("detect", lhs, rhs))
            self.assertEqual((result["exit_code"], result["verdict"]), (2, "incomplete"))

    def test_capture_digest_relation_does_not_accept_zero_tasks_or_malformed_summary(self):
        left = self.write(self.before, "before.json")
        empty = copy.deepcopy(self.after)
        empty["report"]["cases"] = []
        empty.update(counts={"pass": 0, "fail": 0, "unknown": 0}, exit_code=0)
        contradicted = {**self.after, "counts": self.before["counts"], "exit_code": 0}
        wrong_digest = {**self.after, "evidence_sha256": "not-a-sha256"}
        for report in (empty, contradicted, wrong_digest):
            candidate = self.write(report)
            with self.subTest(report=report):
                result = cli("detect", left, candidate, "--capture-digest-relation")
                self.assertEqual(result["exit_code"], 2)
                self.assertNotIn("reported_capture_digest_relation", result)
                self.assertNotIn("verdict", result)
        with patch("agent_extensions.evidence.detection.read_file", side_effect=AssertionError):
            with self.assertRaises(ValueError):
                detect(left, left, capture_digest_relation="false")

    def test_inconsistent_benchmark_summaries_are_rejected(self):
        left = self.write(self.before, "base.json")
        for field, bad in [
            ("counts", {"pass": 36, "fail": 0, "unknown": 0}),
            ("counts", {"pass": 28, "fail": 8, "unknown": False}),
            ("counts", {"pass": 28, "fail": 8}),
            ("counts", {"pass": 28, "fail": 8, "unknown": 0, "extra": 0}),
            ("exit_code", 0), ("exit_code", True), ("exit_code", 1.0),
            ("plan_pinned", 0), ("evidence_sha256", "untrusted"), ("other", 0),
        ]:
            with self.subTest(field=field, bad=bad):
                changed = {**self.after, field: bad}
                with self.assertRaises(ValueError):
                    detect(left, self.write(changed))
        contradiction = {**self.after, "counts": self.before["counts"], "exit_code": 0}
        reply = cli("detect", left, self.write(contradiction))
        self.assertEqual(reply["exit_code"], 2)
        self.assertNotIn("verdict", reply)
        self.assertNotIn("p_two_sided", reply)

    def test_partial_batch_cannot_suppress_a_missing_outcome(self):
        left, partial = self.write(self.before, "base.json"), copy.deepcopy(self.after)
        partial["report"]["cases"][0]["trials"][0]["status"] = "unknown"
        partial["counts"].update(fail=7, unknown=1)
        with self.assertRaises(ValueError):
            detect(left, self.write(partial))
        partial["exit_code"] = 2
        self.assertEqual(detect(left, self.write(partial))["verdict"], "incomplete")

    def test_five_changed_tasks_cannot_cross_sign_threshold(self):
        a, b = self.before["report"], copy.deepcopy(self.after["report"])
        b["cases"][5:] = a["cases"][5:]
        summary = compare(a, b)
        self.assertEqual((summary["non_tied_tasks"], summary["minimum_non_tied_for_alpha"]), (5, 6))
        self.assertEqual(summary["p_two_sided"], 0.0625)
        self.assertEqual(summary["verdict"], "no_signal")

    def test_rejected_capture_root_keeps_all_trials_unknown(self):
        with (
            patch.object(_input, "windows_path_ok", side_effect=lambda path: path == self.plan),
            patch.object(_input, "_read_at", wraps=_input._read_at) as reading,
        ):
            result = benchmark(self.plan, self.demo / "before", "r", "2026-12-12T00:00:00Z")
        self.assertEqual(result["counts"], {"unknown": 36, "pass": 0, "fail": 0})
        self.assertEqual(result["exit_code"], 2)
        reading.assert_called_once_with(self.plan, _input.MIB, None, False)

    def test_bad_pin_unknown_output_invalid_time(self):
        with self.assertRaises(ValueError):
            benchmark(self.plan, self.root, "r", "2026-12-12T00:00:00Z", "0" * 64)
        with self.assertRaises(ValueError):
            benchmark(self.plan, self.root, "r", "2026-13-31T00:00:00Z")
        result = benchmark(self.plan, self.root, "r", "2026-12-12T00:00:00Z")
        self.assertEqual(result["counts"]["unknown"], 36)
        self.assertEqual(result["exit_code"], 2)

    def test_improvement_and_timing_require_complete_data(self):
        a, b = copy.deepcopy(self.before["report"]), copy.deepcopy(self.after["report"])
        a["cases"], b["cases"] = b["cases"], a["cases"]
        for case in a["cases"]:
            for trial in case["trials"]:
                trial["elapsed_ms"] = 10
        a["cases"][0]["trials"][0]["elapsed_ms"] = None
        verdict = compare(a, b)
        self.assertEqual(verdict["verdict"], "observed_improvement")
        self.assertIsNone(verdict["baseline"]["median_elapsed_ms"])
        self.assertEqual(verdict["loss_share_ci95"][0], 0)

    def test_timing_compares_matched_tasks_not_pooled_medians(self):
        a, b = copy.deepcopy(self.before["report"]), copy.deepcopy(self.after["report"])
        a["cases"], b["cases"] = a["cases"][:3], b["cases"][:3]
        for report, times in ((a, (1, 2, 1000)), (b, (2, 3, 0))):
            for case, elapsed in zip(report["cases"], times):
                for trial in case["trials"]:
                    trial.update(status="pass", elapsed_ms=elapsed)
        b["cases"].reverse()
        result = compare(a, b)
        self.assertEqual(result["baseline"]["median_elapsed_ms"], 2)
        self.assertEqual(result["candidate"]["median_elapsed_ms"], 2)
        paired = result["paired_timing"]
        self.assertEqual((paired["median_task_delta_ms"], paired["slower_tasks"],
                          paired["faster_tasks"], paired["tied_tasks"]), (1, 2, 1, 0))
        self.assertEqual(result["verdict"], "insufficient_tasks")

    def test_paired_timing_excludes_failed_tasks_and_requires_all_eligible_timings(self):
        a, b = copy.deepcopy(self.before["report"]), copy.deepcopy(self.before["report"])
        b.update(run="b", recorded_at="2026-01-02T00:00:00Z")
        a["cases"], b["cases"] = a["cases"][:3], b["cases"][:3]
        for report in (a, b):
            report["repetitions"] = 2
            for case in report["cases"]:
                case["trials"] = [{"status": "pass", "elapsed_ms": 10} for _ in range(2)]
        b["cases"][0]["trials"][0]["elapsed_ms"] = 9
        b["cases"][2]["trials"][1] = {"status": "fail", "elapsed_ms": 1}
        paired = compare(a, b)["paired_timing"]
        self.assertEqual((paired["eligible_tasks"], paired["timed_tasks"],
                          paired["outcome_excluded_tasks"], paired["median_task_delta_ms"]),
                         (2, 2, 1, -0.25))
        a["cases"][0]["trials"][0]["elapsed_ms"] = None
        paired = compare(a, b)["paired_timing"]
        self.assertEqual((paired["timed_tasks"], paired["untimed_eligible_tasks"]), (1, 1))
        self.assertIsNone(paired["median_task_delta_ms"])
        self.assertIsNone(paired["faster_tasks"])
        b["cases"][0]["trials"][0]["status"] = "unknown"
        self.assertNotIn("paired_timing", compare(a, b))

    def test_sign_test_exact_small_null(self):
        # Enumerate every sign-count possibility for up to 16 changing tasks.
        for n in range(1, 17):
            rejected = 0
            for k in range(n + 1):
                test = _sign_test(k, n - k)
                expected = min(1, 2 * sum(math.comb(n, j) for j in range(min(k, n - k) + 1)) / 2**n)
                self.assertEqual(test["p_two_sided"], expected)
                if test["p_two_sided"] < 0.05:
                    rejected += math.comb(n, k)
            self.assertLessEqual(rejected / 2**n, 0.05)
        massive = _sign_test(2048, 0)
        self.assertGreater(massive["p_two_sided"], 0)
        self.assertTrue(massive["p_upper_bound"])
