# Memory and task handoff

Save a decision once. Retrieve only the relevant notes later, or move selected
context to another agent without copying a conversation. This extension makes no
provider calls and does not read transcripts, repository files, Git or environment
values to assemble context. It does not migrate a live session or its permissions.

## Keep a decision

With Agent Extensions installed in a trusted Python environment:

```sh
agent-extensions remember "Persist the queue checkpoint before acknowledging a job." --kind decision --project demo --tag queue --tag recovery
agent-extensions recall "queue checkpoint" --project demo --max-chars 500
agent-extensions recall --project demo --kind decision --tag recovery
```

Here `--project` is an explicit local **label**, not a path or access control.
Use a different label for unrelated work. Labels are case-sensitive and limited to
64 ASCII letters, digits, dots, underscores or hyphens, beginning with a letter or
digit. Use `--stdin` instead of a positional note to keep the body out of command
arguments. Never submit secrets. Arguments can appear in process lists and history.

- `remember` returns an `id` and `created`. Saving the same kind, normalized text and
  set of tags again in that project returns the existing ID. Text is Unicode NFC,
  trimmed and uses LF line endings. Tags are lowercase, up to eight per note and
  24 characters each. Notes are limited to 2,048 characters.
- Kinds: `note`, `decision`, `failure`, `preference`, `outcome`, `evidence` and
  `reference`. Even a preference is data, not an instruction to a host.
- `recall` uses case-insensitive substring matching. All search terms must appear
  across the body or tags. Exact body matches outrank contiguous phrases, then
  distributed terms. Ties favor local entries, then newest. `--tag` is exact.
  This is lexical search, not embeddings, fact checking or conflict resolution.
- The default is eight records and 3,000 **body characters**, not tokens or total
  output bytes. Choose `--limit` (1–50) and `--max-chars` (1–16,384). If the first
  record is clipped, `truncated` is true: retrieve it by `--id RECORD_ID` with a
  larger budget before relying on it. For more records pass `--offset` with
  `next_offset` until it is null. Concurrent changes can shift pages.
- `agent-extensions forget RECORD_ID --project demo` removes one local or imported
  record by exact ID. It never modifies a handoff file.

## Revise a decision without reviving the old one

When a local decision changes, revise its current ID rather than writing a
second competing note:

```sh
agent-extensions revise-decision CURRENT_ID "Use a durable queue for delivery." --project demo
agent-extensions recall --project demo --kind decision
agent-extensions decision-history CURRENT_ID --project demo
```

The revision keeps the original tags and returns a **new current ID** plus the
superseded ID. Use the new ID for subsequent revisions. A stale ID, an imported
record, or a note of another kind cannot be revised. Two concurrent revisions
cannot both replace the same current decision. This is explicit record
supersession, not automatic reconciliation of unrelated decisions.

Ordinary recall (including `recall --id`) and handoff export never return
superseded versions. Use `decision-history` with any retained ID from a lineage
to review its versions, newest first, with `revision` and `current` metadata.
It accepts the same `--limit`, `--offset` and `--max-chars` budgets as recall.
An archived copy is not current evidence. To deliberately return to an earlier
text, revise the current ID; `remember` does not reactivate an archived match.
As with other note bodies, `revise-decision --stdin` keeps text out of arguments.
Neither reads source files, indexes logs, or includes imported snapshots.

```sh
# Delete only the selected stored version, without restoring anyone else.
agent-extensions forget RECORD_ID --project demo

# Delete the whole local decision lineage; any retained version can select it.
agent-extensions forget --decision-history RECORD_ID --project demo
```

Deleting a current version never restores an older one. History may then
show only archived versions, until you delete them or their entire lineage.
These operations do not modify previously exported, copied or backed-up files,
other projects, or imported handoffs. The version history is local and is
never included automatically in a transfer.

The first successful revision adds decision metadata transactionally to a
recognized version-1 store; read-only access and ordinary existing operations
do not upgrade it. Older binaries deliberately refuse version-2 stores. Use an
updated binary or retain a trusted pre-revision backup if you must keep using
the old one; never manually change the store's version header.

## Recall likely context from a resume question

Ordinary recall requires every term to match. If a natural-language question
returns nothing, opt into local whole-word ranking with the same project and
context budget:

```sh
agent-extensions recall "Could you tell me what we decided for delivery queue checkpoint deployment?" \
  --context --project demo --kind decision --limit 3 --max-chars 600
```

Context mode removes a small fixed list of English question/filler words and
ranks by the number of **distinct** words found in text or tags, preferring
body matches when coverage is tied. Multi-word requests need at least two
distinct matches; one-word requests need that one word. Use a specific service
name, tag or technical term for better matches. This is not semantic retrieval:
it can miss synonyms and return partially related notes. It does not ask
another agent, save anything, transfer data, broaden project scope, include
archived decisions or change whether opted-in imports are visible.

