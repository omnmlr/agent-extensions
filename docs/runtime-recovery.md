# What does a durable checkpoint save?

To repeat the synthetic study from a checkout with Python 3.11+:

    PYTHONPATH=src python benchmarks/runtime_recovery.py

Use the installed package without the environment variable in a clean
environment. The benchmark makes temporary local files and intentionally ends
its own child processes. The parent validates each exit and emits JSON for
every trial plus summaries. It does not launch an agent or a service.

## Experiment

Six ordered SHA-256 checks read separate 2 MiB files. A child process exits
abruptly before reading file 4, after completing the first three. A new child
continues. The runtime's fourth job had been claimed but never read; expect two
claims for that job, not two payload reads.

Compare three strategies using the same bounded file reader:

1. **Stateless:** forget prior work and begin again at file 1.
2. **Cursor:** one writer saves the successful prefix of the manifest using a
   flushed temporary JSON file and replacement. On restart, validate the prefix
   against the expected manifest, then continue from the first unrecorded item.
3. **Worker:** use the SQLite queue, explicit file IDs and linear dependencies.
   Skip prior accepted checks; reclaim interrupted work after its lease expires.

All strategies re-read every digest for final sign-off if dispatch succeeds.
The second scenario replaces file 1 with different, equally long contents while
the child is down. Each strategy runs three times per scenario, rotating order.
The script counts actual bytes returned by the Python payload reader, not
estimated job sizes, physical disk traffic or bytes written to SQLite.

## Observed results

Linux x86-64, Python 3.12.16 and 3.13.5. All 18 trials on each interpreter
matched the expected read sequence and outcome. Counts below are per trial.

| Inputs | Strategy | Dispatch reads after restart | Sign-off reads | Total MiB including interrupted run | Decision |
| --- | --- | ---: | ---: | ---: | --- |
| Stable | Stateless | 6 | 6 | 30 | Accepted |
| Stable | Cursor | 3 | 6 | 24 | Accepted |
| Stable | Worker | 3 | 6 | 24 | Accepted |
| File 1 changed | Stateless | 1 | 0 | 8 | Mismatch on restart |
| File 1 changed | Cursor | 3 | 6 | 24 | Stale on sign-off |
| File 1 changed | Worker | 3 | 6 | 24 | Stale on sign-off |

The worker avoided three repeated dispatches with stable files. So did the
simple cursor. Neither beat a full restart when the first input changed. The
worker and cursor proceeded on historical evidence until sign-off. Where
freshness matters before a dependent action, run the explicit preflight in
[the runtime guide](runtime.md) before proceeding.

On stable inputs, median restart times in milliseconds (3.12 / 3.13) were
111.1 / 112.4 stateless, 109.8 / 103.7 cursor, and 119.8 / 113.9 worker.
The worker was not faster in this sample. Keep a single-owner cursor for
simple serial checks when that is all you need. The queue's distinct value
is coordination, expiring claims, review history and controlled interruption,
not magic throughput.

These small timings include interpreter and process startup. They exclude
fixture setup, interruption downtime and waiting out the actual lease:
process termination is real, but the durable queue clock advances six seconds
between starts. This is not a test of power loss, hostile file replacement,
multimodel execution, output quality, cost or token savings.
