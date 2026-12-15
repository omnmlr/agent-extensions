"""Optional Linux lifecycle qualification for an installed Agent Extensions wheel.

Use the interpreter of a fresh virtual environment:
    /path/to/venv/bin/python -I -B benchmarks/runtime_lifecycle.py
Uses private synthetic state, Linux subprocesses and one disposable PTY.
"""

import ctypes
from importlib.metadata import PackageNotFoundError, distribution
from importlib.util import find_spec
import json
import os
from pathlib import Path
import select
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep


PYTHON = str(Path(sys.executable).absolute())
ENV = {"PATH": os.defpath}  # No inherited credentials, login context or host configuration.
# The orphan-test child cannot run until its PID is known to this harness.
# On any failed relay handshake, closing the gate tells it to exit instead.
RELAY = """
import os, sys
gate = int(sys.argv[1])
child = os.fork()
if child != 0:
    os.close(gate)
    print(child, flush=True)
    sys.stdin.read(1)
    raise SystemExit(0)
go = os.read(gate, 1)
os.close(gate)
if go != b"g":
    os._exit(0)
for number, name in enumerate(sys.argv[2:4], 1):
    fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    os.dup2(fd, number)
    os.close(fd)
source = os.open(os.devnull, os.O_RDONLY)
os.dup2(source, 0)
os.close(source)
os.execv(sys.argv[4], sys.argv[4:])
"""


class Unavailable(ValueError):
    """A requirement for this optional qualification is not met."""


def require_installed_wheel():
    if sys.flags.optimize:
        raise Unavailable("Run without -O or -OO: this qualification uses assertions.")
    if not (sys.flags.isolated and sys.flags.dont_write_bytecode and sys.prefix != sys.base_prefix):
        raise Unavailable("Use a fresh virtual environment and its Python with -I -B.")
    try:
        dist = distribution("agent-extensions")
    except PackageNotFoundError:
        raise Unavailable("Install the reviewed Agent Extensions wheel in this environment.") from None
    module = find_spec("agent_extensions")
    relative = "agent_extensions/__init__.py"
    paths = {note.as_posix() for note in dist.files or ()}
    origin = Path(module.origin).resolve() if module and module.origin else None
    if (not dist.read_text("WHEEL") or relative not in paths
            or Path(dist.locate_file(relative)).resolve() != origin
            or origin is None or not origin.is_relative_to(Path(sys.prefix).resolve())):
        raise Unavailable("Run against a non-editable wheel installed inside this environment.")
    return dist.version


def await_state(observe, check, *, timeout=8.0):
    deadline = monotonic() + timeout
    while monotonic() < deadline:
        value = observe()
        if check(value):
            return value
        sleep(0.04)
    raise AssertionError("Timed out waiting for the expected synthetic worker state.")


def wait_child(pid):
    return await_state(lambda: os.waitpid(pid, os.WNOHANG), lambda pair: pair[0] == pid)


def cleanup_child(pid):
    try:
        collected, _ = os.waitpid(pid, os.WNOHANG)
    except ChildProcessError:
        return
    if not collected:
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        os.waitpid(pid, 0)


