"""CLI binding: keep lease tokens in pipes, not argv or environment variables."""

import argparse
import json
import sys

from ._queue import PROFILES, Runtime
from ._store import RuntimeProblem, RuntimeStateReadOnly, StorageContention


def _read_lease():
    if sys.stdin.isatty():
        raise RuntimeProblem("pipe the private claim JSON or lease token into standard input")
    # A valid claim can contain non-ASCII text escaped to JSON surrogate pairs.
    limit = 512 * 1024
    raw = sys.stdin.read(limit + 1)
    if len(raw) > limit:
        raise RuntimeProblem("lease input exceeds 512 Ki characters")
    value = raw.strip()
    if value.startswith("{"):
        try:
            return json.loads(value)["lease"]
        except (ValueError, RecursionError, TypeError, KeyError) as exc:
            raise RuntimeProblem("invalid claim JSON") from exc
    return value


def _handle(args):
    try:
        return _dispatch(args)
    except StorageContention as problem:
        return problem.receipt()
    except RuntimeStateReadOnly as problem:
        return {"error": str(problem), "status": "state_read_only", "exit_code": 2}


def _dispatch(args):
    action = args.runtime_action
    if action == "review-feedback":
        from ._collaboration import preview_feedback
        return preview_feedback(args.state_dir, args.task_id, args.job_id)
    if action == "handoff":
        from . import _handoff
        from ..memory._handoff import StagingCleanupError
        try:
            return _handoff.export(
                args.state_dir, args.task_id, args.file, checkpoint=args.include_checkpoint,
                job_ids=args.include_job, revision=args.revision,
                memory_project=args.memory_project, memory_record_ids=args.include_memory_record,
            )
        except StagingCleanupError as exc:
            return exc.result()
        except RuntimeProblem:
            raise
        except ValueError as exc:
            raise RuntimeProblem(str(exc)) from exc
    runtime = Runtime(args.state_dir)
    if action == "persist":
        return runtime.persist(args.objective, profile=args.profile)
    tid = args.task_id
    if action == "agent-evidence":
        from ._native_evidence import report
        return report(runtime, tid, against=args.against, limit=args.limit)
    if action in {"agent-run", "agent-status"}:
        from . import _native
        if action == "agent-status":
            return _native.status(runtime, tid)
        return _native.execute(
            runtime, tid, executable=args.codex, gate_jobs=args.require_check,
            max_turns=args.max_turns, max_seconds=args.max_seconds,
            allow_agent=args.allow_agent, manifest=args.acceptance_manifest,
            manifest_sha256=args.acceptance_sha256, observed_token_ceiling=args.observed_token_ceiling,
            images=args.image, image_pins=args.image_sha256, allow_image_upload=args.allow_image_upload,
        )
    if action == "dispatch":
        from ._collaboration import dispatch

        receipt = dispatch(
            runtime, tid, args.job_id, None if args.claim_selected else _read_lease(), worker=args.worker,
            worktree=args.worktree, expected_commit=args.expect_commit, executable=args.codex,
            brief_file=args.brief_file, brief_sha256=args.brief_sha256, artifact=args.artifact,
            max_seconds=args.max_seconds, allow_agent=args.allow_agent,
            confirm_reviewed_readable_environment=args.confirm_reviewed_readable_environment,
            claim_selected=args.claim_selected, review_targets=args.review_submission,
            review_inputs=args.review_input, review_epochs=args.review_epoch,
            feedback_pins=args.feedback_sha256,
        )
        return {**receipt, "exit_code": receipt.get("exit_code", 0 if receipt["submitted"] else 1)}
    if action == "status":
        return runtime.status(tid, before=args.before, verify_files=args.verify_files)
    if action == "recheck":
        return runtime.recheck(tid, args.job_id)
    if action == "delegate":
        return runtime.delegate(tid, args.label, worker=args.worker, depends_on=args.after)
    if action == "check":
        return runtime.check(
            tid, args.path, kind="json" if args.valid_json else "sha256",
            expected=args.sha256, depends_on=args.after,
        )
    if action == "claim":
        return runtime.claim(tid, args.worker)
    if action == "checkpoint":
        return runtime.checkpoint(
            tid, args.note, job_id=args.job_id, lease=_read_lease() if args.job_id is not None else None
        )
    if action == "submit":
        return runtime.finish(tid, args.job_id, _read_lease(), args.result)
    if action == "review":
        return runtime.review(
            tid, args.job_id, args.attempt, args.reviewer, args.evidence, accept=args.accept
        )
    if action == "retry":
        return runtime.retry(tid, args.job_id)
    if action == "close":
        return runtime.close(tid, args.decision)
    if action == "events":
        return runtime.events(tid, since=args.since)
    if action == "profile":
        return runtime.profile(tid, args.profile)
    if action == "worker":
        return runtime.worker(tid, args.jobs, max_seconds=args.max_seconds)
    if action == "run":
        return runtime.run(tid, wait_seconds=args.wait_seconds)
    if action == "schedule":
        return runtime.schedule(tid, after=args.after)
    return {
        "pause": runtime.pause, "resume": runtime.resume, "stop": runtime.stop,
        "recover": runtime.recover,
    }[action](tid)


