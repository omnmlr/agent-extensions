"""Read one selected Skill header using a deliberately restricted scalar grammar."""

from contextlib import contextmanager
import os
from pathlib import Path
import re
import stat

from ._paths import has_network_path_prefix, is_link, valid_windows_spelling, windows_path_ok

_MAX_FILE = 256 * 1024
_MAX_HEADER = 8192
_MAX_LINES = 64
_MAX_PATH_COMPONENTS = 64
_SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
_KEY_VALUE = re.compile(r"([a-z][a-z0-9_/-]*):(?: +(.*))?")
_PLAIN = re.compile(r"[A-Za-z][A-Za-z0-9 ,.;?!/_+()'@%-]*")
_AMBIGUOUS = {"yes", "no", "on", "off", "true", "false", "null", "y", "n"}
_CORE = {"name", "description", "license", "compatibility", "allowed-tools", "metadata"}
_NATIVE = {"disable-model-invocation", "user-invocable"}
_KNOWN_MAP = {"author", "version", "short-description", "opencode/autoinvoke"}
_FILE = "SKILL.md"
_NOT_CHECKED = [
    "skill_body", "companion_files", "dependencies", "effective_host_settings",
    "discovery_and_execution", "permissions_and_safety",
]


class _NotAssessed(ValueError):
    def __init__(self, code, line=None):
        super().__init__(code)
        self.issue = {"code": code}
        if line is not None:
            self.issue["line"] = line


def _header(stream):
    """Read only complete header lines, unbuffered so no body is read ahead."""
    remaining = _MAX_HEADER
    lines = []
    for number in range(1, _MAX_LINES + 1):
        line = stream.readline(remaining + 1)
        if not line:
            raise _NotAssessed("opening_delimiter_missing" if number == 1
                               else "closing_delimiter_missing", number)
        if len(line) > remaining:
            raise _NotAssessed("header_byte_limit", number)
        remaining -= len(line)
        if line.endswith(b"\r\n"):
            line = line[:-2]
        elif line.endswith(b"\n"):
            line = line[:-1]
        if number == 1:
            if line != b"---":
                raise _NotAssessed("opening_delimiter_must_be_first_line", number)
        elif line == b"---":
            return lines
        else:
            try:
                lines.append((number, line.decode("utf-8")))
            except UnicodeError:
                raise _NotAssessed("header_is_not_utf8", number) from None
    raise _NotAssessed("header_line_limit")


def _regular(info):
    return stat.S_ISREG(info.st_mode) and not is_link(info) and info.st_nlink == 1


