# Install with your coding agent

An existing Claude Code, Codex or OpenCode session can help prepare an
installation. It does not need any Agent Extensions feature or a new
account to do so. Nothing is published to a package registry yet.

You can start by asking your agent:

> Install Agent Extensions from the reviewed omnmlr/agent-extensions
> checkout into a project-local Python environment. Start with the CLI
> only. Show me the plan before adding native skills or changing any client
> configuration.

## What the agent should do

1. Confirm the intended checkout and target project. Inspect the source
   revision and build requirements. Use a private virtual environment and
   the [source install instructions](../README.md#try-a-failed-check-and-recovery).
   If the pinned build tools are already installed, do the offline build.
   Do not download other tooling or sign in to a provider as a side effect.
2. Verify the installed CLI with `agent-extensions --version` and the
   [offline recovery example](../examples/resume.py). The CLI is usable
   without agent-specific files. Do not test in the owner's existing state.
3. If the user wants native shortcuts, confirm the target client, extension
   IDs and [OpenCode reader case](adapters.md#check-the-opencode-version-before-installing-skills).
   Use a trusted local project; on macOS/Linux also use a trusted PATH.
   On Windows do not infer availability from `null`. Set `--no-opencode-readers`
   only for a user-confirmed Codex or Claude Code project with no OpenCode
   readers, or `--opencode-major 2` for verified v2 readers. Add the same
   selection to preview and apply. The scoped preview below shows bare
   macOS/Linux syntax; with unknown readers, stop at preview:

   ```sh
   agent-extensions enable memory --agent codex --show-content --plan-digest
   ```

   Show actual paths, the requested actions and any compatibility boundary.
   Apply only approved project changes and pass the reviewed digest using
   [the pinned preview workflow](adapters.md#require-the-same-preview-before-writing).
   Never confirm a version on the user's behalf or apply to an unknown
   OpenCode reader case.
4. MCP is optional. If requested, print a [configuration preview](mcp.md).
   Do not modify account, credentials, or shared host configuration for
   the user. Discovery and tool invocation are separate tests.

## Read the plan as JSON

The preview command already emits machine-readable JSON. Read `applied`,
`requires_confirmation`, `blocked`, `files`, and `plan_sha256` when an
unblocked preview requested it. With `--show-content`, read `templates`.
Check the process exit code too. A blocked or partial plan is not a
successful install. A successful preview is not proof
of host discovery, model access, or policy enforcement.

Files can change between preview and apply. The optional fingerprint stops a
changed plan but is not a signature or a lock. Keep the checkout idle and
trusted. See [repair and uninstall](adapters.md#repair-upgrade-and-removal)
before changing an existing installation.
