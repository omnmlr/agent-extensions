"""Executable-fixture coverage, never a live Codex model invocation."""

import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import time
import unittest
import zlib


_FIXTURE = r'''
import json, os, pathlib, subprocess, sys, time
root = pathlib.Path.cwd()
args = sys.argv[1:]
assert args[0] == "exec"
for option in ('approval_policy="never"', 'mcp_servers={}', 'sandbox_workspace_write.network_access=false',
               'sandbox_workspace_write.writable_roots=[]'):
    assert option in args
for option in ("--ignore-user-config", "--json", "--sandbox", "workspace-write", "hooks", "plugins"):
    assert option in args
assert "--trust" not in args and "--last" not in args and "--ignore-rules" not in args
assert "OPENAI_API_KEY" not in os.environ
assert args[-1] == "-"
if "--image" in args:
    import hashlib
    name = pathlib.Path(args[-3])
    assert args[-4] == "--image" and args[-2:] == ["--", "-"]
    assert args.count("--image") == 1 and not name.is_relative_to(root)
    assert name.name == "reviewed.png" and name.stat().st_mode & 0o777 == 0o400
    (root / "image-fixture-receipt").write_text(json.dumps({
        "path": str(name), "digest": hashlib.sha256(name.read_bytes()).hexdigest(),
    }))
prompt = sys.stdin.read()
assert "Implement the sum example" in prompt
session = "12345678-1234-1234-1234-123456789abc"
mode = (root / "mode").read_text() if (root / "mode").exists() else ""
resumed = "resume" in args
if resumed:
    assert args[-3:-1] == ["resume", session]
prior = root / "invocations"
with prior.open("a") as log:
    log.write(("resume" if resumed else "start") + "\n")
if mode == "structured-write-then-timeout":
    (root / "answer.json").write_text('{"sum":12,"status":"PRIVATE_EXPECTED"}')
if mode in {"before-thread", "structured-write-then-timeout"}:
    while True:
        time.sleep(.05)
if mode == "quiet-exit":
    time.sleep(.15)
    sys.exit(0)
if mode == "malformed":
    print("not-JSON", flush=True)
    sys.exit(0)
print(json.dumps({"type":"thread.started", "thread_id":session}), flush=True)
if mode == "hang":
    while True:
        time.sleep(.05)
if mode == "descendant":
    subprocess.Popen([sys.executable, "-c", "import time; from pathlib import Path; time.sleep(.8); Path('orphan-effect').touch()"],
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
if mode.startswith("structured"):
    assert "PRIVATE_EXPECTED" not in prompt and "owner-manifest.json" not in prompt
    if resumed:
        assert ("Rule bounded-sum: number_above_max" in prompt or
                "Rule bounded-sum: invalid_json" in prompt)
        assert "PRIVATE_OBSERVED" not in prompt
    text = ('{"sum":12,"status":"PRIVATE_EXPECTED"}' if resumed else
            '{"sum":200,"status":"PRIVATE_OBSERVED"}' if mode == "structured-range" else
            'not JSON PRIVATE_OBSERVED')
    (root / "answer.json").write_text(text)
if mode == "usage-pass" or (resumed and mode != "usage-repeat"):
    (root / "solution.txt").write_text("sum = 12\n")
else:
    (root / "solution.txt").write_text("sum = 11\n")
print(json.dumps({"type":"item.completed","item":{"type":"agent_message","text":"Completed! PRIVATE_MARKER"}}))
usage = {"input_tokens": 8, "output_tokens": 4, "cached_input_tokens": 3, "reasoning_output_tokens": 1}
if mode == "missing-usage":
    print(json.dumps({"type":"turn.completed"}))
else:
    print(json.dumps({"type":"turn.completed","usage":usage}))
'''


