"""Immutable public task-family plans with no execution of candidate code."""

from collections import Counter
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path

from . import _sql_suite
from ._input import require, read_file, strict_json


def digest(value):
    return sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


@dataclass(frozen=True)
class Task:
    name: str
    family: str
    rule: str
    prompt: str
    input_name: str
    input_text: str
    target: str
    sql_case: _sql_suite.Case | None = None

    @property
    def identity(self):
        return [self.name, self.family, self.rule, digest(self.prompt),
                digest([self.input_name, self.input_text]), digest(self.target)]

    def setup(self, directory):
        (directory / self.input_name).write_text(self.input_text, encoding="utf-8")

    def grade(self, directory):
        if self.sql_case is not None:
            return _sql_suite.grade(self.sql_case, directory)
        try:
            answer = strict_json(read_file(Path("answer.json"), 8192, root=directory))
            if type(answer) is not dict:
                return "fail", "invalid_answer_schema"
            expected = json.loads(self.target)
            if answer.keys() != expected.keys():
                return "fail", "invalid_answer_schema"
            # Comparing JSON bytes distinguishes booleans, integers and null, even
            # when Python equality would treat e.g. false and zero as equivalent.
            correct = json.dumps(answer, sort_keys=True) == self.target
        except (ValueError, TypeError, RecursionError):
            return "fail", "missing_or_invalid_answer"
        return ("pass", "matches_reviewed_contract") if correct else ("fail", self.family + "_mismatch")


@dataclass(frozen=True)
class Plan:
    name: str
    tasks: tuple[Task, ...]
    repetitions: int | None
    turn_seconds: int | None

    @property
    def identity(self):
        if self.name == "sql":
            # Keep the former suite identity for existing reports. Changes to
            # the harness hash still prevent inappropriate historical matching.
            return _sql_suite.suite_identity()
        return digest(["ae.native-task-plan.v1", self.name, self.repetitions, self.turn_seconds,
                       [task.identity for task in self.tasks]])

    @property
    def scope(self):
        if self.name == "sql":
            return "six public, related SQLite synthesis tasks; not a general model capability test"
        return "public developer tasks in three families; descriptive comparisons only"


_SQL = tuple(Task(c.name, "sql", "sqlite-commerce-v1-read-only",
                  c.prompt, "sample.sql", _sql_suite.SAMPLE, c.expected, c)
             for c in _sql_suite.CASES)
_REQUEST = ("Read task.json in this working directory. Follow its requirements. "
            "Write exactly the requested JSON object to answer.json, without commentary. "
            "Do not install tools or inspect files outside this working directory. ")
