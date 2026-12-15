"""Measure cooperating installed CLI processes on a bounded, synthetic project."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import platform
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import time


JOBS = 8
CAPACITY = 4  # Current faster profile; fail if the fixture no longer matches.
REVIEWER = "fixture-auditor"


def require(condition, stage):
    if not condition:
        raise RuntimeError(f"fixture did not meet {stage}")


def measure(base, width):
    root = base / "project"
    root.mkdir(parents=True)
    state = base / "state"
    cli = [sys.executable, "-I", "-B", "-m", "agent_extensions", "--state-dir", str(state), "runtime"]

    def invoke(*args, input_bytes=None, refusal=False):
        proc = subprocess.run(
            [*cli, *(str(arg) for arg in args)], cwd=root,
            input=input_bytes if input_bytes is not None else b"",
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10, check=False,
        )
        # Do not print process output, task IDs, or private fixture leases.
        require(proc.returncode == (2 if refusal else 0), f"{args[0]} exit status")
        if refusal:
            require(not proc.stdout and json.loads(proc.stderr).get("exit_code") == 2,
                    f"{args[0]} structured refusal")
            return None
        return json.loads(proc.stdout)

    def batch(call, rows):
        with ThreadPoolExecutor(max_workers=width) as pool:
            return list(pool.map(call, rows))

    task = invoke("persist", "Verify all eight independently reviewed fields", "--profile", "faster")["task_id"]
    truth = {index: 11 * index + 3 for index in range(1, JOBS + 1)}
    artifact = json.dumps(truth, sort_keys=True).encode()
    (root / "values.json").write_bytes(artifact)
    for index in truth:
        invoke("delegate", task, f"Read the approved value for field {index}")
    invoke("check", task, "values.json", "--sha256", hashlib.sha256(artifact).hexdigest(),
           *(part for index in truth for part in ("--after", index)))
    initial = invoke("run", task)
    require(not initial["ready_to_close"], "initial dependency gate")
    require(invoke("status", task)["jobs"][-1]["attempt"] == 0, "no premature file dispatch")

    claim_labels = [f"fixture-w{index}" for index in range(1, JOBS + 1)]
    accepted = {}
    capacity_refusals = 0
    start = time.perf_counter_ns()
    for expected in (set(range(1, CAPACITY + 1)), set(range(CAPACITY + 1, JOBS + 1))):
        claims = batch(lambda label: (label, invoke("claim", task, label)), claim_labels)
        valid = [(label, value) for label, value in claims if value["claimed"]]
        rejected = [value["reason"] for _, value in claims if not value["claimed"]]
        require(len(valid) == CAPACITY and {item["job_id"] for _, item in valid} == expected,
                "unique claims per wave")
        require(len(rejected) == JOBS - CAPACITY, "bounded assignments")
        # When all jobs have already been leased, 'no_eligible_jobs' is checked before capacity.
        require(set(rejected) == ({"capacity"} if len(accepted) == 0 else {"no_eligible_jobs"}),
                "capacity reason and queue-empty reason")
        capacity_refusals += rejected.count("capacity")

        def submit(row):
            label, claim = row
            job = claim["job_id"]
            value = json.loads((root / "values.json").read_bytes())[str(job)]
            result = invoke("submit", task, job, f"{job}={value}", input_bytes=json.dumps(claim).encode())
            require(result["state"] == "submitted" and result["attempt"] == 1, "pending distinct review")
            return job, label

        submissions = dict(batch(submit, valid))
        # The reviewer reads the committed submission, not the submitter's output pipe.
        pending = [job for job in invoke("status", task)["jobs"] if job["job_id"] in expected]
        require(len(pending) == CAPACITY and all(item["state"] == "submitted" and item["attempt"] == 1
                and item["worker"] == submissions[item["job_id"]] for item in pending),
                "persisted submission identity and attempt")
        invoke("close", task, "Review is not yet complete", refusal=True)
        check = pending[0]
        evidence = "Matched the predeclared fixture value"
        invoke("review", task, check["job_id"], 1, check["worker"], evidence, "--accept", refusal=True)

        def review(item):
            job = item["job_id"]
            require(item["result"] == f"{job}={truth[job]}", "stored result versus synthetic expected value")
            reviewed = invoke("review", task, job, item["attempt"], REVIEWER, evidence, "--accept")
            require(reviewed["state"] == "accepted", "independent review record")
            return job, item["result"]

        accepted.update(batch(review, pending))
        if len(accepted) < JOBS:
            require(not invoke("run", task)["ready_to_close"], "remaining dependency gate")
            require(invoke("status", task)["jobs"][-1]["attempt"] == 0, "no partial-review dispatch")

    final = invoke("run", task)
    require(final["ready_to_close"], "all reviewed dependencies and file digest")
    status = invoke("status", task, "--verify-files")
    require(status["ready_to_close"] and len(status["jobs"]) == JOBS + 1
            and all(job["attempt"] == 1 and job["state"] == "accepted" for job in status["jobs"]),
            "exactly one accepted attempt per job")
    require(len(accepted) == JOBS and all(
        job["reviewer"] == REVIEWER and job["review_scope"] == "current_acceptance"
        and job["result"] == accepted[job["job_id"]] for job in status["jobs"][:-1]
    ), "persisted separate-label review")
    decision = "Eight reviewed values and the dependent file digest agree"
    closed = invoke("close", task, decision)
    require(closed["state"] == "completed", "final sign-off")
    return {
        "width": width, "wall_ms": round((time.perf_counter_ns() - start) / 1e6, 3),
        "manual_jobs_accepted": len(accepted), "dependent_file_checks": 1,
        "capacity_refusals": capacity_refusals, "premature_close_refusals": 2,
        "same_label_review_refusals": 2, "duplicate_attempts": 0,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pairs", type=int, choices=range(1, 6), default=3)
    args = parser.parse_args()
    trials = []
    with tempfile.TemporaryDirectory(prefix="ae-collaboration-") as directory:
        for pair in range(args.pairs):
            for width in (1, 4) if pair % 2 == 0 else (4, 1):
                trials.append({"pair": pair + 1, **measure(Path(directory) / f"{pair}-{width}", width)})
    print(json.dumps({
        "python": platform.python_version(), "os": platform.system(), "sqlite": sqlite3.sqlite_version,
        "median_wall_ms": {str(n): round(statistics.median(row["wall_ms"] for row in trials if row["width"] == n), 3)
                           for n in (1, 4)},
        "trials": trials,
        "scope": "Installed CLI subprocess startup, SQLite coordination and explicit receipt checks; cached fixture. "
                 "Reviewer is a separate cooperative label compared against predeclared values. "
                 "No provider, independent account, model work, or general speedup claim.",
    }, indent=2))


if __name__ == "__main__":
    main()
