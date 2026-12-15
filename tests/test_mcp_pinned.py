"""Real local synthetic files and stdio only. No provider or host session."""

import json
import os
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from agent_extensions._mcp_verification import MAX_ARTIFACT, MAX_MANIFEST, freeze

_META = {"io.modelcontextprotocol/protocolVersion": "2026-07-28",
         "io.modelcontextprotocol/clientCapabilities": {}}
_DATA = b"non-sensitive synthetic artifact bytes"
_NAME = "ae_verify_pinned"
_MARKER = "not-for-tool-output"


def request(method, rid=1, **params):
    return {"jsonrpc": "2.0", "id": rid, "method": method, "params": params}


def packet(*messages):
    return b"".join(json.dumps(m).encode("utf-8") + b"\n" for m in messages)


def check(name=_MARKER + ".txt", key=_MARKER, data=_DATA):
    return {"id": key, "file": name, "sha256": sha256(data).hexdigest()}


class PinnedMCPTests(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.parent = Path(td.name).resolve()
        self.folder = self.parent / _MARKER
        self.folder.mkdir()
        self.name = _MARKER + ".txt"
        self.artifact = self.folder / self.name
        self.artifact.write_bytes(_DATA)
        self.manifest = self.folder / "manifest.json"
        self.pin = self.write_spec(check())
        self.env = {k: os.environ[k] for k in ("PATH", "SystemRoot", "WINDIR") if k in os.environ}
        self.env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1] / "src")
        self.cmd = [sys.executable, "-B", "-m", "agent_extensions", "mcp"]

    def write_spec(self, *checks):
        raw = json.dumps({"schema": "ae.verify.v1", "checks": list(checks)}).encode()
        self.manifest.write_bytes(raw)
        self.pin = sha256(raw).hexdigest()
        return self.pin

    def flags(self, root=None, pin=None):
        return ["--verify-root", str(self.folder if root is None else root),
                "--verify-manifest-sha256", self.pin if pin is None else pin]

    def modern(self, rid=1, **params):
        return request("tools/call", rid, _meta=_META, **({"name": _NAME} | params))

    def run_stdio(self, *messages, flags=None):
        return subprocess.run([*self.cmd, *(self.flags() if flags is None else flags)],
                              input=packet(*messages), capture_output=True, env=self.env,
                              cwd=self.parent, timeout=15, check=False)

    def checked(self, process):
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertEqual(process.stderr, b"")
        self.assertNotIn(_MARKER.encode(), process.stdout)
        self.assertNotIn(_DATA, process.stdout)
        self.assertNotIn(self.pin.encode(), process.stdout)
        return [json.loads(line) for line in process.stdout.splitlines()]

    def startup_rejected(self, process):
        self.assertEqual(process.returncode, 2)
        self.assertEqual(process.stdout, b"")
        self.assertNotIn(_MARKER.encode(), process.stderr)
        self.assertNotIn(_DATA, process.stderr)
        self.assertNotIn(self.pin.encode(), process.stderr)
        self.assertNotIn(b"Traceback", process.stderr)
        self.assertEqual(json.loads(process.stderr)["exit_code"], 2)

    def test_default_advertises_discovery_only_even_with_local_manifest(self):
        # Unconfigured startup must not use project files or implicit environment
        # selection. The synthetic folder is present, but never exposed.
        self.env["AE_VERIFY_ROOT"] = str(self.folder)
        self.env["AE_VERIFY_MANIFEST_SHA256"] = self.pin
        listed, unknown, cap = self.checked(self.run_stdio(
            request("tools/list", _meta=_META),
            self.modern(2),
            self.modern(3, name="ae_capabilities"),
            flags=[],
        ))
        self.assertEqual([t["name"] for t in listed["result"]["tools"]], ["ae_capabilities"])
        self.assertEqual(unknown["error"]["code"], -32602)
        self.assertEqual(cap["result"]["structuredContent"]["name"], "agent-extensions")

    def test_opt_in_modern_and_legacy_results_have_only_counts(self):
        listed, result, initial, legacy = self.checked(self.run_stdio(
            request("tools/list", _meta=_META),
            self.modern(2, arguments={}),
            request("initialize", 3, protocolVersion="2025-11-25",
                    capabilities={}, clientInfo={"name": "fixture", "version": "1"}),
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            request("tools/call", 4, name=_NAME, arguments={}),
        ))
        self.assertEqual(initial["result"]["protocolVersion"], "2025-11-25")
        discover, tool = listed["result"]["tools"]
        self.assertEqual(discover["name"], "ae_capabilities")
        self.assertEqual(tool["name"], _NAME)
        self.assertEqual(tool["inputSchema"]["properties"], {})
        self.assertFalse(tool["inputSchema"]["additionalProperties"])
        expected = {"schema": "agent-extensions.mcp-verification/v1",
                    "observation": "startup_snapshot", "verdict": "pass",
                    "counts": {"pass": 1, "fail": 0, "unknown": 0}}
        for line in (result, legacy):
            self.assertFalse(line["result"]["isError"])
            self.assertEqual(line["result"]["structuredContent"], expected)
            self.assertEqual(json.loads(line["result"]["content"][0]["text"]), expected)
        self.assertEqual(result["result"]["resultType"], "complete")
        self.assertNotIn("resultType", legacy["result"])

    def test_client_options_do_not_select_files_or_configure_checks(self):
        extra = {"folder": _MARKER, "file": self.name}
        bad_args, bad_params, bad_top, bad_meta, duplicate, valid = self.checked(self.run_stdio(
            self.modern(1, arguments=extra),
            self.modern(2, **extra),
            self.modern(3) | extra,
            request("tools/call", 4, _meta={**_META, "note": _MARKER}, name=_NAME),
            self.modern(5, arguments=[]),
            self.modern(6),
        ))
        self.assertTrue(bad_args["result"]["isError"])
        for bad in (bad_params, bad_top, bad_meta, duplicate):
            self.assertEqual(bad["error"]["code"], -32602)
        self.assertEqual(valid["result"]["structuredContent"]["counts"]["pass"], 1)

    def test_unsafe_startup_refuses_service_without_fallback_or_details(self):
        message = self.modern(1, name="ae_capabilities")
        cases = (
            ["--verify-root", str(self.folder)],
            ["--verify-manifest-sha256", self.pin],
            self.flags(pin="0" * 64),
            self.flags(pin=_MARKER),
            self.flags(root=self.folder.name),
            self.flags(root=Path(self.folder.anchor)),
            self.flags(root=self.folder / "missing"),
        )
        for flags in cases:
            with self.subTest(flags=flags):
                self.startup_rejected(self.run_stdio(message, flags=flags))
        for rows in (
            [],
            [check(), check(key="different")],
            [check(), check(name=self.name.upper(), key="different")],
            [check(), check(name="OTHER.txt", key=_MARKER.upper())],
            [check(name="manifest.json")],
            [check(name="nested/file.txt")],
            [check() | {"at": ["ready"], "equals": True}],
            [check() | {"command": "not a supported check"}],
            [check(name=f"fixture-{i}.txt", key=f"id-{i}") for i in range(9)],
        ):
            with self.subTest(rows=len(rows)):
                self.write_spec(*rows)
                self.startup_rejected(self.run_stdio(message))
        raw = b" " * (MAX_MANIFEST + 1)
        self.manifest.write_bytes(raw)
        self.pin = sha256(raw).hexdigest()
        self.startup_rejected(self.run_stdio(message))

    def test_missing_oversized_and_mismatched_artifacts_keep_all_counts(self):
        self.write_spec(check(), check(name="missing.txt", key="missing"),
                        check(name="large.txt", key="large"))
        (self.folder / "large.txt").write_bytes(b"x" * (MAX_ARTIFACT + 1))
        report, = self.checked(self.run_stdio(self.modern()))
        result = report["result"]["structuredContent"]
        self.assertEqual(result["counts"], {"pass": 1, "fail": 0, "unknown": 2})
        self.assertEqual(result["verdict"], "unknown")
        self.artifact.write_bytes(b"a second ordinary synthetic content value")
        report, = self.checked(self.run_stdio(self.modern()))
        self.assertEqual(report["result"]["structuredContent"]["counts"],
                         {"pass": 0, "fail": 1, "unknown": 2})
        self.assertEqual(report["result"]["structuredContent"]["verdict"], "fail")

    def test_linked_regular_artifact_is_unknown_and_manifest_link_fails_startup(self):
        additional = self.folder / "second-link.txt"
        try:
            additional.hardlink_to(self.artifact)
        except OSError:
            self.skipTest("hardlinks unavailable on this filesystem or account")
        self.assertEqual(freeze(str(self.folder), self.pin)["verdict"], "unknown")
        (self.folder / "second-manifest.json").hardlink_to(self.manifest)
        self.startup_rejected(self.run_stdio(self.modern()))

    def test_linked_root_or_ancestor_is_refused(self):
        redirect = self.parent / "linked-parent"
        try:
            redirect.symlink_to(self.parent, target_is_directory=True)
        except OSError:
            self.skipTest("directory symlinks unavailable on this filesystem or account")
        self.startup_rejected(self.run_stdio(self.modern(), flags=self.flags(root=redirect)))
        self.startup_rejected(self.run_stdio(
            self.modern(), flags=self.flags(root=redirect / self.folder.name),
        ))

    def test_repeated_calls_do_not_reread_and_restart_rechecks(self):
        with subprocess.Popen([*self.cmd, *self.flags()], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              env=self.env, cwd=self.parent) as process, \
                ThreadPoolExecutor(max_workers=1) as threads:
            def exchange(rid):
                process.stdin.write(packet(self.modern(rid)))
                process.stdin.flush()
                line = threads.submit(process.stdout.readline).result(timeout=10)
                return json.loads(line)["result"]["structuredContent"]

            try:
                first = exchange(1)
                self.assertEqual(first["verdict"], "pass")
                self.artifact.unlink()
                self.manifest.unlink()
                self.assertEqual(exchange(2), first)
                process.stdin.close()
                status = process.wait(10)
                stderr = process.stderr.read()
                self.assertEqual(status, 0, stderr)
                self.assertEqual(stderr, b"")
            finally:
                if process.poll() is None:
                    process.kill()
        # Missing manifest is not the same as an enabled tool reporting unknown.
        self.startup_rejected(self.run_stdio(self.modern()))
        self.write_spec(check())
        new, = self.checked(self.run_stdio(self.modern()))
        self.assertEqual(new["result"]["structuredContent"]["verdict"], "unknown")
        self.assertEqual(new["result"]["structuredContent"]["counts"]["unknown"], 1)


if __name__ == "__main__":
    unittest.main()
