"""Noninteractive, validated configuration with atomic updates."""

import os
import tempfile
from pathlib import Path

from pydantic import Field, ValidationError

from .schemas import StrictModel


class Settings(StrictModel):
    model: str | None = Field(default=None, min_length=1, max_length=200, pattern=r"^\S+$")
    timeout: float = Field(default=120.0, gt=0, le=3600)
    context: int = Field(default=8192, ge=4096, le=131072)

    def with_overrides(self, **changes) -> "Settings":
        return self.model_validate(self.model_dump() | changes) if changes else self


def config_path(project: str = "stagelens") -> Path:
    root = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return root / project / "config.json"


def load_settings() -> Settings:
    for path in (config_path(), config_path("git-ai-checker")):
        try:
            return Settings.model_validate_json(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            continue
        except (OSError, UnicodeError, ValidationError) as exc:
            raise ValueError(f"Invalid configuration at {path}; repair or remove it.") from exc
    return Settings()


def save_settings(settings: Settings) -> None:
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         delete=False) as handle:
            temporary = Path(handle.name)
            handle.write(settings.model_dump_json(indent=2) + "\n")
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
