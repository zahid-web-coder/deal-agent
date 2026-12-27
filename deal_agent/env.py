"""Finds the project folder and reads its .env file, so a key never has to be typed in a command or stored in code."""

import os
from pathlib import Path

_SOURCE = Path(__file__).resolve().parents[1]


def home() -> Path:
    """Where .env, data/ and results/ live: DEAL_HOME, else the project folder, else the current folder (in Docker)."""
    if chosen := os.environ.get("DEAL_HOME"):
        return Path(chosen)
    return _SOURCE if (_SOURCE / "pyproject.toml").exists() else Path.cwd()


def load() -> None:
    file = home() / ".env"
    for line in file.read_text().splitlines() if file.exists() else []:
        name, found, value = line.partition("=")
        if found and not name.strip().startswith("#"):
            os.environ.setdefault(name.strip(), value.strip().strip("'\""))
