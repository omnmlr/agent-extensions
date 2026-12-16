# Install with your coding agent

An existing Claude Code, Google Antigravity, OpenCode or Codex session
can help prepare a CLI-first installation wherever it has an eligible
shell, Python environment and access to the intended files. It does not need any Agent Extensions feature or a new
account to do so. Nothing is published to a package registry yet.

You can start by asking your agent:

> Install Agent Extensions from the reviewed omnmlr/agent-extensions
> checkout into a project-local Python environment. Start with the CLI
> only. Show me the plan before adding native skills or changing any client
> configuration.

On Windows PowerShell, if activating the environment is unavailable, use its
Python directly from the reviewed checkout. Do not change execution policy.

```powershell
.\.venv\Scripts\python.exe -m pip install .
.\.venv\Scripts\python.exe -I -m agent_extensions capabilities --extensions
```

Use the [offline build options](../README.md#get-started)
instead when the required build tools are already installed in the environment.

## Ask for the outcome

> Use Agent Extensions from the reviewed checkout. Start Persistence for
> this task with the slower profile. Save the objective, agree on the
> stop condition, and verify the result independently. Tell me whether
> this client can continue the work or only keep its state.

> Use Agent Extensions to watch this recording and tell me where the
> result goes wrong. Give me timestamped evidence, distinguish what you
> saw or heard from what you inferred, and say what you would check next.

The agent chooses the underlying commands. Start with the installed CLI and
use the optional project skill only when this client discovers it and the
user approves it. No prompt here by itself approves new provider usage,
background execution, or a media upload. [Client routes and their current
limits](adapters.md#flagship-routes-by-client) distinguish installation,
host-native continuation, and toolkit native orchestration.

### Continue a saved Persistence task

If the installed CLI already works, skip setup. Run `runtime status TASK`
from the same project, using the original state directory. If the task
is paused and the user asks to continue, use `runtime resume TASK` rather
than creating a new task. The state `active` means eligible for work, not
that a worker is running. Resume also does not restart a detached worker.
With no eligible, approved execution route, say “saved, not running” or
“resumed, not running.” On a temporary cloud workspace, do not assume
the state will be available in a new session.

### First look at an approved recording

Use trusted FFmpeg and ffprobe in the environment that can read the
approved recording. If either is unavailable, name the missing tool.
Use existing reviewed evidence or an eligible environment if authorized;
do not silently install tools or move the recording.

If decoding works but the current agent cannot view the evidence through
an approved route, run the `watch` command below with `--timeline` in place
of `--review-pack --output NEW_PRIVATE_REVIEW`. This reports candidate
time brackets and measurements without exporting frames. These can guide
a review but cannot identify a visual defect. Create a private review pack
for human inspection only if requested; do not send it elsewhere by default.

If the CLI is already set up, inspect the recording and start with one
short visual review window rather than indexing the whole file. For a
clip beginning at zero with no known event time:

```sh
"$AE_PY" -I -m agent_extensions perception inspect recording.mp4
"$AE_PY" -I -m agent_extensions perception watch recording.mp4 \
  --start 0 --seconds 12 --frames 12 --review-pack --output NEW_PRIVATE_REVIEW
```

A review pack includes the timeline automatically. Inspect the selected frames
and their actual times in the review pack.
The source can end before the requested window, and saved samples are
not continuous coverage. Choose a tighter window to refine a bracket.
Zero reported candidates is not a verdict that nothing happened. For a longer clip that needs broad coverage,
use the [resumable navigation shortlist](perception.md#build-and-resume-a-navigation-shortlist)
once you know an appropriate end time. If duration is unavailable, use
known times or work with short windows rather than guessing the clip end.

## Choose the route for your client

- **Claude Code:** Preview `persistence` or `perception` for
  `--agent claude-code`. When installed and visible, request
  `/ae-persistence` or `/ae-perception` explicitly. Otherwise use the
  reviewed CLI in the current session and its own approved native controls.
- **Google Antigravity:** Start with the reviewed CLI, or preview the intended
  project skill with `setup-plan perception --agent antigravity --readers none --format text`
  after confirming that no OpenCode reader will use this checkout (use `v2`
  when applicable). Apply only the reviewed digest. The shared project skill
  lives in `.agents/skills`; uninstalling it also removes that Codex-visible
  copy. This does not configure Antigravity MCP or start a session. Use the
  [local bundle](../plugins/antigravity/README.md) instead if you prefer a
  separately approved profile install; do not install both in the same context.
- **OpenCode:** For verified v2 readers, preview a specific flagship with
  `setup-plan perception --agent opencode --readers v2 --format text`.
  Use `@ae-perception` or `@ae-persistence` if discovered. With v1 or unknown
  readers choose direct CLI. Execute on the server's host when using the
  browser client; media paths refer to that filesystem.
- **Codex:** Preview a chosen flagship with `--agent codex` and use the
  discovered skill explicitly. In Desktop or Cloud, use the environment
  that owns the checkout and media. Do not infer that a working cloud shell
  can launch a nested Codex CLI.

## What the agent should do

1. Confirm the intended checkout and target project. Inspect the source
   revision and build requirements. Use a private virtual environment and
   the [source install instructions](../README.md#get-started).
   If the pinned build tools are already installed, do the offline build.
   Do not download other tooling or sign in to a provider as a side effect.
   Record the absolute path to this environment's Python (not its resolved
   symlink target). Use it again from the target project or a fresh shell;
   activation in one terminal or agent tool call does not carry over to another.
2. With `AE_PY` set to that absolute path, verify the installed CLI with
   `"$AE_PY" -I -m agent_extensions --version` (PowerShell:
   `& $AE_PY -I -m agent_extensions --version`) and run the
   [offline recovery example](../examples/resume.py). The CLI is usable
   without agent-specific files. Do not test in the owner's existing state.
   A working preview in a read-only session does not make durable state
   available. If the offline example cannot create temporary files or task
   creation reports read-only state, explain that limitation. Do not move
   private state elsewhere or promise background recovery without an
   authorized writable environment.
3. If the user wants native shortcuts, confirm the target client, extension
   IDs and [OpenCode reader case](adapters.md#check-the-opencode-version-before-installing-skills).
   Use a trusted local project; on macOS/Linux also use a trusted PATH.
   On Windows do not infer availability from `null`. Set `--no-opencode-readers`
   only for a user-confirmed Codex or Claude Code project with no OpenCode
   readers, or `--opencode-major 2` for verified v2 readers. Add the same
   selection to preview and apply. From the target project, use the
   same interpreter for the optional preview. Leave the reader policy unknown
   until the owner confirms it. For example, on macOS or Linux:

   ```sh
   "$AE_PY" -I -m agent_extensions setup-plan memory --agent codex --format text
   ```

   On PowerShell replace `"$AE_PY"` with `& $AE_PY`. The plan offers a
   CLI fallback or, under the verified policy, an exact preview command.
   Show actual paths, the requested actions and any compatibility boundary.
   Apply only approved project changes and pass the reviewed digest using
   [the pinned preview workflow](adapters.md#require-the-same-preview-before-writing).
   Never confirm a version on the user's behalf or apply to an unknown
   OpenCode reader case.
4. MCP is optional. If requested, print a [configuration preview](mcp.md).
   Do not modify account, credentials, or shared host configuration for
   the user. Discovery and tool invocation are separate tests.

## Discover extension options before choosing skills

`agent-extensions capabilities --extensions` returns the seven extension IDs,
their optional skill names, curated registered CLI paths and applicable
prerequisites. It is static package metadata, not a check of installed skills,
Linux eligibility, tool binaries, accounts, credentials or permissions. It
does not inspect PATH, the working project or state. The usual
`capabilities` and `ae_capabilities` MCP discovery are unchanged.

For example, pass the JSON directly to your setup logic:

```sh
agent-extensions capabilities --extensions | python -c 'import json,sys; c=json.load(sys.stdin); print(next(e["registered_commands"] for e in c["extensions"] if e["id"] == "perception"))'
```

Machine readers should check `schema == "agent-extensions.extension-catalog/v1"`
and select extension rows by `id`. `argv` contains only the command path, without
arguments; use that command's `--help` to learn its inputs. The examples are
curated, not an exhaustive list. A route can be registered even when a
required local tool, mode or approved input is missing. The `requires` labels
describe declared prerequisites, not results of probing. A `platforms` list
names a runtime restriction, not a compatibility test; an omitted list is not
evidence that the route works on every OS.

Entries marked `explicit_opt_in` need a separate decision. Transcription
requires pinned local executable and model files. Background file checks need
an installed Linux virtual environment and a reviewed finite launch plan.
The separate Linux wait route observes an existing receipt only; it does
not launch, resume or cancel work.
The `ae_verify_pinned` entry describes a tool available only if separately
configured at MCP startup; it is not exposed by the default server. Use
`doctor --extension ID` or an approved installer preview to inspect project
skill files. The static catalog neither enables nor disables the CLI or a
client's skills, and it grants no permission to invoke a command.

## Read the plan as JSON

The preview command already emits machine-readable JSON. In a `setup-plan`
receipt, prefer `installed_cli_argv` and `skill_preview.installed_argv` when
present: they target the same installed interpreter without depending on
shell activation. The existing `cli_argv` and `skill_preview.argv` still
describe the console entry point for an activated environment. If a Windows
interpreter path contains typographic quote characters, text output omits the
shell command. Use structured argv directly as process arguments rather than
joining and evaluating it as a shell string, or activate the trusted
environment first. Read `applied`,
`requires_confirmation`, `blocked`, `files`, and `plan_sha256` when an
unblocked preview requested it. With `--show-content`, read `templates`.
Check the process exit code too. A blocked or partial plan is not a
successful install. A successful preview is not proof
of host discovery, model access, or policy enforcement.

Files can change between preview and apply. The optional fingerprint stops a
changed plan but is not a signature or a lock. Keep the checkout idle and
trusted. See [repair and uninstall](adapters.md#repair-upgrade-and-removal)
before changing an existing installation.
