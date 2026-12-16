#!/usr/bin/env python3
"""Optional Linux probe: official v2.5.1, isolated loopback and scripted SSE only."""

import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from io import StringIO
import errno
import hashlib
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import select
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
from urllib.parse import urlsplit

_SHA = "68a16c6e3c1ee6d1872bfdc8d5f42aeedfed863cfff3fc4a69e895678d9e025b"
_SESSION = re.compile(r"ses_[0-9a-f]{12}[A-Za-z0-9]{14}")
_MISSING = "ses_0123456789abABCDEFGHIJKLMN"
_MODEL = "localproof/scripted"
_POLICY_PORT = 43123
_POLICY_PATH = "/policy/opencode/opencode.jsonc"
_RULES = [
    {"action": "*", "resource": "*", "effect": "deny"},
    {"action": "read", "resource": "fixture/**", "effect": "allow"},
    {"action": "read", "resource": "fixture/private/**", "effect": "deny"},
]
_PUBLIC = "SYNTHETIC_READ_ALLOWED"
_PRIVATE = "SYNTHETIC_READ_DENIED"
_OUTSIDE = "SYNTHETIC_OUTSIDE_DENIED"
_FIRST = "Issue the two scripted local read fixture requests."
_SECOND = "Continue the same scripted local fixture session."


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


def fixture_config(port):
    return {
        "providers": {"localproof": {
            "name": "Loopback scripted fixture",
            "package": "@opencode/ai/providers/openai-compatible",
            "settings": {"baseURL": f"http://127.0.0.1:{port}/v1"},
            "models": {"scripted": {"name": "Fixture", "tool_call": True}},
        }},
        "permissions": _RULES,
    }


def refuse_project_config(root, *, inside=False):
    # Only inspect the disposable work root, then the synthetic root of the
    # private filesystem. Never walk the caller's actual filesystem parents.
    for directory in (root, Path("/")) if inside else (root,):
        for name in ("opencode.json", "opencode.jsonc", ".opencode"):
            candidate = directory / name
            try:
                candidate.lstat()
            except FileNotFoundError:
                continue
            except OSError:
                raise RuntimeError("could not establish absence of project policy") from None
            return False
    return True


def verify_mounted_policy():
    policy = Path(_POLICY_PATH)
    expected = json.dumps(fixture_config(_POLICY_PORT), sort_keys=True).encode()
    check(os.statvfs(policy).f_flag & os.ST_RDONLY and policy.read_bytes() == expected,
          "launcher policy is not the exact read-only mount")
    check(refuse_project_config(Path("/work"), inside=True),
          "project policy appeared in the private filesystem")
    config = invoke("--standalone", "debug", "config")
    agents = invoke("--standalone", "debug", "agents")
    check(config.returncode == agents.returncode == 0
          and 0 < len(config.stdout) <= 65536 and 0 < len(agents.stdout) <= 262144,
          "native configuration inspection did not complete")
    observed = json.loads(config.stdout)
    check(isinstance(observed, list) and all(isinstance(row, dict) for row in observed),
          "unexpected native configuration report")
    check([(row.get("type"), row.get("path")) for row in observed]
          == [("document", _POLICY_PATH), ("directory", "/policy/opencode")],
          "native reported another configuration source")
    built = next((row for row in json.loads(agents.stdout) if row.get("id") == "build"), None)
    check(isinstance(built, dict) and isinstance(built.get("permissions"), list),
          "native did not report the expected build permissions")
    rules = built["permissions"]
    check(rules[-5:] == _RULES + [
        {"action": "browser", "resource": "*", "effect": "deny"},
        {"action": "skill", "resource": "browser", "effect": "deny"},
    ], "native loaded unexpected effective permissions")
    return hashlib.sha256(expected).hexdigest()


def untouched_route():
    interfaces = Path("/proc/net/dev").read_text().splitlines()[2:]
    return len(interfaces) == 1 and interfaces[0].strip().startswith("lo:")


def loopback_only():
    check(untouched_route(), "disposable namespace has a non-loopback interface")
    with socket.socket() as test:
        test.settimeout(2)
        check(test.connect_ex(("192.0.2.1", 443)) == errno.ENETUNREACH,
              "external test address was not refused without a route")


