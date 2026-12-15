"""Create a tiny regression-control example under a new directory. No model is called."""

import argparse
from hashlib import sha256
import json
from pathlib import Path


def digest(s):
    return sha256(s.encode("utf-8")).hexdigest()


def make_fixture(dest: Path) -> None:
    dest.mkdir(mode=0o700, exist_ok=False)
    previous, current = dest / "before", dest / "after"
    previous.mkdir()
    current.mkdir()
    settings = {
        "agent": "synthetic", "provider": "none", "model": "fixture",
        "model_version": "fixture-1", "reasoning": "none",
        **{key + "_sha256": digest("fixture-" + key) for key in
           ("tools", "sampler", "harness", "environment", "limits", "grader")},
    }
    plan = {"schema": "ae.benchmark.v1", "kind": "fixture",
            "settings": settings, "repetitions": 3, "cases": []}
    for i in range(12):
        name = f"sum-{i}"
        target = i + 2
        plan["cases"].append({
            "id": name, "prompt_sha256": digest(f"Return the sum {i} + 2 as JSON."),
            "context_sha256": digest("fixture"), "criterion": {"at": ["sum"], "equals": target},
        })
        for repeat in range(1, 4):
            filename = f"{name}.{repeat}.json"
            (previous / filename).write_text(json.dumps({"sum": target}), encoding="utf-8")
            # Deliberately inject one error in each of eight distinct task clusters.
            actual = target - 1 if i < 8 and repeat == 1 else target
            (current / filename).write_text(json.dumps({"sum": actual}), encoding="utf-8")
    (dest / "plan.json").write_text(json.dumps(plan, indent=2), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="New directory, must not exist")
    make_fixture(parser.parse_args().directory)