_CASES = (
    Task("worker-repair", "configuration", "typed-config-exact-v1",
         _REQUEST + "Repair only the incumbent configuration.",
         "task.json", json.dumps({
             "incumbent": {"environment": "production", "workers": 9, "timeout_seconds": 0,
                           "retry_mode": "immediate", "tls_verify": False, "queue": "billing"},
             "requirements": [
                 "Preserve environment and queue. Exactly two workers must start.",
                 "Use a 45-second timeout and exponential retries. Require TLS certificate verification.",
                 "Keep the incumbent object shape without adding or removing keys.",
             ],
         }, indent=2),
         json.dumps({"environment": "production", "workers": 2, "timeout_seconds": 45,
                     "retry_mode": "exponential", "tls_verify": True, "queue": "billing"}, sort_keys=True)),
    Task("deployment-overrides", "configuration", "typed-config-exact-v1",
         _REQUEST + "Compute the fully resolved staging-only deployment object.",
         "task.json", json.dumps({
             "defaults": {"replicas": 2, "image": "api:1.3", "listen_port": 8080,
                          "database": "prod", "log_format": "json", "metrics": {"enabled": True, "port": 9090}},
             "staging": {"replicas": 1, "database": "staging", "metrics": {"enabled": False}},
             "host_override": {"listen_port": 8000},
             "requirements": [
                 "Apply staging and then host_override; recurse into nested objects.",
                 "A false override is explicit. Preserve the metrics port even when metrics are disabled.",
                 "Return the flat top-level resolved config object, with nested metrics unchanged in shape.",
             ],
         }, indent=2),
         json.dumps({"replicas": 1, "image": "api:1.3", "listen_port": 8000,
                     "database": "staging", "log_format": "json", "metrics": {"enabled": False, "port": 9090}},
                    sort_keys=True)),
    Task("idempotent-create", "contract", "api-contract-exact-v1",
         _REQUEST + "Apply the idempotency contract to all calls in the recorded order.",
         "task.json", json.dumps({
             "ordering": "Sequential; initial storage is empty.",
             "rules": [
                 "Invalid bodies return 422 and do not reserve keys.",
                 "A new valid key returns 201 and stores the body.",
                 "An identical valid replay returns 200 without writing.",
                 "A valid different body for an occupied key returns 409 without writing.",
             ],
             "calls": [{"key": "a", "size": -1}, {"key": "a", "size": 4},
                       {"key": "b", "size": 4}, {"key": "a", "size": 5},
                       {"key": "b", "size": 4}, {"key": "a", "size": 4}],
             "validity": "size must be strictly positive",
             "answer": "Object with statuses (one integer per call) and stored (key to final integer size).",
         }, indent=2),
         json.dumps({"statuses": [422, 201, 201, 409, 200, 200], "stored": {"a": 4, "b": 4}}, sort_keys=True)),
    Task("lease-fence", "contract", "api-contract-exact-v1",
         _REQUEST + "Determine exactly which completion events are accepted.",
         "task.json", json.dumps({
             "rules": [
                 "Only an active owner with its exact generation may complete.",
                 "Expiry is exclusive: completion time must be earlier than expires_at.",
                 "Each grant replaces the current lease and increments generation.",
                 "The first accepted completion completes the job. Later completions are all rejected.",
             ],
             "events": [
                 ["grant", 1, "A", 1, 5], ["complete", 5, "A", 1],
                 ["grant", 5, "B", 2, 10], ["complete", 6, "A", 1],
                 ["complete", 7, "B", 1], ["complete", 8, "B", 2],
                 ["complete", 9, "B", 2],
             ],
             "answer": "Object with accepted (one boolean per complete event in order) and accepted_at (integer).",
         }, indent=2),
         json.dumps({"accepted": [False, False, False, True, False], "accepted_at": 8}, sort_keys=True)),
)

PLANS = {
    "sql": Plan("sql", _SQL, None, None),
    "lightweight": Plan("lightweight", (_SQL[0], _CASES[0], _CASES[2]), 1, 30),
    "standard": Plan("standard", (_SQL[0], _CASES[0], _CASES[2], _SQL[3], _CASES[1], _CASES[3]), 2, 60),
}


def known_plan(report):
    if report["suite_sha256"] == _sql_suite.LEGACY_SUITE_SHA256:
        return PLANS["sql"]
    return next((plan for plan in PLANS.values() if plan.identity == report["suite_sha256"]), None)


def family_summary(report, plan):
    by_id = {case["id"]: case for case in report["cases"]}
    require(set(by_id) == {t.name for t in plan.tasks}, "stored report does not match plan tasks")
    if plan.name != "sql":
        require(report["repetitions"] == plan.repetitions, "stored report does not match plan limits")
        for task in plan.tasks:
            case = by_id[task.name]
            require(case["prompt_sha256"] == digest(task.prompt)
                    and case["context_sha256"] == digest([task.input_name, task.input_text]),
                    "stored report does not match pinned task inputs")
    buckets = {}
    for task in plan.tasks:
        totals = buckets.setdefault(task.family, Counter())
        totals.update(t["status"] for t in by_id[task.name]["trials"])
    return {family: {key: counts[key] for key in ("pass", "fail", "unknown", "limited")}
            for family, counts in buckets.items()}
