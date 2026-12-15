# Qualify a local speech adapter

This is an **opt-in local measurement**, not a published model score. It
requires the [experimental speech bridge](perception-asr.md), FFmpeg, ffprobe,
a vetted recognizer and model, and recordings you may process. No data set,
recognizer or weights are fetched. No transcript or reference text is printed.
The process necessarily reads both in memory. Treat results as private, too:
a one-clip aggregate can disclose that clip’s timing or error count. Run in a trusted terminal
outside shared logs and keep the private inputs and manifest out of Git.

## Prepare a small set

Use 1–8 distinct PCM WAV files (16 kHz, 16-bit mono; 50 ms to 60 s, ≤2 MiB
each). Put a UTF-8 JSON array of at most 128 KiB beside them. Use only local
basenames beginning with a letter or digit and containing ASCII letters,
digits, dots, hyphens or underscores; use lowercase `.wav`. No direct symlinks,
hardlinks, duplicate PCM, traversal, model options or arbitrary metadata.
Example format only:

```json
[
  {"file":"one.wav","group":"speech","reference":"open the folder","start_ms":300,"end_ms":1300},
  {"file":"quiet.wav","group":"silence"},
  {"file":"instrumental.wav","group":"music"}
]
```

* For each `speech` clip, choose one utterance with an independently checked
  reference of 1–256 words and integer millisecond onset/end inside that file.
* Use `silence` for no intended audio and `music` for instrumental music, with
  **no speech or vocals** in either group. The script trusts the labels. An empty
  reference on a `speech` clip is an error, not a negative example.
* Agree on the evaluation set, transcription style and language **before**
  looking at results. Do not tune against a set and call it held out. Record
  platform, CPU, FFmpeg version, file identities and authorization privately.
  Exact duplicate detection cannot establish speaker or task independence.
* Run separate sets per language or recording condition. Eight recordings are
  a smoke test, not representative accuracy or statistical evidence of drift.

## Run from a checkout

Set the variables to your authorized **absolute** local paths and independently
trusted SHA-256 values, per the speech bridge instructions. Verify the manifest
and every clip before confirming authorization. This uses the full text inside
the scoring process even though the aggregate does not contain it.

```sh
PYTHONPATH=src python benchmarks/transcription.py "$PRIVATE_MANIFEST" \
  --authorized-local-inputs --language en \
  --whisper-cli "$WHISPER_CLI" --cli-sha256 "$WHISPER_CLI_SHA256" \
  --model "$WHISPER_MODEL" --model-sha256 "$WHISPER_MODEL_SHA256"
```

Exit 0 means every invocation returned usable data, **not** that accuracy is
good. Exit 1 reports one or more failed trials, still counted in the aggregate.
Exit 2 is a preflight, input or cancellation error. There is no retry. A known
recording change, mismatched reference length or output over 512 words counts
as a failure. The decoder and recognizer timeouts apply **per clip**, not to
the batch. Model hashing adds disk I/O on each call.

## Interpret the result

* Every group reports attempted, completed and failed clips, total and completed
  audio seconds, and wall seconds across all calls. The real-time factor is
  wall time for **completed calls only** divided by their audio duration.
  Per-call time includes repeated pin checks, FFmpeg, recognizer launch and
  parsing. It excludes one-off manifest/configuration validation and scoring.
* `wer_completed` is **pooled** (substitutions + deletions + insertions)
  divided by reference words for completed speech clips. Align each clip
  separately using unit-cost Levenshtein distance. Casefold, normalize to NFC
  and split on whitespace; preserve punctuation and diacritics. Exact matches
  take priority, then ties prefer substitution, deletion, insertion. This is
  unsuitable for scripts without whitespace word boundaries. WER can exceed 1.
* An empty accepted result deletes all expected words. A failed trial has **no
  usable hypothesis**. `wer_if_failures_empty` additionally treats each failed
  speech clip as all deletions, over **all** reference words. This hypothetical
  sensitivity check is not a guarantee or upper bound. Report both numbers
  alongside failure counts. No denominator yields JSON `null`, not 0.
* Timing is the median absolute difference in seconds between the first
  recognizer start and reference onset, and between the last recognizer end
  and reference offset. `scored_envelopes` counts all completed speech clips
  with segments, including wrong words. Empty results have no boundaries.
  These are utterance envelopes, **not** word alignments.
* For `silence` and `music`, report nonempty results per completed clip.
  Unwanted text, including annotations, counts regardless of its wording.
  No invented reference token or undefined WER is assigned to these groups.

These conventions differ from [SCTK's default weighted alignment](https://github.com/usnistgov/SCTK/blob/master/doc/sclite.htm#dynam_prog_0)
and [JiWER's empty-reference rule](https://github.com/jitsi/jiwer/blob/master/docs/index.md).
Neither package is required or bundled.

## Check the scoring without a model

```sh
PYTHONPATH=src python -m unittest discover -s tests -p test_transcription_benchmark.py
```

The tests compare the alignment with an independent exhaustive oracle on
225 short sequence pairs. A controlled fixture has 4 errors over 7 completed
reference words, plus 2 reference words in one failed clip. Expected rates:
4/7 completed and 6/9 if failures are treated as empty. This is arithmetic
validation only. It is **not** a transcript, speech benchmark result or
measurement of a deployed model.
