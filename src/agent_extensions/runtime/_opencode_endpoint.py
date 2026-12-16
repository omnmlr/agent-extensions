"""Experimental existing-session adapter, restricted to the offline fixture."""

from __future__ import annotations

import base64
from contextlib import contextmanager
from dataclasses import dataclass, field
from hashlib import sha256
import http.client
import json
import math
from pathlib import Path
import re
import socket
import sys
import threading
import time
from urllib.parse import urlencode
from typing import Callable, Literal

from ..evidence._input import strict_json
from ._opencode_fence import AdmissionFence, FenceProblem

_SESSION = re.compile(r"ses_[0-9a-f]{12}[A-Za-z0-9]{14}")
_MESSAGE = re.compile(r"msg_[0-9a-f]{12}[A-Za-z0-9]{14}")
_EVENT = re.compile(r"evt_[0-9a-f]{12}[A-Za-z0-9]{14}")
_PROFILE = re.compile(r"[a-f0-9]{32}")
_PROJECT = re.compile(r"[a-f0-9]{40}")
_MAX_BODY = 1 << 20
_MAX_EVENT = 64_000
_MAX_EVENTS = 256
_MAX_TURN_SECONDS = 30
_MAX_FIXTURE_LIFETIME = 120
_MIN_ADMISSION_GAP = 0.2
_OPT_IN = "offline-isolated-opencode-fixture"
_SCOPE_META = "agentExtensionsFixtureProfile"
_FIXTURE_MODEL = ("localproof", "scripted", "default")

Outcome = Literal["completed", "failed", "not_found", "conflict", "duplicate_no_delivery",
                  "unknown", "cancelled"]


class _Stopped(RuntimeError):
    pass


class _Unknown(RuntimeError):
    pass


@dataclass(frozen=True)
class SessionScope:
    profile_id: str
    session_id: str
    project_id: str
    created_ms: int
    directory: str = "/work"
    provider: str = "localproof"
    model: str = "scripted"
    variant: str = "default"

    def __post_init__(self):
        if not (all(isinstance(value, str) for value in (self.profile_id, self.session_id, self.project_id))
                and _PROFILE.fullmatch(self.profile_id) and _SESSION.fullmatch(self.session_id)
                and _PROJECT.fullmatch(self.project_id) and type(self.created_ms) is int
                and 0 < self.created_ms < 2**53 and self.directory == "/work"
                and (self.provider, self.model, self.variant) == _FIXTURE_MODEL):
            raise ValueError("expected an exact offline fixture session scope")

    def matches(self, value):
        if not isinstance(value, dict):
            return False
        location, model, metadata, created = (value.get(key) for key in
                                              ("location", "model", "metadata", "time"))
        return (all(isinstance(x, dict) for x in (location, model, metadata, created))
                and value.get("id") == self.session_id
                and value.get("projectID") == self.project_id
                and location.get("directory") == self.directory
                and metadata.get(_SCOPE_META) == self.profile_id
                and (model.get("providerID"), model.get("id"), model.get("variant"))
                == (self.provider, self.model, self.variant)
                and type(created.get("created")) is int and created["created"] == self.created_ms)


@dataclass(frozen=True)
class TurnReceipt:
    outcome: Outcome
    received_admission: bool = False
    delivered: bool = False
    terminal_id: str | None = None
    may_be_running: bool = False


@dataclass(frozen=True)
class _Control:
    deadline: float
    stop: Callable[[], bool]

    def remaining(self):
        if self.stop():
            raise _Stopped
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise _Unknown
        return remaining


