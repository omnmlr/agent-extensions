# Install project skills

Run the toolkit inside a trusted Python 3.11+ virtual environment, not with
a Python executable supplied by the target project. The installable component
is the CLI. Project skills help a host find its commands; they never download
dependencies, turn on account access, or add tool permissions.

## Start with one skill

From a **reviewed checkout** of this repository, create a virtual environment
outside the project you plan to inspect. For example, on Linux or macOS:

```sh
python3 -m venv "$HOME/.venvs/agent-extensions"
. "$HOME/.venvs/agent-extensions/bin/activate"
python -m pip install .
agent-extensions capabilities
```

PowerShell, with Python 3.11+ on PATH:

```powershell
python -m venv "$HOME\.venvs\agent-extensions"
$ae = "$HOME\.venvs\agent-extensions\Scripts\python.exe"
& $ae -m pip install .
& $ae -I -m agent_extensions capabilities
```

Use `& $ae -I -m agent_extensions` in place of `agent-extensions` below if
you haven't activated the environment. Pip may need network access for build
tools. No package registry release is required. For a prepared build environment
with the declared build requirements, `python -m pip wheel --no-index --no-deps --no-build-isolation .` builds a wheel offline. Install that trusted wheel in
a fresh virtual environment with `python -m pip install --no-index --no-deps PATH_TO_WHEEL`.

Switch to the target project. It should be trusted and idle. These commands
use the current directory unless you specify `--project PATH`.
On Windows these diagnostics do not search PATH. Use a known-local
working directory and project; project checks still read local skill files.
On macOS and Linux, use trusted local PATH entries for `doctor` and skill
previews or stick to direct CLI workflows.

```sh
agent-extensions doctor
agent-extensions enable memory --agent codex --show-content
```

For agent-assisted setup, start with a single read-only plan instead:

```sh
agent-extensions setup-plan memory
```

The default JSON report suggests a sole detected host without assuming its
version or login. If several hosts are present, or detection cannot identify
one, select the host you actually use with `--agent`. Windows does not search
PATH. Detection never tells you which other people or clients can read this
checkout. Confirm this separately: `--readers none` means no OpenCode reader;
`--readers v2` means all OpenCode readers are known to use v2; `--readers v1`
means a legacy reader is present; otherwise omit the option. The setup guide
does not override any existing installer guard.

```sh
# Only after confirming all OpenCode readers use v2:
agent-extensions setup-plan memory --agent codex --readers v2 --format text
```

An eligible result shows the same generated skill files and digest as
`enable --show-content --plan-digest`, plus copyable preview arguments to run
from the selected project root. It never includes an apply command. If a
skill would be unsafe to plan, the guide points to the extension's direct CLI
help and, when the target schema is known, shows a manual TOML or JSON MCP
snippet. Unknown OpenCode versions get the direct CLI rather than a guessed
snippet. A v1 MCP preview is only for a verified v1 client. MCP is separate
from enabling a project skill and its tools have their own capability scope.
Do not copy a snippet into a host until you review the merge and approve
that local connection. The guide reads only planned managed paths, never
opens general client settings or credentials, and does not launch hosts or
write files. It is not an installation or a native capability check.

