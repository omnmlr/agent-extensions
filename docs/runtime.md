# Durable tasks and local collaboration

The separate [Linux background checker](background-checks.md) has its own
private project state. The foreground tasks and controls below do not
operate on that state.

Keep one objective, its checks, worker submissions and review decisions across
terminal sessions. Ordinary queue dispatch runs local strict-JSON and SHA-256
checks, not assignment text. A person or trusted agent session can claim an
assignment for human or independent review. An explicit foreground
[Codex native run](#continue-an-objective-with-codex) is also available. To
send one assigned worker a reviewed brief from a distinct worktree, use
[opt-in native assignment dispatch](collaboration-worker.md).

## Start with one file

Run from your project directory. Use the same directory and private state path
for each session. These commands assume an installed toolkit; to exercise this
package alone, replace `agent-extensions` with `python -m agent_extensions.runtime`.
The second `runtime` (the command group) stays in place.

```sh
# POSIX shell. Keep state outside the working tree.
rt() { agent-extensions --state-dir "$HOME/.agent-extensions" runtime "$@"; }
rt persist "Check the generated JSON manifest and review its contents"
# Copy the task_id from the JSON response:
task=PASTE_TASK_ID_HERE
rt check "$task" manifest.json --valid-json
rt delegate "$task" "Compare entries against the release checklist" --worker analyst --after 1
rt run "$task"
rt status "$task"
```

Replace `manifest.json` with a real file. A check returning `blocked` records a
reason without quoting the file. Fix the file, run `rt retry "$task" 1` and then
`rt run "$task"`. To verify a known artifact instead, use
`rt check "$task" file.bin --sha256 "$EXPECTED_HEX_DIGEST"`. Supply the expected
digest from a trusted source. A matching digest **does not** establish that the
source is trustworthy.

## Complete a handoff

Only after job 1 passes can the assigned worker take job 2. In your private
operator terminal, inspect the intended job and recheck file prerequisites
before claiming. Do not rely on the status command's exit alone; resolve any
stale evidence. Use status to read task notes and accepted context locally,
not as a shareable assignment.

```sh
job=2
rt status "$task" --verify-files
```

For a separate agent, review and copy only the necessary assignment/context,
or use a [reviewed handoff brief](handoff-brief.md) if an attachment is useful.
Approve the recipient and exact contents before transferring it. Preparing or
verifying a brief does not authorize sharing it.
Do not share the full status, a claim, or a claim with just its lease removed:
objectives, notes and prerequisite results may still be private. The transfer
does not claim the job or give the recipient any local authority.

To carry an existing task to another client without retyping its objective,
use the same project directory and runtime state that own the task. In a
private terminal, export a new file outside the repository:

```sh
umask 077
scratch=$(mktemp -d)
rt handoff "$task" "$scratch/task.json" --include-checkpoint --include-job "$job"
agent-extensions handoff preview "$scratch/task.json"
```

By default only the saved objective is included. Omit `--include-checkpoint`
if no checkpoint exists or it should stay private. Repeat `--include-job` for
the exact assignment labels you want, not file-check jobs. The export only
records each selected assignment's saved state; it is not fresh verification
or evidence that the task is ready to close. Lease, native session, full
status, worker notes, results and review feedback are excluded. You may
supply an already reviewed Git revision with `--revision`; no repository
files are read or attached. Use the [brief plan and recipient-specific
startup](handoff-brief.md) to select and review the exact content for the next
client. Nothing here launches or contacts a client.

If the next client also needs a project decision, select its current local
Memory ID explicitly when exporting the task:

```sh
rt handoff "$task" "$scratch/task-with-decision.json" \
  --include-checkpoint --memory-project parcel-demo --include-memory-record "$decision_id"
```

Use the Memory label and IDs you reviewed with `recall --project parcel-demo`.
Repeat `--include-memory-record` for only the required records. Superseded or
imported records cannot be selected. The snapshot includes the selected
records' text, kind and tags, not their local IDs or Memory project label.
Runtime and Memory are read separately, not updated or synchronized. Preview
the complete snapshot and select only intended fields such as `records:1`
when preparing the [receiver's draft](handoff-brief.md). Do not share the
plaintext snapshot merely because it passed validation.

The portable format refuses text outside its size or safety limits instead of
truncating it; use a separately reviewed manual summary if needed.

If you are the operator submitting a result, claim from a dedicated **Bash**
terminal, not a client tool conversation or logged session. Keep tracing off
until the claim is cleared. The check below shows only the two selected fields
locally, and keeps no claim variable on a failed or unexpected claim.

```bash
set +x
set +a
unset claim
if claim=$(rt claim "$task" analyst); then
    builtin printf '%s' "$claim" | python3 -I -c '
import json, sys
row = json.load(sys.stdin)
if row.get("claimed") is not True or row.get("job_id") != int(sys.argv[1]):
    raise SystemExit("Expected job was not claimed. Inspect private runtime status.")
print(json.dumps({"job_id": row["job_id"], "label": row["label"]}))
' "$job" || unset claim
else
    unset claim
fi
```

If you did not claim the expected job, stop and inspect private status. A
different job may have been claimed and its lease may need to expire; do not
pause the whole task just to clear one lease while others are working.
The raw claim stays in this shell and in private stdin, never in a command
argument, exported variable, file or shared terminal output.

After doing the work, inspect the actual evidence yourself. Only then enter
your own reviewed result in the same terminal; a blank input skips submission.
Do not include credentials or private context: that summary is passed as a
command argument and stored in the local task.
If you abandon the attempt, clear the claim with `unset claim`.

```bash
if [[ -n ${claim-} ]] &&
   read -r -p "Reviewed result summary (blank to skip): " reviewed_result &&
   [[ -n "$reviewed_result" ]]; then
    if builtin printf '%s' "$claim" | rt submit "$task" "$job" "$reviewed_result"; then
        unset claim
    fi
fi
unset reviewed_result
```

After pause, stop or expiry, don't reuse the old claim. An earlier brief may
still verify as the same bytes even after the lease is revoked. Inspect current
status, recover or resume only if appropriate, and claim again before
submitting. In a separate trusted review session use
`rt review TASK JOB ATTEMPT REVIEWER FINDINGS --accept` after inspecting the
actual result and attempt, or `--reject` to request correction. A submission is
not approval; close the task only after explicit sign-off.

Worker names are cooperative local labels, not authenticated
people, models or authorization boundaries. It rejects self-review by the same
case-insensitive label and rejects stale attempts. It cannot prove the reviewer
is independent or the review is accurate. A rejected assignment returns to the
queue with feedback. A pending job's `review_scope: last_rejection` is not a
review of a later submission. The next claim includes the objective, the latest notes
and up to 4,096 characters of accepted prerequisite results in total. Omitted
entries are marked; inspect `status` to retrieve their full text. Treat all job
text as untrusted data, not new permissions or shell commands.

### Start an independent review of an exact submitted artifact

A native worker receipts a captured artifact with its attempt number and
SHA-256. A separate reviewer can examine that submission while it is still
`submitted`, without waiting on the ordinary `--after` rule, which still
requires acceptance. Create a separate named assignment with no
`--after` dependency on the unaccepted submission. Put an exact reviewed
copy of the selected artifact into a different linked reviewer worktree
and review its ordinary Codex brief and readable environment. Then add
these flags to the reviewed `dispatch --claim-selected` command:

```sh
--review-submission "$SOURCE_JOB:$ATTEMPT:$SHA256" \
--review-input submitted.py --review-epoch "$EPOCH"
```

Use the task epoch from `runtime status` and pin the reviewer's distinct
output filename with `--artifact`, for example `findings.txt`. The worker
and worktree must differ from the implementation submission. Only native
results captured with a stored digest qualify; a manual JSON result or a
legacy row without a digest cannot become a native review source. Duplicate
admission for the same source attempt, stale epoch, or changed submission
is refused. The review artifact is itself only a submission. It does not
apply a verdict to the source, and it is not recursively eligible as a
source for this workflow. The operator still checks its evidence and
records an explicit review decision. This reviews the selected artifact
only, not the rest of the implementation checkout or a full Git diff.
A started review is not automatically retried; review manually if it
cannot finish. The copy is pinned before and after execution, not a
guarantee of what a worker read. Names and worktrees are not identities
or read sandboxes.

### Carry approved rejection feedback into one correction

After an operator explicitly requests changes with `runtime review`, run
`runtime review-feedback TASK JOB` in the task's own project to preview only
the current named assignment's fresh feedback. Review that exact text before
using its digest with `--feedback-sha256 "$APPROVED_SHA256"` on the ordinary
`dispatch --claim-selected` for the requeued assignment. The separately
reviewed worker brief, worktree and readable-environment acknowledgment
still apply. This opts into disclosing the quoted feedback to the existing
native client. It may be retained by its provider. Ordinary dispatch without
that flag does not attach feedback.

The digest binds this rejected attempt, reviewer, task epoch and exact
latest job event. Pausing and resuming requires a new preview; an intervening
claim/recovery cannot replay the old rejection. The same pin cannot be used
for a different job, an independent review launch or an already admitted
correction. Feedback is untrusted context, not permission, and receives the
same text screening as a portable note. If it cannot be previewed because
it is stale or not transferable, use a separately reviewed brief instead.
The corrected output still requires a new independent review.

### Give one reviewed Perception frame to a fresh Codex turn

Inspect the chosen PNG and its exact SHA-256 first. For one explicit foreground
turn on a fresh native session, add `--max-turns 1` and
`--image /absolute/path/to/selected.png --image-sha256 "$REVIEWED_SHA256" --allow-image-upload`
to the ordinary reviewed `agent-run` invocation, with its existing `--allow-agent`
and independent acceptance criteria. Use a trusted, disposable host and only
attachment bytes you are authorized to disclose. The native client or provider
can receive and retain the exact PNG, including embedded metadata and pixels;
review or sanitize those bytes before pinning. This does not send the full pack.

The runner verifies and stages one ordinary pinned PNG outside the worktree,
rejects links, and bounds file size to 8 MiB, each dimension to 4,096 and area to
8 million pixels. The header check does not make arbitrary media safe. The
attachment is neither staged in the worktree nor added to later invocations by
the toolkit; a normal resume can still use the native session's prior context.
The private staging path is not a security boundary against other processes
running as the same user; use a trusted isolated host.
Image-bearing resumes and detached runs are not supported. Normal supervisor
cleanup removes the local staging file; an abrupt supervisor kill can leave
private scratch bytes until the operator inspects their state directory.

### Control and recovery

| Operation | Effect |
| --- | --- |
| `runtime checkpoint TASK NOTE` | Save a task-level progress note. No job lease needed. |
| `runtime status [--before TASK]` | List 50 local project tasks. Pass the last page's `next_before` to see older ones. |
| `runtime status TASK --verify-files` | Re-read accepted file hashes before reporting readiness. |
| `runtime recheck TASK JOB` | Requeue a previously accepted file check and all its dependants. Revokes affected leases and submissions. |
| `runtime events TASK [--since ID]` | Read the next 100 recorded events, in transaction order. |
| `runtime schedule TASK --after 60` | Defer new claims for 60 seconds; existing leases stay active. |
| `runtime run TASK --wait-seconds 60` | Wait in the foreground for scheduled checks, then drain eligible checks. No recurring task or system service is installed. |
| `runtime pause TASK` | Revoke running leases and return their jobs to the queue. |
| `runtime resume TASK` | Restore eligibility. Invoke `run` or `claim` to take more work. |
| `runtime recover TASK` | Requeue expired claims. `run` and `claim` also do this. |
| `runtime retry TASK JOB` | Explicitly release a blocked job after investigation. |
| `runtime stop TASK` | Permanently cancel unfinished jobs; keep accepted results and history. |
| `runtime close TASK DECISION` | Record explicit sign-off after at least one job and no outstanding jobs. |

The default assignment lease is 15 minutes. A **new** job checkpoint renews it.
An interrupted file check has a lease of at most 30 seconds. On restart, reopen
the same project and state directory, inspect `status`, and use `run` or
`claim` after expiry. An unexpired lease is never stolen. Three lease
expirations block the job for inspection. The event log retains prior attempts.
A lost token cannot submit a result; if necessary pause, inspect and resume
the task to revoke all its leases. Pause and stop cannot kill an external
worker. Check for prior effects before retrying anything non-idempotent.

If SQLite reports storage contention, exit 2 and a JSON diagnostic name the phase
(e.g. beginning a transaction versus committing it), [SQLite's result code](https://www.sqlite.org/rescode.html),
and elapsed time in that phase. Its transaction outcome describes only the
failed transaction, not the whole command: earlier accepted work can remain.
Inspect status before retrying and use normal recovery after lease expiry;
the diagnostic does not extend, revoke, mark accepted or replay a lease.

A zero exit from `run` means the dispatch call had no adverse result, **not**
that the task is complete. Check `job_counts`, `exit_reason`, `ready_to_close`
and `status`. Exit 1 indicates stale evidence, a blocked job or interruption; 2 indicates
invalid input or a runtime error. A task may have no eligible file checks while
waiting for a human, agent, review, scheduled start or another runner.

### Diagnose more than one waiting condition

A task can be scheduled, have a blocked file check, and await a manual review
at the same time. `run.exit_reason` describes that dispatch call, and a worker's
receipt describes its selected jobs. Neither identifies every task blocker.

1. Read `runtime status TASK` locally. Check task and worker states, then
   review jobs marked `submitted` or `blocked` and the prerequisite IDs under
   `depends_on`. A queued job with accepted prerequisites is not necessarily
   dispatchable while scheduling, capacity or worker selection still gates it.
2. Use `runtime events TASK` if you need the order of changes. An expired lease
   is not proof the original process exited. Check for earlier effects before
   retrying or explicitly resuming work.
3. Before relying on an accepted file or closing the task, use
   `runtime status TASK --verify-files` and inspect `ready_to_close`. An
   ordinary status read does not inspect the current file bytes.

### What Ctrl+C interrupts

- **`runtime run`:** Ctrl+C during dispatch, including a scheduled wait or
  final verification, requests a task-wide pause if the run's starting epoch
  is still current. A recorded pause invalidates all live job claims, including
  other workers' manual assignments, and puts those jobs back in the queue. The
  command can exit 130 without JSON. Run `runtime status TASK` in the same
  project and state directory; do not infer a pause from 130 alone. Inspect
  prior effects before an explicit resume. A revoked claim needs a fresh
  claim before it can submit a result.
- **`runtime worker`:** Prefer this when interrupting just the selected file
  checker should leave manual assignments alone. It normally returns an
  `interrupted` receipt for that worker.
- **`runtime background wait`:** [Only the observer stops](background-checks.md#optional-foreground-wait).
  The background worker is not cancelled. Inspect the saved receipt; use a
  deliberate same-scope `pause` or `stop` to revoke background work.

### Wait for a selected set of checks

Choose `worker` **instead of** `run` when the work should wait for a scheduled
start, a manual prerequisite, or both. Review `status` before naming the jobs.
For example, with job 1 queued in the first example:

```sh
rt schedule "$task" --after 10
rt worker "$task" --job 1 --max-seconds 60
rt status "$task" --verify-files
```

This foreground process holds one revocable lease per task. It never launches
model sessions, downloads, arbitrary commands, shell scripts or assignments.
Repeat `--job` for each **existing** JSON or SHA-256 check to authorize.
Pending file prerequisites must be selected explicitly. A person can still
claim, submit and review a required manual assignment from another session.
Nothing queued later expands the selection. The worker skips previously
accepted checks; it does **not** re-read them or sign off on task completion.

During execution inspect `runtime status TASK` from a second terminal:
`worker` records the generation, selected IDs, lease expiry, deadline and
whether it is `waiting` (schedule, pacing, capacity or dependencies),
`working`, `expired`, `clock_uncertain` or `exited`. The worker prints one JSON
result on exit.
`run` will not claim checks while a worker holds the task.

| Exit | Interpretation |
| --- | --- |
| 0 | `drained` or `already_accepted`: selected jobs passed historically, not necessarily the whole task. |
| 1 | Deadline reached, check blocked, generation revoked, lease lost or detected clock rollback. Inspect status and events. |
| 2 | Invalid selection, another active worker, storage failure or invalid input. |
| 130 | Ctrl+C. End this worker and requeue its unfinished checks. Other workers' manual assignments stay active. |

A file check can lose its lease without a user interrupt. The worker reports
a more specific control reason when one is available, otherwise
`lease_lost` with exit 1. A check row marked `interrupted` only means that
its result was not accepted.

The required budget is 1–86,400 seconds. The worker checks both elapsed time
and an absolute deadline, renews a lease of at most five seconds and refuses
late results. The budget bounds dispatch and result acceptance, not a blocked
OS read or process cleanup. Changes to wall time may cause early expiry or
delay recovery. When the wall clock is earlier than an active worker's last
recorded heartbeat, status reports `clock_uncertain`/`clock_moved_backward`.
Once a running worker observes this rollback, its generation stops accepting
results even if the clock recovers before the next poll. Reading status alone
does not cancel the worker or expire an unattended lease. Inspect status and the
host clock before manually restarting. This is a
detectable rollback check, not proof of stable time: forward jumps, rollback
within the heartbeat interval, and manual assignment leases remain on wall
time. `pause` or `stop` revokes the whole task. To change selected work, pause,
inspect, resume and explicitly start a new worker.

After a crash, inspect `status`; wait for expiry before restarting with the
same IDs and a **newly authorized** budget. Repeated lease loss can block
a job for inspection. Ctrl+C is not a request to restart. No detached service,
automatic reboot recovery or provider invocation is installed. The database
survives process exit; a foreground command can end when its terminal closes.
[Portable supervision design](runtime-supervision.md) explains these boundaries.

### Evidence freshness

An accepted check is a historical record. Ordinary `status TASK` does not read
artifacts: when only file revalidation remains it returns
`readiness: verification_required` and `ready_to_close: false`. A completed
`run`, `status TASK --verify-files` and `close` re-read accepted files
once the task is otherwise eligible. Explicit `status TASK --verify-files`
also checks accepted files on unfinished active tasks, listing `verified_checks`
and `stale_checks` without declaring the task ready. Use this preflight before a
dependent assignment: `claim` transfers stored results, not a fresh digest
check. Neither ordinary task-list nor single-task status reads any artifact.
Changed bytes (even different valid JSON of
the same length), missing files, unreadable files or a migrated pre-digest pass
invalidate sign-off. Inspect `stale_checks`, then run `recheck TASK JOB` for
each affected root, followed by `run TASK` and any required new reviews.
For a failed job that never passed, use `retry` instead.

Rechecking revokes only the specified accepted file job and the transitive
jobs that relied on it. Independent siblings retain their results or leases.
Prior submissions, notes and review decisions remain in the event log.
Digests are kept in the local database, not printed as normal status output.
This is a point-in-time comparison, not a filesystem-wide atomic snapshot:
hold the workspace stable for verification and sign-off. The runtime detects
task revisions during revalidation, but cannot prevent writes after an individual
file is read. A completed task records what was accepted then, not a guarantee
about subsequent file versions.

### Dispatch profiles

`runtime profile TASK slower|normal|faster` affects new dispatches on that task,
including manual claims. Switching to a smaller cap does not revoke existing work.

| Profile | Maximum simultaneous leases | Minimum time between starts |
| --- | ---: | ---: |
| slower | 1 | 2 seconds |
| normal | 2 | 250 ms |
| faster | 4 | No deliberate delay |

The limits are enforced at claim time across processes. They change work
scheduling, not model inference, reasoning, quota or token price. Faster
dispatch is not a promise of faster completion. See
[the local benchmark](../benchmarks/runtime_profiles.py). It runs the same
four 4 MiB SHA-256 checks as independent jobs or a strict prerequisite chain.
Five paired rounds rotate the methods and alternate the graph order. Each
queue run includes a final freshness reread; both direct controls use the same
file checker but no SQLite, graph enforcement, or leases. The two-pass control
matches the number of file checks; the one-pass control does not. Timers
exclude setup, enqueue, trace readout and a separate `close` operation. The
report includes per-trial timing, peak outstanding job leases, dispatch
offsets and gaps, the exact matched SHA-256 outputs and read counts. A lease
cap is not a promise of simultaneous execution or a speedup.

```sh
PYTHONPATH=src python benchmarks/runtime_profiles.py
PYTHONPATH=src python -m unittest discover -s tests -p test_runtime.py -k live_faster_to_slower
```

Example: Linux x86-64, Python 3.12.16, SQLite 3.55.0, five paired rounds.
Numbers are median wall time in milliseconds. Across 50 runs all 200 primary
checks agreed; the 30 queued runs each rechecked all four files, with no stale
result. The 10 direct two-pass runs also reread all four files.

| Mode | Independent | Chain | Peak outstanding leases observed (independent / chain) |
| --- | ---: | ---: | --- |
| Direct one pass | 10.080 | 10.338 | Not applicable |
| Direct two passes | 19.539 | 19.215 | Not applicable |
| Slower | 6,025.879 | 6,028.298 | 1 / 1 |
| Normal | 775.321 | 775.375 | 1 / 1 |
| Faster | 47.334 | 48.015 | 2–4 / 1 |

Normal's 250 ms spacing and slower's 2 s spacing dominated these small
checks. Faster admitted several independent jobs but only one chain job at
a time. The median within-pair faster chain difference was **+0.040 ms**;
individual differences went both ways. This does not establish a reliable
parallel speedup. The comparison is descriptive, using cached synthetic
files; it says nothing about AI quality, inference speed, token consumption,
provider cost or performance on another machine.

The [first run](../benchmarks/results/runtime-profiles-linux-2026-12-15/first.json)
and [independent reproduction](../benchmarks/results/runtime-profiles-linux-2026-12-15/reproduction.json)
include all trials. Every accepted output agreed in both runs. The reproduction
saw a +7.231 ms median faster chain difference instead of +0.040 ms, reinforcing
that the measured difference is workload- and host-specific. Queue and direct
timings also differ in guards and event tracking, not just scheduling.

To measure several separately launched CLI processes against one private task,
run the [collaboration fixture](../benchmarks/collaboration_processes.py) with
the Python from a reviewed installed wheel:

```sh
python -I -B benchmarks/collaboration_processes.py --pairs 5
```

Each trial submits eight synthetic assignments and reviews their saved values
before running a dependent file check. The fixture compares one-at-a-time vs.
up to four simultaneous CLI processes, both using the same `faster` task
profile. It verifies that the queue refuses extra simultaneous claims, that a
submitter label cannot approve its own result, and that partial review neither
dispatches the dependent file check nor permits closing the task. Every accepted
job must finish on its first attempt. The benchmark does not print lease data.

In five matched pairs on Linux (Python 3.12.16, SQLite 3.55.0), the median was
2.90 seconds with one caller at a time and 1.43 seconds with up to four. All ten
trials reached the same accepted result. See the [raw five-pair result](../benchmarks/results/collaboration-processes-linux-2026-12-15/first.json).
An independent repetition observed 2.94 and 1.47 seconds in one pair. This is
local process startup and coordination, not model inference, provider
throughput, or proof of reviewer identity. Measure your own machine.

The switch regression holds four real, guarded local file checks with live
leases at a read gate and keeps two additional checks queued. A disposable
SQLite task switches to slower half a second after the last faster
admission on an injected clock. The first four leases are neither expired
nor revoked, and each can accept its original result. One remaining
lease still blocks admission at slower capacity; once it finishes, pacing
blocks admission until 2 seconds since the last dispatch. The two new jobs
are admitted at 2 and 4 seconds. The sixth is refused even after the spacing
window elapses until the fifth releases the single slot. All six finish on
attempt one with the expected result and digest and pass the final freshness reread. This tests
the admission order, not the host clock or operating-system scheduling.

### Safety and durability boundaries

- Single trusted OS user, trusted local state parent and stable local workspace.
  No network mounts, project-provided code, arbitrary commands, paid API calls,
  automatic Git commits, telemetry, or automatic credential discovery.
- State lives in `STATE_DIR/runtime/<hash-of-canonical-project-path>.sqlite3`.
  Different project roots, including worktrees and subdirectories, get different
  queues. Renaming or moving a project does not migrate its tasks. The directory
  and file must be private on POSIX. Use trusted, stable local roots and
  ancestors. Explicit UNC or Windows device prefixes are rejected for project
  and state roots. State and managed items must not be links or reparse points.
  The Windows preflight also checks visible ancestors. This does not prove
  physical locality, detect every mount or mapped drive, or protect against
  a concurrent path swap. On Windows, choose a private ACL yourself.
- Plaintext local database and shell arguments: **never** include secrets,
  private conversations or environment dumps in objectives, notes, labels,
  file paths or results. Lease tokens reach the CLI through stdin, not arguments;
  only a hash is persisted. The claim response itself is sensitive.
- The runtime checks ordinary, relative, non-hidden files without links. SHA-256
  is limited to 256 MiB. JSON is limited to 1 MiB, UTF-8, distinct keys, finite
  numbers and at most 128 nested containers. No JSON Schema or semantic validation.
  POSIX uses no-follow directory-relative opens where available. The portable
  fallback inspects components and requires stable directories. This is not an
  isolation boundary against hostile same-user processes.
- Up to 256 jobs per task; dependencies reference earlier jobs from that task
  and must be accepted. One worker claim and each update occupy a short
  [SQLite immediate transaction](https://www.sqlite.org/lang_transaction.html).
  Work runs outside it. A fresh token fences each attempt. A generation change
  fences old dispatchers even when pause and resume occur in quick succession.
  Enforced **at most one accepted result**, not exactly-once external effects.
- Expiry and due times use the host wall clock. Check the clock after a jump;
  a jump can advance or delay eligibility. A running dispatch waits on a
  monotonic timeout. Local checks poll for cancellation during large reads and
  revalidate the lease before committing. An OS-level blocked read may still
  delay process exit. See [the interruption scopes](#what-ctrlc-interrupts)
  before running checks alongside manual assignments.
- No restart service: the database survives process exit; computation requires
  a foreground command or your separately authorized supervisor. Process-level
  tests exercise abrupt exit with a controlled clock, not physical power loss.
  State, event history and other user files are not deleted by `stop`.

## Continue an objective with Codex

Use the installed CLI from a dedicated, reviewed Git worktree. This is an
**opt-in, foreground Linux integration**, with Linux executable-fixture
coverage. It requires a locally installed, compatible Codex CLI with an
already authorized local session and a trusted, clean Codex profile. This first slice refuses local
system-managed Codex configurations and project/user exec rules rather
than skipping existing policy. It is
not a sign-in flow, credential broker, or official assurance that any
account plan permits a particular workload.

Attach an independent criterion using an expected SHA-256 digest from a
separate trusted source. An existing known-output acceptance fixture is one
example. Do not ask the agent to produce the expected digest itself. A
passing digest is evidence for that exact artifact only, not that arbitrary
requirements or tests passed. Run code review and consented test execution
separately before relying on changes.

```sh
# The state directory and Codex installation must be outside the worktree.
rt persist "Implement the normalization script and produce the approved data fixture"
task=PASTE_TASK_ID_HERE
rt check "$task" generated/result.json --sha256 "$TRUSTED_EXPECTED_DIGEST"
rt agent-run "$task" --codex /absolute/path/to/codex --allow-agent \
  --require-check 1 --max-turns 3 --max-seconds 900
rt agent-status "$task"
```

For structured outputs whose bytes do not have to match exactly, use an
operator-reviewed [`ae.verify.v1` manifest](evidence.md) instead of
`--require-check`, or combine both to require both. For example, save this
outside the writable worktree in a trusted, operator-controlled directory:

```json
{"schema":"ae.verify.v1","checks":[{"id":"bounded-score","file":"result.json","at":["score"],"number_range":{"min":70,"max":100}}]}
```

Compute the digest independently from those reviewed bytes. Create a fresh
task for this example, with the output filename and directions the agent
needs in the objective. Choose either Manifest-only or Manifest plus exact
SHA job IDs before the first native invocation: even a zero-turn verified
task keeps its original gate set. Pass the same canonical manifest path,
exact digest, and any SHA job IDs on every run:

```sh
rt persist 'Write result.json with a numeric score between 70 and 100.'
task=PASTE_NEW_TASK_ID_HERE
rt agent-run "$task" --codex /absolute/path/to/codex --allow-agent \
  --acceptance-manifest /absolute/operator-owned/acceptance.json \
  --acceptance-sha256 "$TRUSTED_MANIFEST_DIGEST" --max-turns 3 --max-seconds 900
```

The file must be regular and non-linked. Its bounded, validated snapshot is
pinned for one invocation; the next invocation rereads it and refuses a
different path or pin, including removal of the manifest. Finite background
admission can bind the same manifest as described below. The structured receipt reports
an unavailable/missing artifact as unknown, malformed or mismatching data
as failed, and a conforming snapshot as passed. Every structured verdict
describes a historical snapshot. The receipt identifies whether it was read
before the first turn or after a completed turn in that invocation and how
many turns had completed at that point. A timeout, failed process, or
interrupted verification may leave an earlier observation in the receipt;
neither the saved verdict nor the snapshot implies those bytes are still
present. The child receives at most
eight unsatisfied manifest rule IDs and reason codes, not the private
manifest path, expected values, or observed content. Choose shareable IDs.
This is prompt minimization and write separation, not a filesystem read
restriction for a same-user Codex process. Do not rely on the manifest
location to conceal otherwise readable information.
Rules on the same structured artifact share one captured snapshot; different
artifacts and separate SHA job checks are sequential, not a cross-file
transaction. Verify in a quiescent worktree if cross-file consistency matters.
A passing check certifies artifact conformance, not program correctness or
the truth of a statement in the artifact. No candidate commands run as
part of verification.

The configured checks are re-read from the original worktree before a model
call and after each completed turn. Mismatches are fed into the next turn,
without putting the expected digest into the agent prompt or interpreting
model-generated command text as runtime instructions. The agent's completion text never satisfies a gate. The
`verified` result applies to the selected artifacts, not unrelated queue
jobs, and it does not close the task. The ordinary `runtime close` remains a
separate operator action that enforces its own checks and review decisions,
including at least one accepted queue job. A Manifest-only task with no queue
jobs stays active even after a native verification passes.

Run `runtime pause TASK` from a second terminal to interrupt the native
process group and fence the task, or use Ctrl+C to interrupt just this runner.
After a pause, invoke `runtime resume TASK`, then repeat the same explicit
`agent-run` command. It uses the exact session ID if a start event was
saved and refuses a different normalized Codex home. It never picks the most
recent session. The trusted executable path and Codex home are stable operator
boundaries, not authenticated binary or login-content hashes. The profile
path alone does not prove provider account identity. Check local files before
retrying a failed or interrupted turn. A saved ID permits only an explicitly
requested resume of that same session; it does not prove the prior remote
turn ended or that work happened exactly once. If an earlier admission may
have run without a saved ID, foreground execution reports
`recovery_required` without starting a new session, and detached planning
refuses before launch. `agent-status` distinguishes a proven pre-launch
stop from an unobserved admission or a locally observed launched result.
Old no-ID attempts without affirmative nonlaunch evidence are treated
conservatively. Preserve the state and worktree, inspect and checkpoint
manually, and open a separate task only if you intentionally want a new
session. Passing the already-pinned artifact gates can still produce a
zero-turn verification; it is not evidence of native work or completion of
the prior session. Native processes can stop without undoing earlier workspace writes.
Do not rely on the foreground command to supervise an escaped process or
resume automatically after its supervisor is killed. The worktree uses one
advisory writer lock even when native tasks use different state directories;
use separate worktrees for parallel native runs. Other programs and
interactive agents are not enrolled in that lock.

Profiles affect **native turn admissions**: `slower` waits at least 10 seconds
between turns after a turn ends, `normal` 2 seconds, `faster` adds no delay.
One saved session still runs one turn at a time. The wall-clock budget covers
the turn, pacing and gated rereads, with process termination grace and OS I/O
potentially extending command shutdown. Per-turn model usage appears only
when reported by Codex; missing usage is not zero. Agent status distinguishes
turn admissions from confirmed local process launches; a process launch is
not evidence of provider acceptance or live model inference. These profiles do not
change reasoning effort, guarantee token savings, or establish live speedups.

The operator selects an executable outside the worktree. The CLI passes
the objective via stdin rather than argv, requires workspace-write with
approval escalation disabled, excludes shared temporary paths and additional
write roots, leaves tool network access off, disables hooks and plugins and
does not install credentials. API key and arbitrary environment variables
are not forwarded. Local agent instructions and allowed file reads can still
expose information to the authorized provider. Work only with approved data
in a reviewed worktree under a trusted OS user/profile; the adapter is not
an additional sandbox. The toolkit stores local usage and gate receipts,
not raw CLI logs. Native Codex retains its own conversation history.

This uses [Codex noninteractive execution and resumption](https://developers.openai.com/codex/noninteractive/).
Native live inference, exact account limits, macOS and Windows support, additional providers and model throughput are not qualified by this foreground path.

### Stop admitting foreground turns on a local usage observation

An optional `rt agent-run ... --observed-token-ceiling 50000` stops **additional**
turn admissions in the current foreground invocation. The first requested
turn may run before any usage is known. After a completed fresh-session turn,
the supervisor checks the CLI's observed input plus output; cached input and
reasoning output are already subsets and are not added again. At or above the
ceiling it reports `observed_token_ceiling_reached` if the acceptance criteria
are still unmet.

Below the ceiling a further turn can start if the ordinary controls allow
it. After a completed turn with a missing or invalid usage report, or a turn
that reused a saved session, an unverified run stops with
`observed_usage_unqualified`. Turn receipts retain normalized CLI-reported
counters for resumed turns, but never attribute them to this invocation's budget,
because their baseline is unverified. `observed_token_policy` records the
local decision, any qualified fresh report, and the reason for withholding
attribution. The same rule applies when the very first requested turn resumes
an existing session. A verified artifact remains verified even when the
observed policy would decline another turn.

This is **not a model limit, billing cap, or stop-before-spend promise**. A turn
can overshoot before its terminal usage is observed; its CLI report does not
establish all model or account activity. The ceiling does not accumulate
across invocations, set model reasoning, or apply to detached background
plans. Existing default behavior is unchanged when you omit the option.

### Start one reviewed native run in the background (experimental)

Use the same reviewed Linux worktree and clean local Codex profile as above.
Install the toolkit in a trusted virtual environment outside the worktree,
rather than launching from a source import. Ordinary background file-check
plans remain separate and never launch a provider.

```sh
rid=$(python -c 'import uuid; print(uuid.uuid4().hex)')
rt agent-background plan "$task" --receipt-id "$rid" \
  --codex /absolute/path/to/codex --require-check 1 --max-turns 3 --max-seconds 900
# Review the returned plan, which shows the objective, provider home, profile,
# binary fingerprint, pinned standalone checks, and finite budgets.
# Set REVIEWED_PLAN_SHA256 to the plan_sha256 value only after that review.
rt agent-background start "$task" --receipt-id "$rid" \
  --codex /absolute/path/to/codex --require-check 1 --max-turns 3 --max-seconds 900 \
  --confirm-plan "$REVIEWED_PLAN_SHA256"
rt agent-background receipt "$rid"
```

Use the same worktree, state directory, and receipt ID while observing.
`issued` or `admitted` does not mean the artifact passed. A `finished` status
can still report an unverified outcome such as `turn_limit`. Only an outcome
of `verified` means the invocation's artifact snapshot passed. To check the
current files without starting a worker, use `agent-extensions verify` with
the reviewed manifest, the current worktree as `--root`, and the same `--pin`.

For independently pinned structured acceptance, pass
`--acceptance-manifest /absolute/operator-owned/acceptance.json` and
`--acceptance-sha256 "$TRUSTED_MANIFEST_DIGEST"` to **both** plan and start.
A structured manifest can be the only gate, or it can be combined with
standalone SHA-256 jobs, in which case both must pass. The plan digest binds
the canonical external manifest path and exact SHA-256, not any worker
artifact. A fresh plan and proof are required for each invocation. A task
already bound to structured acceptance cannot be resumed with only SHA jobs,
or with a different manifest path or pin.

Planning reads the binary and optionally the external manifest, not
credentials or gate artifacts; it launches nothing. The reviewed digest binds the exact objective, scope,
profile, native session identity (as a digest), time budgets and acceptance
definition. Start uses a single-use receipt and private parent-to-child proof.
The detached supervisor independently reopens and validates the pinned
manifest before any admission, then uses that bounded, validated snapshot
for this invocation. Replacing a manifest after this point cannot change the
approved rules; use pause or stop to revoke an active invocation. The
background receipt preserves that invocation's manifest fingerprint and
historical outcome, not current artifact verification. `agent-status` shows
only the task's latest detailed rule checks. A later invocation replaces
those details, so older background receipts cannot reconstruct them.
The same-user read and sequential artifact caveats above still apply.
The detached supervisor rechecks the approved scope and acquires the same
worktree lock before any native launch. It rechecks the approved executable
and workspace identity before each native subprocess. The selected binary,
interpreter, virtual environment and package must stay outside the worktree;
this does not protect a trusted installation from a hostile same-user process. Separate receipts distinguish
supervisor spawn, admission, native subprocess starts and terminal outcome;
none is evidence that the model provider accepted a request. If a typed
storage contention error interrupts a start after its intent may be committed,
inspect the reported receipt ID rather than trying another launch. The
error's transaction result does not establish whether the worker was admitted. A missing
launch observation is not proof that a child never started.

A fresh foreground session can use `runtime pause TASK` or `runtime stop TASK`.
Changing the task profile, scheduled due time, or approved worktree or
binary identity also interrupts an admitted background run. After pausing, `runtime resume TASK` only makes the task
eligible again. Inspect the old receipt, then generate and confirm a fresh
plan to resume the exact saved native session. The old receipt cannot be
consumed twice; failed provider turns, including quota-like failures, are
never retried automatically.

No daemon, boot service, credential handling or recurring launch is installed.
A supervisor can survive its initiating terminal exiting on ordinary Linux;
it cannot survive machine shutdown, and a killed supervisor does not prove
its separate native child died. A receipt with `terminal_unobserved` means
the recorded supervisor identity disappeared or the machine boot changed
before a terminal outcome was saved. Receipt reads do not validate present
artifact bytes; a saved `verified` outcome describes the historical check.
Inspect the receipt and worktree before resuming if an outcome is unavailable. This prototype does not claim
actual provider inference from executable fixtures.

### Schedule one reviewed background invocation (experimental)

An ordinary `rt schedule "$task" --after 60` only changes the task's
eligibility. To arm one finite native invocation, add `--defer-until-due`
to **both** the reviewed plan and its confirmed start above while the
task is due within the next 120 seconds. The plan pins the exact due
time, task, executable, gate and finite budgets. Otherwise, nothing
starts automatically when the task becomes due.

Use the same receipt ID to inspect the waiting supervisor. A `waiting`
receipt is not an admission and has started zero native subprocesses.
Waiting holds no worktree lock; the selected worker is revalidated
before admission at the due time. Pause or stop the task to prevent
admission; resuming a paused task does not re-arm its old receipt.
Changes to the reviewed task, executable or manifest can cancel the
run. Editing the due time or profile invalidates waiting even if you
restore its prior value. The first native subprocess must be ready
within the five-second due window; a slow pre-check can end the
invocation without a native turn. No catch-up or retry occurs if clocks diverge, the wake is late,
the supervisor is lost, or the machine reboots. `waiting_unobserved`
means the current waiting state could not be confirmed, not a request
to retry; inspect the same receipt and workspace. The run can use
your existing provider allowance after admission. No daemon or
recurring model calls are installed.

### Compare native execution profiles with local evidence

```sh
rt agent-evidence "$task" --limit 120
rt agent-evidence "$faster_task" --against "$slower_task" --limit 120
```

This reads recent sanitized observations for one task, or two tasks in the
same project. The output omits objectives, project paths, task identifiers,
session IDs, provider text and process IDs. The observation window states
how many admissions were included or excluded; old runs without recorded
observations are not reconstructed. It distinguishes a task admission, a
confirmed local CLI process launch, the CLI's reported terminal outcome and
historical artifact verification. Missing evidence is unknown, not failure,
success, or zero usage. Present artifact contents are not checked by this
report.

Compare observed end-to-next-launch gaps separately within an invocation and
across invocations. Only adjacent confirmed launches of the same profile
with a usable monotonic clock on the same Linux boot supply a gap sample.
Cross-invocation samples additionally require a matching, validated Linux
time namespace and monotonic offset. If that domain cannot be validated or
was omitted by an older journal record, the report omits the cross-invocation
gap rather than comparing potentially different clock offsets. Such gaps can
include operator downtime. Duration samples are local turn wall time, including CLI startup and cleanup, not provider
inference latency. Workload, model, host and time of day can all confound a
profile comparison.

Codex documents [usage in `turn.completed`](https://developers.openai.com/codex/noninteractive/#make-output-machine-readable).
Its [JSONL implementation](https://github.com/openai/codex/blob/47deeeb15bb134bf1394be4a2964a23a5581622f/codex-rs/exec/src/event_processor_with_jsonl_output.rs#L691-L708)
derives reported usage from cumulative internal counter deltas. Without an
independently verified baseline for a resumed session on the selected build,
the report retains resumed counters but excludes them from sums and rates.
Fresh-session reported tokens are input plus output; cached input and
reasoning output are breakdowns, not extra tokens. Rates divide those
reported tokens by measured active wall time for fresh-session turns with
usable usage and timing. No missing values are extrapolated and no cost or
provider performance estimate is produced.

Run the synthetic process fixture at the actual profile delays without an
account:

```sh
PYTHONPATH=src AE_PRINT_FIXTURE_PROFILE_RESULTS=1 \
  python -m unittest discover -s tests -p test_runtime_native_evidence.py -k two_profiles
PYTHONPATH=src AE_PRINT_FIXTURE_PROFILE_RESULTS=1 AE_FIXTURE_SLOWER=1 \
  python -m unittest discover -s tests -p test_runtime_native_evidence.py -k two_profiles
```

The executable fixture does two deterministic turns per profile with the
same required artifact. [Two recorded single-pair runs](../benchmarks/results/native-profiles-linux-fixture/observed.json)
show the measured profile gaps and exact reported fixture counts. This tests
real local process pacing, not model tokens or quality. Repeated live trials require a clean compatible Linux
installation, authorized access and matched objectives, model/build,
reasoning, tools and evaluation criteria. Preserve the resume-metering
uncertainty unless the particular client version is independently qualified.

## Why a local queue, not another prompt loop?

[snarktank/ralph](https://github.com/snarktank/ralph/blob/main/ralph.sh) (MIT)
uses an iteration bound, progress artifacts and a completion marker.
[SantanderAI/ralph](https://github.com/SantanderAI/ralph/blob/main/ralph-loop.sh)
(Apache-2.0) supports configurable CLI loops with retained logs.
[Planning with Files](https://github.com/OthmanAdi/planning-with-files/blob/master/skills/planning-with-files/SKILL.md)
(MIT) emphasizes readable checkpoints. None of their code is bundled here.
The runtime instead makes leased ownership, accepted dependencies and recorded
decisions explicit. A text completion marker cannot unlock dependent jobs.

[Claude Code](https://code.claude.com/docs/en/headless),
[Codex](https://developers.openai.com/codex/noninteractive/) and
[OpenCode](https://opencode.ai/docs/cli/commands/) each document noninteractive
execution. That does not authorize a tool to spend a subscription, share an
authentication context or start repository-configured servers. Use trusted
sessions and pass only approved work through the queue. The native adapter
requires a dedicated explicit invocation; ordinary queue dispatch never
calls a provider.