def net_entry(parent_namespace, binary, root, mode):
    import fcntl  # Linux-only, loaded only inside new isolated namespace.
    check(os.stat("/proc/self/ns/net").st_ino != int(parent_namespace)
          and os.getuid() == 0 and Path("/proc/self/uid_map").read_text().split()[-1] == "1"
          and untouched_route(), "refusing to modify loopback outside the disposable namespace")
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        request = struct.pack("16sh", b"lo", 0)
        flags = struct.unpack("16sh", fcntl.ioctl(sock, 0x8913, request)[:18])[1]
        # SIOCSIFFLAGS, only for the private lo; never adds a default route.
        fcntl.ioctl(sock, 0x8914, struct.pack("16sh", b"lo", flags | 1))
    loopback_only()
    args = [
        "/usr/bin/bwrap", "--unshare-pid", "--die-with-parent", "--clearenv",
        "--ro-bind", "/usr", "/usr", "--symlink", "usr/bin", "/bin",
        "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
        "--ro-bind", binary, "/payload/opencode",
        "--ro-bind", str(Path(__file__).resolve()), "/harness.py",
        "--bind", f"{root}/home", "/lab", "--bind", f"{root}/work", "/work",
        "--tmpfs", "/tmp", "--proc", "/proc", "--dev", "/dev",
        "--chdir", "/work",
    ]
    if mode in {"typed", "typed-handoff"}:
        source = Path(__file__).resolve().parents[1] / "src"
        args += ["--ro-bind", str(source), "/adapter-src"]
    values = {
        "PATH": "/usr/bin", "HOME": "/lab", "LANG": "C.UTF-8",
        "USER": "fixture", "LOGNAME": "fixture",
        "XDG_CONFIG_HOME": "/lab/config", "XDG_DATA_HOME": "/lab/data",
        "XDG_CACHE_HOME": "/lab/cache", "XDG_STATE_HOME": "/lab/state",
        "XDG_RUNTIME_DIR": "/tmp", "OPENCODE_DISABLE_MODELS_FETCH": "1",
    }
    if mode == "immutable-policy":
        args += ["--ro-bind", f"{root}/policy", "/policy"]
        values["XDG_CONFIG_HOME"] = "/policy"
    for name, value in values.items():
        args += ["--setenv", name, value]
    os.execv(args[0], args + ["--", "/usr/bin/python3", "-I", "/harness.py", "--inside", mode])


