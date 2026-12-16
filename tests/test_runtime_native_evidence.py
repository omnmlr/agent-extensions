"""Local subprocess fixture measurements, never provider performance."""

import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from agent_extensions.runtime import _native_evidence as evidence
from agent_extensions.runtime._queue import Runtime
from agent_extensions.runtime._store import transaction


_CLI_BOOT = (
    "from pathlib import Path; import sys; "
    "from agent_extensions.runtime import _native_turn; "
    "_native_turn._SYSTEM_CODEX_ROOT=Path(sys.argv.pop(1)); "
    "from agent_extensions.__main__ import main; raise SystemExit(main())"
)
_EXE = r'''
import json, pathlib, sys
assert "private fixture objective, not for reports" in sys.stdin.read()
root = pathlib.Path.cwd()
sid = "11111111-2222-3333-4444-555555555555"
resumed = "resume" in sys.argv
if resumed:
    assert sys.argv[-2] == sid
print(json.dumps({"type":"thread.started", "thread_id":sid}), flush=True)
if (root / "provider-error").exists():
    print(json.dumps({"type":"turn.failed", "error":{"message":"PRIVATE_PROVIDER_ERROR"}}))
    sys.exit(1)
(root / "fixture-output").write_text("known output\n" if resumed else "wrong output\n")
print(json.dumps({"type":"item.completed", "item":{"type":"agent_message","text":"PRIVATE_MESSAGE"}}))
usage = {"input_tokens":70 if resumed else 20,"output_tokens":10 if resumed else 5,
         "cached_input_tokens":2, "reasoning_output_tokens":1, "unknown":99}
print(json.dumps({"type":"turn.completed","usage":usage}))
'''


