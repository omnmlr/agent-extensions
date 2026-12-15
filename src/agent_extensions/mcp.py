"""Read-only MCP stdio server: a bounded, non-executing discovery surface."""

import json
import math
import time
from typing import BinaryIO

from . import __version__

MAX_LINE = 64 * 1024
MAX_DEPTH = 64
MODERN = "2026-07-28"
LEGACY = ("2025-11-25", "2025-06-18")
_PREFIX = "io.modelcontextprotocol/"
_VERSION = _PREFIX + "protocolVersion"
_CAPS = _PREFIX + "clientCapabilities"
_INFO = _PREFIX + "clientInfo"
_SERVER = {"name": "agent-extensions", "version": __version__}
_TOOL = {
    "name": "ae_capabilities",
    "description": (
        "List Agent Extensions commands and optional executable presence at server start. "
        "Does not run commands or check credentials, permissions or model access."
    ),
    "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    "annotations": {
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
}


def _check_depth(line: str) -> None:
    # JSON decoders have different recursion limits. Bound input before parsing
    # while ignoring braces inside strings, including escaped quotation marks.
    depth = 0
    quoted = escaped = False
    for char in line:
        if escaped:
            escaped = False
        elif quoted and char == "\\":
            escaped = True
        elif char == '"':
            quoted = not quoted
        elif not quoted and char in "[{":
            depth += 1
            if depth > MAX_DEPTH:
                raise ValueError("Excessive nesting")
        elif not quoted and char in "]}":
            depth -= 1


def _unique_object(pairs):
    data = {}
    for key, value in pairs:
        if key in data:
            raise ValueError("Duplicate JSON key")
        data[key] = value
    return data


def _finite(token):
    value = float(token)
    if not math.isfinite(value):
        raise ValueError("Non-finite number")
    return value


def _error(code, message, request_id=None, data=None):
    response = {"jsonrpc": "2.0", "error": {"code": code, "message": message}}
    if request_id is not None:
        response["id"] = request_id
    if data is not None:
        response["error"]["data"] = data
    return response


def _client(value):
    return isinstance(value, dict) and all(isinstance(value.get(k), str) for k in ("name", "version"))


class _Discovery:
    """One instance per pipe. Only the legacy handshake carries session state."""

    def __init__(self, snapshot):
        self.snapshot = snapshot
        self.legacy = "new"
        self.tokens = 20.0
        self.updated = time.monotonic()

    def _permit(self):
        now = time.monotonic()
        self.tokens = min(20.0, self.tokens + (now - self.updated) * 10)
        self.updated = now
        if self.tokens < 1:
            return False
        self.tokens -= 1
        return True

    def dispatch(self, item):
        if not isinstance(item, dict):
            return _error(-32600, "Invalid request")
        rid = item.get("id")
        if "id" in item and type(rid) not in (str, int):
            return _error(-32600, "Invalid request ID")
        method = item.get("method")
        if (item.get("jsonrpc") != "2.0" or not isinstance(method, str)
                or "result" in item or "error" in item):
            return _error(-32600, "Invalid request", rid)
        params = item.get("params", {})
        if "id" not in item:
            if (
                method == "notifications/initialized"
                and self.legacy == "pending"
                and isinstance(params, dict)
                and isinstance(params.get("_meta", {}), dict)
            ):
                self.legacy = "ready"
            return None  # Notifications never receive responses.
        if not isinstance(params, dict) or not isinstance(params.get("_meta", {}), dict):
            return _error(-32602, "Expected object parameters", rid)
        meta = params.get("_meta", {})
        modern = method == "server/discover" or _VERSION in meta or _CAPS in meta
        if modern:
            version = meta.get(_VERSION)
            if (
                not isinstance(version, str)
                or not isinstance(meta.get(_CAPS), dict)
                or (_INFO in meta and not _client(meta[_INFO]))
            ):
                return _error(-32602, "Expected per-request MCP version and capabilities", rid)
            if version != MODERN:
                return _error(-32022, "Unsupported protocol version", rid,
                              {"supported": [MODERN], "requested": version})
        elif method == "initialize":
            requested = params.get("protocolVersion")
            if (
                self.legacy != "new"
                or not isinstance(requested, str)
                or not isinstance(params.get("capabilities"), dict)
                or not _client(params.get("clientInfo"))
            ):
                return _error(-32602, "Invalid or repeated initialization", rid)
            self.legacy = "pending"
            result = {
                "protocolVersion": requested if requested in LEGACY else LEGACY[0],
                "capabilities": {"tools": {}},
                "serverInfo": _SERVER,
            }
            return {"jsonrpc": "2.0", "id": rid, "result": result}
        elif method == "ping":
            return {"jsonrpc": "2.0", "id": rid, "result": {}}
        elif self.legacy != "ready":
            return _error(-32602, "Missing modern metadata or legacy initialization", rid)

        if method == "server/discover":
            result = {"supportedVersions": [MODERN], "capabilities": {"tools": {}}}
        elif method == "tools/list":
            if "cursor" in params:
                return _error(-32602, "No additional pages", rid)
            result = {"tools": [_TOOL]}
        elif method == "tools/call":
            if not self._permit():
                return _error(-32000, "Too many tool calls; retry later", rid)
            if params.get("name") != _TOOL["name"] or not isinstance(params.get("arguments", {}), dict):
                return _error(-32602, "Unknown tool or invalid parameters", rid)
            if params.get("arguments"):
                result = {"content": [{"type": "text", "text": "Pass an empty object."}], "isError": True}
            else:
                result = {
                    "content": [{"type": "text", "text": json.dumps(self.snapshot, allow_nan=False)}],
                    "structuredContent": self.snapshot,
                    "isError": False,
                }
        else:
            return _error(-32601, "Method not found", rid)
        if modern:
            # Discovery and listing are CacheableResult in the stateless protocol.
            if method in ("server/discover", "tools/list"):
                result.update(ttlMs=0, cacheScope="private")
            result["resultType"] = "complete"
            result["_meta"] = {_PREFIX + "serverInfo": _SERVER}
        return {"jsonrpc": "2.0", "id": rid, "result": result}


def serve(source: BinaryIO, sink: BinaryIO, snapshot: dict) -> int:
    """Process one bounded UTF-8 JSON object per line; EOF ends the server."""
    server = _Discovery(snapshot)
    while line := source.readline(MAX_LINE + 1):
        if len(line) > MAX_LINE:
            while line and not line.endswith(b"\n"):
                line = source.readline(MAX_LINE + 1)
            response = _error(-32600, "Request exceeds 64 KiB")
        else:
            try:
                decoded = line.decode("utf-8")
                _check_depth(decoded)
                request = json.loads(
                    decoded,
                    object_pairs_hook=_unique_object,
                    parse_constant=_finite,
                    parse_float=_finite,
                )
            except (ValueError, RecursionError):
                response = _error(-32700, "Invalid JSON")
            else:
                response = server.dispatch(request)
        if response is not None:
            sink.write(json.dumps(response, allow_nan=False).encode("ascii") + b"\n")
            sink.flush()
    return 0
