"""History runs are linked to the in-memory jobs of dedup and Search & Move."""

from __future__ import annotations

import importlib

import pytest
from fastapi.testclient import TestClient


class IdleExecutor:
    """Accepts jobs without ever running them."""

    def submit(self, fn, *args, **kwargs):
        from concurrent.futures import Future

        return Future()


@pytest.fixture()
def server(tmp_path, monkeypatch):
    monkeypatch.setenv("AVIOR_DEDUP_CONFIG_DIR", str(tmp_path / "cfg"))
    from avior_dedup import config
    config.reload()
    config._CONFIG_DIR = None
    from avior_dedup.server import history, searchmove_routes
    importlib.reload(history)
    from avior_dedup.server import server as server_module
    importlib.reload(server_module)
    history.init_db()
    monkeypatch.setattr(server_module, "_executor", IdleExecutor())
    monkeypatch.setattr(searchmove_routes, "_executor", IdleExecutor())
    monkeypatch.setattr(searchmove_routes, "history", server_module.history)
    monkeypatch.setattr(searchmove_routes, "_jobs", {})
    yield server_module
    config.reload()
    config._CONFIG_DIR = None


@pytest.fixture()
def client(server):
    # one event loop for the whole test: progress reporters keep a reference to it
    with TestClient(server.app) as test_client:
        yield test_client


DEDUP = {"mode": "f", "source": "/s", "target": "/t"}
SEARCHMOVE = {"mode": "test", "source": "/s", "dest": "/d", "search_expressions": ["a:exists"]}


@pytest.mark.parametrize(
    ("url", "body", "module"),
    [("/api/jobs", DEDUP, "dedup"), ("/api/searchmove/jobs", SEARCHMOVE, "searchmove")],
)
def test_start_returns_run_id_and_history_links_the_job(client, url, body, module):
    started = client.post(url, json=body).json()
    linked = client.get(f"/api/history/{started['run_id']}").json()

    assert linked["job_id"] == started["job_id"]
    assert linked["run"]["module"] == module
    assert linked["run"]["status"] == "running"


@pytest.mark.parametrize(
    ("url", "body"), [("/api/jobs", DEDUP), ("/api/searchmove/jobs", SEARCHMOVE)],
)
def test_rerun_returns_the_new_run(client, url, body):
    first = client.post(url, json=body).json()
    second = client.post(f"/api/history/{first['run_id']}/rerun", json={}).json()

    assert second["run_id"] != first["run_id"]
    linked = client.get(f"/api/history/{second['run_id']}").json()
    assert linked["job_id"] == second["job_id"]


def test_unknown_run_is_404(client):
    assert client.get("/api/history/999").status_code == 404


def test_run_without_a_job_in_memory_has_no_job_id(server, client):
    run_id = server.history.record_run("dedup", "f", {})
    linked = client.get(f"/api/history/{run_id}").json()

    assert linked["job_id"] is None
    assert linked["run"]["id"] == run_id


def test_dedup_summary_keeps_action_sizes(server, client, tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    req = server.JobRequest(mode="f", source=str(source), target=str(tmp_path / "target"))
    started = client.post("/api/jobs", json=req.model_dump(mode="json")).json()
    server._run_job(started["job_id"], req, server._jobs[started["job_id"]].reporter)

    run = client.get(f"/api/history/{started['run_id']}").json()["run"]
    assert run["status"] == "completed", run["summary"]
    assert run["summary"]["action_sizes"] == {}
