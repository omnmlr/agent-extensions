# <img src="assets/mark.svg" width="36" height="36" alt=""> Agent Extensions

**Give your agents new powers.**

An open-source toolkit bringing Astra 6.3-inspired persistent execution and
audiovisual perception to the AI agents you already use. Agent Extensions is independent and is not an
official OpenAI or other agent-provider product.

Let your agent keep working. Let it see and hear beyond text.
Built for the agent you already use.

**Public beta · Free · Open source · MIT · Local-first**

[![Watch the Agent Extensions launch film](assets/readme/launch-preview.jpg)](assets/readme/launch-film.mp4)

**[Watch the launch film](assets/readme/launch-film.mp4)** · [Download MP4](https://raw.githubusercontent.com/omnmlr/agent-extensions/main/assets/readme/launch-film.mp4) · 41 seconds

<sub>Illustrative demonstrations based on local engineering fixtures and verified media evidence, not live provider qualification.</sub>

[Get started](#get-started) · [Supported agents](#supported-agents) · [Documentation](#documentation-and-contributing)

<table>
<tr>
<td width="50%" valign="top">
<h3><img src="assets/readme/infinity.svg" width="24" height="24" alt=""> Persistence</h3>
<p><strong>Let your agent keep working.</strong></p>
<p>Pursue complex objectives over extended periods, control the pace of execution, work through setbacks and verify the results.</p>
<p><a href="#how-persistence-works">Explore Persistence ↓</a></p>
</td>
<td width="50%" valign="top">
<h3><img src="assets/readme/scan-eye.svg" width="24" height="24" alt=""> Perception</h3>
<p><strong>Let your agent see and hear beyond text.</strong></p>
<p>Bring video, audio and images into your agent's workflow. Inspect recordings, investigate visual defects and compare revisions with compatible models.</p>
<p><a href="#how-perception-works">Explore Perception ↓</a></p>
</td>
</tr>
</table>

> **Public beta:** Available to try from source. Automated checks passed on Linux,
> macOS and Windows; live agent integrations need community testing. Behavior varies by client. [Compatibility](docs/adapters.md#flagship-routes-by-client) · [Report a problem](https://github.com/omnmlr/agent-extensions/issues/new)

## Get started

**Ask your agent.** You don't need to learn a new interface.

> Look up https://github.com/omnmlr/agent-extensions, install it and use
> Persistence to continue working on this project. Verify the results before
> stopping.

> Look up https://github.com/omnmlr/agent-extensions and use Perception to
> analyze this screen recording, identify what went wrong and investigate
> the underlying code.

Your agent can choose the available workflow in its environment, review the
installation and request any necessary approvals. Start with the shared CLI
or use the optional project skills on compatible clients. The beta is installed
from a reviewed source checkout; it is not published to a package registry.

[Agent-assisted installation →](docs/agent-assisted-install.md)

<details>
<summary><strong>Install manually</strong></summary>

Use Git and Python 3.11+ with SQLite. Media commands also need FFmpeg and
ffprobe on your trusted PATH.

```sh
git clone https://github.com/omnmlr/agent-extensions.git
cd agent-extensions
python -m venv .venv
```

Review the checkout before installing. Activate with
`. .venv/bin/activate` on Linux or macOS, or
`.\.venv\Scripts\Activate.ps1` in Windows PowerShell. If activation is
unavailable, replace `python` in each command below with the environment's Python:
`.venv/bin/python` or `.\.venv\Scripts\python.exe`.

```sh
python -m pip install .
python -I -m agent_extensions capabilities --extensions
python -I examples/resume.py
```

The recovery example runs offline with no account. There are no third-party
runtime dependencies. Pip may fetch the build backend. With setuptools 77+
already installed, build offline with
`python -m pip install --no-index --no-build-isolation --no-deps .`.

</details>

## How Persistence works

**Give your agent the ability to keep working towards an objective.**

Inspired by Astra 6.3's persistent mode, Persistence is designed to help coding
agents pursue complex tasks over extended periods instead of stopping at the
first apparent result. Set an objective, define what success looks like and
let eligible execution workflows iterate, recover from interruptions and
check the outcome.

Use Persistence for ambitious coding assignments, research, debugging,
refactoring and other tasks that benefit from sustained attention.

<img src="assets/readme/persistence.svg" width="440" alt="Save an objective and checks. Choose an execution profile. Work on an eligible host, verify independently and iterate if the result fails verification.">

### Control how your agent works

Choose the pace that suits your task:

| Command shorthand | What it means |
| --- | --- |
| `/faster` | Batch related changes, reuse context and parallelize independent work where approved. |
| `/slower` | Use smaller milestones, review each diff and prefer serial work. |
| `/normal` | Work one testable milestone at a time and verify at the right boundaries. |

Slower pacing is useful when you want to prioritize thoroughness over urgency.
Native goal handoffs use these as work strategies; the local dispatcher also
applies its own pacing and concurrency controls. Neither changes model reasoning
or token generation speed, and neither guarantees higher quality or lower usage.

### Try Persistence

> /persist Build and thoroughly test this application over the next three hours.

> /slower Take your time, review each change and verify the result.

These are natural-language command shorthands, not universally registered
slash commands. You can ask for the same actions in
ordinary language; your agent uses the available skills and runtime controls.

In Claude Code and Antigravity, use the host’s own goal mode for continued
work. Agent Extensions supplies a reviewed strategy and local verification; the
host owns permissions, continuation and stopping. The cutoff in a goal is
advisory. OpenCode uses a reviewed handoff in an existing session. The
separate native Codex CLI runner on Linux is **Experimental**.

[Read the Persistence guide →](docs/runtime.md) · [Try offline recovery →](examples/resume.py)

## How Perception works

**Bring audiovisual understanding into your agent's workflow.**

Instead of explaining a screen recording from memory, give your agent the
recording itself. Perception prepares timestamped visual and audio evidence
that a compatible agent can inspect and interpret.

Use it to investigate a visible application defect, compare video edits,
locate important moments in a recording and examine how audio cues align
with visual changes.

<img src="assets/readme/perception.svg" width="440" alt="Video, audio and images become timestamped frames, audio measurements and a timeline. A person or capable agent interprets the evidence to make grounded observations.">

### Try Perception

> /watch Analyze this recording, identify when the problem becomes visible
> and investigate the underlying code.

> /listen Inspect this audio clip and identify the relevant events using
> the evidence available to you.

Perception combines adaptive frame selection, focused detail inspection,
audio measurements and aligned media comparisons. Semantic interpretation depends on the
receiving agent's capabilities and approved access to the evidence.
Processing stays local unless you authorize a transfer.

[Read the Perception guide →](docs/perception.md) · [Follow the worked example →](docs/perception.md#answer-a-question-about-sequence)

## Additional extensions

| Extension | When to use it |
| --- | --- |
| <img src="assets/readme/brain.svg" width="22" height="22" alt=""> **[Memory](docs/memory.md)** | Keep important project decisions and context available across sessions. |
| <img src="assets/readme/network.svg" width="22" height="22" alt=""> **[Collaboration](docs/collaboration-worker.md)** | Coordinate scoped worker assignments and independent reviews. |
| <img src="assets/readme/shield-check.svg" width="22" height="22" alt=""> **[Verification](docs/evidence.md)** | Check what changed against independently chosen criteria before accepting it. |
| <img src="assets/readme/activity.svg" width="22" height="22" alt=""> **[Observability](docs/native-benchmark.md)** | Investigate agent performance with local benchmark workflows and comparable results. |
| <img src="assets/readme/workflow.svg" width="22" height="22" alt=""> **[Interoperability](docs/adapters.md)** | Use portable skills and reviewed handoffs across compatible agents. |

## Supported agents

<img src="assets/readme/shared.svg" width="440" alt="Claude Code, Antigravity, OpenCode and Codex can use the shared CLI where their host allows it. Optional skills and local MCP discovery depend on the client. Persistence and Perception lead the same toolkit, alongside five supporting extensions.">

| Agent | Available route |
| --- | --- |
| **Claude Code** | Project skills, native goal handoff, Perception and optional local MCP. |
| **Google Antigravity** | Reviewed project skills or optional local bundle, native goal handoff and Perception. |
| **OpenCode** | Project skills and local MCP for documented readers; reviewed continuation in an existing session. |
| **Codex** | Project skills and shared CLI where available in Desktop and Cloud. Native Linux CLI runner: **Experimental**. |

A desktop or cloud client can use the shared CLI when its execution environment
has the tools and access to the relevant files. Local files don't become
available to a remote agent by default. See the [full client matrix](docs/adapters.md#flagship-routes-by-client).

## Documentation and contributing

[Installation](docs/agent-assisted-install.md) ·
[Architecture](docs/architecture.md) · [Qualification](docs/qualification.md) ·
[Engineering handoff](docs/engineering-handoff.md) · [Security](SECURITY.md)

The toolkit stores state locally by default and needs no Agent Extensions
account, hosted service or remote telemetry. Use approved client access for
any remote execution or media transfer.

**Help shape the beta.** Try an extension in your preferred agent and share
what worked or what didn't in [GitHub Issues](https://github.com/omnmlr/agent-extensions/issues).
Include your client and version, operating system, requested workflow and a
minimal reproduction with sensitive data removed. For vulnerabilities, use
our [private reporting guidance](SECURITY.md).

[Contributions](CONTRIBUTING.md) are welcome. [MIT license](LICENSE).
