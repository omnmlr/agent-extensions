"""Exercise both MCP eras, error isolation and real stdio framing without a provider."""

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent_extensions import __main__ as cli, installer
from agent_extensions.mcp import MAX_LINE, serve

VERSION = "io.modelcontextprotocol/protocolVersion"
CAPS = "io.modelcontextprotocol/clientCapabilities"
META = {VERSION: "2026-07-28", CAPS: {}}
SNAPSHOT = {"commands": ["mcp", "capabilities"]}


def request(method, rid=1, **params):
    return {"jsonrpc": "2.0", "id": rid, "method": method, "params": params}


def initialize(version):
    return request("initialize", 0, protocolVersion=version,
                   capabilities={}, clientInfo={"name": "smoke", "version": "1"})


def packet(*messages):
    return b"".join((m if isinstance(m, bytes) else json.dumps(m).encode()) + b"\n" for m in messages)


def exchange(*messages):
    out = io.BytesIO()
    if serve(io.BytesIO(packet(*messages)), out, SNAPSHOT) != 0:
        raise AssertionError("Discovery server exited unsuccessfully")
    return [json.loads(line) for line in out.getvalue().splitlines()]


class DiscoveryTests(unittest.TestCase):
    def test_windows_unknown_metadata_reaches_cli_and_mcp_without_path_probe(self):
        class BinaryStream:
            def __init__(self, raw=b""):
                self.buffer = io.BytesIO(raw)

            def flush(self):
                self.buffer.flush()

        output = io.StringIO()
        with (patch.object(installer, "_windows_policy", return_value=True),
              patch.object(installer.shutil, "which", side_effect=AssertionError("unexpected PATH lookup"))):
            with patch.object(sys, "stdout", output):
                self.assertEqual(cli.main(["capabilities"]), 0)
            expected = json.loads(output.getvalue())
            request_bytes = packet(request("tools/call", 9, _meta=META, name="ae_capabilities"))
            inp, out = BinaryStream(request_bytes), BinaryStream()
            with patch.object(sys, "stdin", inp), patch.object(sys, "stdout", out):
                self.assertEqual(cli.main(["mcp"]), 0)
        self.assertEqual(expected["path_probe"], {"mode": "disabled_on_windows", "status": "unknown"})
        self.assertEqual(expected["agents_on_path"], {"claude-code": None, "codex": None, "opencode": None})
        self.assertEqual(expected["dependencies_on_path"], {"ffmpeg": None, "ffprobe": None, "git": None})
        response = json.loads(out.buffer.getvalue())["result"]
        self.assertEqual(response["structuredContent"], expected)
        self.assertEqual(json.loads(response["content"][0]["text"]), expected)

    def test_legacy_handshake_and_ping(self):
        for version in ("2025-11-25", "2025-06-18", "2099-01-01"):
            init, early, ping, listing, result = exchange(
                initialize(version), request("tools/list", 1), request("ping", 2),
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                request("tools/list", 3), request("tools/call", "four", name="ae_capabilities"),
            )
            expected = version if version != "2099-01-01" else "2025-11-25"
            self.assertEqual(init["result"]["protocolVersion"], expected)
            self.assertEqual(early["error"]["code"], -32602)
            self.assertEqual(ping["result"], {})
            self.assertEqual(listing["result"]["tools"][0]["name"], "ae_capabilities")
            self.assertEqual(result["id"], "four")
            self.assertEqual(result["result"]["structuredContent"], SNAPSHOT)
            self.assertNotIn("resultType", result["result"])

    def test_modern_requests_do_not_need_or_establish_a_session(self):
        listing, discover, incomplete, result, unknown, ping = exchange(
            request("tools/list", 1, _meta=META),
            request("server/discover", 2, _meta=META),
            request("tools/list", 3, _meta={VERSION: META[VERSION]}),
            request("tools/call", 4, _meta=META, name="ae_capabilities", arguments={}),
            request("server/discover", 5, _meta={**META, VERSION: "2099-01-01"}),
            request("ping", 6, _meta=META),
        )
        self.assertEqual(discover["result"]["supportedVersions"], ["2026-07-28"])
        self.assertEqual(discover["result"]["capabilities"], {"tools": {}})
        self.assertEqual(incomplete["error"]["code"], -32602)
        self.assertEqual(unknown["error"]["code"], -32022)
        self.assertEqual(unknown["error"]["data"]["requested"], "2099-01-01")
        self.assertEqual(ping["error"]["code"], -32601)
        for response in (listing, discover):
            self.assertEqual(response["result"]["ttlMs"], 0)
            self.assertEqual(response["result"]["cacheScope"], "private")
        self.assertNotIn("ttlMs", result["result"])
        self.assertNotIn("cacheScope", result["result"])
        for response in (listing, discover, result):
            self.assertEqual(response["result"]["resultType"], "complete")
            self.assertIn("io.modelcontextprotocol/serverInfo", response["result"]["_meta"])
        self.assertEqual(json.loads(result["result"]["content"][0]["text"]), SNAPSHOT)

    def test_unknown_tool_input_and_unexpected_notifications(self):
        unknown, malformed, extra, page = exchange(
            {"jsonrpc": "2.0", "method": "notifications/noop"},
            {"jsonrpc": "2.0", "method": "tools/call", "params": {"name": "shell"}},
            request("tools/call", 1, _meta=META, name="shell"),
            request("tools/call", 2, _meta=META, name="ae_capabilities", arguments=[]),
            request("tools/call", 3, _meta=META, name="ae_capabilities", arguments={"token": "secret"}),
            request("tools/list", 4, _meta=META, cursor="secret"),
        )
        for item in (unknown, malformed, page):
            self.assertEqual(item["error"]["code"], -32602)
        self.assertTrue(extra["result"]["isError"])
        self.assertNotIn("secret", str((extra, page)))

    def test_malformed_bounded_frames_do_not_corrupt_next_request(self):
        responses = exchange(
            b"\xff", b"{", b'{"id":1,"id":2}', b"[NaN]", b"[1e999]",
            b"[" * 4000 + b"]" * 4000,
            b"x" * (MAX_LINE * 3), [], request("tools/list", True, _meta=META),
            request("tools/list", 0, _meta=META),
        )
        self.assertEqual([x["error"]["code"] for x in responses[:-1]],
                         [-32700] * 6 + [-32600] * 3)
        self.assertEqual(responses[-1]["id"], 0)
        self.assertIn("tools", responses[-1]["result"])

    def test_deep_metadata_rejected_but_brackets_in_a_string_allowed(self):
        invalid, valid = exchange(
            request("tools/list", 1, _meta=META, extra=json.loads("[" * 80 + "]" * 80)),
            request("tools/list", 2, _meta={**META, "note": '"\\{[' * 80}),
        )
        self.assertEqual(invalid["error"]["code"], -32700)
        self.assertIn("tools", valid["result"])

    def test_only_recoverable_ids_are_echoed_for_errors(self):
        bad_method, wrong_version, unreadable, no_id, invalid_id = exchange(
            request(42, 0), request("ping", "known") | {"jsonrpc": "1.0"},
            b"{", [], request("ping", None),
        )
        self.assertEqual(bad_method["id"], 0)
        self.assertEqual(wrong_version["id"], "known")
        for response in (unreadable, no_id, invalid_id):
            self.assertNotIn("id", response)
            self.assertIn("error", response)

    def test_call_rate_bound_and_recovery(self):
        clock = [0] * 22 + [1]
        with patch("agent_extensions.mcp.time.monotonic", side_effect=clock):
            calls = exchange(*(request("tools/call", i, _meta=META, name="ae_capabilities")
                               for i in range(22)))
        self.assertEqual(calls[-2]["error"]["code"], -32000)
        self.assertFalse(calls[-1]["result"]["isError"])

    def test_stdio_entrypoint_has_no_output_besides_protocol(self):
        source = Path(__file__).resolve().parents[1] / "src"
        with tempfile.TemporaryDirectory() as folder:
            private = Path(folder) / "not-for-output"
            env = {**os.environ, "PYTHONPATH": str(source), "AGENT_EXTENSIONS_STATE_DIR": str(private)}
            result = subprocess.run(
                [sys.executable, "-B", "-m", "agent_extensions", "mcp"],
                input=packet(request("tools/call", _meta=META, name="ae_capabilities")),
                capture_output=True, env=env, cwd=folder, check=True, timeout=15,
            )
            self.assertFalse(private.exists())
            self.assertEqual(result.stderr, b"")
            self.assertEqual(len(result.stdout.splitlines()), 1)
            self.assertNotIn(b"not-for-output", result.stdout)
            self.assertEqual(json.loads(result.stdout)["result"]["structuredContent"]["name"],
                             "agent-extensions")