@unittest.skipUnless(sys.platform == "linux" and hasattr(os, "WNOWAIT"), "Linux waitid supervision")
class NativeRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        area = Path(self.temp.name)
        self.system = area / "system-codex"
        self.system.mkdir()
        self.project = area / "project"
        self.project.mkdir()
        (self.project / ".git").mkdir()
        self.state = area / "state"
        self.exe = area / "trusted-codex-fixture"
        self.exe.write_text("#!/usr/bin/env python3\n" + _FIXTURE, encoding="utf-8")
        self.exe.chmod(0o700)
        self.env = os.environ.copy()
        self.env["OPENAI_API_KEY"] = "private-fixture-value"
        self.env["CODEX_HOME"] = str(area / "fixture-codex-home")
        self.env["HOME"] = str(area / "fixture-home")
        Path(self.env["HOME"]).mkdir()
        self.task = self.get("persist", "Implement the sum example", "--profile", "faster")["task_id"]
        self.gate = str(self.get("check", self.task, "solution.txt", "--sha256",
                                 hashlib.sha256(b"sum = 12\n").hexdigest())["job_id"])

    def argv(self, *args):
        # Exercise the installed public CLI behavior, replacing only the host
        # configuration root with a disposable test fixture. No production
        # option or environment variable bypasses the system path.
        code = (
            "from pathlib import Path; import sys; "
            "from agent_extensions.runtime import _native_turn; "
            "_native_turn._SYSTEM_CODEX_ROOT=Path(sys.argv.pop(1)); "
            "from agent_extensions.__main__ import main; raise SystemExit(main())"
        )
        return [sys.executable, "-c", code, str(self.system),
                "--state-dir", str(self.state), "runtime", *args]

    def call(self, *args):
        return subprocess.run(self.argv(*args), env=self.env, cwd=self.project,
                              capture_output=True, text=True, timeout=12)

    def get(self, *args, code=0):
        p = self.call(*args)
        self.assertEqual(p.returncode, code, p.stdout + p.stderr)
        self.assertNotIn("PRIVATE_MARKER", p.stdout + p.stderr)
        return json.loads(p.stdout)

    def reject(self, *args):
        p = self.call(*args)
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        self.assertNotIn("PRIVATE_", p.stdout + p.stderr)
        self.assertEqual(p.stdout, "")

    def launch(self, *, turns="2", seconds="5", consent=True):
        return ("agent-run", self.task, "--codex", str(self.exe), "--max-turns", turns,
                "--max-seconds", seconds, "--require-check", self.gate) + (
            ("--allow-agent",) if consent else ()
        )

    def trace(self):
        return (self.project / "invocations").read_text().splitlines()

    def reviewed_png(self):
        def chunk(kind, content):
            return (struct.pack(">I", len(content)) + kind + content
                    + struct.pack(">I", zlib.crc32(kind + content)))
        image = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
                 + chunk(b"IDAT", zlib.compress(b"\x00\x10\x20\x30")) + chunk(b"IEND", b""))
        path = self.project / "PRIVATE_MARKER-review.png"
        path.write_bytes(image)
        return path, hashlib.sha256(image).hexdigest()

    def image_args(self, path, pin):
        return ("--image", str(path), "--image-sha256", pin, "--allow-image-upload")

    def test_reviewed_png_passes_exact_bytes_to_fresh_turn_and_does_not_reattach(self):
        selected, pin = self.reviewed_png()
        result = self.get(*self.launch(turns="1"), *self.image_args(selected, pin), code=1)
        self.assertFalse(result["gates"][0]["passed"])
        response = self.project / "image-fixture-receipt"
        received = json.loads(response.read_text())
        self.assertEqual(received["digest"], pin)
        self.assertNotEqual(received["path"], str(selected))
        self.assertFalse(Path(received["path"]).exists())
        self.assertEqual(self.trace(), ["start"])
        before = self.get("agent-status", self.task)
        self.reject(*self.launch(turns="1"), *self.image_args(selected, pin))
        self.assertEqual(self.get("agent-status", self.task)["native_turns_admitted"],
                         before["native_turns_admitted"])
        response.unlink()
        self.assertEqual(self.get(*self.launch(turns="1"))["outcome"], "verified")
        self.assertFalse(response.exists())
        self.assertEqual(self.trace(), ["start", "resume"])

    def test_reviewed_png_refuses_changed_input_and_links_before_native_admission(self):
        selected, pin = self.reviewed_png()
        alias = self.project / "alias.png"
        alias.symlink_to(selected)
        self.reject(*self.launch(turns="1"), *self.image_args(alias, pin))
        self.reject(*self.launch(turns="1"), *self.image_args(selected, pin)[:-1])
        self.reject(*self.launch(turns="2"), *self.image_args(selected, pin))
        self.reject(*self.launch(turns="1"), *self.image_args(selected, pin),
                    "--image", str(selected))
        selected.write_bytes(selected.read_bytes() + b"altered")
        self.reject(*self.launch(turns="1"), *self.image_args(selected, pin))
        self.assertFalse((self.project / "invocations").exists())
        self.assertEqual(self.get("agent-status", self.task).get("native_turns_admitted", 0), 0)
        self.assertEqual(list((self.state / "runtime").glob("reviewed-image-*")), [])

    def test_reviewed_png_stage_is_cleaned_after_timeout(self):
        selected, pin = self.reviewed_png()
        (self.project / "mode").write_text("before-thread")
        result = self.get(*self.launch(turns="1", seconds="1"),
                          *self.image_args(selected, pin), code=1)
        self.assertEqual(result["outcome"], "timeout")
        received = json.loads((self.project / "image-fixture-receipt").read_text())
        self.assertEqual(received["digest"], pin)
        self.assertFalse(Path(received["path"]).exists())

    def test_reviewed_png_stage_is_cleaned_after_pause(self):
        selected, pin = self.reviewed_png()
        (self.project / "mode").write_text("hang")
        receipt = self.project / "image-fixture-receipt"
        cmd = self.argv(*self.launch(turns="1", seconds="8"), *self.image_args(selected, pin))
        with subprocess.Popen(cmd, cwd=self.project, env=self.env, text=True,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
            try:
                deadline = time.monotonic() + 4
                while not receipt.exists() and time.monotonic() < deadline:
                    time.sleep(.025)
                self.assertTrue(receipt.exists())
                self.get("pause", self.task)
                stdout, stderr = process.communicate(timeout=4)
                self.assertEqual(process.returncode, 1, stdout + stderr)
                self.assertEqual(json.loads(stdout)["outcome"], "interrupted")
            finally:
                if process.poll() is None:
                    process.kill()
                    process.communicate()
        received = json.loads(receipt.read_text())
        self.assertFalse(Path(received["path"]).exists())

    def acceptance(self, *, basename="owner-manifest.json", maximum=12):
        path = Path(self.temp.name) / basename
        data = json.dumps({"schema": "ae.verify.v1", "checks": [
            {"id": "bounded-sum", "file": "answer.json", "at": ["sum"],
             "number_range": {"min": 11, "max": maximum}},
            {"id": "accepted-status", "file": "answer.json", "at": ["status"],
             "equals": "PRIVATE_EXPECTED"},
        ]}).encode()
        path.write_bytes(data)
        return path, hashlib.sha256(data).hexdigest()

    def structured_launch(self, path, pin, *, extra=(), seconds="5"):
        return ("agent-run", self.task, "--codex", str(self.exe), "--max-turns", "1",
                "--max-seconds", seconds, "--allow-agent", "--acceptance-manifest", str(path),
                "--acceptance-sha256", pin, *extra)

    def test_structured_pin_blocks_claim_then_recovers_exact_session(self):
        path, pin = self.acceptance()
        (self.project / "mode").write_text("structured-range")
        cmd = self.structured_launch(path, pin)
        bad = self.get(*cmd, code=1)
        self.assertEqual(bad["turns"][0]["outcome"], "completed")
        self.assertEqual(bad["acceptance"]["verdict"], "fail")
        self.assertEqual(bad["acceptance"]["checks"][0]["reason"], "number_above_max")
        self.assertNotIn("PRIVATE_", json.dumps(bad))
        status = self.get("agent-status", self.task)
        self.assertEqual(status["required_sha256_jobs"], [])
        self.assertEqual(status["required_manifest_sha256"], pin)
        self.assertNotIn(str(path), json.dumps(status))
        alternate, same_pin = self.acceptance(basename="alternate.json")
        self.assertEqual(pin, same_pin)
        self.reject(*self.structured_launch(alternate, same_pin))
        _, changed = self.acceptance(maximum=200)
        self.reject(*cmd)
        self.reject(*self.structured_launch(path, changed))
        self.reject(*self.launch(turns="1"))
        self.assertEqual(self.trace(), ["start"])
        self.acceptance()
        good = self.get(*cmd)
        self.assertTrue(good["verified"])
        self.assertTrue(good["acceptance"]["manifest_pinned"])
        self.assertEqual(good["acceptance"]["phase"], "after_completed_turn")
        self.assertEqual(good["acceptance"]["completed_turns_at_snapshot"], 1)
        self.assertEqual(self.trace(), ["start", "resume"])
        evidence = self.get("agent-evidence", self.task)["cohorts"][0]["observations"]
        self.assertEqual([item["artifact_gate"] for item in evidence], ["unmet_at_run", "verified_at_run"])
        self.assertTrue(evidence[1]["resumed_saved_session"])
        self.assertNotIn(pin, json.dumps(evidence))

    def test_structured_timeout_records_both_views_without_retry_or_background(self):
        path, pin = self.acceptance()
        (self.project / "mode").write_text("structured-write-then-timeout")
        cmd = self.structured_launch(path, pin, seconds="1", extra=("--require-check", self.gate))
        first = self.get(*cmd, code=1)
        self.assertEqual(first["outcome"], "timeout")
        self.assertFalse(first["verified"])
        self.assertEqual(first["acceptance"]["verdict"], "unknown")
        self.assertEqual(first["acceptance"]["checks"][0]["reason"], "missing_artifact")
        self.assertEqual(first["acceptance"]["scope"], "historical_artifact_snapshot")
        self.assertEqual(first["acceptance"]["phase"], "before_turn")
        self.assertEqual(first["acceptance"]["completed_turns_at_snapshot"], 0)
        self.assertEqual(json.loads((self.project / "answer.json").read_text())["sum"], 12)
        status = self.get("agent-status", self.task)
        self.assertEqual(status["last_native_receipt"]["acceptance"], first["acceptance"])
        self.assertTrue(status["native_fresh_start_blocked"])
        self.assertEqual(status["last_native_admission_phase"], "launched_result_observed")
        self.assertEqual(status["required_manifest_sha256"], pin)
        evidence = self.get("agent-evidence", self.task)["cohorts"][0]["observations"]
        self.assertEqual(len(evidence), 1)
        self.assertEqual(evidence[0]["outcome"], "timeout")
        self.assertIsNotNone(evidence[0]["result_saved_at_unix"])
        self.assertEqual(evidence[0]["artifact_gate"], "not_observed")
        self.assertEqual(self.get(*cmd, code=2)["outcome"], "recovery_required")
        self.assertEqual(self.get("agent-status", self.task), status)
        self.assertEqual(self.get("agent-evidence", self.task)["cohorts"][0]["observations"], evidence)
        # Operator-provided artifacts can be verified without fabricating a turn.
        (self.project / "solution.txt").write_text("sum = 12\n")
        later = self.get(*cmd)
        self.assertTrue(later["verified"])
        self.assertEqual(later["acceptance"]["verdict"], "pass")
        self.assertEqual(later["acceptance"]["phase"], "before_turn")
        self.assertEqual(later["turns"], [])
        self.assertEqual(self.trace(), ["start"])
        self.assertEqual(self.get("agent-evidence", self.task)["cohorts"][0]["observations"], evidence)

    def test_interrupted_post_turn_acceptance_keeps_prior_observation(self):
        path, pin = self.acceptance()
        (self.project / "mode").write_text("structured-range")
        cmd = self.argv(*self.structured_launch(path, pin, extra=("--require-check", self.gate)))
        cmd[2] = cmd[2].replace(
            "from agent_extensions.__main__ import main;",
            "from agent_extensions.runtime import _native; real=_native.verify_prepared; "
            "calls=iter((False,True)); "
            "fault=lambda: (_ for _ in ()).throw(_native.LostLease('fixture interruption')); "
            "_native.verify_prepared=lambda *a,**k: (real(*a,**k), fault() if next(calls) else None)[0]; "
            "from agent_extensions.__main__ import main;",
        )
        p = subprocess.run(cmd, cwd=self.project, env=self.env, capture_output=True, text=True, timeout=5)
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        result = json.loads(p.stdout)
        self.assertEqual(result["outcome"], "interrupted")
        self.assertEqual(result["turns"][0]["outcome"], "completed")
        self.assertFalse(result["verified"])
        self.assertEqual(result["acceptance"]["phase"], "before_turn")
        self.assertEqual(result["acceptance"]["checks"][0]["reason"], "missing_artifact")
        self.assertEqual(json.loads((self.project / "answer.json").read_text())["sum"], 200)
        self.assertEqual(self.get("agent-status", self.task)["last_native_receipt"], result)
        self.assertEqual(self.trace(), ["start"])

    def test_structured_manifest_and_existing_sha_are_both_required(self):
        path, pin = self.acceptance()
        (self.project / "solution.txt").write_text("sum = 12\n")
        (self.project / "mode").write_text("structured-malformed")
        cmd = self.structured_launch(path, pin, extra=("--require-check", self.gate))
        bad = self.get(*cmd, code=1)
        self.assertFalse(bad["verified"])
        self.assertEqual(bad["acceptance"]["checks"][0]["reason"], "invalid_json")
        self.assertTrue(self.get(*cmd)["verified"])
        # Admission cannot silently drop the structured part of a hybrid scope.
        plan = self.get("agent-background", "plan", self.task, "--receipt-id", "a" * 32,
                        "--codex", str(self.exe), "--require-check", self.gate,
                        "--max-turns", "1", "--max-seconds", "5", code=2)
        self.assertNotIn("plan", plan)
        self.assertIn("pinned native executable, profile and gates", plan["error"])
        self.assertEqual(self.trace(), ["start", "resume"])

    def test_structured_policy_refuses_bad_paths_and_reports_missing_artifact(self):
        path, pin = self.acceptance()
        alias = self.project / path.name
        alias.symlink_to(path)
        self.reject(*self.structured_launch(alias, pin))
        outside_alias = path.with_name("alias.json")
        outside_alias.symlink_to(path)
        self.reject(*self.structured_launch(outside_alias, pin))
        outside_alias.unlink()
        outside_alias.hardlink_to(path)
        self.reject(*self.structured_launch(path, pin))
        outside_alias.unlink()
        self.reject(*self.structured_launch(path, "0" * 64))
        self.assertFalse((self.project / "invocations").exists())
        r = self.get(*self.structured_launch(path, pin), code=1)
        self.assertEqual(r["outcome"], "turn_limit")
        self.assertEqual(r["acceptance"]["verdict"], "unknown")
        self.assertEqual(r["acceptance"]["checks"][0]["reason"], "missing_artifact")
        self.assertEqual(self.trace(), ["start"])

    def test_observed_ceiling_reaches_at_equality_or_overshoot_without_second_launch(self):
        self.reject(*self.launch(), "--observed-token-ceiling", "0")
        self.assertFalse((self.project / "invocations").exists())
        for ceiling in (12, 11):
            with self.subTest(ceiling=ceiling):
                if ceiling == 11:
                    self.task = self.get("persist", "Implement the sum example", "--profile", "faster")["task_id"]
                    self.gate = str(self.get("check", self.task, "solution.txt", "--sha256",
                                             hashlib.sha256(b"sum = 12\n").hexdigest())["job_id"])
                    (self.project / "invocations").unlink()
                result = self.get(*self.launch(turns="3"), "--observed-token-ceiling", str(ceiling), code=1)
                self.assertEqual(result["outcome"], "observed_token_ceiling_reached")
                self.assertFalse(result["gates"][0]["passed"])
                self.assertEqual(self.trace(), ["start"])
                self.assertEqual(result["observed_token_policy"]["qualified_fresh_reported_tokens"], 12)
                self.assertFalse(result["observed_token_policy"]["billing_enforced"])

    def test_below_ceiling_allows_a_resumed_turn_but_never_sums_its_counters(self):
        (self.project / "mode").write_text("usage-repeat")
        result = self.get(*self.launch(turns="3"), "--observed-token-ceiling", "13", code=1)
        self.assertEqual(result["outcome"], "observed_usage_unqualified")
        self.assertEqual(self.trace(), ["start", "resume"])
        self.assertEqual(result["turns"][1]["usage"]["input_tokens"], 8)
        policy = result["observed_token_policy"]
        self.assertEqual(policy["qualified_fresh_reported_tokens"], 12)
        self.assertEqual(policy["unqualified_reason"], "resumed_counter_scope_unknown")
        self.assertFalse(result["verified"])

    def test_completed_turn_with_no_usage_pauses_admissions_without_a_zero_total(self):
        (self.project / "mode").write_text("missing-usage")
        result = self.get(*self.launch(turns="3"), "--observed-token-ceiling", "100", code=1)
        self.assertEqual(result["outcome"], "observed_usage_unqualified")
        self.assertEqual(result["turns"][0]["outcome"], "completed")
        self.assertIsNone(result["turns"][0]["usage"])
        self.assertEqual(self.trace(), ["start"])
        policy = result["observed_token_policy"]
        self.assertIsNone(policy["qualified_fresh_reported_tokens"])
        self.assertEqual(policy["unqualified_reason"], "missing_or_invalid_report")

    def test_usage_threshold_never_hides_an_independently_verified_artifact(self):
        (self.project / "mode").write_text("usage-pass")
        result = self.get(*self.launch(turns="3"), "--observed-token-ceiling", "1")
        self.assertTrue(result["verified"])
        self.assertTrue(result["gates"][0]["passed"])
        self.assertEqual(result["observed_token_policy"]["decision"], "ceiling_reached")
        self.assertEqual(self.trace(), ["start"])

    def test_new_invocation_resumed_manifest_verifies_without_qualified_usage(self):
        path, pin = self.acceptance()
        (self.project / "mode").write_text("structured-range")
        cmd = self.structured_launch(path, pin)
        first = self.get(*cmd, code=1)
        self.assertFalse(first["verified"])
        self.assertNotIn("observed_token_policy", first)
        final = self.get(*cmd, "--observed-token-ceiling", "1")
        self.assertTrue(final["verified"])
        self.assertEqual(final["acceptance"]["verdict"], "pass")
        policy = final["observed_token_policy"]
        self.assertIsNone(policy["qualified_fresh_reported_tokens"])
        self.assertEqual(policy["unqualified_reason"], "resumed_counter_scope_unknown")
        self.assertEqual(self.trace(), ["start", "resume"])

    def test_requires_opt_in(self):
        self.assertEqual(self.call(*self.launch(consent=False)).returncode, 2)
        self.assertFalse((self.project / "invocations").exists())

    def test_fixes_failed_independent_gate_in_a_second_native_turn(self):
        r = self.get(*self.launch())
        self.assertTrue(r["verified"])
        self.assertEqual(self.trace(), ["start", "resume"])
        self.assertEqual(len(r["turns"]), 2)
        self.assertEqual(r["turns"][1]["usage"]["output_tokens"], 4)
        self.assertTrue(r["gates"][0]["passed"])
        r2 = self.get(*self.launch())
        self.assertEqual(r2["turns"], [])
        self.assertEqual(self.trace(), ["start", "resume"])

    def test_correctness_claim_cannot_pass_and_new_process_recovers_session(self):
        result = self.get(*self.launch(turns="1"), code=1)
        self.assertFalse(result["verified"])
        self.assertEqual(result["outcome"], "turn_limit")
        self.assertEqual(result["gates"][0]["reason"], "SHA-256 mismatch")
        status = self.get("agent-status", self.task)
        self.assertTrue(status["native_session_saved"])
        self.assertEqual(status["native_turns_started"], 1)
        self.assertTrue(self.get(*self.launch())["verified"])
        self.assertEqual(self.trace(), ["start", "resume"])

    def test_launched_without_a_session_fences_fresh_runs_and_background_plan(self):
        (self.project / "mode").write_text("before-thread")
        first = self.get(*self.launch(turns="1", seconds="1"), code=1)
        self.assertEqual(first["outcome"], "timeout")
        before = self.get("agent-status", self.task)
        self.assertEqual(before["last_native_admission_phase"], "launched_result_observed")
        self.assertTrue(before["native_fresh_start_blocked"])
        self.assertFalse(before["native_session_saved"])
        later = self.get(*self.launch(turns="1"), code=2)
        self.assertEqual(later["outcome"], "recovery_required")
        self.assertEqual(later["turns"], [])
        self.assertEqual(self.get("agent-status", self.task), before)
        plan = self.get("agent-background", "plan", self.task, "--receipt-id", "a" * 32,
                        "--codex", str(self.exe), "--require-check", self.gate,
                        "--max-turns", "1", "--max-seconds", "5", code=2)
        self.assertNotIn("plan", plan)
        self.assertIn("without a saved session", plan["error"])
        self.assertEqual(self.trace(), ["start"])
        # Independent bytes can still be verified with no replacement session.
        (self.project / "solution.txt").write_text("sum = 12\n")
        verified = self.get(*self.launch(turns="1"))
        self.assertTrue(verified["verified"])
        self.assertEqual(verified["turns"], [])
        self.assertEqual(self.trace(), ["start"])

    def test_process_loss_after_popen_before_started_event_fences_rerun(self):
        (self.project / "mode").write_text("quiet-exit")
        cmd = self.argv(*self.launch(turns="1"))
        cmd[2] = cmd[2].replace(
            "from agent_extensions.__main__ import main;",
            "import os; from agent_extensions.runtime import _native; real = _native.run_turn; "
            "_native.run_turn = lambda **kw: real(**{**kw, 'on_launch': lambda: os._exit(89)}); "
            "from agent_extensions.__main__ import main;",
        )
        p = subprocess.run(cmd, cwd=self.project, env=self.env, capture_output=True, timeout=5)
        self.assertEqual(p.returncode, 89)
        before = self.get("agent-status", self.task)
        self.assertEqual(before["native_turns_admitted"], 1)
        self.assertEqual(before["native_turns_started"], 0)
        self.assertIsNone(before["last_native_receipt"])
        self.assertEqual(before["last_native_admission_phase"], "admitted_unobserved")
        end = time.monotonic() + 3
        while True:
            later = self.call(*self.launch(turns="1"))
            if later.stdout and json.loads(later.stdout).get("outcome") == "recovery_required":
                break  # child has exited and inherited lock is now released
            if time.monotonic() >= end:
                self.fail(later.stdout + later.stderr)
            time.sleep(.02)
        self.assertEqual(self.trace(), ["start"])
        self.assertEqual(self.get("agent-status", self.task), before)

    def test_explicit_pre_popen_nonlaunch_allows_later_requested_fresh_start(self):
        cmd = self.argv(*self.launch(turns="1"))
        cmd[2] = cmd[2].replace(
            "from agent_extensions.__main__ import main;",
            "from agent_extensions.runtime import _native; real = _native.run_turn; "
            "_native.run_turn = lambda **kw: real(**{**kw, 'should_stop': lambda: True}); "
            "from agent_extensions.__main__ import main;",
        )
        p = subprocess.run(cmd, cwd=self.project, env=self.env, capture_output=True, timeout=5)
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertEqual(json.loads(p.stdout)["outcome"], "interrupted")
        before = self.get("agent-status", self.task)
        self.assertEqual(before["last_native_admission_phase"], "proven_not_launched")
        self.assertFalse(before["native_fresh_start_blocked"])
        self.assertFalse((self.project / "invocations").exists())
        self.get(*self.launch(turns="1"), code=1)
        self.assertEqual(self.trace(), ["start"])

    def test_deadline_kills_fixture_and_preserves_session_for_resume(self):
        (self.project / "mode").write_text("hang")
        before = time.monotonic()
        r = self.get(*self.launch(seconds="1"), code=1)
        self.assertLess(time.monotonic() - before, 5)
        self.assertEqual(r["outcome"], "timeout")
        self.assertTrue(self.get("agent-status", self.task)["native_session_saved"])
        (self.project / "mode").unlink()
        self.assertTrue(self.get(*self.launch())["verified"])
        self.assertEqual(self.trace(), ["start", "resume"])

    def test_pause_fences_active_runner_then_resume_reuses_session(self):
        mode = self.project / "mode"
        mode.write_text("hang")
        worker = subprocess.Popen(self.argv(*self.launch()), env=self.env, cwd=self.project,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            until = time.monotonic() + 4
            while time.monotonic() < until:
                if self.get("agent-status", self.task)["native_session_saved"]:
                    break
            else:
                self.fail("fixture never reached checkpoint")
            self.assertEqual(self.call(*self.launch(seconds="1")).returncode, 2)
            with tempfile.TemporaryDirectory() as separate_state:
                first_state, first_task, first_gate = self.state, self.task, self.gate
                try:
                    self.state = Path(separate_state)
                    self.task = self.get("persist", "Implement the sum example")["task_id"]
                    self.gate = str(self.get("check", self.task, "solution.txt", "--sha256", "0" * 64)["job_id"])
                    self.assertEqual(self.call(*self.launch(seconds="1")).returncode, 2)
                    self.assertEqual(self.get("agent-status", self.task)["native_turns_admitted"], 0)
                finally:
                    self.state, self.task, self.gate = first_state, first_task, first_gate
            self.get("pause", self.task)
            out, err = worker.communicate(timeout=4)
            self.assertEqual(worker.returncode, 1, err)
            self.assertEqual(json.loads(out)["outcome"], "interrupted")
        finally:
            if worker.poll() is None:
                worker.terminate()
                worker.communicate(timeout=4)
        mode.unlink()
        self.get("resume", self.task)
        self.assertTrue(self.get(*self.launch())["verified"])
        self.assertEqual(self.trace(), ["start", "resume"])

    def test_slower_paces_new_turn_out_of_small_budget(self):
        self.get("profile", self.task, "slower")
        r = self.get(*self.launch(seconds="1"), code=1)
        self.assertEqual(r["outcome"], "timeout")
        self.assertEqual(self.trace(), ["start"])
        self.get("profile", self.task, "faster")
        self.assertTrue(self.get(*self.launch())["verified"])
        self.assertEqual(self.trace(), ["start", "resume"])

    def test_malformed_protocol_never_passes(self):
        (self.project / "mode").write_text("malformed")
        r = self.get(*self.launch(), code=1)
        self.assertEqual(r["outcome"], "protocol_error")
        self.assertFalse(self.get("agent-status", self.task)["native_session_saved"])

    def test_refuses_nested_project_scope(self):
        (self.project / ".git").rmdir()
        self.assertEqual(self.call(*self.launch()).returncode, 2)
        self.assertFalse((self.project / "invocations").exists())

    def test_refuses_project_codex_configuration(self):
        (self.project / ".codex").mkdir()
        (self.project / ".codex" / "config.toml").write_text("ignored = true\n")
        self.assertEqual(self.call(*self.launch()).returncode, 2)
        self.assertFalse((self.project / "invocations").exists())

    def test_successful_turn_cleans_up_its_process_group_descendants(self):
        (self.project / "mode").write_text("descendant")
        r = self.get(*self.launch(turns="1"), code=1)
        self.assertEqual(r["outcome"], "turn_limit")
        time.sleep(1)
        self.assertFalse((self.project / "orphan-effect").exists())

    def test_admission_does_not_count_a_failed_exec_as_actual_launch(self):
        self.exe.write_text("file has no executable program header")
        r = self.get(*self.launch(turns="1"), code=1)
        self.assertEqual(r["outcome"], "launch_failed")
        state = self.get("agent-status", self.task)
        self.assertEqual(state["native_turns_admitted"], 1)
        self.assertEqual(state["native_turns_started"], 0)

    def test_refuses_exec_rules_without_running_the_fixture(self):
        for root in (Path(self.env["CODEX_HOME"]), self.project / ".codex", self.system):
            with self.subTest(root=root.name):
                rules = root / "rules"
                rules.mkdir(parents=True, exist_ok=True)
                rule = rules / "test.rules"
                rule.write_text('prefix_rule(pattern=["echo"], decision="allow")')
                self.assertEqual(self.call(*self.launch()).returncode, 2)
                self.assertFalse((self.project / "invocations").exists())
                self.assertEqual(self.get("agent-status", self.task)["native_turns_started"], 0)
                rule.unlink()

    def test_refuses_system_managed_configuration(self):
        (self.system / "requirements.toml").write_text("uninspected = true")
        self.assertEqual(self.call(*self.launch()).returncode, 2)
        self.assertFalse((self.project / "invocations").exists())

    def test_resume_refuses_a_different_native_home(self):
        self.get(*self.launch(turns="1"), code=1)
        prior = self.env["CODEX_HOME"]
        self.env["CODEX_HOME"] = str(Path(prior).with_name("different-codex-home"))
        self.assertEqual(self.call(*self.launch()).returncode, 2)
        self.assertEqual(self.trace(), ["start"])
        self.assertEqual(self.get("agent-status", self.task)["native_turns_started"], 1)
        self.env["CODEX_HOME"] = prior
        self.assertTrue(self.get(*self.launch())["verified"])

    def test_refuses_profile_symlink_controlled_by_worktree(self):
        alias = self.project / "profile-link"
        safe = Path(self.env["CODEX_HOME"])
        safe.mkdir()
        alias.symlink_to(safe, target_is_directory=True)
        self.env["CODEX_HOME"] = str(alias)
        self.assertEqual(self.call(*self.launch()).returncode, 2)
        self.assertFalse((self.project / "invocations").exists())
