"""Fixed installed Linux child and truthful foreground launcher receipts."""

from __future__ import annotations

import argparse
import json
import os
import select
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from . import _resident
from ._background import (
    BackgroundRuntime, _ID, _STARTUP, _TOKEN_BYTES, admit, deny, issue, observe_spawn, receipt,
)
from ._store import RuntimeProblem, StorageContention

_MAX_PROOF_BYTES = _TOKEN_BYTES + 1
_ENV = {"PATH": os.defpath, "LC_ALL": "C.UTF-8"}


def _installed_executable(*, child=False):
    executable = Path(sys.executable)
    prefix = Path(sys.prefix)
    installed = Path(__file__).resolve()
    # Do not resolve the venv's executable symlink to its base interpreter.
    # Source-tree imports and system Python are not qualified to launch work.
    if (sys.platform != "linux" or not executable.is_absolute()
            or sys.prefix == sys.base_prefix or not executable.is_relative_to(prefix.absolute())
            or not installed.is_relative_to(prefix.resolve())
            or (child and (not sys.flags.isolated or not sys.flags.dont_write_bytecode))):
        raise RuntimeProblem("background start needs Agent Extensions installed in a trusted Linux virtual environment")
    return executable


def _child_command(runtime, request_id):
    return [
        str(_installed_executable()), "-I", "-B", "-m",
        "agent_extensions.runtime._background_launch",
        "--state-dir", str(runtime.state_dir), "--project", str(runtime.project), request_id,
    ]


def spawn(runtime, ticket):
    """The only child created by the real prototype; stdin is the proof pipe."""
    return subprocess.Popen(
        _child_command(runtime, ticket.request_id),
        cwd=runtime.project, env=_ENV, stdin=subprocess.PIPE, bufsize=0,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        start_new_session=True, close_fds=True,
    )


@dataclass
class _LaunchObservation:
    request_id: str | None = None
    task_id: str | None = None
    proof_write_attempted: bool = False

    def interrupted(self):
        return {
            "exit_code": 130, "launcher": "interrupted",
            "worker_cancellation": "not_requested",
            "proof_delivery": ("possibly_delivered" if self.proof_write_attempted
                               else "not_attempted_by_launcher"),
            **self.correlation(),
        }

    def correlation(self):
        if self.request_id is not None:
            return {"request_id": self.request_id, "inspect": "receipt"}
        if self.task_id is not None:
            return {"task_id": self.task_id, "inspect": "receipts"}
        return {}


def arm(runtime, proc, ticket, *, observation=None):
    # A parent that disappears before closing/sending the pipe never authorizes
    # admission; even a real spawned child is not a worker until DB commit.
    try:
        observe_spawn(runtime, ticket.request_id)
        # A signal can arrive after the pipe write but before its userspace
        # return. Mark uncertainty before attempting, never after it.
        if observation is not None:
            observation.proof_write_attempted = True
        if os.write(proc.stdin.fileno(), ticket.proof) != _TOKEN_BYTES:
            deny(runtime, ticket.request_id, "proof_delivery_failed")
    except BrokenPipeError:
        deny(runtime, ticket.request_id, "proof_delivery_failed")
    finally:
        proc.stdin.close()


def _proof(fd):
    """Read a fixed small secret only from an owned stdin pipe and require EOF."""
    import stat

    if not stat.S_ISFIFO(os.fstat(fd).st_mode):
        return None
    deadline = time.monotonic() + _STARTUP
    body = bytearray()
    while len(body) < _MAX_PROOF_BYTES:
        remaining = deadline - time.monotonic()
        if remaining <= 0 or not select.select([fd], [], [], remaining)[0]:
            return None
        part = os.read(fd, _MAX_PROOF_BYTES - len(body))
        if not part:
            return bytes(body) if len(body) == _TOKEN_BYTES else None
        body.extend(part)
    return None


