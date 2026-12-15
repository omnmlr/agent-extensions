# Changelog

## Unreleased

- Local command-line toolkit with selective Claude Code, Codex and OpenCode
  skill installation, configuration previews and read-only MCP discovery.
  Optional install-plan fingerprints refuse changed selected file plans.
- Windows development onboarding now reports executable discovery as
  unknown (`null`), not absent, without a PATH lookup. For fresh or rewritten
  project skills declare verified v2 readers or Windows-only `--no-opencode-readers`
  (Codex/Claude only). Earlier Windows bare-apply automation needs that choice
  and earlier Windows fingerprints need a fresh preview. No-op, metadata-only
  repair and managed removal stay available; POSIX behavior is unchanged.
- Durable local queues and review receipts, selected-file worker recovery,
  and dispatch profiles. Opt-in, isolated Linux background file checks have
  their own task state. No daemon, auto-restart or model execution.
- Project notes, portable handoff snapshots and private reviewed briefs.
- Memory recognizes its own SQLite format and refuses unrelated files;
  recognized older stores keep their layout and receive an ID on normal write.
- Typed artifact checks, imported usage summaries and matched outcome reports
  with descriptive timing. `detect-plan` can bound sensitivity in a fixed
  hypothetical scenario. These do not establish a provider's intent.
- FFmpeg inspection, timestamped samples and optional screenshot change masks.
  Optional timestamp-gap reports identify observation limits, and explicit
  audio-stream selection never silently falls back. A local speech bridge
  requires your own verified executable and model.
- Tests and experimental results record media, client and platform coverage
  separately. See [the setup guide](README.md) for current requirements.
