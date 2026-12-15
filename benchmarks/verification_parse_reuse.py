"""Pair two trusted local verifier revisions on bounded, synthetic JSON artifacts.

Run with explicit source directories, each containing the agent_extensions
package. The benchmark imports code from those directories in isolated
Python processes; do not point it at an untrusted checkout. No host clients,
providers or external services are used.
"""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
from statistics import median
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter_ns
from unittest.mock import patch

MIB = 1 << 20
SUITE = {
    "tiny": 180,
    "separate_files": 18,
    "near_limit_one": 4,
    "near_limit_shared": 1,
    "hash_only": 6,
    "mixed_failures": 20,
}


def encoded(value) -> bytes:
    return json.dumps(value, separators=(",", ":"), sort_keys=True).encode()


def fixtures(work: Path) -> None:
    rows = [{"index": i, "padding": "p" * 66} for i in range(10_000)]
    large = encoded({"rows": rows})
    assert 900_000 <= len(large) <= MIB
    large_hash = sha256(large).hexdigest()

    def produce(name, contents, predicates):
        root = work / name
        root.mkdir()
        for file, data in contents.items():
            (root / file).write_bytes(data)
        (root / "manifest.json").write_bytes(encoded({
            "schema": "ae.verify.v1",
            "checks": [{"id": f"check-{i}", **rule} for i, rule in enumerate(predicates)],
        }))

    produce("tiny", {"one.json": b'{"x":1}'}, [{"file": "one.json", "at": ["x"], "equals": 1}])
    small = {f"item-{i}.json": {"x": i} for i in range(24)}
    produce("separate_files", {name: encoded(value) for name, value in small.items()},
            [{"file": name, "at": ["x"], "equals": value["x"]} for name, value in small.items()])
    specific = [{"file": "records.json", "at": ["rows", i, "index"], "equals": i}
                for i in range(63)]
    produce("near_limit_one", {"records.json": large}, specific[:1])
    produce("near_limit_shared", {"records.json": large}, specific + [
        {"file": "records.json", "at": ["rows"], "array_length": len(rows), "sha256": large_hash},
    ])
    produce("hash_only", {"records.json": large}, [{"file": "records.json", "sha256": large_hash}] * 64)
    produce("mixed_failures", {
        "valid.json": b'{"count":2,"rows":[null,true]}',
        "broken.json": b'{"f":1,"f":2}',
        "oversize.json": b" " * (MIB + 1),
    }, [
        {"file": "valid.json", "at": ["count"], "equals": 2},
        {"file": "broken.json", "at": ["f"], "equals": 1},
        {"file": "missing.json", "at": [], "equals": 1},
        {"file": "valid.json", "at": ["rows"], "array_length": 2},
        {"file": "broken.json", "at": ["f"], "equals": 2},
        {"file": "oversize.json", "at": [], "equals": 0},
        {"file": "broken.json", "at": [], "equals": 0, "sha256": "e" * 64},
    ])


def measure(source: Path, work: Path) -> dict:
    sys.path.insert(0, str(source))
    from agent_extensions.evidence import verification

    if not Path(verification.__file__).resolve().is_relative_to(source):
        raise ValueError("Verifier was not imported from the selected source.")
    stats = {}
    for scenario, loops in SUITE.items():
        root = work / scenario
        manifest = root / "manifest.json"
        pin = sha256(manifest.read_bytes()).hexdigest()
        with patch.object(verification, "strict_json", wraps=verification.strict_json) as count:
            first = verification.verify(manifest, root, pin)
        started = perf_counter_ns()
        for _ in range(loops):
            last = verification.verify(manifest, root, pin)
        duration = perf_counter_ns() - started
        if first != last:
            raise ValueError("Repeated verification produced a different result.")
        if first["verdict"] != ("fail" if scenario == "mixed_failures" else "pass"):
            raise ValueError("Synthetic fixture result was unexpected.")
        stats[scenario] = {
            "ms": duration / loops / 1_000_000,
            "artifact_json_attempts": count.call_count - 1,  # exclude the manifest
            "result_sha256": sha256(encoded(first)).hexdigest(),
        }
    return stats


