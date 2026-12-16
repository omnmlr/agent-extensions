"""Static capability hints for agent-assisted setup, never environment detection."""

from . import __version__
from ._skill_templates import EXTENSIONS

# Curated entry points, not an invocation recipe or an exhaustive argv grammar.
# tests/test_foundation.py checks each route and declared option against the parser.
_ROUTES = {
    "perception": (
        ("perception", "inspect"), ("perception", "watch"), ("perception", "listen"),
        ("perception", "compare"), ("perception", "transcribe"),
    ),
    "persistence": (
        ("runtime", "persist"), ("runtime", "run"), ("runtime", "worker"),
        ("runtime", "pause"), ("runtime", "resume"), ("runtime", "background", "start"),
        ("runtime", "background", "wait"), ("host-goal",),
    ),
    "memory": (
        ("remember",), ("recall",), ("forget",), ("revise-decision",), ("decision-history",),
        ("handoff", "export"),
        ("handoff", "import"), ("handoff-brief", "prepare"),
    ),
    "collaboration": (
        ("runtime", "delegate"), ("runtime", "claim"), ("runtime", "dispatch"),
        ("runtime", "submit"), ("runtime", "review"),
    ),
    "verification": (("verify",), ("mcp",)),
    "observability": (("usage",), ("benchmark",), ("detect",), ("detect-plan",)),
    "interoperability": (("doctor",), ("enable",), ("repair",), ("connect",), ("inspect-skill",),
                         ("setup-plan",)),
}

_MEDIA = ("ffmpeg", "ffprobe")
_REQUIREMENTS = {
    ("perception", "inspect"): ("ffprobe",),
    ("perception", "watch"): _MEDIA,
    ("perception", "listen"): _MEDIA,
    ("perception", "compare"): _MEDIA,
    ("perception", "transcribe"): (*_MEDIA, "trusted_whisper_cpp", "compatible_local_weights"),
    ("runtime", "background", "start"): ("installed_virtualenv", "reviewed_launch_plan"),
    ("runtime", "background", "wait"): ("existing_local_receipt",),
    ("runtime", "dispatch"): ("trusted_installed_codex", "authorized_native_login",
                              "separate_reviewed_linked_worktree", "private_current_lease_on_stdin",
                              "reviewed_readable_environment_or_verified_os_read_isolation"),
    ("mcp",): ("selected_local_artifact_directory", "reviewed_manifest_sha256"),
    ("inspect-skill",): ("one_selected_local_skill_file",),
}

# Only exceptional scopes are listed. An omitted platform restriction is not
# an operating-system test; registration says nothing about native host access.
_OPT_IN = {
    ("inspect-skill",): {},
    ("host-goal",): {"required_options": ("--host", "--confirmed-goal-available", "--scope", "--until")},
    ("perception", "transcribe"): {
        "required_options": ("--whisper-cli", "--cli-sha256", "--model", "--model-sha256", "--language"),
    },
    ("runtime", "background", "start"): {
        "platforms": ("linux",),
        "required_options": ("--job", "--max-seconds", "--confirm-plan"),
        "noninteractive_required_options": ("--receipt-id",),
    },
    ("runtime", "background", "wait"): {
        "platforms": ("linux",),
        "required_options": ("--max-seconds",),
    },
    ("runtime", "dispatch"): {
        "platforms": ("linux",),
        "required_options": ("--worker", "--worktree", "--expect-commit", "--codex", "--brief-file",
                             "--brief-sha256", "--artifact", "--max-seconds", "--allow-agent",
                             "--confirm-reviewed-readable-environment"),
    },
    ("mcp",): {
        "tool": "ae_verify_pinned",
        "required_options": ("--verify-root", "--verify-manifest-sha256"),
    },
}


def catalog(registered):
    """Summarize package-owned entry points; do not inspect PATH, state or a host."""
    extensions = []
    for ident, (description, _, _) in EXTENSIONS.items():
        commands = []
        for argv in _ROUTES[ident]:
            if argv[0] not in registered or (argv == ("mcp",) and "verify" not in registered):
                continue
            command = {"argv": list(argv)}
            if argv in _REQUIREMENTS:
                command["requires"] = list(_REQUIREMENTS[argv])
            if argv in _OPT_IN:
                command["activation"] = "explicit_opt_in"
                for field, value in _OPT_IN[argv].items():
                    command[field] = list(value) if isinstance(value, tuple) else value
            commands.append(command)
        extensions.append({
            "id": ident, "skill": f"ae-{ident}", "description": description,
            "registered_commands": commands,
        })
    return {
        "schema": "agent-extensions.extension-catalog/v1",
        "version": __version__,
        "observation": "static_package_catalog",
        "environment_probed": False,
        "extensions": extensions,
    }
