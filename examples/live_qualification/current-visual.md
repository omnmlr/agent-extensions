# One approved visual pilot for the current runtime

This is an **operator-run trial**, not a sign-in helper, a release
qualification or an automatic media upload. Keep the frozen [SQL
operator kit](README.md) unchanged. This separate pilot tests whether
one eligible Codex session can extract a visible mismatch from approved
pixels, produce a checked result, and stop. The expected facts are public
and could be guessed: one success is narrow evidence, not proof of
general audiovisual reasoning.

## Eligibility first

Use an already authorized isolated Linux host with the official Codex
CLI, trusted Git and a reviewed installed Agent Extensions wheel that
includes [the one-PNG runtime path](../../docs/runtime.md#give-one-reviewed-perception-frame-to-a-fresh-codex-turn).
Record the exact implementation commit, input fixture commit and wheel SHA-256
separately in your private operator notes. The frozen kit's source label
does not identify the current wheel. Review the host and its readable scope
before putting anything in the worktree; a separate directory is not
an isolation boundary. If you want to attribute the result to the image,
the native client's permitted read scope must exclude the fixture source,
setup script, full review pack and any independent answer. Prepare them
on the operator side if necessary and transfer only the approved PNG and
the expected digest to the native host. Without that isolation, treat
the trial as a handoff and completion-gate smoke only.

A host with an applicable managed policy can fail before provider
authentication. Do not alter protections or attempt alternate credentials.
If an otherwise eligible host needs sign-in, the owner uses [official
ChatGPT sign-in](https://learn.chatgpt.com/docs/auth) in that CLI and completes
the browser or allowed device flow privately. Never share a device code,
token, account file or password. Confirm included allowance and that the
trial cannot fall back to paid usage; if uncertain, do not launch.

## Prepare without launching a client

From the reviewed fixture checkout, use an already installed Agent Extensions
interpreter, plus a Python with Pillow and trusted FFmpeg/ffprobe. Keep these
artifacts private and do not run the section below marked **Explicit launch**
unless separately authorized.

```sh
umask 077
AE_PY=/absolute/path/to/reviewed/venv/bin/python
MEDIA_PY=/absolute/path/to/python-with-pillow
BASE=$(mktemp -d)
FIXTURE="$PWD/examples/perception-parcel"
"$MEDIA_PY" "$FIXTURE/record_replay.py" "$BASE/source"
"$AE_PY" -I -m agent_extensions perception watch "$BASE/source/case.mkv" \
  --timeline --seconds 4.5 --frames 6 --review-pack --output "$BASE/review" \
  >"$BASE/perception-private.json"
EXPECTED=$("$AE_PY" -I - "$BASE" <<'PY'
from hashlib import sha256
from pathlib import Path
import json, sys
base = Path(sys.argv[1])
pack = base / "review"
review = json.loads((pack / "review.json").read_text())
tile, = (t for t in review["tiles"] if t["id"] == "F04")
assert tile["time_s"] == 2.25 and tile["artifact"]["file"] == "frame-004.png"
data = (pack / "frame-004.png").read_bytes()
assert sha256(data).hexdigest() == tile["artifact"]["sha256"]
(base / "selected.png").write_bytes(data)
expected = {"displayed_price_cents": 800, "displayed_service": "Ground", "selected_service": "Express"}
expected_bytes = (json.dumps(expected, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")
print(sha256(expected_bytes).hexdigest())
PY
)
PIN=$(sha256sum "$BASE/selected.png" | cut -d ' ' -f 1)
WORK="$BASE/disposable-worktree"
git init -q --template= "$WORK"
git -C "$WORK" -c core.hooksPath=/dev/null -c commit.gpgsign=false \
  -c user.name='Public visual fixture' -c user.email='fixture@example.invalid' \
  commit -q --allow-empty -m 'Empty synthetic visual-pilot worktree'
rt() { "$AE_PY" -I -m agent_extensions --state-dir "$BASE/state" runtime "$@"; }
cd "$WORK"
task=$(rt persist 'Inspect the attached screenshot. Write result.json only: one compact UTF-8 JSON object, sorted keys and one final newline. Use displayed_price_cents as an integer and displayed_service and selected_service as exact labels. Report only visible facts.' \
  | "$AE_PY" -c 'import json,sys; print(json.load(sys.stdin)["task_id"])')
gate=$(rt check "$task" result.json --sha256 "$EXPECTED" \
  | "$AE_PY" -c 'import json,sys; print(json.load(sys.stdin)["job_id"])')
```

Open and inspect only `selected.png` before approving its exact digest. In
the existing [parcel control](../perception-parcel/README.md), Express is
selected and the broken result shows Ground / $8. The separately fixed
replay shows Express / $20, not the pinned answer. Keep the full pack,
source replay, and expected output outside the reviewed worktree and
do not paste them into the client. This fixture is deliberately synthetic.

## Explicit launch, only after host, usage and image approval

The approved PNG's exact bytes, including any embedded metadata, may be
sent to and retained by the native client or provider. The command is one
foreground turn with a 90-second configured runtime budget, not a billing
cap. Do not run on the managed refusal host or use a metered key or credit
purchase.

```sh
CODEX_EXE=/absolute/path/to/official/codex
if rt agent-run "$task" --codex "$CODEX_EXE" --allow-agent --require-check "$gate" \
  --max-turns 1 --max-seconds 90 --image "$BASE/selected.png" \
  --image-sha256 "$PIN" --allow-image-upload \
  >"$BASE/run-private.json" 2>"$BASE/run-private.stderr"; then
  RC=0
else
  RC=$?
fi
printf '%s\n' "$RC" > "$BASE/run-private.exit"
```

Keep all three raw receipts private. A refusal, missing or ambiguous
receipt, zero turns, or nonzero exit is **not** a pass. For a pass require
one completed turn, the expected gate passing with outcome `verified`, and
independently compare the exact bytes of `result.json` with the expected
file, reconstructing the canonical expected bytes only after the child
exits. Do not retry automatically, copy private receipts into Git, or
reattach the PNG on resume. Share only reviewed aggregate outcomes and
public implementation/fixture provenance.

For an agent-operated Cloud workflow that cannot use the nested launcher,
use the ordinary authorized agent session to run the installed local CLI
and interpret an explicitly approved synthetic frame. That qualifies
the CLI-assisted workflow only, not the nested toolkit-native run above.
