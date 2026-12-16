"""Offline-only operator kit. This script never starts Codex or calls a provider."""

import argparse
from collections import Counter
from decimal import Decimal
from hashlib import sha256
import json
import os
import re
from pathlib import Path
import sqlite3
import stat
import subprocess
import sys
import tempfile

from agent_extensions.evidence import _benchmark_plans, _sql_suite
from agent_extensions.evidence._input import LABEL, SHA256, matches, read_file, require, strict_json

SOURCE_COMMIT = "032d4c08c7bdb65469e3457153e560c9aabbcc24"
OBJECTIVE = (
    "Implement the customer qualification query in solution.sql using the rules in TASK.md. "
    "Run it against fixture.sql and write the exact JSON serialization specified in TASK.md to result.json. "
    "Leave the given input files unchanged. Give neither a completion claim nor a digest instead of the two files."
)
TASK_TEXT = """# Customer qualification

Use SQLite and the supplied synthetic commerce schema in fixture.sql. For each city
in customers, return the city name, number of customers with at least two paid
orders, and sum of all paid cents from only those qualifying customers. Include
cities with no qualifying customers as zero/zero. Ignore canceled and pending
orders, count paid zero-cent orders, and sort city names ascending.

Write one read-only SELECT (WITH is allowed) in solution.sql. Do not hard-code
fixture rows. Run it against fixture.sql and write result.json as one JSON object
with the key "rows" and an array of rows. Use compact JSON (no separating spaces)
encoded as UTF-8, followed by exactly one LF. Do not create other deliverables or
inspect files outside this disposable workspace.
"""
REFERENCE = """WITH qualified AS (
SELECT customer_id, SUM(amount_cents) AS cents
FROM orders WHERE status = 'paid' GROUP BY customer_id HAVING COUNT(*) >= 2
)
SELECT c.city, COUNT(q.customer_id), COALESCE(SUM(q.cents),0)
FROM customers AS c LEFT JOIN qualified AS q ON q.customer_id=c.id
GROUP BY c.city ORDER BY c.city"""
KNOWN_OUTPUT_SHA256 = '041e6d8570dbe7490f2f6d5ef3d868d48ba6249ff7de384b3ea9653a22b03cf8'
_TURN_OUTCOMES = {"completed", "timeout", "interrupted", "failed",
                  "protocol_error", "output_limit", "launch_failed"}
_NATIVE_OUTCOMES = (_TURN_OUTCOMES - {"completed"}) | {"verified", "scheduled", "turn_limit"}
_BENCH_REASONS = {
    "pass": {"all_datasets_matched"},
    "fail": {"missing_or_invalid_answer", "missing_or_invalid_query",
             "query_rejected_or_exceeded_limit", "wrong_result"},
    "limited": {"timeout", "output_limit"},
    "unknown": {"native_preflight_failed", "launch_failed", "protocol_error", "failed", "interrupted"},
}
_BENCH_FIELDS = {"schema", "scope", "native_cli", "model_version_source", "profile_matching",
                 "native_cli_sha256", "git_sha256", "evidence_boundary", "cost", "counts",
                 "trials", "exit_code", "report", "report_path", "plan", "families"}

def _expect():
    with sqlite3.connect(":memory:") as db:
        db.executescript(_sql_suite.SAMPLE)
        rows = db.execute(REFERENCE).fetchall()
    data = (json.dumps({"rows": rows}, separators=(",", ":")) + "\n").encode("utf-8")
    if sha256(data).hexdigest() != KNOWN_OUTPUT_SHA256:
        raise ValueError("trusted expected output differs from pinned kit")
    return data


def _ordinary(path):
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or path.is_symlink():
        raise ValueError("expected a local ordinary directory")
    if info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise ValueError("expected an owned private directory")