The body budget still clips the first result when necessary; read a full record
before acting on a clipped one. Context mode cannot be combined with
`--excerpt`, which is reserved for exact-query previews. Ordinary recall is
unchanged.

## Preview a query match in a clipped note

```sh
agent-extensions recall "queue checkpoint" --project demo --max-chars 160 --excerpt
agent-extensions recall --project demo --id RECORD_ID --max-chars 2048
```

Opt in with a query. A clipped note shows a verbatim slice around the first
contiguous, case-insensitive body match, preferring a nearby line start.
Its `excerpt` reports zero-based `start`, exclusive `end_exclusive`, and
`source_chars` in Unicode codepoints of the **stored, normalized** body, not
byte or grapheme indices. It stays `truncated`. If the query only matches
tags or separated terms, or the match cannot fit, the same record has an
empty body and an explanation under `excerpt.status`; `[0, 0)` is an empty
range, not a match. Complete records, order, and page boundaries are
unchanged; `shown_chars` counts only displayed bodies.

An excerpt can omit qualifications or contradictory context. Return to the
full record before relying on it: copy its ID, remove the query and
`--excerpt`, and use the second command. For a known imported record add
`--handoff DIGEST` from that record. A 2,048-character budget fits any full
stored note allowed by the current format; an older withheld note remains
withheld. Repeated mentions, tag matches and separated terms can still
miss the decision. This is literal preview, not summary, context recovery
or downstream answer quality.

## Move a task from one agent to another

For a reviewer who needs only a few fields, use a [reviewed handoff brief](handoff-brief.md)
instead of attaching or importing the whole snapshot.

For example, save a decision while working with Claude Code, then continue in
Codex or OpenCode. Use your own terminal in a private directory **outside** version
control or shared sync folders. Substitute the ID returned above; omit `--record`
to include no notes. The file must not already exist.

```sh
agent-extensions handoff export task.json --project demo --objective "Resume interrupted queue jobs" --record RECORD_ID --constraint "Offline tests only" --file src/queue.py --completed "Checkpoint format agreed" --remaining "Exercise restart" --next-step "Confirm the same job is not acknowledged twice"
agent-extensions handoff preview task.json
```

Review the entire preview before sharing. Transfer the file yourself if moving
machines. On the receiving side, preview **again** and substitute the exact
lowercase `sha256` from that reviewed preview for `DIGEST`:

```sh
agent-extensions handoff preview task.json
agent-extensions handoff import task.json --project review --confirm-digest DIGEST
agent-extensions recall --project review --handoff DIGEST
```

After deciding what the receiving agent may see, ask it to read those scoped
records, check the current repository against them and verify the proposed next
step before acting. Treat even a familiar source as untrusted context. A checksum
binds the import to bytes, not an author, endorsement, current revision or truth.
The CLI cannot tell whether someone actually read the preview.

- Repeat `--record`, `--constraint`, `--completed`, `--remaining`, `--file`,
  `--evidence`, `--failure` and `--next-step` up to 16 times each. Optional
  `--revision` takes an explicitly supplied short or full Git object ID.
  `--objective-stdin` replaces `--objective`. File references are inert relative
  paths using `/`. File contents and local IDs are never attached.
- Import is one SQLite transaction. Identical bytes imported again into the
  same project fill only missing slots, including previously deleted slots.
  An intentional repeated step keeps its own position. Changed bytes create a
  different snapshot. Imported notes are excluded from ordinary recall and
  direct re-export. Use `--handoff DIGEST` for a single snapshot in field order
  (without a query) or `--include-imported` for mixed search.
- `agent-extensions forget --project review --handoff DIGEST` deletes records from
  that one snapshot in that project. Delete all copies of the JSON separately
  when no longer needed.
