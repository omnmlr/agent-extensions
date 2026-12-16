# Development acceptance checks

Use one exact commit for a qualification review. Passing development checks
does not approve a release, tag, registry upload, or new supported platform.

| Area | Reproduce before marking it verified |
| --- | --- |
| Package | Build from the allowlisted source in two private clean stages with the pinned backend. Compare the complete wheel digest. Install the verified wheel into a fresh environment and run detached fixtures. Record Python, OS, tools and all skips. |
| Host setup | Preview before applying. In a clean project, install a selected skill, reapply without edits, remove and repair it, then verify removal preserves user-owned files. Record native discovery by host version and permission mode. Mark invocation untested unless separately authorized and witnessed. |
| Persistence and collaboration | With selected disposable checks, interrupt work, observe the retained epoch and attempt, then inspect and resume the approved work only. Show that an old lease cannot accept a result and that a pending review prevents sign-off. Do not claim automatic restart or model dispatch from a manual recovery test. |
| Memory | Review a handoff and stage only selected fields. Confirm an altered source or stale attachment is refused. Use disposable stores to check compatibility with the preceding format, read-only behavior, scope and rollback. Do not infer user identity from an application ID, path or digest. |
| Verification and observability | Pin a policy independent of the generated files. Exercise matching, malformed, incomplete and stale examples. Record the baseline, comparability exclusions and the exact calculation before making a performance claim. Separate total tokens, rate and any estimated cost. |
| Perception | Use known local inputs to check alignment, negative controls, and real decoder behavior. Keep synthetic recognizer-process results distinct from actual recognition and native model inputs. Treat exported masks, frames and selected text as disclosures even when processed locally. |
| Permissions | Verify that preview writes nothing and explicit approved apply touches only the selected managed files and required project directories. Check task/memory state separately in the chosen local state directory. No default may launch a provider. Reproduce refusal of unsafe or modified local state without revealing its contents. Do not weaken container, host, OS or repository protections to make a test pass. |

Prepare the [pinned build requirements](../.github/build-requirements.txt)
in a clean Python environment. On the supported Ubuntu media runner, the
[detached wheel checker](../scripts/check_wheel.py)
can require both real-media fixtures and the separate fixture recognizer
process lane:

```sh
python -I scripts/check_wheel.py --require-media --require-asr-process --require-repeatable
```

Use trusted FFmpeg and ffprobe and a private temporary area outside the source
checkout. Other platforms need not have these fixture-process prerequisites.
For the latest results and known platform limits, see the
[qualification record](qualification.md).

## What an independent reviewer should be able to repeat

Provide the commit and tree, build inputs and hashes, commands, expected
output, actual output, adverse control and any remaining limits. If a job was
cancelled or skipped, do not replace its result with that of a nearby commit.
An independent review can share the same machine, but should state when it
does; it does not establish support in a different environment.

Keep real user data, credentials and account profiles out of fixtures and
repository history. When evidence cannot be shared safely, document a way to
reproduce it with public or synthetic material. Share the resulting review
package before any official release, and wait for the separate release decision.
