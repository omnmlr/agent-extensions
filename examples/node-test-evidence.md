# Check reported tests without copying runner output into a chat

The test runner's zero exit alone is not an acceptance decision. Node can
successfully exit when a test was skipped or marked TODO. This example passes
only a validated, bounded count summary to Agent Extensions and checks it
against a separate manifest. It does not upload logs or run tests for you.

## Repeat the example

Use a trusted checkout, the installed Agent Extensions CLI, and an installed
Node.js (verified with 24.24.0). These commands run only the two included test
files. From the repository root in a POSIX shell:

```sh
(
unset NODE_OPTIONS || exit 2
example="$PWD/examples/node-test-evidence"
out=$(mktemp -d) || exit 2
if node --test --test-reporter="$example/reporter.mjs" \
  "$example/first.test.cjs" "$example/second.test.cjs" > "$out/node-summary.json"; then
  runner_exit=0
else
  runner_exit=$?
fi
if agent-extensions verify "$example/manifest.json" --root "$out" \
  --pin e7730e9b08a3f16a57d0061f731ede639c7adee39351b1d6fe5d2bcf8afc4c36 \
  --evidence-digest; then
  verification_exit=0
else
  verification_exit=$?
fi
printf 'Test runner %s, verification %s\n' "$runner_exit" "$verification_exit"
test "$runner_exit" -eq 0 && test "$verification_exit" -eq 0
)
```

Expect `0, 0`. The example pin belongs to this exact checked-in fixture policy,
not a real project's test requirements. In a real review, set and pin the
acceptance requirements separately from the producing agent, choose the tests
and revision yourself, capture the runner's actual exit, and use a new private
export directory. Never reuse an old report merely to make a gate pass. The
last line succeeds only when both commands exit successfully.

Observed controls on the same two-file layout:

| Second file instead contains | Node exit | Verification exit |
| --- | ---: | ---: |
| One passing test | 0 | 0 |
| One failing assertion | 1 | 1 |
| One skipped test | 0 | 1 |
| One failing TODO test | 0 | 1 |
| Report file missing | Not asserted | 2 |

An interrupted native fixture emitted no summary. If the shell created an
empty report file, verification rejects it as invalid JSON (exit 1). Check
both process statuses rather than treating either one as sufficient.

The reporter uses the documented [Node cumulative summary](https://nodejs.org/download/release/v24.20.0/docs/api/test.html#event-testsummary),
not a reconstruction from per-file events or a guess based on the text
reporter. It includes no filenames, test names, durations, diagnostic messages,
stack traces or captured stdout/stderr in its summary. Run its separate stream
controls with `node --test examples/node-test-evidence/reporter.test.mjs`.

The manifest confirms reported counts and success, not test identity, actual
execution, provenance or a complete suite. On Node 24.24.0, an independent
filter control excluded a test callback yet returned the same two-pass JSON.
This fixed recipe lists both files without filters and clears `NODE_OPTIONS`
inside the subshell. Keep approval tied to the independently chosen unfiltered
runner command and revision. Do not use this receipt to prove selection or
coverage, or substitute it for full diagnostics when investigating failures.
