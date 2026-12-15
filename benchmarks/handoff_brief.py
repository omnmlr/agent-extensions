"""Deterministic direct-attachment control; no client or provider is invoked."""

import json
import tempfile
from pathlib import Path

from agent_extensions.briefing import plan, prepare, verify
from agent_extensions.memory import Memory


def main():
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        scratch = root / "review"
        scratch.mkdir()
        snapshot = root / "task.json"
        memory = Memory(root / "state", "queue-demo")
        groups = {
            field: [
                f"OMITTED {field.upper()} {i}: " +
                "The provenance for this queue study remains separate from the reviewer question. "
                "This is a synthetic comparison note, not private provider or deployment evidence."
                for i in range(1, 4)
            ]
            for field in ("constraints", "completed", "remaining", "evidence", "failures", "next_steps")
        }
        retained = {
            "objective": "Investigate whether queue checkpoint acknowledgment remains idempotent.",
            "remaining:4": "Compare the latest native migration logic to the existing regression test.",
        }
        groups["remaining"].append(retained["remaining:4"])
        markers = [value for values in groups.values() for value in values
                   if value != retained["remaining:4"]]
        record_ids = [memory.remember(f"OMITTED LOCAL NOTE {i}: needs private author review",
                                     tags=["omitted-internal-label"])["id"] for i in range(4)]
        markers += [f"OMITTED LOCAL NOTE {i}:" for i in range(4)]
        markers.append("omitted-internal-label")
        memory.export_handoff(
            snapshot, objective=retained["objective"], files=["src/queue.py", "docs/qa.md"],
            record_ids=record_ids, revision="0" * 12, **groups,
        )
        request = {"project": "queue-demo", "recipient": "codex", "selected": list(retained)}
        reviewed = plan(snapshot, **request)
        # This synthetic, disposable scratch is safe to opt into even when
        # the build environment has a repository marker above its temp path.
        receipt = prepare(snapshot, **request, reviewed_digest=reviewed["brief_sha256"],
                          reviewed_source_sha256=reviewed["source_sha256"],
                          work_dir=scratch, allow_worktree=True)
        brief_path = scratch / receipt["relative_path"]
        raw, brief = snapshot.read_text(encoding="utf-8"), brief_path.read_text(encoding="utf-8")
        direct_bytes, brief_bytes = snapshot.stat().st_size, brief_path.stat().st_size
        direct_omitted = sum(marker in raw for marker in markers)
        brief_omitted = sum(marker in brief for marker in markers)
        matching_items = sum(body in brief for body in retained.values())
        assert direct_omitted == len(markers) and brief_omitted == 0
        assert matching_items == len(retained)
        assert verify(brief_path, receipt["brief_sha256"])["verified"]
        print(json.dumps({
            "candidate_fields": len(reviewed["available"]), "selected_fields": len(retained),
            "direct_attachment_bytes": direct_bytes, "brief_attachment_bytes": brief_bytes,
            "brief_byte_reduction_percent": round(100 * (1 - brief_bytes / direct_bytes), 2),
            "unselected_markers_in_direct_attachment": direct_omitted,
            "unselected_markers_in_brief": brief_omitted,
            "selected_items_in_brief": matching_items,
            "verified": True,
        }, indent=2))


if __name__ == "__main__":
    main()
