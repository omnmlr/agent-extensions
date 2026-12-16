"""Run one explicit Codex CLI turn; model output is always data, not authority."""

from dataclasses import dataclass
from pathlib import Path
import json
import os
import re
import selectors
import signal
import stat
import subprocess
import sys
import tempfile
import time


_MAX_OUTPUT = 32 * 1024 * 1024
_MAX_EVENT = 1024 * 1024
_SYSTEM_CODEX_ROOT = Path("/etc/codex")
_SESSION_ID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")


@dataclass(frozen=True)
class TurnResult:
    outcome: str
    returncode: int | None
    session_id: str | None
    duration_seconds: float
    usage: dict[str, int] | None
    # Only explicit returns before Popen prove that this admission did not launch.
    launch_observation: str = "unknown"


def trusted_executable(value):
    """Do not search PATH, launch with shell, or look for credentials."""
    path = Path(value).expanduser()
    if not path.is_absolute():
        raise ValueError("select an absolute path to the trusted Codex executable")
    try:
        path = path.resolve(strict=True)
        info = path.stat()
    except (OSError, RuntimeError) as exc:
        raise ValueError("the selected Codex executable is not available") from exc
    if not stat.S_ISREG(info.st_mode) or not os.access(path, os.X_OK):
        raise ValueError("the selected Codex executable is not executable")
    return path


def _usage(event):
    data = event.get("usage")
    if not isinstance(data, dict):
        return None
    names = ("input_tokens", "output_tokens", "cached_input_tokens", "reasoning_output_tokens")
    result = {}
    for name in names:
        if name in data:
            value = data[name]
            if type(value) is not int or not 0 <= value <= (2**53 - 1):
                return None
            result[name] = value
    if not all(name in result for name in names[:2]):
        return None
    if (result.get("cached_input_tokens", 0) > result["input_tokens"]
            or result.get("reasoning_output_tokens", 0) > result["output_tokens"]):
        return None
    return result


def _exited(process):
    # Retain the leader PID until group cleanup so it cannot be recycled
    # between an observed exit and a killpg.
    return os.waitid(os.P_PID, process.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)


def _cancel(process):
    # Stop foreground children too, including on successful protocol exit.
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(process.pid, sig)
        except ProcessLookupError:
            break
        if sig == signal.SIGTERM:
            time.sleep(0.2)
    process.wait(timeout=2)


def _exists(path):
    try:
        path.lstat()
    except FileNotFoundError:
        return False
    except OSError as exc:
        raise ValueError("cannot verify native Codex configuration boundaries") from exc
    return True


def _require_no_rules(root):
    rules = root / "rules"
    try:
        info = rules.lstat()
        # Fail closed on link/special roots and never parse or execute rules.
        if not stat.S_ISDIR(info.st_mode) or any(rules.iterdir()):
            raise ValueError("native execution requires a clean Codex profile without local exec rules")
    except FileNotFoundError:
        return
    except OSError as exc:
        raise ValueError("cannot inspect native Codex rule directories") from exc


