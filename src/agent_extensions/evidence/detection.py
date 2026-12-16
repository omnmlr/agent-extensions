"""A matched, task-level sign test. Never infer provider intent from a score."""

from collections import Counter
from datetime import datetime
from hashlib import sha256
import math
from pathlib import Path
import re
from statistics import NormalDist, median

from ._benchmark_plans import family_summary, known_plan
from ._input import LABEL, MIB, SHA256, matches, read_file, require, strict_json
from ._sql_suite import LEGACY_SUITE_SHA256, suite_identity

_NAMES = {"agent", "provider", "model", "model_version", "reasoning"}
_DIGESTS = {"tools_sha256", "sampler_sha256", "harness_sha256",
            "environment_sha256", "limits_sha256", "grader_sha256"}
_FIELDS = {"schema", "kind", "run", "recorded_at", "suite_sha256", "settings",
           "repetitions", "cases"}
_UTC = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ")
_SETTING = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:/+@-]{0,191}")
_FLOATING = re.compile(
    r"(?:^|[_.:/+@-])(?:latest|unknown|floating|default|current|rolling|stable|auto|unpinned)$",
    re.IGNORECASE,
)
_ALPHA = 0.05
_MAX_PLANNED = 1000
_MIN_DIFFERENCE = 0.05


def validate_report(report: dict) -> dict:
    require(isinstance(report, dict) and report.keys() == _FIELDS and
            report["schema"] == "ae.eval.v1", "expected an ae.eval.v1 report")
    require(report["kind"] in ("fixture", "measurement") and matches(LABEL, report["run"])
            and matches(SHA256, report["suite_sha256"]), "invalid run metadata")
    require(matches(_UTC, report["recorded_at"]), "expected UTC timestamp YYYY-MM-DDTHH:MM:SSZ")
    try:
        datetime.fromisoformat(report["recorded_at"])
    except ValueError:
        raise ValueError("invalid timestamp") from None
    cfg = report["settings"]
    require(isinstance(cfg, dict) and cfg.keys() == _NAMES | _DIGESTS,
            "missing or unrecognized matching settings")
    for field in _NAMES:
        require(matches(_SETTING, cfg[field]), "invalid matching setting")
    for field in _DIGESTS:
        require(matches(SHA256, cfg[field]), "invalid matching digest")
    cases = report["cases"]
    repeats = report["repetitions"]
    require(isinstance(cases, list) and 1 <= len(cases) <= 2048
            and type(repeats) is int and 1 <= repeats <= 128
            and repeats * len(cases) <= 8192, "invalid case or repetition count")
    by_id, unique = {}, set()
    for case in cases:
        require(isinstance(case, dict) and case.keys() == {
            "id", "prompt_sha256", "context_sha256", "trials"
        } and matches(LABEL, case["id"]) and case["id"] not in by_id, "invalid or duplicate case")
        inputs = case["prompt_sha256"], case["context_sha256"]
        require(all(matches(SHA256, h) for h in inputs) and inputs not in unique,
                "invalid or duplicated prompt/context pair; group repeated trials")
        unique.add(inputs)
        trials = case["trials"]
        require(isinstance(trials, list) and len(trials) == repeats, "incomplete trial list")
        for trial in trials:
            require(isinstance(trial, dict) and trial.keys() == {"status", "elapsed_ms"}
                    and trial["status"] in ("pass", "fail", "unknown", "limited"),
                    "invalid trial status or fields")
            elapsed = trial["elapsed_ms"]
            require(elapsed is None or type(elapsed) is int and 0 <= elapsed <= 2**53 - 1,
                    "elapsed_ms must be null or nonnegative integer milliseconds")
        by_id[case["id"]] = case
    return by_id


def _unmatched(left, right, before, after) -> list[str]:
    differences = []
    for key in ("kind", "suite_sha256", "repetitions"):
        if left[key] != right[key]:
            differences.append(key)
    if left["run"] == right["run"] or left["recorded_at"] >= right["recorded_at"]:
        differences.append("run_order")
    if any(_FLOATING.search(run["settings"][key]) for run in (left, right)
           for key in ("model", "model_version")):
        differences.append("unpinned_model_version")
    for field in sorted(_NAMES | _DIGESTS):
        if left["settings"][field] != right["settings"][field]:
            differences.append(field)
    if before.keys() != after.keys():
        differences.append("case_set")
    for key in ("prompt_sha256", "context_sha256"):
        if any(before[c][key] != after[c][key] for c in before.keys() & after.keys()):
            differences.append(key)
    return differences


def matching_differences(baseline: dict, candidate: dict) -> list[str]:
    """Preflight strictly matched report identity without grading or inference."""
    return _unmatched(baseline, candidate, validate_report(baseline), validate_report(candidate))