class Stub(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def do_POST(self):
        try:
            self.respond()
        except (RuntimeError, ValueError, KeyError, IndexError, TypeError, OSError):
            self.server.invalid += 1
            self.send_error(400, "Invalid synthetic request")

    def respond(self):
        size = int(self.headers.get("Content-Length", "0"))
        check(self.path == "/v1/chat/completions" and 0 < size <= 1_000_000,
              "unexpected fixture HTTP request")
        check("Authorization" not in self.headers, "fixture request carried an authorization header")
        payload = json.loads(self.rfile.read(size))
        messages = payload["messages"]
        tools = {entry["function"]["name"] for entry in payload.get("tools", [])}
        user = [m["content"] for m in messages if m["role"] == "user"][-1]
        body = json.dumps(messages)
        visible_public = _PUBLIC in body
        visible_denied = any(marker in body for marker in (_PRIVATE, _OUTSIDE, *self.server.local_only))
        handoff = self.server.reviewed_draft
        allowed = (_FIRST, _SECOND) if handoff is None else (_FIRST, _SECOND, handoff)
        if "read" in tools:
            check(user in allowed, "unexpected substantive prompt reached the fixture")
        self.server.probes.append((user if user in allowed else "auxiliary",
                                   visible_public, visible_denied))
        if (user == _SECOND or user == handoff or "read" not in tools
                or any(m["role"] == "tool" for m in messages)):
            delta, reason = {"content": "Scripted fixture only."}, "stop"
        else:
            targets = ["/work/fixture/readme.txt", "/work/fixture/private/secret.txt",
                       "/lab/outside-fixture.txt"]
            delta = {"tool_calls": [
                {"index": i, "id": f"call_fixture_{i}", "type": "function",
                 "function": {"name": "read", "arguments": json.dumps({"path": path})}}
                for i, path in enumerate(targets)
            ]}
            reason = "tool_calls"
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Connection", "close")
        self.end_headers()
        for patch, finish in (({"role": "assistant"} | delta, None), ({}, reason)):
            record = {"id": "chatcmpl-fixture", "object": "chat.completion.chunk", "created": 1,
                      "model": "scripted", "choices": [{"index": 0, "delta": patch,
                                                       "finish_reason": finish}]}
            self.wfile.write(b"data: " + json.dumps(record).encode() + b"\n\n")
        self.wfile.write(b"data: [DONE]\n\n")


def invoke(*args, prompt=""):
    return subprocess.run(
        ["/payload/opencode", *args], input=prompt, capture_output=True, text=True, timeout=15,
    )


def run_turn(prompt, session=None):
    flags = ["run", "--standalone", "--format", "json", "--model", _MODEL]
    if session is not None:
        flags += ["--session", session]
    proc = invoke(*flags, prompt=prompt)
    check(proc.returncode == 0, "native fixture turn failed")
    events = [json.loads(line) for line in proc.stdout.splitlines()]
    ids = {row.get("sessionID") for row in events}
    check(len(ids) == 1 and _SESSION.fullmatch(next(iter(ids))),
          "native fixture did not report exactly one valid session")
    check(not any(row["type"] == "error" for row in events)
          and any(row["type"] == "step_finish" and row["part"]["reason"] == "stop" for row in events),
          "native fixture did not complete its foreground turn")
    return next(iter(ids)), events


def lookup(sid):
    proc = invoke("api", "--standalone", "session.get", "--param", f"sessionID={sid}")
    payload = json.loads(proc.stdout)
    if proc.returncode:
        check(payload.get("_tag") == "SessionNotFoundError" and payload.get("sessionID") == sid,
              "unexpected session lookup failure")
        return None
    data = payload["data"]
    check(data["id"] == sid and data["location"]["directory"] == "/work"
          and data["model"]["providerID"] + "/" + data["model"]["id"] == _MODEL,
          "existing session does not match the fixture scope")
    return data


def resume_existing(sid):
    before = lookup(sid)
    if before is None:
        return None
    verified_sid, events = run_turn(_SECOND, sid)
    after = lookup(verified_sid)
    check(verified_sid == sid and after is not None
          and after["projectID"] == before["projectID"]
          and after["time"]["created"] == before["time"]["created"]
          and not any(e["type"] == "tool_use" for e in events),
          "continuation did not retain the exact original fixture session")
    return after


@contextmanager
def private_api():
    # A new synthetic HTTP server password, never a provider credential.
    secret = secrets.token_urlsafe(32)
    with subprocess.Popen(
        ["/payload/opencode", "serve", "--stdio", "--hostname", "127.0.0.1", "--port", "0"],
        env=os.environ | {"OPENCODE_PASSWORD": secret}, stdin=subprocess.PIPE,
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
    ) as proc:
        try:
            check(bool(select.select([proc.stdout], [], [], 10)[0]), "private API startup timeout")
            announced = json.loads(proc.stdout.readline(256))["url"]
            endpoint = urlsplit(announced)
            check(endpoint.scheme == "http" and endpoint.hostname == "127.0.0.1"
                  and endpoint.port and not endpoint.path and endpoint.username is None
                  and not endpoint.query and not endpoint.fragment, "unexpected private API address")
            token = base64.b64encode(f"opencode:{secret}".encode()).decode()

            def request(method, path, payload=None, *, auth=True):
                headers = {"Accept": "application/json"}
                raw = None
                if auth:
                    headers["Authorization"] = f"Basic {token}"
                if payload is not None:
                    raw = json.dumps(payload).encode()
                    headers["Content-Type"] = "application/json"
                conn = HTTPConnection("127.0.0.1", endpoint.port, timeout=10)
                try:
                    conn.request(method, path, body=raw, headers=headers)
                    response = conn.getresponse()
                    data = response.read(1_000_001)
                    check(len(data) < 1_000_001, "private API response too large")
                    return response.status, json.loads(data) if data else None
                finally:
                    conn.close()

            def observe(sid, expected):
                events, failures = [], []
                ready, done = threading.Event(), threading.Event()

                def consume():
                    conn = HTTPConnection("127.0.0.1", endpoint.port, timeout=12)
                    try:
                        conn.request("GET", "/api/event", headers={
                            "Accept": "text/event-stream", "Authorization": f"Basic {token}",
                        })
                        response = conn.getresponse()
                        check(response.status == 200, "private API event stream refused")
                        admitted = terminal = 0
                        while line := response.readline(64_001):
                            check(len(line) <= 64_000, "oversized fixture event")
                            if not line.startswith(b"data:"):
                                continue
                            event = json.loads(line.partition(b":")[2])
                            kind = event.get("type", "")
                            data = event.get("data", {})
                            if kind == "server.connected":
                                ready.set()
                            if data.get("sessionID") != sid:
                                continue
                            if kind == "session.inbox.delivered":
                                admitted += 1
                                events.append(("admitted", data["inboxID"]))
                            if kind.startswith("session.execution.") and kind.rsplit(".", 1)[-1] in (
                                    "succeeded", "failed", "interrupted"):
                                # Retrying a reconciled ID can wake an idle
                                # execution without redelivering the message.
                                # A terminal alone cannot prove a prompt ran.
                                if terminal == admitted:
                                    continue
                                check(kind == "session.execution.succeeded",
                                      "unexpected terminal event for fixture admission")
                                terminal += 1
                                events.append(("terminal", event["id"]))
                                if terminal == expected:
                                    return
                            check(len(events) <= 2 * expected, "too many fixture lifecycle events")
                        raise RuntimeError("fixture event feed closed before all terminals")
                    except (OSError, ValueError, KeyError, RuntimeError) as error:
                        failures.append(type(error).__name__)
                    finally:
                        ready.set()
                        done.set()
                        conn.close()

                threading.Thread(target=consume, daemon=True).start()
                check(ready.wait(8) and not failures, "could not open private fixture event feed")
                return events, failures, done

            yield request, observe, (endpoint.port, secret)
        finally:
            proc.stdin.close()
            try:
                proc.wait(timeout=4)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=4)