def register(subparsers):
    runtime = subparsers.add_parser(
        "runtime", help="durable local tasks, worker assignments and read-only checks"
    )
    actions = runtime.add_subparsers(dest="runtime_action", required=True)
    from ._background_cli import register as register_background
    register_background(actions)
    from ._native_background import register as register_native_background
    register_native_background(actions)

    def command(name, description, *, job=False, allow_abbrev=True):
        node = actions.add_parser(name, help=description, description=description,
                                  allow_abbrev=allow_abbrev)
        node.set_defaults(handler=_handle)
        if name == "status":
            node.add_argument("task_id", nargs="?")
        elif name != "persist":
            node.add_argument("task_id")
        if job:
            node.add_argument("job_id", type=int)
        return node

    create = command("persist", "save an objective for the current project")
    create.add_argument("objective")
    create.add_argument("--profile", choices=PROFILES, default="normal")
    status = command("status", "show task details or page through tasks")
    status.add_argument("--before", metavar="TASK", help="list older tasks after next_before")
    status.add_argument("--verify-files", action="store_true", help="re-read accepted file digests")
    handoff = command("handoff", "export the objective and selected local task context", allow_abbrev=False)
    handoff.add_argument("file", metavar="NEW_JSON", help="new plaintext file in private storage")
    handoff.add_argument("--include-checkpoint", action="store_true", help="include the latest task-level note")
    handoff.add_argument("--include-job", action="append", type=int, default=[], metavar="ID",
                         help="include one assignment label and recorded state; repeat to select only needed jobs")
    handoff.add_argument("--memory-project", metavar="LABEL", help="explicit local Memory project")
    handoff.add_argument("--include-memory-record", action="append", default=[], metavar="ID",
                         help="include one current local record; repeat and specify --memory-project")
    handoff.add_argument("--revision", help="explicit short or full Git object ID, not auto-read")
    command("recheck", "requeue an accepted file job and all dependent work", job=True)
    evidence = command("agent-evidence", "compare bounded redacted native turn evidence")
    evidence.add_argument("--against", metavar="TASK", help="second task in the same project")
    evidence.add_argument("--limit", type=int, default=120, metavar="COUNT",
                          help="most recent observations per task (1..500)")
    command("agent-status", "inspect saved Codex run evidence without launching an agent")
    native = command("agent-run", "explicitly launch or continue a bounded foreground Codex run")
    native.add_argument("--codex", metavar="ABSOLUTE_EXECUTABLE", required=True)
    native.add_argument("--allow-agent", action="store_true",
                        help="authorize native CLI execution in this reviewed workspace")
    native.add_argument("--image", action="append", default=[], metavar="ABSOLUTE_PNG",
                        help="one reviewed PNG for a fresh foreground turn")
    native.add_argument("--image-sha256", action="append", default=[], metavar="DIGEST",
                        help="reviewed SHA-256 of the exact PNG bytes")
    native.add_argument("--allow-image-upload", action="store_true",
                        help="acknowledge the selected PNG, including embedded metadata, may leave "
                             "this machine and be retained by the client or provider")
    native.add_argument("--require-check", type=int, action="append", default=[], metavar="JOB")
    native.add_argument("--acceptance-manifest", metavar="ABSOLUTE_FILE",
                        help="operator-reviewed ae.verify.v1 manifest outside the worktree")
    native.add_argument("--acceptance-sha256", metavar="DIGEST", help="required SHA-256 of the manifest")
    native.add_argument("--observed-token-ceiling", type=int, metavar="TOKENS",
                        help="stop further admissions after local observations reach this ceiling or become uncertain; not a provider cap")
    native.add_argument("--max-turns", type=int, default=3, help="provider turns per invocation (1..16)")
    native.add_argument("--max-seconds", type=float, required=True,
                        help="foreground wall-clock budget (1..86400)")
    command("pause", "fence all leases and preserve pending work")
    command("resume", "return a paused task to eligibility")
    command("recover", "requeue expired leases or block repeatedly interrupted work")
    command("stop", "cancel unfinished work permanently")
    command("retry", "explicitly requeue a blocked job", job=True)
    command("close", "sign off after all jobs were accepted").add_argument("decision")
    command("profile", "set task concurrency and pacing").add_argument("profile", choices=PROFILES)
    command("events", "read this task's event trail").add_argument("--since", type=int, default=0)
    command("schedule", "defer new claims, in seconds; starts no daemon").add_argument(
        "--after", required=True, type=float
    )
    assignment = command("delegate", "queue instructions for a named worker or any claimant")
    assignment.add_argument("label")
    assignment.add_argument("--worker")
    check = command("check", "queue a local file check, relative to the original project")
    check.add_argument("path")
    modes = check.add_mutually_exclusive_group(required=True)
    modes.add_argument("--valid-json", action="store_true")
    modes.add_argument("--sha256", metavar="HEX")
    for node in (assignment, check):
        node.add_argument("--after", action="append", type=int, default=[], metavar="JOB")
    run = command("run", "run queued local checks, never worker instructions")
    run.epilog = (
        "Ctrl+C during dispatch can pause the entire task and revoke other workers' claims, "
        "even while waiting. Exit 130 may have no JSON; inspect runtime status TASK. "
        "Use runtime worker for interruption limited to the selected checks."
    )
    run.add_argument("--wait-seconds", type=float, default=0, help="maximum wait for scheduled eligibility")
    worker = command("worker", "wait for selected file checks in the foreground; no external agents")
    worker.epilog = (
        "Ctrl+C ends this worker without revoking other workers' manual assignments. "
        "Inspect runtime status TASK before starting another worker."
    )
    worker.add_argument("--job", dest="jobs", type=int, required=True, action="append", metavar="ID")
    worker.add_argument("--max-seconds", type=float, required=True, help="dispatch budget, 1..86400")
    command("claim", "claim one assignment; keep returned lease private").add_argument("worker")
    note = command("checkpoint", "save progress; --job requires a lease on stdin")
    note.add_argument("note")
    note.add_argument("--job", dest="job_id", type=int)
    command("submit", "submit a result; requires a lease on stdin", job=True).add_argument("result")
    dispatch = command("dispatch", "run one named Codex assignment in a reviewed linked worktree",
                       job=True, allow_abbrev=False)
    dispatch.epilog = ("Use a current stdin lease, or explicitly claim the selected queued assignment. "
                       "A linked worktree does not isolate same-user reads. "
                       "A successful dispatch only submits an artifact for independent review.")
    dispatch.add_argument("--claim-selected", action="store_true",
                          help="atomically claim this exact named queued job; do not read a stdin lease")
    dispatch.add_argument("--review-submission", action="append", default=[], metavar="JOB:ATTEMPT:SHA256",
                          help="bind this reviewer to one current native submission; does not accept it")
    dispatch.add_argument("--review-input", action="append", default=[], metavar="FLAT_NAME",
                          help="separately approved, identical copy already staged in the reviewer worktree")
    dispatch.add_argument("--review-epoch", action="append", type=int, default=[], metavar="EPOCH",
                          help="the reviewed task epoch, as shown by runtime status")
    dispatch.add_argument("--feedback-sha256", action="append", default=[], metavar="SHA256",
                          help="include exact explicitly reviewed rejection feedback in a selected retry")
    dispatch.add_argument("--worker", required=True, metavar="NAME")
    dispatch.add_argument("--worktree", required=True, metavar="PATH")
    dispatch.add_argument("--expect-commit", required=True, metavar="FULL_SHA")
    dispatch.add_argument("--codex", required=True, metavar="ABSOLUTE_EXECUTABLE")
    dispatch.add_argument("--brief-file", required=True, metavar="PATH")
    dispatch.add_argument("--brief-sha256", required=True, metavar="SHA256")
    dispatch.add_argument("--artifact", required=True, metavar="FLAT_NAME")
    dispatch.add_argument("--max-seconds", type=float, required=True, help="foreground budget, 1..600")
    dispatch.add_argument("--allow-agent", action="store_true", required=True,
                          help="authorize one native turn with the reviewed brief and worktree")
    dispatch.add_argument("--confirm-reviewed-readable-environment", action="store_true", required=True,
                          help="confirm readable data is approved or OS read isolation was independently verified")
    command("review-feedback", "preview fresh rejection feedback for a selected correction", job=True)
    review = command("review", "review a specific submission attempt", job=True)
    review.add_argument("attempt", type=int)
    review.add_argument("reviewer")
    review.add_argument("evidence")
    decisions = review.add_mutually_exclusive_group(required=True)
    decisions.add_argument("--accept", action="store_true")
    decisions.add_argument("--reject", action="store_true")


def main():
    """A standalone entry point for exercising the runtime without other extensions."""
    parser = argparse.ArgumentParser(prog="python -m agent_extensions.runtime")
    # Keep the original spelling until the shared state guard has checked it.
    parser.add_argument("--state-dir", required=True)
    register(parser.add_subparsers(required=True))
    args = parser.parse_args()
    try:
        result = args.handler(args)
    except (OSError, RuntimeProblem) as exc:
        parser.error(str(exc))
    except KeyboardInterrupt:
        return 130
    code = result.get("exit_code", 0)
    if emit_result := getattr(args, "_ae_emit_result", None):
        return emit_result(args, result, code)
    print(json.dumps(result, allow_nan=False))
    return code
