"""Header model label follows the library's legacy or decision endpoints."""

from __future__ import annotations

import os

from fastapi import FastAPI
from fastapi.testclient import TestClient

from avior_dedup.server.llm_info import llm_models_label


def _decision_env(**extra: str) -> dict[str, str]:
    env = {
        "LLM_DECISION_API": "decisions",
        "LLM_DECISION_BASE_URL": "https://generativelanguage.googleapis.com/v1beta",
        "LLM_DECISION_MODEL": "gemini-decision-2",
        "LLM_DECISION_API_KEY": "secret",
    }
    env.update(extra)
    return env


def test_legacy_ollama_label_matches_previous_format():
    assert llm_models_label({}) == (
        "ollama_instance=-, fallback_ollama_instance=-"
    )
    assert llm_models_label({"OLLAMA_MODEL": "llama3"}) == (
        "ollama_instance=llama3, fallback_ollama_instance=llama3"
    )
    assert llm_models_label({
        "OLLAMA_MODEL": "llama3",
        "OLLAMA_MODEL_FALLBACK": "gemma4",
    }) == "ollama_instance=llama3, fallback_ollama_instance=gemma4"


def test_decision_endpoint_label_replaces_legacy_ollama():
    env = _decision_env(OLLAMA_MODEL="old-model")
    assert llm_models_label(env) == (
        "ollama_instance=gemini-decision-2, "
        "fallback_ollama_instance=gemini-decision-2"
    )

    with_fallback = _decision_env(
        LLM_DECISION_FALLBACK_API="decisions",
        LLM_DECISION_FALLBACK_BASE_URL="https://generativelanguage.googleapis.com/v1beta",
        LLM_DECISION_FALLBACK_MODEL="gemini-decision-1",
        LLM_DECISION_FALLBACK_API_KEY="another-secret",
    )
    assert llm_models_label(with_fallback) == (
        "ollama_instance=gemini-decision-2, "
        "fallback_ollama_instance=gemini-decision-1"
    )


def test_partial_decision_configuration_is_reported_not_raised():
    label = llm_models_label({"LLM_DECISION_MODEL": "gemini-decision-2"})
    assert label.startswith("LLM configuration error:")


def test_both_module_info_endpoints_use_the_decision_label(monkeypatch):
    for key in list(os.environ):
        if key.startswith(("LLM_DECISION_", "OLLAMA_")):
            monkeypatch.delenv(key, raising=False)
    for key, value in _decision_env().items():
        monkeypatch.setenv(key, value)

    from avior_dedup.server import addrating_routes, scraper_routes

    app = FastAPI()
    app.include_router(addrating_routes.router)
    app.include_router(scraper_routes.router)
    client = TestClient(app)

    expected = (
        "ollama_instance=gemini-decision-2, "
        "fallback_ollama_instance=gemini-decision-2"
    )
    assert client.get("/api/addrating/info").json()["llm_models"] == expected
    assert client.get("/api/scraper/info").json()["llm_models"] == expected
