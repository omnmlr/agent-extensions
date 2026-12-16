"""Explicit reviewed Linux supervision of a single bounded native run."""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
import signal
import stat
import subprocess
import sys
import time

from . import _native
from ._background import _ID, _SHA, _TOKEN_BYTES
from ._background_launch import _installed_executable, _proof
from ._native_turn import review_workspace
from ._queue import Runtime, _number
from ._store import RuntimeProblem, StorageContention, job, task, transaction


_STARTUP_SECONDS = 20
_TABLE = "native_background_requests"


def _digest(value):
    return hashlib.sha256(_encode(value).encode("ascii")).hexdigest()


def _encode(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _request_id(value):
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise RuntimeProblem("use a unique 32-character lowercase hexadecimal receipt ID")
    return value


def _file_stamp(info):
    return [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns]


def _binary(path):
    # Hash selected noncredential executable bytes. Path binding assumes a
    # trusted install outside the candidate; the digest is not code signing.
    digest = hashlib.sha256()
    limit = 512 * 1024**2
    size = 0
    with path.open("rb") as file:
        before = os.fstat(file.fileno())
        if not stat.S_ISREG(before.st_mode) or before.st_size > limit:
            raise RuntimeProblem("review a regular local Codex binary no larger than 512 MiB")
        while block := file.read(1024 * 1024):
            size += len(block)
            if size > limit:
                raise RuntimeProblem("selected Codex executable changed during review")
            digest.update(block)
        after = os.fstat(file.fileno())
    if size != before.st_size or _file_stamp(before) != _file_stamp(after):
        raise RuntimeProblem("selected Codex executable changed during review")
    if _file_stamp(path.stat()) != _file_stamp(before):
        raise RuntimeProblem("selected Codex executable changed during review")
    return {"identity": _file_stamp(before), "sha256": digest.hexdigest()}


def _identity(path):
    info = path.stat()
    return [info.st_dev, info.st_ino]


def _boot_id():
    return _digest(Path("/proc/sys/kernel/random/boot_id").read_text(encoding="ascii").strip())


def _context(runtime, executable):
    project, executable, env = review_workspace(runtime.project, executable)
    if runtime._path.is_relative_to(project):
        raise RuntimeProblem("native state must be outside the workspace")
    return {
        "boot_fingerprint": _boot_id(), "project": str(project), "project_identity": _identity(project),
        "state_db": str(runtime._path), "state_identity": _identity(runtime._path),
        "executable": str(executable), "binary": _binary(executable),
        "codex_home": env["CODEX_HOME"], "launch_environment_sha256": _digest(env),
    }, env


def _scope(db, runtime, request_id, tid, context, ids, max_turns, max_seconds, manifest=None):
    t = task(db, tid, active=True)
    if t["due"] > runtime._clock():
        raise RuntimeProblem("task is scheduled for later; no native run was admitted")
    gates = []
    for jid in ids:
        row = job(db, tid, jid)
        if row["kind"] != "sha256" or not _SHA.fullmatch(row["expected"] or ""):
            raise RuntimeProblem("native backgrounds need separately pinned SHA-256 gates")
        if db.execute("SELECT 1 FROM dependencies WHERE task_id=? AND job_id=? LIMIT 1",
                      (tid, jid)).fetchone():
            raise RuntimeProblem("native background gates must be standalone SHA-256 jobs")
        gates.append({"id": jid, "path": row["label"], "expected": row["expected"]})
    existing = _native._row(db, tid)
    if _native._fresh_start_blocked(db, tid, existing):
        raise RuntimeProblem(_native._RECOVERY_GUIDANCE)
    if existing is not None and (
        existing["executable"] != context["executable"]
        or existing["codex_home"] != context["codex_home"]
        or json.loads(existing["gate_jobs"]) != _native._gate_binding(ids, manifest)
    ):
        raise RuntimeProblem("keep the pinned native executable, profile and gates from the original run")
    value = {
        "schema": "ae.native-background.v2" if manifest is not None else "ae.native-background.v1",
        "receipt_id": request_id, "task_id": tid, **context,
        "objective": t["objective"], "profile": t["profile"], "epoch": t["epoch"], "due": t["due"],
        "session_sha256": _digest(existing["session_id"]) if existing and existing["session_id"] else None,
        "previous_turns_admitted": existing["turns_admitted"] if existing else 0,
        "gates": gates, "max_turns": max_turns, "max_seconds": float(max_seconds),
    }
    if manifest is not None:
        value["structured_acceptance"] = manifest
    return value


def _checked(runtime, args, *, confirmed=None):
    turns = int(_number(args.max_turns, 1, 16))
    seconds = _number(args.max_seconds, 1, 86400)
    rid = _request_id(args.receipt_id)
    context, env = _context(runtime, args.codex)
    ids, manifest, _ = _native._prepare_gates(
        runtime.project, args.require_check, getattr(args, "acceptance_manifest", None),
        getattr(args, "acceptance_sha256", None),
    )
    with transaction(runtime._path, write=confirmed is not None) as db:
        scope = _scope(db, runtime, rid, args.task_id, context, ids, turns, seconds, manifest)
        if db.execute(f"SELECT 1 FROM {_TABLE} WHERE request_id=?", (rid,)).fetchone():
            raise RuntimeProblem("receipt ID already used; inspect it before approving a new plan")
        pin = _digest(scope)
        if confirmed is None:
            return {"plan": scope, "plan_sha256": pin, "worker_started": False}
        if not _SHA.fullmatch(confirmed) or not hmac.compare_digest(pin, confirmed):
            raise RuntimeProblem("reviewed plan changed; no background launch was recorded")
        proof = secrets.token_bytes(_TOKEN_BYTES)
        db.execute(f"""INSERT INTO {_TABLE}
                   (request_id,task_id,plan_hash,scope,proof_hash,issued,expires_steady)
                   VALUES(?,?,?,?,?,?,?)""",
                   (rid, args.task_id, pin, _encode(scope), hashlib.sha256(proof).digest(),
                    runtime._clock(), time.monotonic() + _STARTUP_SECONDS))
    return rid, proof, env


def _load(db, request_id):
    r = db.execute(f"SELECT * FROM {_TABLE} WHERE request_id=?", (_request_id(request_id),)).fetchone()
    if r is None:
        raise RuntimeProblem("no matching native background receipt")
    return r


def _process_identity(pid):
    """Return Linux liveness evidence, never credential data or process names."""
    path = Path("/proc") / str(pid)
    try:
        if path.stat().st_uid != os.geteuid():
            return "unknown", None
        fields = (path / "stat").read_text(encoding="utf-8").rsplit(")", 1)[1].split()
        if len(fields) < 20 or not fields[19].isdigit():
            return "unknown", None
        return ("absent" if fields[0] in ("Z", "X", "x") else "present"), fields[19]
    except (FileNotFoundError, ProcessLookupError):
        return "absent", None
    except (IndexError, OSError, UnicodeError):
        return "unknown", None


def receipt(runtime, rid):
    with transaction(runtime._path, write=False) as db:
        row = _load(db, rid)
        current = task(db, row["task_id"])
        recorded = phase = row["phase"]
        approved_scope = json.loads(row["scope"])
        same_boot = approved_scope["boot_fingerprint"] == _boot_id()
        observed = "not_checked"
        if recorded == "issued" and (not same_boot or time.monotonic() >= row["expires_steady"]):
            phase = "startup_expired"
        if recorded == "admitted":
            if not same_boot:
                observed = "boot_changed"
            elif row["supervisor_pid"] is not None:
                observed, ticks = _process_identity(row["supervisor_pid"])
                if observed == "present" and ticks != row["supervisor_start_ticks"]:
                    observed = "reused_pid"
            if observed in ("absent", "boot_changed", "reused_pid"):
                phase = "terminal_unobserved"
        result = {
            "receipt_id": rid, "task_id": row["task_id"], "plan_sha256": row["plan_hash"],
            "recorded_phase": recorded, "phase": phase, "task_state": current["state"],
            "proof_state": ("stale" if phase in ("startup_expired", "terminal_unobserved")
                            else "pending" if recorded == "issued" else "not_reusable"),
            "supervisor_spawn_observed": bool(row["supervisor_spawned"]),
            "supervisor_identity_observation": observed,
            "native_children_started": row["native_children_started"],
            "native_child_start": "observed" if row["native_children_started"] else "not_observed",
            "outcome": row["outcome"], "current_artifact_verification": "not_checked",
            "os_process_exit": "not_observed",
        }
        if "structured_acceptance" in approved_scope:
            result["acceptance_manifest_sha256"] = approved_scope["structured_acceptance"]["manifest_sha256"]
        return result


def _deny(runtime, rid, reason):
    with transaction(runtime._path) as db:
        db.execute(f"UPDATE {_TABLE} SET phase='denied',outcome=? "
                   "WHERE request_id=? AND phase='issued'", (reason, rid))


def _supervisor_install(project, *, child=False):
    executable = _installed_executable(child=child)
    project = Path(project).resolve(strict=True)
    for given in (executable, Path(sys.executable), Path(sys.prefix), Path(__file__)):
        absolute = given.absolute()
        if absolute.is_relative_to(project) or absolute.resolve().is_relative_to(project):
            raise RuntimeProblem("install the supervisor interpreter, virtual environment and package outside the worktree")
    return executable


def _spawn(runtime, rid, env):
    return subprocess.Popen(
        [str(_supervisor_install(runtime.project)), "-I", "-B", "-m",
         "agent_extensions.runtime._native_background",
         str(runtime._path.parent.parent), str(runtime.project), rid],
        cwd=runtime.project, env=env, stdin=subprocess.PIPE, bufsize=0,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True, close_fds=True,
    )


def _launch_contention(error, receipt_id):
    # SQLite's outcome is for the failed transaction, not the whole command.
    # The earlier intent/proof may already exist. Never replay a launch.
    result = error.receipt()
    result.update(receipt_id=receipt_id, inspect="receipt", admission="not_observed",
                  cancellation="not_requested")
    return result


def launch(runtime, args, *, spawn=_spawn):
    _supervisor_install(runtime.project)
    try:
        rid, proof, env = _checked(runtime, args, confirmed=args.confirm_plan)
    except StorageContention as error:
        if error.outcome == "unknown":
            return _launch_contention(error, args.receipt_id)
        raise
    try:
        return _start_committed(runtime, rid, proof, env, spawn)
    except StorageContention as error:
        return _launch_contention(error, rid)


def _start_committed(runtime, rid, proof, env, spawn):
    try:
        proc = spawn(runtime, rid, env)
    except StorageContention:
        raise
    except (OSError, RuntimeProblem):
        _deny(runtime, rid, "supervisor_spawn_failed")
    else:
        try:
            with transaction(runtime._path) as db:
                db.execute(f"UPDATE {_TABLE} SET supervisor_spawned=1 "
                           "WHERE request_id=? AND phase='issued'", (rid,))
            if os.write(proc.stdin.fileno(), proof) != _TOKEN_BYTES:
                _deny(runtime, rid, "incomplete_proof")
        except BrokenPipeError:
            _deny(runtime, rid, "proof_delivery_unconfirmed")
        finally:
            proc.stdin.close()
    result = receipt(runtime, rid)
    if result["phase"] == "denied":
        result["exit_code"] = 2
    return result


def supervise(runtime, rid, proof):
    if type(proof) is not bytes or len(proof) != _TOKEN_BYTES:
        return 2
    proof_hash = hashlib.sha256(proof).digest()
    with transaction(runtime._path, write=False) as db:
        row = _load(db, rid)
        # Unauthorized calls cannot change the legitimate receipt or consume it.
        if row["phase"] != "issued" or not hmac.compare_digest(row["proof_hash"], proof_hash):
            return 2
        scope = json.loads(row["scope"])
    try:
        context, _ = _context(runtime, scope["executable"])
        ids = [gate["id"] for gate in scope["gates"]]
        manifest = scope.get("structured_acceptance")
        if scope.get("schema") == "ae.native-background.v2":
            if (not isinstance(manifest, dict) or manifest.keys() != {"manifest_path", "manifest_sha256"}
                    or not isinstance(manifest["manifest_path"], str)
                    or not isinstance(manifest["manifest_sha256"], str)):
                raise RuntimeProblem("invalid reviewed structured acceptance scope")
        elif scope.get("schema") != "ae.native-background.v1" or "structured_acceptance" in scope:
            raise RuntimeProblem("unsupported reviewed native background scope")

        def scope_current():
            try:
                return (
                    _identity(runtime.project) == scope["project_identity"]
                    and _identity(runtime._path) == scope["state_identity"]
                    and _file_stamp(Path(scope["executable"]).stat()) == scope["binary"]["identity"]
                )
            except OSError:
                return False

        def admit(db):
            latest = _load(db, rid)
            if (latest["phase"] != "issued" or not latest["supervisor_spawned"]
                    or time.monotonic() >= latest["expires_steady"]
                    or not hmac.compare_digest(latest["proof_hash"], proof_hash)):
                raise RuntimeProblem("native supervisor has no valid one-time admission")
            fresh = _scope(db, runtime, rid, scope["task_id"], context, ids,
                           scope["max_turns"], scope["max_seconds"], manifest)
            if not scope_current() or not hmac.compare_digest(latest["plan_hash"], _digest(fresh)):
                raise RuntimeProblem("native background scope changed before admission")
            pid = os.getpid()
            process_state, start_ticks = _process_identity(pid)
            if process_state != "present":
                raise RuntimeProblem("cannot establish an observable Linux supervisor identity")
            db.execute(f"""UPDATE {_TABLE}
                       SET phase='admitted',supervisor_pid=?,supervisor_start_ticks=?
                       WHERE request_id=?""", (pid, start_ticks, rid))

        def launched(db):
            db.execute(f"UPDATE {_TABLE} SET native_children_started=native_children_started+1 "
                       "WHERE request_id=? AND phase='admitted'", (rid,))

        result = _native.execute(
            runtime, scope["task_id"], executable=scope["executable"], gate_jobs=ids,
            max_turns=scope["max_turns"], max_seconds=scope["max_seconds"], allow_agent=True,
            admit=admit, launched=launched, scope_current=scope_current,
            manifest=manifest["manifest_path"] if manifest is not None else None,
            manifest_sha256=manifest["manifest_sha256"] if manifest is not None else None,
        )
    except (ValueError, OSError, KeyboardInterrupt):
        _deny(runtime, rid, "scope_refused_or_supervision_failed")
        with transaction(runtime._path) as db:
            db.execute(f"UPDATE {_TABLE} SET phase='finished',outcome='supervision_failed' "
                       "WHERE request_id=? AND phase='admitted'", (rid,))
        return 2
    with transaction(runtime._path) as db:
        db.execute(f"UPDATE {_TABLE} SET phase='finished',outcome=? "
                   "WHERE request_id=? AND phase='admitted'", (result["outcome"], rid))
    return result["exit_code"]


def cli(args):
    try:
        runtime = Runtime(args.state_dir)
        action = args.native_bg_action
        if action == "receipt":
            return receipt(runtime, args.receipt_id)
        if action == "plan":
            return _checked(runtime, args)
        return launch(runtime, args)
    except StorageContention as exc:
        return exc.receipt()
    except RuntimeProblem as exc:
        return {"error": str(exc), "exit_code": 2, "receipt_id": args.receipt_id}
    except (ValueError, OSError):
        return {"error": "Native background plan or launch unavailable. Inspect the chosen receipt ID before retrying.",
                "exit_code": 2}
    except KeyboardInterrupt:
        return {"exit_code": 130, "receipt_id": args.receipt_id,
                "admission": "not_observed", "cancellation": "not_requested"}


def register(actions):
    node = actions.add_parser("agent-background", help="review an explicitly bounded Linux native background run")
    commands = node.add_subparsers(dest="native_bg_action", required=True)
    for name in ("plan", "start", "receipt"):
        p = commands.add_parser(name)
        p.set_defaults(handler=cli)
        if name == "receipt":
            p.add_argument("receipt_id")
            continue
        p.add_argument("task_id")
        p.add_argument("--receipt-id", required=True)
        p.add_argument("--codex", required=True)
        p.add_argument("--require-check", type=int, action="append", default=[])
        p.add_argument("--acceptance-manifest", metavar="ABSOLUTE_FILE")
        p.add_argument("--acceptance-sha256", metavar="DIGEST")
        p.add_argument("--max-turns", type=int, required=True)
        p.add_argument("--max-seconds", type=float, required=True)
        if name == "start":
            p.add_argument("--confirm-plan", required=True)


def main(argv=None):
    p = argparse.ArgumentParser(description="Internal finite native supervisor")
    p.add_argument("state")
    p.add_argument("project")
    p.add_argument("receipt_id")
    args = p.parse_args(argv)
    try:
        _supervisor_install(args.project, child=True)
        proof = _proof(0)
        if proof is None:
            return 2

        def interrupt(_signal, _frame):
            raise KeyboardInterrupt

        signal.signal(signal.SIGTERM, interrupt)
        return supervise(Runtime(args.state, project=args.project), args.receipt_id, proof)
    except (ValueError, OSError, KeyboardInterrupt):
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
