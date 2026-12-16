# Agent Extensions for Google Antigravity

Use `/ae-persistence` or `/ae-perception` to guide an existing Antigravity
session through the installed Agent Extensions CLI. This plugin contains
two skills only. It does not install the CLI, configure MCP, add hooks,
write project settings, start background execution or launch a model.

1. Follow the [Agent Extensions source installation](../../docs/agent-assisted-install.md)
   in a trusted, reviewed checkout. The selected Antigravity execution
   environment needs access to that installed CLI and the approved project
   or media. Local Perception also needs FFmpeg and ffprobe.
2. From the reviewed checkout, validate the package before approving any
   profile change: `agy plugin validate --strict ./plugins/antigravity`.
3. If you want these skills in your **local Antigravity profile**, run
   `agy plugin install ./plugins/antigravity` and inspect
   `agy plugin list --json`. Do not install a second copy over an existing
   conflicting entry; review the existing plugin and project skills first.
   In a fresh eligible session choose the skill from the slash menu. Remove
   or disable this plugin through Antigravity's installed-plugin controls.

Antigravity may discover bundled skills automatically. Discovery is not
authorization. Both skills require an explicit user request before acting,
and separate authorization for native launches, background work, or
transferring evidence. The plugin intentionally omits another client's unsupported
invocation-control metadata; the explicit request gate is in the skill body.

This source bundle is not a Marketplace release. Its layout and shared
skill contents are tested offline. Installation and slash discovery still
need verification with a supported Antigravity client. Installing this
local bundle does not install it on Remote Agents. It does not implement
a toolkit-managed Antigravity worker launcher. If the remote session lacks the CLI, files,
or appropriate access, report what is unavailable rather than moving files
or retrying with another provider.

See Google's [Build plugins](https://antigravity.google/docs/build-plugins/)
and [Plugins](https://antigravity.google/docs/plugins/) guides.