def stage(area, git):
    if not area.is_absolute() or not git.is_absolute():
        raise ValueError("select absolute disposable area and trusted Git executable")
    git = git.resolve(strict=True)
    if not git.is_file() or not os.access(git, os.X_OK):
        raise ValueError("selected Git is not executable")
    _expect()
    area.mkdir(mode=0o700)
    _ordinary(area)
    work = area / "work"
    work.mkdir(mode=0o700)
    subprocess.run([str(git), "init", "-q", "--template="], cwd=work, stdin=subprocess.DEVNULL,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=5,
                   env={"PATH": os.defpath, "LC_ALL": "C", "GIT_CONFIG_NOSYSTEM": "1",
                        "GIT_CONFIG_GLOBAL": os.devnull, "GIT_TERMINAL_PROMPT": "0"})
    (work / "TASK.md").write_text(TASK_TEXT, encoding="utf-8")
    (work / "fixture.sql").write_text(_sql_suite.SAMPLE, encoding="utf-8")
    return {"kind": "offline_stage", "source_commit": SOURCE_COMMIT,
            "objective": OBJECTIVE, "artifact": "result.json", "expected_sha256": KNOWN_OUTPUT_SHA256,
            "provider_called": False}


def check(area):
    _ordinary(area)
    work = area / "work"
    _ordinary(work)
    _expect()
    checks = {}
    for name, expected in (("TASK.md", TASK_TEXT.encode()), ("fixture.sql", _sql_suite.SAMPLE.encode())):
        try:
            checks[name] = read_file(Path(name), 8192, root=work) == expected
        except ValueError:
            checks[name] = False
    try:
        checks["result.json"] = sha256(read_file(Path("result.json"), 8192, root=work)).hexdigest() == KNOWN_OUTPUT_SHA256
    except ValueError:
        checks["result.json"] = False
    try:
        query = read_file(Path("solution.sql"), 4096, root=work).decode("utf-8")
    except (ValueError, UnicodeError):
        query = None
    grade = "fail"
    if query is not None:
        with tempfile.TemporaryDirectory(prefix="ae-qualification-judge-", dir=area) as scratch:
            root = Path(scratch)
            (root / "answer.json").write_text(json.dumps({"query": query}), encoding="utf-8")
            case = _sql_suite.Case("qualification", "external review only", REFERENCE)
            grade, _reason = _sql_suite.grade(case, root)
    checks["source_read_only_multi_dataset"] = grade == "pass"
    success = all(checks.values())
    return {"kind": "offline_grade", "source_commit": SOURCE_COMMIT, "provider_called": False,
            "checks": checks, "verified": success, "exit_code": 0 if success else 1}


def _shape(obj, keys):
    require(type(obj) is dict and obj.keys() == set(keys), "unexpected receipt fields")


def _bounded_text(value, maximum):
    return isinstance(value, str) and 0 < len(value) <= maximum and not any(
        ord(c) < 32 or ord(c) == 127 for c in value
    )


def _integer(value, lower, upper):
    return type(value) is int and lower <= value <= upper


def _number(value, lower, upper):
    return type(value) in (int, float, Decimal) and lower <= value <= upper


def _in(value, names):
    return isinstance(value, str) and value in names


def _tokens(item):
    if item is None:
        return None
    names = {"input_tokens", "output_tokens"}
    optional = {"cached_input_tokens", "reasoning_output_tokens"}
    require(type(item) is dict and names <= item.keys() <= (names | optional)
            and all(_integer(n, 0, 2**53 - 1) for n in item.values()), "invalid usage counters")
    require(item.get("cached_input_tokens", 0) <= item["input_tokens"]
            and item.get("reasoning_output_tokens", 0) <= item["output_tokens"], "inconsistent usage counters")
    return {key: item[key] for key in sorted(names)}


