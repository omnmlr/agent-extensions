# Agent Extensions

Local tools for developers who want to extend their coding agent without replacing it.

**This is a development snapshot, not a release.** It contains the shared CLI, read-only MCP capability discovery, project memory and explicit handoff, artifact verification, usage import and paired benchmark comparison. Persistence, Collaboration, Perception, and an installer for Claude Code, Codex and OpenCode are in separate development and review; they are not in this branch.

With Python 3.11 or newer:

```sh
python -m pip install .
agent-extensions capabilities
agent-extensions verify examples/evidence/manifest.json --root examples/evidence/output
```

Run the offline tests with `PYTHONPATH=src python -m unittest discover -s tests` (POSIX shells). Model accounts and hosted infrastructure are not required for these tools. Explicitly imported data is local; token input is not model access or billing data. See [Memory](docs/memory.md), [Evidence](docs/evidence.md), and the [research comparison](docs/research/comparison.md).

[MIT](LICENSE)
