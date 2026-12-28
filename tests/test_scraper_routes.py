"""Deterministic tests for the scraper API: one-job limit, cancel, rerun, config files."""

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

    from avior_dedup.server import scraper_routes

    release = threading.Event()
    started = threading.Event()

    manager = scraper_routes._manager

    def fake_execute(run_id, argv, env=None, cwd=None, summary=None):
        started.set()
        release.wait(5)
        entry = manager.runs.get(run_id)
        state = "cancelled" if entry is not None and entry.cancelled else "completed"
        history_module.append_run_log(run_id, "SUMMARY: scanned=1")
        history_module.finish_run(run_id, state, dict(summary or {}))
        if entry is not None:
            entry.state = state
        with manager.start_lock:
            manager.active_run_id = None

    monkeypatch.setattr(manager, "execute", fake_execute)

    app = FastAPI()
    app.include_router(scraper_routes.router)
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
        "/api/scraper/jobs",
        json={
            "source_dir": str(source_dir),
            "output_file": "scraper_output.txt",
            "flags": ["--recursive"],
        },
    )
    assert response.status_code == 201
    return int(response.json()["job_id"])


def _wait_finished(history_module, run_id: int) -> str:
    deadline = time.time() + 5
    while time.time() < deadline:
        row = history_module.get_run(run_id)
        if row is not None and row["status"] != "running":
            return row["status"]
        time.sleep(0.01)
    raise AssertionError("run did not finish")


def test_second_job_is_rejected(routes):
    client, tmp_path, _release, started = routes
    first = _start(client, tmp_path)
    assert started.wait(2)

    second = client.post(
        "/api/scraper/jobs",
        json={"source_dir": str(tmp_path), "output_file": "scraper_output.txt", "flags": []},
    )
    assert second.status_code == 409

    detail = client.get(f"/api/scraper/runs/{first}")
    assert detail.status_code == 200
    assert detail.json()["lines"] == []
    assert detail.json()["run"]["module"] == "scraper"


def test_unknown_and_foreign_runs_return_404(routes):
    client, _tmp_path, _release, _started = routes

    assert client.get("/api/scraper/runs/99999").status_code == 404

    from avior_dedup.server import history

    dedup_id = history.record_run("dedup", "m", {})
    assert client.get(f"/api/scraper/runs/{dedup_id}").status_code == 404


def test_missing_source_and_key_are_rejected(routes, monkeypatch):
    client, tmp_path, _release, _started = routes

    missing = client.post(
        "/api/scraper/jobs",
        json={"source_dir": "Z:/does/not/exist", "output_file": "scraper_output.txt", "flags": []},
    )
    assert missing.status_code == 400

    monkeypatch.delenv("TMDB_API_KEY", raising=False)
    no_key = client.post(
        "/api/scraper/jobs",
        json={"source_dir": str(tmp_path), "output_file": "scraper_output.txt", "flags": []},
    )
    assert no_key.status_code == 400
    assert no_key.json()["detail"] == "TMDB_API_KEY is not set"


def test_results_exclude_foreign_runs(routes):
    from avior_dedup.server import history

    client = routes[0]
    own = history.record_run("scraper", "run", {})
    foreign = history.record_run("move_transcoded", "run", {})
    line = "SUMMARY: local"
    history.append_run_log(own, line)
    history.append_run_log(foreign, "TRANSFER SUMMARY: foreign")
    assert client.get("/api/scraper/results").json() == {"results": [{"run_id": own, "line": line}]}

def test_cancel_marks_run_cancelled(routes):
    client, tmp_path, release, started = routes
    run_id = _start(client, tmp_path)
    assert started.wait(2)

    assert client.delete("/api/scraper/runs/999999").status_code == 404
    assert client.delete(f"/api/scraper/runs/{run_id}").status_code == 204
    release.set()

    from avior_dedup.server import history

    assert _wait_finished(history, run_id) == "cancelled"
    assert client.delete(f"/api/scraper/runs/{run_id}").status_code == 409


def test_source_directories(routes):
    client, tmp_path, _release, _started = routes
    path = str(tmp_path / "films")

    first = client.post("/api/scraper/source-dirs", json={"path": path})
    assert first.status_code == 201
    dir_id = first.json()["dir"]["id"]

    assert client.post("/api/scraper/source-dirs", json={"path": path}).status_code == 409
    assert client.get("/api/scraper/source-dirs").json()["dirs"] == [
        {"id": dir_id, "path": path}
    ]
    assert client.delete(f"/api/scraper/source-dirs/{dir_id}").status_code == 204
    assert client.delete(f"/api/scraper/source-dirs/{dir_id}").status_code == 404