def _sign_test(losses: int, gains: int) -> dict:
    """Two-sided exact sign test, Wilson CI for Pr(loss | non-tie), not mean score."""
    n = losses + gains
    if not n:
        return {"p_two_sided": None, "p_upper_bound": False, "loss_share_ci95": None}
    # Sum the smaller binomial tail using exact integers, only rounding at display.
    term = tail = 1
    for k in range(1, min(losses, gains) + 1):
        term = term * (n - k + 1) // k
        tail += term
    p = min(1.0, (2 * tail) / (1 << n))
    z = NormalDist().inv_cdf(1 - _ALPHA / 2)
    fraction = losses / n
    center = fraction + z**2 / (2 * n)
    radius = z * math.sqrt((fraction * (1 - fraction) + z**2 / (4 * n)) / n)
    denom = 1 + z**2 / n
    return {"p_two_sided": max(1e-300, p), "p_upper_bound": p < 1e-300, "loss_share_ci95": [
        0.0 if not losses else (center - radius) / denom,
        1.0 if not gains else (center + radius) / denom,
    ]}


def _summary(cases: dict) -> dict:
    outcomes = [trial for case in cases.values() for trial in case["trials"]]
    counts = Counter(t["status"] for t in outcomes)
    times = [t["elapsed_ms"] for t in outcomes if t["elapsed_ms"] is not None]
    missing = counts["unknown"] + counts["limited"]
    return {
        "trials": len(outcomes), "passes": counts["pass"], "failures": counts["fail"],
        "limited": counts["limited"], "unknown": counts["unknown"],
        "pass_rate": None if missing else counts["pass"] / len(outcomes),
        "timed_trials": len(times),
        "median_elapsed_ms": median(times) if len(times) == len(outcomes) else None,
    }