@unittest.skipUnless(sys.platform == "linux" and hasattr(os, "WNOWAIT"), "Linux fixture subprocesses")
class NativeEvidenceProcessTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.project = root / "private-fixture-project"
        self.project.mkdir()
        (self.project / ".git").mkdir()
        self.state = root / "private-state"
        self.system = root / "system"
        self.system.mkdir()
        self.executable = root / "selected-synthetic-codex"
        self.executable.write_text("#!/usr/bin/env python3\n" + _EXE, encoding="utf-8")
        self.executable.chmod(0o700)
        self.env = dict(os.environ, HOME=str(root), CODEX_HOME=str(root / "private-codex-home"))

    def call(self, *args, code=0):
        result = subprocess.run(
            [sys.executable, "-c", _CLI_BOOT, str(self.system),
             "--state-dir", str(self.state), "runtime", *args],
            cwd=self.project, env=self.env, capture_output=True, text=True, timeout=23,
        )
        self.assertEqual(result.returncode, code, result.stderr + result.stdout)
        return json.loads(result.stdout)

    def task(self, profile):
        path = self.project / "fixture-output"
        path.unlink(missing_ok=True)
        tid = self.call("persist", "private fixture objective, not for reports", "--profile", profile)["task_id"]
        self.call("check", tid, path.name, "--sha256", hashlib.sha256(b"known output\n").hexdigest())
        return tid

    def runner(self, tid, turns, code=0, seconds=9):
        return self.call("agent-run", tid, "--codex", str(self.executable), "--allow-agent",
                         "--require-check", "1", "--max-turns", str(turns), "--max-seconds", str(seconds), code=code)

    def test_two_profiles_measure_actual_cli_process_spacing_without_summing_resumed_counters(self):
        faster = self.task("faster")
        self.assertTrue(self.runner(faster, 2)["verified"])
        paced = "slower" if os.environ.get("AE_FIXTURE_SLOWER") == "1" else "normal"
        other = self.task(paced)
        self.assertTrue(self.runner(other, 2, seconds=18 if paced == "slower" else 9)["verified"])
        report = self.call("agent-evidence", faster, "--against", other)
        a, b = report["cohorts"]
        profiles = {**a["profiles"], **b["profiles"]}
        for profile, sample in profiles.items():
            self.assertEqual(sample["confirmed_local_launches"], 2, profile)
            self.assertEqual(sample["native_turns_completed"], 2, profile)
            self.assertEqual(sample["artifact_gates_verified_at_run"], 1, profile)
            self.assertEqual(sample["turns_with_reported_usage"], 2, profile)
            self.assertEqual(sample["resume_usage_reports_excluded_from_aggregates"], 1, profile)
            self.assertEqual(sample["fresh_session_reported_input_tokens"], 20, profile)
            self.assertEqual(sample["fresh_session_reported_output_tokens"], 5, profile)
            self.assertEqual(sample["same_invocation_inter_turn_gap_seconds"]["samples"], 1, profile)
        floor = 9.90 if paced == "slower" else 1.90
        self.assertGreaterEqual(profiles[paced]["same_invocation_inter_turn_gap_seconds"]["median"], floor)
        for prohibited in (faster, other, "private fixture objective", str(self.project),
                           "11111111-2222-3333-4444-555555555555", "PRIVATE_MESSAGE",
                           "boot_clock_domain", "selected-synthetic-codex"):
            self.assertNotIn(prohibited, json.dumps(report))
        self.assertFalse(report["model_performance_inferred"])
        self.assertFalse(report["cost_estimated"])
        if os.environ.get("AE_PRINT_FIXTURE_PROFILE_RESULTS") == "1":
            print(json.dumps({"evidence_class": "synthetic_local_cli_fixture", "profiles": profiles}))

    def test_report_survives_explicit_resume_and_bounds_window(self):
        tid = self.task("faster")
        self.assertEqual(self.runner(tid, 1, code=1)["outcome"], "turn_limit")
        self.assertTrue(self.runner(tid, 1)["verified"])
        report = self.call("agent-evidence", tid)["cohorts"][0]
        observations = report["observations"]
        self.assertEqual([row["artifact_gate"] for row in observations], ["unmet_at_run", "verified_at_run"])
        self.assertEqual([row["invocation_start"] for row in observations], [True, True])
        self.assertEqual([row["resumed_saved_session"] for row in observations], [False, True])
        qualified = evidence._steady_stamp()["namespace_clock_domain"] is not None
        self.assertEqual(report["profiles"]["faster"]["cross_invocation_inter_turn_gap_seconds"]["samples"],
                         1 if qualified else 0)
        self.assertEqual(report["profiles"]["faster"]["omitted_unaligned_gap_samples"], 0 if qualified else 1)
        self.assertEqual(observations[1]["reported_usage"]["input_tokens"], 70)
        self.assertNotIn("unknown", observations[1]["reported_usage"])
        short = self.call("agent-evidence", tid, "--limit", "1")["cohorts"][0]
        self.assertEqual(len(short["observations"]), 1)
        self.assertEqual(short["observation_window"]["excluded_older_or_uninstrumented_admissions"], 1)

    def test_failed_worker_does_not_invent_usage_or_artifact_acceptance(self):
        tid = self.task("faster")
        (self.project / "provider-error").touch()
        self.assertEqual(self.runner(tid, 2, code=1)["outcome"], "failed")
        readable = self.call("agent-evidence", tid)
        group = readable["cohorts"][0]
        self.assertEqual(group["profiles"]["faster"]["outcomes"], {"failed": 1})
        self.assertIsNone(group["observations"][0]["reported_usage"])
        self.assertEqual(group["observations"][0]["artifact_gate"], "not_observed")
        self.assertNotIn("PRIVATE_PROVIDER_ERROR", json.dumps(readable))


