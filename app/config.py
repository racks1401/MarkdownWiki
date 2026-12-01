"""Configuration settings for the engineering wiki."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Settings:
    """Application paths and runtime configuration."""

    vault_dir: Path
    db_path: Path
    templates_dir: Path = BASE_DIR / "templates"
    static_dir: Path = BASE_DIR / "static"


def get_settings(
    vault_dir: str | Path | None = None,
    db_path: str | Path | None = None,
) -> Settings:
    """Resolve settings from explicit arguments or environment variables."""
    raw_vault = vault_dir if vault_dir is not None else os.getenv("WIKI_VAULT_DIR", "./sample_vault")
    raw_db = db_path if db_path is not None else os.getenv("WIKI_DB_PATH", "./wiki_index.db")

    resolved_vault = Path(raw_vault).expanduser().resolve()
    resolved_db = Path(raw_db).expanduser().resolve()
    return Settings(vault_dir=resolved_vault, db_path=resolved_db)
