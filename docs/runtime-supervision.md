# Portable local supervision: current boundary and restart design

**Implemented:** a person selects existing file-check IDs, a finite budget and
a project in a foreground process. SQLite durably records starts, claims,
attempts, checkpoints, outcomes and exits. A short lease and a new generation
on takeover fence delayed results. Pause and resume change the task epoch.
No process manager, OS login item, automatic retry service, provider access or
remote control endpoint is installed. See [the worker walkthrough](runtime.md).
An explicitly started [Linux background checker](background-checks.md) can
continue a selected finite plan after a terminal closes in the tested setup.
It uses a separate state directory and does not start work on its own.

After Ctrl+C or abrupt termination, check `runtime status TASK` in the same
project and state directory before retrying. Exit 130 alone does not establish
what happened. A selected `runtime worker` handling Ctrl+C normally emits an
`interrupted` receipt without revoking other workers' manual claims.
`runtime run` can instead pause the whole task, revoke those claims and return
no JSON. `runtime background wait` interrupts only observation. See
[what Ctrl+C interrupts](runtime.md#what-ctrlc-interrupts). A later worker
needs a fresh, explicit start.

**Design only for automatic restart:** closing a terminal, logging out and
rebooting are different events. An optional future supervisor would need a separate grant, not just a
saved task. The grant should bind the canonical project and state directory,
task epoch, IDs and definitions of the requested read-only checks, a fixed
expiry, a cumulative work budget, a small restart count and the installed
tool version. Changing any of them requires a new grant. Save its history
outside the working tree. Never store account material, model transcripts,
general command strings, arbitrary environment variables or login credentials.

## Resume manually in a fresh terminal

Return to the original project directory. Use the same private state directory
and task ID. Inspect the worker state: wait rather than starting a duplicate
while the old lease is live. If it reports `clock_uncertain`, inspect the host
clock rather than assuming the lease expired. Once status reports the old
worker as expired, review the selected check IDs and authorize a new finite
budget. For example:

```sh
agent-extensions --state-dir "$PRIVATE_STATE" runtime status "$TASK"
# After checking expiry and authorizing a fresh budget:
agent-extensions --state-dir "$PRIVATE_STATE" runtime worker "$TASK" --job 1 --job 2 --max-seconds 20
agent-extensions --state-dir "$PRIVATE_STATE" runtime status "$TASK" --verify-files
```

These example IDs must be the checks you have approved. Work on an already
accepted check is not dispatched again, but acceptance can be stale: use
the explicit verification status. Do not automatically retry an interrupt,
a blocked check or stopped work. A pause must be explicitly resumed.

### Optional Linux process qualification

From a trusted checkout, install the reviewed wheel in a dedicated virtual
environment (not the editable source tree). Then run its Python:

```sh
/path/to/venv/bin/python -I -B benchmarks/runtime_lifecycle.py
```

The workload is three synthetic local JSON checks. The benchmark checks
parent exit without a controlling terminal, real closure of a disposable
controlling pseudoterminal, and a deliberate interrupt. It requires permission
to fork, allocate a PTY and reap its own Linux child processes. Do not use
`-O` or `-OO`; the checks rely on assertions. The standalone test runner
resets its own signal handling before starting disposable children. This does
not change the shell, other processes or Agent Extensions itself. All state lives
in temporary folders. No OS service, recurring schedule, model session or
paid request starts. A PTY hangup is not an OS logout, a reboot or a
power-loss qualification. Recovery remains explicitly manual.

## Recovery policy

1. Start only from a visible user request. Preview file paths, budgets, the
   restart policy, where state lives and how to disable further starts.
2. On wake, check grant integrity, local ownership, user session, project,
   epoch and remaining budget. Reject excessive clock skew or unknown state.
   Expiry never buys another budget. A reboot is not implicit consent.
3. Inspect the last generation. Never steal a live lease. If the previous
   process vanished, wait for expiry, back off, and only retry unfinished,
   explicitly selected, idempotent checks. Do not add pending prerequisites.
4. No retry after a clean exit, interrupt, pause, stop, new scope, invalid
   selection, exhausted budget, blocked check or repeated lease loss. A nonzero
   exit alone is not a crash. If the outcome is uncertain, require inspection.
5. Show users why work stopped, its remaining allowance and the last accepted
   attempt. Revocation must invalidate the grant before removing any integration.
   Keep a clean uninstall path independent of task history.

## Platform decisions still requiring native tests

- **Linux:** a user-session [systemd service](https://www.freedesktop.org/software/systemd/man/latest/systemd.service.html)
  could supervise after terminal closure. Generic restart on failure cannot
  encode this policy: an expected adverse result is also nonzero.
- **macOS:** a user agent is distinct from a system daemon and tied to a login
  session. Evaluate the current [Service Management API](https://developer.apple.com/documentation/servicemanagement/smappservice)
  with explicit approval; Apple's [archived lifecycle guide](https://developer.apple.com/library/archive/documentation/MacOSX/Conceptual/BPSystemStartup/Chapters/CreatingLaunchdJobs.html)
  describes this distinction. No helper registration is implemented.
- **Windows:** consider only a least-privileged [interactive user context](https://learn.microsoft.com/en-us/windows/win32/taskschd/security-contexts-for-running-tasks)
  and a [single-instance policy](https://learn.microsoft.com/en-us/windows/win32/taskschd/taskschedulerschema-multipleinstancespolicy-settingstype-element).
  Those controls do not replace the database lease and epoch.

## Native reasoning and local supervision are different

[OpenAI's persistent reasoning guide](https://developers.openai.com/api/docs/guides/persistent-reasoning)
documents a model-managed goal and clock across tool calls. In the Responses
API beta it currently uses a 24-hour deadline setting instead of fixed
reasoning effort. Background API queue time counts toward the deadline, and
steering during the same turn does not extend it. The guide also warns that
persistent reasoning can use more tokens and cost more. These are provider
properties, not entitlements inferred from an installed Codex client.

Agent Extensions does something narrower: it preserves local task intent,
evidence digests and recovery decisions. Its dispatch profiles
change local scheduling, not a model's thinking speed, token allowance or
provider deadline. No command here requests or emulates native persistent
reasoning.

A provider adapter would be a separate capability. It must be disabled by
default and require explicit approval for a documented provider interface,
model, workspace, data boundary and usage budget. No saved login constitutes
permission. Do not infer access from a CLI being present, accept project-defined
server activation by default, forward authentication or re-run actions whose
effects cannot be verified. On a usage limit, suspend. A later retry would
require both a valid grant and provider-supported evidence of eligibility.

Before any automatic restart claim, run native terminal-close, logout, reboot,
clock-change, duplicate-start, disk-pressure and revocation tests, and check
that uninstall prevents restarts. Linux process interruption fixtures do not
qualify these OS-level behaviors.
