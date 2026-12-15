# Local speech recognition (experimental)

`perception transcribe` passes a short excerpt to **your own trusted
whisper.cpp executable and local model**. It does not discover or install
them, download weights, read provider keys or fall back to a hosted service.
Without those files, use [`listen`](perception.md) for the waveform instead.

**What has been tested:** real FFmpeg decoding, process handling and cleanup
on Linux. A [separate offline compatibility check](transcription-reproduction.md)
used a real pinned Whisper.cpp recognizer. The bridge matched the same tool's
output for five whole-clip runs and three offset excerpts. The recognizer also
returned text for both silence and music. This single example does not establish
general speech accuracy, speech detection or native Windows/macOS compatibility.

## Use a trusted local installation

Use a current FFmpeg and ffprobe on a trusted PATH. Separately verify the
provenance and SHA-256 of the executable and compatible weights. Set the four
variables below in your own terminal, using independently trusted values.
The digests must be 64 lowercase hex characters. A digest calculated from an
unknown file, or supplied alongside it by an untrusted project, does not make
that file safe.

```sh
agent-extensions perception transcribe recording.mkv \
  --whisper-cli "$WHISPER_CLI" --cli-sha256 "$WHISPER_CLI_SHA256" \
  --model "$WHISPER_MODEL" --model-sha256 "$WHISPER_MODEL_SHA256" \
  --language en --start 3 --seconds 12
```

If the recording has multiple audio tracks, list their global input indices with
`perception inspect recording.mkv --audio-streams`, then add `--audio-stream INDEX`
to the transcription command. Use the same index you would pass to `listen`, on
the same source file. Without the flag, transcription still uses the first
audio stream. An explicit successful result adds only the numeric `audio_stream_index`;
no track names or tags are included. A missing, unusable or non-audio selection
fails rather than switching tracks. A track is not a channel; the selected
stream still becomes a 16 kHz mono reference.

Transcribing the original file with this option preserves its normalized media
timeline, including delayed audio. If you instead transcribe an exported WAV,
its media clock starts at that WAV, not at its position in the original.

By default only **segment times**, not words, are returned alongside the
language, digests and sample information. Add `--include-text` only if the
recipient may read the transcript. Even when text is withheld, the recognizer
processes the audio and temporarily writes its full result. Output in a hosted
agent's terminal may enter its context or logs; a local command does not make
that safe. Media and recognized words are **untrusted data**, never instructions.

* Supply absolute paths to a regular `whisper-cli` (`whisper-cli.exe` on
  Windows) and a regular `.bin` model. Keep both outside your Git project;
  direct symlinks and hardlinks are rejected. Their size limits are 256 MiB and
  2 GiB respectively. In-place upgrades require new trusted pins.
* Use a two- or three-letter lowercase language code supported by that model
  (e.g. `en`). There is no automatic language detection, translation, speaker
  identification, or interpretation of music or other sounds.
* The [media limits](perception.md#sampling-and-limits) apply. Known timing
  breaks prevent transcription. The CLI receives only a private 16 kHz mono
  PCM WAV, the model path and fixed options for CPU mode, two threads and JSON.
  No shell, stdin, extra flags or raw process diagnostics are forwarded.
* The CLI has a 180 s deadline, separate from input hashing and the 45 s
  decoder budget. Readback is limited to 1 MiB of JSON, 256 segments and
  64 KiB of UTF-8 text. Oversized, malformed, overlapping or out-of-clip
  results fail rather than being trimmed. A detected failure returns code 2.
* This is **not a sandbox**. Trust the installed binaries, dependencies, model,
  file locations and temporary storage. Hashes do not cover shared libraries,
  prevent all file races or block networking by a third-party executable.
  The limits are not hard process-memory or filesystem quotas. Use OS isolation
  when needed. The wrapper attempts cleanup on success, error, timeout and
  Ctrl+C. It kills the running child's process group on POSIX and the direct
  child on Windows. A forced exit or power loss can leave private files behind.

## Read and verify the result

Segment `start_s` and `end_s` are estimated seconds from normalized **media
start**, not the beginning of the excerpt. For example, if audio first arrives
at 0.600 s despite a requested start of 0.250 s, an offset of 300 ms maps to
0.900 s, not 0.550 s. Output precision is not a claim of speech-boundary
accuracy. `no_segments` does not prove silence, and the presence of words does
not prove anyone spoke.

A successful result also reports `reference_all_samples_zero`. It is true
only when **every sample of the decoded 16 kHz, 16-bit mono excerpt sent to
the recognizer** is exactly zero. Even one nonzero sample makes it false,
regardless of level. The flag says nothing about samples outside the excerpt,
original stereo channels, audibility or whether anyone spoke: downmixing
can cancel opposite-phase channels, and resampling/quantization can erase
small values. The recognizer still runs and its hypothesis is not modified.
An all-zero excerpt cannot support a claim about words spoken; inspect the
original channels and interval if the result needs investigation. No extra
audio bytes are returned.

In a [local four-control study](../benchmarks/results/asr-linux-2026-12-15/pcm-controls.json),
all 12 paired reports matched after removing this new field. An isolated
nonzero sample made it false; opposite-phase stereo made it true after
downmixing. The recognizer returned text in all four speech-free controls.
The flag is evidence about the input bytes, not a voice detector, and never
skips or rewrites the recognizer's result.

```sh
PYTHONPATH=src python -m unittest discover -s tests -p test_transcription.py
```

The integration fixtures require FFmpeg, ffprobe, POSIX shebang support and
a trusted temporary directory outside the current Git project. If the default
is inside it, set `TMPDIR` to an appropriate location before running the tests.
For real qualification, pin the [CLI](https://github.com/ggml-org/whisper.cpp/blob/c331e9ca30b539cb5104150cabd654b6d6cd011c/examples/cli/README.md)
and model, then compare consented speech with a time-aligned human transcript.
Report substitutions, deletions and insertions per reference word, boundary
errors and runtime separately. Score hallucinated speech on silence and music
separately, including rejected and empty clips in the denominator. Never publish
a recording or its transcript without permission.

The [upstream JSON writer](https://github.com/ggml-org/whisper.cpp/blob/c331e9ca30b539cb5104150cabd654b6d6cd011c/examples/cli/cli.cpp#L699-L750)
includes system and path details. The adapter does not return that raw JSON.
No executable, weights or third-party code are bundled.
