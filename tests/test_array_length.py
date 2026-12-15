"""A JSON array's actual length is independent of a declared count or prefix."""

import gc
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from weakref import ref

from agent_extensions.evidence import benchmark, verify, verification


class ArrayLengthTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.file = self.root / "report.json"
        self.plan = self.root / "manifest.json"

    def check(self, *rules):
        checks = [{"id": f"c{i}", "file": self.file.name, **r} for i, r in enumerate(rules)]
        self.plan.write_bytes(json.dumps({"schema": "ae.verify.v1", "checks": checks}).encode())
        return verify(self.plan, self.root, sha256(self.plan.read_bytes()).hexdigest())

    def test_prefix_is_not_the_whole_array(self):
        self.file.write_bytes(b'{"count":1,"checks":[true,false]}')
        scalars = ({"at": ["count"], "equals": 1}, {"at": ["checks", 0], "equals": True})
        self.assertEqual(self.check(*scalars)["verdict"], "pass")
        result = self.check(*scalars, {"at": ["checks"], "array_length": 1})
        self.assertEqual(result["verdict"], "fail")
        self.assertEqual(result["checks"][2]["reason"], "array_length_mismatch")

    def test_empty_array_and_nested_nulls(self):
        for value, path, size in [([], [], 0), ({"values": [[None, None]]}, ["values", 0], 2)]:
            self.file.write_bytes(json.dumps(value).encode())
            rule = {"at": path, "array_length": size, "sha256": sha256(self.file.read_bytes()).hexdigest()}
            self.assertEqual(self.check(rule)["verdict"], "pass")
            self.assertEqual(self.check({**rule, "sha256": "e" * 64})["verdict"], "fail")

    def test_present_non_arrays_fail_without_exposing_content(self):
        rule = {"at": ["data"], "array_length": 0}
        for value in [{}, "", "not-for-output", 0, False, None]:
            self.file.write_bytes(json.dumps({"data": value}).encode())
            result = self.check(rule)
            self.assertEqual(result["exit_code"], 1)
            self.assertEqual(result["checks"][0]["reason"], "not_array")
            self.assertNotIn("not-for-output", str(result))
            self.assertEqual(result["checks"][0]["verdict"], "fail")

    def test_missing_artifact_is_unknown_but_missing_path_fails(self):
        rule = {"at": ["data"], "array_length": 0}
        self.assertEqual(self.check(rule)["verdict"], "unknown")
        self.file.write_bytes(b"{}")
        absent = self.check(rule)
        self.assertEqual(absent["exit_code"], 1)
        self.assertEqual(absent["checks"][0]["reason"], "missing_field")
        malformed = self.check(rule, {"file": "no-file.json", "at": [], "array_length": 0})
        self.assertEqual(malformed["exit_code"], 1)
        self.assertEqual([c["verdict"] for c in malformed["checks"]], ["fail", "unknown"])

    def test_exact_keys_and_nonnegative_integer_bound(self):
        rules = [{"array_length": 1}, {"at": [], "array_length": 1, "equals": 1},
                 {"at": [], "array_length": 1, "other": True}]
        for value in [-1, False, True, 0.0, "private", None, [], {}, 524288]:
            rules.append({"at": [], "array_length": value})
        for rule in rules:
            with self.subTest(rule=rule), self.assertRaises(ValueError) as raised:
                self.check(rule)
            self.assertNotIn("private", str(raised.exception))
        # Valid limit still requires actual evidence.
        self.assertEqual(self.check({"at": [], "array_length": 524287})["verdict"], "unknown")

    def test_shared_criterion_patch_in_benchmark(self):
        settings = {"provider": "none", "agent": "test", "model": "fixture",
                    "model_version": "fixture-1", "reasoning": "none"}
        for key in ("tools", "sampler", "harness", "environment", "limits", "grader"):
            settings[key + "_sha256"] = "a" * 64
        plan = {"schema": "ae.benchmark.v1", "kind": "fixture",
                "settings": settings, "repetitions": 3,
                "cases": [{"id": "rows", "prompt_sha256": "a" * 64, "context_sha256": "b" * 64,
                           "criterion": {"at": [], "array_length": 0}}]}
        self.plan.write_bytes(json.dumps(plan).encode())
        for n, raw in enumerate([b"[]", b"[1]", b"{}"], 1):
            (self.root / f"rows.{n}.json").write_bytes(raw)
        report = benchmark(self.plan, self.root, "run", "2026-01-01T00:00:00Z")
        self.assertEqual(report["counts"], {"pass": 1, "fail": 2, "unknown": 0})
        self.assertEqual(report["exit_code"], 1)