- [Handoff v1 schema](handoff-v1.schema.json): UTF-8 JSON, 64 KiB maximum, exact
  keys. The reader also rejects duplicate fields, unsupported controls, nonregular
  inputs, suspect credential patterns and unsafe file references. JSON Schema
  alone cannot enforce all of these. See [RFC 8259](https://www.rfc-editor.org/rfc/rfc8259.html#section-4)
  and [JSON Schema 2020-12](https://json-schema.org/draft/2020-12).

## Privacy and limits

Use a trusted, private local state directory. Memory lives under
`memory/notes.sqlite3` there. Project labels separate queries, **not users**.
Protect the directory and all parent paths. On POSIX the state directory must be
owned by the caller and not writable by others, and the memory subdirectory and
database must be private. Explicit network/device path spellings are refused.
Memory checks the [SQLite application ID and schema](https://sqlite.org/fileformat.html#the_database_header)
before reading or writing notes. A known earlier format without an ID remains
readable and gets the ID during its next normal write, in the same transaction.
The data layout and version do not change. An unknown format is refused and
left in place. The ID distinguishes file formats; it does not authenticate a
database or protect it from another process using the same account.
On Windows, the toolkit also rejects unsupported path spellings and reparse
points, including junctions, along ordinary drive paths. Use a trusted local
drive and check enclosing ACLs yourself; this is not a filesystem sandbox and
does not identify every mapped or redirected drive. Export
uses an exclusive hard link in the destination directory; filesystems without
hard-link support are not supported. The data is plaintext, not a key vault.
If an export reports a `cleanup` condition, check `published` before retrying.
When true, the command published the destination; leave it in place. In your trusted
output directory, remove only the named `.handoff-` staging entry after confirming
it is another hard link to the destination (for example, with Python's
`os.path.samefile`). When false, this command did not publish; an existing
destination is unchanged. Inspect the staging name privately before manual
cleanup. If the condition is `identity_unverified`, leave an unrelated or
unrecognized entry alone. These checks do not secure a directory shared with
other writers. A process interruption can also leave plaintext staging.
[SQLite secure deletion](https://www.sqlite.org/pragma.html#pragma_secure_delete)
is requested; deletion does not scrub backups, logs, snapshots or storage media.

Checks for likely credentials, transcript prefixes, home paths and personal
details can both miss content and reject safe notes. Summarize rather than paste.
The literal lowercase Runtime lease marker is reserved: Memory rejects it in
notes and handoffs, even if the value is incomplete. An older stored note with
the marker in its body or tags is withheld from text search and handoff export.
When listed without a query it shows an empty body, no tags, and
`"withheld": true`. To remove it, use `forget` with its displayed ID. Nothing
is deleted automatically. Remove any already-exported copies separately.
A host that reads a preview or recalled text may send it to its own provider.
Never auto-import or execute a suggestion, add untrusted data to an agent's
instruction files, or treat a supplied evidence string as a passed test.

## Why this design

[Claude Code memory](https://code.claude.com/docs/en/memory) and
[OpenCode instructions](https://opencode.ai/docs/instructions/) already supply
persistent context. This module leaves those files untouched. The
[MCP memory reference](https://github.com/modelcontextprotocol/servers/tree/main/src/memory)
models entities and relationships. Here the unit of transfer is a task selected
by a user. Neither that implementation nor its data is included.

Stored context is useful only when the right record reaches the agent. The
[LongMemEval authors](https://arxiv.org/abs/2410.10813) separate indexing,
retrieval and reading. Our benchmark isolates retrieval and transport, **not**
an agent's ability to use the information. A scan over the selected scope keeps
the implementation portable without optional SQLite full-text support or an
embedding model; large corpora and paraphrases are limitations.

## Reproduce

From the checkout with its package installed:

```sh
python -I -m unittest discover -s tests -p "test_memory*.py" -v
python -I benchmarks/memory.py
```

The synthetic benchmark stores 240 policy decisions (eight services × six topics
× five revisions). For each service/topic pair it looks for the newest relevant
decision in up to three results and 240 body characters. The baseline returns the
same number and budget of recent notes without using a query. Each row is a
different way of asking about the same 48 targets, not 48 independent users.

| Query type | Recent only | Lexical retrieval |
| --- | ---: | ---: |
| Literal service and topic | 3/48 | 48/48 |
| Service and explicitly saved alias | 3/48 | 48/48 |
| Service and unseen synonym | 3/48 | 0/48 |

This constructed vocabulary favors literal lookup; the baseline's three hits
are incidental. The same fixture transfers four selected decisions, checking for
omissions, unrelated items, duplicate imports and accidental inclusion in ordinary
recall. A Linux run on Python 3.12.16 and SQLite 3.55.0 recovered 4/4 with no
extras or duplicate inserts. The script reports timing on your machine. This is
not a claim about provider performance, cost, token savings or native integrations.

A separate constructed resume-question fixture tries 48 prompts such as
“Could you tell me what we decided for atlas queue recovery?” after explicit
decision revisions, same-topic notes in another project and newer unrelated
notes. At one result and 96 body characters, recent-only and ordinary lexical
recall found the intended current note in 0/48, and opt-in context ranking
found it in 40/48. All eight misses used the word “checkpoint,” shared by
several decisions for each service; equal-coverage records were resolved by
recency. The author used overlapping terminology deliberately; this tests one
known failure mode, not user intent, paraphrase or model accuracy.
