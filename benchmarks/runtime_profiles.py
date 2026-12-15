"""Matched local dispatch timing. Run with PYTHONPATH=src python benchmarks/runtime_profiles.py."""

from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import platform
import sqlite3
import statistics
import tempfile
from threading import Lock
import time
from unittest.mock import patch

from agent_extensions.runtime import PROFILES, Runtime, _checks, _evidence, _runner
from agent_extensions.runtime._store import transaction

JOBS = 4
FILE_BYTES = 4 << 20
WORKLOADS = ("independent", "chain")
METHODS = ("direct-one-pass", "direct-two-pass", *PROFILES)


def fixtures(root):
    checks = []
    for n in range(JOBS):
        label = f"artifact-{n + 1}.bin"
        payload = bytes([n]) * FILE_BYTES
        (root / label).write_bytes(payload)
        checks.append({"label": label, "kind": "sha256", "expected": hashlib.sha256(payload).hexdigest()})
    return checks


def _signature(rows):
    return hashlib.sha256(json.dumps(rows, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _receipt(label, detail, digest):
    return {"artifact": label, "result": detail, "sha256": digest}


def _timed(call):
    start, cpu = time.perf_counter_ns(), time.process_time_ns()
    result = call()
    return result, {
        "wall_ms": round((time.perf_counter_ns() - start) / 1e6, 3),
        "cpu_ms": round((time.process_time_ns() - cpu) / 1e6, 3),
    }


def _ticks(events, workload):
    """Calculate peak outstanding leases from transaction-ordered events."""
    active, accepted = set(), set()
    starts = []
    peak = 0
    for row in events:
        jid = row["job_id"]
        if row["event"] == "claimed":
            if jid in active or jid in accepted:
                raise RuntimeError("unexpected repeated dispatch")
            if workload == "chain" and jid > 1 and jid - 1 not in accepted:
                raise RuntimeError("job dispatched before its prerequisite was accepted")
            active.add(jid)
            peak = max(peak, len(active))
            starts.append(row["at"])
        elif row["event"] == "accepted":
            active.remove(jid)
            accepted.add(jid)
        elif row["event"] in ("blocked", "expired"):
            raise RuntimeError("fixture checks must not block or expire")
    if active or accepted != set(range(1, JOBS + 1)) or len(starts) != JOBS:
        raise RuntimeError("incomplete scheduler event trace")
    return peak, starts


def _direct(root, checks, two_passes):
    """Same bounded file checker as the queue, but no lease, DB or graph engine."""
    def pass_once():
        result = []
        for item in checks:
            passed, detail, digest = _checks.inspect_file(root, item, lambda: None)
            if not passed:
                raise RuntimeError("direct control did not accept its fixture")
            result.append(_receipt(item["label"], detail, digest))
        return result

    primary = pass_once()
    fresh = pass_once() if two_passes else []
    if two_passes and fresh != primary:
        raise RuntimeError("direct control reread disagrees")
    return primary, len(primary), len(fresh)


def measure(root, checks, workload, method, pair):
    expected = [_receipt(c["label"], f"sha256 passed; {FILE_BYTES} bytes", c["expected"]) for c in checks]
    limits = PROFILES.get(method)
    if limits is None:
        (outputs, primary, fresh), perf = _timed(
            lambda: _direct(root, checks, method == "direct-two-pass"),
        )
        dispatch = {
            "peak_leases": None, "dispatch_offsets_ms": [], "dispatch_gaps_ms": [],
            "ready_to_close": None,
        }
    else:
        queue = Runtime(root / "state", project=root)
        tid = queue.persist("Verify four local artifacts", profile=method)["task_id"]
        for n, item in enumerate(checks):
            queue.check(tid, item["label"], kind=item["kind"], expected=item["expected"],
                        depends_on=[n] if workload == "chain" and n else [])
        seen = {"primary": Counter(), "fresh": Counter()}
        lock = Lock()

        def observe(phase):
            def run(project, claim, guard):
                result = _checks.inspect_file(project, claim, guard)
                with lock:
                    seen[phase][claim["label"]] += 1
                return result
            return run

        with patch.object(_runner, "inspect_file", observe("primary")), patch.object(
                _evidence, "inspect_file", observe("fresh")):
            result, perf = _timed(lambda: queue.run(tid))
        exact_once = Counter(c["label"] for c in checks)
        if seen["primary"] != exact_once or seen["fresh"] != exact_once:
            raise RuntimeError("queued phases did not read every artifact exactly once")
        primary, fresh = len(seen["primary"]), len(seen["fresh"])
        if (result["exit_code"] != 0 or not result["ready_to_close"] or result["stale_checks"]
                or result["verified_checks"] != list(range(1, JOBS + 1))):
            raise RuntimeError("queued result was not fresh and ready")
        status = queue.status(tid)  # DB only; no extra file reread.
        with transaction(queue._path, write=False) as db:
            files = _evidence.snapshot(db, tid).files  # local accepted digests
        outputs = [_receipt(name, status["jobs"][jid - 1]["result"], digest)
                   for jid, name, digest in files]
        peak, starts = _ticks(queue.events(tid)["events"], workload)
        gaps = [b - a for a, b in zip(starts, starts[1:])]
        if (peak != result["peak_task_leases"] or not 1 <= peak <= limits[0]
                or any(gap + 1e-6 < limits[1] for gap in gaps)
                or any(j["attempt"] != 1 for j in status["jobs"])):
            raise RuntimeError("dispatch trace violates the profile or exact-once fixture")
        dispatch = {
            "peak_leases": peak, "dispatch_offsets_ms": [round((a - starts[0]) * 1000, 3) for a in starts],
            "dispatch_gaps_ms": [round(gap * 1000, 3) for gap in gaps], "ready_to_close": True,
        }
    if outputs != expected:
        raise RuntimeError("measured outputs differ from the expected fixture")
    return {
        "workload": workload, "method": method, "pair": pair,
        "accepted": len(outputs), "primary_checks": primary, "freshness_checks": fresh,
        "accepted_output_sha256": _signature(outputs), **perf, **dispatch,
    }


def summarizes(rows):
    indexed = {(r["pair"], r["workload"], r["method"]): r for r in rows}
    summary = []
    for workload in WORKLOADS:
        for method in METHODS:
            runs = [r for r in rows if r["workload"] == workload and r["method"] == method]
            costs = [r["wall_ms"] - indexed[r["pair"], workload, "direct-two-pass"]["wall_ms"] for r in runs]
            summary.append({
                "workload": workload, "method": method, "trials": len(runs),
                "median_wall_ms": round(statistics.median(r["wall_ms"] for r in runs), 3),
                "median_cpu_ms": round(statistics.median(r["cpu_ms"] for r in runs), 3),
                "median_paired_ms_minus_direct_two_pass": round(statistics.median(costs), 3),
                "accepted": sum(r["accepted"] for r in runs), "checks_expected": len(runs) * JOBS,
                "observed_peaks": sorted({r["peak_leases"] for r in runs}),
            })
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pairs", type=int, choices=range(1, 10), default=len(METHODS))
    args = parser.parse_args(argv)
    rows = []
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        checks = fixtures(root)
        for pair in range(args.pairs):
            # Each pair uses the same files. Rotate methods and alternate the graph order.
            shift = pair % len(METHODS)
            order = METHODS[shift:] + METHODS[:shift]
            for method in order:
                workloads = WORKLOADS if pair % 2 == 0 else WORKLOADS[::-1]
                for workload in workloads:
                    rows.append(measure(root, checks, workload, method, pair + 1))
    print(json.dumps({
        "environment": {
            "python": platform.python_version(), "sqlite": sqlite3.sqlite_version,
            "os": platform.system(), "architecture": platform.machine(),
        },
        "jobs_per_run": JOBS, "bytes_per_file": FILE_BYTES,
        "matched_output": [_receipt(c["label"], f"sha256 passed; {FILE_BYTES} bytes", c["expected"])
                           for c in checks],
        "rows": rows, "summary": summarizes(rows),
        "scope": (
            "Cached synthetic files. Direct controls are serial with one or two full passes, no SQLite "
            "or graph engine. Queue timings include durable scheduling and the final file reread, not "
            "fixture generation, enqueue, final trace readout or a separate close. "
            "Differences are descriptive, not statistical significance or AI token/cost data."
        ),
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