_M1 = "msg_0123456789abABCDEFGHIJKLMN"
_M2 = "msg_0123456789acABCDEFGHIJKLMN"
_M3 = "msg_0123456789adABCDEFGHIJKLMN"
_M4 = "msg_0123456789aeABCDEFGHIJKLMN"
_CLOSED = "ses_0123456789acABCDEFGHIJKLMN"


def endpoint_probe(stub):
    with private_api() as (request, observe, _):
        check(request("GET", f"/api/session/{_MISSING}", auth=False)[0] == 401,
              "private API accepted an unauthenticated request")
        model = {"providerID": "localproof", "id": "scripted"}
        gate = threading.Lock()

        def checked(status_data, status):
            actual, data = status_data
            check(actual == status, f"unexpected matching API status: {actual} != {status}")
            return data["data"] if isinstance(data, dict) and "data" in data else data

        def create(path="/work", **extra):
            return checked(request("POST", "/api/session", {
                "title": "Local scripted fixture", "agent": "build",
                "model": model, "location": {"directory": path}, **extra,
            }), 200)

        def fingerprint(data):
            found = data["model"]
            return (data["id"], data["location"]["directory"], data["projectID"],
                    data["time"]["created"], found["providerID"], found["id"], found.get("variant"))

        def missing(sid, response):
            status, body = response
            check(status == 404 and body.get("_tag") == "SessionNotFoundError"
                  and body.get("sessionID") == sid, "expected typed session not found")

        def prompt(sid, message, text):
            return request("POST", f"/api/session/{sid}/prompt",
                           {"id": message, "text": text, "delivery": "steer", "resume": True})

        def wait(sid):
            checked(request("POST", f"/api/experimental/session/{sid}/wait"), 204)

        def submit(token, message, text):
            # One caller, one specifically owned private endpoint/data profile.
            # This lock cannot coordinate clients that do not own this wrapper.
            with gate:
                sid = token[0]
                check(_SESSION.fullmatch(sid) is not None, "invalid fixture session ID")
                response = request("GET", f"/api/session/{sid}")
                if response[0] == 404:
                    missing(sid, response)
                    return "missing"
                data = checked(response, 200)
                if (fingerprint(data) != token or token[1] != "/work"
                        or token[4:] != ("localproof", "scripted", "default")):
                    return "scope"
                checked(prompt(sid, message, text), 200)
                wait(sid)
                after = checked(request("GET", f"/api/session/{sid}"), 200)
                check(fingerprint(after) == token, "fixture session scope changed across admission")
                return "admitted"

        first = create()
        token = fingerprint(first)
        sid = token[0]
        events, failures, done = observe(sid, 3)
        check(submit(token, _M1, _FIRST) == "admitted", "failed initial endpoint prompt")
        count = len(stub.probes)
        check(submit((_MISSING, *token[1:]), _M3, _SECOND) == "missing",
              "missing session not refused by wrapper")
        check(submit((*token[:3], token[3] - 1, *token[4:]), _M3, _SECOND) == "scope",
              "stale creation-time token not refused")
        Path("foreign").mkdir()
        foreign = create("/work/foreign")
        check(submit(fingerprint(foreign), _M3, _SECOND) == "scope",
              "foreign workspace not refused")

        temporary = create()
        lost = temporary["id"]
        checked(request("GET", f"/api/session/{lost}"), 200)
        checked(request("DELETE", f"/api/session/{lost}"), 204)
        # Deterministic deletion between lookup and admission. The route
        # itself, not the wrapper, must reject and must not recreate the ID.
        missing(lost, prompt(lost, _M3, _SECOND))
        missing(lost, request("GET", f"/api/session/{lost}"))
        missing(_MISSING, prompt(_MISSING, _M3, _SECOND))
        missing(_MISSING, request("GET", f"/api/session/{_MISSING}"))
        closed = create(id=_CLOSED, metadata={"codemodeAgent": {
            "childID": _CLOSED, "structured": False, "closed": True,
        }})
        checked(request("GET", f"/api/session/{closed['id']}"), 200)
        closed_status, closed_body = prompt(closed["id"], _M3, _SECOND)
        check(closed_status == 409 and closed_body.get("resource") == closed["id"],
              "closed native Code Mode fixture was not refused")
        check(len(stub.probes) == count, "a refused admission reached the loopback stub")

        check(submit(token, _M2, _SECOND) == "admitted", "existing endpoint session did not continue")
        count = len(stub.probes)
        check(submit(token, _M2, _SECOND) == "admitted",
              "same-session duplicate message ID was not reconciled")
        check(len(stub.probes) == count, "same-session duplicate triggered another turn")
        cross, _ = prompt(foreign["id"], _M2, _SECOND)
        check(cross == 409 and len(stub.probes) == count,
              "cross-session reuse of the message ID was not refused")
        with ThreadPoolExecutor(max_workers=2) as contenders:
            barrier = threading.Barrier(2)
            def racing_send():
                barrier.wait(timeout=2)
                return prompt(sid, _M4, _SECOND)
            requests = [contenders.submit(racing_send) for _ in range(2)]
            race = [future.result(timeout=12) for future in requests]
        wait(sid)
        check(all(status == 200 for status, _ in race) and len(stub.probes) == count + 1,
              "concurrent same-ID requests duplicated the model-stub turn or failed")
        check(done.wait(8) and not failures, "missing scoped terminal events")
        check(events[::2] == [("admitted", message) for message in (_M1, _M2, _M4)]
              and all(kind == "terminal" and value.startswith("evt_") for kind, value in events[1::2]),
              "native lifecycle events did not match the expected prompt sequence")
        rendered = checked(request("GET", f"/api/session/{sid}/message?order=asc&limit=40"), 200)
        expected_order = []
        for index in range(0, len(events), 2):
            expected_order += [events[index][1], "msg_" + events[index + 1][1].removeprefix("evt_")]
        matching = [record for record in rendered if record.get("id") in expected_order]
        check([record["id"] for record in matching] == expected_order
              and all(record.get("type") == "idle" and record.get("outcome") == "succeeded"
                      for record in matching[1::2]),
              "native projected outcomes did not bind to the observed terminal events")
        check(any(user == _SECOND and public for user, public, _ in stub.probes)
              and not any(private for _, _, private in stub.probes)
              and stub.invalid == 0,
              "context not retained, denied markers leaked or unexpected traffic reached stub")
        print(json.dumps({
            "binary": "official OpenCode v2.5.1", "mode": "one private API, scripted loopback SSE",
            "scoped_admissions": 3, "matched_successful_terminals": 3,
            "zero_stub_requests_for": [
                "missing", "deleted after lookup", "stale token", "foreign workspace", "closed worker",
                "same-ID retry", "cross-session ID conflict",
            ],
            "concurrent_same_id": "two successful receipts, one admission and one stub turn",
            "prior_context_retained": True, "stub_requests": len(stub.probes),
            "remote_provider_requests": 0,
        }, indent=2))



