"""Effective plot-comparison models for the module header cards."""

from __future__ import annotations

import os
from collections.abc import Mapping


def llm_models_label(env: Mapping[str, str] | None = None) -> str:
    """Return the endpoint -> model label the shared library uses for a run.

    Reuses the library's endpoint loader so explicit ``LLM_DECISION_*``
    configuration is detected and validated exactly as at run time; otherwise
    the legacy ``OLLAMA_*`` names apply. A partial/invalid decision
    configuration is reported in the label instead of breaking the server.
    """
    values = os.environ if env is None else env
    try:
        from movie_metadata.llm_provider import load_configured_endpoints

        endpoints = load_configured_endpoints(values)
    except Exception as exc:
        return f"LLM configuration error: {exc}"

    if endpoints is not None:
        primary = endpoints[0]
        # Without an explicit fallback the library's model_for_client() reports
        # the requested (primary) model for the disabled fallback key.
        fallback = endpoints[1] if len(endpoints) > 1 else primary
        return (
            f"ollama_instance={primary.model}, "
            f"fallback_ollama_instance={fallback.model}"
        )

    primary_model = (values.get("OLLAMA_MODEL") or "").strip() or None
    fallback_model = (values.get("OLLAMA_MODEL_FALLBACK") or "").strip() or primary_model
    return (
        f"ollama_instance={primary_model or '-'}, "
        f"fallback_ollama_instance={fallback_model or '-'}"
    )
