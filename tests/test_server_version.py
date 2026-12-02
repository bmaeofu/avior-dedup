"""Tests for the /api/version endpoint."""

from __future__ import annotations

from fastapi.testclient import TestClient


def test_version_reports_pinned_library_ref(monkeypatch):
    monkeypatch.setenv("MOVIE_NFO_LIB_REF", "v9.9.9")

    from avior_dedup.server.server import app

    data = TestClient(app).get("/api/version").json()

    assert data["movie_nfo_lib"] == "v9.9.9"
    assert isinstance(data["git_hash"], str)


def test_version_falls_back_to_installed_library(monkeypatch):
    monkeypatch.delenv("MOVIE_NFO_LIB_REF", raising=False)

    from avior_dedup.server.server import app

    data = TestClient(app).get("/api/version").json()

    assert isinstance(data["movie_nfo_lib"], str) and data["movie_nfo_lib"]
