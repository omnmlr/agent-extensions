# Verify a claim, count a run, compare outcomes

These commands only read files you select. No shell, model, provider API, account, remote pricing lookup or session search. The examples are **synthetic**, not scores or bills for any provider. Run from the checkout with `agent-extensions` installed locally.

To check a test run's reported counts without pasting raw logs, try the
[Node test report walkthrough](../examples/node-test-evidence.md). You run the
trusted tests and record the runner's exit separately; the toolkit checks only
the bounded report against independently set requirements.

Explicit share and device path prefixes are rejected. Windows also rejects ambiguous names and redirecting or inaccessible ancestors of the input paths you select. Use ordinary paths on a trusted local drive: a drive letter alone cannot establish that the underlying filesystem is physically local.

## Test an artifact, not an assertion

```sh
agent-extensions verify examples/evidence/manifest.json --root examples/evidence/output
```

Write the acceptance manifest **before** generation. Keep it outside the agent's writable output directory. In a gate, supply `--pin` with the expected lower-case SHA-256 of the **manifest bytes** from a trusted source. An unpinned check only establishes agreement with the provided manifest. Even a pinned digest cannot prove authorship or that an agent really ran a test.

- [Manifest example](../examples/evidence/manifest.json): `ae.verify.v1`, 1–64 unique IDs. Each check has one flat `file` plus `sha256` for exact bytes, one JSON assertion, or both. A JSON assertion is `at` with exactly one of `equals` (scalar), `array_length` (number of array elements), or `number_range` (inclusive numeric bounds). Paths use arrays of object keys or zero-based list indices; `[]` selects the root. No expressions. Scalar equality is type-strict: 1, 1.0, true and "1" differ.
- Mismatched bytes, malformed target JSON, absent fields and wrong values fail. Missing, oversized, unsafe or inaccessible artifacts are unknown. A definite failure takes precedence over an unknown in the same manifest. Each file is read once per verification. No file contents are returned.
- Use a dedicated, stable, local directory of **non-sensitive** exports. Regular files only; artifact names start with an ASCII letter or digit and contain only those, dots, hyphens and underscores. No traversal, hidden paths, artifact links, FIFOs or device names. On systems without directory-relative opens, do not let another process change the tree during verification. The manifest and checks must be trusted, not generated commands from a model. The 1 MiB manifest has an 8 MiB per-file, 1 MiB JSON and 32 MiB total artifact read limit.
- On Windows, file identity and comparable metadata are checked before reading, then both change snapshots are taken from the same open file descriptor. Cross-API `st_ctime_ns` is not a stable equality check ([CPython #157671](https://github.com/python/cpython/issues/157671)). These checks detect observable changes; they are not filesystem locking.

### Bind a receipt to the bytes inspected

By default, two different artifacts can produce identical verification results
if the checked fields agree. If you intend to compare or explicitly approve
sharing one selected snapshot, add `--evidence-digest`:

```sh
agent-extensions verify requirements.json --root inspected-exports --pin "$REVIEWED_REQUIREMENTS_SHA256" --evidence-digest
```

The optional `evidence` field counts distinct **exact manifest filenames**,
not distinct physical files. Multiple checks on one basename still use one
read under the same limits. `not_found` means the initial artifact lookup
reported no such file; `unavailable` covers other unreadable, unsafe or
over-limit inputs, including a root rejected during validation. These counts
describe the observed lookup, not proof
that files do not exist. There is no digest if coverage is partial or none.
Complete coverage says bytes were read, **not** that assertions passed; check
the verdict, CLI exit status and manifest pin separately.

Under scheme `ae.verify.artifacts.v1`, the digest uses the same bytes that
the verifier checked. It is SHA-256 of the ASCII scheme plus a NUL, followed
by each ASCII basename in sorted order, a NUL and that artifact's 32-byte
SHA-256. A different absolute root with the same selected names and bytes
gets the same digest; renaming a selected artifact or changing unchecked
bytes changes it. The receipt adds no absolute paths, basenames, raw file
errors, values or per-file digests. Still, an aggregate digest can identify
known files or expose low-entropy content by matching guesses; use
non-sensitive exports and share only with explicit approval. There is no
upload or remote logging by this command.

A receipt is not a trusted timestamp, an atomic directory snapshot or signed
proof that an agent ran a test. A stale export can pass the same checks. If
the intended run or source revision matters, add that known external value
to a separately prepared, pinned manifest and collect each run in a fresh
directory; even that only checks what the selected exports say.

### Require an already reviewed artifact snapshot

When a receiving reviewer must inspect the same selected output bytes, obtain
the separately reviewed manifest pin and complete evidence digest from a trusted
source. Run the checks again against the intended local artifact directory:

```sh
agent-extensions verify requirements.json --root inspected-exports --pin "$REVIEWED_REQUIREMENTS_SHA256" --expect-evidence-sha256 "$REVIEWED_ARTIFACTS_SHA256"
```

The new option requires a matching `--pin` and implies `--evidence-digest`.
It uses the same read as the checks. `criteria_verdict` reports the assertion
outcome separately; `evidence_match` is `match`, `mismatch` or `unavailable`.
Exit 0 requires passing assertions and a complete matching digest. A definite
assertion failure or complete digest mismatch is exit 1, even if another
result remains unknown. Otherwise, incomplete coverage or unknown assertions
give exit 2. A malformed expectation, or a missing or incorrect manifest
pin, is exit 2 before reading artifacts. Without this option the output and
exit rules are unchanged.

Select the trusted checkout and directory yourself; a matching digest doesn't
identify a worktree, producer, run or timestamp. Identical selected files in a
second checkout will match, and unselected files or later edits are not measured.
Use an ordinary stable directory rather than a shortcut or redirected path.
The direct artifact-root symlink is refused; on POSIX an ancestor shortcut
can still resolve. A handoff or brief is separate context, not release evidence.

### Check the list, not just the stated count

Two matching entries and a `count` field of 2 do not rule out a third, failing
entry. Add a separate check for the **actual** list length, for example:

```json
{"schema":"ae.verify.v1","checks":[
  {"id":"size","file":"report.json","at":["checks"],"array_length":2},
  {"id":"lint","file":"report.json","at":["checks",0],"equals":"lint"},
  {"id":"types","file":"report.json","at":["checks",1],"equals":"types"}
]}
```

`array_length` takes a JSON integer from 0 through 524287, the maximum
possible in the 1 MiB JSON budget. A length mismatch, a missing path or a
present non-array fails (`array_length_mismatch`, `missing_field` or
`not_array`). An unavailable or unreadable artifact is unknown, not a
failure of the asserted value. Length alone does not check the items. Add separate
checks for each required value and for any nested arrays. This is not a full
schema validator. The same predicate is available as a single `benchmark`
criterion, not a list of criteria. The v1 document envelopes are unchanged;
older readers reject the new operator instead of skipping it.

### Gate a measured result against an acceptance budget

A completion statement cannot override a failed measurement. Capture results
from a trusted process outside the producer's control, and keep the acceptance
manifest and expected digest outside the producer's write scope. For example,
save this as `acceptance.json`:

```json
{"schema":"ae.verify.v1","checks":[
  {"id":"state","file":"metrics.json","at":["claimed_complete"],"equals":true},
  {"id":"failure-budget","file":"metrics.json","at":["metrics","failure_rate"],
   "number_range":{"min":0,"max":0.05}}
]}
```

Run this demonstration from a fresh directory, with the package installed.
The two reports below are synthetic fixtures, not independent measurements:

```sh
mkdir artifacts
pin=$(python -c 'from hashlib import sha256; from pathlib import Path; print(sha256(Path("acceptance.json").read_bytes()).hexdigest())')

printf '%s\n' '{"claimed_complete":true,"metrics":{"failure_rate":0.08}}' > artifacts/metrics.json
agent-extensions verify acceptance.json --root artifacts --pin "$pin"
# Exit 1; failure-budget: number_above_max

printf '%s\n' '{"claimed_complete":true,"metrics":{"failure_rate":0.05}}' > artifacts/metrics.json
agent-extensions verify acceptance.json --root artifacts --pin "$pin"
# Exit 0; both criteria matched under the original pin
```

`number_range` accepts one or both of `min` and `max`; bounds are inclusive,
and the minimum cannot be greater than the maximum. Integer and decimal JSON
numbers are compared exactly, regardless of representation, without treating
booleans, strings or objects as numbers. A value of the wrong type fails with
`not_number`. Reports return check IDs and reason codes without echoing values
or lookup paths. The same predicate is available to the captured-output
benchmark grader. Older readers that do not know the operator reject it.

A matching numeric assertion proves only that the selected artifact contains a
value in range. It does not prove that the measurement itself is valid or that
an agent performed an independent test. Missing evidence does not pass, and
this command does not run candidate code.

### Reproduce the acceptance study

Run `python -I benchmarks/acceptance.py` with this checkout's wheel installed
in the active Python environment. Use `--legacy` to omit the length arm when
testing a build that predates it. The script runs a fresh local CLI process per
case and manifest (64 calls, 48 in legacy mode), using temporary synthetic files.
It checks pins, check IDs and exit statuses; a CLI error aborts the study. A
successful script exit means the **measurement ran**, not that every verdict
matched. Output includes all cases and full expected-by-observed counts.

One synthetic developer task requires a true pass flag, integer count 2, and
exactly two ordered two-cell outcomes: lint and types both true. Extra metadata
and formatting changes are allowed. Twelve invalid reports, three valid ones
and one missing file have explicit labels cross-checked by a plain Python
checklist. Observed results on the development fixture:

| Strategy | Invalid accepted / 12 | Valid rejected / 3 | Missing file |
|---|---:|---:|---|
| Always accept (worst-case control) | 12 | 0 | pass |
| Check only the pass flag | 8 | 0 | unknown |
| Check six typed scalars | 2 | 0 | unknown |
| Require canonical bytes | 0 | 2 | unknown |
| Check six scalars and three array lengths | 0 | 0 | unknown |
| Task-specific Python checklist | 0 | 0 | unknown |

The wrong-type report replaces the array with an object containing numeric
keys; a reported count does not salvage it. All scalar checks missed an
extra failing row or an extra cell. Exact bytes
rejected equivalent formatting and an annotation. These are differences in
**what the checks assert**, not defects in SHA-256 or evidence of performing
better than hand-written checks. The same cases informed the length operator;
they are not held out or independent samples. Hidden requirements still need
explicit trusted checks. No client, model, billing or inference was measured.

## Inspect one exported run

```sh
agent-extensions usage examples/evidence/codex.jsonl --format codex --token-budget 44
agent-extensions usage examples/evidence/claude-code.jsonl --format claude-code --token-budget 44 --explain-scope
agent-extensions usage examples/evidence/opencode.jsonl --format opencode --elapsed-ms 4000
```

Supply **one invocation per file**, UTF-8 JSONL, ≤16 MiB, 50,000 events, 2 MiB per line. Do not commit real logs: they can contain prompts, credentials, tool inputs and completions. The result omits that content and includes a source hash. Protect the report too: hashes can identify known inputs. Whole-file truncation or tampering cannot always be detected.

| Source | Imported boundary and arithmetic |
|---|---|
| [Codex `exec --json`](https://developers.openai.com/codex/noninteractive/) | One `turn.completed.usage`. `input_tokens + output_tokens`. No double-counting [cached inputs](https://developers.openai.com/api/docs/guides/prompt-caching) or [reasoning outputs](https://developers.openai.com/api/docs/guides/token-counting), which are subsets. Missing subsets are null. Private session histories and cumulative snapshots aren't CLI output. |
| [Claude Code `-p --output-format stream-json --verbose`](https://code.claude.com/docs/en/headless) | One [result](https://code.claude.com/docs/en/agent-sdk/typescript), never repeated assistant/stream snapshots. [Input](https://platform.claude.com/docs/en/build-with-claude/prompt-caching) adds `input_tokens`, `cache_read_input_tokens` and `cache_creation_input_tokens`; output is `output_tokens`. The token count covers the main agent loop only. Uses `duration_ms` and `total_cost_usd` if present; the cost estimate can have a broader scope. |
| [OpenCode `run --format json`](https://opencode.ai/docs/cli/commands/) | Sum distinct [`step_finish` parts](https://github.com/anomalyco/opencode/blob/c2f410b9cf27f21ed647a9daab3e607309d79cc3/packages/cli/src/run/noninteractive.ts) for one session. [Component semantics](https://github.com/anomalyco/opencode/blob/c2f410b9cf27f21ed647a9daab3e607309d79cc3/packages/core/src/session/usage.ts): input + cache.read + cache.write; visible output + reasoning. Ignore optional total. Require distinct part IDs and one finish per message; a non-stop final reason leaves coverage incomplete. A cost is summed only when every captured finished step reports it. It can be a provider amount or a client estimate; the client can report zero when pricing is unavailable. |

Provider-specific accounting follows the distinction between deltas and snapshots also seen in [ccusage's Codex parser](https://github.com/ccusage/ccusage/blob/61271ec678b31137d112d03581962e820a2017fb/rust/adapters/codex/src/parser/usage.rs). No implementation was copied. The matching 44-token totals are an arithmetic control, **not** evidence of equivalent tokenization, output quality, context utilization, pricing or billing.

**The token budget covers only the reported tokens.** `--token-budget` flags an excess **afterward**; it is not a spending cap. `within_observed` does not rule out additional work outside the observed scope. `--elapsed-ms` overrides the result duration. Tokens/hour is an extrapolation from the observed tokens and elapsed time, not model throughput. Coverage describes recognized usage in the supplied stream; it cannot establish complete activity, billing or account limits.

`reported_cost_usd` is a decimal string when available, otherwise null; `billing_usd` is always unknown. **Do not add Claude Code estimates for resumed or forked sessions.** [Claude Code's cost guide](https://code.claude.com/docs/en/agent-sdk/cost-tracking#accumulate-costs-across-multiple-calls) documents that the estimate includes subagents and may restore prior session totals on recent clients; versions before 2.1.277 reset the estimate on resume. The token count still covers the main agent loop. Agent Extensions does not read private histories or merge provider snapshots. For example, a synthetic main loop using 44 tokens can report `within_observed` under 70 even though its fresh call's larger pipeline used 110. A later resumed main loop can also use 44 while its provider ledger shows 154 cumulative; neither substitute would correctly measure both current tasks.

Use `--explain-scope` to add a `scope` object to the JSON without changing any counts, verdict, or exit status. Token labels identify a Codex completed turn, Claude Code's main agent loop, or the selected OpenCode session's captured finished steps. Cost labels distinguish a Claude Code estimate that may include restored history, a sum of reported OpenCode step costs, and no reported cost. Scope labels describe what the fields mean, not proof that a field was present or the entire run was captured.

Missing required fields or duplicate terminal records are rejected. Errors, unfinished activity and unknown event types suppress confident coverage; valid partial records remain visible, including reported cost values of zero. A zero estimate in a partial or error receipt is not proof of a free run. Missing data never becomes a zero bill.

## Compare captured task outcomes

The [fixture creator](../examples/evidence/make_fixture.py) writes a new directory of outputs with eight deliberate errors. No model is invoked. Use a new directory for each run. Keep real captures outside source control. Below, `ae-demo` must not already exist.

```sh
python examples/evidence/make_fixture.py ae-demo
agent-extensions benchmark ae-demo/plan.json --root ae-demo/before --run A --recorded-at 2026-01-01T00:00:00Z > ae-demo/base.json
agent-extensions benchmark ae-demo/plan.json --root ae-demo/after --run B --recorded-at 2026-01-02T00:00:00Z > ae-demo/current.json
agent-extensions detect ae-demo/base.json ae-demo/current.json
```

The last two commands intentionally exit **1**. [Expected comparison](../examples/evidence/expected-detection.json): 36/36 → 28/36 passes across 12 tasks, 8 worsened, 4 tied, two-sided p = 0.0078125. File hashes depend on serialization. This tests the detector, **not** a real model regression.

For a real run, prepare the `ae.benchmark.v1` plan as in the fixture, mark it `measurement` and populate it with your actual independent criteria and matching configuration. Keep the exact same plan for both runs and pin it with `--pin` when gating. Each case has one `criterion` (same operators as `verify`, no file or ID inside) and reads `CASE.1.json` through `CASE.N.json`. Use non-sensitive labels only; the report includes plan metadata, not raw outputs. Limits: 128 cases, 128 repeats, 1,024 artifacts, 1 MiB per artifact and plan, 64 MiB total. Each command records the plan hash and a digest over ordered filename, artifact hash and verdict. The supplied time is the capture time in UTC, not grading latency.

`detect` accepts these benchmark results or the nested `ae.eval.v1` report alone (≤4 MiB, ≤2,048 cases and 8,192 trials). For externally graded results, set each trial's `status` to `pass`, `fail`, `unknown` or `limited` and `elapsed_ms` to a nonnegative integer or null. Timing medians require full coverage and are descriptive only. Never mark a rate limit as an incorrect answer. A benchmark envelope must match its nested pass, fail and unknown counts and exit code. This checks consistency, not authenticity: preserve the original trusted plan and captured files for independent re-grading.

**Check whether the reported capture digests match.**

```sh
agent-extensions detect baseline.json candidate.json --capture-digest-relation
```

The optional `reported_capture_digest_relation` is `same` or `different`
when two valid benchmark envelopes each report every trial graded (pass or
fail), with the same suite digest. It is `unknown` for a different suite,
any unknown trial, or a raw `ae.eval.v1` report without a capture digest.
Invalid reports still fail validation. Neither capture digest is printed,
no extra files are read, and the verdict, statistics and exit status are
unchanged. The preexisting report-file digests identify the JSON reports,
which can differ just because the run labels or dates differ.

A matching reported capture digest can flag accidental reuse of old exports,
but independent runs can also produce identical bytes. A difference could
come from a harmless annotation rather than new work or a changed score.
Only the envelope's consistency is checked here; capture digests are not
recomputed or authenticated. Keep distinct capture directories and verify the
original exports independently when freshness matters.

`paired_timing` gives equal weight to each task that passed every repeat in
both runs. For each eligible task it subtracts the baseline median from the
candidate median, then reports the median of those differences and counts of
faster, slower and tied tasks. It pairs tasks by ID, not repeat position.
The timing summary is null when an eligible task lacks timing or there are no
eligible tasks. The coverage counts stay visible. This is descriptive, not an
alert or a test: it excludes failed tasks and can miss changes affecting only
those tasks. It is not an overall speed estimate. Displayed medians can round
at very large durations. Run duration is not model inference latency unless
you captured that narrower measurement consistently. Valid timing values do
not change the outcome verdict.

- Supply distinct run IDs and increasing timestamps. Match provider, agent, model and pinned version, reasoning, prompts, context, toolset, sampler (including seed policy), harness, execution environment, limits and grader. Fingerprint canonical inputs with SHA-256, not secret-bearing raw prompts in reports. Record network and load conditions when relevant. Both model and model version must avoid explicit floating selectors: latest, unknown, floating, default, current, rolling, stable, auto or unpinned, alone or as a delimited suffix. This conservative rule rejects aliases even alongside a separate resolved version. Opaque identifiers and matching fingerprints are **not** proof the underlying model or conditions stayed fixed.
- Match all tasks with equal repeat counts. No dropping failed or slow cases. Missing trials or altered settings block inference. Repeated attempts belong within one independent task; identical prompt/context pairs cannot be split into extra cases.
- Preselect one comparison by default, or predeclare the fixed family below. The endpoint is paired task direction: compare passes per task, remove ties, use an [exact two-sided binomial sign test](https://www.itl.nist.gov/div898/software/dataplot/refman1/ch3/t_test.pdf#page=5) under independent fair signs. The [95% Wilson interval](https://www.itl.nist.gov/div898/handbook/prc/section2/prc241.htm) estimates the share of **changed tasks that worsened**, not the mean quality change. P-values below 1e-300 are upper-bounded, not rounded to zero.
- In one comparison, at least six **non-tied** tasks are needed for a possible alert: five losses with seven ties yield p = 0.0625. Compare `non_tied_tasks` with `minimum_non_tied_for_alpha`. `insufficient_tasks` means the whole suite is too small to reach the threshold even if all tasks change; larger suites with too many ties report `no_signal`, not equivalence. Require `p_two_sided < alpha` and an overall pass-rate change of ≥5 percentage points in the same direction for an alert. This is not sequential testing: unplanned looks, changing metrics or correlated task families can invalidate the nominal error rate. Use preregistered held-out tasks and an independent confirmation run. Cause and provider intent remain unknown.

Run `python benchmarks/evidence_calibration.py` to enumerate all sign-count probabilities for 12 independent tasks with three perfectly correlated repeats each. Under fair signs the **regression** alert rate is 1.93% vs 7.30% if repeats are wrongly treated as independent. At 75% task-loss probability the paired method alerts only 39.07% of the time: a small suite can miss real drift. This calculation assumes the stated synthetic distribution; it is not a measured production false-positive rate.

### Count independent task families, not unique hashes

Distinct prompt or context hashes do not make variants independent. A shared
source document, codebase flaw or setup can move their outcomes together.
The [exact paired sign test](https://pmc.ncbi.nlm.nih.gov/articles/PMC9447366/)
assumes independence across pairs under the null, not just distinct pair IDs.

Run `python -I -B benchmarks/detection_correlated_families.py` for an exact
synthetic control. Twelve independent families each contain four distinct
variants. All individual before/after outcomes change by one binary pass,
with fair change directions under the null. Within each family, with
probability rho the four variants share one fair sign; otherwise their signs
are independent. Here rho is also their pairwise sign correlation. For one
comparison the alert still requires a nominal two-sided task-level
p < 0.05 and a drop of at least five percentage points.

| Within-family sign correlation | Treat all 48 variant signs as independent | One preselected representative per family |
|---:|---:|---:|
| 0 (truly independent signs) | 1.47% | 1.93% |
| 0.25 | 5.07% | 1.93% |
| 0.50 | 8.65% | 1.93% |
| 1 (four copies of one direction) | 19.38% | 1.93% |

These are exact **false regression alert** probabilities for the synthetic
null, not measured production error rates. For example, if eight of twelve
fully linked families worsen, the two representations have the same
33⅓ percentage-point drop. Treating those as 32 of 48 independent losses yields
a nominal p = 0.0293; twelve family representatives give p = 0.3877.
Ten fixed comparisons still give a 7.30% false regression rate **per
comparison** in this perfect-correlation control when task units are wrong.
Multiplicity correction across comparisons cannot repair invalid p-values
within a comparison.

Before observing outcomes, write down what can share a failure and pin which
one representative from each independently sampled family goes into your primary
suite. Keep the rest of the variants as descriptive evidence. Do not choose
families or representatives after grading, or call different prompts repeated
attempts of the same input. A declared family can still share an execution-batch
or environment effect with other families. In that case, check independence
at the batch level and report descriptive changes when you cannot justify
calibrated inference. The script's separate family-majority control is valid
under this specific symmetric model, not a general correction.
[Winkler et al.](https://pmc.ncbi.nlm.nih.gov/articles/PMC4644991/)
describe why blocked analysis requires justified exchangeability assumptions.

### Plan multiple comparisons before the first run

If you predeclare a fixed family of 1–1,000 comparisons, pass its size
to **every** comparison. For example, for ten fixed checkpoints with one
predeclared endpoint at each, run:

```sh
agent-extensions detect baseline.json checkpoint.json --planned-comparisons 10
```

This applies a [Bonferroni threshold](https://www.itl.nist.gov/div898/handbook/prc/section4/prc463.htm)
of 0.05 divided by the family size. It changes neither the raw p-value nor
the 5-point minimum effect; the 95% loss-share interval is still a per-comparison
description, not a simultaneous interval. In the synthetic example above,
0.0078125 alerts in one planned comparison but not at the ten-comparison
threshold of 0.005. Nine unanimously changing tasks could cross that threshold.

Choose the family, endpoints, run dates and task sets before seeing results.
The CLI does not save the plan, count actual looks or prevent changing the
argument. This control assumes each comparison's p-value is valid. It does
not fix correlated tasks within a comparison, changed model/harness settings,
unlimited monitoring or a search for whichever result looks worst. The
default remains one comparison; an indefinite polling schedule is not one.

See [provenance checks and the refusal example](research/detection-provenance.md)
before using someone else's repeated runs as a measurement baseline.

Exit codes: **0** completed without an adverse signal; **1** definite failure, over-budget observation or observed regression; **2** invalid, unknown, incomparable or insufficient data. A mixed batch with any unknown uses **2** and reports separate counts. Preserve reports yourself; these commands store no history or telemetry.

### Check sensitivity before collecting data

A small benchmark can report no signal even when repeated tasks really do
change. Before collecting outcomes, run a few plausible scenarios:

```sh
agent-extensions detect-plan --tasks 100 --changed 20 --worse-percent 75 --repetitions 3
```

This does not run models or read results. It **conditions** on exactly 20 of
100 matched tasks changing in total pass count, with independent directions
and a hypothetical 75% chance that each changed task worsens. The sign gate
alone trips toward deterioration in 61.7% of that scenario. The full alert
also needs a drop of at least five percentage points across **all** trials.
With three repeats, the size of each change is unknown: depending on those
sizes, the full-alert probability spans 2.4%–61.7%. Each bound is reachable
under an extreme magnitude model, not a confidence interval. With one repeat,
each change has unit size and the bounds coincide.

If there are m changed tasks, k of which worsen, and r repeats per task, the
net number of lost passes is between k − r(m − k) and rk − (m − k). The command
computes the exact binomial tail for the required count of worsening tasks,
rounding only the displayed probabilities. Any probability rounded to zero or
one from an interior value is named in `rounded_to_probability_endpoint`. A
null threshold means no count could satisfy that gate in this scenario.
Conditional sign testing is
standard; see [Fay and Lumbard on matched pairs](https://pmc.ncbi.nlm.nih.gov/articles/PMC9447366/).
Use `--planned-comparisons` as you would for the eventual fixed comparison
family. Try ranges from an independent pilot for the hypothetical change count
and whole-number worsening percentage, not the outcomes you are testing. The
five-point rule is a threshold for the observed drop, not a confidence bound
on effect size. This command does not estimate the assumptions, account for
correlated tasks, or establish actual statistical power for a model or drift.
