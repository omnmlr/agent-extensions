# Engineering handoff: Agent Extensions

This is a development checkpoint, not a release record. Start with [architecture](architecture.md), [contribution checks](../CONTRIBUTING.md), and [development acceptance](development-acceptance.md). The CLI and project skills build on the existing Python and SQLite foundation. Success means a developer can complete the workflow below, not merely install a skill or produce a green check.

## Baseline — 2026-12-16

- Main `cc14835c937bb9f58b12534b188336de39d9e707` incorporates [PR #38](https://github.com/omnmlr/agent-extensions/pull/38). The original branch is still present.
- The exact merged tree `582157de40d96fbba46341ef97d3c957f743ef5b` passed [nine hosted checks](https://github.com/omnmlr/agent-extensions/actions/runs/49678493837) before merge. Independent Linux installed-wheel check on the same tree: 375 tests, zero skips, 21 real-media cases, and 12 fixture recognizer subprocess cases. Repeatable wheel SHA-256: `3446cedfb88fc05d659fbec83346afcc92ebd36fa6d43f735abe95a2574d955d`. Previous main was 374 tests with the same wheel bytes. This is not evidence of model inference.
- Installer acceptance reproduced three fresh trials of 66 CLI invocations: an ordinary change invalidates the reviewed plan and refuses writes; restoring the reviewed state permits exactly the planned installation.

## Workstreams and what qualifies them

| Extension | Today’s development state | Next acceptance step |
| --- | --- | --- |
| Persistence | Main has durable tasks, leases, and file-check recovery. An isolated Codex subprocess candidate is under review, not merged or provider-qualified. | Prove a bounded native objective has a failed gate, repair and exact-session continuation after pause. Compare paced workloads, separately from reasoning effort. |
| Perception | Main samples and compares local media. [PR #40](https://github.com/omnmlr/agent-extensions/pull/40) identifies a localized transition that global sampling misses and aligns it with a measured audio window in a synthetic screen recording. | Verify the installed candidate; then have an authorized agent interpret its evidence and trace a source defect. |
| Memory | Main stores and transfers explicitly reviewed records. [PR #39](https://github.com/omnmlr/agent-extensions/pull/39) helps locate relevant handoff fields without returning note bodies. | Verify installation and have a separate client continue a benign task from the reviewed brief. |
| Collaboration | Main has assignments, fencing and separate review. Native automatic dispatch is not yet integrated. | Delegate substantive work and return independent review evidence across separate worktrees, then qualify a second provider adapter. |
| Verification | Main supports pinned artifacts and structured assertions. Content-based and corrective-loop gates remain under development. | An independent, operator-defined criterion must reject an incomplete result and pass after measurable correction. |
| Observability | Main compares exported records. An opt-in benchmark-runner candidate scores a small public SQLite suite and stores matched local history in fixtures. | Integrate the native executor, run explicitly authorized trials, and distinguish measured changes, compatible comparisons and unknown costs. |
| Interoperability | Main previews and manages project skills and local stdio capabilities. Native model invocation is separate from discovery. | Keep Claude Code, Codex and OpenCode first-class by qualifying their actual permission and session semantics independently. |

## Technical decisions and open gates

- Use documented native CLIs behind one local orchestration interface. Retain the existing SQLite runtime and file-check commands. Session IDs are local; do not save raw event streams or use the latest ambient session as a substitute for an exact resume.
- Treat the caller’s objective, provider turn, and independent acceptance as three separate state transitions. Do not mark completion from a model claim or a child exit code. A process that never launches has not performed a native turn.
- Writable execution needs one writer per worktree, an explicitly trusted operator configuration and a supported sandbox. Native rule or configuration overrides can materially change that boundary. The candidate stays unmerged until those controls pass independent tests.
- A command running on a synthetic provider-process fixture is not a live model run. Track CLI fixtures, real decoders, client discovery, live model execution and quality separately. No live credential route has been qualified.
- Claude Code bare noninteractive mode and OpenCode standalone are not interchangeable with a sandbox or a subscription entitlement. Consult primary client documentation and test in isolated, explicitly authorized profiles.
- Do not publish packages, tag an official release, or imply certification from this checkpoint. Preserve old branches; coordinate separate integration worktrees and pin the commit and tree being reviewed.

## First integration update

Main `38d06703919efcf6e659da0ede543d7ba60fe6de` includes the bounded handoff shortlist ([#39](https://github.com/omnmlr/agent-extensions/pull/39)), the localized audiovisual timeline ([#40](https://github.com/omnmlr/agent-extensions/pull/40)), and exact numeric acceptance budgets ([#41](https://github.com/omnmlr/agent-extensions/pull/41)). Their reviewed installed Linux integration tree `39697555decfc2d5094435a41f77803eb7cd17d4` passed 379 tests with no skips, including 22 real-media and 12 fixture ASR-process tests. These test categories are not evidence of live native model performance.

- [#42: bounded Codex execution](https://github.com/omnmlr/agent-extensions/pull/42) is an opt-in Linux foreground driver under hosted qualification. It uses exact native session identifiers, separates admission from launch, gives a writable worktree one active runner, and refuses configurations it cannot qualify. The initial cloud environment intentionally fails managed-policy admission; do not work around that refusal. Use a separately authorized, eligible Linux native profile for live evidence.
- [#43: focused video reinspection](https://github.com/omnmlr/agent-extensions/pull/43) follows the earlier timeline. A synthetic screen recording and its editable source demonstrate a text-only UI transition that an unfocused scan misses. Independent review verified rotated crops too; no autonomous diagnosis is claimed.
- Benchmark work is stacked on the runner rather than adding an unavailable command to main. Use only explicitly trusted executable paths and a scrubbed environment for both Codex and its Git helper. Result fingerprints are not attestations of software origin, provider identity or cost.
- Finite native background operation and leased cross-worktree dispatch are separate changes. Review exact accepted plan, process lifecycle and recovery evidence before exposing commands. Keep OpenCode v2 investigations separate from its existing skill setup; official CLI startup in isolation is not proof of model access, policy confinement or actual session resumption.

## Native Persistence on main

[PR #42](https://github.com/omnmlr/agent-extensions/pull/42) is now on main at `f3d9afc206a9ff8d5ced0b5a2524ac881549fefe`. The final tree `e16bb7d1b59b4f540236c43d31e6ceb7b77ff92c` matches the independently qualified integration exactly: 394 installed Linux tests, 22 required actual-media fixtures, 12 required ASR fixture-process tests, no skips, repeatable wheels. The [hosted PR run](https://github.com/omnmlr/agent-extensions/actions/runs/49705574444) also passed. This adds actual opt-in process orchestration and verified recovery with a synthetic native executable, not proof of a live model session, quota recovery, provider performance or autonomous background work.

The [benchmark](https://github.com/omnmlr/agent-extensions/pull/44) is now based on main and will need exact-tree checks again. It was independently tested with controlled native-shaped subprocesses; comparisons are scoped to the small task suite and reviewed settings. Do not equate declared model labels or observed timings with verified provider attribution.