class ParseReuseTests(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.inputs = self.root / "outputs"
        self.inputs.mkdir()
        self.spec = self.root / "manifest.json"

    def run_checks(self, *checks):
        manifest = {"schema": "ae.verify.v1", "checks": checks}
        raw = json.dumps(manifest).encode()
        self.spec.write_bytes(raw)
        result = verify(self.spec, self.inputs, sha256(raw).hexdigest())
        self.assertEqual(result["manifest_sha256"], sha256(raw).hexdigest())
        self.assertTrue(result["manifest_pinned"])
        return result

    def test_single_tiny_artifact_and_public_evaluate_api(self):
        data = b"null"
        (self.inputs / "only.json").write_bytes(data)
        check = {"id": "one", "file": "only.json", "at": [], "equals": None}
        with patch.object(verification, "strict_json", wraps=verification.strict_json) as parse:
            report = self.run_checks(check)
        self.assertEqual(report["checks"], [{"id": "one", "verdict": "pass", "reason": "matched"}])
        self.assertEqual(parse.call_count, 2)  # manifest and artifact
        self.assertEqual(verification.evaluate(check, data, sha256(data).hexdigest()),
                         ("pass", "matched"))
        with self.assertRaises(TypeError):
            verification.evaluate(check, data, sha256(data).hexdigest(), readback=lambda: True)

    def test_json_null_is_a_reusable_decode_result(self):
        (self.inputs / "null.json").write_bytes(b"null")
        checks = ({"id": "eq", "file": "null.json", "at": [], "equals": None},
                  {"id": "size", "file": "null.json", "at": [], "array_length": 0})
        with patch.object(verification, "strict_json", wraps=verification.strict_json) as parse:
            report = self.run_checks(*checks)
        self.assertEqual(parse.call_count, 2)
        self.assertEqual([row["reason"] for row in report["checks"]], ["matched", "not_array"])

    def test_64_checks_decode_one_large_bounded_snapshot(self):
        data = json.dumps({"rows": list(range(63)), "padding": "p" * 900_000}).encode()
        self.assertLess(len(data), verification.MIB)
        (self.inputs / "large.json").write_bytes(data)
        checks = [{"id": f"row{i}", "file": "large.json", "at": ["rows", i], "equals": i}
                  for i in range(63)]
        checks += [{"id": "length", "file": "large.json", "at": ["rows"], "array_length": 63,
                    "sha256": sha256(data).hexdigest()}]
        with patch.object(verification, "strict_json", wraps=verification.strict_json) as parse:
            report = self.run_checks(*checks)
        self.assertEqual(report["verdict"], "pass")
        self.assertEqual(len(report["checks"]), 64)
        self.assertEqual(parse.call_count, 2)
        self.assertEqual(parse.call_args_list[-1].args, (data,))

    def test_scope_releases_first_file_and_retains_stable_snapshot(self):
        first = b'{"value":1,"rows":[null]}'
        second = b'{"value":2,"rows":[]}'
        a, b = self.inputs / "a.json", self.inputs / "b.json"
        a.write_bytes(first)
        b.write_bytes(second)
        real_read, real_parse = verification.read_file, verification.strict_json
        references, file_reads = [], []

        class Tracked(dict):
            pass

        def track_parse(raw):
            value = real_parse(raw)
            if raw in (first, second):
                value = Tracked(value)
                references.append(ref(value))
            return value

        def track_read(path, limit, *, root=None):
            if root is not None:
                file_reads.append(path.name)
                if path.name == "b.json":
                    # No first-file decoded object survives into the next read.
                    gc.collect()
                    self.assertEqual(len(references), 1)
                    self.assertIsNone(references[0]())
            buf = real_read(path, limit, root=root)
            if root is not None and path.name == "a.json":
                a.write_bytes(b'{"value":-1,"rows":[]}')
            return buf

        checks = ({"id": "a1", "file": a.name, "at": ["value"], "equals": 1},
                  {"id": "b1", "file": b.name, "at": ["value"], "equals": 2},
                  {"id": "a2", "file": a.name, "at": ["rows"], "array_length": 1,
                   "sha256": sha256(first).hexdigest()},
                  {"id": "b2", "file": b.name, "at": ["rows"], "array_length": 0})
        with (patch.object(verification, "read_file", side_effect=track_read),
              patch.object(verification, "strict_json", side_effect=track_parse)):
            report = self.run_checks(*checks)
        self.assertEqual(file_reads, ["a.json", "b.json"])
        self.assertEqual(report["verdict"], "pass")
        self.assertEqual([row["id"] for row in report["checks"]], ["a1", "b1", "a2", "b2"])
        self.assertNotEqual(a.read_bytes(), first)
        gc.collect()
        self.assertEqual(len(references), 2)
        self.assertTrue(all(reference() is None for reference in references))

    def test_no_parse_for_hash_only_or_digest_rejected_checks(self):
        data = b"not JSON"
        (self.inputs / "opaque.bin").write_bytes(data)
        checks = ({"id": "bytes", "file": "opaque.bin", "sha256": sha256(data).hexdigest()},
                  {"id": "both", "file": "opaque.bin", "sha256": "e" * 64, "at": [], "equals": 0})
        with patch.object(verification, "strict_json", wraps=verification.strict_json) as parse:
            report = self.run_checks(*checks)
        self.assertEqual(parse.call_count, 1)
        self.assertEqual([row["reason"] for row in report["checks"]], ["matched", "digest_mismatch"])

    def test_mixed_invalid_missing_and_size_limits_preserve_order_and_reasons(self):
        broken = b'{"a":1,"a":2}'
        (self.inputs / "broken.json").write_bytes(broken)
        (self.inputs / "large.json").write_bytes(b" " * (verification.MIB + 1))
        (self.inputs / "valid.json").write_bytes(b'{"n":null,"v":true}')
        checks = [
            {"id": ident, "file": file, "at": path, "equals": expected, **extra}
            for ident, file, path, expected, extra in (
                ("invalid", "broken.json", ["a"], 1, {}),
                ("missing", "missing.json", [], 1, {}),
                ("wrong_hash", "broken.json", [], 1, {"sha256": "e" * 64}),
                ("large", "large.json", [], 1, {}),
                ("second_invalid", "broken.json", ["b"], None, {}),
                ("valid", "valid.json", ["n"], None, {}),
                ("wrong_type", "valid.json", ["v"], 1, {}),
            )
        ]
        with patch.object(verification, "strict_json", wraps=verification.strict_json) as parse:
            report = self.run_checks(*checks)
        self.assertEqual(report["exit_code"], 1)
        self.assertEqual([row["id"] for row in report["checks"]], [check["id"] for check in checks])
        self.assertEqual([row["reason"] for row in report["checks"]],
                         ["invalid_json", "unavailable_or_unsafe", "digest_mismatch", "json_limit",
                          "invalid_json", "matched", "value_mismatch"])
        self.assertEqual(parse.call_count, 3)  # manifest, invalid JSON, valid JSON
