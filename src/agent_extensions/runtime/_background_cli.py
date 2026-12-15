"""Same-namespace controls for background file checks; no model or machine setup."""

from ._background import BackgroundRuntime, plan, receipt, receipts
from ._queue import PROFILES
from ._store import RuntimeProblem, StorageContention


def handle(args):
    try:
        action = args.background_action
        if action == "wait":
            from ._background_wait import wait_for_receipt
            return wait_for_receipt(args.state_dir, args.project, args.request_id, args.max_seconds)
        runtime = BackgroundRuntime(args.state_dir, project=args.project, create=action == "create")
        if action == "create":
            return runtime.persist(args.objective, profile=args.profile)
        if action == "check":
            return runtime.check(args.task_id, args.path,
                                 kind="json" if args.valid_json else "sha256",
                                 expected=args.sha256, depends_on=args.after)
        if action == "plan":
            return plan(runtime, args.task_id, args.jobs, args.max_seconds)
        if action == "start":
            from ._background_launch import launch
            return launch(runtime, args)
        if action == "status":
            result = runtime.status(args.task_id, verify_files=args.verify_files)
            if "ready_to_close" in result:
                # Background tasks expose no close/sign-off operation. Keep
                # fresh file verification separate from the task's lifecycle.
                result["all_enrolled_checks_verified"] = result.pop("ready_to_close")
                if result["readiness"] == "ready":
                    result["readiness"] = "all_enrolled_checks_verified"
            return result
        if action == "receipt":
            return receipt(runtime, args.request_id)
        if action == "receipts":
            return receipts(runtime, args.task_id, before=args.before)
        reply = {
            "pause": runtime.pause,
            "resume": runtime.resume,
            "stop": runtime.stop,
        }[action](args.task_id)
        if action in ("pause", "stop"):
            reply.update(worker_authority="revoked", os_process_exit="not_observed")
        elif action == "resume":
            reply["new_worker_started"] = False
        return reply
    except StorageContention as problem:
        return problem.receipt()
    except RuntimeProblem as problem:
        return {"error": str(problem), "exit_code": 2}
    except OSError:
        return {"error": "Background state or project could not be opened safely.", "exit_code": 2}


def register(actions):
    root = actions.add_parser("background", help="isolated Linux background file-check controls")
    root.add_argument("--project", help="trusted local project directory (default: working directory)")
    verbs = root.add_subparsers(dest="background_action", required=True)

    def verb(name, description):
        node = verbs.add_parser(name, help=description, description=description)
        node.set_defaults(handler=handle)
        if name == "status":
            node.add_argument("task_id", nargs="?")
        elif name not in ("create", "receipt", "wait"):
            node.add_argument("task_id")
        return node

    create = verb("create", "create a fresh task in this namespace; imports nothing")
    create.add_argument("objective")
    create.add_argument("--profile", choices=PROFILES, default="normal")
    check = verb("check", "register a local file check without reading its contents")
    check.add_argument("path")
    modes = check.add_mutually_exclusive_group(required=True)
    modes.add_argument("--valid-json", action="store_true")
    modes.add_argument("--sha256", metavar="HEX")
    check.add_argument("--after", type=int, action="append", default=[], metavar="JOB")
    preview = verb("plan", "preview selected checks and obtain a non-secret confirmation digest")
    selection(preview)
    start = verb("start", "explicitly start one bounded, reviewed Linux file-check plan")
    selection(start)
    start.add_argument("--confirm-plan", required=True, metavar="SHA256",
                       help="exact reviewed plan digest for these job IDs and budget")
    start.add_argument("--receipt-id", metavar="ID",
                       help="32 lowercase hex characters; required when stdin or stderr is not a terminal")
    from ._background_launch import emit_start_result
    start.set_defaults(_ae_emit_result=emit_start_result)
    status = verb("status", "inspect only this namespace; no file read by default")
    status.add_argument("--verify-files", action="store_true", help="explicitly re-read accepted files")
    verb("receipt", "inspect one background launch receipt").add_argument("request_id")
    wait = verb("wait", "observe one receipt in the foreground without starting or stopping work")
    wait.add_argument("request_id")
    wait.add_argument("--max-seconds", type=float, required=True, help="observer budget, 1..60 seconds")
    verb("receipts", "inspect a bounded page of this task's launch receipts").add_argument(
        "--before", metavar="RECEIPT"
    )
    verb("pause", "revoke currently authorized work and retain the task")
    verb("resume", "make a paused task eligible; does not launch a worker")
    verb("stop", "permanently cancel remaining work for this task")


def selection(node):
    node.add_argument("--job", dest="jobs", type=int, required=True, action="append", metavar="JOB")
    node.add_argument("--max-seconds", type=float, required=True, help="dispatch budget, 1..600 seconds")
