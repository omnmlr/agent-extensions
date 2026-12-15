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

```sh
agent-extensions doctor
agent-extensions enable memory --agent codex --show-content
```

Inspect the destination, files, actions and generated text. If any OpenCode
client can read the project, [check its version first](#check-the-opencode-version-before-installing-skills),
even for a Codex or Claude Code skill. With v1 or an unknown version, stop
at the preview and use the CLI or manual MCP instead.

If the preview shows `requires_confirmation`, add `--opencode-major 2` to
the install command only after verifying all OpenCode readers support v2.
Otherwise, for a reviewed plan:

```sh
agent-extensions enable memory --agent codex --apply
agent-extensions doctor --agent codex --extension memory
```

Applying computes a fresh plan and writes only after preflight. Choose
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

Only install project skills if **every** OpenCode client that reads this
project supports the v2 explicit-invocation policy. If OpenCode is selected
(including `--agent all`) or on PATH, confirm the major version yourself
using a trusted installation. Add `--opencode-major 2` to skill installation
commands only after that check. This is your declaration, not a version probe.
The installer never launches a client or changes permissions. Presence on
PATH does not establish a version; absence does not rule out off-PATH,
remote or future consumers. A preview tells you when confirmation is needed.
Uninstallation, no-op plans and repair of a missing Codex policy alone are
still available without that declaration.

[OpenCode v1](https://opencode.ai/v1/docs/skills/) ignores the explicit-only
metadata and reads compatibility roots. If v1 or an unknown version may
open the project, **do not install project skills for any host there**.
Use the local CLI or review the manual [v1 MCP](https://opencode.ai/v1/docs/mcp-servers/)
snippet (`connect --agent opencode --opencode-v1`) instead. A mixed
project can still have older skills: inspect all relevant roots, remove
managed copies if needed, and keep restrictive host permissions in place.

## What each host sees

| Host | Native project path | Explicit invocation | Optional MCP configuration |
| --- | --- | --- | --- |
| [Claude Code](https://code.claude.com/docs/en/skills) | `.claude/skills/ae-memory/SKILL.md` | `/ae-memory` | [`.mcp.json`](https://code.claude.com/docs/en/mcp) |
| [Codex](https://developers.openai.com/codex/skills/) | `.agents/skills/ae-memory/SKILL.md` | `$ae-memory` or `/skills` | [`.codex/config.toml`](https://developers.openai.com/codex/mcp/) in trusted projects |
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
agent-extensions repair --agent codex --extension memory --apply
agent-extensions uninstall --agent codex --extension memory
agent-extensions uninstall --agent codex --extension memory --apply
```

- `doctor` checks for clients and optional tools on PATH **without running
  them**. This does not prove versions, permissions, authentication or feature
  availability. Normal absence of a host or a wholly absent skill returns 0.
  Missing files in a partially installed skill and unsafe or modified entries
  yield exit 1. Check `incomplete`, `blocked` and `skills`. Do not rely on
  explicit-only Codex behavior until the policy is restored.
- `repair` targets one named extension. It can reinstall that extension even
  if both files are gone. It cannot overwrite modified files. Back up local
  customizations yourself; never delete an unfamiliar file to force a pass.
- After upgrading the package in the same environment, preview `init` again.
  Only exact current templates or path-specific historical hashes shipped
  with the package qualify for managed updates. A uniform CRLF checkout of an
  exact LF template is accepted in both cases; edited or mixed-ending files
  are not. Upgrade writes the current template, and rollback restores the
  original bytes. The initial version contains no trusted historical hashes.
  Earlier development snapshots require removal using the matching old build
  or a manual backup and review before reinstalling. No repository marker can
  authorize a rewrite.
- `uninstall` removes managed project files only. Omit `--extension` for
  every extension of the selected host. Empty host roots may remain; unrelated
  files, manual MCP configuration, task state and memory are not deleted.
  Remove any manually installed MCP entry in the host separately before
  uninstalling the package with `python -m pip uninstall agent-extensions`.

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

Linux x86-64, Python 3.12.16, disposable profiles and a locally built wheel.
The checks exercised installation, parsing and discovery, **not** a paid
model turn, authorization, agent task success or an installed user account.

| Client | Observed in these checks | Not established |
| --- | --- | --- |
| Claude Code 2.1.348 | `claude plugin validate .claude/skills` accepted the seven-file project; `claude mcp get agent-extensions` recognized stdio and reported pending approval. In a separate disposable profile, explicit local-scope registration connected and was removed. | Shared project connection after approval and actual skill invocation. |
| Codex 0.172.0-alpha.2 | [App server](https://developers.openai.com/codex/app-server/) found seven enabled repo skills and listed `ae_capabilities` from disposable `CODEX_HOME`. | Behavioral enforcement of implicit invocation policy; trusted-project MCP launch. An untrusted project alone did not load its server. |
| OpenCode 2.5.1 | [API](https://opencode.ai/docs/build/api/) returned the seven IDs with `autoinvoke: false` and connected MCP after startup. | Policies outside the isolated project and actual model use. |

A separate [hosted Windows isolation fixture](research/windows-native-preflight.md)
compiled but could not qualify an isolated stdio process. It did not run any
of these clients and does not change their native-platform evidence.

A separate legacy Linux check found that OpenCode 1.19.6 could connect
through the v1 MCP snippet. It is not a v1 skill-policy qualification.

OpenCode's first cold query could return an empty catalog. Reusing the same
private instance revealed a real protocol mismatch: modern tool listings
needed explicit cache metadata. The correction was retested against the
client rather than inferred from JSON structure. macOS and Windows were
not run in this Linux qualification. Treat those installation recipes as
unverified until supported by separate OS evidence.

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
credentials. Claude Code tests its shared approval gate and an explicitly
added local-scope entry in a different disposable home. OpenCode needs a short-lived, password-protected loopback
listener. System-wide host policies can still apply; prefer a disposable
machine with outbound networking disabled and loopback available. This
check is not a network sandbox. Other OSes return a skip (exit 77).

## Why there is no automatic provider invocation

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
