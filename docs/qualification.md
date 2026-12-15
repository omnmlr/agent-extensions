# Development qualification

Agent Extensions is a development build. This page records what was measured,
not a release, security certification or promise of hosted model access.

## Toolchain coverage

The [CI matrix](../.github/workflows/ci.yml) installs a wheel in a fresh
environment with no source checkout alongside the tests. It checks Python
3.11–3.15 on Ubuntu, and 3.11 and 3.15 on macOS 15 and Windows 2025.
Not every fixture runs in every cell. Read the `tests_selected`, `passed`,
`skipped`, and `real_media_passed` fields for the revision being evaluated.
The Ubuntu 3.12 job requires real FFmpeg fixtures, separate checks of the
fixture recognizer subprocess and two matching normalized wheel builds. Passing
another OS cell is not evidence that these fixtures ran there, that a native
client logged in, or that a model was invoked.

For the [development tree after PR #14](https://github.com/omnmlr/agent-extensions/commit/8176d3937543a38804fed95d5fd38806f087d5b6),
all nine [main CI jobs](https://github.com/omnmlr/agent-extensions/actions/runs/49656020334)
passed. The [required-media job](https://github.com/omnmlr/agent-extensions/actions/runs/49656020334/job/152941547787)
passed 295 installed-wheel tests with no skips, including 16 real-media
fixtures. Two fresh offline builds produced the same archive digest, matching
the local Linux check on that exact tree. This is not a cross-platform byte
comparison. Use the run for your exact revision rather than assuming these
numbers carry forward.

## Native hosts

| Host | Observed on a disposable Linux profile | Not established |
| --- | --- | --- |
| Claude Code | Seven validated project skills; shared MCP approval remained pending. A separate explicit local-scope discovery connection was added and removed. | Approved shared-project invocation, native macOS/Windows or inference. |
| Codex | Seven skills and default MCP discovery. The optional pinned verification tool appeared only with both startup flags. | Calling the optional tool through a configured model thread, native macOS/Windows or inference. |
| OpenCode v2 | Seven explicit-only skills and the default MCP connection. | Optional pinned-tool discovery, native macOS/Windows or inference. |

See the [exact host versions and scope](adapters.md#qualification) and the
[pinned Codex tool evidence](mcp-verification.md#verify-locally). OpenCode v1
requires a different safety posture; discovery of legacy configuration is not
proof of explicit-only skill handling. Do not reuse a personal profile to
make an offline test pass.

## Capabilities and limits

| Extension | Working slice | What remains separate |
| --- | --- | --- |
| Perception | Local exact pixel comparison, bounded file sampling, audio signal reports and optional pinned Whisper.cpp. | Browser capture, semantic audiovisual understanding and generalized speech accuracy. |
| Persistence | Fenced local checks, finite foreground work, observed exit and manual recovery. | Automatic restart, validated OS logout/reboot recovery and autonomous provider execution. |
| Memory | Local notes, selective handoffs, explicit deletion and reviewed attachments. | Native session transfer, remote sharing policy or proof of author's identity. |
| Collaboration | Explicit roles, leases, submissions and separate review decisions. | Automatic third-party agent dispatch or authentication of independent workers. |
| Verification | Pinned byte/JSON checks over selected local artifacts. | Proof that a model ran a command or that supplied criteria cover the whole task. |
| Observability | Exported usage, matched task outcomes and descriptive timing. | Provider billing, enforced subscription budgets, generalized model drift or its causes. |
| Interoperability | Selective project setup, safe updates/removal, compatibility previews and stdio. | Arbitrary plugin installation or complete equivalence between host permission models. |

For a release decision, retest the exact proposed tree, include relevant
native checks, and name the still-open limitations. An exit code and a green
badge are not substitutes for a reproducible scenario with the expected
result.

Use the [development acceptance checks](development-acceptance.md) to repeat
these boundaries on a proposed release tree.
