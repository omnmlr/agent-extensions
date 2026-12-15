"""Grade captured outputs; never execute models, grader scripts or submitted artifacts."""

from hashlib import sha256
from pathlib import Path

from ._input import InputError, LABEL, MIB, SHA256, matches, read_file, require, strict_json
from .detection import validate_report
from .verification import evaluate, validate_check


def benchmark(plan: Path, root: Path, run: str, recorded_at: str, pin: str | None = None) -> dict:
    raw = read_file(plan, MIB)
    digest = sha256(raw).hexdigest()
    if pin is not None:
        require(matches(SHA256, pin) and pin == digest, "plan pin mismatch")
    spec = strict_json(raw)
    require(isinstance(spec, dict) and spec.keys() == {
        "schema", "kind", "settings", "repetitions", "cases"
    } and spec["schema"] == "ae.benchmark.v1", "expected an ae.benchmark.v1 plan")
    definitions, repeats = spec["cases"], spec["repetitions"]
    require(isinstance(definitions, list) and 1 <= len(definitions) <= 128 and
            type(repeats) is int and 1 <= repeats <= 128 and len(definitions) * repeats <= 1024,
            "benchmark requires 1 to 128 cases, 1 to 128 repeats, at most 1024 artifacts")
    cases, criteria, labels = [], {}, set()
    for definition in definitions:
        require(isinstance(definition, dict) and definition.keys() == {
            "id", "prompt_sha256", "context_sha256", "criterion"
        }, "invalid benchmark case")
        label = definition["id"]
        require(matches(LABEL, label) and len(label) <= 75 and label.lower() not in labels,
                "invalid or duplicate case label")
        labels.add(label.lower())
        rule = definition["criterion"]
        require(isinstance(rule, dict) and not (rule.keys() & {"file", "id"}),
                "criterion cannot supply a path or id")
        criteria[label] = {"file": f"{label}.1.json", "id": label, **rule}
        validate_check(criteria[label])
        cases.append({
            "id": label, "prompt_sha256": definition["prompt_sha256"],
            "context_sha256": definition["context_sha256"],
            "trials": [{"status": "unknown", "elapsed_ms": None} for _ in range(repeats)],
        })
    report = {"schema": "ae.eval.v1", "kind": spec["kind"], "run": run,
              "recorded_at": recorded_at, "suite_sha256": digest, "settings": spec["settings"],
              "repetitions": repeats, "cases": cases}
    validate_report(report)  # No submitted output is read until the full plan passes validation.
    allowance = 64 * MIB
    observed = sha256()
    totals = {"pass": 0, "fail": 0, "unknown": 0}
    for case in cases:
        label = case["id"]
        for index, trial in enumerate(case["trials"], 1):
            filename = f"{label}.{index}.json"
            try:
                data = read_file(Path(filename), min(allowance, MIB), root=root)
            except InputError:
                verdict, fingerprint = "unknown", "-"
            else:
                allowance -= len(data)
                fingerprint = sha256(data).hexdigest()
                verdict, _ = evaluate(criteria[label], data, fingerprint)
            totals[verdict] += 1
            trial["status"] = verdict
            observed.update(f"{filename}:{fingerprint}:{verdict}\n".encode("ascii"))

    return {"schema": "ae.benchmark.result.v1", "report": report,
            "plan_pinned": pin is not None, "evidence_sha256": observed.hexdigest(),
            "counts": totals, "exit_code": 2 if totals["unknown"] else 1 if totals["fail"] else 0}
