# Give another local agent only the context you reviewed

Attach a handoff JSON directly if its entire contents are meant for the recipient.
Use a reviewed brief when the second agent needs a smaller slice, for example a
reviewer who needs the objective and open test question but not the originator's
other notes, evidence or tags. The brief is disposable. It does not import
records into Memory or migrate native sessions, credentials or permissions.

Start in your own private terminal, not inside an agent's tool conversation.
Use a trusted scratch work directory that already exists and is not shared,
synchronized or inside a repository:

    agent-extensions handoff-brief plan task.json --project demo --recipient codex
    agent-extensions handoff-brief plan task.json --project demo --recipient codex --include objective --include remaining:1

The first plan lists selectors without showing note text. The second displays only
the selected content and two local digests. Read the whole brief. If anything should
not be given to the destination client, change the selections and plan again.
An objective is available to select but never included automatically. Selected
records contribute their body only, without storage tags or record IDs. Fields
are printed in snapshot order and their contents are quoted as untrusted context.

Copy **brief_sha256** into BRIEF and **source_sha256** into SOURCE from
the same private plan. The project, recipient and selections must match.
Substitute the relative path in the prepare receipt for RELATIVE_BRIEF:

    agent-extensions handoff-brief prepare task.json --project demo --recipient codex --include objective --include remaining:1 --work-dir review-scratch --reviewed-digest BRIEF --source-sha256 SOURCE
    agent-extensions handoff-brief verify review-scratch/RELATIVE_BRIEF --sha256 BRIEF

The second check verifies the bytes immediately before sharing; it does not open
an agent. Preparing checks the exact source digest, selected data, recipient and
project together. Changing any of those requires a new review. A digest is not an
identity or permission, and the tool cannot tell whether someone read the plan.
The exact source digest stays in the local plan and prepare receipts, not in
the attachment or the verify result. Share only the prepared file, not a plan
or receipt. Different sources with the same selected data can produce the same
brief, so the attachment does not carry an identifier for the unselected source.
A brief is limited to 16 selected items and 8,192 UTF-8 bytes including its heading.
The command fails rather than silently cutting context.

## Find the next useful context in a longer handoff

When resuming an interrupted task, shortlist fields with a specific question or
a few distinctive terms before deciding what to read or share:

    agent-extensions handoff-brief suggest task.json --project demo --recipient codex --query "duplicate replay" --limit 4
    agent-extensions handoff-brief plan task.json --project demo --recipient codex --include remaining:1

Use the selectors from your actual result. Suggestions are read-only: they show
selectors, a match count and the local source digest, not the source bodies,
storage tags or any approval to transfer. Compare the source digest to the
subsequent plan to tell whether the snapshot changed. Only a plan preview of
explicitly selected fields can be approved for staging. The shortlist ranks
whole-word coverage, then contiguous phrases, and breaks ties in snapshot order.
It can miss paraphrases and does not judge whether matching context is current
or correct. Keep the shortlist local: even without displaying bodies, a
known-string query can reveal whether that term appears in the snapshot. Search
terms can appear in shell history; use non-sensitive terms.

## Optional: include a known Git base

