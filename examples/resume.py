"""Run 'python -I examples/resume.py' from the checkout after installing locally."""

import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile


def demonstrate(root: Path) -> dict:
    project = root / "example project"
    project.mkdir()
    state = root / "state"

    # Every invocation is a fresh process. No shared Python objects carry task state.
    def run(*args: str, expected: int = 0) -> dict:
        result = subprocess.run(
            [sys.executable, "-I", "-m", "agent_extensions", "--state-dir", str(state),
             "runtime", *args],
            cwd=project,
            capture_output=True,
            timeout=15,
        )
        if result.returncode != expected:
            raise RuntimeError(f"{args[0]}: expected exit {expected}, got {result.returncode}")
        return json.loads(result.stdout)

    expected_bytes = b"release candidate\n"
    digest = hashlib.sha256(expected_bytes).hexdigest()
    (project / "manifest.json").write_text(json.dumps({"sha256": digest}), encoding="utf-8")
    report = project / "report.txt"
    report.write_bytes(b"unfinished draft\n")

    task = run("persist", "Check the manifest and the report it describes")["task_id"]
    run("check", task, "manifest.json", "--valid-json")
    run("check", task, "report.txt", "--sha256", digest, "--after", "1")
    initial = run("run", task, expected=1)
    states = [job["state"] for job in initial["checks"]]
    if states != ["accepted", "blocked"]:
        raise RuntimeError("Expected only the incorrect report to fail")

    note = "The report differs from the expected bytes. Replace it and retry job 2."
    run("checkpoint", task, note)
    run("pause", task)
    saved = run("status", task)
    if saved["state"] != "paused" or saved["note"] != note:
        raise RuntimeError("The paused task did not retain its checkpoint")

    # Deliberately fix the fixture; do not change the already accepted manifest.
    report.write_bytes(expected_bytes)
    run("resume", task)
    run("retry", task, "2")
    rerun = run("run", task)
    if [job["job_id"] for job in rerun["checks"]] != [2]:
        raise RuntimeError("Expected just the failed check to run again")
    final = run("status", task, "--verify-files")
    attempts = [job["attempt"] for job in final["jobs"]]
    if not final["ready_to_close"] or attempts != [1, 2]:
        raise RuntimeError("The required checks have not passed on the expected attempts")
    closed = run("close", task, "Confirmed manifest syntax and report checksum")
    if closed["state"] != "completed":
        raise RuntimeError("Task did not close")
    return {"first_pass": states, "checkpoint_restored": True, "attempts": attempts,
            "state": closed["state"]}


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as temporary:
        print(json.dumps(demonstrate(Path(temporary))))
