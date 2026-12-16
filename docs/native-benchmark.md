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
