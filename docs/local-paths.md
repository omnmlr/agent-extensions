# Path checks on Windows

Use ordinary absolute drive paths (for example `C:\Work\demo\clip.wav`) or
plain relative names inside a trusted local directory. Choose a local temporary
directory and a trusted PATH. For FFmpeg tools, name an absolute directory with
the actual `ffmpeg.exe` and `ffprobe.exe`, not a batch wrapper or the working
directory.

The shared preflight in [`_paths.py`](../src/agent_extensions/_paths.py)
rejects explicit network and device namespace prefixes on all platforms.
On Windows it also rejects drive-relative (`C:folder`), root-only (`\folder`),
parent traversal (`..`), reserved device names, streams and ambiguous trailing
spaces or dots. It checks existing ancestors from the drive root without
following links. A symlink, junction, other reparse point or denied ancestor
fails the check. A missing tail is allowed so a command can create a new local
path; use a directory whose existing parents you can inspect.

These are checks on **spelling and metadata**, not a guarantee that a mapped
drive is local, a Windows ACL is private or a file cannot change during use.
Use stable directories under your own control. Each caller retains its own
ownership, file-type and open-time checks. Preflight is not a sandbox.

For contributors: check the spelling before resolving, opening or creating
anything. Check expanded paths too. Keep stricter module-specific rules,
especially the portable subset for persisted project-relative artifacts.
See [Windows naming rules](https://learn.microsoft.com/en-us/windows/win32/fileio/naming-a-file)
and [Python’s path rules](https://docs.python.org/3/library/os.path.html#os.path.isreserved).
The [unit tests](../tests/test_windows_paths.py) use lexical paths and synthetic
metadata, not actual shares, mapped drives or Windows filesystem qualification.