@dataclass(frozen=True)
class _Loopback:
    port: int
    password: str = field(repr=False)

    @contextmanager
    def flow(self, method, path, control, *, payload=None, event_feed=False):
        # This class takes a port, not a URL. No proxy, redirect, inherited
        # config, alternate endpoint, or externally discoverable credential.
        conn = http.client.HTTPConnection("127.0.0.1", self.port,
                                          timeout=min(1., control.remaining()))
        done = threading.Event()
        watcher = None
        try:
            conn.connect()
            sock = conn.sock
            sock.settimeout(control.remaining())

            def stop_io():
                while not done.wait(0.03):
                    try:
                        control.remaining()
                    except Exception:
                        try:
                            sock.shutdown(socket.SHUT_RDWR)
                        except OSError:
                            pass
                        return

            watcher = threading.Thread(target=stop_io, daemon=True)
            watcher.start()
            credential = base64.b64encode(f"opencode:{self.password}".encode()).decode()
            headers = {
                "Authorization": f"Basic {credential}",
                "Accept": "text/event-stream" if event_feed else "application/json",
            }
            body = None
            if payload is not None:
                body = json.dumps(payload).encode()
                headers["Content-Type"] = "application/json"
            control.remaining()
            conn.request(method, path, body=body, headers=headers)
            response = conn.getresponse()
            yield response
        finally:
            done.set()
            conn.close()
            if watcher is not None:
                watcher.join(timeout=0.2)

    def request(self, method, path, control, *, payload=None):
        with self.flow(method, path, control, payload=payload) as response:
            raw = response.read(_MAX_BODY + 1)
            if len(raw) > _MAX_BODY:
                raise _Unknown
            control.remaining()
            return response.status, strict_json(raw) if raw else None

    @contextmanager
    def observe(self, control):
        with self.flow("GET", "/api/event", control, event_feed=True) as response:
            if response.status != 200 or response.getheader("Content-Type", "").split(";")[0] != "text/event-stream":
                raise _Unknown

            def events():
                size, count = 0, 0
                for line in iter(lambda: response.readline(_MAX_EVENT + 1), b""):
                    control.remaining()
                    size += len(line)
                    if len(line) > _MAX_EVENT or size > _MAX_BODY or not line.endswith(b"\n"):
                        raise _Unknown
                    if not line.startswith(b"data:"):
                        continue
                    count += 1
                    if count > _MAX_EVENTS:
                        raise _Unknown
                    item = strict_json(line.partition(b":")[2])
                    if not isinstance(item, dict):
                        raise _Unknown
                    yield item

            yield events()


def _data(payload):
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), dict):
        raise _Unknown
    return payload["data"]


def _typed_missing(status, payload, sid):
    return (status == 404 and isinstance(payload, dict)
            and payload.get("_tag") == "SessionNotFoundError" and payload.get("sessionID") == sid)


def _message_id(event):
    value = event.get("id")
    if not isinstance(value, str) or not _EVENT.fullmatch(value):
        raise _Unknown
    return "msg_" + value.removeprefix("evt_")


