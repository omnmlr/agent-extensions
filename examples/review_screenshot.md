# Review a screenshot result without sharing the whole handoff

With Agent Extensions installed from a trusted checkout and FFmpeg and ffprobe on
your trusted PATH, opt into this self-contained demo:

    python -I -B examples/review_screenshot.py
    python -I -B examples/review_screenshot.py --stale-receipt

No recording, browser, login, model or API key is needed. It uses two generated
96 × 64 PNGs, one exactly known black-and-white change mask, and a JSON receipt.
All writes occur under a disposable scratch directory. The example explicitly
allows staging only there, even if the host puts a Git marker above the scratch
directory; it does not modify Git, agent configuration or a real project.
Choose a trusted local temporary folder.

1. The producer process claims an assignment, runs **perception compare**, and
   submits its receipt. Submission is not approval: **runtime close** is
   deliberately refused at this point. The local lease passes on standard input
   only, not in a command argument, saved file or the demo report.
2. The coordinator makes a **handoff** and stages a **handoff-brief** with only
   the objective, evidence filename and remaining question. The other producer
   note and source SHA are absent from the attachable file. The reviewer process
   receives the brief, independent pinned policy and selected artifacts, not the
   full handoff or the original images.
3. The reviewer checks the brief digest and runs **verify --pin** against the
   seven included requirements. The expected policy and pin are in the example
   source; they do not come from the producer's report. The reviewer independently
   checks that the mask matches its receipt and exactly the two known rectangles
   (12 changed pixels). It then records a deliberate **runtime review --accept**.
4. A foreground worker handles only the selected receipt and mask hash checks.
   **runtime status --verify-files** rechecks both before **runtime close**.

With **--stale-receipt**, the demo changes the synthetic receipt after acceptance
and initial verification. The policy now fails, status marks that byte check stale,
and close refuses to sign off. Only then does the demo restore the originally
reviewed fixture bytes and explicitly request a recheck of the receipt. The mask
check is not rerun. A final digest verification permits completion.

Each CLI invocation is a new process. Each actor has a cooperative 90-second
budget; an individual CLI child also has a 30-second cap. On a handled interrupt
or timeout the controller asks the actor not to start another command and waits
for the actor and its directly launched CLI to unwind before ordinary scratch
cleanup. A command already running may finish or time out. This does not
supervise the entire process tree: an abrupt kill, repeated interrupt, or
blocking native child can leave descendants or scratch files behind.

The two actor processes and their labels demonstrate a review workflow, not
OS isolation, reviewer authentication or
independence of real people/models. The demo does not automate transfers between
providers. In a real review, use a [selected brief](../docs/handoff-brief.md), have
the operator review it before any attachment, supply a separately reviewed
manifest, and choose acceptance only after inspecting the actual artifacts.
Never add private briefs or derived masks to Git; even a black-and-white mask
can expose sensitive shapes.
