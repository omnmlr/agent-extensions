# Let Claude Code continue a goal; verify the result separately

Use Claude Code’s own [goal mode](https://code.claude.com/docs/en/goal)
for continuation and Agent Extensions for a local acceptance check.
This workflow does not launch Claude from Agent Extensions, automate an
approval, change permission modes, or start another agent.

## Agree on the task and the stop condition

Start in an eligible, already-authorized interactive Claude Code session
with the intended checkout. Use the [approved project skill](agent-assisted-install.md#choose-the-route-for-your-client)
if the client exposes it, or use the installed CLI in that session. Check
that the session can read the intended files, and keep any needed resumable
state in an approved location that will still exist on return. A temporary
cloud session does not inherit your local files or virtual environment.

1. Pick a narrow objective such as “Fix duplicate rows in the import report.”
   Agree on a trusted regression check and expected result **before** the run.
   Keep the grading inputs and any independent test or measurement outside
   the producer’s write permissions. A worktree alone does not isolate them.
2. If the host offers `/goal` and its usage is approved, set a checkable
   condition. Optionally preview the host-specific strategy from the installed
   CLI with `host-goal --host claude-code --confirmed-goal-available
   --scope local-ui-fix --profile slower --until YOUR_ISO_UTC_CUTOFF`.
   Review the strategy and use the host command in the existing session;
   the preview does not start a goal. For example: `/goal Fix duplicate import rows, run the agreed
   regression test, then stop and summarize the changed files for review.`
   Stop on a permissions blocker rather than editing settings or disabling
   hooks. The example condition is not a time or billing cap.
3. When Claude stops, run the trusted test separately and verify its
   resulting artifact. If verification fails, share only approved failure
   details and explicitly ask Claude to correct the issue in the existing
   session. Do not accept completion on a goal evaluator’s statement alone.
   If work is interrupted, retain the saved objective and reviewer notes
   using a [reviewed handoff](handoff-brief.md); this does not revive a
   native session. Use the client’s supported resume controls when available.

Claude can evaluate its own goal. That evaluation can consume usage and
is not independent verification. The strategy guides work allocation; Agent Extensions does not alter Claude’s
model speed, session lifetime or scheduling policy in this workflow.

## Try the independent gate without launching Claude

Use a fresh local scratch directory and the absolute path of Python from
your reviewed Agent Extensions install. This synthetic report does not
represent a real regression test. In a real review the verifier receives
output from the independent test, not measurements authored by the agent.

```sh
mkdir artifacts
printf '%s\n' '{"schema":"ae.verify.v1","checks":[{"id":"no-duplicates","file":"report.json","at":["duplicate_rows"],"equals":0}]}' > acceptance.json
PIN=$("$AE_PY" -I -c 'from pathlib import Path; from hashlib import sha256; print(sha256(Path("acceptance.json").read_bytes()).hexdigest())')
printf '%s\n' '{"claimed_complete":true,"duplicate_rows":2}' > artifacts/report.json
"$AE_PY" -I -m agent_extensions verify acceptance.json --root artifacts --pin "$PIN"
# Exit 1: the claimed completion did not satisfy the condition.
printf '%s\n' '{"claimed_complete":true,"duplicate_rows":0}' > artifacts/report.json
"$AE_PY" -I -m agent_extensions verify acceptance.json --root artifacts --pin "$PIN"
# Exit 0: the corrected fixture satisfied the same reviewed condition.
```

Run the verifier anew after a correction. Optional
[MCP hash verification](mcp-verification.md) reports a startup snapshot,
not a fresh reread on each call; default MCP discovery cannot grade outputs.
This local gate can be exercised offline. Native goal invocation, permission
enforcement and cloud recovery still need separate live checks.
