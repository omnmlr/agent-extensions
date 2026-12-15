# Working on Agent Extensions

Agent Extensions is a local Python CLI and optional stdio MCP integration for
Claude Code, Codex and OpenCode. Start with [the architecture](docs/architecture.md)
and [contribution checks](CONTRIBUTING.md). The CLI implements capabilities;
skills explain their use and do not grant permissions.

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
