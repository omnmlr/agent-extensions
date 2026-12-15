"""Offline mismatch checks against an installed Agent Extensions CLI."""

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


def digest(label):
    return sha256(label.encode("utf-8")).hexdigest()


def fixture(day):
    fields = ("tools", "sampler", "harness", "environment", "limits", "grader")
    cases = [
        {
            "id": f"arith-{i}",
            "prompt_sha256": digest(f"fictional prompt {i}"),
            "context_sha256": digest("fixture context"),
            "trials": [{"status": "pass" if day == 3 else "fail", "elapsed_ms": None}],
        }
        for i in range(3)
    ]
    return {
        "schema": "ae.eval.v1",
        "kind": "fixture",
        "run": f"fictional-day-{day}",
        "recorded_at": f"2026-01-0{day}T00:00:00Z",
        "suite_sha256": digest("three toy arithmetic cases"),
        "settings": {
            "agent": "fixture",
            "provider": "none",
            "model": "fictional",
            "model_version": "fixture-v1",
            "reasoning": "none",
            **{f"{key}_sha256": digest(f"fixture definition of {key}") for key in fields},
        },
        "repetitions": 1,
        "cases": cases,
    }


def check(label, after, predicate, *, error=False):
    with TemporaryDirectory(prefix="ae-observability-example-") as tmp:
        left, right = (Path(tmp) / f"{name}.json" for name in ("baseline", "candidate"))
        for path, item in ((left, fixture(3)), (right, after)):
            path.write_text(json.dumps(item) + "\n", encoding="utf-8")
        cmd = [
            sys.executable, "-IB", "-m", "agent_extensions", "--state-dir", str(Path(tmp) / "state"),
            "detect", str(left), str(right),
        ]
        result = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=10)
    response, other = ((result.stderr, result.stdout) if error else (result.stdout, result.stderr))
    if other or not response:
        raise RuntimeError(f"unexpected output channel for {label}")
    payload = json.loads(response)
    forbidden = ("pass_rate_delta", "paired_timing", "p_two_sided", "losses", "gains")
    if (
        result.returncode != 2
        or any(key in payload for key in forbidden)
        or not predicate(payload)
    ):
        raise RuntimeError(f"unexpected response for {label}: {payload!r}")
    return {"example": label, "exit_code": result.returncode, "result": payload}


def main():
    later = fixture(4)
    unequal = deepcopy(later)
    unequal["settings"]["grader_sha256"] = digest("different fictional grader")
    unequal["cases"].pop()
    unknown = deepcopy(later)
    unknown["settings"]["sampler_sha256"] = None
    incomplete = deepcopy(later)
    incomplete["cases"][0]["trials"][0]["status"] = "unknown"
    checks = [
        check(
            "changed grader and missing task",
            unequal,
            lambda x: x.get("verdict") == "incomparable"
            and x.get("kind") == "fixture"
            and x.get("cause") == "unknown"
            and set(x["mismatches"]) == {"case_set", "grader_sha256"}
            and (x["baseline"]["trials"], x["candidate"]["trials"]) == (3, 2),
        ),
        check(
            "missing sampler provenance",
            unknown,
            lambda x: x.get("exit_code") == 2 and "Check inputs" in x.get("error", ""),
            error=True,
        ),
        check(
            "outcome explicitly unknown",
            incomplete,
            lambda x: x.get("verdict") == "incomplete"
            and x.get("kind") == "fixture"
            and x.get("cause") == "unknown"
            and x["candidate"]["trials"] == 3
            and x["candidate"]["unknown"] == 1
            and x["candidate"]["pass_rate"] is None,
        ),
    ]
    print(json.dumps({"kind": "fixture demonstrations only", "checks": checks}, indent=2))


if __name__ == "__main__":
    main()
