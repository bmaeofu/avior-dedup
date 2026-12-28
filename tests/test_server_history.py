"""Tests for the persistent run history store (server/history.py)."""

from __future__ import annotations

import importlib

import pytest


@pytest.fixture()
def history(tmp_path, monkeypatch):
    """Fresh history module bound to a temporary config dir."""
    monkeypatch.setenv("AVIOR_DEDUP_CONFIG_DIR", str(tmp_path))
    from avior_dedup import config
    config.reload()
    config._CONFIG_DIR = None  # force re-resolution to the temp dir
    from avior_dedup.server import history as history_module
    importlib.reload(history_module)
    history_module.init_db()
    yield history_module
    config.reload()
    config._CONFIG_DIR = None


def test_record_and_list_runs(history):
    rid = history.record_run("dedup", "m", {"mode": "m", "source": "/s", "target": "/t"})
    assert rid > 0
    runs = history.list_runs()
    assert len(runs) == 1
    assert runs[0]["module"] == "dedup"
    assert runs[0]["mode"] == "m"
    assert runs[0]["status"] == "running"
    assert runs[0]["params"]["source"] == "/s"


def test_finish_run_sets_status_and_summary(history):
    rid = history.record_run("searchmove", "test", {"mode": "test", "source": "/s", "dest": "/d"})
    history.finish_run(rid, "completed", {"files_matched": 5})
    run = history.get_run(rid)
    assert run["status"] == "completed"
    assert run["summary"]["files_matched"] == 5
    assert run["finished_at"] is not None


def test_list_runs_filters_by_module(history):
    history.record_run("dedup", "m", {})
    history.record_run("searchmove", "test", {})
    assert [r["module"] for r in history.list_runs("dedup")] == ["dedup"]
    assert [r["module"] for r in history.list_runs("searchmove")] == ["searchmove"]
    assert len(history.list_runs()) == 2


def test_newest_first(history):
    first = history.record_run("dedup", "m", {"n": 1})
    second = history.record_run("dedup", "m", {"n": 2})
    runs = history.list_runs()
    assert runs[0]["id"] == second
    assert runs[1]["id"] == first


def test_init_marks_stale_running_as_failed(history):
    rid = history.record_run("dedup", "m", {})
    assert history.get_run(rid)["status"] == "running"
    history.init_db()
    assert history.get_run(rid)["status"] == "failed"


def test_delete_run(history):
    rid = history.record_run("dedup", "m", {})
    assert history.delete_run(rid) is True
    assert history.get_run(rid) is None
    assert history.delete_run(rid) is False


def test_clear_runs_by_module(history):
    for module, mode in (("dedup", "m"), ("dedup", "f"), ("searchmove", "test")):
        history.finish_run(history.record_run(module, mode, {}), "completed")
    assert history.clear_runs("dedup") == 2
    assert [r["module"] for r in history.list_runs()] == ["searchmove"]
    assert history.clear_runs() == 1
    assert history.list_runs() == []


@pytest.mark.parametrize("module", ["scraper", None])
def test_clear_keeps_running_runs_and_their_log(history, module):
    done = history.record_run("scraper", "run", {})
    history.append_run_log(done, "alt")
    history.finish_run(done, "completed")
    active = history.record_run("scraper", "run", {})
    history.append_run_log(active, "zeile")

    assert history.clear_runs(module) == 1
    assert history.list_run_log(done) == []
    assert history.list_run_log(active) == ["zeile"]
    history.finish_run(active, "completed", {"n": 1})
    assert history.get_run(active)["summary"] == {"n": 1}


def test_concurrent_log_appends_all_land(history):
    """Parallel appenders must not lose lines or hit lock errors."""
    from concurrent.futures import ThreadPoolExecutor

    rid = history.record_run("scraper", "run", {})
    total = 400

    def append(batch: int) -> None:
        for i in range(25):
            history.append_run_log(rid, f"batch-{batch}-line-{i}")

    with ThreadPoolExecutor(max_workers=16) as pool:
        list(pool.map(append, range(total // 25)))

    assert len(history.list_run_log(rid)) == total


def test_wal_journal_mode_enabled(history):
    with history._connect() as conn:
        mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
    assert str(mode).lower() == "wal"
