# Optional pinned hash checks over stdio

Agent Extensions normally exposes **discovery only**. The optional
`ae_verify_pinned` tool is for a human-approved local artifact set with known
expected SHA-256 values. It is not a command runner and does not read files
on a tool call.

## Configure it intentionally

1. In a small, dedicated local directory you trust and control, put
   `manifest.json` and at most eight regular files. Use no private inputs,
   locally redirected paths or files that another process can change during
   startup. Do not place artifacts needing different access permissions in
   this one directory. Use an ordinary absolute path to the directory; links
   and Windows reparse points in the selected path are refused, including
   ancestors. Use a directory you can inspect, not your workspace or home root
   and not a mapped drive.
2. Review the exact manifest bytes and the expected hashes independently of
   the agent that produced the files. Use this hash-only `ae.verify.v1`
   subset; values below are illustrative, not a ready-made attestation:

   ```json
   {
     "schema": "ae.verify.v1",
     "checks": [
       {
         "id": "expected-output",
         "file": "result.txt",
         "sha256": "0000000000000000000000000000000000000000000000000000000000000000"
       }
     ]
   }
   ```

   Only `id`, `file` and `sha256` are accepted. IDs and flat local basenames
   begin with an ASCII letter or digit and use ASCII letters, digits, dots,
   underscores or hyphens. No paths in the checks, case-insensitive duplicates,
   reserved Windows names, self-reference to the manifest, commands or JSON
   property assertions. The manifest must be at most 16 KiB. Each artifact
   may be at most 256 KiB.
3. After approval, obtain the SHA-256 of the **reviewed** manifest from a
   trusted source. Start the server manually, specifying both options:

   ```sh
   agent-extensions mcp \
     --verify-root "$TRUSTED_ABSOLUTE_DIRECTORY" \
     --verify-manifest-sha256 "$REVIEWED_MANIFEST_SHA256"
   ```

   If you configure a host, preserve its isolated-interpreter launch as in
   [the discovery instructions](mcp.md). Review both arguments personally and
   keep them in the private server configuration, not a project skill or a
   shared repo. `connect` still previews discovery only. The server does not
   read the new settings from environment variables. The manifest digest is a
   non-secret integrity pin, **not authorization** or proof of who approved it.

With an invalid or missing startup option, root or manifest, the server exits
2 rather than silently switching to discovery. A caller cannot enable or
reconfigure this tool. Remove both flags to use discovery only.

## Call and interpret

Call `ae_verify_pinned` with `{}` using the
[same stateless or legacy lifecycle](mcp.md#protocol-boundary). For example,
after deliberate activation, a modern stdin line is:

```json
{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"_meta":{"io.modelcontextprotocol/protocolVersion":"2026-07-28","io.modelcontextprotocol/clientCapabilities":{}},"name":"ae_verify_pinned","arguments":{}}}
```

The response includes the same aggregate in text and structured form:

```json
{
  "schema": "agent-extensions.mcp-verification/v1",
  "observation": "startup_snapshot",
  "verdict": "unknown",
  "counts": {"pass": 1, "fail": 0, "unknown": 1}
}
```

* `pass` means every configured artifact was readable and its snapshot matched
  the reviewed expected digest.
* `fail` means at least one file disagreed with its expected digest. It takes
  precedence over `unknown`, while counts retain both types.
* `unknown` means an artifact could not be safely read, was not regular,
  was linked or exceeded the size limit, and no mismatch was confirmed.
  Missing files never count as passes.

A tool response delivered successfully (MCP `isError: false`) can report
`fail` or `unknown`. No names, paths, checked digests, expected values, file
contents or raw file errors are exposed in the tool result. However, the
result itself can reveal a fact about this small set; your host might log or
forward the counts. Never enable for a host or evidence set you do not trust.
The normal JSON-RPC request ID is echoed.

The report describes **startup only**. The MCP dispatcher receives only the
summary, not paths or digests. Calls do not reread the directory or update the
results. Local process listings or host configuration may still show the
startup arguments. Close and intentionally restart the server to take a new
snapshot. This is not an atomic filesystem snapshot or OS isolation. It does
not prove freshness, authorship, worker execution, system state or a model’s
behavior. If worktrees, drives or permissions are untrusted, use OS isolation
instead. For richer, locally
initiated checks, use [the CLI verifier](evidence.md).

## Verify locally

With the package installed in a disposable environment:

```sh
python -I -m unittest discover -s tests -p 'test_mcp*.py' -v
```

The tests use generated files and subprocess-driven stdio only. They do not
qualify client-specific tool policies, user permissions or provider behavior.
Separately, Codex CLI 0.172.0-alpha.2 on Linux listed the tool through its
documented local app-server discovery with both explicit flags, and did not
list it with default settings. The [recorded results](../benchmarks/results/mcp-codex-linux-2026-12-15.json)
identify the environment-provisioned binary. The check used a disposable profile without
authentication or external network access. No native tool invocation or
model run was performed. This optional tool has not been checked in Claude
Code or OpenCode; their [discovery-only checks](adapters.md#qualification)
are separate.
