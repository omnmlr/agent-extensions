"""Measure restart behavior on synthetic artifacts; no agent calls or external files.

From the checkout: PYTHONPATH=src python benchmarks/runtime_recovery.py
"""

from __future__ import annotations

from contextlib import closing
from hashlib import sha256
import json
import multiprocessing
import os
from pathlib import Path
import platform
import sqlite3
import statistics
import tempfile
import time
from unittest.mock import patch

from agent_extensions.runtime import Runtime, RuntimeProblem, _checks, _evidence, _runner

JOBS = 6
CUT_AFTER = JOBS // 2
MIB = 2
METHODS = ("stateless", "cursor", "worker")
CASES = ("unchanged", "first_file_changed")
CLOCK = 1_000
CRASH_EXIT = 73


def _manifest(root):
    records = []
    for i in range(JOBS):
        payload = bytes([i]) * (MIB << 20)
        label = f"item-{i + 1}.bin"
        (root / label).write_bytes(payload)
        records.append({"kind": "sha256", "label": label, "expected": sha256(payload).hexdigest()})
    return records


def _prepare(root, records):
    queue = Runtime(root / "state", project=root, clock=lambda: CLOCK)
    tid = queue.persist("Validate six ordered artifacts", profile="faster")["task_id"]
    for n, record in enumerate(records):
        queue.check(tid, record["label"], kind="sha256", expected=record["expected"],
                    depends_on=[n] if n else [])
    return tid


def _serial(root, records, cursor, measure):
    """A bare retrier or a single-owner file cursor, both with final freshness."""
    path = root / "cursor.json"
    completed = []
    if cursor and path.exists():
        completed = json.loads(path.read_text(encoding="utf-8"))
        if completed != records[:len(completed)]:
            raise ValueError("checkpoint does not match the ordered inputs")
    for item in records[len(completed):]:
        if not measure(root, item, lambda: None)[0]:
            return "mismatch"
        if cursor:
            completed.append(item)
            temp = root / "cursor.new"
            with temp.open("w", encoding="utf-8") as output:
                json.dump(completed, output)
                output.flush()
                os.fsync(output.fileno())
            temp.replace(path)
    checks = [measure(root, item, lambda: None, fresh=True)[0] for item in records]
    return "closed" if all(checks) else "stale"


def _child(pipe, root, records, method, tid, restart):
    # One serialized job at a time. Count bytes from the actual file reader,
    # not claimed jobs, estimated payload sizes or off-disk traffic.
    inspect = _checks.inspect_file
    original_read = os.read
    index = {item["label"]: i for i, item in enumerate(records, 1)}

    def measure(project, check, guard, *, fresh=False):
        job_id = index[check["label"]]
        if not restart and job_id == CUT_AFTER + 1:
            # Interrupt after the worker's next claim, before reading its file.
            os._exit(CRASH_EXIT)
        count = 0

        def counted(fd, n):
            nonlocal count
            data = original_read(fd, n)
            count += len(data)
            return data

        with patch.object(_checks.os, "read", counted):
            result = inspect(project, check, guard)
        pipe.send(("fresh" if fresh else "dispatch", job_id, count))
        return result

    def freshness(*args):
        return measure(*args, fresh=True)

    if method != "worker":
        decision = _serial(root, records, method == "cursor", measure)
        pipe.send(("outcome", decision, None))
        return
    # Advance the queue's durable wall clock past its five-second lease;
    # the dispatch budget still uses the real monotonic clock.
    queue = Runtime(root / "state", project=root, clock=lambda: CLOCK + (6 if restart else 0))
    ids = list(range(1, JOBS + 1))
    with patch.object(_runner, "inspect_file", measure), patch.object(_evidence, "inspect_file", freshness):
        result = queue.worker(tid, ids, max_seconds=30)
        if result["reason"] != "drained":
            raise ValueError("unexpected worker exit")
        try:
            queue.close(tid, "Synthetic digest comparison")
        except RuntimeProblem as exc:
            if not str(exc).startswith("stale file check"):
                raise
            decision = "stale"
        else:
            decision = "closed"
    attempts = [j["attempt"] for j in queue.status(tid)["jobs"]]
    pipe.send(("outcome", decision, attempts))


