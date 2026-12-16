"""Keep video preview writes relative to a checked output directory."""

from contextlib import contextmanager
import hashlib
import os
from pathlib import Path
import stat


def pinned_outputs_supported():
    return (os.name == "posix" and hasattr(os, "O_DIRECTORY") and hasattr(os, "O_NOFOLLOW")
            and all(operation in os.supports_dir_fd for operation in (os.open, os.stat, os.mkdir, os.unlink))
            and os.stat in os.supports_follow_symlinks)


def _directory(info):
    if not stat.S_ISDIR(info.st_mode):
        raise OSError("video evidence target is not an ordinary directory")
    return info


def _same(expected, info):
    if not os.path.samestat(expected, info):
        raise OSError("video evidence output identity changed")


def _sig(info):
    return (info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns,
            info.st_ctime_ns, info.st_nlink)


def _receipt(name, data):
    return {"file": name, "sha256": hashlib.sha256(data).hexdigest()}


class _Pinned:
    def __init__(self, destination, requested, parent, directory, identity):
        self.destination = destination
        self.requested = requested
        self.parent = parent
        self.directory = directory
        self.identity = identity
        self.parent_identity = os.fstat(parent)
        self.files = {}

    def _target(self):
        parent_path = _directory(self.destination.parent.lstat())
        _same(self.parent_identity, parent_path)
        by_dir = _directory(os.stat(self.destination.name, dir_fd=self.parent, follow_symlinks=False))
        _same(self.identity, by_dir)
        _same(self.identity, _directory(self.requested.lstat()))
        held = _directory(os.fstat(self.directory))
        if held.st_uid != os.geteuid() or stat.S_IMODE(held.st_mode) & 0o077:
            raise OSError("video evidence output directory is no longer private")
        _same(self.identity, held)

    def unchanged(self):
        self._target()
        for name, expected in self.files.items():
            observed = os.stat(name, dir_fd=self.directory, follow_symlinks=False)
            if _sig(observed) != expected:
                raise OSError("video evidence artifact changed")

    def discard_manifest(self):
        name = "review.json"
        expected = self.files.get(name)
        if expected is not None:
            try:
                observed = os.stat(name, dir_fd=self.directory, follow_symlinks=False)
                if _sig(observed) == expected:
                    os.unlink(name, dir_fd=self.directory)
            except OSError:
                pass  # Best effort; no success receipt on any rejected export.

    def write(self, name, data):
        self._target()
        if (not isinstance(name, str) or Path(name).name != name or
                name in ("", ".", "..") or name in self.files):
            raise OSError("invalid video evidence artifact name")
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
        with os.fdopen(os.open(name, flags, 0o600, dir_fd=self.directory), "wb") as output:
            if output.write(data) != len(data):
                raise OSError("short video evidence write")
            output.flush()
            written = os.fstat(output.fileno())
            if not stat.S_ISREG(written.st_mode) or written.st_nlink != 1:
                raise OSError("video evidence artifact changed")
            self.files[name] = _sig(written)
        self.unchanged()
        return _receipt(name, data)


class _PathOnly:
    """Legacy non-pack output for platforms without checked descriptor writes."""

    def __init__(self, path, requested):
        self.path, self.requested = path, requested
        self.identity = _directory(path.lstat())

    def unchanged(self):
        _same(self.identity, _directory(self.path.lstat()))
        _same(self.identity, _directory(self.requested.lstat()))

    def write(self, name, data):
        self.unchanged()
        with (self.path / name).open("xb") as output:
            if output.write(data) != len(data):
                raise OSError("short video evidence write")
        self.unchanged()
        return _receipt(name, data)


@contextmanager
def output_directory(destination, requested, *, require_pinned, expected_parent=None):
    if not pinned_outputs_supported():
        if require_pinned:
            raise OSError("review pack requires checked directory descriptors")
        destination.mkdir(mode=0o700, exist_ok=False)
        writer = _PathOnly(destination, requested)
        writer.unchanged()
        yield writer
        writer.unchanged()
        return

    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    parent = os.open(destination.parent, flags)
    try:
        held_parent = _directory(os.fstat(parent))
        _same(_directory(destination.parent.lstat()), held_parent)
        if expected_parent is not None:
            _same(expected_parent, held_parent)
        os.mkdir(destination.name, mode=0o700, dir_fd=parent)
        identity = _directory(os.stat(destination.name, dir_fd=parent, follow_symlinks=False))
        descriptor = os.open(destination.name, flags, dir_fd=parent)
        try:
            writer = _Pinned(destination, requested, parent, descriptor, identity)
            try:
                writer.unchanged()
                yield writer
                writer.unchanged()
            except BaseException:
                writer.discard_manifest()
                raise
        finally:
            os.close(descriptor)
    finally:
        os.close(parent)
