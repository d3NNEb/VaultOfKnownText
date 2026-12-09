"""Resolve writable per-user application directories."""
from __future__ import annotations

import os
from pathlib import Path

APP_DIRECTORY_NAME = "VaultOfKnownText"


def get_data_root() -> Path:
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    else:
        base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    return base / APP_DIRECTORY_NAME


def ensure_app_directories() -> dict[str, Path]:
    root = get_data_root()
    paths = {
        "root": root,
        "database_dir": root / "database",
        "models": root / "models",
        "logs": root / "logs",
        "cache": root / "cache",
    }
    for directory in paths.values():
        directory.mkdir(parents=True, exist_ok=True)
    paths["database"] = paths["database_dir"] / "knowledge.db"
    return paths