class _Adapter:
    def __init__(self, scope, transport, fence):
        self.scope = scope
        self._wire = transport
        self._fence = fence
        self._lock = threading.Lock()
        self._expiry = time.monotonic() + _MAX_FIXTURE_LIFETIME
        self._next_admission = 0.

    def turn(self, message_id, prompt, *, timeout=10., should_stop=lambda: False):
        if (not isinstance(message_id, str) or not _MESSAGE.fullmatch(message_id)
                or not isinstance(prompt, str) or not 1 <= len(prompt.encode()) <= 4096
                or not prompt.strip() or not callable(should_stop)
                or type(timeout) not in (int, float) or not math.isfinite(timeout)
                or not 0.1 <= timeout <= _MAX_TURN_SECONDS):
            raise ValueError("expected valid bounded offline fixture intent")
        control = _Control(min(time.monotonic() + timeout, self._expiry), should_stop)
        if should_stop():
            return TurnReceipt("cancelled")
        if not self._lock.acquire(blocking=False):
            return TurnReceipt("conflict")
        try:
            return self._turn(message_id, prompt, control)
        finally:
            self._lock.release()

    def _turn(self, message_id, prompt, control):
        sid = self.scope.session_id
        path = f"/api/session/{sid}"
        digest = sha256(prompt.encode()).digest()
        write_attempt = admitted = delivered = False
        terminal = None
        try:
            verdict = self._fence.inspect(self.scope, message_id, digest)
            if verdict == "fenced":
                return TurnReceipt("unknown", may_be_running=True)
            if verdict != "new":
                return TurnReceipt(verdict)
            status, body = self._wire.request("GET", path, control)
            if _typed_missing(status, body, sid):
                return TurnReceipt("not_found")
            if status != 200:
                return TurnReceipt("unknown")
            if not self.scope.matches(_data(body)):
                return TurnReceipt("conflict")
            status, body = self._wire.request("GET", f"{path}/message/{message_id}", control)
            if status == 200:
                if _data(body).get("id") != message_id:
                    return TurnReceipt("unknown")
                return TurnReceipt("duplicate_no_delivery")
            if (status != 404 or not isinstance(body, dict)
                    or body.get("_tag") != "MessageNotFoundError"
                    or body.get("messageID") != message_id):
                return TurnReceipt("unknown")
            with self._wire.observe(control) as events:
                start = next(events, None)
                if not isinstance(start, dict) or start.get("type") != "server.connected":
                    return TurnReceipt("unknown")
                while self._next_admission > time.monotonic():
                    time.sleep(min(0.03, control.remaining()))
                control.remaining()
                # A competing process may have reserved another message
                # since preflight. Commit the session-wide fence before POST.
                write_attempt = True  # Even an ambiguous local commit is conservative.
                verdict = self._fence.reserve(self.scope, message_id, digest)
                if verdict == "fenced":
                    return TurnReceipt("unknown", may_be_running=True)
                if verdict != "new":
                    return TurnReceipt(verdict)
                self._next_admission = time.monotonic() + _MIN_ADMISSION_GAP
                status, body = self._wire.request("POST", f"{path}/prompt", control, payload={
                    "id": message_id, "text": prompt, "delivery": "steer", "resume": True,
                })
                if _typed_missing(status, body, sid):
                    self._fence.settle(self.scope, message_id, digest, "not_found")
                    return TurnReceipt("not_found")
                if (status == 409 and isinstance(body, dict)
                        and body.get("_tag") == "ConflictError"
                        and body.get("resource") in (sid, message_id)):
                    self._fence.settle(self.scope, message_id, digest, "conflict")
                    return TurnReceipt("conflict")
                if status != 200 or _data(body).get("id") != message_id:
                    raise _Unknown
                admitted = True
                for event in events:
                    control.remaining()
                    data = event.get("data")
                    if not isinstance(data, dict) or data.get("sessionID") != sid:
                        continue
                    kind = event.get("type")
                    if kind == "session.inbox.delivered":
                        if data.get("inboxID") != message_id or delivered:
                            raise _Unknown  # Not the single admitted turn.
                        delivered = True
                    if delivered and kind in ("session.execution.succeeded",
                                              "session.execution.failed",
                                              "session.execution.interrupted"):
                        terminal = _message_id(event)
                        break
                if terminal is None:
                    raise _Unknown
            status, body = self._wire.request("GET", f"{path}/message/{terminal}", control)
            if status != 200:
                raise _Unknown
            record = _data(body)
            expected = kind.rsplit(".", 1)[-1]
            if (record.get("id") != terminal or record.get("type") != "idle"
                    or record.get("outcome") != expected):
                raise _Unknown
            status, body = self._wire.request("GET", path, control)
            if status != 200 or not self.scope.matches(_data(body)):
                raise _Unknown
            outcome = _terminal_outcome(expected)
            self._fence.settle(self.scope, message_id, digest, outcome, terminal)
            return TurnReceipt(outcome, admitted, delivered, terminal)
        except FenceProblem:
            return TurnReceipt("unknown", admitted, delivered, terminal, True)
        except (_Stopped, _Unknown, OSError, ValueError, TypeError, KeyError,
                http.client.HTTPException):
            # A lost response after a possible write is not cancellation,
            # completion, or permission to issue another provider request.
            outcome = "cancelled" if not write_attempt and control.stop() else "unknown"
            return TurnReceipt(outcome, admitted, delivered, terminal, write_attempt)


    def reconcile(self, *, timeout=10., should_stop=lambda: False):
        """Read bounded native projection; never send, wake, retry or interrupt a prompt."""
        if (type(timeout) not in (int, float) or not math.isfinite(timeout)
                or not 0.1 <= timeout <= _MAX_TURN_SECONDS or not callable(should_stop)):
            raise ValueError("expected bounded fixture reconciliation")
        if not self._lock.acquire(blocking=False):
            return TurnReceipt("conflict")
        try:
            ctl = _Control(min(time.monotonic() + timeout, self._expiry), should_stop)
            ctl.remaining()
            pending = self._fence.pending(self.scope)
            if pending is None:
                return TurnReceipt("unknown")
            terminal, outcome = self._projected_terminal(ctl, pending)
            self._fence.settle(self.scope, pending.message, pending.payload, outcome, terminal)
            return TurnReceipt(outcome, True, True, terminal)
        except (_Stopped, _Unknown, OSError, ValueError, TypeError, KeyError,
                http.client.HTTPException):
            # A missing/deleted session, a lost log or absent projection does
            # not prove that the prior POST had no effects.
            return TurnReceipt("unknown", may_be_running=True)
        finally:
            self._lock.release()

    def _projected_terminal(self, control, pending):
        path = f"/api/session/{self.scope.session_id}"
        status, body = self._wire.request("GET", path, control)
        if status != 200:
            raise _Unknown
        before = _data(body)
        if not self.scope.matches(before) or not _settled_clock(before.get("time")):
            raise _Unknown
        status, page = self._wire.request("GET", f"{path}/message?order=asc&limit=64", control)
        if (status != 200 or not isinstance(page, dict) or not isinstance(page.get("data"), list)
                or not isinstance(page.get("cursor"), dict) or not 0 < len(page["data"]) < 64):
            raise _Unknown
        cursor = page["cursor"].get("next")
        # Native v2.5.1 offers a next cursor on every nonempty page,
        # including the last. An empty successor proves the bounded tail.
        if not isinstance(cursor, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,512}", cursor):
            raise _Unknown
        status, next_page = self._wire.request(
            "GET", f"{path}/message?" + urlencode({"cursor": cursor, "limit": 64}), control,
        )
        if status != 200 or not isinstance(next_page, dict) or next_page.get("data") != []:
            raise _Unknown
        rows = page["data"]
        if any(not isinstance(row, dict) for row in rows):
            raise _Unknown
        matching = [i for i, row in enumerate(rows) if row.get("id") == pending.message]
        if len(matching) != 1:
            raise _Unknown
        user, *tail = rows[matching[0]:]
        text = user.get("text")
        if (user.get("type") != "user" or not isinstance(text, str)
                or sha256(text.encode()).digest() != pending.payload or len(tail) < 2):
            raise _Unknown
        *assistants, ending = tail
        model = {"providerID": self.scope.provider, "id": self.scope.model, "variant": self.scope.variant}
        if any(row.get("type") != "assistant" or row.get("model") != model
               or not isinstance(row.get("time"), dict)
               or type(row["time"].get("completed")) is not int for row in assistants):
            raise _Unknown
        terminal = ending.get("id")
        times = [row.get("time") for row in [user, *tail]]
        if (ending.get("type") != "idle" or not isinstance(terminal, str) or not _MESSAGE.fullmatch(terminal)
                or any(not isinstance(value, dict) or type(value.get("created")) is not int for value in times)):
            raise _Unknown
        bases = [value["created"] for value in times]
        if (bases != sorted(bases) or any(row["time"]["completed"] > bases[-1] for row in assistants)
                or before["time"]["idle"] != bases[-1]):
            raise _Unknown
        outcome = _terminal_outcome(ending.get("outcome"))
        status, body = self._wire.request("GET", path, control)
        if status != 200:
            raise _Unknown
        after = _data(body)
        if not self.scope.matches(after) or before["time"] != after.get("time"):
            raise _Unknown
        return terminal, outcome