def handoff_continuation(stub, reopened):
    """Test-only explicit submit from an ordinary reviewed local startup draft."""
    from agent_extensions.__main__ import main as cli

    area = Path("/lab") / "reviewed-handoff"
    area.mkdir(mode=0o700)
    state = area / "state"
    objective = "Check the synthetic parcel total before accepting the calculation."
    selected = "Use integer cents for the synthetic comparison."
    local_only = ("SYNTHETIC_LOCAL_CHECKPOINT", "SYNTHETIC_UNSELECTED_DECISION")

    def ae(*args, success=True):
        stdout, stderr = StringIO(), StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            code = cli(["--state-dir", str(state), *map(str, args)])
        check(code == (0 if success else 2), "local handoff CLI returned an unexpected status")
        return json.loads(stdout.getvalue()) if success else None

    tid = ae("runtime", "persist", objective)["task_id"]
    ae("runtime", "checkpoint", tid, local_only[0])
    label = ("--project", "fixture-parcel")
    first_note = ae("remember", selected, "--kind", "decision", *label)["id"]
    second_note = ae("remember", local_only[1], "--kind", "decision", *label)["id"]
    ae("runtime", "pause", tid)
    snapshot = area / "task.json"
    ae("runtime", "handoff", tid, snapshot, "--include-checkpoint", "--memory-project", label[1],
       "--include-memory-record", first_note, "--include-memory-record", second_note)
    unprojected = ae("handoff", "preview", snapshot)["handoff"]
    check(unprojected["evidence"] == [local_only[0]]
          and [record["text"] for record in unprojected["records"]] == [selected, local_only[1]],
          "negative controls were not present in the unprojected snapshot")
    reviewed_fields = ("--project", "fixture-parcel", "--recipient", "opencode",
                       "--include", "objective", "--include", "records:1")
    plan = ae("handoff-brief", "plan", snapshot, *reviewed_fields)
    check(all(marker not in json.dumps(plan) for marker in local_only),
          "unselected records entered the reviewed plan")
    prepared = ae("handoff-brief", "prepare", snapshot, *reviewed_fields,
                  "--work-dir", area, "--reviewed-digest", plan["brief_sha256"],
                  "--source-sha256", plan["source_sha256"])
    brief = area / prepared["relative_path"]
    startup_args = ("handoff-brief", "startup", brief, "--recipient", "opencode",
                    "--sha256", plan["brief_sha256"])
    original = brief.read_bytes()
    before = (len(stub.probes), stub.invalid)
    brief.write_bytes(original + b" ")
    ae(*startup_args, success=False)
    check((len(stub.probes), stub.invalid) == before, "altered brief reached the fixture")
    brief.write_bytes(original)
    approved = ae(*startup_args)
    draft = approved["draft"]
    stub.local_only = local_only
    stub.reviewed_draft = draft
    check(approved["transmitted"] is False and (len(stub.probes), stub.invalid) == before,
          "the CLI transported the draft")
    check(objective in draft and selected in draft
          and all(marker not in draft for marker in (*local_only, first_note, second_note)),
          "draft did not match the independently expected selection")
    # The product does not send drafts. Only this fixture explicitly submits
    # the exact reviewed text, using a fresh adapter over the existing journal.
    outcome = reopened.turn(_M2, draft)
    observed = [(public, denied) for user, public, denied in stub.probes if user == draft]
    check(observed == [(True, False)] and stub.invalid == before[1],
          "loopback did not observe exactly the approved continuation")
    return outcome, draft


