"""Install repository-local review hooks without replacing other tools' hooks."""

import os
import shlex
import sys
from pathlib import Path

from .gitdiff import git


HEADER = "#!/bin/sh\n# Managed by stagelens hooks install\n"


def configure_hook(repo: str, action: str, *, fast: bool = False) -> dict[str, str]:
    root = os.fsdecode(git("rev-parse", "--show-toplevel", cwd=repo).rstrip(b"\n"))
    directory = git("rev-parse", "--path-format=absolute", "--git-path", "hooks", cwd=root)
    path = Path(os.fsdecode(directory.rstrip(b"\n"))) / "pre-commit"
    if path.is_symlink():
        raise ValueError(f"Refusing to modify a symlink hook: {path}")
    exists = path.exists()
    if exists and not path.read_bytes().startswith(HEADER.encode()):
        raise ValueError(f"Existing hook is not managed by StageLens: {path}. "
                         "Add stagelens review to it manually instead.")
    if action == "uninstall":
        if exists:
            path.unlink()
        return {"status": "Hook removed" if exists else "No hook installed", "path": str(path)}
    if action != "install":
        raise ValueError(f"Unknown hook action: {action}")
    # Keep the venv executable path: resolving its symlink would lose the venv.
    command = shlex.join([os.path.abspath(sys.executable), "-m", "stagelens", "review",
                          *(["--fast"] if fast else [])])
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w" if exists else "x") as hook:
        hook.write(f"{HEADER}exec {command}\n")
    path.chmod(0o755)
    return {"status": "Hook installed", "path": str(path)}
