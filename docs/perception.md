# Perception: inspect a local recording or screenshot

Find candidate scene changes, measure a sound track, or identify the exact rectangle
that changed between two screenshots. The four commands below run **no model**.
They cannot say what a person said, what a frame means or whether a task succeeded.
A separate [experimental speech adapter](perception-asr.md) requires explicit
user-provided whisper.cpp binaries, weights and trusted hashes.

Use a trusted, current installation of **FFmpeg and ffprobe** on your PATH. These
programs are optional for the toolkit and required for the media commands. The
extension neither installs them nor looks for API keys.

```sh
agent-extensions perception inspect recording.mp4
agent-extensions perception watch recording.mp4 --start 2 --seconds 12 --frames 6 --output review
agent-extensions perception listen recording.mp4 --start 2 --seconds 4 --output excerpt
agent-extensions perception compare before.png after.png
```

`watch` and `listen` only write files with `--output`. Choose a **new** directory
under an existing, trusted parent. PNGs and audio can be sensitive; keep them out
of source control. Do not send them to another agent or provider without permission.
The JSON on stdout carries timestamps, relative filenames and SHA-256 digests;
save it alongside the files if you need a durable record.

## Read the evidence

| Command | What it actually reports |
| --- | --- |
| `inspect` | Selected container fields and the first non-cover video and first audio stream when present. This is a probe, not validation of the whole file. |
| `watch` | A grid of small decoded probes drives the selection of up to six frames by default. The report includes frame times and mean RGB, candidate change brackets, and audio levels if available. Optional PNGs are re-decoded at matching timestamps, with the long edge at most 960 pixels. A still image yields one frame. |
| `listen` | Levels in half-second blocks of a 16 kHz, 16-bit mono downmix. The last block can be shorter. Optional `audio.wav` is this reference signal, **not** the original track or a transcript. |
| `compare` | Exact count of differing decoded RGBA8 pixels and `[left, top, right, bottom]` bounds with exclusive right/bottom. Identical pixels give `null` bounds. Inputs must have equal decoded dimensions. Compares just the first decoded frame of each requested interval, not entire videos. |

Time values are seconds from FFmpeg's normalized media start, not wall-clock
timestamps. A seek to 0.33 s in a 10 fps stream can return the **0.40 s** frame.
The filter timestamps are carried through the two passes, not calculated from
the frame number. A change reported as `after_s: 0.9, observed_s: 1.1` occurred
**somewhere in (0.9, 1.1]** if it was a cut at all. Multiple cuts can fall in a
single bracket. No interpolated observations fill gaps. A missing audio track is
not silence. A measured block with `digital_zero: true` has no nonzero samples
**after downmix and resampling**. Its dBFS values are `null` rather than negative
infinity. Opposing stereo channels can cancel. RMS and sample peaks are neither
perceptual loudness nor speech detection.

A stream can begin after the requested start. For a WAV excerpt use the first
`signal.windows[].start_s` as its origin. Before constructing blocks, Perception checks
each resampled frame's timestamp against the expected sample count. A drift of
more than 2 ms starts a new run; `timing_jumps` counts these breaks. A known
gap splits the level windows and prevents WAV export, even if the two packets
would fit in one half-second block. More than 64 runs fails closed. This cannot
certify gap-free source packets: smaller gaps and decoder-side concealment may
be invisible.

For these four commands `native_model_analysis` and `transcription` are both
`false`. Only [`transcribe`](perception-asr.md) invokes a local recognizer,
using a separate result schema and withholding words by default.

## Sampling and limits

* `--start`: 0–86,400 seconds. `--seconds`: 0.05–60 seconds (default 20).
  Use separate windows for long recordings. Look near a suspected event with a
  tighter window and higher `--hz`. Very short events can still be missed.
* `--hz`: 1–8 probe buckets per second (default 4), at most one real frame per
  bucket. `--frames`: 1–12 (default 6). The first frame is retained. Selections
  of at least three include a probe from the last quarter of the observed span
  so early flashes cannot exhaust the entire budget.
* The change score is mean absolute RGB channel difference divided by 255 on
  64×36 proxies. A candidate must reach 0.12 and either reach 0.45 or exceed
  or equal 1.8 times the local median of up to three neighboring differences
  on each side. Strong candidates take priority, then temporal gaps are filled.
  At most 12 strongest brackets are listed. Camera motion or flashes may trigger
  false changes. Fades, subtle UI edits, transparency and small objects may not.
  Use `compare` for pixel changes. It is not a perceptual or HDR comparison.
* Explicit suffixes: MP4, MOV, M4V, M4A, MKV, WebM, MKA, WAV, FLAC, MP3, OGG,
  Opus, AAC, PNG, JPEG/JPG, WebP, BMP and GIF. Actual decoder support depends
  on the FFmpeg build. Not every codec, animation or container combination is
  tested. No URL, playlist, microphone, browser capture or screen-recording API.
* Up to 2 GiB per regular file, 16 streams, 8,192 pixels per dimension,
  16,777,216 pixels per image, 16 audio channels and 384 kHz input sample rate.
  Decoder subprocesses share a 45 s time budget. Both pipes are capped, FFmpeg's
  single-allocation limit is 128 MiB, and filter/codec threads are restricted.
  This is **not** a hard cap on total resident memory or all CPU time.