class Scenario:
    def __init__(self, home, name):
        self.root = home / name
        self.root.mkdir(mode=0o700)
        self.project = self.root / "project"
        self.project.mkdir(mode=0o700)
        self.state = self.root / "private-state"
        self.base = [PYTHON, "-I", "-B", "-m", "agent_extensions",
                     "--state-dir", str(self.state), "runtime"]
        self.tid = self.call("persist", "Review synthetic local files", "--profile", "faster")["task_id"]
        for index in (1,2,3):
            filename = f"object-{index}.json"
            (self.project / filename).write_text(json.dumps({"object": index}), encoding="utf-8")
            self.call("check", self.tid, filename, "--valid-json")
        self.call("checkpoint", self.tid, "Synthetic checkpoint retained")
        preliminary = self.call("worker", self.tid, "--job", "1", "--max-seconds", "10")
        assert preliminary["reason"] == "drained"
        self.call("schedule", self.tid, "--after", "30")
        self.selected = ["worker", self.tid, "--job", "1", "--job", "2", "--max-seconds", "20"]

    def call(self, *arguments, code=0):
        result = subprocess.run([*self.base, *arguments], env=ENV, cwd=self.project,
                                capture_output=True, text=True, timeout=7, check=False)
        assert result.returncode == code, (result.returncode, result.stderr, result.stdout)
        if code == 2:
            return result.stderr+result.stdout
        return json.loads(result.stdout)

    def status(self):
        return self.call("status", self.tid)

    def waiting(self):
        value = await_state(self.status, lambda row: row["worker"]["reason"] == "scheduled")
        assert value["worker"]["state"] == "waiting"
        assert value["worker"]["generation"] == 2
        assert [(j["state"], j["attempt"]) for j in value["jobs"]] == [
            ("accepted",1), ("queued",0), ("queued",0),
        ]
        return value

    def verify_drain(self, payload):
        assert payload["reason"] == "drained"
        assert payload["skipped"] == [1]
        assert [row["job_id"] for row in payload["checks"]] == [2]
        value = self.call("status", self.tid, "--verify-files")
        assert value["note"] == "Synthetic checkpoint retained"
        assert not value["ready_to_close"]  # Job 3 was never authorized.
        assert value["verified_checks"] == [1,2]
        assert [(j["state"], j["attempt"]) for j in value["jobs"]] == [
            ("accepted",1), ("accepted",1), ("queued",0),
        ]
        return payload["generation"]


def parent_only_exit(home):
    # Only this isolated harness becomes a subreaper. No system setting changes.
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(36, 1, 0, 0, 0) != 0:  # Linux PR_SET_CHILD_SUBREAPER
        raise Unavailable("This fixture needs permission to reap its own children.")
    scene = Scenario(home, "parent-only")
    stdout, stderr = scene.root / "worker.stdout", scene.root / "worker.stderr"
    worker_pid = None
    gate_read, gate_write = os.pipe()
    relay = None
    try:
        relay = subprocess.Popen(
            [PYTHON, "-I", "-B", "-c", RELAY, str(gate_read), str(stdout), str(stderr),
             *scene.base, *scene.selected],
            env=ENV, cwd=scene.project, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, pass_fds=(gate_read,), start_new_session=True, text=True,
        )
        os.close(gate_read)
        gate_read = None
        available, _, _ = select.select([relay.stdout], [], [], 5)
        assert available, "relay did not start a synthetic child"
        worker_pid = int(relay.stdout.readline())
        assert worker_pid > 0 and os.getsid(worker_pid) == relay.pid
        os.write(gate_write, b"g")
        os.close(gate_write)
        gate_write = None
        scene.waiting()
        relay.communicate("close", timeout=5)
        assert relay.returncode == 0
        # The direct parent exited. The worker was not tied to a terminal.
        assert scene.status()["worker"]["state"] == "waiting"
        with open(f"/proc/{worker_pid}/status", encoding="ascii") as procfile:
            owner = next(x.partition(":")[2].strip() for x in procfile if x.startswith("PPid:"))
        assert int(owner) == os.getpid()
        scene.call("schedule", scene.tid, "--after", "0")
        _, status = wait_child(worker_pid)
        assert os.waitstatus_to_exitcode(status) == 0
        result = json.loads(stdout.read_bytes())
        assert not stderr.read_bytes()
        generation = scene.verify_drain(result)
        assert generation == 2
        return {"relay_exit": 0, "worker_exit": 0, "same_generation": generation,
                "selected_finished": [2], "unselected_attempts": 0}
    finally:
        for fd in (gate_read, gate_write):
            if fd is not None:
                os.close(fd)
        if relay is not None:
            if relay.poll() is None:
                relay.kill()
            try:
                relay.communicate(timeout=5)
            finally:
                if worker_pid is not None and worker_pid > 0:
                    cleanup_child(worker_pid)
                else:
                    # Until the gate receives g, an unannounced child cannot run a worker.
                    deadline = monotonic() + 2
                    while monotonic() < deadline:
                        try:
                            os.waitpid(-1, os.WNOHANG)
                        except ChildProcessError:
                            break
                        sleep(0.02)


