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
    for module in ("scraper", "move_transcoded"):
        foreign = history.record_run(module, "run", {})
        history.append_run_log(foreign, "UPDATED: foreign")
        history.append_run_log(foreign, "TRANSFER SUMMARY: foreign")
    second = history.record_run("add_rating", "run", {})
    history.append_run_log(first, "UPDATED: a - added")
    history.append_run_log(first, "noise")
    history.append_run_log(second, "LOW SCORE: b")
    history.append_run_log(second, "OK:\tstatus")

    assert history.list_result_lines("add_rating", []) == []
    results = history.list_result_lines("add_rating", ["UPDATED:", "LOW SCORE:", "OK:\t", "SUMMARY:"])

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
    history.finish_run(rid, "completed")
    other = history.record_run("dedup", "m", {})

    assert history.clear_runs("add_rating") == 1
    assert history.list_run_log(rid) == []
    assert history.get_run(other) is not None


