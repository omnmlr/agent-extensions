"""Evidence and observability CLI commands. No automatic telemetry."""

from argparse import ArgumentTypeError
from pathlib import Path

from .._paths import has_network_path_prefix
from ._input import InputError
from .benchmark import benchmark
from .detection import detect
from .native_benchmark import benchmark_history, run_benchmark
from .planning import plan_detection
from .usage import FORMATS, usage
from .verification import verify

__all__ = ["register", "verify", "usage", "detect", "benchmark"]


def _path_argument(raw: str) -> Path:
    # Reject explicit share/device prefixes before pathlib normalizes separators.
    if not raw or "\x00" in raw or has_network_path_prefix(raw):
        raise ArgumentTypeError("expected an ordinary local input path")
    return Path(raw)


_TOKEN_SCOPE = {
    "codex": "codex_completed_turn_usage",
    "claude-code": "claude_code_main_agent_loop",
    "opencode": "opencode_selected_session_finished_steps",
}
_REPORTED_COST_SCOPE = {
    "claude-code": "claude_code_pipeline_estimate_may_include_restored_session_totals",
    "opencode": "opencode_sum_of_reported_selected_session_step_costs",
}


def _usage_cli(args):
    result = usage(args.log, args.log_format, args.token_budget, args.elapsed_ms)
    if args.explain_scope:
        result["scope"] = {
            "observed_tokens": _TOKEN_SCOPE[args.log_format],
            "budget": "retrospective_threshold_on_observed_tokens_only",
            "coverage": "recognized_usage_in_supplied_export",
            "observed_tokens_per_hour": "observed_tokens_per_elapsed_hour",
            "reported_cost_usd": (_REPORTED_COST_SCOPE[args.log_format]
                                  if result["reported_cost_usd"] is not None else "not_reported"),
            "billing_usd": "unknown",
        }
    return result


def _native_cli(action, *args, **kwargs):
    try:
        return action(*args, **kwargs)
    except InputError as exc:
        # These handlers use fixed errors without private arguments or paths.
        return {"error": str(exc), "exit_code": 2}