def _write_json(stream, value):
    # Use unbuffered writes on owned CLI descriptors so a broken output pipe
    # cannot postpone the error until interpreter shutdown. Partial output
    # can still be lost; durable task receipt listing does not rely on it.
    data = memoryview((json.dumps(value, allow_nan=False) + "\n").encode("ascii"))
    while data:
        count = os.write(stream.fileno(), data)
        if count <= 0:
            raise OSError("could not write the receipt")
        data = data[count:]


def _diagnostic(value):
    try:
        _write_json(sys.stderr, value)
    except (OSError, KeyboardInterrupt):
        pass  # A vanished terminal cannot receive an announcement.


def _launch_failure(observation, problem):
    if isinstance(problem, StorageContention):
        detail = problem.receipt()
    elif isinstance(problem, RuntimeProblem):
        detail = {"error": str(problem), "exit_code": 2}
    else:
        detail = {"error": "Background launch or receipt output unavailable.", "exit_code": 2}
    detail.update(observation.correlation(), worker_cancellation="not_requested",
                  proof_delivery=("possibly_delivered" if observation.proof_write_attempted
                                  else "not_attempted_by_launcher"))
    return detail


def launch(runtime, args):
    observation = _LaunchObservation()
    args._background_launch_observation = observation
    if _ID.fullmatch(args.task_id):
        observation.task_id = args.task_id
    proc = None
    try:
        _installed_executable()
        if args.receipt_id is None and not (sys.stdin.isatty() and sys.stderr.isatty()):
            raise RuntimeProblem("noninteractive background start requires a caller-held --receipt-id")
        ticket = issue(runtime, args.task_id, args.jobs, args.max_seconds,
                       confirmed_plan=args.confirm_plan, request_id=args.receipt_id)
        observation.request_id = ticket.request_id
        _write_json(sys.stderr, {
            "launcher": "intent_committed_before_spawn", **observation.correlation(),
            "task_id": args.task_id, "proof_delivery": "not_attempted_by_launcher",
        })
        try:
            proc = spawn(runtime, ticket)
        except (OSError, RuntimeProblem):
            deny(runtime, ticket.request_id, "spawn_failed")
        else:
            arm(runtime, proc, ticket, observation=observation)
        result = receipt(runtime, ticket.request_id)
        if result["admission"] == "denied":
            result["exit_code"] = 2
        return result
    except (RuntimeProblem, OSError) as problem:
        return _launch_failure(observation, problem)
    except KeyboardInterrupt:
        return observation.interrupted()
    finally:
        if proc is not None and proc.stdin is not None and not proc.stdin.closed:
            proc.stdin.close()


def emit_start_result(args, result, code):
    # Scoped stdout handling: an interrupted or broken result channel after
    # proof must not silently imply cancellation. Other CLI verbs are untouched.
    observation = getattr(args, "_background_launch_observation", _LaunchObservation())
    if code == 130:
        _diagnostic(result)
    try:
        _write_json(sys.stdout, result)
        return code
    except KeyboardInterrupt:
        _diagnostic(observation.interrupted())
        return 130
    except OSError as problem:
        _diagnostic(_launch_failure(observation, problem))
        return 2


def _child_main(argv=None):
    # Internal entry point is not registered through the agent CLI or MCP.
    parser = argparse.ArgumentParser(description="Internal Linux background file checker")
    parser.add_argument("--state-dir", required=True)
    parser.add_argument("--project", required=True)
    parser.add_argument("request_id")
    args = parser.parse_args(argv)
    try:
        _installed_executable(child=True)
        proof = _proof(0)
        if proof is None:
            return 2  # No state access with an absent/incomplete proof channel.
        runtime = BackgroundRuntime(args.state_dir, project=args.project)
        reason, permit, skipped = admit(runtime, args.request_id, proof)
        if permit is None:
            return 0 if reason == "nothing_to_run" else 2
        return _resident._drive(runtime, permit, skipped)["exit_code"]
    except (RuntimeProblem, OSError):
        return 2
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(_child_main())
