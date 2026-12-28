"""Language models of Add Rating and Scraper for the page header."""

from __future__ import annotations

import os
from collections.abc import Mapping
from typing import Any


def llm_models(env: Mapping[str, str] | None = None) -> dict[str, Any]:
    """Return the configured models in the order in which a run tries them.

    Reuses the library's endpoint loader so explicit ``LLM_DECISION_*``
    configuration is detected and validated exactly as at run time. The order is
    that of the library: decision endpoint, local Ollama and its fallback, then
    the decision fallback. An invalid decision configuration is reported in
    ``error`` instead of breaking the server.
    """
    values = os.environ if env is None else env
    try:
        from movie_metadata.llm_provider import load_configured_endpoints

        endpoints = load_configured_endpoints(values) or []
    except Exception as exc:
        return {"models": [], "error": str(exc)}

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
    return {"models": [*decision[:1], *local, *decision[1:]], "error": None}
