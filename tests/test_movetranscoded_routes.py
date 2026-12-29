"""Deterministic tests for the move_transcoded API and its CLI pipeline.

The runner is replaced by a blocking stub for the router tests; one test runs
the real CLI subprocess end-to-end (scan only, no network, temp media tree).
"""

from __future__ import annotations

import importlib
import json
import os
import threading
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

VALID_CONFIG = """
media_root: "{root}/media"
log_file: "{root}/transfer.log"
plan_file: "{root}/moveplan.txt"
undo_file: "{root}/undo.txt"
source_dirs:
  hd720: "transcoded/HD720"
active_sources: ["hd720"]
"""

INVALID_CONFIG = """media_root: "{root}/media"
totally_unknown_key: 1
"""


def _write_config(path, root, template=VALID_CONFIG):
    path.write_text(template.format(root=str(root).replace("\\", "/")), encoding="utf-8")
    return str(path)


def _build_client(monkeypatch, tmp_path, *, stub: bool):
    """Router on a temp config dir; ``stub`` replaces the CLI worker."""
    config_file = _write_config(tmp_path / "config.yaml", tmp_path)
    monkeypatch.setenv("AVIOR_DEDUP_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("AVIOR_DEDUP_MOVE_TRANSCODED_CONFIG", config_file)

    from avior_dedup import config

    config.reload()
    config._CONFIG_DIR = None

    from avior_dedup.server import history as history_module

    importlib.reload(history_module)
    history_module.init_db()

    from avior_dedup.server import movetranscoded_routes as routes

    release = threading.Event()
    started = threading.Event()

    if stub:
        manager = routes._manager

        def fake_execute(run_id, argv, env=None, cwd=None, summary=None):
            started.set()
            release.wait(5)
            entry = manager.runs.get(run_id)
            state = "cancelled" if entry is not None and entry.cancelled else "completed"
            history_module.append_run_log(run_id, "NEUER VORGANG: scan")
            history_module.finish_run(run_id, state, dict(summary or {}))
            if entry is not None:
                entry.state = state
            with manager.start_lock:
                manager.active_run_id = None

        monkeypatch.setattr(manager, "execute", fake_execute)

    app = FastAPI()
    app.include_router(routes.router)
    return TestClient(app), routes, history_module, release, started, config_file


def _teardown(routes, release, config):
    release.set()
    manager = routes._manager
    deadline = time.time() + 5
    while manager.active_run_id is not None and time.time() < deadline:
        time.sleep(0.01)
    manager.runs.clear()
    with manager.start_lock:
        manager.active_run_id = None
    config.reload()
    config._CONFIG_DIR = None


@pytest.fixture()
def routes_env(tmp_path, monkeypatch):
    client, routes, history_module, release, started, config_file = _build_client(
        monkeypatch, tmp_path, stub=True
    )
    from avior_dedup import config

    try:
        yield client, tmp_path, release, started, history_module, config_file
    finally:
        _teardown(routes, release, config)


def _wait_finished(history_module, run_id: int) -> str:
    deadline = time.time() + 5
    while time.time() < deadline:
        row = history_module.get_run(run_id)
        if row is not None and row["status"] != "running":
            return row["status"]
        time.sleep(0.01)
    raise AssertionError("run did not finish")


def _start(client: TestClient, **payload) -> int:
    response = client.post("/api/movetranscoded/jobs", json={"kind": "scan", **payload})
    assert response.status_code == 201, response.text
    return int(response.json()["job_id"])


def test_one_job_at_a_time_and_unknown_kind(routes_env):
    client, _tmp, _release, started, _history, _cfg = routes_env
    first = _start(client)
    assert started.wait(2)

    second = client.post("/api/movetranscoded/jobs", json={"kind": "scan"})
    assert second.status_code == 409
    assert "already running" in second.json()["detail"]

    unknown = client.post("/api/movetranscoded/jobs", json={"kind": "frobnicate"})
    assert unknown.status_code == 400

    detail = client.get(f"/api/movetranscoded/runs/{first}")
    assert detail.status_code == 200
    body = detail.json()
    assert body["lines"] == []
    assert body["run"]["module"] == "move_transcoded"
    assert body["run"]["mode"] == "scan"


def test_invalid_configuration_is_rejected_at_job_start(routes_env, tmp_path):
    client, _tmp, _release, _started, _history, config_file = routes_env

    broken = tmp_path / "broken.yaml"
    broken.write_text(INVALID_CONFIG.format(root=str(tmp_path).replace("\\", "/")), encoding="utf-8")
    os.environ["AVIOR_DEDUP_MOVE_TRANSCODED_CONFIG"] = str(broken)
    try:
        response = client.post("/api/movetranscoded/jobs", json={"kind": "scan"})
    finally:
        os.environ["AVIOR_DEDUP_MOVE_TRANSCODED_CONFIG"] = config_file

    assert response.status_code == 400
    assert "Configuration invalid" in response.json()["detail"]


def test_unknown_and_foreign_runs_return_404(routes_env):
    client, _tmp, _release, _started, history_module, _cfg = routes_env

    assert client.get("/api/movetranscoded/runs/99999").status_code == 404

    dedup_id = history_module.record_run("dedup", "m", {})
    assert client.get(f"/api/movetranscoded/runs/{dedup_id}").status_code == 404


def test_cancel_marks_run_cancelled(routes_env):
    client, _tmp, release, started, history_module, _cfg = routes_env
    run_id = _start(client)
    assert started.wait(2)

    assert client.delete("/api/movetranscoded/runs/999999").status_code == 404
    assert client.delete(f"/api/movetranscoded/runs/{run_id}").status_code == 204
    release.set()

    assert _wait_finished(history_module, run_id) == "cancelled"
    assert client.delete(f"/api/movetranscoded/runs/{run_id}").status_code == 409


def test_status_reports_module_and_config_path(routes_env):
    client, _tmp, _release, _started, _history, config_file = routes_env

    response = client.get("/api/movetranscoded/status")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["application"] == "move_transcoded"
    assert body["config_path"] == config_file
    assert body["last_job"] is None


def test_plan_counts_are_zero_without_plan_file(routes_env):
    client, _tmp, _release, _started, _history, _cfg = routes_env

    response = client.get("/api/movetranscoded/plan")
    assert response.status_code == 200
    assert response.json() == {"entries": [], "transfer": 0, "organize": 0}


def test_plan_file_roundtrip(routes_env):
    client, _tmp, _release, _started, _history, _cfg = routes_env

    read = client.get("/api/movetranscoded/plan-files/to_be_moved")
    assert read.status_code == 200
    assert read.json() == {"name": "to_be_moved", "content": ""}

    saved = client.put(
        "/api/movetranscoded/plan-files/to_be_moved",
        json={"content": "/a b.mkv|/media/tv/SerienHD/Serie/x.mkv\n"},
    )
    assert saved.status_code == 200
    assert saved.json()["lines"] == 1

    read = client.get("/api/movetranscoded/plan-files/to_be_moved")
    assert read.json()["content"].endswith("x.mkv\n")

    assert client.get("/api/movetranscoded/plan-files/nope").status_code == 404
    assert (
        client.put("/api/movetranscoded/plan-files/moveplan", json={"content": 5}).status_code
        == 422
    )


def test_patch_plan_rejects_unknown_ids(routes_env):
    client, tmp_path, _release, _started, _history, _cfg = routes_env

    (tmp_path / "moveplan.txt").write_text(
        "/src/film.mkv|/media/tv/FilmeHD/film.mkv\n", encoding="utf-8"
    )

    response = client.patch("/api/movetranscoded/plan", json={"deadbeef": False})
    assert response.status_code == 409
    assert "plan changed" in response.json()["detail"]


def test_config_endpoints(routes_env):
    client, _tmp, _release, _started, _history, _cfg = routes_env

    document = client.get("/api/movetranscoded/config")
    assert document.status_code == 200
    assert document.json()["data"]["media_root"]
    assert "media_root" in document.json()["yaml"]

    assert (
        client.post("/api/movetranscoded/config/validate", json={"yaml": "not a mapping"}).status_code
        == 422
    )

    new_yaml = 'media_root: "/media2"\n'
    saved = client.put("/api/movetranscoded/config", json={"yaml": new_yaml})
    assert saved.status_code == 200
    assert saved.json() == {"status": "saved", "media_root": "/media2"}
    assert client.get("/api/movetranscoded/config").json()["data"]["media_root"] == "/media2"


def test_undo_history_and_reports_are_empty_without_files(routes_env):
    client, _tmp, _release, _started, _history, _cfg = routes_env

    undo = client.get("/api/movetranscoded/undo-history")
    assert undo.status_code == 200
    assert undo.json() == {"files": []}

    for endpoint in ("merge-report", "collapse-report"):
        response = client.get(f"/api/movetranscoded/{endpoint}")
        assert response.status_code == 200
        body = response.json()
        assert set(body) == {"report_path", "summary_path", "report", "summary"}
        assert body["report"] == ""
        assert body["summary"] == ""
        assert body["report_path"]


def test_single_movie_dirs_preview_and_job_kinds(routes_env, tmp_path):
    client, _tmp, _release, _started, _history, _cfg = routes_env
    root = tmp_path / "media" / "tv" / "SerienHD"
    for name in (
        "Darauf baut die Welt - Keramik",
        "Darauf baut die Welt - Metall",
    ):
        folder = root / name
        folder.mkdir(parents=True)
        (folder / "film.mkv").write_bytes(b"x")
        (folder / "film.txt").write_text("Title=Darauf baut die Welt\n", encoding="utf-8")

    response = client.get("/api/movetranscoded/single-movie-dirs")
    assert response.status_code == 200, response.text
    groups = response.json()["groups"]
    assert len(groups) == 1
    group = groups[0]
    assert group["proposed_target"] == "Darauf baut die Welt"
    assert [item["name"] for item in group["directories"]] == [
        "Darauf baut die Welt - Keramik",
        "Darauf baut die Welt - Metall",
    ]

    from avior_dedup.server import movetranscoded_routes as routes
    assert routes._job_flags("single_movie_check", None, None) == ["--single-movie-dirs"]
    assert routes._job_flags("single_movie_apply", None, None) == [
        "--single-movie-dirs", "--apply"
    ]
    run_id = _start(
        client, kind="single_movie_apply",
        targets={group["id"]: "Darauf baut die Welt"},
    )
    _release.set()
    assert _wait_finished(_history, run_id) == "completed"


def test_clear_audit_cache_preserves_transfer_and_audit_state(routes_env):
    client, tmp_path, *_ = routes_env
    folder = tmp_path / "move_transcoded"
    folder.mkdir(exist_ok=True)
    audit = [folder / f"llm_genre_audit_cache{suffix}.json" for suffix in ("", "_paid")]
    keep = [folder / "llm_genre_cache.json", folder / "llm_genre_cache_paid.json",
            tmp_path / "reclassify_report.json", tmp_path / "reclassify_approved.json",
            tmp_path / "reclassify_undo.txt"]
    for path in audit + keep:
        path.write_bytes(b"original")
    url = "/api/movetranscoded/reclassify-cache"
    assert client.delete(url).json() == {"deleted": 2}
    assert not any(path.exists() for path in audit)
    assert client.delete(url).json() == {"deleted": 0}
    audit[1].touch()
    assert client.delete(url).json() == {"deleted": 1}
    assert not audit[1].exists()
    assert all(path.read_bytes() == b"original" for path in keep)


def test_clear_audit_cache_refuses_active_run(routes_env):
    client, tmp_path, _, started, *_ = routes_env
    folder = tmp_path / "move_transcoded"
    folder.mkdir(exist_ok=True)
    cache = folder / "llm_genre_audit_cache.json"
    cache.write_bytes(b"original")
    _start(client, kind="reclassify_audit")
    assert started.wait(2)
    assert client.delete("/api/movetranscoded/reclassify-cache").status_code == 409
    assert cache.read_bytes() == b"original"


def test_clear_audit_cache_reports_io_failure(routes_env):
    client, tmp_path, *_ = routes_env
    (tmp_path / "move_transcoded" / "llm_genre_audit_cache.json").mkdir(parents=True)
    assert client.delete("/api/movetranscoded/reclassify-cache").status_code == 500

def test_reclassify_report_and_approval_endpoints(routes_env):
    client, tmp_path, _release, _started, _history, _config = routes_env
    assert client.get('/api/movetranscoded/reclassify-report').status_code == 404
    row = {
        'id': 'row-1', 'directory': 'KrimiHD/Foo', 'current_root': 'KrimiHD',
        'proposed_target': 'SerienHD', 'llm_genre': 'serien', 'reason': 'EPG',
        'evidence': 'Info=Krimiserie', 'category': 'correction',
        'scope': 'directory', 'source_path': str(tmp_path / 'KrimiHD' / 'Foo'),
    }
    report = {
        'generated': '2026-12-19T12:00:00', 'roots': ['KrimiHD'],
        'model': 'test', 'counts': {'corrections': 1}, 'rows': [row],
    }
    (tmp_path / 'reclassify_report.json').write_text(json.dumps(report), encoding='utf-8')
    response = client.get('/api/movetranscoded/reclassify-report')
    assert response.status_code == 200
    assert response.json()['report']['rows'][0]['id'] == 'row-1'
    assert response.json()['stale'] is False

    saved = client.put('/api/movetranscoded/reclassify-approval',
                       json={'rows': [{'id': 'row-1'}]})
    assert saved.status_code == 200
    assert saved.json()['rows'] == 1
    approval = client.get('/api/movetranscoded/reclassify-report').json()
    assert approval['approval']['rows'][0]['genre'] == 'serien'

    rejected = client.put('/api/movetranscoded/reclassify-approval',
                          json={'rows': [{'id': 'nope'}]})
    assert rejected.status_code == 422
    assert client.get('/api/movetranscoded/reclassify-undo').json()['files'] == []


def test_reclassify_job_kinds_are_accepted(routes_env):
    from avior_dedup.server import movetranscoded_routes as routes

    client, _tmp, release, started, history, _config = routes_env
    for kind, flags in (
        ('reclassify_audit', ['--reclassify-audit']),
        ('reclassify_apply', ['--reclassify-apply', '--apply']),
        ('reclassify_undo', ['--reclassify-undo']),
    ):
        response = client.post('/api/movetranscoded/jobs', json={'kind': kind})
        assert response.status_code == 201, response.text
        assert started.wait(5)
        started.clear()
        run_id = int(response.json()['job_id'])
        release.set()
        assert _wait_finished(history, run_id) == 'completed'
        release.clear()
        assert routes._job_flags(kind, None, None) == flags


def test_reclassify_error_log_endpoints_and_retry_job(routes_env):
    from avior_dedup.move_transcoded import reclassify
    from avior_dedup.server import movetranscoded_routes as routes

    client, tmp_path, release, started, history, _config = routes_env
    name = f"{reclassify.ERROR_LOG_PREFIX}77_20261219140000.log"
    (tmp_path / name).write_text(
        "# datetime=2026-12-19T14:00:00\n# run_id=77\n"
        "# retry=/media/tv/KrimiHD/Foo/Film.mkv|/media/tv/SerienHD\n",
        encoding="utf-8",
    )

    listed = client.get('/api/movetranscoded/reclassify-error-logs')
    assert listed.status_code == 200
    assert listed.json()['logs'][0]['run_id'] == '77'
    assert listed.json()['logs'][0]['retries'] == 1

    content = client.get('/api/movetranscoded/reclassify-error-log',
                         params={'name': name})
    assert content.status_code == 200
    assert 'retry=/media/tv' in content.json()['content']
    assert client.get('/api/movetranscoded/reclassify-error-log',
                      params={'name': '../secret.log'}).status_code == 400

    assert client.post('/api/movetranscoded/jobs',
                       json={'kind': 'reclassify_retry'}).status_code == 400
    assert client.post('/api/movetranscoded/jobs',
                       json={'kind': 'reclassify_retry',
                             'retry_run': '999'}).status_code == 404

    response = client.post('/api/movetranscoded/jobs',
                           json={'kind': 'reclassify_retry', 'retry_run': '77'})
    assert response.status_code == 201, response.text
    assert started.wait(5)
    run_id = int(response.json()['job_id'])
    release.set()
    assert _wait_finished(history, run_id) == 'completed'
    release.clear()
    assert routes._job_flags('reclassify_retry', None, None, '77') == [
        '--reclassify-retry', '77', '--apply']


def test_scan_runs_the_real_cli_end_to_end(tmp_path, monkeypatch):
    media = tmp_path / "media"
    (media / "transcoded" / "HD720").mkdir(parents=True)
    # The organize phase walks the configured genre roots; they must exist or
    # the run reports errors and exits 1 (organize_dirs default includes DokHD).
    for root in ("KrimiHD", "SerienHD", "DokHD"):
        (media / "tv" / root).mkdir(parents=True)

    # Real layout: /config holds config + history, /state holds plans/undo/log.
    # The state archiver moves every loose file in the state dir, so the
    # history DB must NOT live there.
    config_dir = tmp_path / "config"
    state_dir = tmp_path / "state"
    config_dir.mkdir()
    state_dir.mkdir()

    # _build_client writes its own config.yaml first - our config must be
    # written afterwards, otherwise the fixture's template wins.
    client, routes, history_module, release, _started, _cfg = _build_client(
        monkeypatch, config_dir, stub=False
    )
    config_file = config_dir / "config.yaml"
    config_file.write_text(
        "\n".join(
            [
                f'media_root: "{media.as_posix()}"',
                f'log_file: "{(state_dir / "transfer.log").as_posix()}"',
                f'plan_file: "{(state_dir / "moveplan.txt").as_posix()}"',
                f'undo_file: "{(state_dir / "undo.txt").as_posix()}"',
                'source_dirs: {hd720: "transcoded/HD720"}',
                'active_sources: ["hd720"]',
                "",
            ]
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("AVIOR_DEDUP_MOVE_TRANSCODED_CONFIG", str(config_file))
    from avior_dedup import config

    try:
        response = client.post("/api/movetranscoded/jobs", json={"kind": "scan"})
        assert response.status_code == 201, response.text
        run_id = int(response.json()["job_id"])

        assert _wait_finished(history_module, run_id) == "completed", \
            history_module.list_run_log(run_id)
        assert (state_dir / "moveplan.txt").exists()
        lines = history_module.list_run_log(run_id)
        assert any("NEUER VORGANG: scan" in line for line in lines)
        assert any("STATE ARCHIVE:" in line for line in lines)
    finally:
        _teardown(routes, release, config)
