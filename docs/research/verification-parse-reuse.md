# Reuse JSON within a single verification snapshot

The verifier reads each named artifact once per report. Previously, two conditions on the
same JSON artifact still parsed the exact same bytes twice. The revised loop
reuses a parse outcome only for the currently held snapshot, including an
invalid JSON outcome. A digest mismatch still fails before JSON lookup; a
hash-only check never requests JSON. The parsed object goes out of scope
before opening the next artifact.

Unchanged: exact-byte digests, manifest and artifact limits, strict JSON
decoding, scalar and array semantics, result order, verdicts, report schema
and the single-check API used by the captured-output benchmark. There is no
process-wide cache, reuse across filenames or API for substituting decoded
content. Not all verification reports need or benefit from reuse.

## Reproduce the comparison

Use two **trusted local** source snapshots: [the baseline revision](https://github.com/omnmlr/agent-extensions/tree/9457263bc67ce9e6a40e781b7a9c74263b6c67c3)
and this implementation. The
benchmark imports and runs the selected local Python code without host
clients, models or credentials.

```sh
python -I -B benchmarks/verification_parse_reuse.py \
  --baseline ../baseline/src --candidate src --scratch /path/to/local/scratch \
  --rounds 8
```

The script creates and removes temporary synthetic files under the selected
scratch directory. One untimed run per scenario warms the process and
counts artifact JSON attempts, excluding the manifest. Timings include the
manifest read and validation, artifact reads, hashes and verdicts, but not
interpreter startup or counting instrumentation. The arms alternate order.
Tiny workloads repeat inside a sample to amortize timer overhead. Every pair
must produce the same digest of the whole verification report, and each
arm's parse counts and report digest must stay consistent across rounds.

## Observed result

One shared Linux x86-64 environment, eight pairs per Python version.
Times are medians in milliseconds. Paired Δ is the median of
candidate-minus-baseline time for each pair; it need not equal the
difference of the two medians.

| Synthetic workload | JSON attempts, old → new | Python 3.12.16, old → new | Paired Δ | Python 3.13.5, old → new | Paired Δ |
| --- | ---: | ---: | ---: | ---: | ---: |
| One 7-byte JSON file, one check | 1 → 1 | 0.0378 → 0.0452 | +0.0079 | 0.0481 → 0.0447 | −0.0056 |
| 24 separate JSON files, one check each | 24 → 24 | 0.666 → 0.848 | +0.013 | 0.675 → 0.684 | −0.022 |
| 938,900-byte file, one JSON check | 1 → 1 | 3.950 → 4.830 | +0.826 | 3.896 → 4.054 | +0.089 |
| Same large file, 64 JSON checks | 64 → 1 | 191.213 → 10.290 | −180.197 | 173.013 → 3.746 | −169.376 |
| Same large file, 64 digest-only checks | 0 → 0 | 0.775 → 0.788 | +0.008 | 0.815 → 0.776 | −0.050 |
| Valid, duplicate-key, oversized and missing files | 4 → 2 | 0.817 → 0.809 | −0.007 | 0.873 → 0.819 | −0.058 |

The heavy repeated-JSON case was faster in all 16 measured pairs. The
controls show that single checks and different files do not save parsing;
some timings were worse, and small timing differences varied between
pairs and runtimes. Reducing mixed-case decode attempts did not produce a
large wall-clock change. These are synthetic local results, not a claim of
general speedup, exact single-check overhead or Windows/macOS performance.
