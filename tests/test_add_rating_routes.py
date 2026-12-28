"""Deterministic tests for the add_rating API: one-job limit, cancel, rerun paths."""

from __future__ import annotations

import importlib
import threading
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient


@pytest.fixture()
def routes(tmp_path, monkeypatch):
    """Fresh router + history bound to a temp config dir, with a blocking worker."""
    monkeypatch.setenv("AVIOR_DEDUP_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("TMDB_API_KEY", "test-key")

    from avior_dedup import config

    config.reload()
    config._CONFIG_DIR = None

    from avior_dedup.server import history as history_module

    importlib.reload(history_module)
    history_module.init_db()

    from avior_dedup.server import addrating_routes

    release = threading.Event()
    started = threading.Event()

    manager = addrating_routes._manager

    def fake_execute(run_id, argv, env=None, cwd=None, summary=None):
        started.set()
        release.wait(5)
        entry = manager.runs.get(run_id)
        state = "cancelled" if entry is not None and entry.cancelled else "completed"
        history_module.append_run_log(run_id, "ADDED: test")
        history_module.finish_run(run_id, state, dict(summary or {}))
        if entry is not None:
            entry.state = state
        with manager.start_lock:
            manager.active_run_id = None

    monkeypatch.setattr(manager, "execute", fake_execute)

    app = FastAPI()
    app.include_router(addrating_routes.router)
    client = TestClient(app)

    yield client, tmp_path, release, started

    release.set()
    deadline = time.time() + 5
    while manager.active_run_id is not None and time.time() < deadline:
        time.sleep(0.01)
    manager.runs.clear()
    with manager.start_lock:
        manager.active_run_id = None
    config.reload()
    config._CONFIG_DIR = None


def _start(client: TestClient, source_dir) -> int:
    response = client.post(
        "/api/addrating/jobs",
        json={"source_dir": str(source_dir), "output_file": "rating_output.txt", "flags": []},
    )
    assert response.status_code == 201
    return int(response.json()["job_id"])


def test_second_job_is_rejected(routes):
    client, tmp_path, _release, started = routes
    first = _start(client, tmp_path)
    assert started.wait(2)

    second = client.post(
        "/api/addrating/jobs",
        json={"source_dir": str(tmp_path), "output_file": "rating_output.txt", "flags": []},
    )
    assert second.status_code == 409

    detail = client.get(f"/api/addrating/runs/{first}")
    assert detail.status_code == 200
    assert detail.json()["lines"] == []
    assert detail.json()["run"]["module"] == "add_rating"


def test_unknown_and_foreign_runs_return_404(routes):
    client, _tmp_path, _release, _started = routes

    assert client.get("/api/addrating/runs/99999").status_code == 404

    from avior_dedup.server import history

    dedup_id = history.record_run("dedup", "m", {})
    assert client.get(f"/api/addrating/runs/{dedup_id}").status_code == 404


def test_missing_source_and_key_are_rejected(routes, monkeypatch):
    client, _tmp_path, _release, _started = routes

    missing = client.post(
        "/api/addrating/jobs",
        json={"source_dir": "Z:/does/not/exist", "output_file": "rating_output.txt", "flags": []},
    )
    assert missing.status_code == 400

    monkeypatch.delenv("TMDB_API_KEY", raising=False)
    no_key = client.post(
        "/api/addrating/jobs",
        json={"source_dir": str(_tmp_path), "output_file": "rating_output.txt", "flags": []},
    )
    assert no_key.status_code == 400
    assert no_key.json()["detail"] == "TMDB_API_KEY is not set"


def test_results_exclude_foreign_runs(routes):
    from avior_dedup.server import history

    client = routes[0]
    own = history.record_run("add_rating", "run", {})
    foreign = history.record_run("move_transcoded", "run", {})
    line = "UPDATED: local"
    history.append_run_log(own, line)
    history.append_run_log(foreign, "UPDATED: foreign")
    assert client.get("/api/addrating/results").json() == {"results": [{"run_id": own, "line": line}]}


def test_cancel_marks_run_cancelled(routes):
    client, tmp_path, release, started = routes
    run_id = _start(client, tmp_path)
    assert started.wait(2)

    assert client.delete("/api/addrating/runs/999999").status_code == 404
    assert client.delete(f"/api/addrating/runs/{run_id}").status_code == 204
    release.set()

    from avior_dedup.server import history

    deadline = time.time() + 5
    while time.time() < deadline:
        row = history.get_run(run_id)
        if row is not None and row["status"] != "running":
            break
        time.sleep(0.01)

    assert history.get_run(run_id)["status"] == "cancelled"
    assert client.delete(f"/api/addrating/runs/{run_id}").status_code == 409


def test_source_directories(routes):
    client, tmp_path, _release, _started = routes
    path = str(tmp_path / "films")

    first = client.post("/api/addrating/source-dirs", json={"path": path})
    assert first.status_code == 201
    dir_id = first.json()["dir"]["id"]

    assert client.post("/api/addrating/source-dirs", json={"path": path}).status_code == 409
    assert client.get("/api/addrating/source-dirs").json()["dirs"] == [
        {"id": dir_id, "path": path}
    ]
    assert client.delete(f"/api/addrating/source-dirs/{dir_id}").status_code == 204
    assert client.delete(f"/api/addrating/source-dirs/{dir_id}").status_code == 404