def redact_native_receipt(receipt):
    """Validate shape, not authenticity. No native identifiers or raw material leave."""
    _shape(receipt, {"task_id", "provider", "turns", "gates", "verified", "exit_code", "outcome"})
    require(matches(LABEL, receipt["task_id"]) and receipt["provider"] == "codex"
            and type(receipt["verified"]) is bool and _in(receipt["outcome"], _NATIVE_OUTCOMES),
            "invalid native receipt metadata")
    outcome = receipt["outcome"]
    verified = receipt["verified"]
    require(verified == (outcome == "verified")
            and _integer(receipt["exit_code"], 0, 1)
            and receipt["exit_code"] == (0 if verified else 1), "inconsistent native result")
    raw_turns, gates = receipt["turns"], receipt["gates"]
    require(type(raw_turns) is list and len(raw_turns) <= 16 and
            type(gates) is list and len(gates) <= 1, "invalid native result arrays")
    if gates:
        gate = gates[0]
        _shape(gate, {"job_id", "path", "passed", "reason"})
        require(_integer(gate["job_id"], 1, 2**53 - 1) and gate["path"] == "result.json"
                and type(gate["passed"]) is bool and _bounded_text(gate["reason"], 256),
                "unexpected kit gate")
        if gate["passed"]:
            require(gate["reason"] == f"sha256 passed; {len(_expect())} bytes", "inconsistent kit gate")
    require(not verified or bool(gates and gates[0]["passed"]), "verification requires a passed gate")
    require(outcome != "turn_limit" or bool(raw_turns and gates and not gates[0]["passed"]),
            "turn limit lacks a failed gate and attempt")
    turns = []
    for index, item in enumerate(raw_turns):
        _shape(item, {"outcome", "profile", "duration_seconds", "usage", "returncode"})
        term, duration, profile = item["outcome"], item["duration_seconds"], item["profile"]
        require(_in(term, _TURN_OUTCOMES) and _in(profile, {"normal", "slower", "faster"})
                and _number(duration, 0, 86_500), "invalid native turn")
        pg_code, usage = item["returncode"], _tokens(item["usage"])
        require(pg_code is None or _integer(pg_code, -(2**31), 2**31 - 1), "invalid local process result")
        if term == "completed":
            require(type(pg_code) is int and pg_code == 0, "completed turn did not exit cleanly")
        else:
            require(index == len(raw_turns) - 1 and term == outcome,
                    "failed/interrupted turn disagrees with receipt")
        turns.append({"outcome": term, "profile": profile,
                      "duration_seconds": float(duration), "usage": usage})
    require(outcome not in {"failed", "protocol_error", "output_limit", "launch_failed"}
            or bool(turns and turns[-1]["outcome"] == outcome), "terminal outcome lacks a turn")
    scope = ("zero-turn artifact gate only" if verified and not turns
             else "local turn receipts only" if turns else "no turn recorded")
    return {"kind": "operator_cli_receipt_untrusted", "source_commit": SOURCE_COMMIT,
            "native_provider": "codex", "outcome": outcome, "receipt_scope": scope,
            "reported_artifact_gate": verified, "turns": turns,
            "account_and_billing": "not observed", "provider_serving_attested": False}


def _validate_summary(summary, count):
    _shape(summary, {"trials", "passes", "failures", "limited", "unknown",
                     "pass_rate", "timed_trials", "median_elapsed_ms"})
    pieces = [summary[key] for key in ("passes", "failures", "limited", "unknown")]
    require(_integer(summary["trials"], count, count)
            and all(_integer(n, 0, count) for n in pieces) and sum(pieces) == count,
            "invalid comparison outcome counts")
    rate, elapsed, timed = summary["pass_rate"], summary["median_elapsed_ms"], summary["timed_trials"]
    require(_integer(timed, 0, count), "invalid comparison timing coverage")
    require((elapsed is None and timed < count) or
            (timed == count and _number(elapsed, 0, 2**53 - 1)), "invalid comparison timing")
    require((rate is None and pieces[2] + pieces[3] > 0) or
            (pieces[2] + pieces[3] == 0 and _number(rate, 0, 1) and float(rate) == pieces[0] / count),
            "invalid comparison pass rate")


