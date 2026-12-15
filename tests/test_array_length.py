"""A JSON array's actual length is independent of a declared count or prefix."""

from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from agent_extensions.evidence import benchmark, verify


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
