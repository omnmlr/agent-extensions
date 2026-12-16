"""Plan an explicit native goal in the currently authorized coding client."""

from datetime import datetime, timedelta, timezone

_STRATEGIES = {
    "faster": ("Reuse known context, batch related changes and review integrated results.",
               "Parallelize only independent work with separate file ownership and host approval."),
    "normal": ("Work one testable milestone at a time and checkpoint after each.",
               "Use an approved reviewer where independent judgment adds value."),
    "slower": ("Use smaller milestones and review each diff before progressing.",
               "Compare alternatives for consequential decisions; prefer serial work."),
}
_SCOPES = ("local-refactor", "local-ui-fix", "local-tests")
_CONTROLS = {
    "claude-code": {
        "status": "In the same Claude Code session, enter /goal.",
        "stop": "Interrupt current work as needed, then enter /goal clear.",
        "resume": "Inspect the same session and saved task; do not reset the original cutoff.",
    },
    "antigravity": {
        "status": "Confirm whether the conversation still has an active goal.",
        "stop": "Interrupt current work as needed and ask Antigravity to stop the current goal.",
        "resume": "Check the journal and any active goal before explicitly starting another.",
    },
}


def _plan(args, *, now=None):
    try:
        cutoff = datetime.fromisoformat(args.until)
        if cutoff.utcoffset() is None:
            raise ValueError
        cutoff = cutoff.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        return {"exit_code": 2, "error": "Use an ISO 8601 cutoff with a timezone."}
    now = now or datetime.now(timezone.utc)
    if not now < cutoff <= now + timedelta(hours=8):
        return {"exit_code": 2, "error": "The cutoff must be in the next eight hours."}
    return {
        "state": "preview_only",
        "host": args.host,
        "scope": args.scope,
        "profile": args.profile,
        "strategy": list(_STRATEGIES[args.profile]),
        "cutoff_utc": cutoff.isoformat(),
        "cutoff_enforcement": "advisory_only",
        "activation": "Separately review the task and enter /goal in the current client. "
                      "Do not replace an active goal or launch a session on this preview.",
        "continuation": [
            "Use only the explicitly authorized local development scope and normal host permissions.",
            "Proceed from the saved checkpoint; do not duplicate active work.",
            "Use the independent acceptance criteria chosen before implementation; "
            "correct failures without rewriting the criteria.",
            "Stop after acceptance, at the next safe boundary after the cutoff, or when "
            "permissions, usage, conflicting work or human input prevent continuation.",
            "If independent acceptance is unavailable, report unverified, not complete.",
        ],
        "controls": _CONTROLS[args.host],
        "notice": "No model or scheduler started. Host controls own active work; an Agent "
                  "Extensions pause or resume only changes its local task state.",
    }


def register(commands):
    parser = commands.add_parser("host-goal", help="Preview a bounded native goal handoff.")
    parser.add_argument("--host", choices=tuple(_CONTROLS), required=True)
    parser.add_argument("--confirmed-goal-available", action="store_true", required=True,
                        help="You have checked /goal is available in the intended client.")
    parser.add_argument("--scope", choices=_SCOPES, required=True)
    parser.add_argument("--profile", choices=tuple(_STRATEGIES), default="normal")
    parser.add_argument("--until", required=True, help="Fixed ISO 8601 cutoff, with timezone.")
    parser.set_defaults(handler=_plan)