def _run(root, records, method, tid, restart):
    context = multiprocessing.get_context("spawn")
    receive, send = context.Pipe(duplex=False)
    process = context.Process(target=_child, args=(send, root, records, method, tid, restart))
    with closing(receive), closing(send), closing(process):
        start = time.perf_counter()
        process.start()
        send.close()
        try:
            # At most thirteen short records, comfortably below the pipe buffer.
            process.join(timeout=45)
            if process.is_alive():
                raise TimeoutError("recovery fixture timed out")
        finally:
            if process.is_alive():
                process.kill()
                process.join(timeout=5)
        elapsed = time.perf_counter() - start
        wanted = 0 if restart else CRASH_EXIT
        if process.exitcode != wanted:
            raise RuntimeError(f"expected fixture exit {wanted}, observed {process.exitcode}")
        messages = []
        try:
            while receive.poll():
                messages.append(receive.recv())
        except EOFError:
            pass
    return messages, elapsed


def trial(method, case):
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        records = _manifest(root)
        tid = _prepare(root, records) if method == "worker" else None
        first, crash_time = _run(root, records, method, tid, False)
        if case == "first_file_changed":
            (root / records[0]["label"]).write_bytes(b"x" * (MIB << 20))
        rest, resume_time = _run(root, records, method, tid, True)
    tag, outcome, attempts = rest.pop()
    if tag != "outcome":
        raise ValueError("missing decision")
    reads = {
        "before": [j for phase, j, _ in first if phase == "dispatch"],
        "resumed": [j for phase, j, _ in rest if phase == "dispatch"],
        "freshness": [j for phase, j, _ in rest if phase == "fresh"],
    }
    replay = len(set(reads["before"]).intersection(reads["resumed"]))
    total = sum(n for _, _, n in first + rest)
    expected = "closed" if case == "unchanged" else ("mismatch" if method == "stateless" else "stale")
    all_jobs = list(range(1, JOBS + 1))
    passed = (
        reads["before"] == all_jobs[:CUT_AFTER]
        and reads["resumed"] == (
            all_jobs[CUT_AFTER:] if method != "stateless"
            else (all_jobs if case == "unchanged" else [1])
        )
        and reads["freshness"] == ([] if expected == "mismatch" else all_jobs)
        and all(n == MIB << 20 for _, _, n in first + rest)
        and outcome == expected
        and (attempts is None or attempts == [1 + int(i == CUT_AFTER + 1) for i in all_jobs])
    )
    return {
        "method": method, "case": case, "reads": reads, "replayed_dispatches": replay,
        "payload_bytes": total, "worker_claim_attempts": attempts, "decision": outcome,
        "interrupted_process_ms": round(crash_time * 1000, 3),
        "resume_process_ms": round(resume_time * 1000, 3), "matches_contract": passed,
    }


def main():
    rows = []
    for i in range(len(METHODS)):
        for case in CASES:
            for method in METHODS[i:] + METHODS[:i]:
                rows.append(trial(method, case))
    summary = []
    for case in CASES:
        for method in METHODS:
            runs = [r for r in rows if r["case"] == case and r["method"] == method]
            summary.append({
                "case": case, "method": method, "trials": len(runs),
                "matching": sum(r["matches_contract"] for r in runs),
                "median_resume_ms": statistics.median(r["resume_process_ms"] for r in runs),
                "median_replayed_dispatches": statistics.median(r["replayed_dispatches"] for r in runs),
                "median_payload_mib": statistics.median(r["payload_bytes"] for r in runs) / (1 << 20),
            })
    print(json.dumps({
        "environment": {"python": platform.python_version(), "sqlite": sqlite3.sqlite_version,
                        "os": platform.system(), "architecture": platform.machine()},
        "jobs": JOBS, "mib_per_job": MIB, "crash_after": CUT_AFTER,
        "scope": "Real process termination, simulated wall-clock lease expiry. Timings include "
                 "process startup and file checks, not input setup, downtime or real expiry delay. "
                 "Read bytes exclude SQLite, checkpoints and OS caching. No model calls.",
        "summary": summary, "rows": rows,
    }, indent=2))
    return int(not all(row["matches_contract"] for row in rows))


if __name__ == "__main__":
    raise SystemExit(main())