def test_genres_roundtrip(routes):
    client, tmp_path, _release, _started = routes

    from movie_metadata.metadata import DEFAULT_MOVIE_GENRES

    defaults = client.get("/api/scraper/genres")
    assert defaults.status_code == 200
    assert defaults.json()["genres"] == list(DEFAULT_MOVIE_GENRES)

    assert client.put("/api/scraper/genres", json={"genres": []}).status_code == 400

    saved = ["drama", "komödie"]
    assert client.put("/api/scraper/genres", json={"genres": saved}).status_code == 204
    genres_file = tmp_path / "scraper" / "movie_genres.yaml"
    assert genres_file.read_text(encoding="utf-8") == (
        "movie_genres:\n  - drama\n  - komödie\n"
    )
    assert client.get("/api/scraper/genres").json()["genres"] == saved


def test_ignored_dirs_roundtrip(routes):
    client, tmp_path, _release, _started = routes
    dedup_file = tmp_path / "dedup" / "ignored_dirs.yaml"
    dedup_file.write_text("keep: me\n", encoding="utf-8")

    assert client.get("/api/scraper/ignored-dirs").json()["dirs"] == []
    assert client.put(
        "/api/scraper/ignored-dirs", json={"dirs": ["@eaDir", "Sample"]}
    ).status_code == 204

    scraper_file = tmp_path / "scraper" / "scraper_ignored_dirs.yaml"
    text = scraper_file.read_text(encoding="utf-8")
    assert text.startswith("# Vom Scraper ignorierte Verzeichnisse")
    assert client.get("/api/scraper/ignored-dirs").json()["dirs"] == ["@eaDir", "Sample"]
    assert dedup_file.read_text(encoding="utf-8") == "keep: me\n"


def test_rerun_reuses_output_name(routes):
    client, tmp_path, release, started = routes
    run_id = _start(client, tmp_path)
    assert started.wait(2)
    release.set()

    from avior_dedup.server import history

    assert _wait_finished(history, run_id) == "completed"

    (tmp_path / "scraper_output.txt").write_text("old run", encoding="utf-8")

    import avior_dedup.server.server as server_module

    rerun_app = FastAPI()
    rerun_app.post("/api/history/{run_id}/rerun", status_code=201)(
        server_module.rerun_from_history
    )
    rerun_client = TestClient(rerun_app)

    response = rerun_client.post(f"/api/history/{run_id}/rerun", json={})
    assert response.status_code == 201

    assert response.json()["run_id"] == response.json()["job_id"]
    new_run = history.get_run(int(response.json()["job_id"]))
    assert new_run["module"] == "scraper"
    assert new_run["params"]["output_file"].endswith("scraper_output.txt")


@pytest.mark.parametrize(
    ("url", "file"),
    [
        ("/api/scraper/genres", "movie_genres.yaml"),
        ("/api/scraper/ignored-dirs", "scraper_ignored_dirs.yaml"),
    ],
)
def test_unreadable_list_is_an_error_not_a_default(routes, url, file):
    client, tmp_path, _release, _started = routes
    from avior_dedup.server import scraper_routes

    path = (
        scraper_routes._genres_file() if "genres" in url else scraper_routes._ignored_dirs_file()
    )
    assert path.endswith(file)
    with open(path, "wb") as handle:
        handle.write(b"- \xff\xfe\n")

    response = client.get(url)
    assert response.status_code == 500
    assert file in response.json()["detail"]


def test_missing_lists_fall_back(routes):
    client, *_ = routes
    assert client.get("/api/scraper/genres").json()["genres"]
    assert client.get("/api/scraper/ignored-dirs").json() == {"dirs": []}


def test_genres_are_read_like_the_cli_reads_them(routes):
    client, *_ = routes
    from avior_dedup.server import scraper_routes

    path = scraper_routes._genres_file()
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("movie_genres: [Drama, Western]\n")
    assert client.get("/api/scraper/genres").json()["genres"] == ["Drama", "Western"]

    with open(path, "w", encoding="utf-8") as handle:
        handle.write("movie_genres: [Drama\n")
    assert client.get("/api/scraper/genres").status_code == 500

    # an entry with YAML syntax in it survives saving
    entries = ["krimi: nordisch", "#doku", "1984"]
    assert client.put("/api/scraper/genres", json={"genres": entries}).status_code == 204
    assert client.get("/api/scraper/genres").json()["genres"] == entries
