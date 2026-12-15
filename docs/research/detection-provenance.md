# When published runs are not a matched model comparison

In a bounded December 2026 review of benign coding and math evaluations, we
found useful public repeats but no pair that independently established the
same pinned model, inputs, sampler, grader, harness and execution conditions
on two dates. No test items, model outputs or provider calls were imported.
This is not an exhaustive survey or a result about any model's performance.

| Public example | What it supports | What is missing for this stricter use |
| --- | --- | --- |
| [LiveNerf protocol](https://github.com/ninjahawk/livenerf/blob/main/PREREGISTRATION.md) and [dated rows](https://raw.githubusercontent.com/ninjahawk/livenerf/main/results/daily.csv) | A repeated check of a served product with a fixed published protocol. | The published controls do not establish identical effective sampling and serving conditions. [Anthropic's versioning documentation](https://platform.claude.com/docs/en/about-claude/models/model-ids-and-versions) distinguishes a pinned API model ID from the infrastructure serving it. A dateless ID is not necessarily an alias. |
| [Same-GPU HumanEval rerun](https://github.com/Abelo9996/sampling-or-coordination/blob/main/protocols/REV3_RERUN_PROTOCOL.md) | A real attempt to compare 164 matched benign function tasks, with grader agreement checked on earlier programs. | The original Docker grading and the macOS rerun grader are not the same execution conditions. Agreement on a recorded sample helps, but does not turn them into identical environments. |
| [Published 2023 arithmetic comparison](https://hdsr.mitpress.mit.edu/pub/y95zitmz/release/2) | A real comparison between dated GPT versions. | It deliberately compares different snapshots, so it cannot answer a same-snapshot question. |

## Record enough evidence before comparing

1. Before collecting results, fix the panel, grading policy, run dates and
   repetition/seed schedule. Pin the model and tokenizer, rendered prompts,
   tools, output limits, runner, grader and environment, including relevant
   cache settings. Record deliberately absent settings separately from unknown
   ones. Do not hash a placeholder and call that provenance.
2. Keep the full set of task and repeat IDs. Record whether each run was
   attempted, scored, limited, timed out or otherwise incomplete. Do not
   compare a subset selected because both runs happened to complete it.
3. If pinning a served system is impossible, call it a served-product canary
   and describe what was actually held constant. Do not interpret a detected
   difference as evidence of changed weights or deliberate degradation.

`detect` checks that declared fingerprints match and that report timestamps
are ordered. It does not authenticate a publisher's provenance, require two
different calendar dates, or control how a run was collected. Treat those as
preflight requirements when they matter to the study.

## Reproduce the refusal checks offline

With this toolkit installed in a disposable environment, run:

```sh
python -I -B examples/detection_provenance.py
```

The example invokes the installed CLI on three synthetic cases: changed grader
and missing task, missing sampler, and an explicit unknown outcome. All return
exit 2 and none has a paired effect estimate or p-value. These checks support
the verifier's behavior, not the real performance of any model. There is no
network call, third-party execution or published output data in the example.
