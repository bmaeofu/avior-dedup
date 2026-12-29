"""Parity: compose.yaml must forward the documented app runtime env vars."""

from __future__ import annotations

from pathlib import Path

import yaml

_REPO = Path(__file__).resolve().parents[1]

_FORWARDED_VARS = {
    "AVIOR_DEDUP_CONFIG_DIR": "/config",
    "AVIOR_DEDUP_MOVE_TRANSCODED_CONFIG": "/config/move_transcoded/config.yaml",
    "AVIOR_DEDUP_PORT": "8642",
}


def _environment() -> dict[str, str]:
    compose = _REPO / "compose.yaml"
    stack = yaml.safe_load(compose.read_text(encoding="utf-8"))
    return stack["services"]["avior-dedup"]["environment"]


def test_documented_app_env_vars_are_forwarded_with_safe_defaults():
    environment = _environment()
    for name, default in _FORWARDED_VARS.items():
        assert name in environment, f"compose.yaml must forward {name}"
        entry = environment[name]
        assert entry == f"${{{name}:-{default}}}", (
            f"{name} must default to {default!r} inside the container"
        )


def test_llm_configuration_only_forwards_the_service_url():
    environment = _environment()
    assert {k: v for k, v in environment.items() if k.startswith(("LLM_", "OLLAMA"))} == {
        "LLM_SERVICE_URL": "${LLM_SERVICE_URL:-http://llm-service:8643}",
    }


def test_every_compose_env_var_is_documented_in_the_readme():
    environment = _environment()
    readme = (_REPO / "README.md").read_text(encoding="utf-8")
    docker_section = readme.split("### Docker", 1)[1]
    for name in environment:
        assert f"`{name}`" in docker_section, (
            f"compose.yaml forwards {name} but the README Docker table does not document it"
        )
