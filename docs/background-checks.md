# Background file checks (Linux development candidate)

This capability runs a finite selection of already enrolled local SHA-256
and bounded JSON checks. It does not run commands, build scripts, agents
or models, and it does not install a daemon, schedule itself or restart.
Use Agent Extensions from a trusted, installed Linux virtual environment.
A source checkout invocation and a system-wide interpreter are not
qualified to start a worker in this candidate.

The background commands maintain their own project-scoped state. Ordinary
`runtime` tasks and their results are unchanged and are never imported.
Use an owner-controlled local project with stable directory paths and no
untrusted writes. State is owner-private. The check worker does not send
the artifact, digest or an authorization proof to any service. The local
tool does not authenticate people against other processes with the same
user ID.

## Enroll, review and start

These commands run from the intended project. A different trusted project
can be selected with `runtime background --project DIRECTORY VERB`.
Global `--state-dir DIRECTORY` goes before `runtime`.

```text
agent-extensions runtime background create "Verify local outputs"
agent-extensions runtime background check TASK output.json --valid-json
agent-extensions runtime background check TASK output.bin --sha256 EXPECTED_SHA256 --after 1
agent-extensions runtime background plan TASK --job 1 --job 2 --max-seconds 30
agent-extensions runtime background start TASK --job 1 --job 2 --max-seconds 30 --confirm-plan REVIEWED_PLAN_SHA256
```

Copy `TASK` and `REVIEWED_PLAN_SHA256` from the preceding results. Enrolling
a check registers a local relative path and rule; it does not read the
file. Reviewing a plan is read-only and is **not** authorization. A start
must match the selected IDs, budget, task epoch, scope and plan. Start
requires a fresh explicit confirmation. It does not run unselected checks
or re-attest historical predecessors.

For a noninteractive start, add `--receipt-id ID`, a caller-held unique
32-character lowercase hexadecimal identifier. Save it before the
command. It is correlation, not a secret or approval. Reusing an ID is
not replay authorization. The launcher emits the durable receipt ID on
stderr before attempting proof delivery; stdout reports its current
receipt, not guaranteed completion.

The budget is 1–600 seconds. The worker samples the short startup window
after scope checks and before binding authority, then checks it again before
the first file-check submission. These samples are not hard real-time
guarantees about database commit, kernel scheduling or process exit.
A worker can outlive a terminal close in a qualified Linux setting; this
does not promise survival across logout, reboot, container shutdown or
any specific process manager. Native Windows and macOS are not qualified.

## Watch and control

```text
agent-extensions runtime background status TASK
agent-extensions runtime background receipts TASK
agent-extensions runtime background receipt ID
agent-extensions runtime background status TASK --verify-files
agent-extensions runtime background pause TASK
agent-extensions runtime background resume TASK
agent-extensions runtime background stop TASK
```

Status does not re-read files unless you explicitly request verification.
`all_enrolled_checks_verified` describes a fresh check of those files; it
does not close, sign off or complete the task. A receipt distinguishes observed spawn, admission, first claim,
accepted attempts from that generation and durable end of authority.
A missing spawn observation does not prove a process never existed, and
a lost controller does not imply a stopped worker. Historical accepted
checks are not fresh file verification. A `drained` selection is not
whole-task completion. A `superseded` receipt means a newer generation
replaced expired authority, not that the original process was seen to exit.

If Ctrl+C or a broken output channel interrupts the launcher, inspect its
receipt (or the task's receipt list) **before** trying again. Worker
cancellation was not requested by the launcher interrupt. Use background
`pause` to fence the current authority while preserving queued checks, or
`stop` to permanently cancel unfinished checks in the known background
task. `resume` changes eligibility but never restarts a worker. If a worker
dies after claiming a check and status shows the unsettled attempt as
expired, explicitly pause, resume and review a fresh plan. This preserves
past attempts and does not retry anything without a new start. No control
need, result or lease is silently routed to the ordinary Runtime store.
A failed prerequisite or stale accepted result is not auto-reset. This
background interface has no retry or recheck verb; preserve that history
and explicitly enroll a fresh check set if you still need to run it.

### Optional foreground wait

```sh
agent-extensions runtime background wait RECEIPT --max-seconds 30
```

This only observes one already-known receipt in the same project. It does
not launch work, verify artifact contents, change a lease, send a
notification, or monitor anything after the command returns. Set a finite
observer budget of 1–60 seconds. The last on-time observation, if there was
one, is the same receipt as the normal inspection command. Its durable
terminal state is not proof of OS exit. For example, a durable
`superseded` result means expired authority was replaced; it does not say
the prior process exited or the task completed.

An observed drain exits 0. A denied admission, other observed terminal
reason, or expiration of the observer budget exits 1 with a distinct
outcome. If storage is busy through the whole observation and no receipt
could be read, it exits 2 without a fabricated snapshot. Unknown or
unreadable state is likewise an error. Ctrl+C exits 130. Timeout and
Ctrl+C stop **only the observer**; use the same-scope `pause` or `stop`
command if you intend to revoke work. Reads do not wait for a SQLite busy
handler; OS scheduling and trusted local I/O can still delay command return.

## Qualification boundary

This is an isolated development candidate; its presence is not an
official release or a provider integration. The qualified proof is the
tested Linux installed-wheel journey and controlled process/terminal
fixtures. [Reproduce the installed-console terminal demonstration](background-console-demo.md). No customer data, login manager, boot startup, hosted service,
real user terminal profile or non-Linux background execution is part of
the evidence.
