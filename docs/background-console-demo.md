# Reproduce the Linux background-console PTY demo

Use a trusted Python virtual environment containing the exact built Agent
Extensions wheel. Run the benchmark source from the reviewed checkout:

```sh
PY=/absolute/path/to/isolated/venv/bin/python
"$PY" -I -B benchmarks/background_console_pty.py
```

The fixture calls the **installed** `agent-extensions` console, not an
internal worker test mode. It needs normal Linux PTY, waitid and test-process subreaping support and
begins with no child processes. It creates, owns and removes its own
temporary project and state using only synthetic JSON files, with a minimal
environment and no models, credentials, external account, service or
network requests. The scoped child reaper exists only in the test process.
Do not run unrelated subprocesses from that same fixture process.

One check completes before the temporary terminal is closed. The actual
start command has already returned, like a command in an otherwise idle
shell. The fixture separately observes a real SIGHUP to its attached
controller. It reads the receipt again after observing hangup and confirms
the second selected check is still unfinished and its only remaining
owned child is alive. Before reaping the exited adopted child, the
fixture verifies its independent process group and session. In the first case, the remaining
**selected** check then completes; a third
unselected check is untouched. In the second, the actual background
`pause` command revokes authority. After the controlled worker exits,
explicit `resume` merely restores eligibility and does not launch anything.
An explicit fresh status read verifies the earlier acceptance; the other
selected and unselected checks stay unattempted. The test reaps only its
owned children.

The JSON names what the product receipt attested and what the **fixture**
independently observed. A product receipt does not claim to have observed
OS process exit. This is one controlled Linux installed-console/PTY
qualification on a trusted local scope. It is not evidence for GUI terminal
profiles, actual logout, reboot, process-manager shutdown, Windows/macOS,
model/agent persistence or an OS security boundary. Run without other
fixture workloads if possible; the deliberately short pacing interval is
part of the observed continuity boundary, not a wall-clock guarantee.
