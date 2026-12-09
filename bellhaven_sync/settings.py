"""Load local settings. Tokens stay in the environment, never in Git."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_WEBSITE_URL = "https://analyst-assessment-production.up.railway.app"
DEFAULT_API_BASE_URL = f"{DEFAULT_WEBSITE_URL}/api/v1"


def load_env_file(path: Path) -> None:
    """Read a simple .env file. Existing environment variables win."""
    if not path.is_file():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip("'").strip('"')
        if key:
            os.environ.setdefault(key, value)


@dataclass(frozen=True)
class Settings:
    website_url: str
    api_base_url: str
    api_token: str = field(repr=False)
    allow_writes: bool

    @property
    def has_token(self) -> bool:
        return bool(self.api_token.strip())


def load_settings(env_file: Path | None = None) -> Settings:
    """Build settings from the process environment and an optional .env file."""
    if env_file is not None:
        load_env_file(env_file)
    else:
        load_env_file(Path.cwd() / ".env")

    allow_raw = os.environ.get("BELLHAVEN_ALLOW_WRITES", "no").strip().lower()
    return Settings(
        website_url=os.environ.get("BELLHAVEN_WEBSITE_URL", DEFAULT_WEBSITE_URL).rstrip("/"),
        api_base_url=os.environ.get("BELLHAVEN_API_BASE_URL", DEFAULT_API_BASE_URL).rstrip("/"),
        api_token=os.environ.get("BELLHAVEN_API_TOKEN", ""),
        allow_writes=allow_raw == "yes",
    )
