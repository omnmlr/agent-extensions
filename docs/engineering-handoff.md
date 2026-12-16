# Engineering handoff: Agent Extensions

This is a development checkpoint, not a release record. Start with [architecture](architecture.md), [contribution checks](../CONTRIBUTING.md), and [development acceptance](development-acceptance.md). The CLI and project skills build on the existing Python and SQLite foundation. Success means a developer can complete the workflow below, not merely install a skill or produce a green check.

## Consolidated V1 handoff (development candidate)

Source checkpoint: main `a18cc00daddc1237a80112fc50e8d4fe0d1bf8dd`,
tree `e0e95fbb0d20cc5a4410de2c3c1a22dc09e294aa` (through
[PR #86](https://github.com/omnmlr/agent-extensions/pull/86)).
[All nine hosted jobs](https://github.com/omnmlr/agent-extensions/actions/runs/49767930523)
passed. Linux installed verification passed 531 of 532 cases, including 29
real decoder and 12 recognition fixture-process checks, with one expected
managed-native skip. Two builds of the `0.1.0.dev0` wheel on the tested
toolchain matched SHA-256
`ef6e3d7ce0e28819a8c63084d46b1fdcfd263aeaccdd74886b262f0b9670bb59`.
This is a development review checkpoint, not a verified live release candidate
or authorization to tag or publish a release.

Start at [the agent-assisted workflow](agent-assisted-install.md#ask-for-the-outcome).
Persistence and Perception are the flagship paths. Do not make an
ordinary user select an adapter, inspect SQLite, or construct a native
command just to start. Use the installed CLI where the current agent can
run approved local tools, keep native invocation opt-in, and state the
limits of the actual host. The five supporting skills keep their existing
content and workflows.

### Persistence acceptance

- The installed CLI kept the saved objective and checkpoint intact through
  pause and resume. Resume returned the task to eligibility; it did not
  launch a model. Read-only hosts now report a precise local-state failure
  instead of pretending the plan implies writable persistence. Reuse the
  same approved state when it is available; do not silently move state.
- The [structured fixture](../examples/live_qualification/STRUCTURED-FIXTURE.md)
  rejects a false completion against two pinned rules, continues the exact
  saved subprocess session, then passes a separate read-only SQL grade.
  [Selective review and pinned corrective feedback](runtime.md#start-an-independent-review-of-an-exact-submitted-artifact)
  additionally keep a reviewer submission and human acceptance distinct.
- A controlled pacing comparison repeated the same SQL replay twice per
  profile, inserting pause and resume between its two existing foreground
  invocations. To repeat it, copy the fixture and its sibling kit into
  scratch, set `persist --profile` for each case, allow 18 seconds per
  invocation, and time the second `agent-run` call with a monotonic clock.
  On one Linux host, slower calls took about **10.20 s**, normal **2.16–2.20 s**,
  and faster **0.23 s**. Both independent grades passed in each profile.
  Times include dispatcher spacing and synthetic child execution; they
  measure neither model speed nor tokens or billing.
- The reviewed finite background path still requires a separate plan and
  does not establish deployment, indefinite operation, or automatic quota
  recovery. See [runtime controls](runtime.md#control-and-recovery).

### Perception acceptance

- Two independent offline reviewers used the installed CLI and actual local
  frames to find the wrong parcel quote: Express is selected but Ground
  at $8 appears at 2.25 s. A tighter sample brackets it between 2.15 and
  2.25 s. The independent behavior check fails before and passes after the
  [one-line fix](../examples/perception-parcel/README.md).
- A [same-clock audio and video walkthrough](perception.md#answer-a-question-about-sequence)
  places the first measured onset before the visible mismatch and a second
  onset after it. The measured intervals show order, not whether the
  sound is an alert or caused the UI defect. An aligned broken-versus-fixed
  replay differs in nine sampled pairs after the mismatch; fixed versus
  fixed has no sampled differences. The host or human still needs to
  inspect the approved pixels and interpret the evidence.
- [The current visual pilot](../examples/live_qualification/current-visual.md)
  stages one exact approved PNG and independently pinned facts. Preparation
  ran offline; no live native session, media upload or model judgment was
  exercised. A one-frame pilot cannot qualify temporal or semantic
  audiovisual reasoning.

A later cold test used the exact installed wheel with no virtual
environment on PATH. For both flagship skills, approved previews, pinned
apply, repeated no-op plans and selected removal worked for Claude Code,
Codex and OpenCode in separate synthetic projects. Unmanaged files stayed
unchanged. Antigravity's CLI-only plan opened installed help and created
no client files. This is installer behavior, not proof each native client
loaded the skill or sent it to a model.

### Supporting extensions in this build

| Extension | Repeatable local workflow | Still unqualified |
| --- | --- | --- |
| Memory | Local decision recall and explicitly selected context in a reviewed handoff. | A live receiving agent continuing from that brief. |
| Collaboration | Leases, selected worktree dispatch and separately recorded review. | Live cross-provider worker coordination. |
| Verification | Pinned checks and an explicit accept/reject gate. The [screenshot walkthrough](../examples/review_screenshot.md) blocks both unreviewed completion and a changed receipt. | A live model correcting a real submitted result. |
| Observability | The lightweight benchmark previews three sessions and up to 90 seconds of scheduled turn time without launching or writing history. Matched history requires comparable records. | Live model scores, comparative performance and observed cost. |
| Interoperability | Project skills, CLI, selected handoff and local MCP discovery. | Native discovery, permission enforcement and durable cloud operation beyond the client evidence below. |

### Compatibility and decisions still needed

| Client | Current usable route | Not qualified by this checkpoint |
| --- | --- | --- |
| Claude Code | Installed CLI and explicit project skills when discovered; verified local skill-file validation and MCP registration. Use its own reviewed native goal flow where available. | Toolkit-managed Claude launcher, real model correction, cloud state recovery and privileged tool enforcement. |
| Google Antigravity | Explicit `setup-plan --agent antigravity` returns the installed CLI route without probing or writing client files. Native goals/remote agents are separate documented host features. | Native skill discovery, MCP integration, hooks, launcher, or equivalence between local and remote execution. |
| OpenCode | Verified v2 catalog/stdio and ordinary installed CLI. Isolated real-binary research verifies reviewed handoff and read-only policy controls with a scripted loopback backend. | Production OpenCode launch, live inference, broader config provenance or Console deployment. |
| Codex | Reviewed eligible Linux foreground/detached implementations and controlled subprocess evidence. Desktop/Cloud can use available CLI and evidence paths without implying nested execution. | Live provider-backed correction and upload, managed-host launcher, or a guarantee of persistence on ephemeral Cloud storage. |

**Live gate:** A separately authorized, isolated and writable Linux host
with the official Codex CLI and eligible included usage is needed for the
first bounded real run. The current managed profile is refused **before**
sign-in. Do not remove its policies, ask for credentials, or use paid
fallback. Preserve the frozen [SQL kit](../examples/live_qualification/README.md).
Next demonstrate one real coding correction with an independent gate,
then one approved visual pilot. Qualify a temporal/audio interpretation
separately on a host that can actually interpret approved evidence.
No credentials or private raw receipts belong in the repository. A local
stdio MCP connection does not make workstation files available to a cloud
agent, and capability discovery does not deliver images to a model. Reuse
the approved CLI-generated pack in the current client before qualifying
an additional MCP transport.

### Review order before release

1. On an eligible host, run the bounded coding pilot with a pause and
   exact-session correction; have a second reviewer grade the output
   without accepting the model's completion claim.
2. Run the approved one-image pilot separately. Then qualify a timestamped
   recording question against pre-existing ground truth. A client that can
   view one still has not demonstrated audiovisual reasoning.
3. Recheck plain-language first use in each client before advertising native
   support. Offline coverage can establish decoder, installation, state and
   policy behavior, but not provider identity, token savings, recovery
   after rate limits, or sustained autonomous work.

Use the existing `0.1.0.dev0` build for this review. Do not choose a public
version or publish artifacts until the review decision and explicit release
approval. There was no open integration PR at the source checkpoint; preserve
the separate experiment branches and revisit them only for the gates above.

## Offline refinement after the consolidated checkpoint

- [Antigravity’s opt-in local skill bundle](../plugins/antigravity/README.md)
  adds native entry points for Persistence and Perception without changing
  project settings, tools or launch authority. Source and template parity
  are checked offline; native loader and slash discovery remain unqualified.
- [Claude Code’s native goal and local gate](claude-code-goal.md) and
  [OpenCode’s operator-owned continuation](opencode-continuation.md) use
  the receiving client’s authority while keeping toolkit state and review
  local. Their local checks ran without launching either client. Neither
  adds a toolkit-managed worker launcher.
- [Perception’s short review pack](perception.md#answer-a-question-about-sequence)
  can carry visual brackets and opt-in measured onset bins on the same
  clock. Identical-picture recordings with opposite cue order produced the
  expected measurements. Silent input remains distinguishable from quiet
  measured audio. No model interpretation was exercised.
- Keep the existing provider binding until a second runtime adapter can
  prove exact continuation and distinguish not-launched from launch-unknown.
  No new general-purpose executor, paid integration, release or registry
  publication is part of this refinement. Live qualification remains
  separate.

## Historical checkpoint: after PR #76

Main `dc41b72f607ef35ba2ecd089648e809746d85eb4` (tree `fdf8a0916fecf522d9b8f2c6297f07eab19c5da9`)
reflects the following changes. Earlier sections preserve historical
snapshots, not current readiness claims.

| Extension | Current development capability and evidence |
| --- | --- |
| Persistence | Opt-in bounded Codex runner and reviewed finite Linux background startup, including a short one-shot delay ([#72](https://github.com/omnmlr/agent-extensions/pull/72)). Simulated child processes verified delayed start, cancellation and exact-session recovery, not live model work. |
| Perception | [#73](https://github.com/omnmlr/agent-extensions/pull/73) uses reviewed timed captions and a user-supplied offset to select short visual review windows. A wrong-offset control missed the intended UI change. The [parcel replay](../examples/perception-parcel/README.md) illustrates how to inspect a localized mismatch, find the faulty calculation input and independently check the fix. Neither result proves automated interpretation. |
| Memory | [#76](https://github.com/omnmlr/agent-extensions/pull/76) carries explicitly selected current local decisions with a paused task. Superseded, imported and unrelated records are not silently included. Review the receiver's exact draft separately. |
| Collaboration | [#74](https://github.com/omnmlr/agent-extensions/pull/74) adds evidence that separately scoped selected jobs overlap under faster and normal profiles, while slower declines a concurrent start and allows the still-queued job later. These controlled child traces do not measure model speed, tokens or cost. |
| Verification | Pinned completion gates and separate review still decide acceptance. The dispatch witness observes submitted outputs remain unverified until a distinct artifact review. Previous corrective fixtures distinguish a child claiming completion from satisfying the requirement. |
| Observability | [#75](https://github.com/omnmlr/agent-extensions/pull/75) checks a proposed Linux benchmark against a chosen historical baseline before launching anything. It reports known incompatibilities without promising a match or probing effective provider inputs. |
| Interoperability | Reviewed handoff drafts and portable skills are usable now. A [separate OpenCode experiment](https://github.com/omnmlr/agent-extensions/blob/08157c51e51fdefe1b3ba4776c6c5378863c0694/docs/research/opencode-reviewed-handoff-fixture.md) ran three times with a real pinned binary and a scripted local backend: rejected an altered brief, handed only the reviewed draft into the same native session, and retained prior allowed context. No production OpenCode launch or live model inference was qualified. |

The combined tree passed [nine hosted checks](https://github.com/omnmlr/agent-extensions/actions/runs/49753573759).
It passed 515 of 516 strict installed Linux tests: 29 actual decoder cases,
12 recognition fixture subprocess cases, and one expected managed-native
skip. These are software and fixture checks, not provider or model
performance measurements.

For the next live qualification, use the [operator kit](../examples/live_qualification/README.md)
on an authorized isolated host with an eligible included native allowance.
There is no approved paid route. Preserve a host refusal rather than
modifying its protections or seeking unrelated credentials. Developers
can install and use local functionality without that live gate, but
release approval, native provider coverage and actual model-led task
continuation remain open.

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

## Historical snapshot: after PR #68 observed token ceiling

This section preserves earlier capability and baseline evidence. Its status
describes the state when written.

Main `3f0456eb9b1e7fc220d34763e5ae081273d681ba`
(tree `c1bf044b359b090b0c1596db90324d3ae64cb7f1`) includes bounded
recovery (#54), profile receipts (#51), independently pinned structured gates
in the foreground (#56) and reviewed finite background (#67), explicit job
dispatch (#60), resumable recording indexes (#65), matched baseline discovery
(#57), contextual recall (#63), reviewed startup drafts (#58), and the offline
dispatch walkthrough (#66). The foreground runner can stop admitting additional
turns after observing a local token ceiling (#68); this is not a provider or
spend cap. [Nine hosted
jobs](https://github.com/omnmlr/agent-extensions/actions/runs/49729581245) passed,
and 494 strict installed-wheel tests passed (27 real media and 12 fixture
recognizer subprocess cases). The local unmanaged-launch fixture skipped.
Hosted Windows verified setup copy and paste on 3.11 and 3.15 in #61; a live
provider and receiving client have not been qualified.

| Extension | Integrated | Next acceptance evidence |
| --- | --- | --- |
| Persistence | Bounded foreground turns and exact saved-session resume (#42); finite reviewed Linux background runs (#45); uncertain admissions fail closed (#54), with separately counted pacing and reported usage (#51). | Run an eligible real coding pilot with pause, repair and restart controls. Fixture spacing is not a measure of model speed, quality or cost. |
| Perception | Localized timeline (#40), selected-region replay (#43), indexed contact sheet (#52) and explicitly aligned clips and measured cue candidates (#53/#62); independently reproduced parcel replay repair (#55) and resumable recording indexes (#65). | Gather representative developer recordings and determine how often shortlist and coverage reports lead to useful review. Events between samples can still be missed. |
| Memory | Bounded handoff shortlist (#39); local decision revision with explicit history (#50), opt-in lexical recall for natural resume questions (#63), and recipient-bound startup drafts (#58). | Carry the approved current context into another compatible session without silently sending private or superseded notes. |
| Collaboration | Opt-in Codex dispatch to a scoped linked worktree, separate review (#47), and one-command selected claims (#60), reproduced offline with a separate local reviewer (#66). Same-user reads are not isolated by a worktree. | Qualify a real receiving worker under authorized conditions; integrate other provider adapters only behind proven controls. |
| Verification | Independent numeric predicates (#41), pinned native output gates (#42), and structured native corrective criteria in foreground (#56) and reviewed finite background (#67); independently reproduced SQL fixture correction (#64). | Reproduce exact-session correction with an eligible native client and separately review the generated artifact. |
| Observability | Opt-in benchmark execution and local history (#44); fixed SQL, config and API task families (#48); matched baseline discovery and explanations (#57). | Repeat with known policy and model revision on an eligible host. Bundled suites remain descriptive; no live benchmark or provider cost is claimed. |
| Interoperability | Read-only agent-assisted installation planning (#49) and installed interpreter commands that work in fresh shells (#61). | OpenCode session and permission evidence is synthetic and unmerged; Claude Code native execution is not qualified. Neither requires default provider invocation to install the toolkit. |

Live qualification still needs an authorized, isolated Linux environment with an
eligible supported native client, or a qualified local stack with pre-staged,
verified runtime and model. A managed policy refusal is not a provider outage.
Do not alter host protections or search for unrelated credentials. Continue
with declared fixture evidence until the required access exists.