def _settled_clock(value):
    return (isinstance(value, dict) and type(value.get("idle")) is int
            and type(value.get("busy")) is int and type(value.get("updated")) is int
            and 0 < value["busy"] <= value["idle"])


def _terminal_outcome(value):
    if value == "succeeded":
        return "completed"
    if value == "interrupted":
        return "cancelled"
    if value == "failed":
        return "failed"
    raise _Unknown


def isolated_fixture_adapter(*, port: int, password: str, scope: SessionScope, opt_in: str,
                             state_dir: Path, provision=False):
    """Do not use on existing services. The caller owns the proven fixture network boundary."""
    if (opt_in != _OPT_IN or type(port) is not int or not 1 <= port <= 65535
            or not isinstance(password, str) or not re.fullmatch(r"[A-Za-z0-9_-]{32,96}", password)
            or not isinstance(scope, SessionScope)):
        raise ValueError("explicit isolated OpenCode fixture authorization is required")
    try:
        interfaces = Path("/proc/net/dev").read_text().splitlines()[2:]
        routes = Path("/proc/net/route").read_text().splitlines()
        if (sys.platform != "linux" or Path.cwd() != Path("/work")
                or len(interfaces) != 1 or not interfaces[0].strip().startswith("lo:")
                or len(routes) != 1 or Path("/home").exists() or Path("/workspace").exists()):
            raise ValueError("typed connector must remain inside the isolated fixture")
    except OSError as error:
        raise ValueError("could not verify the disposable fixture environment") from error
    if state_dir != Path("/lab") / f"admissions-{scope.profile_id}":
        raise ValueError("select the canonical disposable state directory for this profile nonce")
    return _Adapter(scope, _Loopback(port, password),
                    AdmissionFence(state_dir, scope.profile_id, provision=provision))
