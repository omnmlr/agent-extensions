from fractions import Fraction
from itertools import product
from math import comb
import json
import subprocess
import sys
import unittest

from agent_extensions.evidence.detection import compare
from agent_extensions.evidence.planning import plan_detection


def _report(changes, day, repeats):
    cases = []
    for i, change in enumerate(changes):
        count = max(0, -change) if day == 1 else max(0, change)
        cases.append({
            "id": f"t{i}", "prompt_sha256": f"{i:064x}", "context_sha256": "a" * 64,
            "trials": [{"status": "pass" if t < count else "fail", "elapsed_ms": None}
                       for t in range(repeats)],
        })
    return {
        "schema": "ae.eval.v1", "kind": "fixture", "run": f"r{day}",
        "recorded_at": f"2026-01-0{day}T00:00:00Z",
        "suite_sha256": "b" * 64, "repetitions": repeats, "cases": cases,
        "settings": {
            "agent": "none", "provider": "fixture", "model": "synthetic",
            "model_version": "control-1", "reasoning": "none",
            **{f"{field}_sha256": "c" * 64 for field in (
                "tools", "sampler", "harness", "environment", "limits", "grader"
            )},
        },
    }


class PlanningTests(unittest.TestCase):
    def oracle(self, tasks, changed, repeats, chance, family):
        lower = upper = Fraction()
        p = Fraction(chance, 100)
        for loss in range(changed + 1):
            weight = comb(changed, loss) * p**loss * (1-p)**(changed-loss)
            events = []
            for magnitude in ((1, repeats), (repeats, 1)):
                scores = [-magnitude[0]]*loss + [magnitude[1]]*(changed-loss) + [0]*(tasks-changed)
                result = compare(_report(scores, 1, repeats), _report(scores, 2, repeats),
                                 planned_comparisons=family)
                events.append(result["verdict"] == "observed_regression")
            lower += weight*all(events)
            upper += weight*any(events)
        return float(lower), float(upper)

    def test_scenarios_bound_detector_using_actual_compared_reports(self):
        for tasks, changed, repeats, chance, family in product(
            (12, 40), (0, 5, 6, 9, 12), (1, 2, 3), (0, 50, 75, 100), (1, 10)
        ):
            result = plan_detection(tasks, changed, chance, repetitions=repeats,
                                    planned_comparisons=family)
            self.assertEqual(
                (result["regression_alert_probability_lower"],
                 result["regression_alert_probability_upper"]),
                self.oracle(tasks, changed, repeats, chance, family),
            )

    def test_single_repeat_known_tail_and_effect_gate(self):
        found = plan_detection(12, 12, 75)
        expected = Fraction(sum(comb(12, k) * 3**k for k in (10, 11, 12)), 4**12)
        self.assertEqual(found["regression_alert_probability_lower"], float(expected))
        self.assertEqual(found["regression_alert_probability_upper"], float(expected))
        impossible = plan_detection(200, 6, 100)
        self.assertEqual(impossible["sign_gate_probability"], 1.0)
        self.assertIsNone(impossible["minimum_worse_tasks_possible_alert"])
        self.assertEqual(impossible["regression_alert_probability_upper"], 0.0)

    def test_rounded_probabilities_do_not_imply_impossibility_or_certainty(self):
        low = plan_detection(2048, 2048, 1)
        self.assertEqual(low["regression_alert_probability_upper"], 0.0)
        self.assertIn("regression_alert_probability_upper", low["rounded_to_probability_endpoint"])
        self.assertIsNotNone(low["minimum_worse_tasks_possible_alert"])
        high = plan_detection(2048, 2048, 99)
        self.assertEqual(high["regression_alert_probability_lower"], 1.0)
        self.assertIn("regression_alert_probability_lower", high["rounded_to_probability_endpoint"])
        exact = plan_detection(2048, 2048, 100)
        self.assertEqual(exact["rounded_to_probability_endpoint"], [])

    def test_cli_is_read_only_and_invalid_arguments_are_rejected(self):
        def run(*args):
            return subprocess.run(
                [sys.executable, "-m", "agent_extensions", "detect-plan", *args],
                check=False, capture_output=True, text=True, timeout=10,
            )
        common = ("--tasks", "100", "--changed", "20", "--worse-percent", "75")
        ok = run(*common, "--repetitions", "3")
        self.assertEqual(ok.returncode, 0, ok.stderr)
        result = json.loads(ok.stdout)
        self.assertEqual((result["minimum_worse_tasks_possible_alert"],
                          result["minimum_worse_tasks_guaranteed_alert"]), (15, 19))
        for args in (("--changed", "-1"), ("--tasks", "2049"),
                     ("--worse-percent", "101"), ("--repetitions", "129"),
                     ("--planned-comparisons", "1001")):
            with self.subTest(args=args):
                self.assertEqual(run(*common, *args).returncode, 2)
        self.assertEqual(run("--tasks", "12", "--changed", "8").returncode, 2)