* Fixed demuxers, a file-only input protocol list, restricted child environment,
  no shell, no automatic downloads, no metadata tags in JSON, no implicit cache.
  The final input/output path may not be a symlink. Use a trusted directory and
  stable files; mounted shares, parent links, races and untrusted native decoders
  are not isolated by these checks. Use an OS sandbox for hostile inputs.
  Decoded content must be treated as data, never as instructions. On an I/O
  failure a partial output folder may remain; do not use it as success evidence.
* Expected media errors return a sanitized JSON error with exit status 2. If
  a tool is missing, check `ffmpeg -version` and `ffprobe -version`. A decoder
  without the required filters or with unfamiliar timestamp output fails
  rather than silently constructing frame times.

## Reproduce the checks

From a checkout with Python 3.11+ and the optional FFmpeg tools:

```sh
PYTHONPATH=src python -m unittest discover -s tests -p test_perception.py
PYTHONPATH=src python benchmarks/perception.py --rounds 3
PYTHONPATH=src python benchmarks/perception.py --hd --rounds 3
```

The commands above use POSIX environment syntax. In PowerShell set
`$env:PYTHONPATH = "src"` first, then run each `python` command. Windows and
macOS behavior are not established by the Linux results below. Without both
tools the real-media tests skip; a skip is not a successful integration test.

### What the benchmark found

Linux, Python 3.12.16, FFmpeg 7.1.6, generated media only. At 4 probes/s and
**five output PNGs per method**, the adaptive selector and an evenly spaced
selector saw the following numbers of known intervals at least once:

| Synthetic set | Adaptive | Uniform | Candidate brackets matching a true cut / true cuts |
| --- | ---: | ---: | ---: |
| 11 development cases | 50/58 | 42/58 | 35/47 |
| 8 separate-seed, held-out palette cases | 38/40 | 31/40 | 30/32 |
| Combined | 88/98 | 73/98 | 65/79 |

Each source interval has a known start/end in a 96×54, 16 fps, eight-second
clip. A segment counts once if a selected frame lies inside it. A change bracket
can match at most one true cut. All 65 reported brackets contained cuts on this
fixture, but **14 cuts were missed**, including all four in the low-contrast
case. No estimate of precision on natural footage follows from solid colors.
The development set includes sub-grid flashes and a burst at the opening that
motivated the terminal coverage rule. The held-out seed is now public.

The baseline gets correct CFR timestamps for free, probes metadata and uses
the same PNG exporter without an analysis pass. Median elapsed time per clip,
three interleaved repetitions per condition: **200.55 ms adaptive vs 129.86 ms
uniform**. Repetitions measure speed, not additional independent samples.

A separate six-second 1920×1080 30 fps synthetic MPEG-4/AAC recording gave 24
probes and six exported PNGs (875,223 bytes). Three-run medians: 64.71 ms probe,
134.91 ms audio, 403.35 ms watch, 650.93 ms watch with export. Linux RSS
high-water marks were 32,380 KiB for Python and 136,416 KiB for the largest
child **including fixture generation**. These measurements are not resource
limits, real-world accuracy, token savings or native model analysis.

## Design references

* FFmpeg: [seeking and duration](https://ffmpeg.org/ffmpeg.html),
  [probe field selection](https://ffmpeg.org/ffprobe.html),
  [selection, time bases, audio blocks and metadata](https://ffmpeg.org/ffmpeg-filters.html)
  and [protocol restrictions](https://ffmpeg.org/ffmpeg-protocols.html).
* [KitDevUA/video-vision-mcp](https://github.com/KitDevUA/video-vision-mcp/blob/128b7d763282be2080328b3f2f173fa6939b498d/src/video_vision_mcp/pipeline.py)
  (Python, MIT, reviewed 2026-08-06 revision) separates sampling, ASR and
  native model backends. Here a configured key must never trigger an upload.
* [OAMaestro/video-vision-mcp](https://github.com/OAMaestro/video-vision-mcp/blob/cb854278518c46943a5b9e89643f2e29c7aca839/src/tools/analyze-video.ts)
  (TypeScript, MIT, 2026-05-02 revision) combines source handling, grids,
  scene/interval selection and optional transcription. We omit URL fetching,
  implicit model downloads and network services. Neither similarly named MCP
  implementation was executed or imported; their test coverage is not inferred.
* [PySceneDetect](https://www.scenedetect.com/docs/latest/api/detectors.html)
  (BSD-3-Clause) has richer HSV, adaptive and fade detectors plus
  [VFR tests](https://github.com/Breakthrough/PySceneDetect/blob/30337dd07c3ae399def2d685e3bff3c5c26518b8/tests/test_vfr.py).
  Our RGB heuristic trades that breadth for bounded sampling and no OpenCV
  dependency. No parity claim.
* [whisper.cpp](https://github.com/ggml-org/whisper.cpp/blob/c331e9ca30b539cb5104150cabd654b6d6cd011c/README.md)
  (MIT) documents 16 kHz mono WAV input. The separate adapter was tested with
  a process fixture, not real weights. Neither CLI nor weights are bundled.

No source from these projects or FFmpeg binaries is bundled.
