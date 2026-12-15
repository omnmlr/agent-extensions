# Read-only MCP discovery

Use MCP to answer one question: **what does this local installation expose?**
By default the server advertises exactly one tool, `ae_capabilities`, with
an empty argument object. It does not dispatch CLI commands, read memory or
logs, accept paths from the host, spawn workers, start a network listener or
contact providers. A separate, [operator-enabled hash snapshot](mcp-verification.md)
requires a reviewed local manifest and two explicit startup flags.

## Connect a trusted installation

Use a private virtual environment and install from a reviewed checkout. From
that environment, print the appropriate snippet:

```sh
agent-extensions connect --agent claude-code
agent-extensions connect --agent codex
agent-extensions connect --agent opencode
```

The command prints JSON with the target project path, configuration
`snippet`, and `applied: false`. It never writes a client config. Review
the snippet, including its absolute interpreter path, and merge **only** the
server entry into the trusted project. For OpenCode v1, add `--opencode-v1`.
For v2, check discovery after the client finishes startup: a cold standalone
listing can precede asynchronous loading.

Starting a local MCP server runs software on your computer. Review the project
and respect each host's approval prompt. A successful config parse is not
approval. A server connection is not evidence of a model using a tool.

The generated process is the selected interpreter with
`-I -m agent_extensions mcp`. Python's isolated mode excludes the current
directory, user site and `PYTHONPATH` from module lookup. It is not an OS
sandbox. If the environment moves, preview a new entry rather than pointing
at an unknown executable.

## What leaves the process

A successful discovery `tools/call` returns the same JSON in a text content block and
`structuredContent`: toolkit name and version, registered command names
grouped by module, and, when the installer is present, local PATH status.
On Windows it is `path_probe.status: unknown` and all PATH entries are
`null`, because the toolkit did not look up any executables. On macOS/Linux
the existing booleans report what was found. This startup snapshot is not a
login or permission check. Restart the server to refresh it.

No paths, environment values or credentials are returned by discovery.
Your MCP host may include the tool response in its own logs or provider
requests. Do not configure an untrusted host. Closing stdin stops the server.

## Protocol boundary

The implementation supports only the following **stdio tools subset**:

| Revision | Startup and calls |
| --- | --- |
| [2026-07-28](https://modelcontextprotocol.io/specification/2026-07-28/basic/versioning) | Stateless. Include `io.modelcontextprotocol/protocolVersion` and `io.modelcontextprotocol/clientCapabilities` in `params._meta` on each request. `server/discover` is available before any other call. Discovery and listing return private, immediately stale cache hints. |
| [2025-11-25](https://modelcontextprotocol.io/specification/2025-11-25/basic/lifecycle) and [2025-06-18](https://modelcontextprotocol.io/specification/2025-06-18/basic/lifecycle) | `initialize`, `notifications/initialized`, then `tools/list` and `tools/call`. Legacy ping is supported. An unsupported handshake version gets a supported legacy counteroffer. |

A modern call needs no session. For example, this complete JSON line is valid
on stdin of `agent-extensions mcp`:

```json
{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"_meta":{"io.modelcontextprotocol/protocolVersion":"2026-07-28","io.modelcontextprotocol/clientCapabilities":{}},"name":"ae_capabilities","arguments":{}}}
```

- UTF-8 JSON, one request per line. Limit 64 KiB including the newline and
  64 nesting levels. No batch requests. Oversize frames are drained before
  parsing the next one. Calls have a 20-request burst and recover at 10/second.
- Unknown tools and malformed parameters are protocol errors. Nonempty tool
  arguments yield `isError: true`. Unsupported modern versions return `-32022`.
  Notifications have no response.
- Valid string or integer request IDs are echoed, including zero. Unreadable
  IDs are omitted, never synthesized or set to null. The 2025-06-18 error
  schema has no representation for an unknown ID; clients on that revision
  cannot rely on a schema-valid error for an unidentifiable malformed frame.
- No HTTP, sessions for the modern protocol, dynamic tool changes, resources,
  sampling, subscriptions or arbitrary commands. Discovery does not grant
  permission to use any listed command.

## Reproduce the checks

```sh
python -I -m unittest discover -s tests -p test_mcp.py -v
```

For a separate, optional client check, use an environment with the MCP Python
SDK (tested with 1.29.0), then run `python -I tests/sdk_smoke.py` from the
checkout. To exercise a clean wheel, add `--python` followed by the absolute
path to the interpreter where Agent Extensions is installed. This check
initializes the 2025-11-25 client, lists tools and calls discovery without a
model. It does not establish compatibility with every host or revision.

Protocol references: [stdio transport](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/stdio),
[tools](https://modelcontextprotocol.io/specification/2026-07-28/server/tools)
and the [versioned schemas used during development](https://github.com/modelcontextprotocol/modelcontextprotocol/tree/583690ba12fa3fd1c30a316495151226ac37f090/schema).
