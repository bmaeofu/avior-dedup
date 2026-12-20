"""YAML-backed source-directory suggestions per module.

Stored as ``<config_dir>/<module>/source_dirs.yaml`` (same style as the
bundled ``path_suggestions.yaml``) so the lists stay readable and editable on
the config share. One-time migration moves rows out of the run-history SQLite
tables and drops them.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

import yaml

from avior_dedup import config
from avior_dedup.server.atomic import atomic_write_text

FILE_NAME = "source_dirs.yaml"
MODULES = ("add_rating", "scraper")


def _file(module: str) -> Path:
    return config.module_dir(module, create=False) / FILE_NAME


def _load(module: str) -> list[str]:
    try:
        with open(_file(module), "r", encoding="utf-8") as handle:
            data = yaml.safe_load(handle) or {}
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        return []
    entries = data.get("source_dirs") if isinstance(data, dict) else None
    if not isinstance(entries, list):
        return []
    return [str(entry).strip() for entry in entries if str(entry).strip()]


def _save(module: str, paths: list[str]) -> None:
    path = config.module_dir(module) / FILE_NAME
    text = yaml.safe_dump({"source_dirs": paths}, allow_unicode=True, sort_keys=False)
    atomic_write_text(str(path), text)


def list_source_dirs(module: str) -> list[dict[str, Any]]:
    """Return saved source directories; ids are 1-based positions."""
    return [
        {"id": index, "path": path}
        for index, path in enumerate(_load(module), start=1)
    ]


def add_source_dir(module: str, path: str) -> dict[str, Any]:
    """Append a source directory; raises ValueError when already saved."""
    paths = _load(module)
    if path in paths:
        raise ValueError(path)
    paths.append(path)
    _save(module, paths)
    return {"id": len(paths), "path": path}


def delete_source_dir(module: str, dir_id: int) -> bool:
    """Remove a source directory by its position. True when a row was removed."""
    paths = _load(module)
    if not 1 <= dir_id <= len(paths):
        return False
    del paths[dir_id - 1]
    _save(module, paths)
    return True


def migrate_from_history() -> None:
    """Move DB-stored source dirs into the per-module YAML files, then drop the tables."""
    db_path = config.config_dir() / "run_history.sqlite"
    if not db_path.is_file():
        return
    conn = sqlite3.connect(str(db_path))
    try:
        tables = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        for module in MODULES:
            paths = _load(module)
            if "source_dirs" in tables:
                rows = conn.execute(
                    "SELECT path FROM source_dirs WHERE module = ?", (module,)
                ).fetchall()
                paths.extend(row[0] for row in rows if row[0] not in paths)
            if module == "add_rating" and "add_rating_source_dirs" in tables:
                rows = conn.execute(
                    "SELECT path FROM add_rating_source_dirs"
                ).fetchall()
                paths.extend(row[0] for row in rows if row[0] not in paths)
            if paths:
                _save(module, paths)
        for table in ("add_rating_source_dirs", "source_dirs"):
            if table in tables:
                conn.execute(f"DROP TABLE {table}")
        conn.commit()
    finally:
        conn.close()
