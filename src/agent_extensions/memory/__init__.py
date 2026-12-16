"""Opt-in notes and portable handoffs. No automatic session capture."""

from __future__ import annotations

import sys

from ._content import ALL_KINDS, FIELDS, KINDS, MAX_TEXT
from ._handoff import StagingCleanupError
from ._store import Memory

__all__ = ["Memory", "register"]


def _stdin() -> str:
    value = sys.stdin.read(MAX_TEXT + 2)
    return value.removesuffix("\n")


def _handle(args) -> dict:
    action = args.memory_action
    if action == "preview":
        return Memory.preview_handoff(args.file)
    memory = Memory(args.state_dir, args.project)
    if action == "remember":
        return memory.remember(_stdin() if args.stdin else args.text, args.kind, args.tag)
    if action == "revise-decision":
        return memory.revise_decision(args.id, _stdin() if args.stdin else args.text)
    if action == "decision-history":
        return memory.decision_history(args.id, limit=args.limit, max_chars=args.max_chars,
                                       offset=args.offset)
    if action == "recall":
        return memory.recall(
            args.query, limit=args.limit, max_chars=args.max_chars, offset=args.offset,
            kind=args.kind, tag=args.tag, record_id=args.id,
            include_imported=args.include_imported, handoff=args.handoff, excerpt=args.excerpt,
            context=args.context,
        )
    if action == "forget":
        if args.decision_history is not None:
            return memory.forget_decision_history(args.decision_history)
        if args.handoff is not None:
            return memory.forget_handoff(args.handoff)
        return memory.forget(args.id)
    if action == "export":
        try:
            return memory.export_handoff(
                args.file, objective=_stdin() if args.objective_stdin else args.objective,
                record_ids=args.record, revision=args.revision,
                **{key: getattr(args, key) for key in FIELDS},
            )
        except StagingCleanupError as exc:
            return exc.result()
    if action == "import":
        return memory.import_handoff(args.file, confirm_digest=args.confirm_digest)
    raise ValueError("Unknown memory action.")


def register(subparsers):
    """Register commands on a CLI exposing a global --state-dir."""
    def command(parent, name, help_text):
        parser = parent.add_parser(name, help=help_text, description=help_text, allow_abbrev=False)
        parser.set_defaults(handler=_handle, memory_action=name)
        if name != "preview":
            parser.add_argument("--project", required=True, help="Explicit local project label")
        return parser

    remember = command(subparsers, "remember", "Save a deliberate, nonsecret project note")
    text = remember.add_mutually_exclusive_group(required=True)
    text.add_argument("text", nargs="?")
    text.add_argument("--stdin", action="store_true", help="Read one note from standard input")
    remember.add_argument("--tag", action="append", default=[], help="Repeat for up to 8 labels")
    remember.add_argument("--kind", choices=KINDS, default="note")

    revise = command(subparsers, "revise-decision", "Replace the current decision without losing local history")
    revise.add_argument("id", metavar="CURRENT_ID")
    edit = revise.add_mutually_exclusive_group(required=True)
    edit.add_argument("text", nargs="?")
    edit.add_argument("--stdin", action="store_true", help="Read the new decision text from standard input")

    history = command(subparsers, "decision-history", "Review current and archived versions of one local decision")
    history.add_argument("id", metavar="RECORD_ID")
    history.add_argument("--limit", type=int, default=8)
    history.add_argument("--offset", type=int, default=0)
    history.add_argument("--max-chars", type=int, default=3000, help="Budget for note bodies")

    recall = command(subparsers, "recall", "Find local notes with a text budget")
    recall.add_argument("query", nargs="?", default="", help="By default all terms must match text or tags")
    recall.add_argument("--kind", choices=ALL_KINDS)
    recall.add_argument("--tag")
    recall.add_argument("--id")
    recall.add_argument("--limit", type=int, default=8)
    recall.add_argument("--offset", type=int, default=0)
    recall.add_argument("--max-chars", type=int, default=3000, help="Budget for note bodies")
    mode = recall.add_mutually_exclusive_group()
    mode.add_argument("--context", action="store_true",
                      help="Rank whole-word overlap for a natural-language resume query")
    mode.add_argument("--excerpt", action="store_true",
                        help="For a clipped note, show a query-near verbatim preview or just its ID; "
                             "requires a query.")
    source = recall.add_mutually_exclusive_group()
    source.add_argument("--include-imported", action="store_true", help="Include reviewed imports")
    source.add_argument("--handoff", metavar="SHA256", help="Only records from this handoff")

    forget = command(subparsers, "forget", "Delete a project record by ID, not external copies")
    target = forget.add_mutually_exclusive_group(required=True)
    target.add_argument("id", nargs="?")
    target.add_argument("--handoff", metavar="SHA256", help="All imports of this exact snapshot")
    target.add_argument("--decision-history", metavar="RECORD_ID",
                        help="Delete all versions anchored by this local decision")

    handoff = subparsers.add_parser("handoff", help="Transfer a selected task snapshot (local JSON)")
    actions = handoff.add_subparsers(required=True)
    export = command(actions, "export", "Create a new plaintext .json handoff from selected data")
    # Keep the supplied spelling until local path validation is complete.
    export.add_argument("file")
    objective = export.add_mutually_exclusive_group(required=True)
    objective.add_argument("--objective")
    objective.add_argument("--objective-stdin", action="store_true")
    export.add_argument("--revision", help="Optional short or full Git object ID; not auto-read")
    export.add_argument("--record", action="append", default=[], help="Repeat to include local IDs")
    for field, kind in FIELDS.items():
        export.add_argument("--" + kind.replace("_", "-"), dest=field, action="append", default=[],
                            help=f"Repeat to specify {field.replace('_', ' ')}")

    preview = command(actions, "preview", "Read the untrusted snapshot before sharing or importing")
    preview.add_argument("file")
    accept = command(actions, "import", "Store reviewed contents without executing or trusting them")
    accept.add_argument("file")
    accept.add_argument("--confirm-digest", required=True, metavar="SHA256",
                        help="Exact SHA-256 from the preview you reviewed")
