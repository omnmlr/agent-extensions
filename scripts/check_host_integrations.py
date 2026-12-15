"""Opt-in Linux host discovery smoke. No prompts, credentials or package downloads.

Use the Python environment containing the installed toolkit. Point --binary to
a trusted, official client. Prefer a disposable machine with only loopback
networking. A clean profile is not an OS sandbox for an untrusted executable.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager, suppress
import json
import os
from pathlib import Path
import re
import secrets
import select
import signal
import subprocess
import sys
import tempfile
import time
import tomllib

HOSTS = {"claude-code": "claude", "codex": "codex", "opencode": "opencode"}
SKILLS = {
    "ae-perception", "ae-persistence", "ae-memory", "ae-collaboration",
    "ae-verification", "ae-observability", "ae-interoperability",
}
SERVER = "agent-extensions"
# Keep a symlinked venv launcher; normalize relative components before changing cwd.
PYTHON = os.path.abspath(sys.executable)


class CheckFailed(Exception):
    pass


def require(condition, why):
    if not condition:
        raise CheckFailed(why)


def profile(home):
    # Intentionally do not copy os.environ: no provider variables, user PATH or
    # inherited agent configuration. Third-party clients can still use system policy.
    return {
        "HOME": str(home), "CODEX_HOME": str(home / ".codex"), "TMPDIR": str(home),
        "PATH": "/usr/local/bin:/usr/bin:/bin", "NO_COLOR": "1", "LANG": "C.UTF-8",
        "TERM": "dumb", "DISABLE_AUTOUPDATER": "1",
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
        "OPENCODE_DISABLE_AUTOUPDATE": "1", "OPENCODE_DISABLE_MODELS_FETCH": "1",
        "HTTP_PROXY": "http://127.0.0.1:1", "HTTPS_PROXY": "http://127.0.0.1:1",
        "NO_PROXY": "127.0.0.1,localhost,::1",
    }


@contextmanager
def child(argv, env, project):
    process = subprocess.Popen(
        argv, cwd=project, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL, start_new_session=True,
    )
    try:
        yield process
    finally:
        if process.poll() is None:
            with suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGTERM)
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            with suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)
            process.wait(timeout=3)
        process.stdout.close()
        process.stdin.close()


def output(argv, env, project):
    with child(argv, env, project) as process:
        data, _ = process.communicate(timeout=20)
        require(process.returncode == 0, f"{Path(argv[0]).name} command failed; check installed version.")
        return data.decode()


def lines(process, timeout=20):
    deadline = time.monotonic() + timeout
    pending = b""
    while True:
        while b"\n" in pending:
            line, pending = pending.split(b"\n", 1)
            yield line
        remaining = deadline - time.monotonic()
        require(remaining > 0 and select.select([process.stdout], [], [], remaining)[0],
                "Host discovery timed out.")
        block = os.read(process.stdout.fileno(), 65536)
        require(block and len(pending) < 4 * 1024 * 1024, "Host closed or oversized response.")
        pending += block


def codex(binary, env, project, *, expect_server):
    with child([binary, "app-server", "--stdio"], env, project) as process:
        records = lines(process)

        def rpc(method, params, seq=None):
            request = {"method": method, "params": params}
            if seq is not None:
                request["id"] = seq
            process.stdin.write(json.dumps(request).encode() + b"\n")
            process.stdin.flush()
            if seq is not None:
                for line in records:
                    row = json.loads(line)
                    if row.get("id") == seq:
                        require("result" in row, f"Codex rejected {method}.")
                        return row["result"]

        rpc("initialize", {"clientInfo": {"name": "ae_test", "version": "1.0.0"}}, 0)
        rpc("initialized", {})
        skills = rpc("skills/list", {"cwds": [str(project)], "forceReload": True}, 1)["data"]
        require(len(skills) == 1 and not skills[0]["errors"],
                "Codex did not return one error-free project skill catalog.")
        visible = [s["name"] for s in skills[0]["skills"] if s["scope"] == "repo" and s["enabled"]]
        require(len(visible) == len(SKILLS) and set(visible) == SKILLS,
                "Codex did not report exactly the seven reviewed project skills.")
        catalog = rpc("mcpServerStatus/list", {}, 2)
        require(catalog.get("nextCursor") is None, "MCP status was only a partial catalog.")
        servers = [s for s in catalog["data"] if s["name"] == SERVER]
        if expect_server:
            require(len(servers) == 1 and not servers[0].get("toolsError")
                    and set(servers[0]["tools"]) == {"ae_capabilities"},
                    "Codex did not list the packaged discovery-only MCP tool.")
        else:
            require(not servers, "Codex listed Agent Extensions in project-only no-thread status.")


def opencode(binary, env, project):
    # A fresh --standalone process can answer with an empty catalog before loading
    # project settings. Query the same private, short-lived instance until ready.
    env = dict(env, OPENCODE_PASSWORD=secrets.token_urlsafe(48))
    argv = [binary, "serve", "--hostname", "127.0.0.1", "--port", "0"]
    with child(argv, env, project) as server:
        match = re.search(rb"http://127\.0\.0\.1:(\d{1,5})\b", next(lines(server)))
        require(match, "OpenCode did not report a loopback port.")
        url = "http://127.0.0.1:" + match.group(1).decode()

        def catalog(method):
            return json.loads(output([binary, "api", method, "--server", url], env, project))["data"]

        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            visible = {s["id"] for s in catalog("skill.list") if s.get("autoinvoke") is False}
            statuses = {s["name"]: s["status"]["status"] for s in catalog("mcp.list")}
            if SKILLS <= visible and statuses.get(SERVER) == "connected":
                return "seven explicit-only project skills discovered; MCP connected"
            require(server.poll() is None, "OpenCode local server exited.")
            time.sleep(0.2)
    raise CheckFailed("OpenCode did not report seven explicit-only skills and connected MCP.")


def claude(binary, env, project):
    output([binary, "plugin", "validate", ".claude/skills"], env, project)
    status = output([binary, "mcp", "get", SERVER], env, project)
    require("Pending approval" in status and "stdio" in status and "agent_extensions mcp" in status,
            "Expected Claude Code's project-server approval gate.")
    # In a *different* disposable project, explicitly add only the generated
    # local entry. Never approve a shared .mcp.json or change a trust setting.
    other = project.parent / "personal-project"
    home = project.parent / "personal-home"
    other.mkdir()
    home.mkdir()
    private = profile(home)
    entry = json.dumps({"command": PYTHON, "args": ["-I", "-m", "agent_extensions", "mcp"]})
    output([binary, "mcp", "add-json", "--scope", "local", SERVER, entry], private, other)
    try:
        live = output([binary, "mcp", "get", SERVER], private, other)
        require("Connected" in live and "stdio" in live, "Claude local MCP did not connect.")
    finally:
        output([binary, "mcp", "remove", "--scope", "local", SERVER], private, other)
    return "skills validated; project approval pending; separate local MCP connected and removed"


def probe(agent, binary):
    for parent in (Path("/"), Path("/tmp")):
        for name in (".claude", ".mcp.json", ".opencode", "opencode.json", "opencode.jsonc",
                     ".agents", ".codex", ".git", "CLAUDE.md"):
            require(not os.path.lexists(parent / name), "Use a clean machine without parent configs.")
    with tempfile.TemporaryDirectory(prefix="ae-smoke-", dir="/tmp") as temporary:
        project = Path(temporary) / "project"
        home = Path(temporary) / "home"
        (home / ".codex").mkdir(parents=True)
        project.mkdir()
        env = profile(home)
        version = output([binary, "--version"], env, project)
        match = re.search(r"\b[v]?(\d+\.\d+\.\d+(?:[-.][A-Za-z0-9.]+)?)", version)
        require(match, "Unrecognized host version.")
        output(["git", "init", "-q", "--template="], env, project)
        toolkit = [PYTHON, "-I", "-m", "agent_extensions"]
        flags = []
        if agent == "opencode":
            require(match.group(1).startswith("2."), "This skills probe requires OpenCode v2.")
            flags = ["--opencode-major", "2"]
        output([*toolkit, "init", "--agent", agent, *flags, "--apply"], env, project)
        require({p.parent.name for p in project.rglob("SKILL.md")} == SKILLS,
                "Project installation omitted skills.")
        info = json.loads(output([*toolkit, "connect", "--agent", agent], env, project))
        # Only allow the expected installed interpreter and fixed stdio args.
        args = ["-I", "-m", "agent_extensions", "mcp"]
        entry = {"command": PYTHON, "args": args}
        expected = {
            "claude-code": {"mcpServers": {SERVER: entry}},
            "codex": {"mcp_servers": {SERVER: entry}},
            "opencode": {"mcp": {"servers": {
                SERVER: {"type": "local", "command": [PYTHON, *args]}
            }}},
        }[agent]
        parse = tomllib.loads if agent == "codex" else json.loads
        require(parse(info["snippet"]) == expected, "Refusing unexpected MCP launch settings.")
        # No trust settings are changed. An untrusted project is not a valid
        # Codex configuration source, so use the disposable user config there.
        path = {
            "codex": home / ".codex/config.toml", "claude-code": project / ".mcp.json",
            "opencode": project / "opencode.jsonc",
        }[agent]
        if agent == "codex":
            # Separate home so project-only loading is tested without a
            # user-scope entry or cached state from the positive case.
            project_only_home = project.parent / "project-only-home"
            (project_only_home / ".codex").mkdir(parents=True)
            project_config = project / ".codex" / "config.toml"
            project_config.parent.mkdir()
            with project_config.open("x", encoding="utf-8") as stream:
                stream.write(info["snippet"])
            try:
                codex(binary, profile(project_only_home), project, expect_server=False)
            finally:
                project_config.unlink()
                project_config.parent.rmdir()
        with path.open("x", encoding="utf-8") as stream:
            stream.write(info["snippet"])
        if agent == "codex":
            codex(binary, env, project, expect_server=True)
            detail = ("seven project skills in both fresh homes; project-only MCP not listed in no-thread status; "
                      "temporary CODEX_HOME listed ae_capabilities only for Agent Extensions")
        else:
            detail = {"claude-code": claude, "opencode": opencode}[agent](binary, env, project)
        return {"agent": agent, "version": match.group(1), "status": "passed", "scope": detail}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--agent", choices=list(HOSTS), required=True)
    parser.add_argument("--binary", type=Path, required=True, help="Absolute trusted client path")
    options = parser.parse_args()
    if not sys.platform.startswith("linux"):
        print(json.dumps({"status": "skipped", "reason": "Linux-only isolation and process control."}))
        return 77
    binary = options.binary
    if not (binary.is_absolute() and binary.name == HOSTS[options.agent]
            and binary.is_file() and os.access(binary, os.X_OK)):
        parser.error("Pass an absolute path to the matching trusted executable.")
    try:
        result = probe(options.agent, binary)
    except CheckFailed as exc:
        print(json.dumps({"status": "failed", "reason": str(exc)}))
        return 1
    except (OSError, ValueError, IndexError, KeyError, TypeError, subprocess.SubprocessError):
        print(json.dumps({"status": "failed", "reason": "Check OS access and host protocol versions."}))
        return 1
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
