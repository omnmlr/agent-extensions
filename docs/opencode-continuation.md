# Continue a saved task in OpenCode

Use an existing, approved OpenCode v2 session to do the work while Agent
Extensions keeps the durable objective and review state. This is an
operator-mediated continuation, not an OpenCode launcher or native session
migration. The local steps need no model access. Sending the selected brief
or asking OpenCode to continue is a separate operator decision.

## Prepare the continuation locally

Run from the original project with the original state directory. Substitute
the installed console command, task ID, and an existing private scratch
directory outside any repository. Use new filenames and choose the selectors
from the actual preview, not from a previous task.

```sh
TASK=REPLACE_WITH_TASK_ID
STATE=/absolute/path/to/original-state
STAGE=/absolute/path/to/private-scratch

agent-extensions --state-dir "$STATE" runtime status "$TASK"
agent-extensions --state-dir "$STATE" runtime handoff "$TASK" "$STAGE/task.json"
agent-extensions handoff-brief plan "$STAGE/task.json" \
  --project parcel --recipient opencode --include objective
```

This example projects only the objective. If the receiving session needs
another field, explicitly export and review it, such as an assignment label
with `runtime handoff --include-job JOB`. Nothing requires exporting a
checkpoint, credentials, session data, or the full conversation.

Copy the two digests from the same approved preview. Prepare, then verify the
one file named in the receipt:

```sh
BRIEF_SHA=REPLACE_WITH_REVIEWED_BRIEF_SHA256
SOURCE_SHA=REPLACE_WITH_REVIEWED_SOURCE_SHA256

agent-extensions handoff-brief prepare "$STAGE/task.json" \
  --project parcel --recipient opencode --include objective \
  --work-dir "$STAGE" --reviewed-digest "$BRIEF_SHA" --source-sha256 "$SOURCE_SHA"
RELATIVE_BRIEF=REPLACE_WITH_RELATIVE_PATH_FROM_PREPARE
agent-extensions handoff-brief verify "$STAGE/$RELATIVE_BRIEF" --sha256 "$BRIEF_SHA"
```

OpenCode's [TUI context picker](https://opencode.ai/docs/cli/tui/#context)
uses `@` to select a file. Attach only the verified brief, or paste only its
reviewed text if the picker cannot reach the private directory. Check the
composed prompt and provider before sending. Do not attach the original
packet, receipts, leases, or entire scratch directory. A brief does not
transfer a native session ID, credentials, or permissions. In [paired web
or desktop clients](https://opencode.ai/docs/cli/web/), the file picker
depends on the server's environment; do not move private files, expose a
server, or change its permissions to make this work.

## Continue and review

If the task is paused and the operator asks to continue, run
`agent-extensions --state-dir "$STATE" runtime resume "$TASK"`. This only
restores eligibility; OpenCode continues in its own operator-approved
session. For a delegated task the operator may use the documented
[claim, submission and review flow](runtime.md#complete-a-handoff).
Keep the lease out of the model context. Submission is not acceptance:
a separate reviewer checks the evidence and records a decision on the exact
attempt before closing.

The installed local flow was exercised without launching OpenCode. Native
discovery remains subject to the [verified client route](adapters.md#flagship-routes-by-client).
Toolkit-managed OpenCode dispatch, automatic reattachment and recovery of a
native OpenCode run are not part of this workflow.