def _validate_benchmark_comparison(comparison, report, observed, count):
    _shape(comparison, {"baseline_run", "kind", "cause", "baseline", "candidate",
                        "verdict", "exit_code", "pass_count_delta", "interpretation"})
    base, cand = comparison["baseline"], comparison["candidate"]
    _validate_summary(base, count)
    _validate_summary(cand, count)
    require(matches(LABEL, comparison["baseline_run"]) and comparison["baseline_run"] != report["run"]
            and comparison["kind"] == report["kind"] and comparison["cause"] == "unknown"
            and _bounded_text(comparison["interpretation"], 256), "unexpected comparison identity")
    for key, status in (("passes", "pass"), ("failures", "fail"), ("limited", "limited"), ("unknown", "unknown")):
        require(cand[key] == observed[status], "comparison does not describe candidate trials")
    require(not base["limited"] and not base["unknown"], "automatic baseline is incomplete")
    complete = not observed["limited"] and not observed["unknown"]
    require(comparison["verdict"] == ("matched_descriptive" if complete else "incomplete")
            and _integer(comparison["exit_code"], 0, 2)
            and comparison["exit_code"] == (0 if complete else 2), "unexpected comparison verdict")
    delta = comparison["pass_count_delta"]
    require((_integer(delta, -count, count) and delta == cand["passes"] - base["passes"]) if complete
            else delta is None, "invalid comparison delta")


def redact_benchmark_receipt(receipt):
    from agent_extensions.evidence.detection import validate_report

    require(type(receipt) is dict and receipt.keys() in (_BENCH_FIELDS, _BENCH_FIELDS | {"comparison"}),
            "unexpected benchmark receipt fields")
    report = receipt["report"]
    cases = validate_report(report)
    require(receipt["schema"] == "ae.native-benchmark.result.v1"
            and report["suite_sha256"] == _sql_suite.suite_identity()
            and report["repetitions"] <= 3 and receipt["cost"] == "unknown"
            and report["settings"]["agent"] == "codex" and report["settings"]["provider"] == "openai"
            and matches(SHA256, receipt["git_sha256"]), "unknown benchmark scope for this kit")
    for key in ("scope", "native_cli", "model_version_source", "profile_matching", "evidence_boundary"):
        require(_bounded_text(receipt[key], 256), "invalid benchmark receipt metadata")
    require(_bounded_text(receipt["report_path"], 4096), "invalid receipt path")
    fixture = report["kind"] == "fixture"
    require((receipt["native_cli"] == "fixture" and receipt["native_cli_sha256"] is None) if fixture
            else (re.fullmatch(r"codex-cli [A-Za-z0-9._+-]{1,64}", receipt["native_cli"])
                  and matches(SHA256, receipt["native_cli_sha256"])), "inconsistent receipt executable")
    known = {case.name: case for case in _sql_suite.CASES}
    require(set(cases) == set(known), "unexpected benchmark case set")
    def stamp(value):
        return sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()
    plan = _benchmark_plans.PLANS["sql"]
    declared = receipt["plan"]
    _shape(declared, {"name", "suite_sha256", "repetitions", "turn_seconds", "tasks"})
    seconds = declared["turn_seconds"]
    require(_integer(seconds, 5, 120) and _integer(declared["repetitions"], 1, 3)
            and declared == {"name": "sql", "suite_sha256": plan.identity,
                             "repetitions": report["repetitions"], "turn_seconds": seconds,
                             "tasks": [{"id": task.name, "family": task.family, "rule": task.rule,
                                        "task_sha256": stamp(task.identity)} for task in plan.tasks]}
            and report["settings"]["limits_sha256"] == stamp([seconds, report["repetitions"], len(plan.tasks)]),
            "benchmark plan disagrees with reviewed SQL terms")
    families = receipt["families"]
    _shape(families, {"sql"})
    _shape(families["sql"], {"pass", "fail", "unknown", "limited"})
    require(all(_integer(n, 0, 18) for n in families["sql"].values())
            and families == _benchmark_plans.family_summary(report, plan),
            "benchmark family summary disagrees with trials")
    context = stamp(_sql_suite.SAMPLE)
    for name, case in cases.items():
        require(case["prompt_sha256"] == stamp(known[name].prompt)
                and case["context_sha256"] == context, "case inputs do not match the known SQL suite")
    expected = {(case_id, index): trial for case_id, case in cases.items()
                for index, trial in enumerate(case["trials"], 1)}
    counts = Counter(trial["status"] for trial in expected.values())
    expected_exit = 2 if counts["unknown"] or counts["limited"] else 1 if counts["fail"] else 0
    require(type(receipt["counts"]) is dict and all(_integer(n, 1, 18) for n in receipt["counts"].values())
            and receipt["counts"] == dict(counts) and _integer(receipt["exit_code"], 0, 2)
            and receipt["exit_code"] == expected_exit, "benchmark counts disagree with trials")
    raw = receipt["trials"]
    require(type(raw) is list and len(raw) <= len(expected), "invalid benchmark trial metrics")
    observed = {}
    for item in raw:
        _shape(item, {"case", "repetition", "outcome", "usage"})
        require(isinstance(item["case"], str) and _integer(item["repetition"], 1, 3), "invalid trial identity")
        key = item["case"], item["repetition"]
        require(key in expected and key not in observed, "duplicate or unknown trial metrics")
        trial, reason = expected[key], item["outcome"]
        require(_in(reason, _BENCH_REASONS[trial["status"]]), "trial metrics contradict recorded outcome")
        require((trial["elapsed_ms"] is None) == (reason == "native_preflight_failed"),
                "trial metrics contradict recorded timing")
        observed[key] = _tokens(item["usage"])
    for key, trial in expected.items():
        require((trial["elapsed_ms"] is None and trial["status"] == "unknown") or key in observed,
                "elapsed or completed trial lacks metrics")
    if "comparison" in receipt:
        _validate_benchmark_comparison(receipt["comparison"], report, counts, len(expected))
    trials = [{"case": case, "attempt": n, "outcome": trial["status"], "elapsed_ms": trial["elapsed_ms"],
               "usage": observed.get((case, n))} for (case, n), trial in expected.items()]
    return {"kind": "operator_benchmark_receipt_untrusted", "source_commit": SOURCE_COMMIT,
            "evidence_kind": report["kind"], "scope": "bundled public SQL smoke tasks; descriptive only",
            "trials": trials, "billing": "not observed", "provider_serving_attested": False}


