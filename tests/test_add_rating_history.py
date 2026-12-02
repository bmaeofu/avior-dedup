"""Tests for add_rating history helpers (run_log, source directories)."""

from __future__ import annotations

import importlib

import pytest


@pytest.fixture()
def history(tmp_path, monkeypatch):
    """Fresh history module bound to a temporary config dir."""
    monkeypatch.setenv("AVIOR_DEDUP_CONFIG_DIR", str(tmp_path))
    from avior_dedup import config

    config.reload()
    config._CONFIG_DIR = None
    from avior_dedup.server import history as history_module

    importlib.reload(history_module)
    history_module.init_db()
    yield history_module
    config.reload()
    config._CONFIG_DIR = None


def test_run_log_roundtrip_and_order(history):
    rid = history.record_run("add_rating", "run", {"source_dir": "/s"})
    history.append_run_log(rid, "first")
    history.append_run_log(rid, "second")

    assert history.list_run_log(rid) == ["first", "second"]


def test_update_params(history):
    rid = history.record_run("add_rating", "run", {"source_dir": "/s"})
    history.update_params(
        rid,
        {
            "source_dir": "/s",
            "output_file": "/s/rating_output.txt",
            "flags": [],
            "log_file": "/config/addrating_1.log",
        },
    )

    params = history.get_run(rid)["params"]
    assert params["log_file"] == "/config/addrating_1.log"
    assert params["flags"] == []


def test_result_lines_filter_and_order(history):
    first = history.record_run("add_rating", "run", {})
    second = history.record_run("add_rating", "run", {})
    history.append_run_log(first, "UPDATED: a - added")
    history.append_run_log(first, "noise")
    history.append_run_log(second, "LOW SCORE: b")
    history.append_run_log(second, "OK:\tstatus")

    results = history.list_result_lines(["UPDATED:", "LOW SCORE:", "OK:\t"])

    assert [row["run_id"] for row in results] == [second, second, first]
    assert results[0]["line"] == "LOW SCORE: b"


def test_delete_run_removes_log_lines(history):
    rid = history.record_run("add_rating", "run", {})
    history.append_run_log(rid, "UPDATED: a")

    assert history.delete_run(rid) is True
    assert history.list_run_log(rid) == []


def test_clear_runs_removes_log_lines_for_module(history):
    rid = history.record_run("add_rating", "run", {})
    history.append_run_log(rid, "ADDED: x")
    other = history.record_run("dedup", "m", {})

    assert history.clear_runs("add_rating") == 1
    assert history.list_run_log(rid) == []
    assert history.get_run(other) is not None


def test_source_directories(history):
    added = history.add_source_dir("add_rating", "/media/films")
    assert added["path"] == "/media/films"

    with pytest.raises(Exception):
        history.add_source_dir("add_rating", "/media/films")

    assert history.list_source_dirs("add_rating") == [added]
    assert history.list_source_dirs("scraper") == []
    assert history.delete_source_dir("add_rating", added["id"]) is True
    assert history.delete_source_dir("add_rating", added["id"]) is False
    assert history.list_source_dirs("add_rating") == []


def test_legacy_source_dir_table_is_migrated(tmp_path, monkeypatch):
    """Rows from the old add_rating_source_dirs table move into the shared store."""
    import sqlite3

    monkeypatch.setenv("AVIOR_DEDUP_CONFIG_DIR", str(tmp_path))
    from avior_dedup import config

    config.reload()
    config._CONFIG_DIR = None

    conn = sqlite3.connect(str(tmp_path / "run_history.sqlite"))
    conn.execute(
        "CREATE TABLE add_rating_source_dirs ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "path TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL)"
    )
    conn.execute(
        "INSERT INTO add_rating_source_dirs (path, created_at) "
        "VALUES ('/media/films', '2026-01-01 00:00:00')"
    )
    conn.commit()
    conn.close()

    from avior_dedup.server import history

    importlib.reload(history)
    history.init_db()

    assert history.list_source_dirs("add_rating") == [{"id": 1, "path": "/media/films"}]
    history.init_db()
    assert history.list_source_dirs("add_rating") == [{"id": 1, "path": "/media/films"}]

    config.reload()
    config._CONFIG_DIR = None