def _twice_median(values: list[int]) -> int:
    """Exact integer arithmetic, including half-unit medians."""
    ordered = sorted(values)
    return ordered[len(ordered) // 2] + ordered[(len(ordered) - 1) // 2]


def _paired_timing(before: dict, after: dict) -> dict:
    """Compare successful task timings without pairing arbitrary repeat positions."""
    deltas = []
    outcome_excluded = untimed = 0
    for key, case in before.items():
        a, b = case["trials"], after[key]["trials"]
        if any(trial["status"] != "pass" for trials in (a, b) for trial in trials):
            outcome_excluded += 1
            continue
        left = [trial["elapsed_ms"] for trial in a]
        right = [trial["elapsed_ms"] for trial in b]
        if None in left or None in right:
            untimed += 1
            continue
        # Double the medians while computing deltas: even-sized tasks can have
        # half-millisecond medians. Keep comparisons exact until JSON display.
        deltas.append(_twice_median(right) - _twice_median(left))
    paired = len(deltas)
    full_coverage = paired > 0 and untimed == 0
    # The median of half-integer deltas can itself be a quarter millisecond.
    delta = _twice_median(deltas) / 4 if full_coverage else None
    return {
        "scope": "tasks with all trials passing in both runs",
        "eligible_tasks": paired + untimed,
        "timed_tasks": paired,
        "untimed_eligible_tasks": untimed,
        "outcome_excluded_tasks": outcome_excluded,
        "median_task_delta_ms": delta,
        "faster_tasks": sum(d < 0 for d in deltas) if full_coverage else None,
        "slower_tasks": sum(d > 0 for d in deltas) if full_coverage else None,
        "tied_tasks": deltas.count(0) if full_coverage else None,
    }


def _threshold(planned_comparisons: int) -> tuple[float, int]:
    require(type(planned_comparisons) is int and 1 <= planned_comparisons <= _MAX_PLANNED,
            "planned comparisons must be an integer from 1 to 1000")
    alpha = _ALPHA / planned_comparisons
    # The smallest possible two-sided sign-test p with n changing tasks is 2**(1-n).
    return alpha, 2 + math.floor(-math.log2(alpha))


def compare(left: dict, right: dict, *, planned_comparisons: int = 1) -> dict:
    alpha, minimum_non_tied = _threshold(planned_comparisons)
    before, after = validate_report(left), validate_report(right)
    differences = _unmatched(left, right, before, after)
    base, candidate = _summary(before), _summary(after)
    output = {"kind": left["kind"] if left["kind"] == right["kind"] else "mixed",
              "cause": "unknown",
              "baseline": base, "candidate": candidate}
    if planned_comparisons > 1:
        output["planned_family"] = {
            "planned_comparisons": planned_comparisons, "family_alpha": _ALPHA,
            "method": "bonferroni", "scope": "only valid for a fixed predeclared family",
        }
    if differences:
        return {**output, "verdict": "incomparable", "mismatches": differences, "exit_code": 2}
    if left["suite_sha256"] in {LEGACY_SUITE_SHA256, suite_identity()}:
        complete = base["pass_rate"] is not None and candidate["pass_rate"] is not None
        output.pop("planned_family", None)
        return {**output, "verdict": "matched_descriptive" if complete else "incomplete",
                "exit_code": 0 if complete else 2,
                "pass_count_delta": candidate["passes"] - base["passes"] if complete else None,
                "interpretation": "Bundled SQL tasks share one fixture family. Descriptive only; cause unknown."}
    plan = known_plan(left)
    if plan is not None and plan.name != "sql":
        lfamilies, rfamilies = family_summary(left, plan), family_summary(right, plan)
        families = {}
        for name, a in lfamilies.items():
            b = rfamilies[name]
            complete = not (a["unknown"] or b["unknown"] or a["limited"] or b["limited"])
            families[name] = {"baseline": a, "candidate": b,
                              "pass_count_delta": b["pass"] - a["pass"] if complete else None}
        complete = all(x["pass_count_delta"] is not None for x in families.values())
        output.pop("planned_family", None)  # No inference for these public and dependent cases.
        return {**output, "plan": plan.name, "families": families,
                "verdict": "matched_descriptive" if complete else "incomplete",
                "exit_code": 0 if complete else 2,
                "interpretation": "Public related tasks; per-family deltas only. No significance or provider attribution."}
    if base["pass_rate"] is None or candidate["pass_rate"] is None:
        return {**output, "verdict": "incomplete", "exit_code": 2}

    def passes(case):
        return sum(t["status"] == "pass" for t in case["trials"])

    changes = [passes(after[c]) - passes(before[c]) for c in before]
    losses = sum(d < 0 for d in changes)
    gains = sum(d > 0 for d in changes)
    test = _sign_test(losses, gains)
    p = test["p_two_sided"]
    signal = p is not None and p < alpha
    delta = sum(changes) / base["trials"]
    verdict, code = "no_signal", 0
    if len(changes) < minimum_non_tied:
        verdict, code = "insufficient_tasks", 2
    elif signal and losses > gains and delta <= -_MIN_DIFFERENCE:
        verdict, code = "observed_regression", 1
    elif signal and gains > losses and delta >= _MIN_DIFFERENCE:
        verdict = "observed_improvement"
    return {
        **output, "verdict": verdict, "exit_code": code, "tasks": len(changes),
        "losses": losses, "gains": gains, "ties": changes.count(0),
        "non_tied_tasks": losses + gains, "minimum_non_tied_for_alpha": minimum_non_tied,
        "pass_rate_delta": delta, "minimum_absolute_delta": _MIN_DIFFERENCE,
        "paired_timing": _paired_timing(before, after),
        "test": "paired task sign, excluding ties", "alpha": alpha, **test,
        "interpretation": "Observed outcomes only. No signal is not proof of equivalence. Cause unknown.",
    }


def _report_and_capture(raw: bytes) -> tuple[dict, str | None]:
    payload = strict_json(raw)
    if not isinstance(payload, dict) or payload.get("schema") != "ae.benchmark.result.v1":
        return payload, None  # External graders may supply an ae.eval.v1 report directly.
    require(payload.keys() == {"schema", "report", "counts", "plan_pinned", "evidence_sha256",
                               "exit_code"} and type(payload["plan_pinned"]) is bool
            and matches(SHA256, payload["evidence_sha256"]), "invalid benchmark envelope")
    cases = validate_report(payload["report"])
    observed = Counter(t["status"] for case in cases.values() for t in case["trials"])
    counts = payload["counts"]
    require(isinstance(counts, dict) and counts.keys() == {"pass", "fail", "unknown"}
            and all(type(n) is int and n >= 0 for n in counts.values())
            and Counter(counts) == observed, "benchmark counts contradict trial outcomes")
    expected = 2 if counts["unknown"] else 1 if counts["fail"] else 0
    require(type(payload["exit_code"]) is int and payload["exit_code"] == expected,
            "benchmark exit code contradicts trial outcomes")
    # Unknown artifacts may contribute only a placeholder, not observed bytes.
    capture = payload["evidence_sha256"] if counts["unknown"] == 0 else None
    return payload["report"], capture


def detect(baseline: Path, candidate: Path, *, planned_comparisons: int = 1,
           capture_digest_relation: bool = False) -> dict:
    _threshold(planned_comparisons)  # Reject invalid budgets before reading files.
    require(type(capture_digest_relation) is bool, "capture digest relation must be a boolean")
    raw_a, raw_b = read_file(baseline, 4 * MIB), read_file(candidate, 4 * MIB)
    left, left_capture = _report_and_capture(raw_a)
    right, right_capture = _report_and_capture(raw_b)
    result = compare(left, right, planned_comparisons=planned_comparisons)
    result.update(baseline_sha256=sha256(raw_a).hexdigest(), candidate_sha256=sha256(raw_b).hexdigest())
    if capture_digest_relation:
        relation = "unknown"
        if (left_capture is not None and right_capture is not None
                and left["suite_sha256"] == right["suite_sha256"]):
            relation = "same" if left_capture == right_capture else "different"
        result["reported_capture_digest_relation"] = relation
    return result
