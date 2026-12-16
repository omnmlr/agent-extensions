# Offline structured acceptance walkthrough

Use an installed Agent Extensions wheel from `ac450e2` or a later build that
supports pinned manifests and Profile Evidence. From a reviewed copy of this
kit, run:

```sh
/absolute/path/to/venv/bin/python /absolute/path/to/live_qualification/structured_fixture.py
```

The walkthrough uses a disposable Linux worktree, a synthetic subcommand
fixture, and the existing independently reviewed SQL grader. No provider
session, credential inspection, network request, paid usage or live approval
is involved. Do not reuse its test-only environment override for live work.

The first subprocess says it is done but reports one SQL row with an
incorrect total. Two operator-pinned rules outside the writable worktree
reject it. A second explicit invocation resumes the exact saved fixture
session and corrects the result and source query. Structured acceptance and
the independent read-only multi-dataset SQL grade then both pass. The summary
omits local paths and task/session IDs.

This is supplemental fixture evidence, not an amendment to the existing
live pilot or its receipt sanitizer. Structured checks on report output
are not proof that the SQL is correct; the independent grader is separate.

## Try the same task through selected worker dispatch

With a build that includes [selected Collaboration dispatch](../../docs/collaboration-worker.md)
and the current scripts, run the companion from your own Linux shell:

```sh
/absolute/path/to/venv/bin/python /absolute/path/to/live_qualification/selected_worker_fixture.py
```

It stages the same SQL task in a disposable coordinator checkout and uses an
actual linked worker worktree. It exports a handoff, prepares only the
reviewed objective, and submits the exact requested assignment even though
an earlier one is eligible. The earlier assignment remains queued and the
coordinator receives no candidate files. The submission is unverified and
does not contain a lease. A separate local grade checks the submitted artifact
digest and read-only SQL behavior before a different reviewer label approves
the exact attempt. Self-approval is refused.

To see how profiles affect two explicitly selected jobs, run the focused
source qualification from the repository root on Linux:

```sh
PYTHONPATH=src python -m unittest discover -s tests \
  -p test_runtime_collaboration.py -k observed_worker_overlap
```

The test holds the first fixture until the second can make a claim. On
`normal` (after the spacing interval) and `faster`, both fixture processes
start before the first exits. On `slower`, the simultaneous request is
refused for capacity and leaves the second job queued. A fresh explicit
request after the first exits and spacing has elapsed runs the second job.
The test checks process timestamps, submitted bytes, and separate review;
it does not measure provider speed or throughput.

Both walkthroughs use a local synthetic child, not a live agent. These
results do not qualify provider/model behavior, billing, cross-provider
dispatch, background execution, or OS read isolation. Use the documented
environment and explicit approval checks for any real provider run.
