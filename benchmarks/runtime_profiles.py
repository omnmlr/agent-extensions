"""Local scheduler benchmark. Run with PYTHONPATH=src python benchmarks/runtime_profiles.py."""

from __future__ import annotations

import hashlib
import json
import platform
import sqlite3
import statistics
import tempfile
import time
from pathlib import Path

from agent_extensions.runtime import PROFILES, Runtime

JOBS = 4
MIB_PER_FILE = 4
REPETITIONS = 4


def fixtures(root):
    checks = []
    for n in range(JOBS):
        name = f"artifact-{n}.bin"
        data = bytes([n]) * (MIB_PER_FILE << 20)
        (root / name).write_bytes(data)
        checks.append((name, hashlib.sha256(data).hexdigest()))
    return checks


def measure(root, checks, profile):
    queue = Runtime(root / "state", project=root)
    if profile != "direct":
        tid = queue.persist("Check artifacts", profile=profile)["task_id"]
        for name, digest in checks:
            queue.check(tid, name, kind="sha256", expected=digest)
    started, cpu = time.perf_counter(), time.process_time()
    if profile == "direct":
        # No durable records, error recovery, scheduling or parallelism.
        passed = 0
        for name, digest in checks:
            with (root / name).open("rb") as source:
                passed += hashlib.file_digest(source, "sha256").hexdigest() == digest
    else:
        result = queue.run(tid)
        passed = sum(check["state"] == "accepted" for check in result["checks"])
    duration = time.perf_counter() - started
    process = time.process_time() - cpu
    row = {
        "wall_ms": round(duration * 1000, 3), "cpu_ms": round(process * 1000, 3),
        "accepted": passed, "profile": profile,
    }
    if profile != "direct":
        events = queue.events(tid)["events"]
        active, peak, starts = 0, 0, []
        for item in events:
            if item["event"] == "claimed":
                starts.append(item["at"])
                active += 1
                peak = max(peak, active)
            elif item["event"] in ("blocked", "accepted", "expired"):
                active -= 1
        gaps = [round((b - a) * 1000, 3) for a, b in zip(starts, starts[1:])]
        row.update(
            dispatch_gaps_ms=gaps, peak_leases=peak, attempts=len(starts),
            ready_to_close=result["ready_to_close"], exit_code=result["exit_code"],
        )
    return row


def main():
    rows = []
    profiles = ["direct", *PROFILES]
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        checks = fixtures(root)
        for i in range(REPETITIONS):
            # Rotate order so all profiles have a turn at each position.
            for profile in profiles[i:] + profiles[:i]:
                rows.append(measure(root, checks, profile))
    summary = {}
    for profile in profiles:
        runs = [row for row in rows if row["profile"] == profile]
        summary[profile] = {
            "median_wall_ms": round(statistics.median(row["wall_ms"] for row in runs), 3),
            "median_cpu_ms": round(statistics.median(row["cpu_ms"] for row in runs), 3),
            "accepted": sum(r["accepted"] for r in runs),
            "total": len(runs) * JOBS,
            "ready_runs": None if profile == "direct" else sum(
                r["ready_to_close"] and r["exit_code"] == 0 for r in runs
            ),
        }
    print(json.dumps({
        "environment": {
            "python": platform.python_version(), "sqlite": sqlite3.sqlite_version,
            "os": platform.system(), "architecture": platform.machine(),
        },
        "jobs_per_run": JOBS, "MiB_per_file": MIB_PER_FILE, "rows": rows, "summary": summary,
        "scope": (
            "Local file checks. Direct = single pass; queue = durable dispatch plus "
            "independent digest reread for freshness. No model calls, token or cost data."
        ),
    }, indent=2))
    return int(any(
        row["accepted"] != JOBS or not row.get("ready_to_close", True) or row.get("exit_code", 0)
        for row in rows
    ))


if __name__ == "__main__":
    raise SystemExit(main())