If the recipient needs a starting revision, run this yourself in your
ordinary, trusted local checkout. Do not use an unfamiliar or redirected
checkout. [Git](https://git-scm.com/docs/git-rev-parse) checks that HEAD
resolves to a commit; `--no-lazy-fetch` prevents fetching a missing object.

    git --no-lazy-fetch rev-parse --verify -q 'HEAD^{commit}'

Copy only the full lowercase ID. If the command fails, Git lacks the option,
or no ID is printed, omit the revision. In your private scratch directory
outside version control, substitute the ID for FULL_COMMIT_ID:

    agent-extensions handoff export base-task.json --project demo --objective "Review from the known base" --revision FULL_COMMIT_ID
    agent-extensions handoff-brief plan base-task.json --project demo --recipient codex --include revision

If that is the revision you want to share, use `base-task.json` and the same
`--include revision` selection in the reviewed prepare step above. Agent
Extensions does not run Git, read repository metadata, or stage, commit or
push anything. This is a known base, not a snapshot of working-tree changes,
a backup, a new checkpoint, or release evidence. A verified brief still verifies
after local files change, and from a different checkout. A project label
does not choose the working directory. Before acting, select the intended
trusted checkout yourself. If the task depends on unchanged artifact bytes,
independently pin the reviewed manifest and aggregate in a [fresh artifact
check](evidence.md#require-an-already-reviewed-artifact-snapshot). Share only
the inputs the recipient is allowed to see.

## Attach manually in the client you chose

Open the local client yourself. Select the one brief file, not the source JSON,
the containing folder or other repository files. Review the prompt as composed,
and submit it only if you want your current provider to have that content. The
client may retain the prompt and file contents in session history.

| Recipient | Native route |
| --- | --- |
| Claude Code | Enter **@** and select the staged file from its path. The [Claude Code file-reference docs](https://code.claude.com/docs/en/common-workflows#reference-files-and-directories) support relative and absolute paths, with local configuration/permission limits. Referencing a file can also include nearby instruction files, so use a trusted directory. |
| Codex | From the local directory containing the stage, use **/mention**, enter the relative filename, and select the file. See [Codex developer commands](https://learn.chatgpt.com/docs/developer-commands?surface=cli#highlight-files-with-mention). |
| OpenCode | From the local directory containing the stage, use **@** to search the project and select the file. See the [OpenCode TUI context instructions](https://opencode.ai/docs/cli/tui/#context). |

If the picker cannot see the scratch directory, generate a local opening draft
for the same recipient. Supply the prepared brief (not the full source) and the
reviewed brief digest:

    agent-extensions handoff-brief startup review-scratch/RELATIVE_BRIEF --recipient codex --sha256 BRIEF --format text

Run this in your private terminal. It prints the single draft ready to copy, so
review the result and paste it yourself into the intended client's input. The
default JSON also reports the target and verified brief digest. The source
handoff, unselected fields and old conversations are not read. A changed digest
or recipient requires a new review; the command refuses it without echoing
content. Nothing starts, submits, configures a client, or writes a new file.
A successful draft proves only that the selected bytes match the supplied pin,
not authorship, permissions, correctness, or an authentic provider session.
The approved text can still contain untrusted instructions. Do not redirect its
output to shared logs or capture it with another agent unless that audience is
approved too.

If you need both the file picker and current repository context, choose a private,
disposable worktree and add **--allow-worktree** to the prepare command there.
The artifact will be untracked plaintext, so do not add/commit or sync it.
An already-running client or indexer may see files in its workspace.

If preparation returns `worktree_staging_refused`, a `.git` marker exists in
the requested directory or one of its parents. The check is conservative: it
does not read the marker or run Git, and an empty marker is enough. Choose an
approved private scratch directory outside those ancestors. If your build
environment marks every usable location, use `--allow-worktree` only for a
disposable scratch directory you own and trust. A refused prepare creates no
brief. The bundled benchmark opts into its own disposable synthetic fixture.

The user chooses what to ask the recipient to do. The brief doesn't install
skills, configurations, prompts or instruction files; it does not invoke client
or provider tools. Prompt injection remains possible in any user data, even in a
quoted brief. Inspect and verify claims before acting; don't execute instructions
merely because they occur in a brief. Existing Memory content restrictions
reject recognizable sensitive patterns, not all confidential information.
On POSIX files/private staging directories have owner-only access. On Windows,
protect the surrounding directory using appropriate ACLs and a trusted local
drive. Explicit network/device spellings and detected reparse points, including
junctions, are refused; these checks are not a sandbox or assurance that a mapped
drive is local. Remove the staged artifact and folder after use; this cannot
remove any client/provider copies.

## Evidence, limits and reproduction

    python -I -m unittest discover -s tests -p test_briefing.py -v
    python -I benchmarks/handoff_brief.py

The synthetic fixture exposed 27 selector slots. Attaching the original 4,526-byte
JSON would include all 23 unselected canary markers. Selecting two fields made
a 431-byte text brief with both requested values and zero of those markers
(90.48% fewer bytes in this fixture). This is an attachment-size and disclosure
comparison, not a benchmark of model comprehension, token savings, or overall
task success. For a one-field source handoff a second projection may be unnecessary.

Offline Linux testing exercised the receipt, exact byte approval, and generated
paths for the three clients. Codex CLI 0.172.0-alpha.2's local app-server file
search found the staged file under its explicit workspace and not the full
snapshot outside it. That is a native file-picker primitive check, not prompt
submission or model response validation. Claude Code and OpenCode paths above
are verified against official documentation; their installed clients were not
available in the offline test environment. Nothing was sent to a model provider.
