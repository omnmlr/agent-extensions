# Working on Agent Extensions

For a user's **Persistence** or **Perception** request, follow the
[agent-assisted starting workflow](docs/agent-assisted-install.md#ask-for-the-outcome)
for their actual client. Use the reviewed installed CLI before changing
host configuration. Only hand data to a model or launch another session
with separate authorization; static discovery is not execution support.

Agent Extensions is a local Python CLI with optional project skills and
stdio MCP. The common CLI can be used by approved agent environments;
the installer handles project skills for Claude Code, Codex, OpenCode and
Antigravity. It does not manage Antigravity profile settings or MCP. Start with [the architecture](docs/architecture.md) and
[contribution checks](CONTRIBUTING.md). Skills explain capabilities and
do not grant permissions.

- Work in a reviewed checkout. Before adding a host integration, separate
  file discovery, actual tool connection, model use and permission approval.
- Make a focused change with a regression test. Use synthetic inputs and
  temporary state. Keep private prompts, logs, keys, screenshots and generated
  artifacts out of Git. Test ordinary failures without using real accounts.
- Preserve JSON meanings and exit codes. Do not claim a successful result
  from missing data, a model's statement or an unverified artifact.
- When adding a packaged module or fixture, update the explicit inventories
  in `scripts/check_wheel.py`. Run its detached offline suite with the pinned
  build backend. Claim real-media coverage only if `--require-media` passes.
- Do not install integrations in someone's profile, start a background service,
  contact a provider or publish packages as a side effect of testing. Follow
  [SECURITY.md](SECURITY.md) for private reports.

Development commits are not an official release. Package publication requires
separate approval.
