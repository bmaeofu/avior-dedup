"""Language models of Add Rating and Scraper for the page header."""

from __future__ import annotations

import os
from collections.abc import Mapping
from typing import Any


def llm_models(env: Mapping[str, str] | None = None) -> dict[str, Any]:
    """Return the configured models in the order in which a run tries them.

    Reuses the library's endpoint loader so explicit ``LLM_DECISION_*``
    configuration is detected and validated exactly as at run time. The order is
    that of the library: both decision endpoints precede local Ollama and its
    fallback. An invalid decision configuration is reported in
    ``error`` instead of breaking the server.
    """
    values = os.environ if env is None else env
    from movie_metadata.llm_provider import load_configured_endpoints

    errors: list[str] = []
    endpoints = load_configured_endpoints(values, on_error=lambda role, reason: errors.append(reason)) or []

    def value(key: str) -> str:
        return (values.get(key) or "").strip()

    decision = [{"name": e.model, "ollama": e.api == "ollama"} for e in endpoints]
    model = value("OLLAMA_MODEL")
    fallback_model = value("OLLAMA_MODEL_FALLBACK") or model
    local = []
    if value("OLLAMA_BASE_URL") and model:
        local.append({"name": model, "ollama": True})
    if value("OLLAMA_BASE_URL_FALLBACK") and fallback_model:
        local.append({"name": fallback_model, "ollama": True})
    return {"models": decision + local, "error": "; ".join(errors) or None}
