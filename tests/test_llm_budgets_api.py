"""The UI may see LLM usage, but not provider or service credentials."""

import os

import pytest
from fastapi.testclient import TestClient

from avior_dedup.server.server import app


ROW = {
    "role": "primary", "api": "decisions", "model": "model-a", "key_index": 0,
    "cooldown_seconds": 1.5, "rpm": 10, "tpm": None, "rpd": 100,
    "requests_minute": 4, "tokens_minute": 512, "requests_day": 60,
}


def test_local_budget_uses_the_app_ledger(monkeypatch, tmp_path):
    from movie_metadata import llm_router
    from avior_dedup import config

    monkeypatch.delenv("LLM_SERVICE_URL", raising=False)
    monkeypatch.setattr(config, "config_dir", lambda: tmp_path)

    def status(env, path):
        assert env is os.environ
        assert path == tmp_path / "llm_budgets.sqlite"
        return {"budgets": [ROW], "errors": []}

    monkeypatch.setattr(llm_router, "budget_status", status)
    response = TestClient(app).get("/api/llm/budgets")
    assert response.status_code == 200
    assert response.json() == {"budgets": [ROW], "errors": []}


def test_service_budget_only_exposes_usage(monkeypatch):
    from movie_metadata import llm_client

    monkeypatch.setenv("LLM_SERVICE_URL", "http://service.invalid")

    def request(operation):
        assert operation == "budgets"
        row = ROW | {"api_key": "secret", "base_url": "https://provider.invalid"}
        return {"budgets": [row], "errors": [], "origin": "http://service.invalid"}

    monkeypatch.setattr(llm_client, "request", request)
    response = TestClient(app).get("/api/llm/budgets")
    assert response.status_code == 200
    assert response.json() == {"budgets": [ROW], "errors": []}


def test_budget_rejects_an_origin_instead_of_a_model_name(monkeypatch):
    from movie_metadata import llm_client

    monkeypatch.setenv("LLM_SERVICE_URL", "http://service.invalid")
    row = ROW | {"model": "https://provider.invalid"}
    monkeypatch.setattr(llm_client, "request", lambda op: {"budgets": [row], "errors": []})
    response = TestClient(app).get("/api/llm/budgets")
    assert response.status_code == 503
    assert "provider.invalid" not in response.text


@pytest.mark.parametrize("endpoint", ["llm/budgets", "addrating/info", "scraper/info"])
def test_service_outage_never_discloses_details_or_uses_local_config(monkeypatch, endpoint):
    from movie_metadata import llm_client

    monkeypatch.setenv("LLM_SERVICE_URL", "http://service.invalid")
    monkeypatch.setenv("OLLAMA_MODEL", "local-model")
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://local.invalid")

    def unavailable(operation):
        raise RuntimeError("http://service.invalid?key=secret")

    monkeypatch.setattr(llm_client, "request", unavailable)
    response = TestClient(app).get(f"/api/{endpoint}")
    assert response.status_code == 503
    assert "secret" not in response.text
    assert ".invalid" not in response.text
