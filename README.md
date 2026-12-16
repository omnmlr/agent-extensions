# <img src="assets/mark.svg" width="36" height="36" alt=""> Agent Extensions

**Extend what your coding agent can do.** Keep work moving across
interruptions and investigate what happened in a recording. Use the local
toolkit from Claude Code, Google Antigravity, OpenCode or Codex where the
[client and environment support it](docs/adapters.md#flagship-routes-by-client).
Share selected context between agents and check results against your own
criteria.

Keep the agent you already use. A Python CLI implements the tools; optional
project skills help your agent discover them. The toolkit needs no hosted
service, Agent Extensions account or remote telemetry. Native model execution,
where enabled, uses your existing authorized client setup.

> **Development build.** Install from a trusted checkout. There is no official
> package release yet.

## Get started

Ask your coding agent to [guide you through installation](docs/agent-assisted-install.md),
or start in your terminal with Python 3.11+ and SQLite:

```sh
git clone https://github.com/omnmlr/agent-extensions.git
cd agent-extensions
python -m venv .venv
```

Activate with `. .venv/bin/activate` on Linux or macOS, or
`.\.venv\Scripts\Activate.ps1` in Windows PowerShell. If needed, use
`python3` or `py -3` to create the environment.

```sh
python -m pip install .
agent-extensions capabilities --extensions
python -I examples/resume.py
```

The [offline example](examples/resume.py) queues two checks, accepts the first,
records the second as blocked, pauses and retries **only the failed check**
after repair. Each command runs in a fresh process. No model or login is needed.

```json
{"first_pass": ["accepted", "blocked"], "checkpoint_restored": true, "attempts": [1, 2], "state": "completed"}
```

There are no third-party runtime dependencies. Pip may fetch the build
backend. With setuptools 77+ already installed,
`python -m pip install --no-index --no-build-isolation --no-deps .` builds
offline.

## Seven extensions, seven developer outcomes

| Extension | Use it to |
| --- | --- |
| [Persistence](docs/runtime.md) | Save an objective, checkpoint progress and recover unfinished work. Run bounded Codex turns against independent completion checks, and start one reviewed Linux run in the background. |
| [Perception](docs/perception.md) | Find moments worth inspecting in a local recording, compare screenshots or explicitly aligned clips, and export a timestamped review pack. |
| [Memory](docs/memory.md) | Recall current decisions without carrying the whole conversation forward. Revise decisions and export selected notes for a different client. |
| [Collaboration](docs/collaboration-worker.md) | Dispatch a reviewed assignment to a scoped Codex worktree and keep approval with a separate reviewer. Cross-provider dispatch is not yet supported. |
| [Verification](docs/evidence.md) | Use a manifest you own to verify artifacts and tell a bounded native run what needs correction. |
| [Observability](docs/native-benchmark.md) | Run opt-in Codex evaluations, save local records and compare matched runs. An observed change does not establish why a model changed. |
| [Interoperability](docs/adapters.md) | Preview, install or repair selected project skills, inspect a skill header before installation and discover local MCP tools. |

### Run bounded native work

In a dedicated, reviewed Linux worktree, use an already authorized Codex CLI.
Keep the state directory and chosen executable outside the worktree. For a
known output, pin the expected digest independently of the worker:

```sh
rt() { agent-extensions --state-dir "$HOME/.ae-state" runtime "$@"; }
rt persist "Implement the normalization script and produce generated/result.json" --profile normal
task=PASTE_TASK_ID_HERE
rt check "$task" generated/result.json --sha256 "$TRUSTED_EXPECTED_DIGEST"
rt agent-run "$task" --codex /absolute/path/to/codex --allow-agent \
  --require-check 1 --max-turns 3 --max-seconds 900
rt agent-status "$task"
```

When the output isn't known byte-for-byte, define your own
[structured acceptance rules](docs/runtime.md#continue-an-objective-with-codex).
Start a separate task and keep its reviewed manifest outside the worktree.
Pin the exact manifest, not the agent's output. Describe the expected fields
in the objective; the runner does not share the manifest with the agent:

```sh
rt persist 'Write result.json with a status string and a count from 0 to 10.' --profile normal
task_with_reviewed_manifest=PASTE_NEW_TASK_ID_HERE
manifest=/absolute/path/to/reviewed-acceptance.json
pin=$(sha256sum "$manifest" | cut -d ' ' -f 1)
rt agent-run "$task_with_reviewed_manifest" --codex /absolute/path/to/codex \
  --allow-agent --acceptance-manifest "$manifest" --acceptance-sha256 "$pin" \
  --max-turns 2 --max-seconds 120
```

Use the same manifest path and digest when resuming a saved session.
For a finite background run, use the [separately reviewed background plan](docs/runtime.md#start-one-reviewed-native-run-in-the-background-experimental)
and bind the same Manifest there. An interrupted run can retain a historical
observation, not a current verdict. The [offline SQL walkthrough](examples/live_qualification/STRUCTURED-FIXTURE.md)
shows the first fixture turn failing and the resumed turn passing without
a provider call. The same page also rehearses [selected job dispatch](examples/live_qualification/STRUCTURED-FIXTURE.md#try-the-same-task-through-selected-worker-dispatch)
and shows why submission and approval stay separate.

The foreground runner rechecks the artifact after a completed turn, feeds
mismatches into the next turn, and can resume the saved native session.
`slower`, `normal` and `faster` change the delay between native turns, not the
model's reasoning effort or subscription limit. Native execution is opt-in and
may use your provider allowance. Linux foreground, background and recovery checks use executable fixtures;
live model inference is not qualified here. The [native runner guide](docs/runtime.md#continue-an-objective-with-codex)
covers policy prerequisites, interruption and exact verification boundaries.
Workspace write restrictions are not filesystem read isolation. Do not run the
agent where it can read data you have not approved for the selected provider.

Inspect observed turn spacing and recorded usage separately with
`rt agent-evidence "$task"`. Missing or non-comparable measurements stay
unknown. The receipt reports local executable events, not provider billing
or the effect of profile pacing on model quality.

The [Linux native background workflow](docs/runtime.md#start-one-reviewed-native-run-in-the-background-experimental)
binds one finite execution to an explicitly reviewed plan. The separate
[background checker](docs/background-checks.md) runs approved file checks
only and never starts a model.

### Carry context and verify results

```sh
agent-extensions remember "Write the checkpoint before acknowledging a job." --kind decision --project demo
agent-extensions recall "checkpoint" --project demo --max-chars 500
agent-extensions recall "Which checkpoint do we write before acknowledging a job?" \
  --context --project demo --max-chars 500
agent-extensions verify examples/evidence/manifest.json --root examples/evidence/output
agent-extensions usage examples/evidence/codex.jsonl --format codex
```

Strict lookup remains the default. `--context` is an opt-in local word-overlap
search for resume questions; it does not infer synonyms or send notes.

[Prepare a reviewed handoff brief](docs/handoff-brief.md) when the next agent
needs only a subset of the task. Use `handoff-brief suggest` to shortlist
fields before reviewing the export. `handoff-brief startup` turns the exact
pinned brief into a recipient-bound draft without contacting or launching
the client. To continue an existing task, [export its saved objective and
selected work](docs/runtime.md#complete-a-handoff),
optionally including exact current Memory records. The next client still
receives only what you select in the reviewed draft.

With FFmpeg and ffprobe, the [two-role screenshot review](examples/review_screenshot.md) pairs media
evidence with a separately pinned report and refuses sign-off after it changes.
Start with [one short review window](docs/agent-assisted-install.md#first-look-at-an-approved-recording).
For a long recording without a useful timestamp, build a [resumable navigation
shortlist](docs/perception.md#build-and-resume-a-navigation-shortlist) once
you have an end boundary. It preserves the measured, pending and failed windows. If you already have
a reviewed SRT, [caption-guided review](docs/perception.md#choose-visual-review-windows-using-existing-captions)
can locate short windows by phrase and an explicit offset.
Once you have a candidate,
[timeline mode](docs/perception.md) selects before/after frames for local review. Add `--review-pack` with a new `--output` directory
on a supported host to get a contact sheet and a compact index of exact frame
times, crops and overlapping audio measurements.
For two same-size clips, [aligned comparison](docs/perception.md#compare-two-clips-on-a-manually-aligned-clock)
samples matching windows with an explicit offset, including zero. It does
not infer synchronization. The [parcel quote example](examples/perception-parcel/README.md)
uses a local replay to narrow a visible mismatch, trace the cause, and repeat
the independent behavior check after a fix. Perception builds evidence for
review, not continuous video understanding;
[optional local transcription](docs/perception-asr.md) needs an explicitly
pinned recognizer and weights.

### Establish a local model baseline

Start by checking the workload without launching a model:

```sh
agent-extensions benchmark-run --preview --plan lightweight
```

With an explicitly authorized Codex installation, run that fixed suite and
keep its record on your machine:

```sh
agent-extensions benchmark-run --allow-native --plan lightweight \
  --git-exec /absolute/path/to/git --codex-exec /absolute/path/to/codex \
  --history ./local-evals --run smoke --model YOUR_MODEL_ID \
  --model-version unknown --reasoning low
agent-extensions benchmark-history --history ./local-evals
```

Read the [benchmark guide](docs/native-benchmark.md) before running. The bundled
tasks are a descriptive developer check, not a broad model score. A smoke run
with an unknown model version is not eligible as a historical baseline. The
guide explains how to make repeat runs comparable, including a [Linux
preflight against a saved baseline](docs/native-benchmark.md#task-family-plans)
before spending allowance. For a later run named
`follow-up`, `benchmark-history --history ./local-evals --for-run follow-up`
shows why older records do or do not qualify and recommends a comparison
when one is available. It only reads local history; it does not start a model.

## Optional project shortcuts

The CLI works without installing anything into your client. To add a project
skill, preview its paths and content from a trusted local project. In a fresh
shell, use the [setup guide](docs/agent-assisted-install.md) to reuse the
reviewed virtual-environment interpreter without relying on activation.
With the virtual environment activated, the shorter commands below also work:

```sh
agent-extensions doctor
agent-extensions enable memory --agent codex --show-content --plan-digest
```

[Identify the project's skill readers](docs/adapters.md#check-the-opencode-version-before-installing-skills)
before applying, even for a Codex or Claude Code skill. On Windows use
`--no-opencode-readers` only for verified projects without OpenCode readers, or
`--opencode-major 2` for verified v2 readers. With v1 or unknown OpenCode
readers, use the CLI or manual read-only MCP instead. A Windows PATH status of
`null` means unknown, not absent.

Choose an installed host and
[bind apply to the reviewed preview](docs/adapters.md#require-the-same-preview-before-writing).
For verified OpenCode v2 readers, start with
`agent-extensions setup-plan perception --agent opencode --readers v2 --format text`.
With v1 or unknown readers, use the direct CLI. Antigravity can use the
same [agent-assisted CLI-first route](docs/agent-assisted-install.md#choose-the-route-for-your-client);
the installer does not yet manage its native skills or client settings.
Default MCP exposes capability discovery, not flagship execution.
Skills do not grant permissions or sign in. `agent-extensions connect --agent
claude-code` prints a preview; [local MCP](docs/mcp.md) exposes read-only
discovery, not a shell.

## State, evidence and contributing

- **Private by default.** State is plaintext, local and configurable with
  `--state-dir PATH` before the command, then `AGENT_EXTENSIONS_STATE_DIR`,
  falling back to `~/.agent-extensions`. Keep it out of version control, never
  store credentials in it, and review exports before sharing.
- **Recover deliberately.** A stopped process does not imply rollback or pause.
  [Inspect the task and files before retrying](docs/runtime.md#what-ctrlc-interrupts).
- **Check the evidence.** The [qualification matrix](docs/qualification.md)
  separates installed CLI, native host, media fixtures and model evidence.
  See [reproducible benchmarks](benchmarks/) and
  [research comparisons](docs/research/comparison.md) for methods and limits.

[Architecture](docs/architecture.md) · [Engineering handoff](docs/engineering-handoff.md) · [Contributing](CONTRIBUTING.md) ·
[Security](SECURITY.md) · [CI](.github/workflows/ci.yml) · [MIT License](LICENSE)