def paired(sources: dict[str, Path], scratch: Path, rounds: int) -> dict:
    launcher = os.path.abspath(sys.executable)  # retain symlinked virtualenvs
    script = str(Path(__file__).resolve())
    data = {name: {} for name in SUITE}
    # Use explicit executables, an isolated import path and no inherited provider
    # credentials. Keep the minimal environment Windows may require to start.
    env = {key: os.environ[key] for key in ("SYSTEMROOT", "WINDIR") if key in os.environ}
    with TemporaryDirectory(prefix="verify-parse-pair-", dir=scratch) as folder:
        work = Path(folder)
        fixtures(work)
        executions = []
        for i in range(rounds):
            order = ("baseline", "candidate") if i % 2 == 0 else ("candidate", "baseline")
            sample = {}
            for arm in order:
                output = subprocess.run(
                    [launcher, "-I", "-B", script, "--worker", str(sources[arm]), str(work)],
                    cwd=work, env=env, check=True, capture_output=True, text=True, timeout=90,
                )
                sample[arm] = json.loads(output.stdout)
            for scenario, row in data.items():
                base, candidate = (sample[which][scenario] for which in ("baseline", "candidate"))
                if base["result_sha256"] != candidate["result_sha256"]:
                    raise ValueError(f"Verifier result changed for {scenario}.")
                if not row:
                    root = work / scenario
                    row.update(artifact_bytes=sum(p.stat().st_size for p in root.iterdir()
                                                 if p.name != "manifest.json"),
                               checks=len(json.loads((root / "manifest.json").read_bytes())["checks"]),
                               repetitions_per_sample=SUITE[scenario], paired_ms=[],
                               baseline_json_attempts=base["artifact_json_attempts"],
                               candidate_json_attempts=candidate["artifact_json_attempts"],
                               result_sha256=candidate["result_sha256"])
                if (row["baseline_json_attempts"] != base["artifact_json_attempts"]
                        or row["candidate_json_attempts"] != candidate["artifact_json_attempts"]
                        or row["result_sha256"] != candidate["result_sha256"]):
                    raise ValueError(f"Non-repeatable work or result for {scenario}.")
                row["paired_ms"].append([base["ms"], candidate["ms"]])
            executions.append(list(order))
    for row in data.values():
        times = row["paired_ms"]
        row["baseline_median_ms"] = median(pair[0] for pair in times)
        row["candidate_median_ms"] = median(pair[1] for pair in times)
        row["paired_median_delta_ms"] = median(pair[1] - pair[0] for pair in times)
    return {
        "python": platform.python_version(), "system": platform.system(),
        "machine": platform.machine(), "round_order": executions, "scenarios": data,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, help="Trusted baseline src directory")
    parser.add_argument("--candidate", type=Path, help="Trusted candidate src directory")
    parser.add_argument("--scratch", type=Path, help="Trusted disposable local workspace")
    parser.add_argument("--rounds", type=int, default=8, help="2–16 paired measurements")
    parser.add_argument("--worker", nargs=2, type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker is not None:
        print(json.dumps(measure(*args.worker)))
        return
    if not (args.baseline and args.candidate and args.scratch and 2 <= args.rounds <= 16):
        parser.error("Provide --baseline, --candidate and --scratch; 2–16 rounds are supported.")
    sources = {arm: path.resolve(strict=True) for arm, path in
               (("baseline", args.baseline), ("candidate", args.candidate))}
    if sources["baseline"] == sources["candidate"]:
        parser.error("Select distinct baseline and candidate source directories.")
    print(json.dumps(paired(sources, args.scratch.resolve(strict=True), args.rounds), indent=2))


if __name__ == "__main__":
    main()
