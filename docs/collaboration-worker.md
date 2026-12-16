# Native assignment dispatch: engineering preview

The explicit `runtime dispatch` command bridges one local assignment to the
Codex native adapter. It is not automatic queue dispatch, cross-provider
execution, provider sign-in, or an independent test runner.
It makes one supervised worker turn, not an autonomous background service.

**A linked worktree separates checkout edits; it does not isolate same-user
reads.** Codex workspace-write can permit reads outside the worker worktree.
A pinned brief minimizes what this bridge puts in the prompt, not what the
worker may discover. The worker may be able to read the coordinator, other
worktrees, the original handoff, claim file or queue state regardless of their
file mode when they share the same OS user. Only run in a reviewed non-sensitive
environment whose readable data is approved for this worker and provider, or
use independently verified OS-level read containment protecting the sensitive
data. If that boundary is unknown, or sensitive sibling state is still
readable, do not launch. The tool does not establish containment or inspect
other files to decide what is sensitive.

Use a coordinator checkout and a **dedicated linked worktree** of the same
local Git repository. Review the worker worktree, including its local files,
instructions and configuration, before granting model use; the starting
commit only pins HEAD, not uncommitted bytes. Keep the brief, runtime state,
model profile and native executable outside the worker worktree. This
preview is Linux-only and checks worktree identity with trusted
`/usr/bin/git` using a local `rev-parse` with `--no-lazy-fetch`; it does not clone, stage, commit,
push, switch branches or fetch. Older Git clients without the required flag
are not qualified.

1. Create a queue assignment for a named worker and note its exact job ID.
   Create a [reviewed Codex handoff brief](handoff-brief.md) with only the
   selected context the worker needs. Pin that exact brief digest separately
   from the expected worker Git commit. Do not send the source handoff or
   queue objective, notes, prerequisites, state path or lease to the host.
2. From the coordinator checkout with the same local state selection, run the
   following in a private terminal. With `--claim-selected`, the command
   checks the reviewed environment and atomically claims only this named,
   queued assignment in the same local transaction as admission. It does
   not read standard input, print a lease, claim a different eligible job,
   requeue an expired job, or retry an ambiguous launch.

   ```sh
   agent-extensions runtime dispatch "$TASK" "$JOB" --worker "$WORKER" \
     --worktree "$WORKTREE" --expect-commit "$COMMIT" --codex "$CODEX" \
     --brief-file "$REVIEWED_BRIEF" --brief-sha256 "$APPROVED_BRIEF_SHA256" \
     --artifact totals.py --max-seconds 60 --allow-agent \
     --confirm-reviewed-readable-environment --claim-selected
   ```

   When using a lease already acquired through `runtime claim`, omit
   `--claim-selected`. Supply the exact lease or claim JSON on standard
   input (for example, `< "$PRIVATE_CLAIM_JSON"`); keep the lease out of
   command arguments and keep the file private.

   Choose one flat artifact name and a 1–600 second limit.
   `--confirm-reviewed-readable-environment` is an explicit declaration that readable data is approved, or that you
   independently verified OS read isolation; it is not a containment test.
   Use native access only after approving the usage and environment. This
   command does not request credentials or bypass missing
   access. Exit 0 means submitted for review, 1 means no submission after
   attempting the turn, and 2 means invalid inputs or refused launch.
   A selected-claim refusal reports a local reason, such as an unaccepted
   prerequisite, schedule, pacing, capacity, or a job that is not queued.
   It does not change the requested job or any other queue entry.
3. A completed turn returns `submitted` only when the selected artifact
   changed, the linked-worktree identity still matches and the same lease
   can submit to the queue. The result is a reference with Git base, artifact
   name and hashes, not an acceptance decision, model output or a native
   session transcript. No worker-generated code is run by the bridge.
4. A **different** reviewer inspects the actual worktree and verifies the
   artifact digest first, then applies the independent test/review criteria
   before using `Runtime.review`. Another worker label is a local queue rule,
   not proof of a distinct person, model or provider. An unverified result
   remains unverified even when its artifact matches.

Dispatch is single admission per assignment attempt, including ambiguous
failures; the caller must use the supported queue controls to get a fresh
claim rather than blindly retry the same lease. After an admitted selected
claim stops without submission, inspect its actual worktree before using the
ordinary pause/resume or expiry recovery controls. No lease token is returned
for this mode. A pause, stop or expired/revoked
lease stops the supervised turn and prevents submission. Scheduling defers
future admissions; a turn already admitted may finish. To interrupt admitted
work, pause or stop rather than rescheduling. Interrupted known file changes are **not** reverted: inspect the worker worktree before any
re-run. The shared local native worktree lock prevents concurrent toolkit
launches in the same worktree, not edits by external tools. Distinct linked
worktrees have distinct locks. This feature inherits the native adapter's
process and profile restrictions; these controls are not an additional
filesystem sandbox.

## Offline engineering evidence

With this checkout's wheel installed and explicitly qualified Linux
supervision, run `python -m unittest discover -s tests -p test_runtime_collaboration.py -v`.
The executable fixture consumes the projected brief, patches the invoice
calculation in real separate Git worktrees and emits native-protocol-shaped
events. The coordinator and other worktree are checked for contamination.
Tests exercise independent approval, simultaneous sibling runs, same-tree
lock exclusion, altered brief and copied Git marker refusal, duplicate
admission, stale leases, scheduling versus cancellation, and pause during the
last submission boundary.
No provider, credential or candidate code is invoked by these fixtures.
