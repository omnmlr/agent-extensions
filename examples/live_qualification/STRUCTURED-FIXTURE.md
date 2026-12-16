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