def controlling_terminal_close(home):
    scene = Scenario(home, "pty-hangup")
    import pty

    try:
        child, master = pty.fork()
    except OSError:
        raise Unavailable("This environment cannot allocate the disposable Linux PTY.") from None
    if child == 0:
        try:
            os.chdir(scene.project)
            os.execve(PYTHON, [*scene.base, *scene.selected], ENV)
        finally:
            os._exit(126)
    try:
        scene.waiting()
        assert os.tcgetpgrp(master) == child and os.getsid(child) == child
        closed = monotonic()
        os.close(master)
        master = None
        _, status = wait_child(child)
        assert os.waitstatus_to_exitcode(status) == -signal.SIGHUP
        assert scene.status()["worker"]["state"] == "waiting"
        refused = scene.call(*scene.selected, code=2)
        assert json.loads(refused)["exit_code"] == 2
        assert scene.status()["worker"]["generation"] == 2
        expired = await_state(scene.status, lambda row: row["worker"]["state"] == "expired")
        delay = monotonic() - closed
        assert expired["worker"]["generation"] == 2
        assert expired["jobs"][0]["attempt"] == 1
        assert expired["jobs"][1]["attempt"] == 0
        assert expired["note"] == "Synthetic checkpoint retained"
        assert delay < 6.5
        scene.call("schedule", scene.tid, "--after", "0")
        replacement = scene.call(*scene.selected)
        generation = scene.verify_drain(replacement)
        assert generation == 3
        return {"foreground_signal": "SIGHUP", "duplicate_pre_expiry_exit": 2,
                "expiry_seconds_after_close": round(delay,3), "expired_generation": 2,
                "explicit_relaunch_generation": generation, "selected_finished": [2],
                "unselected_attempts": 0}
    finally:
        if master is not None:
            os.close(master)
        cleanup_child(child)


def deliberate_interrupt(home):
    scene = Scenario(home, "interrupt")
    with subprocess.Popen([*scene.base,*scene.selected], env=ENV, cwd=scene.project,
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          text=True, start_new_session=True) as proc:
        try:
            scene.waiting()
            proc.send_signal(signal.SIGINT)
            out,err = proc.communicate(timeout=6)
            status = scene.status()
            assert not err
            payload = json.loads(out)
            assert proc.returncode == 130 and payload["reason"] == "interrupted"
            assert status["worker"]["state"] == "exited"
            assert status["worker"]["reason"] == "interrupted"
            assert [(j["state"],j["attempt"]) for j in status["jobs"]] == [
                ("accepted",1),("queued",0),("queued",0),
            ]
            return {"worker_exit": proc.returncode, "stored_reason": status["worker"]["reason"],
                    "output": payload["reason"], "pending_attempts": 0,
                    "automatic_restart": False}
        finally:
            if proc.poll() is None:
                proc.kill()


def main():
    if sys.argv[1:]:
        print("This optional check takes no arguments.", file=sys.stderr)
        return 2
    try:
        if sys.platform != "linux":
            raise Unavailable("This optional qualification uses Linux process and PTY semantics.")
        version = require_installed_wheel()
        if __name__ == "__main__":
            # A launcher can ignore these signals (for example when using nohup).
            # This standalone harness owns its own dispositions. Do not modify
            # handlers in an embedding process or in the product itself.
            signal.signal(signal.SIGINT, signal.default_int_handler)
            signal.signal(signal.SIGHUP, signal.SIG_DFL)
            signal.signal(signal.SIGCHLD, signal.SIG_DFL)
        with TemporaryDirectory(prefix="ae-test-lifecycle-") as folder:
            home = Path(folder)
            report = {
                "agent_extensions": version,
                "python": sys.version.split()[0],
                "kernel": os.uname().release,
                "non_tty_parent_exit": parent_only_exit(home),
                "real_pseudoterminal_hangup": controlling_terminal_close(home),
                "explicit_interrupt": deliberate_interrupt(home),
                "not_tested": ["OS logout", "reboot", "power loss", "automatic restart", "provider calls"],
            }
    except Unavailable as problem:
        print(str(problem), file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
