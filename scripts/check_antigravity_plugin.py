"""Verify the source-only Antigravity bundle without loading any client."""
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from agent_extensions._skill_templates import render_skill

PLUGIN = ROOT / "plugins" / "antigravity"
SKILLS = ("persistence", "perception")
FILES = {
    "plugin.json", "README.md", *(f"skills/ae-{kind}/SKILL.md" for kind in SKILLS)
}
DIRS = {"skills", *(f"skills/ae-{kind}" for kind in SKILLS)}


def main():
    paths = list(PLUGIN.rglob("*"))
    if PLUGIN.is_symlink() or PLUGIN.parent.is_symlink() or any(p.is_symlink() for p in paths):
        raise SystemExit("Antigravity plugin cannot contain symlinks.")
    files = {p.relative_to(PLUGIN).as_posix() for p in paths if p.is_file()}
    dirs = {p.relative_to(PLUGIN).as_posix() for p in paths if p.is_dir()}
    if files != FILES or dirs != DIRS:
        raise SystemExit("Unexpected Antigravity plugin content; expected a skills-only bundle.")
    data = json.loads((PLUGIN / "plugin.json").read_bytes())
    if set(data) != {"$schema", "name", "displayName", "version", "description"} or (
        data["$schema"] != "https://antigravity.google/schemas/v1/plugin.json"
        or data["name"] != "agent-extensions"
    ):
        raise SystemExit("Unexpected Antigravity plugin manifest.")
    for kind in SKILLS:
        # Only Google-documented skill metadata is exported; the instructions,
        # including the explicit request requirement, must remain unchanged.
        expected = render_skill(kind).replace(b"disable-model-invocation: true\n", b"", 1)
        if (PLUGIN / f"skills/ae-{kind}/SKILL.md").read_bytes() != expected:
            raise SystemExit(f"Regenerate {kind} from the shared flagship template.")
    print("Antigravity source bundle: manifest, skills-only scope and template parity verified.")


if __name__ == "__main__":
    main()
