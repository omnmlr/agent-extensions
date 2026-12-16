# Run a local Codex benchmark

The introductory suite asks Codex to write SQL for six synthetic commerce
problems (aggregation, missing rows, ties, and running totals). Each attempt
starts a fresh native session in a disposable Git workspace. The judge compares
the submitted query's ordered results with an independent answer across three
datasets. A successful CLI exit and a claim of completion do not pass a case.
No benchmark outcome has been measured against a live provider by these tests.

```sh
agent-extensions benchmark-run --allow-native \
  --git-exec /absolute/path/to/git --codex-exec /absolute/path/to/codex \
  --history ./local-evals --run baseline --model YOUR_MODEL_ID \
  --model-version unknown --reasoning low --turn-seconds 30
agent-extensions benchmark-history --history ./local-evals
```

Use the official, locally authorized Codex CLI on Linux and Git. The opt-in
flag lets the CLI use the caller's available provider allowance; the wall-clock
limit is not a token or billing cap. The default is six sessions with a
30-second limit each. Use an isolated, trusted Codex home. Do not commit the
history folder. No private repository content is fed into the bundled suite.
The runner keeps only structured outcomes and reported usage (when available),
not prompts, answers, raw transcripts, or session IDs *in its own history*.
Codex may independently retain session data in its own home. Billing is
not observed. A `measurement` label and executable hash record what the
local runner observed or selected; neither proves that the executable is
an official build or that an actual provider served the request.

Select trusted absolute paths for both executables; the benchmark doesn't
search `PATH` for Git or forward the caller's environment into Git workspace
initialization. The report records SHA-256 for both selected executables. With a known effective
Codex policy, prepare a reviewed non-secret description of the native
configuration and pass its SHA-256 as `--profile-sha256`. Include relevant
managed policy and native rules/tool availability, not credentials. This is
an operator label, not runtime verification of system policy. Omitting it
disables historical matching.

When a pinned model revision is actually available, record it rather than
`unknown` and rerun with the same model, revision, reasoning, harness, limits
and environment under a new run name. The most recent compatible complete
baseline is selected automatically from up to 512 scanned history entries; a specific pair can also be selected:

```sh
agent-extensions benchmark-history --history ./local-evals \
  --baseline baseline --candidate later
```

If you have a later run ID but do not know which older record is compatible:

```sh
agent-extensions benchmark-history --history ./local-evals --for-run later
```

This read-only inspection lists eligible older baselines and explains blocked
pairs (for example, different model settings, incomplete trials, or a run
recorded in the same second). An `environment_sha256` mismatch can include
host/runtime or reviewed profile changes; the report does not guess which.
It recommends the most recent eligible run
**within the 512-entry scan**, not necessarily the entire directory, and
returns a copyable `compare_argv` for that pair. Lists show at most 12
rows per group with counts for the scan. Inspection performs no comparison,
provider call, statistical inference, or history write.

The existing `detect` also accepts the standalone `report.json`
from each run. The model revision is an operator-supplied label, not a
server attestation. Unknown/floating revisions and mismatched inputs do not
produce a matched historical verdict. Runs started in the same UTC second are intentionally not ordered against each other. Missing or failed native launches are
not scored as wrong model answers. Unchanged results are not proof of
equivalence. These public tasks are related and may be known to the model;
they are a smoke test, not a representative or truly held-out model benchmark.
For bundled SQL reports, history and `detect` report descriptive pass-count
deltas only, without a significance verdict. Previously stored reports remain
readable and trial records are not rewritten. An observed difference does not
establish that a provider changed a model.

## Preview before using your allowance

```sh
agent-extensions benchmark-run --preview --plan lightweight
agent-extensions benchmark-run --preview --plan sql --repetitions 3 --turn-seconds 60
```

Preview lists the exact bundled tasks and fresh sessions per family, with the
per-turn limit and the total scheduled turn time if every session runs up to
its limit. Setup and cleanup can make wall time longer; early stopping can
make it shorter. The number is not a token or billing cap. This command can
run on any supported CLI platform and does not launch Git or Codex, check
credentials or model identity, or create history. Use a separate
`benchmark-run --allow-native` command to execute on an eligible host.

## Task-family plans

Use `--plan lightweight` for three fresh sessions (one task per family,
one attempt per task, 30 seconds per attempt; up to 90 seconds of native
turn time). Use `--plan standard` for twelve sessions (two tasks per
family, two attempts each, 60 seconds per attempt; up to 12 minutes of
native turn time). Workspace setup and cleanup add small overhead. These
plans do not accept custom repetitions or turn limits; use the original
`--plan sql` with those options for the single-family suite.

- **SQL:** synthesize queries, graded on three datasets using read-only SQLite.
- **Configuration:** repair a typed production configuration and resolve a
  layered staging config. Grading checks exact JSON semantics, not formatting.
- **API contracts:** reason about request idempotency and lease fencing. The
  runner compares typed JSON to fixed reviewed answers; it does not run
  submitted code or trust what the agent says it achieved.

The family plans are fixed before launch; no favorable task subset is picked
after execution. The local report fingerprints the plan, task inputs, family
membership, grading rules, and limits. The history and `detect` commands
compare like-for-like runs and show descriptive deltas by family; a limited
or unknown trial isn't a wrong answer and withholds the corresponding delta.
No significance or general regression claim is made for these public,
related cases. Previous SQL reports remain readable, but a changed harness
hash blocks cross-version matches. A small observed difference is a prompt
to investigate, not evidence of provider intent or a representative model score.

Before spending allowance on a historical repeat, preview the intended run
against a named baseline:

```sh
agent-extensions benchmark-run --preview --history ./local-evals \
  --baseline baseline --run later --plan lightweight --model YOUR_MODEL_ID \
  --model-version PINNED_REVISION --reasoning low --profile-sha256 REVIEWED_DIGEST
```

Use the same plan and limits as the baseline. Historical preview requires
Linux, like execution; the basic workload preview remains portable. It reads
the saved report without writing state or starting Git or Codex. It reports
known blockers (for example, different plan limits, changed local environment
fingerprint, incomplete baseline, or an unpinned revision). A result of
`no_checked_mismatch` is not a promise of comparability: executable identity,
effective native policy, provider revision and eventual trial coverage are
not tested. After reviewing the preview, use a separate invocation without
`--baseline` or `--preview`, and explicitly supply `--allow-native` and the
trusted executables if you intend to use provider allowance. Earlier releases
may have different harness fingerprints and require a fresh baseline.