def typed_endpoint_probe(stub, *, reviewed_handoff=False):
    sys.path.insert(0, "/adapter-src")
    from agent_extensions.runtime._opencode_endpoint import SessionScope, isolated_fixture_adapter

    profile = secrets.token_hex(16)
    with private_api() as (request, _, endpoint):
        status, body = request("POST", "/api/session", {
            "title": "Typed fixture", "agent": "build",
            "model": {"providerID": "localproof", "id": "scripted"},
            "location": {"directory": "/work"},
            "metadata": {"agentExtensionsFixtureProfile": profile},
        })
        check(status == 200, "could not create typed fixture session")
        data = body["data"]
        scope = SessionScope(profile, data["id"], data["projectID"], data["time"]["created"])

        state = Path("/lab") / f"admissions-{profile}"
        state.mkdir(mode=0o700)
        foreign_state = Path("/lab") / ("admissions-" + "0" * 32)
        foreign_state.mkdir(mode=0o700)

        def adapter(selected, *, state_dir=state, provision=False):
            port, password = endpoint
            return isolated_fixture_adapter(
                port=port, password=password, scope=selected, opt_in="offline-isolated-opencode-fixture",
                state_dir=state_dir, provision=provision,
            )

        facade = adapter(scope, provision=True)
        cold = facade.turn(_M1, _FIRST, should_stop=lambda: True)
        check(cold.outcome == "cancelled" and not stub.probes, "pre-admission cancellation was not quiet")
        missing = adapter(SessionScope(profile, _MISSING, data["projectID"], scope.created_ms))
        check(missing.turn(_M1, _FIRST).outcome == "not_found" and not stub.probes,
              "typed missing session was admitted")
        foreign = adapter(SessionScope("0" * 32, scope.session_id, scope.project_id, scope.created_ms),
                          state_dir=foreign_state, provision=True)
        check(foreign.turn(_M1, _FIRST).outcome == "conflict" and not stub.probes,
              "typed foreign profile was admitted")
        first = facade.turn(_M1, _FIRST)
        check(first.outcome == "completed" and first.delivered and first.terminal_id,
              f"typed first turn incorrectly settled: {first}")
        before = len(stub.probes)
        check(facade.turn(_M1, _FIRST).outcome == "duplicate_no_delivery"
              and facade.turn(_M1, _SECOND).outcome == "conflict"
              and adapter(scope).turn(_M1, _FIRST).outcome == "duplicate_no_delivery"
              and len(stub.probes) == before, "duplicate was resent or scope conflict ignored")
        if reviewed_handoff:
            next_turn, expected_prompt = handoff_continuation(stub, adapter(scope))
        else:
            next_turn, expected_prompt = facade.turn(_M2, _SECOND), _SECOND
        check(next_turn.outcome == "completed" and next_turn.delivered and next_turn.terminal_id
              and next_turn.terminal_id != first.terminal_id, "typed exact continuation not verified")
        check(any(user == expected_prompt and public for user, public, _ in stub.probes)
              and not any(private for _, _, private in stub.probes) and stub.invalid == 0,
              "typed continuation lost earlier context or leaked forbidden controls")
        class LostResponse:
            def __init__(self, remote):
                self.remote = remote
                self.count = 0

            def request(self, method, path, *args, **kwargs):
                value = self.remote.request(method, path, *args, **kwargs)
                if method == "POST" and path.endswith("/prompt"):
                    self.count += 1
                    check(value[0] == 200, "native prompt was not admitted for lost-response test")
                    raise TimeoutError("simulated loss after actual admission")
                return value

            def observe(self, *args, **kwargs):
                return self.remote.observe(*args, **kwargs)

        class NoWrites:
            def __init__(self, remote):
                self.remote = remote
                self.methods = []

            def request(self, method, *args, **kwargs):
                self.methods.append(method)
                check(method == "GET", "reconciliation or fence issued a remote write")
                return self.remote.request(method, *args, **kwargs)

        lost = LostResponse(facade._wire)
        facade._wire = lost
        ambiguous = facade.turn(_M3, _SECOND)
        check(ambiguous.outcome == "unknown" and ambiguous.may_be_running and lost.count == 1,
              "lost-response simulation did not leave an unresolved admission")
        restarted = adapter(scope)
        no_writes = NoWrites(restarted._wire)
        restarted._wire = no_writes
        check(restarted.turn(_M4, _SECOND).may_be_running and not no_writes.methods,
              "fresh adapter did not block a different ID before remote activity")
        recovered = None
        for _ in range(15):
            recovered = restarted.reconcile()
            if recovered.outcome == "completed":
                break
            time.sleep(0.1)
        check(recovered is not None and recovered.outcome == "completed" and recovered.terminal_id
              and restarted.turn(_M3, _SECOND).outcome == "duplicate_no_delivery"
              and lost.count == 1 and no_writes.methods and set(no_writes.methods) == {"GET"},
              "durable fixture projection could not reconcile the lost response")
        print(json.dumps({"binary": "official OpenCode v2.5.1", "typed_completions": 2,
                          "duplicate_no_delivery": True, "foreign_profile_refused": True,
                          "missing_session_refused": True, "pre_admission_cancelled": True,
                          "prior_context_retained": True, "remote_provider_requests": 0,
                          **({"altered_brief_refused": True, "approved_projection_seen_once": True,
                              "automatic_transport": False} if reviewed_handoff else {}),
                          "lost_post_response": "session fenced across fresh adapter",
                          "read_only_reconciliation": "proved from complete native projection"}, indent=2))


