# Reproduce the local Whisper compatibility check

Use the [opt-in local speech bridge](perception-asr.md), the
[speech scorer](transcription-benchmark.md) and a trusted FFmpeg installation.
Nothing is downloaded automatically. Run from a checkout containing these files,
using a private directory outside the repository for audio, references and raw
recognizer outputs. Use no private recordings for a public reproduction.

## Recreate the exact inputs

Use [the pinned upstream JFK WAV](https://github.com/ggml-org/whisper.cpp/blob/c331e9ca30b539cb5104150cabd654b6d6cd011c/samples/jfk.wav)
without re-encoding it. This well-known 11-second clip is a compatibility
fixture, not held-out data. Save the matching sentence from the
[National Archives transcript](https://www.archives.gov/milestone-documents/president-john-f-kennedys-inaugural-address)
as UTF-8 text; for the exact historical manifest, replace the archive’s two
hyphens between “you” and “ask” with a semicolon and one space. Leave its other
punctuation intact. The 325 ms start approximates acoustic onset. The 11,000 ms
endpoint is the WAV's edge, not a human-marked speech boundary.

Set `SPEECH` and `REFERENCE` to the two local files and `KIT` to a **new**
absolute path inside your existing private folder. To use a different clip,
set boundaries appropriate to it and do not compare its score as if the inputs
were the same.

```sh
PYTHONPATH=src python -B benchmarks/transcription_fixture.py \
  "$SPEECH" "$REFERENCE" "$KIT" --start-ms 325 --end-ms 11000 \
  --authorized-local-inputs
```

The helper copies the speech WAV byte-for-byte. It creates exactly 11 seconds
of zero-valued mono PCM and 11 seconds of a deterministic synthetic arpeggio,
and writes the scorer manifest with the supplied reference words. It prints
only filenames, hashes and durations, not the reference or source paths.
The output folder contains a **plaintext reference transcript** and a
byte-for-byte audio copy, including any metadata in the source WAV. Keep the
entire folder private; do not add anything in it to Git. A cancelled or failed write can leave a partial folder;
choose a fresh path and verify the result before use. A platform that does not
reproduce the historical control hashes fails explicitly instead of labeling
different bytes equivalent.

Expected SHA-256 values for the original experiment:

| File | SHA-256 |
|---|---|
| `speech.wav` | `59dfb9a4acb36fe2a2affc14bacbee2920ff435cb13cc314a08c13f66ba7860e` |
| `silence.wav` | `1a092b23d9dfe64d53943d18262c0a49eaf32c5ab5f2b016cd8edd16ec9440dd` |
| `tones.wav` | `6f3aca32a0641516176382664935e320e7e467110168d5c7f07c1df14862ce93` |
| `plan.json` | `fb220fbc5cd2227ee2c7bac7265f36888ee7731293c9404039cc52a446fe4287` |

Use `sha256sum "$KIT"/{speech,silence,tones}.wav "$KIT/plan.json"` in Bash;
on systems without it, use `shasum -a 256` or PowerShell's `Get-FileHash`.
If repeating the earlier setup from its actual files, binary comparison with
`cmp` also works. Matching fixture bytes does not guarantee identical model
output on different builds or processors.

## Run the actual recognizer

The qualification used [Whisper.cpp at `c331e9ca`](https://github.com/ggml-org/whisper.cpp/commit/c331e9ca30b539cb5104150cabd654b6d6cd011c)
with the official [English tiny Q5_1 weights](https://huggingface.co/ggerganov/whisper.cpp/blob/fb5ed9369c26eaf08392504d8446da431e0fffb9/ggml-tiny.en-q5_1.bin).
Check the published weights SHA-256
`c77c5766f1cef09b6b7d47f21b546cbddd4157886b3b5d6d4f709e91e66c7c2b`.
Supply the known digest of your own vetted, compatible executable. A binary
or hash from an untrusted project does not establish trust. Stay offline for
inference with your OS's network controls; the adapter is not a sandbox.

In Bash, from the project checkout:

```sh
PINNED=(--whisper-cli "$WHISPER_CLI" --cli-sha256 "$WHISPER_CLI_SHA256"
        --model "$WHISPER_MODEL" --model-sha256 "$WHISPER_MODEL_SHA256" --language en)
PYTHONPATH=src python -B benchmarks/transcription.py "$KIT/plan.json" \
  --authorized-local-inputs "${PINNED[@]}"
```

The output from this command aggregates scores; timed calls include FFmpeg
decoding, file verification and recognition. In the measured Linux run, speech
WER with punctuation was 4/22, or 0/22 with a separately normalized lexical
comparison. The recognizer produced nonempty text on **both** speech-free
controls. Neither presence nor absence of words establishes speech. Do not
infer model accuracy, audio timing accuracy or broad platform compatibility
from these three files.

### Optional direct comparison

First confirm your executable and weights match both trusted SHA-256 pins.
This check uses the same public 11-second WAV and native CLI arguments, and
compares only text and segment times. The raw native JSON and the wrapper
JSON with text remain in your private folder. Never forward or commit either.
`KIT` must be an absolute path with neither `direct.json` nor `wrapped.json`
already present; use a fresh kit for each repetition.

```sh
umask 077
case "$KIT" in /*) ;; *) exit 2 ;; esac
test ! -e "$KIT/direct.json" && test ! -L "$KIT/direct.json" &&
  test ! -e "$KIT/wrapped.json" && test ! -L "$KIT/wrapped.json" || exit 2
"$WHISPER_CLI" -m "$WHISPER_MODEL" -f "$KIT/speech.wav" \
  -l en -t 2 -ng -np -oj -of "$KIT/direct" >/dev/null 2>&1 || exit 2
PYTHONPATH=src python -B -m agent_extensions perception transcribe \
  "$KIT/speech.wav" --seconds 11 "${PINNED[@]}" --include-text >"$KIT/wrapped.json" || exit 2
python -I - "$KIT" <<'PY'
import json
from pathlib import Path
import sys

folder = Path(sys.argv[1])
direct = json.loads((folder / "direct.json").read_text(encoding="utf-8"))
bridge = json.loads((folder / "wrapped.json").read_text(encoding="utf-8"))
if bridge["first_sample_s"] != 0 or bridge["reference_samples"] != 176000:
    raise SystemExit("Reference timing or sample count differed.")
expected = [
    {"start_s": row["offsets"]["from"] / 1000, "end_s": row["offsets"]["to"] / 1000,
     "text": row["text"]}
    for row in direct["transcription"]
]
if expected != bridge["segments"]:
    raise SystemExit("Segment data differed.")
print("Native and wrapped text and spans match.")
PY
```

For wrapper-overhead timing, alternate presentation order of paired runs and
report the median and all failures, not just the fastest result. Treat timings
as per-host measurements; do not assume the result carries to a different
quantization, CPU or build. The prior five whole-clip pairs all matched. Three
additional excerpt comparisons used WAVs exported for the same window and
checked the wrapper’s translation back to the original media timeline.

### Recorded run

The [aggregate metrics](../benchmarks/results/asr-linux-2026-12-15/normalized-results.json)
and [excerpt checks](../benchmarks/results/asr-linux-2026-12-15/nonzero-results.json)
contain no audio or recognized words. On Linux x86-64 (AMD EPYC 9V45, GCC 14.2,
FFmpeg 7.1.6, two recognition threads), the five whole-clip runs had a median
of 0.721 s directly and 1.004 s through the bridge. This measures that host,
clip and model only. Socket operations were denied by the test environment,
not by the shipped bridge.
