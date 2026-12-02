"""Install the skill shipped with this exact package release."""
import hashlib
from importlib.resources import files
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from .models import UIControlError


def install(agent: str, path: str | None = None) -> dict:
    roots = {
        "codex": Path(os.environ.get("CODEX_HOME", str(Path.home() / ".codex"))) / "skills",
        "claude": Path.home() / ".claude/skills",
        "generic": Path.home() / ".agents/skills",
    }
    target = Path(path).expanduser() if path else roots[agent] / "control-local-ui"
    if target.name != "control-local-ui":
        raise UIControlError("Skill directory must end with control-local-ui")
    target.mkdir(parents=True, exist_ok=True)
    destination = target / "SKILL.md"
    content = files("codex_ui").joinpath("data/SKILL.md").read_bytes()
    existing = destination.read_bytes() if destination.exists() else None
    backup = None
    if existing != content:
        if existing is not None:
            backup = target / "SKILL.md.previous"
            if backup.exists() and backup.read_bytes() != existing:
                backup = target / f"SKILL.md.previous.{hashlib.sha256(existing).hexdigest()}"
            try:
                with backup.open("xb") as handle:
                    handle.write(existing)
            except FileExistsError:
                if backup.read_bytes() != existing:
                    raise UIControlError(f"Skill backup changed during installation: {backup}")
        handle = NamedTemporaryFile(dir=target, prefix=".SKILL-", delete=False)
        temporary = Path(handle.name)
        try:
            with handle:
                handle.write(content)
            temporary.replace(destination)
        finally:
            temporary.unlink(missing_ok=True)
    return {"agent": agent, "skill_path": str(destination), "backup": str(backup) if backup else None}
