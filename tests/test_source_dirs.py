"""Tests for the YAML-backed per-module source-directory store."""

from __future__ import annotations

import sqlite3

import pytest

from avior_dedup import config
from avior_dedup.server import source_dirs


@pytest.fixture()
def cfg_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("AVIOR_DEDUP_CONFIG_DIR", str(tmp_path))
    config.reload()
    config._CONFIG_DIR = None
    yield tmp_path
    config.reload()
    config._CONFIG_DIR = None


def test_crud_roundtrip(cfg_dir):
    added = source_dirs.add_source_dir("add_rating", "/media/films")
    assert added == {"id": 1, "path": "/media/films"}

    with pytest.raises(ValueError):
        source_dirs.add_source_dir("add_rating", "/media/films")

    assert source_dirs.list_source_dirs("add_rating") == [added]
    assert source_dirs.list_source_dirs("scraper") == []
    assert source_dirs.delete_source_dir("add_rating", 1) is True
    assert source_dirs.delete_source_dir("add_rating", 1) is False
    assert source_dirs.list_source_dirs("add_rating") == []

    text = (cfg_dir / "add_rating" / "source_dirs.yaml").read_text(encoding="utf-8")
    assert "source_dirs: []" in text


def test_yaml_file_is_readable_and_module_scoped(cfg_dir):
    source_dirs.add_source_dir("scraper", "/media/tv/tobescraped")
    source_dirs.add_source_dir("scraper", "/media/transcoded/HD720")

    text = (cfg_dir / "scraper" / "source_dirs.yaml").read_text(encoding="utf-8")
    assert text == (
        "source_dirs:\n"
        "- /media/tv/tobescraped\n"
        "- /media/transcoded/HD720\n"
    )
    assert not (cfg_dir / "add_rating" / "source_dirs.yaml").exists()


def test_migration_moves_db_rows_into_yaml(cfg_dir):
    conn = sqlite3.connect(str(cfg_dir / "run_history.sqlite"))
    conn.execute(
        "CREATE TABLE source_dirs (id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "module TEXT NOT NULL, path TEXT NOT NULL, created_at TEXT NOT NULL, "
        "UNIQUE(module, path))"
    )
    conn.execute(
        "INSERT INTO source_dirs (module, path, created_at) VALUES "
        "('add_rating', '/media/a', '2026-01-01 00:00:00'), "
        "('scraper', '/media/b', '2026-01-01 00:00:00')"
    )
    conn.execute(
        "CREATE TABLE add_rating_source_dirs (id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "path TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL)"
    )
    conn.execute(
        "INSERT INTO add_rating_source_dirs (path, created_at) "
        "VALUES ('/media/legacy', '2026-01-01 00:00:00')"
    )
    conn.commit()
    conn.close()

    source_dirs.migrate_from_history()

    assert [d["path"] for d in source_dirs.list_source_dirs("add_rating")] == [
        "/media/a",
        "/media/legacy",
    ]
    assert [d["path"] for d in source_dirs.list_source_dirs("scraper")] == ["/media/b"]

    conn = sqlite3.connect(str(cfg_dir / "run_history.sqlite"))
    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master")}
    conn.close()
    assert "source_dirs" not in tables
    assert "add_rating_source_dirs" not in tables

    # Idempotent: a second run keeps the lists and does not fail.
    source_dirs.migrate_from_history()
    assert len(source_dirs.list_source_dirs("add_rating")) == 2
