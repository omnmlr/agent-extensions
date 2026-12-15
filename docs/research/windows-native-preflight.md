# Disposable Windows isolation preflight

Outcome: **native Windows host isolation is not qualified**. These were two
one-use GitHub-hosted Windows 2025 experiments on closed, unmerged drafts.
Neither launched a vendor client, authenticated, invoked a model, or contacted
a remote endpoint from the fixture. The probes were not added to normal CI.

| Evidence | Observed result |
| --- | --- |
| [First Windows preflight](https://github.com/omnmlr/agent-extensions/actions/runs/49657546831/job/152946994080) | The standard runner and pinned checkout worked. The script stopped before compiling because more than one Git path was returned where one executable was required. |
| [Fixed-path preflight](https://github.com/omnmlr/agent-extensions/actions/runs/49658261180/job/152949520482) | The exact pinned source compiled with the runner SDK. The fixture reported `blocked` at the combined sandbox process creation, job assignment and resume stage, and reported cleanup. It did not issue passing stdio, token or loopback receipts. The available result cannot tell which launch substep failed. |

Both active proof workflows were removed from their branches after the drafts
were closed. No permissions were relaxed and neither draft was merged. A
successful loopback fixture, if demonstrated in the future, would still not
prove general remote egress denial or unchanged vendor-client behavior.

For any future attempt, use a disposable standard runner or a separately
authorized isolated Windows environment. First distinguish the failing launch
substep with bounded diagnostics. Require proof of the child and descendant
container tokens, intended stdio and controlled loopback behavior before
selecting any trusted native client. Do not substitute a signed-in personal
profile or disable Windows protections to make a result pass. The regular
package test matrix remains separate from native client qualification.
