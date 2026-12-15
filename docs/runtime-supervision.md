# Portable local supervision: current boundary and restart design

**Implemented:** a person selects existing file-check IDs, a finite budget and
a project in a foreground process. SQLite durably records starts, claims,
attempts, checkpoints, outcomes and exits. A short lease and a new generation
on takeover fence delayed results. Pause and resume change the task epoch.
No process manager, OS login item, automatic retry service, provider access or
remote control endpoint is installed. See [the worker walkthrough](runtime.md).

When a foreground worker handles Ctrl+C, the CLI exits with 130 and returns its
`interrupted` receipt. Check `runtime status TASK` to confirm the stored worker
state. An abrupt termination may produce no receipt; do not assume the task
paused or the lease was released. A later worker needs a fresh, explicit start.

**Design only:** closing a terminal, logging out and rebooting are different
events. An optional future supervisor would need a separate grant, not just a
saved task. The grant should bind the canonical project and state directory,
task epoch, IDs and definitions of the requested read-only checks, a fixed
expiry, a cumulative work budget, a small restart count and the installed
tool version. Changing any of them requires a new grant. Save its history
outside the working tree. Never store account material, model transcripts,
general command strings, arbitrary environment variables or login credentials.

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
