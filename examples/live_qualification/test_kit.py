"""Test only with an executable fixture, never a provider or changed system policy."""

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from agent_extensions.__main__ import main as ae

import kit


@unittest.skipUnless(sys.platform == "linux" and shutil.which("git"),
                     "requires the published Linux adapter and Git")
class OfflineQualificationTests(unittest.TestCase):
    def sanitize(self, receipt, kind="native"):
        return subprocess.run([sys.executable, str(Path(kit.__file__).resolve()), "sanitize", "--kind", kind],
                              input=json.dumps(receipt), capture_output=True, text=True, timeout=8)

    def test_foreground_gate_repairs_after_claim_and_independent_source_grade(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            area = base / "disposable"
            setup = kit.stage(area, Path(shutil.which("git")).resolve())
            self.assertFalse(setup["provider_called"])
            self.assertFalse(kit.check(area)["verified"])
            fake = base / "codex-executable-fixture"
            fake.write_text(f"""#!{sys.executable}
import json
import os
from pathlib import Path
import sys

assert "PROVIDER_CANARY" not in os.environ
assert sys.argv[-1] == "-" and "workspace-write" in sys.argv
assert "Do not edit validation tooling" in sys.stdin.read()
root = Path.cwd()
sid = "12345678-1234-1234-1234-123456789abc"
print(json.dumps({{"type":"thread.started","thread_id":sid}}))
if "resume" in sys.argv:
    assert sys.argv[-3:-1] == ["resume", sid]
    # Passing the pin alone must not establish the generated query is correct.
    (root / "result.json").write_bytes({kit._expect()!r})
    (root / "solution.sql").write_text("SELECT 0")
else:
    (root / "result.json").write_text("{{}}")
print(json.dumps({{"type":"item.completed","item":{{"type":"agent_message","text":"Complete PRIVATE_CANARY"}}}}))
print(json.dumps({{"type":"turn.completed","usage":{{"input_tokens":10,"output_tokens":5}}}}))
""", encoding="utf-8")
            fake.chmod(0o700)
            git_before = (area / "work" / "fixture.sql").read_bytes()
            top = ["--state-dir", str(area / "state"), "runtime"]
            outputs = []
            previous = Path.cwd()

            def cli(*args):
                stdout, stderr = StringIO(), StringIO()
                with redirect_stdout(stdout), redirect_stderr(stderr):
                    code = ae([*top, *args])
                self.assertFalse(stderr.getvalue())
                output = json.loads(stdout.getvalue())
                outputs.append(output)
                return code, output

            try:
                os.chdir(area / "work")
                with patch("agent_extensions.runtime._native_turn._SYSTEM_CODEX_ROOT",
                           base / "system-fixture"), patch.dict(os.environ, {
                               "CODEX_HOME": str(base / "codex-fixture-home"),
                               "PROVIDER_CANARY": "never-forward-this",
                           }):
                    code, created = cli("persist", setup["objective"], "--profile", "faster")
                    self.assertEqual(code, 0)
                    code, gate = cli("check", created["task_id"], "result.json", "--sha256",
                                     setup["expected_sha256"])
                    self.assertEqual(code, 0)
                    self.assertEqual(cli("agent-status", created["task_id"])[1]["native_turns_started"], 0)
                    params = (created["task_id"], "--codex", str(fake), "--allow-agent",
                              "--require-check", str(gate["job_id"]), "--max-turns", "1",
                              "--max-seconds", "5")
                    code, first = cli("agent-run", *params)
                    self.assertEqual(code, 1, first)
                    self.assertEqual(first["outcome"], "turn_limit")
                    self.assertFalse(first["verified"])
                    code, final = cli("agent-run", *params)
                    self.assertEqual(code, 0, final)
                    self.assertTrue(final["verified"])
            finally:
                os.chdir(previous)
            verified_pin_invalid_source = kit.check(area)
            self.assertTrue(verified_pin_invalid_source["checks"]["result.json"])
            self.assertFalse(verified_pin_invalid_source["checks"]["source_read_only_multi_dataset"])
            self.assertFalse(verified_pin_invalid_source["verified"])
            (area / "work" / "solution.sql").write_text(kit.REFERENCE)
            self.assertTrue(kit.check(area)["verified"])
            self.assertEqual((area / "work" / "fixture.sql").read_bytes(), git_before)
            trial_receipt = self.sanitize(final)
            self.assertEqual(trial_receipt.returncode, 0, trial_receipt.stdout + trial_receipt.stderr)
            redacted = json.loads(trial_receipt.stdout)
            self.assertTrue(redacted["reported_artifact_gate"])
            self.assertEqual(redacted["turns"][0]["usage"], {"input_tokens": 10, "output_tokens": 5})
            as_json = json.dumps(redacted)
            for private in ("PRIVATE_CANARY", "never-forward-this", str(area), created["task_id"]):
                self.assertNotIn(private, as_json)
            self.assertFalse(redacted["provider_serving_attested"])

    def test_offline_grader_does_not_follow_links_or_accept_sql_writes(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            area = base / "disposable"
            kit.stage(area, Path(shutil.which("git")).resolve())
            work = area / "work"
            (base / "wrong-target").write_text(kit.REFERENCE)
            (work / "solution.sql").symlink_to(base / "wrong-target")
            self.assertFalse(kit.check(area)["checks"]["source_read_only_multi_dataset"])
            (work / "solution.sql").unlink()
            (work / "solution.sql").write_text("CREATE TABLE secret(x)")
            self.assertFalse(kit.check(area)["checks"]["source_read_only_multi_dataset"])

    def test_fixture_benchmark_sanitizer_keeps_only_timing_and_known_usage(self):
        from types import SimpleNamespace
        from agent_extensions.evidence.native_benchmark import run_benchmark

        def fixture(**kw):
            case = next(c for c in kit._sql_suite.CASES if c.prompt == kw["prompt"])
            (kw["cwd"] / "answer.json").write_text(json.dumps({"query": case.expected}))
            return SimpleNamespace(outcome="completed", returncode=0,
                                   usage={"input_tokens": 11, "output_tokens": 7})

        with TemporaryDirectory() as tmp:
            result = run_benchmark(Path(tmp) / "history", "fixture", "model", "revision", "low", 1, 10,
                                   allow_native=True, git_exec=Path(shutil.which("git")).resolve(),
                                   turn=fixture)
            with self.assertRaises(ValueError):
                kit.redact_benchmark_receipt({**result, "extra": "BENCHMARK_CANARY"})
            for change in ({"plan": {**result["plan"], "turn_seconds": 11}},
                           {"plan": {**result["plan"], "name": "lightweight"}},
                           {"families": {"sql": {**result["families"]["sql"], "pass": True}}}):
                with self.assertRaises(ValueError):
                    kit.redact_benchmark_receipt({**result, **change})
            result["report_path"] += "/BENCHMARK_CANARY"
            receipt = self.sanitize(result, "benchmark")
            self.assertEqual(receipt.returncode, 0, receipt.stdout + receipt.stderr)
            report = json.loads(receipt.stdout)
            self.assertEqual(report["evidence_kind"], "fixture")
            self.assertEqual(len(report["trials"]), 6)
            self.assertTrue(all(t["outcome"] == "pass" and t["usage"]["input_tokens"] == 11
                                for t in report["trials"]))
            self.assertNotIn("BENCHMARK_CANARY", json.dumps(report))
            self.assertNotIn(str(tmp), json.dumps(report))
            self.assertFalse(report["provider_serving_attested"])

    def test_shadow_a_a_matches_only_known_same_revision_and_profile(self):
        from types import SimpleNamespace
        from agent_extensions.evidence.native_benchmark import benchmark_history, run_benchmark

        def fixture(**kw):
            case = next(c for c in kit._sql_suite.CASES if c.prompt == kw["prompt"])
            (kw["cwd"] / "answer.json").write_text(json.dumps({"query": case.expected}))
            return SimpleNamespace(outcome="completed", returncode=0, usage=None)

        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "shadow"
            git = Path(shutil.which("git")).resolve()
            def run(name, hour, rev, profile):
                clock = SimpleNamespace(now=lambda _: SimpleNamespace(
                    strftime=lambda __: f"2040-01-01T{hour:02d}:00:00Z"))
                with patch("agent_extensions.evidence.native_benchmark.datetime", clock):
                    return run_benchmark(root, name, "model", rev, "low", 1, 30,
                                         allow_native=True, git_exec=git,
                                         profile_sha256=profile, turn=fixture)

            run("smoke-a", 0, "unknown", None)
            run("shadow-a", 1, "model-2026-12-01", "a"*64)
            matching = run("shadow-b", 2, "model-2026-12-01", "a"*64)
            self.assertEqual(matching["comparison"]["baseline_run"], "shadow-a")
            self.assertEqual(matching["comparison"]["verdict"], "matched_descriptive")
            receipt = self.sanitize(matching, "benchmark")
            self.assertEqual(receipt.returncode, 0, receipt.stdout + receipt.stderr)
            self.assertEqual(len(json.loads(receipt.stdout)["trials"]), 6)
            run("changed-profile", 3, "model-2026-12-01", "b"*64)
            run("changed-revision", 4, "model-2026-12-02", "a"*64)
            for tag in ("changed-profile", "changed-revision"):
                self.assertEqual(benchmark_history(root, "shadow-a", tag)["verdict"], "incomparable")
            self.assertEqual(benchmark_history(root, "smoke-a", "shadow-b")["verdict"], "incomparable")

    def test_receipt_sanitizer_rejects_ambiguous_and_forged_cli_payloads(self):
        script = str(Path(kit.__file__).resolve())
        base = {"task_id": "some-private-fixture-id", "provider": "codex", "outcome": "verified",
                "verified": True, "exit_code": 0, "turns": [],
                "gates": [{"job_id": 1, "path": "result.json", "passed": True,
                           "reason": f"sha256 passed; {len(kit._expect())} bytes"}]}
        forged_minimal = '{"verified":true}'
        duplicate = '{"verified":false,"verified":true}'
        duplicate_nested = json.dumps(base).replace('"passed": true', '"passed": false,"passed": true')
        recursive = '[' * 4000 + ']' * 4000
        malformed_native = [
            json.dumps({**base, "gates": []}),
            json.dumps({**base, "turns": {"unexpected": "PRIVATE_CANARY"}}),
            json.dumps({**base, "turns": [None]}),
            json.dumps({**base, "outcome": "failed"}),
            json.dumps({**base, "exit_code": False}),
        ]
        for source in (forged_minimal, duplicate, duplicate_nested, recursive, *malformed_native):
            result = subprocess.run([sys.executable, script, "sanitize"], input=source,
                                    capture_output=True, text=True, timeout=8)
            self.assertEqual(result.returncode, 2, result.stderr + result.stdout)
            self.assertEqual(result.stderr, "")
            self.assertEqual(json.loads(result.stdout), {
                "error": "offline qualification kit failed validation", "exit_code": 2,
            })
        clean = subprocess.run([sys.executable, script, "sanitize"], input=json.dumps(base),
                               capture_output=True, text=True, timeout=8, check=True)
        payload = json.loads(clean.stdout)
        self.assertEqual(payload["kind"], "operator_cli_receipt_untrusted")
        self.assertEqual(payload["receipt_scope"], "zero-turn artifact gate only")
        self.assertFalse(payload["provider_serving_attested"])
        self.assertEqual(payload["turns"], [])
        self.assertNotIn(base["task_id"], clean.stdout)

    def test_benchmark_invalid_trial_envelopes_fail_without_traceback(self):
        from copy import deepcopy
        from types import SimpleNamespace
        from agent_extensions.evidence.native_benchmark import run_benchmark

        def fixture(**kw):
            return SimpleNamespace(outcome="timeout", returncode=None, usage=None)

        with TemporaryDirectory() as tmp:
            normal = run_benchmark(Path(tmp) / "benchmark", "trial", "model", "revision", "low", 1, 15,
                                   allow_native=True, git_exec=Path(shutil.which("git")).resolve(),
                                   turn=fixture)
            for mode in ("dict", "none", "duplicate", "nonmatching", "extra"):
                forged = deepcopy(normal)
                if mode == "dict":
                    forged["trials"] = {"case": "/private/path"}
                elif mode == "none":
                    forged["trials"][0] = None
                elif mode == "duplicate":
                    forged["trials"][-1] = dict(forged["trials"][0])
                elif mode == "nonmatching":
                    forged["trials"][0]["outcome"] = "all_datasets_matched"
                else:
                    forged["trials"][0]["raw_log"] = "/private/path"
                result = subprocess.run([sys.executable, str(Path(kit.__file__).resolve()), "sanitize",
                                         "--kind", "benchmark"], input=json.dumps(forged),
                                        capture_output=True, text=True, timeout=8)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stderr, "")
                self.assertNotIn("/private/path", result.stdout)

    def test_command_line_stage_and_check_fail_closed(self):
        with TemporaryDirectory() as tmp:
            area = Path(tmp) / "disposable"
            script = str(Path(kit.__file__).resolve())
            def run(*args):
                return subprocess.run([sys.executable, script, *args], check=False,
                                      capture_output=True, text=True, timeout=10)
            base = ["stage", "--area", str(area), "--git-exec", str(Path(shutil.which("git")).resolve())]
            p = run(*base)
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
            self.assertFalse(json.loads(p.stdout)["provider_called"])
            p = run("check", "--area", str(area))
            self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
            self.assertEqual(run(*base).returncode, 2)


if __name__ == "__main__":
    unittest.main()