def register(subparsers):
    check = subparsers.add_parser("verify", help="Check trusted SHA-256 or JSON expectations")
    check.add_argument("manifest", type=_path_argument)
    check.add_argument("--root", required=True, type=_path_argument, help="Dedicated flat artifact directory")
    check.add_argument("--pin", help="Expected SHA-256 of trusted manifest bytes")
    check.add_argument("--evidence-digest", action="store_true",
                       help="Opt in to an aggregate snapshot digest; share only with explicit approval")
    check.add_argument("--expect-evidence-sha256",
                       help="Require complete selected bytes to match a reviewed aggregate; requires --pin")
    check.set_defaults(handler=lambda args: verify(
        args.manifest, args.root, args.pin, evidence_digest=args.evidence_digest,
        expect_evidence_sha256=args.expect_evidence_sha256,
    ))

    count = subparsers.add_parser("usage", help="Summarize one explicitly exported CLI JSONL log")
    count.add_argument("log", type=_path_argument)
    count.add_argument("--format", choices=FORMATS, required=True, dest="log_format")
    count.add_argument("--token-budget", type=int, help="Retrospective threshold, not a spending cap")
    count.add_argument("--elapsed-ms", type=int, help="Known wall time to report tokens per hour")
    count.add_argument("--explain-scope", action="store_true",
                       help="Label the scope of the token, budget and cost figures in the JSON report.")
    count.set_defaults(handler=_usage_cli)

    score = subparsers.add_parser("benchmark", help="Grade captured outputs against a test plan")
    score.add_argument("plan", type=_path_argument)
    score.add_argument("--root", required=True, type=_path_argument, help="Captured output directory")
    score.add_argument("--run", required=True, help="A non-secret identifier for this run")
    score.add_argument("--recorded-at", required=True, help="Run time in YYYY-MM-DDTHH:MM:SSZ")
    score.add_argument("--pin", help="Expected SHA-256 of trusted plan bytes")
    score.set_defaults(handler=lambda args: benchmark(
        args.plan, args.root, args.run, args.recorded_at, args.pin
    ))

    native = subparsers.add_parser("benchmark-run", help="Run opt-in native Codex developer trials")
    native.add_argument("--git-exec", type=_path_argument, help="Absolute path to a trusted Git executable")
    native.add_argument("--codex-exec", type=_path_argument, help="Absolute path to a trusted official Codex CLI")
    native.add_argument("--profile-sha256", help="Reviewed effective native profile digest; required for matching")
    native.add_argument("--history", required=True, type=_path_argument, help="Private local results directory")
    native.add_argument("--run", required=True, help="New lowercase run name")
    native.add_argument("--model", required=True, help="Codex model to request explicitly")
    native.add_argument("--model-version", required=True, help="Known revision, or unknown if not exposed")
    native.add_argument("--reasoning", required=True,
                        choices=("minimal", "low", "medium", "high", "xhigh"))
    native.add_argument("--plan", choices=("sql", "lightweight", "standard"), default="sql",
                        help="Bundled task plan (default: original SQL suite)")
    native.add_argument("--repetitions", type=int, help="SQL plan only: 1–3 fresh sessions per task")
    native.add_argument("--turn-seconds", type=int, help="SQL plan only: 5–120 seconds per session")
    native.add_argument("--allow-native", action="store_true",
                        help="Authorize native CLI use of signed-in provider allowance")
    native.set_defaults(handler=lambda args: _native_cli(
        run_benchmark,
        args.history, args.run, args.model, args.model_version, args.reasoning,
        args.repetitions, args.turn_seconds, allow_native=args.allow_native,
        executable=args.codex_exec, git_exec=args.git_exec, profile_sha256=args.profile_sha256,
        plan_name=args.plan,
    ))

    history = subparsers.add_parser("benchmark-history", help="List or compare local native benchmark records")
    history.add_argument("--history", required=True, type=_path_argument)
    history.add_argument("--baseline", help="Stored baseline run name; requires --candidate")
    history.add_argument("--candidate", help="Stored candidate run name; requires --baseline")
    history.add_argument("--for-run", metavar="ID",
                         help="Find comparable older baselines for this run and explain blockers")
    history.set_defaults(handler=lambda args: _native_cli(
        benchmark_history, args.history, args.baseline, args.candidate, for_run=args.for_run
    ))

    compare = subparsers.add_parser("detect", help="Compare strictly matched task outcomes")
    compare.add_argument("baseline", type=_path_argument)
    compare.add_argument("candidate", type=_path_argument)
    compare.add_argument("--planned-comparisons", type=int, default=1,
                         help="1–1000 predeclared comparisons (default: one).")
    compare.add_argument("--capture-digest-relation", action="store_true",
                         help="Compare reported capture digests, not whether a run was fresh.")
    compare.set_defaults(handler=lambda args: detect(
        args.baseline, args.candidate, planned_comparisons=args.planned_comparisons,
        capture_digest_relation=args.capture_digest_relation,
    ))

    planning = subparsers.add_parser("detect-plan", help="Bound sensitivity under a hypothetical task-change scenario")
    planning.add_argument("--tasks", type=int, required=True, help="Total independent paired tasks.")
    planning.add_argument("--changed", type=int, required=True, help="Hypothetical number of changed tasks.")
    planning.add_argument("--worse-percent", type=int, required=True,
                          help="Hypothetical percent of changed tasks that worsen (0–100).")
    planning.add_argument("--repetitions", type=int, default=1, help="Equal repeat count per task (default: one).")
    planning.add_argument("--planned-comparisons", type=int, default=1,
                          help="1–1000 predeclared comparisons (default: one).")
    planning.set_defaults(handler=lambda args: plan_detection(
        args.tasks, args.changed, args.worse_percent, repetitions=args.repetitions,
        planned_comparisons=args.planned_comparisons,
    ))
