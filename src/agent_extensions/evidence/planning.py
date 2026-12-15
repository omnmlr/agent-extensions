"""Scenario planning for the observed regression gate, not model execution."""

from ._input import require
from .detection import _threshold


def _critical_losses(changed: int, comparisons: int) -> int | None:
    """First loss count that rejects the fair-sign null towards deterioration."""
    term = tail = 1
    denominator = 1 << changed
    last_good_gains = None
    # 2*tail / 2**m < 0.05/family. Equality does not reject.
    for gains in range((changed + 1) // 2):
        if 40 * comparisons * tail >= denominator:
            break
        last_good_gains = gains
        term = term * (changed - gains) // (gains + 1)
        tail += term
    return None if last_good_gains is None else changed - last_good_gains


def _tail_count(n: int, at_least: int | None, percent: int) -> int:
    if at_least is None or at_least > n:
        return 0
    if at_least <= 0 or percent == 100:
        return 100**n
    if percent == 0:
        return 0
    # Sum the upper tail in integers before rounding at display.
    good, bad = percent, 100 - percent
    term = good**n
    total = term
    for k in range(n, at_least, -1):
        term = term * k * bad // ((n - k + 1) * good)
        total += term
    return total


def plan_detection(tasks: int, changed: int, worse_percent: int, *,
                   repetitions: int = 1, planned_comparisons: int = 1) -> dict:
    """Bound alert probability under explicitly specified independent signs."""
    alpha, _ = _threshold(planned_comparisons)
    require(type(tasks) is int and 1 <= tasks <= 2048
            and type(repetitions) is int and 1 <= repetitions <= 128
            and tasks * repetitions <= 8192, "invalid total task or repetition count")
    require(type(changed) is int and 0 <= changed <= tasks,
            "changed tasks must be an integer from zero to total tasks")
    require(type(worse_percent) is int and 0 <= worse_percent <= 100,
            "hypothetical worse percent must be an integer from zero to 100")

    critical = _critical_losses(changed, planned_comparisons)
    # If k tasks lost and m-k gained, total lost passes lie in
    # [k - r(m-k), r*k - (m-k)]. The denominator is N*r, including ties.
    required_lost_passes = (tasks * repetitions + 19) // 20

    def clamp(k: int) -> int | None:
        if critical is None:
            return None
        threshold = max(critical, k)
        return threshold if threshold <= changed else None

    possible = clamp((required_lost_passes + changed + repetitions) // (repetitions + 1))
    guaranteed = clamp(
        (required_lost_passes + repetitions * changed + repetitions) // (repetitions + 1)
    )
    denominator = 100**changed
    weighted_counts = {
        "sign_gate_probability": _tail_count(changed, critical, worse_percent),
        "regression_alert_probability_lower": _tail_count(changed, guaranteed, worse_percent),
        "regression_alert_probability_upper": _tail_count(changed, possible, worse_percent),
    }
    probabilities = {key: count / denominator for key, count in weighted_counts.items()}
    rounded = [key for key in probabilities if probabilities[key] in (0, 1)
               and 0 < weighted_counts[key] < denominator]
    return {
        "kind": "conditional_planning_scenario",
        "total_tasks": tasks, "hypothetical_changed_tasks": changed,
        "repetitions_per_task": repetitions,
        "hypothetical_worse_given_change_percent": worse_percent,
        "planned_comparisons": planned_comparisons, "alpha": alpha,
        "minimum_lost_passes_for_five_point_gate": required_lost_passes,
        "minimum_worse_tasks_sign_gate": critical,
        "minimum_worse_tasks_possible_alert": possible,
        "minimum_worse_tasks_guaranteed_alert": guaranteed,
        **probabilities,
        "rounded_to_probability_endpoint": rounded,
        "assumptions": (
            "Conditional on this many changing tasks, complete comparable reports, "
            "and independent change signs of the specified probability. Bounds allow "
            "each changed task to gain or lose between one and all repeat passes."
        ),
        "interpretation": (
            "Hypothetical planning bounds, not measured model power. No signal is "
            "not equivalence; run separate scenarios for different changed-task counts."
        ),
        "exit_code": 0,
    }
