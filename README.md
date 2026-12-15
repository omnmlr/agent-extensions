# <img src="assets/mark.svg" width="36" height="36" alt=""> Agent Extensions

Keep work moving when you switch between **Claude Code, Codex and OpenCode**.
Save a decision, hand off just the context you choose, and check the resulting
files against criteria you set in advance.

A local Python CLI does the work. Project skills help agents use it. No hosted
service, account, API key or background telemetry is required.

**Development build.** Install from a trusted checkout. There is no official
package release yet.

## Try a failed check and recovery

Use Python 3.11 or newer with SQLite. If your Python 3 command is `python3` or
`py -3`, use it to create the environment. From a trusted directory:

```sh
git clone https://github.com/omnmlr/agent-extensions.git
cd agent-extensions
python -m venv .venv
```

Activate the environment with `. .venv/bin/activate` on macOS/Linux or
`.\.venv\Scripts\Activate.ps1` in Windows PowerShell. Then:

On Windows the capability report does not search PATH: `null` means
presence is unknown, not absent. On macOS and Linux use trusted local PATH
entries, or skip the report and run the offline example directly.

```sh
python -m pip install .
agent-extensions capabilities
python -I examples/resume.py
```

[The example](examples/resume.py) queues two checks in a temporary directory.
The manifest is valid, but the report has the wrong checksum. It saves the
failure, pauses, repairs the report and retries **only the failed check**.
Every command runs in a fresh process.

```json
{"first_pass": ["accepted", "blocked"], "checkpoint_restored": true, "attempts": [1, 2], "state": "completed"}
```

With FFmpeg and ffprobe installed, try the [two-role screenshot review](examples/review_screenshot.md).
It shows how to hand off only the selected context, verify a report against a
separate pin, and refuse sign-off after the receipt changes. No model runs.

The CLI has no third-party runtime dependencies. Pip may fetch the build
backend. With setuptools 77+ already installed, use
`python -m pip install --no-index --no-build-isolation --no-deps .` to build offline.

## Optional: add shortcuts inside your agent

[Let your coding agent help with setup](docs/agent-assisted-install.md).

The CLI already works without installing anything into an agent. Install
project skills only if you want native shortcuts and know which clients will
read the checkout. From a trusted local project, preview first:

```sh
agent-extensions doctor
agent-extensions enable memory --agent codex --show-content --plan-digest
```

[Choose the reader case for this project](docs/adapters.md#check-the-opencode-version-before-installing-skills)
before applying, even for a Claude Code or Codex skill. On Windows, use
`--no-opencode-readers` for a verified Codex- or Claude-only project, or
`--opencode-major 2` for verified v2 readers. A PATH result or a clean preview
cannot tell you whether another client will read it. With v1 or unknown
OpenCode readers, use the CLI or manual read-only MCP instead.

Review the paths and templates. Choose `claude-code`, `codex` or `opencode`
and [bind apply to the reviewed preview](docs/adapters.md#require-the-same-preview-before-writing).
Preview all skills for one host with
`agent-extensions init --agent opencode`, or removal with
`agent-extensions uninstall --agent codex --extension memory`.

Skills are instructions, not permissions. Installing them neither signs in
to an agent nor enables MCP. `agent-extensions connect --agent claude-code`
prints a configuration **preview**. The [local MCP server](docs/mcp.md)
exposes read-only discovery, not a shell. It reports the same PATH status
as the CLI.

## What you can do

| Extension | Try it | Limit |
| --- | --- | --- |
| [Persistence](docs/runtime.md) | `runtime persist`, `checkpoint`, `pause`, `resume`, `run`, `worker` | Finite local worker for selected checks, not an always-on background service or model runner. |
| [Memory](docs/memory.md) | `remember`, `recall`, `forget`, `handoff`, `handoff-brief` | Selected notes, JSON snapshots and [reviewed file attachments](docs/handoff-brief.md), not a live session transfer. |
| [Collaboration](docs/runtime.md) | `runtime delegate`, `claim`, `submit`, `review` | Workers must participate. A label is not proof of identity. |
| [Verification](docs/evidence.md) | `verify` a file digest, typed JSON value or array length against a manifest | Agreement with supplied criteria does not establish their correctness. |
| [Observability](docs/evidence.md) | `usage`, `benchmark`, `detect` on supplied records; `detect-plan` for offline scenarios | A measured difference does not reveal why a model changed. |
| [Interoperability](docs/adapters.md) | `capabilities`, `doctor`, `enable`, `repair`, `connect`, `inspect-skill` | Local inspection is not native host qualification. |
| [Perception](docs/perception.md) | `perception inspect`, `watch`, `listen`, `compare` on local media | Requires FFmpeg and ffprobe. Timestamped samples and levels are not transcription or continuous video understanding. |

Use `agent-extensions capabilities --extensions` for a [static JSON catalog](docs/agent-assisted-install.md#discover-extension-options-before-choosing-skills).
Use `agent-extensions --help` for the full command list.
Prefix queue actions with `agent-extensions runtime`. The slower, normal and
faster profiles control dispatch timing and concurrency, not model reasoning
or subscription limits.

The [foreground worker](docs/runtime.md) can resume selected local checks without
repeating accepted dispatches. The separate [Linux background checker](docs/background-checks.md)
can continue a specifically approved finite file-check plan after terminal
closure in the qualified setup. Neither starts automatically or invokes agents.
Optional [local speech transcription](docs/perception-asr.md) requires your own
explicitly pinned recognizer and weights. A [local compatibility check](docs/transcription-reproduction.md)
matched a native tool on one speech clip; the recognizer can invent text on
speech-free audio.

### Check an artifact against its manifest

Run these against the included synthetic fixtures from the checkout:

```sh
agent-extensions verify examples/evidence/manifest.json --root examples/evidence/output
agent-extensions usage examples/evidence/codex.jsonl --format codex
```

Try changing a **copy** of the verified output. The first command should fail
when pointed at that copy. For real work, keep the acceptance manifest outside
the producing agent's writable output and pin its digest from a trusted source.

### State and privacy

A foreground interruption (Ctrl+C) during command dispatch exits with 130.
If an output pipe closes, the CLI can exit with 1 before reporting a result.
Neither exit code alone establishes rollback or pause. Check [which operations
Ctrl+C affects](docs/runtime.md#what-ctrlc-interrupts), then inspect files and task
status before retrying.

State location, in order: `--state-dir PATH` before the command,
`AGENT_EXTENSIONS_STATE_DIR`, then `~/.agent-extensions`. Use a private local
directory outside version control. Explicit network-share and device paths are
rejected. On Windows, use a trusted local directory without junctions; the
path checks do not detect all types of mounted or mapped storage. Notes and
task history are plaintext.
Never put credentials in them. Review exports before sharing. Removing skills
does not remove the package, handoff files or local state.

## Development

Run `python -I -m unittest discover -s tests -v` after installation. See
[CI](.github/workflows/ci.yml) for target platforms. Configured jobs are not
evidence of passing runs. See [benchmarks](benchmarks/) for reproducible
experiments and [source comparisons](docs/research/comparison.md) for design
trade-offs.

The [qualification matrix](docs/qualification.md) separates native-client,
operating-system, real-media and model evidence.

[MIT license](LICENSE)

[Architecture](docs/architecture.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md)
