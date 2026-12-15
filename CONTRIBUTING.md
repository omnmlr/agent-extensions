# Contributing to Agent Extensions

Start with one developer problem. Check existing issues and pull requests to
avoid overlap. For a bug, give a minimal reproduction; for a feature, explain
what the host already does and what the toolkit should add. For sensitive
reports, follow the [security policy](SECURITY.md) instead of posting details.

## Run the checkout

Use a reviewed branch, Python 3.11+ with SQLite and a clean virtual
environment. See the [setup instructions](README.md) and the
[host guide](docs/adapters.md) for Windows and POSIX examples.

```sh
python -m pip install --no-deps .
agent-extensions capabilities
python -I -m unittest discover -s tests -v
agent-extensions verify examples/evidence/manifest.json --root examples/evidence/output
python -I examples/resume.py
```

Repeat the install after editing source. Some subprocess tests load modules
from the checkout. The demo should finish with attempts `[1, 2]`.

For [CI's](.github/workflows/ci.yml) installed-only check, run
`python -I scripts/check_wheel.py` with pip 22.3+ and the
[pinned build backend](.github/build-requirements.txt) installed. The script
builds offline from explicitly selected source files, verifies their exact
bytes in the wheel, then installs it in a temporary environment. Only test
files and named examples accompany the suite. Adding a module, test file or
fixture? Update the lists in [check_wheel.py](scripts/check_wheel.py) and run
`python -I -m unittest discover -s scripts -p test_check_wheel.py -v`.
Installing build tools separately may require network access.

Use a clean checkout for ordinary pip installs. Local build artifacts may
contain older versions of a module. The isolated checker ignores these files
and never removes them.

No host login, provider key or model request is needed for these checks.
The Ubuntu 24.04 / Python 3.12 CI cell installs FFmpeg from Ubuntu's signed
archive and requires every real-media fixture to pass. It also requires
the separate FFmpeg and fixture recognizer process tests and two matching
wheel builds. Reproduce the same check in a Linux environment with trusted
FFmpeg and ffprobe on PATH and a private `TMPDIR` outside the checkout:

```sh
python -I scripts/check_wheel.py --require-media --require-asr-process --require-repeatable
```

Other cells can run the optional media and speech-process fixtures if their
dependencies and platform-specific prerequisites are available. The test
summary lists video/audio media and speech-process coverage separately.
These automated checks use synthetic files, not provider models or native
agent clients. Include skip reasons and list only
the operating systems, Python versions and clients you actually tried.
Host probes and benchmark scripts are separate, opt-in checks.

## Change a capability

1. Read the [architecture](docs/architecture.md). Extend an existing module
   if it already owns the behavior. Keep rules in Python, not just in a skill.
2. Add a focused regression test. Include an adverse case: a missing file,
   stale result, interrupted write or insufficient evidence. Use temporary
   directories and synthetic data. Do not run real user agents in unit tests.
3. Keep CLI syntax, JSON output, exit status, documentation and skill examples
   consistent. Test saved-state upgrades against earlier fixtures if changing
   a persistent format. A change to a managed skill also needs a safe upgrade
   and uninstall plan; see [template ownership](docs/adapters.md).
4. Run the relevant tests and the full checks above. For a performance claim,
   include a repeatable command, baseline, sample size, conditions and a
   limitation. Distinguish synthetic inputs from real agent observations.

## Send a focused pull request

Explain the user-visible change, evidence and remaining gaps. Call out any new
filesystem access, subprocess, dependency, network use or permission. Keep
private logs and unrelated files out of the diff. Ask another person to
reproduce important checks on the revision proposed for merge, especially
after changes to storage, installer behavior or trust boundaries.

Contribute only work you can distribute under the [MIT license](LICENSE).
Identify borrowed code, its upstream revision, license and required notices.
Credit actual contributors and describe material AI assistance accurately.
A green test run does not authorize a package publication or an official release.
