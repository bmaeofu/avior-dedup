"""The header names the models a run tries, in the order of the library."""

from __future__ import annotations

import os
import json
import subprocess
import sys

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from avior_dedup.server.llm_info import llm_models

URL = "https://generativelanguage.googleapis.com/v1beta"
DECISION = {
    "LLM_DECISION_API": "decisions",
    "LLM_DECISION_BASE_URL": URL,
    "LLM_DECISION_MODEL": "gemini-decision-2",
    "LLM_DECISION_API_KEY": "secret",
}
DECISION_FALLBACK = {
    "LLM_DECISION_FALLBACK_API": "decisions",
    "LLM_DECISION_FALLBACK_BASE_URL": URL,
    "LLM_DECISION_FALLBACK_MODEL": "gemini-decision-1",
    "LLM_DECISION_FALLBACK_API_KEY": "another-secret",
}
SECOND_KEYS = {
    "LLM_DECISION_API_KEY_1": "second-primary-secret",
    "LLM_DECISION_FALLBACK_API_KEY_1": "second-fallback-secret",
}
OLLAMA = {"OLLAMA_BASE_URL": "http://127.0.0.1:1/v1", "OLLAMA_MODEL": "llama3"}
OLLAMA_FALLBACK = {"OLLAMA_BASE_URL_FALLBACK": "http://127.0.0.1:2/v1", "OLLAMA_MODEL_FALLBACK": "gemma4"}

D2 = {"name": "gemini-decision-2", "ollama": False}
D1 = {"name": "gemini-decision-1", "ollama": False}
LLAMA = {"name": "llama3", "ollama": True}
GEMMA = {"name": "gemma4", "ollama": True}

CASES = [
    ({}, []),
    # a model without a server cannot be used
    ({"OLLAMA_MODEL": "llama3"}, []),
    (OLLAMA, [LLAMA]),
    (OLLAMA | OLLAMA_FALLBACK, [LLAMA, GEMMA]),
    # a second server without a model of its own uses the first model
    (OLLAMA | {"OLLAMA_BASE_URL_FALLBACK": "http://127.0.0.1:2/v1"}, [LLAMA, LLAMA]),
    (DECISION, [D2]),
    (DECISION | DECISION_FALLBACK, [D2, D1]),
    (DECISION | OLLAMA, [D2, LLAMA]),
    (DECISION | DECISION_FALLBACK | OLLAMA, [D2, D1, LLAMA]),
    (DECISION | DECISION_FALLBACK | OLLAMA | OLLAMA_FALLBACK, [D2, D1, LLAMA, GEMMA]),
]


@pytest.mark.parametrize(("env", "models"), CASES)
def test_names_the_models_in_order(env, models):
    assert llm_models(env) == {"models": models, "error": None}


def test_order_is_the_one_of_the_library():
    env = {k: v for k, v in os.environ.items() if not k.startswith(("LLM_", "OLLAMA_"))}
    env |= DECISION | DECISION_FALLBACK | OLLAMA | OLLAMA_FALLBACK
    code = (
        "import json; from movie_metadata import llm; "
        "print(json.dumps([llm.CLIENTS[k]['model'] for k in llm._candidate_client_keys()]))"
    )
    result = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, check=True)
    names = [model["name"] for model in llm_models(env)["models"]]
    assert json.loads(result.stdout.splitlines()[-1]) == names


def test_openai_compatible_and_ollama_decision_endpoints():
    env = DECISION | {"LLM_DECISION_API": "ollama", "LLM_DECISION_BASE_URL": "http://127.0.0.1:1", "LLM_DECISION_MODEL": "llama3"}
    assert llm_models(env)["models"] == [LLAMA]


@pytest.mark.parametrize("invalid,expected", [
    ({"LLM_DECISION_FALLBACK_API": "broken"}, D2),
    ({"LLM_DECISION_API": "broken"}, D1),
])
def test_valid_model_stays_visible_when_other_endpoint_is_invalid(invalid, expected):
    info = llm_models(DECISION | DECISION_FALLBACK | OLLAMA | invalid)
    assert info["models"] == [expected, LLAMA]
    assert next(iter(invalid)) in info["error"]
    assert "secret" not in info["error"]

def test_partial_decision_configuration_is_reported_not_raised():
    info = llm_models({"LLM_DECISION_MODEL": "gemini-decision-2"})
    assert info["models"] == []
    assert info["error"]


SYSTEMONE_MODEL = "nvidia/nemotron-3.5-decision-8b"
SYSTEMONE_URL = "https://integrate.api.nvidia.com/v1/systemone"
SYSTEMONE = {"name": SYSTEMONE_MODEL, "ollama": False}


@pytest.mark.parametrize(("overrides", "models"), [
    ({}, [D2, D1]),
    ({
        "LLM_DECISION_FALLBACK_API": "systemone",
        "LLM_DECISION_FALLBACK_BASE_URL": SYSTEMONE_URL,
        "LLM_DECISION_FALLBACK_MODEL": SYSTEMONE_MODEL,
    }, [D2, SYSTEMONE]),
    ({
        "LLM_DECISION_API": "systemone",
        "LLM_DECISION_BASE_URL": SYSTEMONE_URL,
        "LLM_DECISION_MODEL": SYSTEMONE_MODEL,
    }, [SYSTEMONE, D1]),
], ids=["decisions", "systemone-fallback", "systemone-primary"])
@pytest.mark.parametrize("extra_keys", [{}, SECOND_KEYS], ids=["single-key", "two-keys"])
def test_both_modules_report_the_models(monkeypatch, extra_keys, overrides, models):
    for key in list(os.environ):
        if key.startswith(("LLM_", "OLLAMA_")):
            monkeypatch.delenv(key, raising=False)
    env = DECISION | DECISION_FALLBACK | OLLAMA | extra_keys | overrides
    for key, value in env.items():
        monkeypatch.setenv(key, value)

    from avior_dedup.server import addrating_routes, scraper_routes

    app = FastAPI()
    app.include_router(addrating_routes.router)
    app.include_router(scraper_routes.router)
    client = TestClient(app)
    for module in ("addrating", "scraper"):
        response = client.get(f"/api/{module}/info")
        assert response.json()["llm"] == {"models": [*models, LLAMA], "error": None}
        for key, value in env.items():
            if "API_KEY" in key:
                assert value not in response.text


@pytest.mark.parametrize("module", ["addrating", "scraper"])
def test_service_header_only_exposes_remote_models(monkeypatch, module):
    from movie_metadata import llm_client
    from avior_dedup.server.server import app

    monkeypatch.setenv("LLM_SERVICE_URL", "http://service.invalid")
    for key, value in OLLAMA.items():
        monkeypatch.setenv(key, value)

    def request(operation):
        assert operation == "models"
        return {"models": [D2 | {"api_key": "secret"}], "error": None, "url": URL}

    monkeypatch.setattr(llm_client, "request", request)
    response = TestClient(app).get(f"/api/{module}/info")
    assert response.status_code == 200
    assert response.json() == {
        "movie_nfo_lib": os.getenv("MOVIE_NFO_LIB_REF"),
        "llm": {"models": [D2], "error": None},
    }
