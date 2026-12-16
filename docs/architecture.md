# Architecture and trust boundaries

Agent Extensions is a Python package with two entry points into the same
command registry: a terminal CLI and a narrow read-only MCP surface. A host skill
describes how to invoke the CLI. It is not executable authority.

```text
Developer or authorized host
    ├─ agent-extensions COMMAND ──► registered handler ──► JSON + exit status
    │                                    ├─ selected files or media
    │                                    ├─ private local state
    │                                    ├─ project skills, only on explicit apply
    │                                    └─ native client, only on explicit approval
    └─ agent-extensions mcp ─────► ae_capabilities (default)
                                 └► ae_verify_pinned (operator opt-in snapshot)
```

## Where the data goes

| Component | Reads and writes | Trust boundary |
| --- | --- | --- |
| [Interoperability](adapters.md) | Inspects available executables and known project skill paths. Prints configuration previews. Writes managed project skills on explicit apply. | Review the destination and template. Keep the checkout stable. The host controls discovery and permissions. |
| [Persistence and collaboration](runtime.md) | A project-specific SQLite database stores objectives, job state, attempts, checkpoints and review decisions. Local checks read selected files. | A lease controls a job attempt, not a person's identity. Workers join explicitly. An ordinary status read does not recheck files; use `status TASK --verify-files`. |
| [Memory](memory.md) | A separate SQLite database stores selected notes by project label. Reviewed JSON files carry handoffs. | Import requires the reviewed digest. Imported records are excluded from ordinary recall. Confirmation does not authenticate the source or authorize actions. |
| [Verification and observability](evidence.md) | Reads a manifest or plan and selected artifacts, or one exported usage log. Reports artifact and log findings without storing them by default. Explicit native benchmarks save reports in a selected private history directory. | Set criteria separately from outputs. A valid report does not prove the producer's identity, the truth of its inputs or a provider's intent. |
| [Perception](perception.md) | Runs local FFmpeg tools on explicit media and can write timestamped review artifacts to a new directory. | Samples can miss events. Decode only with trusted binaries; the process limits are not a sandbox. |
| [MCP](mcp.md) | Returns startup command and executable presence; optional [pinned hash counts](mcp-verification.md). | No tool-call paths, task access or command execution. Operator selects the sole optional artifact folder before startup. The host may forward results. |

State defaults to `~/.agent-extensions`. Select a private root with
`AGENT_EXTENSIONS_STATE_DIR` or an overriding global `--state-dir` option.
Use separate OS accounts for independent users. Keep recovered notes,
exports and queue state out of version control. There is no shared cloud
database, implicit model session or automatically started background worker.
The [Linux background checker](background-checks.md) accepts a separately
reviewed, finite file-check plan. It does not launch a provider. A separate
[explicit Linux foreground command](runtime.md#continue-an-objective-with-codex)
can start or resume native Codex with bounded turns and pinned artifact checks;
it is not enabled by installation or ordinary queue dispatch.

### What lets a native task finish

```mermaid
flowchart LR
    A["Reviewed objective and profile"] --> B["Admit one bounded native turn"]
    B --> C{"Recorded turn completed?"}
    C -->|"Yes"| D{"Independent artifact gate"}
    C -->|"No or unknown"| F["Inspect and recover"]
    D -->|"Unmet, exact session and approved budget remain"| B
    D -->|"Passes"| E["Verified artifact"]
    D -->|"Otherwise"| F
```

The runtime records admission, observed process launch, and gate verdict
separately. It feeds a failed check into the next eligible exact-session
turn. A completion message is not verification. When an admission may have
started but no session ID was saved, the runner refuses a new session rather
than silently issuing another turn. An already matching artifact can pass a
gate without establishing that a native turn ran.

[Native background plans](runtime.md#start-one-reviewed-native-run-in-the-background-experimental)
are finite, independently confirmed before launch and remain distinct from
the file-check background supervisor. [Scoped worker dispatch](collaboration-worker.md)
can submit an artifact from a named linked worktree, but approval remains
with a separate reviewer. A linked worktree isolates edits, not same-user
reads. Neither launch path switches providers or handles sign-in.

The adapter templates request explicit invocation. Client versions matter:
OpenCode v2 discovery respected explicit selection in the tested build.
The legacy v1 MCP option only changes configuration syntax. Do not rely on
v1 to prevent automatic skill use. See [host qualification](adapters.md)
for the actual scope of each client test.

## Extend the command registry

1. Put the behavior and its tests in the package-owned module for that area.
   A new command does not need a new service.
2. Register the parser in `register(subparsers)` and use
   `set_defaults(handler=...)`. A handler receives the parsed namespace
   and returns a JSON-compatible dictionary. Outside discovery, the CLI
   resolves `args.state_dir` to a path but does not create it for you.
3. Omit `exit_code` for success or set the integer explicitly: 0 for
   success, 1 for an adverse finding, 2 for invalid or insufficient input.
   Report a safe reason, not raw input or exception text. Keep reserved
   statuses distinct from task completion.
4. If a separate module is necessary, add its package-owned name to
   `_MODULES` in [the entry point](../src/agent_extensions/__main__.py).
   Imports and registration must be free of writes, provider requests and
   subprocesses. The CLI does not search projects for plugins.
5. Exercise the installed entry point, failure paths and capability listing.
   A registered command name can appear in discovery; that does not expose
   an MCP tool to run it. See [contribution checks](../CONTRIBUTING.md).

## Repeat the development wheel build

From a reviewed checkout with the pinned build backend installed,
`python -I scripts/check_wheel.py --require-repeatable` builds twice without
network index access. It stages explicit first-party inputs in separate
directories, sets a fixed archive timestamp, and checks the complete wheel
digest as well as every importable byte. Only then does it install the first
wheel into a new environment for detached tests. Add `--require-media` when
trusted FFmpeg and ffprobe binaries are available. Ubuntu/Python 3.12 CI also
uses `--require-asr-process` to independently require the real-FFmpeg tests
that exercise the fixture recognizer process. Both gates fail when their
group is absent or a selected test does not pass. The ASR gate tests the local
process contract, not recognition accuracy, real model weights or native
host availability. For an equivalent local run, use a trusted scratch
location outside Git for `TMPDIR`.

On POSIX, the repeatable check uses an owned private staging directory and
sets only the copied build input files to mode 0644. Only the two wheel-build
subprocesses get a fixed umask of 022; the checkout, caller, detached fixtures,
installation and tests retain their original permissions or defaults. On
Windows the check does not change permissions or set a POSIX umask.

This checks repeatability with matching source, Python, build backend and
environment. It does not assert identical archives across operating systems,
different Python or dependency versions, or checkout line-ending settings.
The normalized archive timestamp is not a release or signing date.
