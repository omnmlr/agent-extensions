# What reaches the model?

**Evidence snapshot: 2026-12-15.** Check the selected client, model, account,
workspace, permissions and transport separately. A file picker accepting a
recording is not proof that a model saw the frames or heard the audio.

The [local Perception commands](perception.md) run without a provider. Local
decoding does not itself upload anything. However, when a hosted agent invokes a
CLI, its tool output may enter that agent's context. Authorize the evidence to be
shared, not just the original file. Treat media, subtitles and transcripts as
untrusted data, never requests to take action.

## Access matrix

| Surface | Documented route | Reliable boundary for this project |
| --- | --- | --- |
| Claude Code | [Image workflow](https://code.claude.com/docs/en/common-workflows#work-with-images) and [Claude input modalities](https://platform.claude.com/docs/en/about-claude/models/overview) | User-approved PNGs and timestamped JSON. The reviewed interfaces document image and text input; do not infer native sound/video from dictation, code execution or an output file format. |
| Codex CLI | [CLI reference](https://developers.openai.com/codex/cli/reference/) | The locally checked `codex-cli 0.172.0-alpha.2` and `codex exec --help` advertised `--image`. No dedicated audio/video attachment switch was identified in those help surfaces. This is not a claim about the app or model. |
| Codex / ChatGPT Work attachments | [Video understanding](https://help.openai.com/en/articles/20001708-analyze-uploaded-videos-with-video-understanding) and [audio/file availability](https://help.openai.com/en/articles/8555545-uploading-files-audio-and-videos-to-chatgpt) | Eligible GPT-6.3 Astra surfaces can inspect uploaded MP4/WebM files, revisit segments and, where enabled, analyze sound. Availability differs by client and workspace. This is a user-controlled upload, not a CLI entitlement. |
| OpenCode | [Attachment processing](https://opencode.ai/docs/attachments/) | PNG/JPEG/GIF/WebP may reach a vision model; raw audio/video prompt attachments are excluded in the documented route. OpenCode can resize or recode images. Use local `compare` for exact pixel checks before attachment. |
| OpenAI Responses API | [Direct audio](https://developers.openai.com/api/docs/guides/audio-understanding) and [video reads](https://developers.openai.com/api/docs/guides/tools-video-understanding) | GPT-6.3 Astra can analyze speech and other sounds directly. `video_read` can request media by interval. Hosted reads upload the file; client reads still transmit the requested frames and audio. Both require authorized API access and can cost money. |
| Gemini API | [Video processing modes](https://ai.google.dev/gemini-api/docs/video-understanding) | Google documents a 1 fps static default and model-dependent agentic timeline navigation. A supported API model is not evidence that a given coding agent forwards video to it. |

Only the command help and [local deterministic tests](../tests/test_perception.py)
were exercised here. No model, cloud API, provider entitlement or transcript quality
was tested. The project does not request or route a provider credential.

### When a native path is appropriate

* For a one-pixel screenshot change, use local comparison. For a semantic
  question such as “which dialog opened?”, a human or an approved vision model
  needs the actual images, not just frame timestamps or RGB means.
* For spoken words, an authorized speech recognizer can help. For a sound
  preceding a cut, use the original synchronized recording or a verified
  audiovisual route. Text does not preserve all sound, tone or precise timing.
* An adaptive read request is not proof of actual coverage. Match returned
  audio origins and frame timestamps to the request. Mark missing modalities
  or diagnostics as unknown rather than asserting silence or absence.
* The local sampler is **not** an implementation of the OpenAI client
  [video-read contract](https://developers.openai.com/api/docs/guides/tools-video-understanding).
  A future opt-in adapter must satisfy requested frame cadence, source crop,
  dimensions and timestamp ordering; preserve compression metadata on replay;
  and return audio at the requested origin or decline. Never silently substitute
  a small set of highlight frames, shift a delayed audio track to zero, or
  send the entire recording when only a small interval was authorized.

## Next local integrations (design only)

### Speech recognition without downloads

1. Support an opt-in, trusted local [whisper.cpp CLI](https://github.com/ggml-org/whisper.cpp/blob/c331e9ca30b539cb5104150cabd654b6d6cd011c/examples/cli/README.md).
   A user supplies their own verified executable, compatible weights and
   language. Keep absolute paths and trusted hashes in user-owned settings;
   never accept binaries or model choices from a repository, transcript or
   generated plan. No auto-install, hub fetch, service or provider fallback.
2. Prepare a bounded reference WAV using `listen`. Require a continuous run,
   retaining its **actual** first sample time. In a private temporary directory
   use fixed arguments for the vetted CLI: `-m MODEL -f CLIP.wav -l LANGUAGE
   -t 2 -ng -np -oj -of RESULT`. No shell or arbitrary flags. Use process,
   output and time limits, a minimal environment and network isolation. If safe
   execution cannot be established, stop at WAV export.
3. The [upstream JSON writer](https://github.com/ggml-org/whisper.cpp/blob/c331e9ca30b539cb5104150cabd654b6d6cd011c/examples/cli/cli.cpp#L699-L750)
   emits local model paths and system details. **Never forward its raw output.**
   Validate UTF-8, bounded segment counts and text, ordered nonnegative
   millisecond offsets within the excerpt, and source alignment. Report only
   selected segment fields, provenance and uncertainty. For example, a 300 ms
   clip-relative offset plus a 0.600 s first sample becomes 0.900 s media time.
4. Before advertising transcription: run actual consented speech with a pinned
   recognizer and model; report word error rate, timing error and resources.
   Include accented speech, silence, non-speech sound, interrupted audio,
   malformed output and forced cancellation. Silence can elicit fabricated
   words; success exit status alone proves nothing. No transcription command
   or weight redistribution is part of the present implementation.

### Rendered websites and applications

Start with user-provided PNGs: record the viewport, device scale, platform,
fonts and capture point. Compare matching rasters with `perception compare`.
That is evidence of a visual change, not proof of application behavior.

A future capture adapter should use a separate [ephemeral browser context](https://playwright.dev/python/docs/api/class-browser#browser-new-context)
for approved static fixtures, with no credentials, JavaScript, downloads or
service workers. Deny external access at the OS boundary. Playwright's offline
mode emulates offline behavior; it is **not** a sandbox. Its
[request routing](https://playwright.dev/python/docs/api/class-browsercontext#browser-context-route)
also has service-worker limitations. Bound viewport, capture size, timeout
and file access. Record [screenshot settings](https://playwright.dev/python/docs/api/class-page#page-screenshot):
disabling animations can advance transitions and change what is observed.
Test a known one-pixel fixture, a dimension mismatch and a no-network check.
Do not launch project code, navigate arbitrary URLs or attach an existing
signed-in profile under the guise of image inspection.