class NativeEvidenceReportTests(unittest.TestCase):
    def test_monotonic_gaps_not_wall_clock_and_missing_terminal_observation(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            runtime = Runtime(root / "state", project=root)
            tid = runtime.persist("private objective")["task_id"]
            domain = "a" * 64
            with transaction(runtime._path) as db:
                evidence.admitted(db, tid, 100, 1, "faster", True, False)
                with patch.object(evidence, "_steady_stamp", return_value={"boot_clock_domain": domain,
                                                                       "namespace_clock_domain": "d" * 64,
                                                                       "steady": 10}):
                    evidence.launched(db, tid, 100, 1)
                    evidence.ended(db, tid, 101, 1, SimpleNamespace(
                        outcome="completed", duration_seconds=1, usage={"input_tokens":7, "output_tokens":2},
                    ))
                evidence.admitted(db, tid, 1, 2, "faster", True, True)
                with patch.object(evidence, "_steady_stamp", return_value={"boot_clock_domain": domain,
                                                                       "namespace_clock_domain": "d" * 64,
                                                                       "steady": 12}):
                    evidence.launched(db, tid, 2, 2)
                evidence.admitted(db, tid, 20, 3, "normal", True, False)
                with patch.object(evidence, "_steady_stamp", return_value={
                    "boot_clock_domain": "b" * 64, "steady": 1,
                }):
                    evidence.launched(db, tid, 21, 3)
                    evidence.ended(db, tid, 22, 3, SimpleNamespace(
                        outcome="failed", duration_seconds=1, usage=None,
                    ))
                evidence.admitted(db, tid, 24, 4, "normal", True, True)
                with patch.object(evidence, "_steady_stamp", return_value={
                    "boot_clock_domain": "c" * 64, "steady": 3,
                }):
                    evidence.launched(db, tid, 25, 4)
            report = evidence.report(runtime, tid)["cohorts"][0]
            self.assertEqual(report["profiles"]["faster"]["cross_invocation_inter_turn_gap_seconds"]["median"], 2)
            self.assertEqual(report["profiles"]["faster"]["outcomes"], {"completed": 1, "not_observed": 1})
            self.assertEqual(report["profiles"]["normal"]["omitted_unaligned_gap_samples"], 1)
            self.assertIsNone(report["observations"][1]["outcome"])
            self.assertIsNone(report["observations"][1]["reported_usage"])

    def test_cross_invocation_gaps_require_matching_time_namespaces_on_same_boot(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            runtime = Runtime(root / "state", project=root)
            for early, late in (("c" * 64, "d" * 64), (None, None), ("c" * 64, None)):
                with self.subTest(early=bool(early), late=bool(late)):
                    tid = runtime.persist("fixture")["task_id"]
                    with transaction(runtime._path) as db:
                        evidence.admitted(db, tid, 1, 1, "faster", True, False)
                        left = {"boot_clock_domain": "a" * 64, "steady": 1}
                        if early is not None:
                            left["namespace_clock_domain"] = early
                        with patch.object(evidence, "_steady_stamp", return_value=left):
                            evidence.launched(db, tid, 1, 1)
                            evidence.ended(db, tid, 2, 1, SimpleNamespace(
                                outcome="completed", duration_seconds=1, usage=None,
                            ))
                        evidence.admitted(db, tid, 3, 2, "faster", True, True)
                        right = {"boot_clock_domain": "a" * 64, "steady": 100}
                        if late is not None:
                            right["namespace_clock_domain"] = late
                        with patch.object(evidence, "_steady_stamp", return_value=right):
                            evidence.launched(db, tid, 3, 2)
                    cohort = evidence.report(runtime, tid)["cohorts"][0]
                    self.assertEqual(cohort["observation_window"]["sampled_admissions"], 2)
                    self.assertEqual(cohort["profiles"]["faster"]["cross_invocation_inter_turn_gap_seconds"]["samples"], 0)
                    self.assertEqual(cohort["profiles"]["faster"]["omitted_unaligned_gap_samples"], 1)
                    self.assertNotIn("namespace_clock_domain", json.dumps(cohort))

    def test_time_namespace_identity_requires_proc_link_and_matching_inode(self):
        with patch.object(evidence.os, "readlink", return_value="time:[77]"), patch.object(
            evidence.Path, "stat", return_value=SimpleNamespace(st_dev=2, st_ino=77),
        ):
            self.assertEqual(evidence._namespace_identity(Path("/proc/self/ns/time")), (2, 77))
        for link in ("time:[76]", "pid:[77]", "/tmp/untrusted"):
            with self.subTest(link=link), patch.object(evidence.os, "readlink", return_value=link), patch.object(
                evidence.Path, "stat", return_value=SimpleNamespace(st_dev=2, st_ino=77),
            ):
                self.assertIsNone(evidence._namespace_identity(Path("/proc/self/ns/time")))
        with patch.object(evidence.os, "readlink", side_effect=FileNotFoundError):
            self.assertIsNone(evidence._namespace_identity(Path("/proc/self/ns/time")))

    def test_offset_observation_refuses_distinct_child_namespace_and_malformed_offsets(self):
        with patch.object(evidence, "_namespace_identity", side_effect=[(2, 77), (2, 78)]), patch.object(
            evidence.Path, "open",
        ) as opened:
            self.assertIsNone(evidence._time_namespace_identity())
            opened.assert_not_called()
        good = b"monotonic  -2  7\nboottime  0  0\n"
        with patch.object(evidence, "_namespace_identity", return_value=(2, 77)), patch.object(
            evidence.Path, "open", return_value=BytesIO(good),
        ):
            self.assertEqual(evidence._time_namespace_identity(), (2, 77, -2, 7))
        for malformed in (b"monotonic 0 1000000000\nboottime 0 0\n", b"monotonic 0 1\n",
                          b"monotonic 1 0\nmonotonic 1 0\nboottime 0 0\n", b" " * 257):
            with self.subTest(malformed=malformed), patch.object(
                evidence, "_namespace_identity", return_value=(2, 77),
            ), patch.object(evidence.Path, "open", return_value=BytesIO(malformed)):
                self.assertIsNone(evidence._time_namespace_identity())