Inspect the destination, files, actions and generated text. [Choose the
reader case for this project](#check-the-opencode-version-before-installing-skills)
before applying, even for a Codex or Claude Code skill. A clear preview does
not establish who else can read the files.

For a reviewed plan in a project that **no OpenCode client will read**,
add `--no-opencode-readers` to the Codex or Claude Code preview and apply
on Windows. On macOS and Linux use the existing bare apply syntax only if
the preview does not set `requires_confirmation`. If the actual reader
case is unknown, leave the plan unapplied and use the CLI or MCP instead:

```sh
# Windows only, and only for the reviewed no-OpenCode-readers case:
agent-extensions enable memory --agent codex --no-opencode-readers --apply
agent-extensions doctor --agent codex --extension memory
```

If every intended OpenCode reader supports v2, add `--opencode-major 2`.
If any reader may use an older or unknown version, leave the plan unapplied.

Applying computes a fresh plan and writes only after file preflight. Choose
`claude-code`, `codex`, `opencode` or `all`. Preview defaults to all; writes
require an explicit `--agent`. To preview every skill for all hosts, run
`agent-extensions init --agent all`. Use `--extension` to limit the selection.

An agent assisting an installation should first show the result of `doctor`,
explain which host and extension the person selected, present the preview,
and obtain permission for that scope before applying. CLI availability is
different from enabling a skill in a project: selecting a skill does not
restrict or remove other CLI commands. Review project skill files before
committing them, as teammates' hosts may load them too.

## Check the OpenCode version before installing skills

A native folder is not private to that host. [OpenCode v1 skill discovery](https://opencode.ai/v1/docs/skills/#understand-discovery)
includes `.opencode/skills`, `.claude/skills` and `.agents/skills`, whether
or not the files are tracked by Git. It ignores the v2 explicit-only metadata.
For new or rewritten `SKILL.md` files, decide for the **target checkout**:

| Expected OpenCode readers | What to do |
| --- | --- |
| None, including other people who will receive the files | On Windows add `--no-opencode-readers` to the reviewed explicit Codex or Claude Code plan. That flag is not valid for OpenCode or all hosts. On macOS/Linux use bare apply only if the preview does not require confirmation. Do not assert v2 to mean none. |
| All readers known to support v2 explicit invocation | Add `--opencode-major 2` to the reviewed plan. This is your declaration, not a version check. |
| Any v1 reader or unknown reader | Do not create or replace project skills for any host. Run the CLI directly or review the manual [v1 MCP](https://opencode.ai/v1/docs/mcp-servers/) snippet (`connect --agent opencode --opencode-v1`). MCP discovery is not a skill install. |

Consider terminal, desktop and editor clients that actually open the
checkout, including other profiles and collaborators. Reassess before sharing
or if a new reader joins. A file preview or a PATH match can't establish any
of this. On Windows every `SKILL.md` creation or replacement requires one
explicit operator declaration. POSIX can still accept bare apply without a
local PATH match; that is not evidence older readers are absent. No mode
launches clients, looks at their settings, or changes their permissions. Per-process filters and
per-agent permissions can affect an individual reader, but do not establish
what every reader will do and are not accepted here as universal safeguards.

No-op, managed removal, or repair that writes only a missing Codex
`agents/openai.yaml` companion do not add or rewrite a `SKILL.md` file.
The policy-only repair restores Codex metadata, not protection against
OpenCode v1. Existing copies in other roots can remain discoverable.

## What each host sees

| Host | Native project path | Explicit invocation | Optional MCP configuration |
| --- | --- | --- | --- |
| [Claude Code](https://code.claude.com/docs/en/skills) | `.claude/skills/ae-memory/SKILL.md` | `/ae-memory` | [`.mcp.json`](https://code.claude.com/docs/en/mcp) |
| [Codex](https://developers.openai.com/codex/skills/) | `.agents/skills/ae-memory/SKILL.md` | `$ae-memory` (list with `/skills`) | [`.codex/config.toml`](https://developers.openai.com/codex/mcp/) in trusted projects |
| [OpenCode v2](https://opencode.ai/docs/skills/) | `.opencode/skills/ae-memory/SKILL.md` | `@ae-memory` | [`opencode.jsonc`](https://opencode.ai/docs/mcp-servers/) |

Substitute `perception`, `persistence`, `collaboration`, `verification`,
`observability` or `interoperability` for `memory`. Reload the client after
changes. The installed CLI must still be available in the host's authorized
environment. MCP is a separate, manual, [read-only discovery option](mcp.md),
not a remote command runner. For OpenCode's legacy configuration syntax,
see the [v1 migration guide](https://opencode.ai/docs/migrate-v1/).

**Explicit invocation.** These are host-augmented
[Agent Skills](https://agentskills.io/specification), not strict generic
validator fixtures. All templates use `disable-model-invocation: true` for
Claude Code and OpenCode v2. That extra field is outside the
[reference validator's field list](https://github.com/agentskills/agentskills/blob/main/skills-ref/src/skills_ref/validator.py).
Codex also gets `agents/openai.yaml` with
`policy.allow_implicit_invocation: false`. Keep that companion with the
skill. These are requests to the host, **not** access controls. Never use a
skill as authority to run a command, grant access or import untrusted text.

**Shared discovery.** OpenCode can load `.claude/skills` and `.agents/skills`
as compatibility roots. Removing only its native copy may expose another
copy. Inspect all relevant roots and use host permissions if the skill must
be unavailable. `doctor --agent opencode` reports native skills and an
advisory `compatibility_roots` count of managed copies and unverified paths
at known project skill locations. This count respects `--extension` and
does not change the native exit code. Run `agent-extensions doctor` without
`--agent` to check all three roots and Codex policy files. Neither report
simulates the host's complete catalog, user settings or organization policy.

## Repair, upgrade and removal

```sh
agent-extensions doctor --agent codex
agent-extensions repair --agent codex --extension memory --show-content
agent-extensions uninstall --agent codex --extension memory
```

- On Windows `doctor`, `capabilities` and its MCP equivalent report
  `path_probe.status: unknown`. Executable and dependency entries are
  `null`: no lookup was attempted, even for apparently local PATH spellings;
  a drive letter might be redirected. On macOS and Linux, PATH discovery
  remains informational and does not run programs. Neither report proves
  host support, credentials or effective policy. The `doctor` exit status
  still describes only the selected project files: wholly absent is normal,
  incomplete/unsafe/modified returns 1. Check `incomplete`, `blocked` and
  `skills`. Do not rely on explicit-only Codex behavior until its policy
  is restored. This isn't a new sandbox for commands you explicitly run.
- `repair` targets one named extension. Apply it only after making the
  [reader decision](#check-the-opencode-version-before-installing-skills)
  and reviewing the plan. A preview might show only missing Codex metadata,
  but apply re-plans; if `SKILL.md` disappears meanwhile the new plan may
  recreate it. With v1 or unknown readers, leave repairs that would write
  `SKILL.md` unapplied. On Windows, an exact `--expect-plan` can protect the
  narrower repair that writes only the missing Codex companion; Windows
  still refuses a replan which would write a skill without a declaration.
  On macOS/Linux leave the repair unapplied when you cannot safely establish
  the reader case. The installer cannot overwrite modified files. Back up
  customizations yourself; never delete an unfamiliar file to force a pass.
- After upgrading the package in the same environment, preview `init` again.
  Only exact current templates or path-specific historical hashes shipped
  with the package qualify for managed updates. A uniform CRLF checkout of an
  exact LF template is accepted in both cases; edited or mixed-ending files
  are not. Upgrade writes the current template, and rollback restores the
  original bytes. The pristine preceding Persistence and Perception
  templates are recognized at their exact existing installer paths. Other
  unrecognized snapshots require removal using the matching old build or
  a manual backup and review before reinstalling. No repository marker can
  authorize a rewrite.
- `uninstall` removes managed project files only. Re-run the removal
  preview with `--apply` once reviewed; it does not reinstall a skill. Omit `--extension` for
  every extension of the selected host. Empty host roots may remain; unrelated
  files, manual MCP configuration, task state and memory are not deleted.
  Remove any manually installed MCP entry in the host separately before
  uninstalling the package with `python -m pip uninstall agent-extensions`.

## Inspect a Skill before considering installation

The optional local check accepts one named file, not a directory:

```sh
agent-extensions inspect-skill ./table-recap/SKILL.md
```

It reads a bounded prefix of an ordinary local file and stops at a
recognized closing separator. If the separator is missing, the prefix can
include body-like bytes, but the check never assesses or displays the
Markdown body. It does not look at companion files, scan directories,
change state or settings, call a host, or execute the skill. Result codes
and line numbers do not reproduce file contents. Select an unchanged
regular file (not an alias, share, symlink, junction or hardlink).

This is a dependency-free **metadata triage**, not a YAML parser or whole
skill validator. It accepts an exact opening and closing separator, LF or
CRLF, a small set of known keys, and simple single-line strings (plain or
quoted without escapes). The supported nested map is limited to common
author/version/short-description fields and the OpenCode catalog marker.
Complex YAML, unknown fields or ambiguous scalars produce
`not_assessed`, even when another tool accepts them. Limits are a 256 KiB
file, an 8 KiB header, and 64 header lines. Exit 0 means the restricted
subset was observed, 1 means a mismatch against this command's common
profile (not a native host rejection), and 2 means not assessed. None
means that a skill is safe to install.

- The common checks cover an ASCII portable slug, the selected parent name,
  and description and compatibility lengths. Declarations about licenses,
  compatibility or tools do not establish actual obligations, dependencies,
  or permission.
- Claude Code markers are reported as declarations. For Codex, invocation
  policy in the separate `agents/openai.yaml` remains uninspected.
- OpenCode v2's catalog marker takes precedence over its Claude-style
  alias. Catalog suppression is not a permission boundary. OpenCode v1
  does not use these markers to establish that the skill is explicit-only.

See the [Agent Skills specification](https://agentskills.io/specification),
[Claude Code fields](https://code.claude.com/docs/en/skills#frontmatter-reference),
[Codex skill metadata](https://developers.openai.com/codex/skills/), and
[OpenCode v2](https://opencode.ai/docs/skills/#frontmatter) and
[v1](https://opencode.ai/v1/docs/skills/#write-frontmatter). For wider
format validation use the separate reference validator on content you are
authorized to inspect. Review the full selected skill, its companions and
the actual readers before any installation. This command does not change
any installation policy.

## Require the same preview before writing

If review and apply are separate actions, add `--plan-digest` to an eligible
preview. After reviewing the files and any reader requirements, pass the
returned `plan_sha256` back with the **same** operation, project, host,
extension and reader declaration:

```sh
agent-extensions enable memory --agent codex --show-content --plan-digest
agent-extensions enable memory --agent codex --apply --expect-plan REVIEWED_SHA256
```

These bare examples assume the macOS/Linux Codex-only reader case. Include
the same verified reader selection in **both** commands: on Windows add
`--no-opencode-readers` for that case, or use `--opencode-major 2` for all-v2
readers. A blocked or unconfirmed plan does not emit a digest. Windows uses
a new fingerprint domain, so re-preview an older pin on that OS. POSIX pins
keep the earlier format. The digest binds the project path and its available
filesystem identity, requested scope, reader declaration and selected
files' before / after bytes. If a repair preview only wrote missing metadata but its skill became
missing too, the changed plan now refuses instead of installing it. This
does not authenticate the reviewer, freeze the workspace, cover modes,
ACLs or incidental directory cleanup, or establish compatibility. Treat
this as a local matching check, not a shareable attestation. Keep the project idle. Run a fresh
preview after a refused or interrupted write; do not retry a digest as a
substitute for checking the state.

## Failure and trust boundaries

Writes use fixed paths relative to the selected project and reject the
home directory and filesystem root as direct targets. Explicit UNC and Win32
device paths are rejected before lookup. On Windows, use an ordinary local
project path with no reparse ancestors and a local home setting. These checks
do not detect a remotely mounted drive or establish that the checkout is
trusted. A link, junction, hard-linked target, oversized file, modified
template or unexpected contents next to a new skill block installation.
The tool never scans general client settings to find secrets or infer
permissions. The project path and interpreter path in local reports can
identify a machine; redact them before sharing.

Publication is per file, not a crash-atomic multi-file transaction. POSIX
uses pinned parent directories and no-clobber hard links for new files; a
filesystem without hard links can refuse installation. Windows uses
reparse-point checks and rename. Use a trusted checkout without concurrent
writers. The tool rechecks selected files and rolls back caught failures
where safe, preserving ordinary POSIX mode bits where supported. ACLs,
timestamps, ownership and extended attributes are not restored. On exit 2,
inspect `error`, `blocked` and any `rollback_incomplete` paths. A forced
process kill or power loss may leave a partial skill or hidden temporary
file. Inspect the target before retrying. A preview is not a lock.

## Qualification

The package, the project files and host activation are separate checks:

1. `agent-extensions capabilities` and the README's offline example show
   the CLI works. They do not install or discover any host skill.
2. The reviewed install plan and `agent-extensions doctor --agent HOST`
   check the expected project files. They do not prove the host discovers
   the skill, respects its metadata, or can run the CLI.
3. When native skills are wanted, use that host's native discovery in the
   intended trusted project. The opt-in checks below use disposable
   profiles. A discovery result is not proof of a successful skill invocation.

The recorded checks used Linux x86-64, Python 3.12.16, and a locally built
wheel. They cover file installation, parsing and the specific discovery
surfaces listed below, not a paid model turn or an installed user account.

In the Windows installed-wheel lane, CLI file fixtures use the declared
reader case for disposable projects and expect `null` for PATH discovery.
A missing/legacy declaration must stop before writing a skill, and managed
removal must not add one. Passing package tests do not establish native host
discovery. If native isolation, provenance or standard approval is blocked,
stop rather than turning on detection or weakening a host policy. Record
the blocked native cell separately from the package result.

| Client | Observed in these checks | Not established |
| --- | --- | --- |
| Claude Code 2.1.348 | `claude plugin validate .claude/skills` accepted the seven-file project; `claude mcp get agent-extensions` recognized stdio and reported pending approval. In a separate disposable profile, explicit local-scope registration connected and was removed. | Shared project connection after approval and actual skill invocation. |
| Codex 0.172.0-alpha.2 | [App server](https://developers.openai.com/codex/app-server/) found seven enabled repo skills and listed `ae_capabilities` from disposable `CODEX_HOME`. | Behavioral enforcement of implicit invocation policy; trusted-project MCP launch. With only the untrusted project config present, the named server was absent from the no-thread status response. |
| OpenCode 2.5.1 | [API](https://opencode.ai/docs/build/api/) returned the seven IDs with `autoinvoke: false` and connected MCP after startup. | Policies outside the isolated project and actual model use. |

A separate [hosted Windows isolation fixture](research/windows-native-preflight.md)
compiled but could not qualify an isolated stdio process. It did not run any
of these clients and does not change their native-platform evidence.

A separate legacy Linux check found that OpenCode 1.19.6 could connect
through the v1 MCP snippet and discovered the Codex and Claude Code
compatibility copies without explicit-only protection. This is a reason
to leave those roots unchanged for v1, not a v1 skill qualification.

OpenCode's first cold query could return an empty catalog. Reusing the same
private instance revealed a real protocol mismatch: modern tool listings
needed explicit cache metadata. The correction was retested against the
client rather than inferred from JSON structure. macOS and Windows were
not run in this Linux qualification. Treat those installation recipes as
unverified until supported by separate OS evidence.

### Offline installer lifecycle

The [lifecycle demo](../benchmarks/installer_lifecycle.py) tests the installed
CLI without running Claude Code, Codex, OpenCode or a model. Use a trusted,
already-installed Git and a fresh venv containing the reviewed wheel. From
this checkout, use the venv interpreter; no package downloads are needed for
the demo:

```sh
/path/to/venv/bin/python -I -B benchmarks/installer_lifecycle.py
```

The script requires a non-editable wheel and makes a new temporary Git
repository for each trial. It uses an empty client PATH, a synthetic home and
state, and unrelated project config/skill canaries. There is no real project
argument or write target. The Linux default is `/usr/bin/git`; on other
systems supply a trusted absolute local Git executable using `--git`.

A run checks the read-only preview, unknown/v1 refusal with OpenCode in the
selected all-host layout, all 28 exact managed files, no-op reapply, selective
removal and repair for each layout,
and OpenCode's compatibility-root advisory after native removal. It edits
one synthetic skill, then verifies install, repair and uninstall each refuse
the whole batch even though other files would be created or removed. An
uninstall after restoring the known test edit must return the project to its
original files, bytes, modes and directory set. It does not claim
crash-atomicity or preservation of directory timestamps. Home and state
canaries are checked after every CLI call.

The first apply now uses the exact reviewed plan digest and the same reader
declaration. The fixture writes one exact template into the disposable checkout
to change its action from `create` to `keep`. That revised plan is otherwise
valid, but the old digest refuses the whole apply without changing any file.
Restoring the starting state allows the same reviewed digest to install all 28
expected files byte-for-byte. This tests plan matching, not workspace
locking or whether a human approved the plan.

The fixture's `--opencode-major 2` is a synthetic declaration for this test,
not permission to bypass the [reader-version policy](#check-the-opencode-version-before-installing-skills)
on any real project. The demo does not qualify native host discovery, policy
enforcement, permissions, or MCP connections.

On Linux x86-64 with Python 3.12.16, all three pinned-workflow trials passed
(66 CLI calls). Median CLI time was 61 ms for the fingerprinted preview,
57 ms for stale-pin refusal and 65 ms for matching apply. The normalized wheel
SHA-256 was `3446cedfb88fc05d659fbec83346afcc92ebd36fa6d43f735abe95a2574d955d`.
See the [raw runs](../benchmarks/results/installer-pin-linux-2026-12-15/first.json).
Timings include CLI startup and I/O, not fixture generation or the external
snapshot checks. This experiment does not qualify macOS or Windows.


### Reproduce

```sh
python -m unittest discover -s tests -p test_installer.py
python -I scripts/check_host_integrations.py --agent claude-code --binary /absolute/path/to/claude
python -I scripts/check_host_integrations.py --agent codex --binary /absolute/path/to/codex
python -I scripts/check_host_integrations.py --agent opencode --binary /absolute/path/to/opencode
```

The last three commands are **opt-in**. Run them in an isolated Linux
environment with Git, the package installed in that Python environment,
and a trusted client already available. They do not install clients or
submit prompts. They use disposable homes and no inherited provider
credentials. The Codex check requires exactly seven repository skills in two
separate homes. The no-thread status catalog must be complete: with only a
project configuration it must not list Agent Extensions; with the temporary
user-scope entry that named server must list only `ae_capabilities`.
Neither check establishes trusted-project behavior or invokes a skill or
model.
Claude Code tests its shared approval gate and an explicitly
added local-scope entry in a different disposable home. OpenCode needs a short-lived, password-protected loopback
listener. System-wide host policies can still apply; prefer a disposable
machine with outbound networking disabled and loopback available. This
check is not a network sandbox. Other OSes return a skip (exit 77).

## Flagship routes by client

Use the [same two starting requests](agent-assisted-install.md#ask-for-the-outcome)
across clients. The common engine is the installed CLI and its local
evidence. Native goal scheduling, media interpretation and shell lifetime
come from the current client; they do not travel with a checkout.

| Client | Useful now | Qualification boundary |
| --- | --- | --- |
| Claude Code terminal, Desktop, web/cloud | Use the installed flagship skill when discovered, or CLI from the session. In an eligible approved client, [pair a native goal with independent verification](claude-code-goal.md). | Repo validated project skill files and an explicitly registered disposable local MCP connection, not interactive skill invocation or live execution. Goal evaluation can consume usage; a time clause is not a hard cap. [Cloud sessions](https://code.claude.com/docs/en/claude-code-on-the-web) and [Desktop scheduling](https://code.claude.com/docs/en/desktop-scheduled-tasks) have different lifetimes. Do not disable hooks or change account permissions. |
| Google Antigravity App, IDE, CLI and Remote Agents | Start with the shared CLI and a natural request, preview project skills with `setup-plan --agent antigravity`, or opt into the [local flagship skill bundle](../plugins/antigravity/README.md). [Native goals](https://antigravity.google/docs/commands/goal/) or [approved automations](https://antigravity.google/docs/commands/automation/) can handle execution; use the toolkit for local evidence and checkpoints. | Google documents [workspace skills](https://antigravity.google/docs/skills/) and committed skills in [Remote Agents](https://antigravity.google/docs/remote-agents/), but project installer and bundle checks are offline; actual native discovery has not been verified. Local bundle installation does not install it to Remote Agents. No toolkit-managed native launch. The project skill is shared with Codex. No headless auto-approval or SDK credential fallback. A new remote environment needs its own available inputs/state and prerequisites. |
| OpenCode v2 CLI or IDE terminal, Desktop/web paired with server | Existing reviewed native skill preview or CLI. Hand only the approved review pack frames to a vision-capable current model; use an [operator-reviewed continuation](opencode-continuation.md) in an existing session. | [Web, CLI and Desktop can share a server](https://opencode.ai/docs/cli/web/); files and processes belong to its host. Repo verified isolated v2.5.1 discovery and scripted handoff, not live reasoning, native toolkit launch, or Console support. The [IDE extension documentation](https://opencode.ai/docs/ide/) currently describes v1; use verified local v2 CLI rather than inferring v2 extension support. |
| Codex CLI, Desktop and Cloud | Local CLI and reviewed optional skill. On an eligible Linux host there is an explicit bounded toolkit-native foreground path (**Experimental**). [Codex Cloud](https://learn.chatgpt.com/docs/cloud) can run public repository/local CLI workflows if its dependencies and data are available. | A cloud coding session is not proof a nested native launch is eligible. Managed profiles are refused by this toolkit's current gate. Use native attachments or approved exact reviewed PNG only where authorized; Windows installer results do not qualify Linux-native execution. |

Default MCP provides discovery; installing or discovering it does not run
Persistence or Perception. Choose the local engine when uncertain and
report which part the current agent actually performed.

## Try one cross-agent review without linking accounts

This manual workflow coordinates the local queue without launching clients.
Agent Extensions does not authenticate with providers, know your entitlements,
impose a provider spending cap or transfer conversations. For a separately
opted-in Linux foreground path, see [native Codex runs](runtime.md#continue-an-objective-with-codex). For a first provider-backed check, review one
synthetic artifact with a second client that you already use. Stay offline if
you have not approved the provider, the data and any applicable usage charges.

1. In your own terminal, queue the assignment with [runtime delegate](runtime.md#complete-a-handoff).
   Prewrite a [pinned acceptance manifest](evidence.md#test-an-artifact-not-an-assertion)
   separately from the producer. Start with public or synthetic content; do not
   use a private repository, real logs or full session history.
2. [Review and verify a small handoff brief](handoff-brief.md) for the destination.
   Open the client yourself in a trusted, disposable location containing only
   the files you approved. Do not expose private state, raw logs, the full
   snapshot, or a runtime claim or lease. Use a profile with no third-party
   hooks, plugins or MCP servers, and do not grant new shell, editing, filesystem
   or network permissions for this example. If you cannot confirm these settings
   or the selected provider, stop. Review the exact new prompt before sending.
3. Let the second client return a written review only. Read it and validate
   the actual artifact locally with the pinned manifest and any other required
   checks. Enter only the reviewed, non-sensitive result and evidence in
   `runtime submit` and `runtime review` from your own terminal.
   A reply or CLI exit code is not approval. Record no completion for an
   interrupted, unauthenticated, limited or unverified run.

| Client | Connect and start yourself | Limits of scripted alternatives |
| --- | --- | --- |
| Claude Code | Use `claude auth login` only if you need the native sign-in flow. Start `claude --permission-mode default --no-chrome` in a clean location. Manual mode alone is not a tool denylist: review the effective rules and add only the selected brief. | [Bare print mode](https://code.claude.com/docs/en/headless#start-faster-with-bare-mode) does not use Claude subscription login. Non-bare print mode can load project hooks and MCP without the interactive trust prompt. For a product using the SDK, use [Anthropic's documented credential routes](https://code.claude.com/docs/en/legal-and-compliance#authentication-and-credential-use), not borrowed subscription tokens. |
| Codex | Use `codex login` if needed. Start `codex --sandbox read-only --ask-for-approval on-request` and decline any added permissions. Keep the project untrusted and confirm only the selected brief reaches the prompt. | [Codex exec](https://learn.chatgpt.com/docs/non-interactive-mode) can reuse the native CLI login. That is not permission to copy its authentication cache into public CI or to trust a repo's MCP servers. Read-only mode is not a guarantee against reading or transmitting data. |
| OpenCode v2.2.6+ | Start `opencode --standalone` in the clean location, not on a shared server. Choose an approved existing provider using [`/connect` and `/models`](https://opencode.ai/docs/cli/providers/). Verify effective [OpenCode policies](https://opencode.ai/docs/policies/) disable unrelated tools and integrations for this turn; skip it if you cannot do so. | [`opencode run`](https://opencode.ai/docs/cli/commands/#run) can emit JSONL, but `--auto` auto-approves non-denied requests and the [default rules](https://opencode.ai/docs/permissions/#defaults) are broadly permissive, including outside-project paths. Do not use it as implicit isolation. A [Claude Agent model in OpenCode](https://opencode.ai/docs/claude-agent#how-it-works) uses OpenCode tool permissions; it does not verify the Claude Code integration. |

The host may retain content or send it to the selected provider. Agent
Extensions does not see native authentication; don't add tokens to its
config, prompts, state, briefs or results. A local result and checksum do
not prove model identity, independence, or that the provider ran a test.
The [offline walkthrough](../examples/review_screenshot.md) validates the
coordination and review gates, not model use or the provider-backed part
of this walkthrough.

## Why installation never starts a provider

[Claude Code print mode](https://code.claude.com/docs/en/cli-reference),
[Codex exec](https://developers.openai.com/codex/noninteractive/) and
[OpenCode run](https://opencode.ai/docs/cli/commands/) expose scripting
interfaces. That does not establish permission to spend a subscription,
launch a project server or send private data to a provider. For example,
Claude's interactive MCP approval is not a guarantee for headless runs;
Codex can reuse saved authentication and trusted MCP servers may run
outside the sandbox. [Anthropic's credential rules](https://code.claude.com/docs/en/legal-and-compliance)
also distinguish native use from third-party products. Installation never
starts these model workflows or handles provider login tokens.
