"""Exact small-sample control: repeated outputs are copies, not independent tasks."""

from fractions import Fraction
from hashlib import sha256
import json
from math import comb

from agent_extensions.evidence.detection import compare

TASKS, REPEATS = 12, 3


def batch(losses: int, day: int) -> dict:
    cases = []
    for i in range(TASKS):
        passes = (i < losses) == (day == 1)
        cases.append({
            "id": f"t{i}", "context_sha256": "a" * 64,
            "prompt_sha256": sha256(f"fixture-{i}".encode()).hexdigest(),
            "trials": [{"status": "pass" if passes else "fail", "elapsed_ms": None}
                       for _ in range(REPEATS)],
        })
    fields = ("tools", "sampler", "harness", "environment", "limits", "grader")
    return {
        "schema": "ae.eval.v1", "kind": "fixture", "run": f"run-{day}",
        "recorded_at": f"2026-01-0{day}T00:00:00Z", "suite_sha256": "b" * 64,
        "settings": {
            "agent": "none", "provider": "fixture", "model": "synthetic",
            "model_version": "control-1", "reasoning": "none",
            **{f"{field}_sha256": "c" * 64 for field in fields},
        },
        "cases": cases, "repetitions": REPEATS,
    }


def calibration(probability_of_task_loss: Fraction) -> dict:
    # Enumerate loss counts weighted by their exact number of sign assignments.
    pooled, clustered = Fraction(), Fraction()
    for k in range(TASKS + 1):
        probability = (comb(TASKS, k) * probability_of_task_loss**k
                       * (1 - probability_of_task_loss)**(TASKS - k))
        if compare(batch(k, 1), batch(k, 2))["verdict"] == "observed_regression":
            clustered += probability
        # Deliberately wrong independence assumption. Same two-sided alpha and
        # practical threshold, but counts three identical trials per task.
        n = TASKS * REPEATS
        losses = k * REPEATS
        tail = sum(comb(n, j) for j in range(losses, n + 1))
        if (2 * losses - n) / n >= 0.05 and Fraction(2 * tail, 2**n) < Fraction(1, 20):
            pooled += probability
    return {"probability_of_task_loss": float(probability_of_task_loss),
            "regression_alert_rate": {"paired_tasks": float(clustered),
                                      "naive_repeats": float(pooled)}}


if __name__ == "__main__":
    print(json.dumps({
        "kind": "fixture", "independent_tasks": TASKS, "identical_repeats_per_task": REPEATS,
        "null": calibration(Fraction(1, 2)), "alternative": calibration(Fraction(3, 4)),
    }, indent=2))
