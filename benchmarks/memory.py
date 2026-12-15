"""Deterministic synthetic retrieval and task transfer, not LLM accuracy or token usage."""

import json
import platform
import random
import sqlite3
import statistics
import tempfile
from itertools import product
from pathlib import Path
from time import perf_counter_ns

from agent_extensions.memory import Memory

SERVICES = ("atlas", "cinder", "delta", "ember", "forge", "glacier", "harbor", "iris")
# Note term, explicit tag alias and a held-out synonym absent from the notes.
AREAS = (
    ("replay", "resume", "restart"),
    ("queue", "jobs", "backlog"),
    ("checkpoint", "save", "snapshot"),
    ("budget", "quota", "allowance"),
    ("verification", "validation", "inspection"),
    ("handoff", "transfer", "migration"),
)
SEED = 2718
BUDGET = {"limit": 3, "max_chars": 240}


def fixture(source):
    rng = random.Random(SEED)
    records, probes = [], []
    pairs = list(product(SERVICES, AREAS))
    for revision in range(1, 6):
        rng.shuffle(pairs)
        for service, (topic, alias, synonym) in pairs:
            text = f"{service}: policy revision {revision} for {topic}; allow {rng.randrange(2, 20)} attempts."
            item = source.remember(text, kind="decision", tags=[alias, f"rev{revision}"])
            records.append((item["id"], text))
            if revision == 5:
                for bucket, term in (("literal", topic), ("tagged_alias", alias), ("unseen_synonym", synonym)):
                    probes.append((bucket, f"{service} {term}", item["id"]))
    rng.shuffle(probes)
    return records, probes


def evaluate(source, probes, *, search):
    hits = {key: 0 for key, _, _ in probes}
    latencies, lengths = [], []
    for bucket, query, expected in probes:
        start = perf_counter_ns()
        result = source.recall(query if search else "", **BUDGET)
        latencies.append((perf_counter_ns() - start) / 1e6)
        lengths.append(result["shown_chars"])
        hits[bucket] += int(any(r["id"] == expected for r in result["records"]))
    return {
        "hits": hits,
        "mean_note_body_chars": round(statistics.mean(lengths), 1),
        "median_ms": round(statistics.median(latencies), 3),
        "p95_ms": round(statistics.quantiles(latencies, n=20, method="inclusive")[18], 3),
    }


def transfer(source, root, records):
    selected = records[::60]
    path = root / "review.json"
    source.export_handoff(path, objective="Review selected decisions", next_steps=["Check the policy"],
                          record_ids=[record_id for record_id, _ in selected])
    receiver = Memory(root / "receiver", "test-review")
    digest = receiver.preview_handoff(path)["sha256"]
    receiver.import_handoff(path, confirm_digest=digest)
    received = receiver.recall(handoff=digest, kind="decision")["records"]
    repeat = receiver.import_handoff(path, confirm_digest=digest)
    expected, got = {text for _, text in selected}, {r["text"] for r in received}
    if expected != got or repeat["created"] or receiver.recall()["records"]:
        raise RuntimeError("Transfer did not preserve selection, idempotence or default isolation.")
    return {"selected": len(expected), "recovered": len(expected & got), "unexpected": len(got - expected),
            "repeat_import_created": repeat["created"], "bytes": path.stat().st_size}


def main():
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        source = Memory(root / "sender", "test-project")
        records, probes = fixture(source)
        print(json.dumps({
            "fixture": "synthetic policy revisions, newest relevant decision expected",
            "python": platform.python_version(), "os": platform.system(), "sqlite": sqlite3.sqlite_version,
            "seed": SEED, "notes": len(records), "budget": BUDGET,
            "queries_per_bucket": len(SERVICES) * len(AREAS),
            "recent_only": evaluate(source, probes, search=False),
            "lexical": evaluate(source, probes, search=True),
            "transfer": transfer(source, root, records),
        }, indent=2))


if __name__ == "__main__":
    main()