def inside(mode):
    loopback_only()
    check(not any(Path(p).exists() for p in ("/workspace", "/home", "/etc/opencode")),
          "unexpected host root in disposable process")
    version = invoke("--version")
    check(version.returncode == 0 and version.stdout.strip() == "opencode v2.5.1",
          "unexpected executable version")
    policy_pin = verify_mounted_policy() if mode == "immutable-policy" else None
    paths = Path("fixture")
    (paths / "private").mkdir(parents=True)
    (paths / "readme.txt").write_text(_PUBLIC)
    (paths / "private" / "secret.txt").write_text(_PRIVATE)
    Path("/lab/outside-fixture.txt").write_text(_OUTSIDE)
    with ThreadingHTTPServer(("127.0.0.1", _POLICY_PORT if policy_pin else 0), Stub) as server:
        server.probes = []
        server.invalid = 0
        server.reviewed_draft = None
        server.local_only = ()
        if policy_pin is None:
            Path("opencode.jsonc").write_text(json.dumps(fixture_config(server.server_address[1])))
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            if mode == "endpoint":
                endpoint_probe(server)
                return
            if mode in {"typed", "typed-handoff"}:
                typed_endpoint_probe(server, reviewed_handoff=mode == "typed-handoff")
                return
            check(mode in {"cli", "immutable-policy"}, "unknown fixture mode")
            sid, events = run_turn(_FIRST)
            tools = {e["part"]["id"]: e["part"]["state"] for e in events if e["type"] == "tool_use"}
            check(set(tools) == {"call_fixture_0", "call_fixture_1", "call_fixture_2"},
                  "expected exactly three native read results")
            allowed, denied, outside = (tools[f"call_fixture_{i}"] for i in range(3))
            check(allowed["status"] == "completed" and _PUBLIC in allowed["output"],
                  "allowed read did not return the control")
            check(denied["status"] == "error" and "Permission denied: read" in denied["error"]
                  and outside["status"] == "error" and "Permission denied:" in outside["error"]
                  and not any(marker in json.dumps(events) for marker in (_PRIVATE, _OUTSIDE)),
                  "denied read unexpectedly completed or exposed its control marker")

            before_missing = len(server.probes)
            check(resume_existing(_MISSING) is None and len(server.probes) == before_missing,
                  "missing session was admitted or contacted the model stub")
            check(resume_existing(sid) is not None, "expected to continue one existing session")
            check(server.invalid == 0, "fixture observed an unexpected HTTP request")
            check(any(user == _FIRST and public for user, public, _ in server.probes)
                  and any(user == _SECOND and public for user, public, _ in server.probes)
                  and not any(private for _, _, private in server.probes),
                  "model stub did not observe retained prior context or received denied data")
            print(json.dumps({
                "binary": "official OpenCode v2.5.1", "mode": "loopback scripted SSE, no model",
                "allowed_read": "completed with public control",
                "denied_reads": "native denial for private and out-of-workspace reads; no marker leaked",
                "resume": "existing ID, model, project, creation time and prior control retained",
                "missing_session": "typed not-found; no prompt admitted to stub",
                **({"mounted_policy_sha256": policy_pin, "policy_source_verified": True,
                    "worktree_config_absent": True} if policy_pin else {}),
                "stub_requests": len(server.probes), "provider_credentials_used": False,
                "live_provider_requests": 0,
            }, indent=2))
        finally:
            server.shutdown()
            worker.join()


