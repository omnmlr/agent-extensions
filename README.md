# <img src="assets/mark.svg" width="36" height="36" alt=""> Agent Extensions

**Extend what your agents can do.**

Keep a coding task moving after an interruption. Give your agent timestamped
evidence from a recording instead of describing the problem from memory.
Keep the agent you already use.

**Free · Open source · Local-first**

[Get started](#get-started) · [Supported agents](#supported-agents) · [Documentation](#documentation-and-contributing)

<table>
<tr>
<td width="50%" valign="top">
<h3><img src="assets/readme/infinity.svg" width="24" height="24" alt=""> Persistence</h3>
<p>Save the objective, pace the work, and resume from a checkpoint. Check the result before calling it done.</p>
<p><a href="#how-persistence-works">Explore Persistence ↓</a></p>
</td>
<td width="50%" valign="top">
<h3><img src="assets/readme/scan-eye.svg" width="24" height="24" alt=""> Perception</h3>
<p>Find the moment a recording changes, inspect the frames and audio around it, and compare revisions.</p>
<p><a href="#how-perception-works">Explore Perception ↓</a></p>
</td>
</tr>
</table>

## Get started

**Ask your agent.** Copy one of these prompts into the coding agent you already use:

> Look up https://github.com/omnmlr/agent-extensions. Help me install it from
> a reviewed checkout. Use Persistence to save this task and explain whether
> this session can continue the work or only preserve it.

> Install Agent Extensions from a reviewed checkout. Use Perception to
> inspect this recording locally, show me when the problem becomes visible,
> and ask before sharing any media.

Start with the shared CLI. Optional project skills make the commands easier
to discover on supported clients. The [agent-assisted guide](docs/agent-assisted-install.md)
covers previews, approval, and what to do when a client can't launch work or
view images. This is a development build installed from source, not a package
registry release.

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

A task keeps its objective, notes, checkpoints and completion checks outside
the conversation. Ask for **slower**, **normal** or **faster** to control
the pace of eligible work, not model speed or reasoning. Pause when you need
to stop and resume the same task when you're ready.

<img src="assets/readme/persistence.svg" width="440" alt="Save an objective and checks. Choose a profile and execute on an eligible host. Verify independently. A failed check loops back for another attempt; a passed check leads to a verified result.">

**Try it:** Pause a project after a check fails. Reopen the same project and state,
then ask your agent to resume and verify the fix. The [offline recovery example](examples/resume.py)
does this locally without an agent launch.

The opt-in native runner supports bounded Codex execution on eligible Linux
hosts. A saved or resumed task isn't necessarily running. Provider-backed
execution and recovery still need live qualification.
[Read the Persistence guide →](docs/runtime.md)

## How Perception works

Start with a recording, audio clip or screenshot. Perception can narrow a
timeline, select frames, measure audio cues and compare aligned media.
The reviewing agent or person interprets that evidence; local measurements
alone don't tell you what a sound means or whether it caused a visible event.

<img src="assets/readme/perception.svg" width="440" alt="Video, audio and images become timestamped frames, audio measurements and a timeline. A person or capable agent interprets that evidence to make grounded observations.">

**Try it:** Ask “Where does this screen recording first show the wrong result?”
Inspect a short window with Watch. The same review pack can include
measured audio onsets so you can compare a sound’s timing with a visible change.
[Follow the worked example →](docs/perception.md#answer-a-question-about-sequence)

## Additional extensions

| Extension | When to use it |
| --- | --- |
| <img src="assets/readme/brain.svg" width="22" height="22" alt=""> **[Memory](docs/memory.md)** | Recall a project decision or carry selected context into the next session. |
| <img src="assets/readme/network.svg" width="22" height="22" alt=""> **[Collaboration](docs/collaboration-worker.md)** | Give a scoped assignment to a worker and keep review separate. |
| <img src="assets/readme/shield-check.svg" width="22" height="22" alt=""> **[Verification](docs/evidence.md)** | Check what changed against independently chosen criteria before accepting it. |
| <img src="assets/readme/activity.svg" width="22" height="22" alt=""> **[Observability](docs/native-benchmark.md)** | Preview a local benchmark and compare compatible runs without guessing why results changed. |
| <img src="assets/readme/workflow.svg" width="22" height="22" alt=""> **[Interoperability](docs/adapters.md)** | Preview project skills and hand off only the files or notes you reviewed. |

## Supported agents

<img src="assets/readme/shared.svg" width="440" alt="Claude Code, Antigravity, OpenCode and Codex can use the shared CLI where their host allows it. Optional skills and local MCP discovery depend on the client. Persistence and Perception lead the same toolkit, alongside five supporting extensions.">

| Agent | Available route |
| --- | --- |
| **Claude Code** | Shared CLI, project skills and explicit local MCP setup. No toolkit-managed native launcher. |
| **Google Antigravity** | Shared CLI and an [opt-in local skill bundle](plugins/antigravity/README.md). Native discovery is not yet qualified; no toolkit-managed launcher. |
| **OpenCode** | Shared CLI, project skills for verified reader configurations and local MCP. Toolkit-managed launch is research only, not included. |
| **Codex** | Shared CLI and project skills; opt-in native runner on eligible Linux hosts. Provider-backed qualification is pending. |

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

[Contributions](CONTRIBUTING.md) are welcome. Start with a focused use case or
a reproducible issue. [MIT license](LICENSE).
