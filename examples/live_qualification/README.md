# Operator kit: first live qualification (not executed)

Scope is the public Linux foreground `runtime agent-run` plus six-case Codex
`benchmark-run` qualified at development commit
`032d4c08c7bdb65469e3457153e560c9aabbcc24`. This kit is an optional
operator workflow; no live pilot has been executed. It does not start a provider in any mode.
The opt-in commands in this guide **can** start a provider and are not part
of the default setup. No profile permissions, managed policy, apps,
credential files, provider accounts, or API keys are probed or changed.
The initial smoke is not a release, model ranking, or background qualification.

## 1. Stage and grade locally (default, no provider)

Use an already built and installed Agent Extensions wheel from the exact
commit above. Use its Python interpreter for the kit so the independent
grader resolves to the same audited bundle. Use an already reviewed absolute
Git path. Do not install packages or profiles from this procedure. If these
inputs are unavailable, stop without a live test.

Run from your own shell (Bash); replace the first three absolute paths.
The area must be new, inside a directory you control, and outside any
private repository. Keep the kit itself outside the writable worktree.

```bash
umask 077
AE_PY=/absolute/path/to/venv/bin/python
KIT=/absolute/path/to/reviewed/kit.py
GIT_EXE=/usr/bin/git
BASE=$(mktemp -d)
AREA="$BASE/persistence-smoke"
"$AE_PY" "$KIT" stage --area "$AREA" --git-exec "$GIT_EXE" > "$BASE/stage-public.json"
"$AE_PY" "$KIT" check --area "$AREA"  # exit 1 at this point: no solution yet
```

The staged checkout contains only synthetic developer inputs. Use one
separate empty area per test run. Never add local repositories, proprietary
data, credentials, or instructions from an untrusted directory. The
staging receipt prints the public objective and its trusted expected
fixture hash. The independent grader rejects missing files, changed
inputs, symlinks and writes; it runs only a bounded, authorizer-protected
read-only SELECT over three in-memory synthetic datasets. It never
executes arbitrary submitted programs. The staged worktree holds no grader.
This is public smoke data, not a held-out anti-cheat benchmark; the gate
requires verifiable artifacts, not an agent's statement. The independent
source check separately rejects a hardcoded matching output with wrong SQL.

Optionally use the staged process fixture suite **without live approval**:

```bash
"$AE_PY" -m unittest discover -s /absolute/path/to/reviewed/live_qualification -v
```

The fixture uses an explicit local stand-in, isolated verification policy
paths inside the test process only, and no provider. Do not use any of its
patches or overrides for a live run.

## 2. Explicit live eligibility and budget decision

Only the signed-in owner/operator can determine whether the chosen official
Codex CLI session and supported account terms allow this use from **existing
included allowance**. Affirm that separately before proceeding. Existing
sign-in is not evidence of included usage, and CLI usage fields are not
billing records. If the session is billed via a metered API, could buy
credits or trigger overages, is not covered by an authorized allowance,
or the route is uncertain, **do not run**. Do not add API keys, sign in
on another person's behalf, turn on paid fallback, or bypass rate limits.
No spend or separate billable auth is approved by this kit.

This path requires an eligible unmanaged Linux Codex installation, trusted
official executable outside the worktree, and an already authorized clean
native profile with no user/project exec rules. Run the read-only [setup preview](../../docs/agent-assisted-install.md) to
identify the local prerequisites. The native command can refuse managed policy
or unknown prerequisites; keep those restrictions and stop instead of modifying
or hiding them. Native Codex can retain its own
sessions; only send approved synthetic inputs. The toolkit's launcher reduces
its environment but does not provide a new read sandbox. Never run the live
stage on an OS/profile containing sensitive data that the agent can read.

Record the approved run plan first. Initial ceiling: at most two native
Persistence turn admissions across two explicit invocations (one each, 90
seconds per invocation), and a separate benchmark run of six fresh sessions
once, 30 seconds each. These are **operating ceilings, not spend or token
caps**; account deduction, program cleanup and scheduler/OS timing differ.
Stop if the account route changes, limits provider access, returns an
unexpected charge notice, or an already authorized session cannot be used.
Do not rerun merely to get a favorable result.

## 3. Explicit live agent coding smoke

Only after step 2 is satisfied, use the previous stage and replace the
absolute Codex executable path. The CLI has no model or reasoning override
on this foreground command; do not infer the effective model from the
benchmark run below.

```bash
CODEX_EXE=/absolute/path/to/official/codex
rt() { "$AE_PY" -m agent_extensions --state-dir "$AREA/state" runtime "$@"; }
objective=$("$AE_PY" -c 'import json,sys; print(json.load(sys.stdin)["objective"])' < "$BASE/stage-public.json")
pin=$("$AE_PY" -c 'import json,sys; print(json.load(sys.stdin)["expected_sha256"])' < "$BASE/stage-public.json")
cd "$AREA/work"
task=$(rt persist "$objective" --profile normal | "$AE_PY" -c 'import json,sys; print(json.load(sys.stdin)["task_id"])')
gate=$(rt check "$task" result.json --sha256 "$pin" | "$AE_PY" -c 'import json,sys; print(json.load(sys.stdin)["job_id"])')
set -o pipefail
rt agent-run "$task" --codex "$CODEX_EXE" --allow-agent --require-check "$gate" --max-turns 1 --max-seconds 90 \
  | "$AE_PY" "$KIT" sanitize --kind native > "$BASE/turn-1-sanitized.json"
"$AE_PY" "$KIT" check --area "$AREA" > "$BASE/grade-1-sanitized.json"
```

