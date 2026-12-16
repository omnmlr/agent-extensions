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



def resume_questions(root):
    source = Memory(root / "resume-state", "trusted-project")
    other = Memory(root / "resume-state", "other-project")
    probes = []
    for service, (topic, _, _) in product(SERVICES, AREAS):
        old = source.remember(f"{service} {topic} recovery: use the old policy.", kind="decision")
        current = source.revise_decision(old["id"], f"{service} {topic}: checkpoint work before delivery.")
        other.remember(f"{service} {topic} recovery: this is a different project.", kind="decision")
        probes.append((service, topic, current["id"], old["id"]))
    for service in SERVICES:
        source.remember(f"{service}: schedule a design meeting to pick colors.", kind="decision")

    modes = {mode: {"top_one": 0, "queries_without_match": 0, "misses_by_topic": {}}
             for mode in ("recent_only", "exact_lexical", "context_overlap")}
    for service, topic, expected, archived in probes:
        question = f"Could you tell me what we decided for {service} {topic} recovery?"
        for mode, result in modes.items():
            query = "" if mode == "recent_only" else question
            rows = source.recall(query, kind="decision", limit=1, max_chars=96,
                                 context=mode == "context_overlap")["records"]
            if any(row["id"] == archived or len(row["text"]) > 96 for row in rows):
                raise RuntimeError("Resume query exposed an archived note or exceeded budget.")
            result["queries_without_match"] += int(not rows)
            hit = bool(rows) and rows[0]["id"] == expected
            result["top_one"] += int(hit)
            if not hit:
                misses = result["misses_by_topic"]
                misses[topic] = misses.get(topic, 0) + 1
    return {"synthetic_questions": len(probes), "max_note_body_chars": 96,
            "archived_versions": len(probes), "other_project_distractors": len(probes), "results": modes}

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
            "resume_questions": resume_questions(root),
        }, indent=2))


if __name__ == "__main__":
    main()
