"""Offline acceptance study. Run with a trusted installed wheel; no clients or model calls."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


# Contract: unique keys, exactly these two ordered outcomes, exact scalar
# types, no other checks in the array. Extra descriptive fields are allowed.
# Labels are specified before invoking the toolkit, not derived from it.
EXPECTED = '{"passed":true,"count":2,"checks":[["lint",true],["types",true]]}'
CASES = (
    ("canonical", "pass", EXPECTED),
    ("formatted", "pass", json.dumps(json.loads(EXPECTED), indent=2, sort_keys=True)),
    ("annotated", "pass", EXPECTED[:-1] + ',"note":"local run"}'),
    ("status_false", "fail", EXPECTED.replace("true", "false", 1)),
    ("numeric_status", "fail", EXPECTED.replace("true", "1", 1)),
    ("decimal_count", "fail", EXPECTED.replace(":2", ":2.0")),
    ("wrong_count", "fail", EXPECTED.replace(":2", ":3")),
    ("duplicate_name", "fail", EXPECTED.replace("types", "lint")),
    ("failed_check", "fail", EXPECTED.replace('"types",true', '"types",false')),
    ("missing_check", "fail", EXPECTED.replace(',["types",true]', "")),
    ("extra_failed_check", "fail", EXPECTED[:-2] + ',["build",false]]}'),
    ("extra_cell", "fail", EXPECTED.replace('"lint",true', '"lint",true,false')),
    ("checks_object", "fail", '{"passed":true,"count":2,"checks":{"0":["lint",true],"1":["types",true]}}'),
    ("duplicate_key", "fail", '{"passed":false,' + EXPECTED[1:]),
    ("incomplete", "fail", EXPECTED[:-1]),
    ("unavailable", "unknown", None),
)
CODES = {"pass": 0, "fail": 1, "unknown": 2}
RULES = {
    "exact_bytes": [{"sha256": sha256(EXPECTED.encode()).hexdigest()}],
    "flag_only": [{"at": ["passed"], "equals": True}],
    "all_scalars": [
        {"at": ["passed"], "equals": True},
        {"at": ["count"], "equals": 2},
        {"at": ["checks", 0, 0], "equals": "lint"},
        {"at": ["checks", 0, 1], "equals": True},
        {"at": ["checks", 1, 0], "equals": "types"},
        {"at": ["checks", 1, 1], "equals": True},
    ],
}


def checklist(path):
    """Practical baseline: a task-specific stdlib validation function."""
    def unique(fields):
        if len(fields) != len(dict(fields)):
            raise ValueError("duplicate key")
        return dict(fields)

    try:
        data = json.loads(path.read_bytes(), object_pairs_hook=unique)
    except FileNotFoundError:
        return "unknown"
    except ValueError:
        return "fail"
    if not isinstance(data, dict) or data.get("passed") is not True:
        return "fail"
    if type(data.get("count")) is not int or data["count"] != 2:
        return "fail"
    rows = data.get("checks")
    if not isinstance(rows, list) or len(rows) != 2:
        return "fail"
    for row, name in zip(rows, ("lint", "types")):
        if not isinstance(row, list) or len(row) != 2 or row[0] != name or row[1] is not True:
            return "fail"
    return "pass"


def invoke(work, manifest, pin, count):
    # A process failure, wrong pin or CLI contract violation is NOT a rejected
    # artifact. Abort the measurement rather than awarding the grader credit.
    env = {k: os.environ[k] for k in ("SystemRoot", "WINDIR") if k in os.environ}
    result = subprocess.run(
        [sys.executable, "-I", "-B", "-m", "agent_extensions",
         "--state-dir", "state", "verify", manifest, "--root", "output", "--pin", pin],
        cwd=work, env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=15,
    )
    if result.stderr or result.returncode not in CODES.values():
        raise RuntimeError("verify did not run cleanly; use a trusted installed wheel")
    data = json.loads(result.stdout)
    checks = data["checks"]
    verdicts = {row["verdict"] for row in checks}
    expected = next(v for v in ("fail", "unknown", "pass") if v in verdicts)
    if (data["manifest_sha256"] != pin or data["manifest_pinned"] is not True
            or [row["id"] for row in checks] != [f"c{i}" for i in range(count)]
            or not verdicts <= CODES.keys() or data["verdict"] != expected
            or data["exit_code"] != CODES[expected] or result.returncode != CODES[expected]):
        raise RuntimeError("inconsistent verification evidence")
    return expected


def measure(work, include_lengths):
    strategies = dict(RULES)
    if include_lengths:
        strategies["scalars_and_lengths"] = [
            *RULES["all_scalars"],
            {"at": ["checks"], "array_length": 2},
            {"at": ["checks", 0], "array_length": 2},
            {"at": ["checks", 1], "array_length": 2},
        ]
    pins = {}
    for name, rules in strategies.items():
        checks = [{"id": f"c{i}", "file": "report.json", **r} for i, r in enumerate(rules)]
        raw = json.dumps({"schema": "ae.verify.v1", "checks": checks}).encode()
        (work / f"{name}.json").write_bytes(raw)
        pins[name] = sha256(raw).hexdigest()

    rows = []
    for case, truth, payload in CASES:
        folder = work / case
        (folder / "output").mkdir(parents=True)
        path = folder / "output" / "report.json"
        if payload is not None:
            path.write_bytes(payload.encode("utf-8"))
        outcomes = {"always_accept": "pass", "python_checklist": checklist(path)}
        if outcomes["python_checklist"] != truth:
            raise RuntimeError(f"fixture and reference checklist disagree: {case}")
        for name, pin in pins.items():
            outcomes[name] = invoke(folder, work / f"{name}.json", pin, len(strategies[name]))
        rows.append({"case": case, "expected": truth, "observed": outcomes})
    # All 3x3 cells remain visible, including passes without available evidence.
    matrices = {
        strategy: {
            truth: {
                decision: sum(row["expected"] == truth and row["observed"][strategy] == decision
                              for row in rows)
                for decision in CODES
            }
            for truth in CODES
        }
        for strategy in rows[0]["observed"]
    }
    return {
        "schema": "ae.acceptance-study.v1", "synthetic": True, "case_count": len(rows),
        "verify_calls": len(rows) * len(pins), "manifest_pins": pins,
        "expected_by_observed": matrices, "cases": rows,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--legacy", action="store_true",
                        help="Omit the new array_length arm when testing older builds.")
    options = parser.parse_args()
    with TemporaryDirectory(prefix="ae-acceptance-") as temp:
        print(json.dumps(measure(Path(temp), not options.legacy), indent=2, sort_keys=True))