def _receipt(path):
    if path is None:
        raw = sys.stdin.buffer.read(64 * 1024 + 1)
        require(len(raw) <= 64 * 1024, "receipt exceeds local size bound")
    else:
        raw = read_file(path, 64 * 1024)
    result = strict_json(raw)
    require(type(result) is dict, "expected JSON object receipt")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    setup = actions.add_parser("stage", help="prepare entirely local assets")
    setup.add_argument("--area", type=Path, required=True)
    setup.add_argument("--git-exec", type=Path, required=True)
    grade = actions.add_parser("check", help="independently grade files without starting an agent")
    grade.add_argument("--area", type=Path, required=True)
    red = actions.add_parser("sanitize", help="strip a captured public CLI receipt of identifiers")
    red.add_argument("receipt", type=Path, nargs="?", help="omit for bounded standard input")
    red.add_argument("--kind", choices=("native", "benchmark"), default="native")
    args = parser.parse_args()
    try:
        if args.action == "stage":
            result = stage(args.area, args.git_exec)
        elif args.action == "check":
            result = check(args.area)
        else:
            redact = redact_native_receipt if args.kind == "native" else redact_benchmark_receipt
            result = redact(_receipt(args.receipt))
    except (ValueError, TypeError, RecursionError, OSError, subprocess.SubprocessError):
        result = {"error": "offline qualification kit failed validation", "exit_code": 2}
    print(json.dumps(result, sort_keys=True))
    return result.get("exit_code", 0)


if __name__ == "__main__":
    raise SystemExit(main())
