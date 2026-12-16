"""Repeat the same synthetic SQL work through selected dispatch and independent approval."""

from contextlib import redirect_stderr, redirect_stdout
from hashlib import sha256
from io import StringIO
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

from agent_extensions.__main__ import main as ae

import kit
from structured_fixture import _require


def run():
    _require(sys.platform == "linux" and " " not in sys.executable, "requires installed Linux fixture support")
    with TemporaryDirectory(prefix="ae-selected-sql-") as temporary:
        base = Path(temporary).resolve()
        git_exe = Path("/usr/bin/git")
        stage = kit.stage(base / "coordinator", git_exe)
        coordinator = base / "coordinator" / "work"
        worker_area = base / "selected"
        worktree = worker_area / "work"
        worker_area.mkdir(mode=0o700)

        def git(*args):
            return subprocess.run(
                [git_exe, "-c", f"core.hooksPath={os.devnull}", *args], cwd=coordinator,
                check=True, capture_output=True, text=True, timeout=8,
                env={"PATH": os.defpath, "LC_ALL": "C", "GIT_CONFIG_NOSYSTEM": "1",
                     "GIT_CONFIG_GLOBAL": os.devnull, "GIT_TERMINAL_PROMPT": "0"},
            ).stdout.strip()

        git("add", "TASK.md", "fixture.sql")
        git("-c", "user.name=SQL Fixture", "-c", "user.email=fixture@localhost",
            "commit", "-qm", "Stage public synthetic SQL inputs")
        revision = git("rev-parse", "HEAD")
        git("worktree", "add", "-qb", "selected-fixture", str(worktree))
        worktree.chmod(0o700)
        fake = base / "synthetic-worker"
        fake.write_text(f"""#!{sys.executable}
import json, os, sys
from pathlib import Path

prompt = sys.stdin.read()
assert "Implement the customer qualification query" in prompt and "ae_lease_" not in prompt
assert "Coordinator details excluded" not in prompt and "OPENAI_API_KEY" not in os.environ
assert "--json" in sys.argv and sys.argv[-1] == "-" and "resume" not in sys.argv
Path("result.json").write_bytes({kit._expect()!r})
Path("solution.sql").write_text({kit.REFERENCE!r}, encoding="utf-8")
print(json.dumps({{"type": "thread.started", "thread_id": "12345678-1234-1234-1234-123456789abc"}}))
print(json.dumps({{"type": "turn.completed", "usage": {{"input_tokens": 8, "output_tokens": 4}}}}))
""", encoding="utf-8")
        fake.chmod(0o700)
        home = base / "home"
        home.mkdir(mode=0o700)
        cwd = Path.cwd()

        def cli(*args, expected=0):
            stream, errors = StringIO(), StringIO()
            with redirect_stdout(stream), redirect_stderr(errors):
                code = ae(["--state-dir", str(base / "state"), *args])
            _require(code == expected, f"unexpected fixture exit from {args[0]}")
            return json.loads(stream.getvalue() or errors.getvalue())

        try:
            os.chdir(coordinator)
            # Explicitly fixture-only policy root. Never use this with a real host.
            with patch("agent_extensions.runtime._native_turn._SYSTEM_CODEX_ROOT", base / "fixture-system"), \
                    patch.dict(os.environ, {"PATH": os.defpath, "HOME": str(home),
                                            "CODEX_HOME": str(home / "codex")}, clear=True):
                handoff = base / "source.json"
                cli("handoff", "export", str(handoff), "--project", "sql-fixture",
                    "--objective", stage["objective"], "--revision", revision)
                selection = ("--project", "sql-fixture", "--recipient", "codex", "--include", "objective")
                plan = cli("handoff-brief", "plan", str(handoff), *selection)
                brief = cli("handoff-brief", "prepare", str(handoff), *selection, "--work-dir", str(base),
                            "--reviewed-digest", plan["brief_sha256"], "--source-sha256", plan["source_sha256"],
                            "--allow-worktree")
                task = cli("runtime", "persist", "Coordinator details excluded", "--profile", "faster")["task_id"]
                # Same worker and two eligible assignments: dispatch must use the ID, not FIFO.
                earlier = cli("runtime", "delegate", task, "Earlier eligible assignment", "--worker", "sql-worker")
                chosen = cli("runtime", "delegate", task, "Selected SQL assignment", "--worker", "sql-worker")
                job = str(chosen["job_id"])
                receipt = cli(
                    "runtime", "dispatch", task, job, "--worker", "sql-worker", "--worktree", str(worktree),
                    "--expect-commit", revision, "--codex", str(fake), "--brief-file",
                    str(base / brief["relative_path"]), "--brief-sha256", brief["brief_sha256"],
                    "--artifact", "result.json", "--max-seconds", "5", "--allow-agent",
                    "--confirm-reviewed-readable-environment", "--claim-selected",
                )
                _require(receipt["submitted"] and not receipt["verified"] and receipt["job_id"] == chosen["job_id"]
                         and "ae_lease_" not in json.dumps(receipt), "expected an exact unverified submission")
                jobs = cli("runtime", "status", task)["jobs"]
                _require([(j["job_id"], j["state"]) for j in jobs] ==
                         [(earlier["job_id"], "queued"), (chosen["job_id"], "submitted")],
                         "the earlier assignment must remain queued")
                # Review independently of worker assertions and before accepting.
                _require(sha256((worktree / "result.json").read_bytes()).hexdigest()
                         == receipt["artifact"]["artifact_sha256"] and kit.check(worker_area)["verified"],
                         "receipt digest or independent multi-dataset SQL grade failed")
                _require(not (coordinator / "result.json").exists() and not (coordinator / "solution.sql").exists(),
                         "the worker contaminated the coordinator checkout")
                cli("runtime", "review", task, job, str(receipt["attempt"]), "sql-worker",
                    "Submitting worker cannot approve its own result", "--accept", expected=2)
                reviewed = cli("runtime", "review", task, job, str(receipt["attempt"]), "sql-reviewer",
                               "Independent result digest and read-only multi-dataset SQL grade passed", "--accept")
                _require(reviewed["state"] == "accepted", "the independently reviewed job was not accepted")
        finally:
            os.chdir(cwd)
    return {"evidence_kind": "synthetic_local_cli_fixture", "provider_called": False,
            "selected_assignment": "submitted_unverified_then_accepted_after_review",
            "earlier_assignment": "queued_untouched", "coordinator_artifacts_changed": False,
            "independent_read_only_sql_grade": "passed", "lease_in_receipt": False}


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
