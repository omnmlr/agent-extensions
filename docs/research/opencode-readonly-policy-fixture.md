# OpenCode launcher-owned policy fixture

This optional continuation of the [reviewed handoff experiment](opencode-reviewed-handoff-fixture.md)
examines policy provenance on the exact OpenCode v2.5.1 Linux x64 binary.
It is not an installed launcher, approved external daemon, or guarantee
about ordinary user checkouts.

```sh
python -I benchmarks/opencode_v251_policy_probe.py --immutable-policy /path/to/opencode
python -I benchmarks/opencode_v251_policy_probe.py --immutable-policy-collision /path/to/opencode
```

Use the same pre-staged official hash-pinned binary and supported disposable
Linux user/network namespace. The harness never installs or downloads it.
The existing loopback-only route check, private PID/filesystem view,
and scrubbed environment are unchanged.

**Positive control:** The launcher generates one XDG configuration and
mounts its entire config root read-only. The fixed local fixture port
exists only inside the disposable network namespace. The fixture checks
the mount flag and exact config bytes, then asks the native process for its
loaded sources and effective Build rules. Unexpected sources/rule tail
refuse before the scripted turn. The original allowed-read and denied
private/outside read controls are then observed in the real native tool,
not inferred from a policy file alone.

**Negative control:** A second isolated case introduces only a benign
competing `.opencode/opencode.jsonc` in the synthetic checkout. The same
pre-launch project-config gate refuses it before a native process or the
scripted backend starts. No repository settings are evaluated and no
broader config discovery is permitted. The in-namespace gate separately
checks the actual mounted worktree and its synthetic root.

The result does not qualify arbitrary parent directories, operator profiles,
other OpenCode versions, prompts/instructions, plugins, MCP, other tools,
or legitimate account use. A production launcher must separately establish
the actual immutable admission scope and policy of the project it opens.
