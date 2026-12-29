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

# Every env name that movie_metadata.llm_provider reads for plot comparison
# (primary and fallback). DVBviewer-only names (NUM_CTX, THINK,
# REASONING_EFFORT, SLOW_TIMEOUT_SECONDS) are intentionally not forwarded.
_LLM_DECISION_VARS = (
    "LLM_DECISION_API",
    "LLM_DECISION_AUTH",
    "LLM_DECISION_BASE_URL",
    "LLM_DECISION_MODEL",
    "LLM_DECISION_API_KEY",
    "LLM_DECISION_API_KEY_1",
    "LLM_DECISION_TIMEOUT_SECONDS",
    "LLM_DECISION_RPM",
    "LLM_DECISION_TPM",
    "LLM_DECISION_RPD",
    "LLM_DECISION_FALLBACK_API",
    "LLM_DECISION_FALLBACK_AUTH",
    "LLM_DECISION_FALLBACK_BASE_URL",
    "LLM_DECISION_FALLBACK_MODEL",
    "LLM_DECISION_FALLBACK_API_KEY",
    "LLM_DECISION_FALLBACK_API_KEY_1",
    "LLM_DECISION_FALLBACK_TIMEOUT_SECONDS",
    "LLM_DECISION_FALLBACK_RPM",
    "LLM_DECISION_FALLBACK_TPM",
    "LLM_DECISION_FALLBACK_RPD",
)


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


def test_decision_endpoint_env_vars_are_forwarded_empty_by_default():
    environment = _environment()
    for name in _LLM_DECISION_VARS:
        assert environment.get(name) == f"${{{name}:-}}", (
            f"compose.yaml must forward {name} with an empty default"
        )


def test_every_compose_env_var_is_documented_in_the_readme():
    environment = _environment()
    readme = (_REPO / "README.md").read_text(encoding="utf-8")
    docker_section = readme.split("### Docker", 1)[1]
    for name in environment:
        assert f"`{name}`" in docker_section, (
            f"compose.yaml forwards {name} but the README Docker table does not document it"
        )
