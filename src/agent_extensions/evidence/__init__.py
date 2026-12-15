"""Read-only evidence and observability CLI commands. No automatic telemetry."""

from pathlib import Path

from .benchmark import benchmark
from .detection import detect
from .usage import FORMATS, usage
from .verification import verify

__all__ = ["register", "verify", "usage", "detect", "benchmark"]


def register(subparsers):
    check = subparsers.add_parser("verify", help="Check trusted SHA-256 or JSON expectations")
    check.add_argument("manifest", type=Path)
    check.add_argument("--root", required=True, type=Path, help="Dedicated flat artifact directory")
    check.add_argument("--pin", help="Expected SHA-256 of trusted manifest bytes")
    check.set_defaults(handler=lambda args: verify(args.manifest, args.root, args.pin))

    count = subparsers.add_parser("usage", help="Summarize one explicitly exported CLI JSONL log")
    count.add_argument("log", type=Path)
    count.add_argument("--format", choices=FORMATS, required=True, dest="log_format")
    count.add_argument("--token-budget", type=int, help="Retrospective threshold, not a spending cap")
    count.add_argument("--elapsed-ms", type=int, help="Known wall time to report tokens per hour")
    count.set_defaults(handler=lambda args: usage(
        args.log, args.log_format, args.token_budget, args.elapsed_ms
    ))

    score = subparsers.add_parser("benchmark", help="Grade captured outputs against a test plan")
    score.add_argument("plan", type=Path)
    score.add_argument("--root", required=True, type=Path, help="Captured output directory")
    score.add_argument("--run", required=True, help="A non-secret identifier for this run")
    score.add_argument("--recorded-at", required=True, help="Run time in YYYY-MM-DDTHH:MM:SSZ")
    score.add_argument("--pin", help="Expected SHA-256 of trusted plan bytes")
    score.set_defaults(handler=lambda args: benchmark(
        args.plan, args.root, args.run, args.recorded_at, args.pin
    ))

    compare = subparsers.add_parser("detect", help="Compare strictly matched task outcomes")
    compare.add_argument("baseline", type=Path)
    compare.add_argument("candidate", type=Path)
    compare.set_defaults(handler=lambda args: detect(args.baseline, args.candidate))
