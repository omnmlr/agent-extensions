"""Exercise a trusted installed Linux CLI after a disposable terminal closes."""

import ctypes
import json
import os
from pathlib import Path
import secrets
import select
import signal
import subprocess
import sys
import tempfile
import time

if sys.platform == "linux":
    import pty

import agent_extensions


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def until(read, matches, timeout=8.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = read()
        if matches(result):
            return result
        time.sleep(0.02)
    raise RuntimeError("expected bounded fixture observation absent")


def owned_exit():
    # P_ALL still means only this test process's direct/adopted children.
    # WNOWAIT keeps the PID and session available until verified and reaped.
    return os.waitid(os.P_ALL, 0, os.WEXITED | os.WNOHANG | os.WNOWAIT)


def has_owned_children():
    try:
        owned_exit()
    except ChildProcessError:
        return False
    return True


def reap(pid):
    status = until(lambda: os.waitpid(pid, os.WNOHANG), lambda result: result[0] == pid)[1]
    return os.waitstatus_to_exitcode(status)


def stop_owned(pid):
    try:
        exited, _ = os.waitpid(pid, os.WNOHANG)
    except ChildProcessError:
        return
    if not exited:
        # waitpid confirmed this is still our child, not a recycled PID.
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        os.waitpid(pid, 0)


def fixture(root, mode, installed_cli):
    project = root / "project"
    project.mkdir(mode=0o700)
    environment = {"PATH": os.defpath, "HOME": str(root), "LC_ALL": "C.UTF-8"}
    prefix = [str(installed_cli), "--state-dir", str(root / "state"), "runtime", "background"]

    def command(*args):
        result = subprocess.run([*prefix, *args], cwd=project, env=environment,
                                check=False, capture_output=True, timeout=6)
        require(result.returncode == 0, "installed background command did not succeed")
        return json.loads(result.stdout)

    task = command("create", "Verify local fixture outputs", "--profile", "slower")["task_id"]
    for n in (1, 2, 3):
        name = f"fixture-{n}.json"
        (project / name).write_text(json.dumps({"synthetic": n}), encoding="utf-8")
        command("check", task, name, "--valid-json")
    selected = ("--job", "1", "--job", "2", "--max-seconds", "12")
    reviewed = command("plan", task, *selected)["confirm_plan_sha256"]
    request = secrets.token_hex(16)

    read, write = os.pipe()
    controller, terminal = pty.fork()
    if controller == 0:
        try:
            signal.signal(signal.SIGHUP, signal.SIG_DFL)
            os.close(read)
            result = command("start", task, *selected, "--confirm-plan", reviewed, "--receipt-id", request)
            require(result["request_id"] == request and result["spawn_observed"],
                    "launcher did not report the expected correlated spawn")
            os.write(write, b"launcher-returned\n")
            os.close(write)
            os.read(0, 1)  # still attached like an otherwise idle launching shell
        finally:
            os._exit(91)
    os.close(write)

    def receipt():
        return command("receipt", request)

    try:
        readable, _, _ = select.select([read], [], [], 5)
        require(readable and os.read(read, 128) == b"launcher-returned\n",
                "installed launcher did not return from the controlled terminal")
        require(os.tcgetpgrp(terminal) == controller and os.getsid(controller) == controller,
                "the attached controller did not own the fixture terminal")
        prior = until(receipt, lambda row: bool(row["accepted_this_generation"]))
        require(prior["accepted_this_generation"] == [{"job_id": 1, "attempt": 1}],
                "could not observe the remaining selected check before terminal closure")

        os.close(terminal)
        terminal = None
        require(reap(controller) == -signal.SIGHUP, "the attached controller did not receive real SIGHUP")
        controller = None
        post_hup = receipt()
        require(post_hup["accepted_this_generation"] == [{"job_id": 1, "attempt": 1}]
                and post_hup["durable_worker_terminal"] is None
                and owned_exit() is None,
                "could not independently observe unfinished work after the controller hangup")
        if mode == "pause":
            observed = command("pause", task)
            require(observed["state"] == "paused" and observed["worker_authority"] == "revoked",
                    "same-namespace public pause did not revoke authority")
        ended = until(owned_exit, lambda result: result is not None)
        worker = ended.si_pid
        require(os.getsid(worker) == worker and os.getpgid(worker) == worker,
                "the confirmed adopted worker did not have an independent session and group")
        process_exit = reap(worker)
        view = receipt()
        if mode == "pause":
            # Paused status is not a fresh artifact check. Amend eligibility
            # explicitly, without a new start, before requesting a re-read.
            resumed = command("resume", task)
            require(resumed["state"] == "active" and resumed["new_worker_started"] is False
                    and not has_owned_children(), "resume unexpectedly launched a worker")
        status = command("status", task, "--verify-files")
        expected = (0, "drained", [1, 2], [1, 1, 0]) if mode == "drain" else (
            1, "paused", [1], [1, 0, 0]
        )
        attempts = [j["attempt"] for j in status["jobs"]]
        require((process_exit, view["durable_worker_terminal"], status["verified_checks"], attempts)
                == expected, "the owned worker's authorized outcome did not match")
        require(view["os_process_exit"] == "not_observed" and status["state"] != "completed",
                "the product receipt overclaimed OS exit or whole-task completion")
        return {"case": mode, "controller_signal_observed_by_fixture": "SIGHUP",
                "distinct_owned_worker_session": True, "accepted_checks_before_terminal_close": [1],
                "accepted_checks_in_first_post_hangup_receipt": [1],
                "verified_checks_at_final_status": status["verified_checks"],
                "attempts": attempts, "durable_worker_terminal": view["durable_worker_terminal"],
                "worker_os_exit_observed_by_fixture": process_exit}
    finally:
        os.close(read)
        if terminal is not None:
            os.close(terminal)
        if controller is not None:
            stop_owned(controller)
        if has_owned_children():
            try:
                command("pause", task)
            except (RuntimeError, OSError, subprocess.SubprocessError, ValueError):
                pass
            # Failure cleanup never signals an unknown PID or process group.
            deadline = time.monotonic() + 25
            while has_owned_children():
                remaining = deadline - time.monotonic()
                require(remaining > 0, "owned worker did not settle in the bounded cleanup")
                ended = until(owned_exit, lambda result: result is not None, timeout=remaining)
                os.waitpid(ended.si_pid, 0)


def main():
    require(sys.platform == "linux" and sys.flags.isolated and sys.flags.dont_write_bytecode
            and not sys.flags.optimize and sys.prefix != sys.base_prefix and len(sys.argv) == 1,
            "use a trusted Linux installed virtual environment with python -I -B and no arguments")
    prefix = Path(sys.prefix).resolve()
    require(Path(agent_extensions.__file__).resolve().is_relative_to(prefix),
            "Agent Extensions must come from the installed environment")
    installed_cli = Path(sys.executable).parent / "agent-extensions"
    require(installed_cli.resolve().is_relative_to(prefix) and installed_cli.is_file(),
            "the installed console entry point is unavailable")
    require(not has_owned_children(), "run this fixture in a dedicated process with no children")
    signal.signal(signal.SIGCHLD, signal.SIG_DFL)
    libc = ctypes.CDLL(None, use_errno=True)
    # Linux PR_SET_CHILD_SUBREAPER: scoped to this process, not an OS setting.
    if libc.prctl(36, 1, 0, 0, 0):
        raise OSError(ctypes.get_errno(), "test-process owner reaper unavailable")
    result = []
    for mode in ("drain", "pause"):
        with tempfile.TemporaryDirectory(prefix="agent-extensions-pty-fixture-") as folder:
            result.append(fixture(Path(folder), mode, installed_cli))
        require(not has_owned_children(), "owned fixture left a child")
    print(json.dumps({"scope": "installed_linux_console_owned_pty_synthetic", "cases": result},
                     sort_keys=True))


if __name__ == "__main__":
    main()