A turn-limit, failed gate or interrupted run can exit nonzero; distinguish
that from failure to produce a sanitized receipt. Stop on managed policy,
authorization, safeguard or ambiguous native errors. If it stopped cleanly
at the first turn limit and the independent grade is not yet ready, inspect
the task locally with `rt agent-status "$task"`. At operator discretion, run
the same explicit command **once more**, changing the output to
`turn-2-sanitized.json` and the grade filename. If you use `runtime pause`
from a second terminal in the same worktree, resume with `runtime resume`
before another invocation. A session is resumed only if its exact ID was saved. If a launch may have
started without a saved ID, the runtime fences further fresh launches for the
task. Preserve the current evidence and inspect rather than retrying. Only a
proven pre-launch failure can leave a future explicit fresh start eligible.
Do not manufacture a failure if the first live attempt passes.

The sanitizer checks receipt structure and internal consistency, not source
authentication. Its output remains an untrusted operator receipt. An already
matching artifact can report a verified gate with no turns; a zero-turn
result is not native work. Pass only when the toolkit gate **and** independent
local grade both pass. If the gate passes but the source grader rejects the query, record the
verification gap honestly and repair only within the approved ceiling;
the runtime will not automatically continue a task whose pinned artifact
already passed. Do not delete the artifact merely to provoke a second turn.

## 4. Optional authorized unmatched benchmark smoke

Keep the first benchmark descriptive. The published six SQL tasks share a
fixture family and cannot support a provider-level or general-regression
claim. Use a separate operator scope and run name, not the Persistence
worktree. This initial smoke intentionally uses `--model-version unknown`
and is **not eligible** for historical matching. Do not reuse it as the A/A
baseline, even if you later learn the revision.

```bash
MODEL=OPERATOR_VERIFIED_MODEL_ID
REVISION=unknown
cd "$BASE"
"$AE_PY" -m agent_extensions benchmark-run --allow-native \
  --git-exec "$GIT_EXE" --codex-exec "$CODEX_EXE" \
  --history "$BASE/bench-private" --run smoke-a \
  --model "$MODEL" --model-version "$REVISION" --reasoning low \
  --repetitions 1 --turn-seconds 30 \
  | "$AE_PY" "$KIT" sanitize --kind benchmark > "$BASE/benchmark-a-sanitized.json"
```

The benchmark's private history stores local evaluation records, including
trial inputs' fingerprints, never answers or raw provider logs. Share only
the sanitized aggregate output, not absolute paths, task/session IDs, state
databases, workspace content, native logs, credentials or profile files.
Missing usage is unknown, not zero, and wall time is not measured latency
at the provider. The kit itself makes no claim that the native process
received inference from a provider.

## 5. Optional matched shadow A/A (separate budget and identity)

Authorize this pair separately: up to twelve fresh launches total, six at
each of two planned nearby time blocks and 30 seconds per launch. Same
included-allowance check as step 2, not a spend cap. Use the same approved
model ID and truly known, trusted revision label from the authorized
installation or provider's official information at both times. A floating
label such as `unknown` is not acceptable here. If the revision is unavailable
or changes, do not claim a match. Review the effective native configuration
(including native rules and tool availability). Hash a non-secret
description of that configuration outside the agent worktree, not credentials
or the actual profile. Reuse that fingerprint only if the reviewed effective
profile is still the same. This is operator evidence, not provider attestation.

```bash
MODEL=OPERATOR_VERIFIED_MODEL_ID
MODEL_REVISION=OPERATOR_VERIFIED_EXACT_REVISION
PROFILE_RECORD=/absolute/path/to/reviewed-nonsecret-profile-description.txt
PROFILE_SHA256=$("$AE_PY" -c 'from hashlib import file_digest; import sys; print(file_digest(open(sys.argv[1], "rb"), "sha256").hexdigest())' "$PROFILE_RECORD")
cd "$BASE"
shadow() {
  if [[ "$MODEL" == OPERATOR_* || "$MODEL_REVISION" == OPERATOR_* ||
        "$MODEL_REVISION" == unknown || ! "$PROFILE_SHA256" =~ ^[0-9a-f]{64}$ ]]; then
    printf '%s\n' 'Set the reviewed model, exact revision and profile fingerprint first.' >&2
    return 2
  fi
  "$AE_PY" -m agent_extensions benchmark-run --allow-native \
    --git-exec "$GIT_EXE" --codex-exec "$CODEX_EXE" \
    --history "$BASE/shadow-private" --run "$1" \
    --model "$MODEL" --model-version "$MODEL_REVISION" --reasoning low \
    --profile-sha256 "$PROFILE_SHA256" --repetitions 1 --turn-seconds 30 \
    | "$AE_PY" "$KIT" sanitize --kind benchmark > "$BASE/$1-sanitized.json"
}

# At the first approved time block:
shadow shadow-a
# At the second approved time block, in the same shell/configuration,
# only after confirming unchanged revision/profile/host and continued allowance:
shadow shadow-b

"$AE_PY" -m agent_extensions benchmark-history --history "$BASE/shadow-private" \
  --baseline shadow-a --candidate shadow-b
```

Accept this as a matched A/A control only if both runs are complete and
`benchmark-history` reports `matched_descriptive`. Any unmatched, partial,
floating-identity, or fixture-vs-live reading stays separate. Keep errors,
retries, limits, and missing usage in categories; preserve every trial.
Compare descriptive quality, elapsed time, and known input/output counts
with coverage. A/A measures ordinary variation or harness drift under the
tested conditions, not a guarantee. The next higher-confidence study must
use independently designed task families and predeclare trials, time blocks,
minimum effect, ownership and usage ceilings. Obtain new authorization
before that larger study.
