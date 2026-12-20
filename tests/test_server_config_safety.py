"""Atomic config writes and SPA fallback containment (server.py, atomic.py)."""

from __future__ import annotations

import asyncio
import importlib
import os

import pytest
import yaml
from fastapi import HTTPException
from fastapi.testclient import TestClient

from avior_dedup.server import atomic
from avior_dedup.server.atomic import atomic_write_text, atomic_write_yaml


# ---------------------------------------------------------------------------
# atomic write helper
# ---------------------------------------------------------------------------

def test_atomic_write_text_replaces_content_and_leaves_no_temp(tmp_path):
    target = tmp_path / "cfg.yaml"
    atomic_write_text(str(target), "old: 1\n")
    atomic_write_text(str(target), "new: 2\n")

    assert target.read_text(encoding="utf-8") == "new: 2\n"
    assert [n for n in os.listdir(tmp_path) if n.startswith(".tmp-")] == []


def test_atomic_write_failure_keeps_the_original_file(tmp_path, monkeypatch):
    target = tmp_path / "cfg.yaml"
    atomic_write_text(str(target), "old: 1\n")

    def failing_replace(src, dst):
        raise OSError("simulated replace failure")

    monkeypatch.setattr(atomic.os, "replace", failing_replace)
    with pytest.raises(OSError):
        atomic_write_text(str(target), "new: 2\n")

    assert target.read_text(encoding="utf-8") == "old: 1\n"
    assert [n for n in os.listdir(tmp_path) if n.startswith(".tmp-")] == []


def test_atomic_write_yaml_roundtrips_unicode(tmp_path):
    target = tmp_path / "cfg.yaml"
    atomic_write_yaml(str(target), {"a": [1, 2], "b": "ü"})

    assert yaml.safe_load(target.read_text(encoding="utf-8")) == {"a": [1, 2], "b": "ü"}


# ---------------------------------------------------------------------------
# server app: config endpoint + SPA fallback
# ---------------------------------------------------------------------------

@pytest.fixture()
def spa_server(tmp_path, monkeypatch):
    """Server module reloaded against a temporary dist and config dir."""
    cfg_dir = tmp_path / "cfg"
    cfg_dir.mkdir()
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "assets").mkdir()
    (dist / "index.html").write_text("<html>spa</html>", encoding="utf-8")
    (dist / "assets" / "app.js").write_text("js", encoding="utf-8")
    monkeypatch.setenv("AVIOR_DEDUP_CONFIG_DIR", str(cfg_dir))
    monkeypatch.setenv("AVIOR_DEDUP_FRONTEND_DIST", str(dist))

    from avior_dedup import config
    config.reload()
    from avior_dedup.server import server as server_module
    importlib.reload(server_module)
    yield server_module
    config.reload()


def test_spa_fallback_serves_index_for_history_routes(spa_server):
    client = TestClient(spa_server.app)
    response = client.get("/movetranscoded/plan")
    assert response.status_code == 200
    assert "spa" in response.text


def test_spa_fallback_serves_real_static_assets(spa_server):
    client = TestClient(spa_server.app)
    response = client.get("/assets/app.js")
    assert response.status_code == 200
    assert response.text == "js"


def test_unmatched_api_paths_return_real_404(spa_server):
    client = TestClient(spa_server.app)
    assert client.get("/api/does-not-exist").status_code == 404


def test_spa_fallback_rejects_path_traversal(spa_server):
    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(spa_server.spa_fallback("../../secret.txt"))
    assert exc_info.value.status_code == 404


def test_put_config_rejects_non_mapping_content(spa_server):
    client = TestClient(spa_server.app)
    name = next(iter(spa_server._VALID_CONFIG_NAMES))
    response = client.put(f"/api/config/{name}", json={"content": "just a string"})
    assert response.status_code == 422


def test_put_config_writes_atomically_and_serves_new_content(spa_server):
    client = TestClient(spa_server.app)
    response = client.put("/api/config/ignored_dirs",
                           json={"content": {"dirs": ["/media/x"]}})
    assert response.status_code == 204

    from avior_dedup import config
    text = config.config_path("ignored_dirs").read_text(encoding="utf-8")
    assert yaml.safe_load(text) == {"dirs": ["/media/x"]}
    assert client.get("/api/config/ignored_dirs").json() == {"dirs": ["/media/x"]}