def _file_version(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _same_open(before, after):
    if not (os.path.samestat(before, after) and before.st_size == after.st_size
            and before.st_mtime_ns == after.st_mtime_ns):
        return False
    if os.name == "nt":
        # Windows path stat and handle fstat can report different kinds of
        # ctime (CPython #157671). Compare ctime only within the same handle.
        return getattr(before, "st_birthtime_ns", None) == getattr(after, "st_birthtime_ns", None)
    return before.st_ctime_ns == after.st_ctime_ns


def _read_at(name, parent=None):
    before = os.stat(name, dir_fd=parent, follow_symlinks=False)
    if not _regular(before):
        raise _NotAssessed("regular_unlinked_file_required")
    if before.st_size > _MAX_FILE:
        raise _NotAssessed("file_size_limit")
    flags = (os.O_RDONLY | getattr(os, "O_BINARY", 0) |
             getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    with os.fdopen(os.open(name, flags, dir_fd=parent), "rb", buffering=0) as stream:
        opened = os.fstat(stream.fileno())
        if not _regular(opened) or not _same_open(before, opened):
            raise _NotAssessed("file_changed")
        lines = _header(stream)
        after = os.fstat(stream.fileno())
        current = os.stat(name, dir_fd=parent, follow_symlinks=False)
        if (not _regular(after) or not _regular(current)
                or _file_version(opened) != _file_version(after) or not _same_open(current, after)):
            raise _NotAssessed("file_changed")
    return lines


@contextmanager
def _pin_parent(path):
    """Open each existing ancestor without following a link on capable POSIX."""
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | getattr(os, "O_NONBLOCK", 0)
    fd = os.open(path.anchor, flags)
    try:
        for part in path.parts[1:-1]:
            step = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = step
        yield fd
    finally:
        os.close(fd)


def _directory_info(path):
    info = path.lstat()
    if is_link(info) or not stat.S_ISDIR(info.st_mode):
        raise _NotAssessed("ordinary_local_directory_required")
    return info


def _read_selected(raw):
    if (not raw or len(raw) > 4096 or "\x00" in raw or has_network_path_prefix(raw)
            or (os.name == "nt" and not valid_windows_spelling(raw))):
        raise _NotAssessed("ordinary_local_skill_path_required")
    separator_form = raw.replace("\\", "/") if os.name == "nt" else raw
    path = Path(raw)
    if separator_form.rsplit("/", 1)[-1] != _FILE or ".." in path.parts:
        raise _NotAssessed("select_one_skill_md_file")
    if not windows_path_ok(raw):
        raise _NotAssessed("ordinary_local_skill_path_required")
    path = path.absolute()
    if len(path.parts) > _MAX_PATH_COMPONENTS:
        raise _NotAssessed("path_component_limit")
    if os.open in os.supports_dir_fd and os.stat in os.supports_dir_fd and hasattr(os, "O_NOFOLLOW"):
        with _pin_parent(path) as parent:
            return path.parent.name, _read_at(_FILE, parent)
    # Platforms without pinned directory descriptors require a stable local
    # directory. Reject link/reparse ancestry before and after the bounded read.
    ancestors = [(directory, _directory_info(directory)) for directory in reversed(path.parents)]
    lines = _read_at(path)
    if any(not os.path.samestat(before, _directory_info(directory)) for directory, before in ancestors):
        raise _NotAssessed("directory_changed")
    return path.parent.name, lines


def _scalar(value, number):
    if value and len(value) >= 2 and value[0] in ("'", '"') and value[-1] == value[0]:
        inner = value[1:-1]
        if value[0] not in inner and (value[0] != '"' or "\\" not in inner) and all(
                ch.isprintable() for ch in inner):
            return inner
    elif value and _PLAIN.fullmatch(value) and value.casefold() not in _AMBIGUOUS:
        return value
    raise _NotAssessed("unsupported_scalar", number)


def _marker(value, number):
    if value not in ("true", "false"):
        raise _NotAssessed("unsupported_marker", number)
    return value == "true"


def _parse(lines):
    fields, metadata, numbers = {}, {}, {}
    in_metadata = False
    for number, line in lines:
        if "\t" in line or any(not ch.isprintable() for ch in line):
            raise _NotAssessed("unsupported_header_characters", number)
        if not line.strip(" ") or line.lstrip(" ").startswith("#"):
            continue
        child = line.startswith("  ") and not line.startswith("   ")
        if line.startswith(" ") and not (child and in_metadata):
            raise _NotAssessed("unsupported_indentation", number)
        match = _KEY_VALUE.fullmatch((line[2:] if child else line).rstrip(" "))
        if match is None:
            raise _NotAssessed("unsupported_mapping_syntax", number)
        key, value = match.groups()
        if child:
            if key in metadata:
                raise _NotAssessed("duplicate_key", number)
            if key not in _KNOWN_MAP:
                raise _NotAssessed("unrecognized_metadata_key", number)
            metadata[key] = (_marker(value, number) if key == "opencode/autoinvoke"
                             else _scalar(value, number))
            continue
        if key in fields:
            raise _NotAssessed("duplicate_key", number)
        if key not in (_CORE | _NATIVE):
            raise _NotAssessed("unrecognized_header_key", number)
        numbers[key] = number
        in_metadata = key == "metadata"
        if in_metadata and value is not None:
            raise _NotAssessed("unsupported_metadata_shape", number)
        fields[key] = (None if in_metadata else _marker(value, number) if key in _NATIVE
                       else _scalar(value, number))
    if "metadata" in fields and not metadata:
        raise _NotAssessed("unsupported_empty_metadata_mapping", numbers["metadata"])
    return fields, metadata, numbers


def _core_issues(parent, fields, numbers):
    issues = [{"code": f"missing_{key}"} for key in ("name", "description") if key not in fields]
    name = fields.get("name")
    if name is not None:
        if len(name) > 64 or not _SLUG.fullmatch(name):
            issues.append({"code": "ascii_portability_name_required", "line": numbers["name"]})
        elif name != parent:
            issues.append({"code": "name_does_not_match_parent", "line": numbers["name"]})
    for key, limit in (("description", 1024), ("compatibility", 500)):
        if key in fields and (not fields[key].strip() or len(fields[key]) > limit):
            issues.append({"code": f"{key}_length_outside_common_range", "line": numbers[key]})
    return issues


def inspect_skill(path):
    report = {
        "schema": "agent-extensions.skill-header-inspection/v1",
        "scope": "restricted_frontmatter_only",
        "not_checked": list(_NOT_CHECKED),
    }
    try:
        parent, lines = _read_selected(path)
        fields, metadata, numbers = _parse(lines)
    except _NotAssessed as error:
        return {**report, "assessment": "not_assessed", "issues": [error.issue], "exit_code": 2}
    except (OSError, UnicodeError):
        return {**report, "assessment": "not_assessed",
                "issues": [{"code": "unreadable_or_unstable_input"}], "exit_code": 2}
    issues = _core_issues(parent, fields, numbers)
    if issues:
        return {**report, "assessment": "known_common_metadata_mismatch", "issues": issues, "exit_code": 1}
    open_catalog = metadata.get("opencode/autoinvoke")
    manual_hint = fields.get("disable-model-invocation") is True
    opencode = "no_suppression_marker_observed"
    if open_catalog is False:
        opencode = "suppression_marker_present"
    elif open_catalog is True:
        opencode = ("advertisement_marker_takes_precedence" if manual_hint
                    else "advertisement_marker_present")
    elif manual_hint:
        opencode = "compatible_suppression_marker_present"
    observations = []
    if "allowed-tools" in fields:
        observations.append("tool_declaration_requires_host_review")
    if "compatibility" in fields or "license" in fields:
        observations.append("requirements_and_license_are_declarations_only")
    return {
        **report, "assessment": "recognized_metadata_subset", "issues": [], "observations": observations,
        "host_advisories": {
            "claude-code": {
                "model_invocation": "disable_marker_present" if manual_hint else "no_disable_marker_observed",
                "user_invocation": ("hide_marker_present" if fields.get("user-invocable") is False
                                    else "no_hide_marker_observed"),
            },
            "codex": "invocation_policy_companion_not_inspected",
            "opencode-v2": opencode,
            "opencode-v1": "these_markers_do_not_establish_implicit_invocation_control",
        },
        "exit_code": 0,
    }


def _handle(args):
    return inspect_skill(args.file)


def register(subparsers):
    parser = subparsers.add_parser("inspect-skill", help="Inspect one local Skill header without loading its body.")
    parser.add_argument("file", metavar="SKILL.md", help="One explicitly selected regular local SKILL.md file.")
    parser.set_defaults(handler=_handle)