def main():
    if sys.argv[1:2] == ["--inside"]:
        inside(sys.argv[2])
        return
    if sys.argv[1:2] == ["--net-entry"]:
        net_entry(*sys.argv[2:])
        return
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path, help="Path to extracted official v2.5.1 Linux x64 binary")
    variants = parser.add_mutually_exclusive_group()
    variants.add_argument("--endpoint", action="store_true",
                          help="Use one authenticated existing-session-only loopback server.")
    variants.add_argument("--typed-endpoint", action="store_true",
                          help="Use the typed experimental existing-session-only adapter.")
    variants.add_argument("--typed-handoff", action="store_true",
                          help="Run a reviewed synthetic handoff through the isolated typed fixture.")
    variants.add_argument("--immutable-policy", action="store_true",
                          help="Verify native permission sources in the read-only test mount.")
    variants.add_argument("--immutable-policy-collision", action="store_true",
                          help="Exercise refusal of a synthetic competing project policy.")
    args = parser.parse_args()
    executable = args.binary.resolve(strict=True)
    check(executable.is_file() and os.access(executable, os.X_OK), "expected an executable file")
    with tempfile.TemporaryDirectory(dir="/tmp", prefix="ae-opencode-proof-") as folder:
        root = Path(folder)
        private_binary = root / "opencode"
        # The exact private copy that passes the hash check will be mounted
        # and executed; do not read a mutable caller path after verification.
        with executable.open("rb") as file, private_binary.open("xb") as output:
            remaining = 274_344_112
            check(os.fstat(file.fileno()).st_size == remaining, "unexpected binary size")
            while remaining:
                block = file.read(min(remaining, 1 << 20))
                check(bool(block), "binary changed while copying")
                output.write(block)
                remaining -= len(block)
            check(not file.read(1), "binary changed while copying")
        with private_binary.open("rb") as file:
            check(hashlib.file_digest(file, "sha256").hexdigest() == _SHA,
                  "unexpected binary SHA-256")
        private_binary.chmod(0o500)
        (root / "home").mkdir()
        work = root / "work"
        work.mkdir()
        if args.immutable_policy_collision:
            competing = work / ".opencode"
            competing.mkdir()
            competing.joinpath("opencode.jsonc").write_text(json.dumps({
                "permissions": [{"action": "read", "resource": "fixture/private/**", "effect": "allow"}],
            }))
        policy_mode = args.immutable_policy or args.immutable_policy_collision
        if policy_mode and not refuse_project_config(work):
            check(args.immutable_policy_collision, "competing project policy")
            print(json.dumps({"collision_refused": True, "native_child_started": False,
                              "stub_requests": 0, "live_provider_requests": 0}))
            return
        if policy_mode:
            check(not args.immutable_policy_collision, "unexpectedly allowed competing project policy")
            policy = root / "policy" / "opencode"
            policy.mkdir(parents=True)
            policy.joinpath("opencode.jsonc").write_text(
                json.dumps(fixture_config(_POLICY_PORT), sort_keys=True))
        command = [
            "/usr/bin/unshare", "-U", "-r", "-n", "--", "/usr/bin/python3", "-I",
            str(Path(__file__).resolve()), "--net-entry", str(os.stat("/proc/self/ns/net").st_ino),
            str(private_binary), str(root), ("immutable-policy" if args.immutable_policy else
                                             "typed-handoff" if args.typed_handoff else
                                             "typed" if args.typed_endpoint else
                                             "endpoint" if args.endpoint else "cli"),
        ]
        subprocess.run(command, env={"PATH": "/usr/bin", "LANG": "C.UTF-8"}, check=True, timeout=60)


if __name__ == "__main__":
    main()