def review_workspace(cwd, executable):
    """Require a reviewed worktree root and keep launched code out of it."""
    if sys.platform != "linux" or not hasattr(os, "waitid") or not hasattr(os, "WNOWAIT"):
        raise ValueError("native Codex turn supervision requires Linux waitid and WNOWAIT")
    project = Path(cwd).resolve(strict=True)
    marker = project / ".git"
    if marker.is_symlink() or not (marker.is_dir() or marker.is_file()):
        raise ValueError("run from the root of a reviewed Git worktree")
    executable = trusted_executable(executable)
    if project == Path.home().resolve():
        raise ValueError("use a reviewed worktree separate from the user home")
    if executable.is_relative_to(project):
        raise ValueError("select a trusted Codex executable outside the workspace")
    for root in (project, *project.parents):
        config_root = root / ".codex"
        if root != Path.home().resolve() and _exists(config_root / "config.toml"):
            raise ValueError("use a reviewed workspace without project Codex configuration")
        _require_no_rules(config_root)
    if any(_exists(_SYSTEM_CODEX_ROOT / name) for name in
           ("config.toml", "requirements.toml", "managed_config.toml")):
        raise ValueError("native execution of system-managed Codex configurations is not qualified")
    _require_no_rules(_SYSTEM_CODEX_ROOT)
    env = {key: value for key, value in os.environ.items()
           if key in {"HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "LC_CTYPE", "CODEX_HOME"}}
    env["PATH"] = os.pathsep.join(entry for entry in os.get_exec_path() if
                                  Path(entry).is_absolute() and
                                  not Path(entry).resolve().is_relative_to(project))
    codex_home = Path(env.get("CODEX_HOME", str(Path.home() / ".codex")))
    if not codex_home.is_absolute() or codex_home.is_relative_to(project):
        raise ValueError("use an absolute trusted Codex home outside the workspace")
    codex_home = codex_home.resolve()
    if codex_home.is_relative_to(project):
        raise ValueError("use an absolute trusted Codex home outside the workspace")
    _require_no_rules(codex_home)
    env["CODEX_HOME"] = str(codex_home)
    return project, executable, env


def run_turn(*, executable, cwd, prompt, session_id, deadline, should_stop,
             on_session, lock_fd=None, model=None, reasoning=None, on_launch=None,
             expected_home=None, image=None):
    """Run with existing local Codex setup. Never start sign-in or buy capacity.

    Only Codex's machine event stream is interpreted. Never return or store
    raw logs, model messages, shell command strings, paths or provider errors.
    """
    if image is not None and session_id is not None:
        raise ValueError("reviewed image input requires a fresh native session")
    if session_id is not None and not _SESSION_ID.fullmatch(session_id):
        raise ValueError("expected a canonical Codex session ID")
    if not isinstance(prompt, str) or not 1 <= len(prompt.encode("utf-8")) <= 16384:
        raise ValueError("native prompt must be 1..16384 UTF-8 bytes")
    if model is not None and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,127}", model):
        raise ValueError("supply a simple Codex model ID")
    if reasoning is not None and reasoning not in ("minimal", "low", "medium", "high", "xhigh"):
        raise ValueError("unsupported Codex reasoning effort")
    project, executable, env = review_workspace(cwd, executable)
    if expected_home is not None and expected_home != env["CODEX_HOME"]:
        raise ValueError("use the original reviewed Codex profile for native resumption")
    start = time.monotonic()
    current = session_id
    usage = None
    if should_stop():
        return TurnResult("interrupted", None, current, 0., None, "not_started")
    if start >= deadline:
        return TurnResult("timeout", None, current, 0., None, "not_started")
    argv = [
        str(executable), "exec",
        "-c", 'approval_policy="never"',
        "-c", "sandbox_workspace_write.network_access=false",
        "-c", "sandbox_workspace_write.exclude_slash_tmp=true",
        "-c", "sandbox_workspace_write.exclude_tmpdir_env_var=true",
        "-c", "sandbox_workspace_write.writable_roots=[]",
        "-c", "mcp_servers={}",
        "--disable", "hooks", "--disable", "plugins", "--disable", "skill_mcp_dependency_install",
        "--ignore-user-config", "--sandbox", "workspace-write", "--json",
    ]
    if reasoning is not None:
        argv += ["-c", f'model_reasoning_effort="{reasoning}"']
    if model is not None:
        argv += ["--model", model]
    if session_id is not None:
        argv += ["resume", session_id]
    if image is not None:
        argv.extend(["--image", str(image), "--"])
    argv.append("-")
    with tempfile.TemporaryFile() as source:
        source.write(prompt.encode("utf-8"))
        source.seek(0)
        # Recheck cancellation and any approved scope fingerprint closest to
        # Popen, after writing the prompt but before a native process starts.
        if should_stop():
            return TurnResult("interrupted", None, current, time.monotonic() - start, None, "not_started")
        if time.monotonic() >= deadline:
            return TurnResult("timeout", None, current, time.monotonic() - start, None, "not_started")
        try:
            proc = subprocess.Popen(
                argv, cwd=project, env=env, stdin=source, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, start_new_session=True,
                pass_fds=(lock_fd,) if lock_fd is not None else (),
            )
        except OSError:
            return TurnResult("launch_failed", None, current, time.monotonic() - start, None)
        outcome, terminal, saw_session, total = None, None, False, 0
        buffer = b""

        def consume(line):
            nonlocal current, outcome, terminal, usage, saw_session
            try:
                event = json.loads(line)
            except (UnicodeError, ValueError, RecursionError):
                outcome = "protocol_error"
                return
            if not isinstance(event, dict) or not isinstance(event.get("type"), str):
                outcome = "protocol_error"
                return
            if event["type"] == "thread.started":
                observed = event.get("thread_id")
                if (saw_session or not isinstance(observed, str)
                        or not _SESSION_ID.fullmatch(observed)
                        or (current is not None and current != observed)):
                    outcome = "protocol_error"
                else:
                    saw_session, current = True, observed
                    on_session(observed)
            elif event["type"] in ("turn.completed", "turn.failed"):
                if terminal is not None or not saw_session:
                    outcome = "protocol_error"
                else:
                    terminal = event["type"]
                    if terminal == "turn.completed":
                        usage = _usage(event)

        try:
            if on_launch is not None:
                on_launch()
            with selectors.DefaultSelector() as ready:
                ready.register(proc.stdout, selectors.EVENT_READ)
                exit_info = None
                while outcome is None:
                    if not ready.get_map():
                        exit_info = _exited(proc)
                        if exit_info is not None:
                            break
                    if should_stop():
                        outcome = "interrupted"
                        break
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        outcome = "timeout"
                        break
                    if not ready.get_map():
                        time.sleep(min(0.1, remaining))
                        continue
                    for key, _ in ready.select(min(0.2, remaining)):
                        chunk = os.read(key.fd, 65536)
                        if not chunk:
                            ready.unregister(key.fileobj)
                            if buffer:
                                consume(buffer)
                            continue
                        total += len(chunk)
                        if total > _MAX_OUTPUT:
                            outcome = "output_limit"
                            break
                        parts = (buffer + chunk).split(b"\n")
                        buffer = parts.pop()
                        if len(buffer) > _MAX_EVENT:
                            outcome = "output_limit"
                            break
                        for line in parts:
                            if len(line) > _MAX_EVENT:
                                outcome = "output_limit"
                                break
                            if line.strip():
                                consume(line)
                            if outcome is not None:
                                break
            if outcome is None:
                if (exit_info.si_code != os.CLD_EXITED or exit_info.si_status
                        or terminal == "turn.failed"):
                    outcome = "failed"
                elif terminal != "turn.completed":
                    outcome = "protocol_error"
                else:
                    outcome = "completed"
        finally:
            try:
                _cancel(proc)
            finally:
                proc.stdout.close()
    return TurnResult(outcome, proc.returncode, current, time.monotonic() - start, usage, "started")
