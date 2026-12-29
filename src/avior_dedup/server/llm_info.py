"""Public LLM metadata shared by the job headers and budget view."""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Mapping
from typing import Annotated, Any, Literal

from fastapi import HTTPException
from pydantic import BaseModel, Field, FiniteFloat

from avior_dedup import config


# Only display identifiers, never URLs, credentials or arbitrary provider metadata.
_ModelName = Annotated[str, Field(pattern=r"^[\w.+@-]+(?:[/:][\w.+@-]+)*$")]


class _Model(BaseModel):
    name: _ModelName
    ollama: bool


class _Models(BaseModel):
    models: list[_Model]
    error: str | None


class _Budget(BaseModel):
    role: Literal["primary", "fallback", "chat", "paid", "ollama", "ollama_fallback"]
    api: Literal["decisions", "systemone", "openai", "ollama"]
    model: _ModelName
    key_index: int
    cooldown_seconds: FiniteFloat
    rpm: int | None
    tpm: int | None
    rpd: int | None
    requests_minute: int
    tokens_minute: int
    requests_day: int


class _Budgets(BaseModel):
    budgets: list[_Budget]
    errors: list[str]


def _service_info(operation: str, schema: type[BaseModel]) -> dict[str, Any]:
    from movie_metadata import llm_client

    try:
        data = schema.model_validate(llm_client.request(operation), strict=True).model_dump()
    except (RuntimeError, OSError, ValueError):
        raise HTTPException(503, "LLM service unavailable") from None
    # Free-form diagnostics from a remote host can contain credentials or URLs.
    if data.get("error"):
        data["error"] = "LLM model configuration error"
    if data.get("errors"):
        data["errors"] = ["LLM budget configuration error"]
    return data


def llm_models(env: Mapping[str, str] | None = None) -> dict[str, Any]:
    """Explicit environments describe direct-mode configuration only."""
    if env is None:
        from movie_metadata import llm_client

        if llm_client.enabled():
            return _service_info("models", _Models)
        env = os.environ
    from movie_metadata import llm_router

    return llm_router.plot_models(env)


def header_info() -> dict[str, Any]:
    from movie_metadata import llm_client

    library = os.getenv("MOVIE_NFO_LIB_REF")
    if llm_client.enabled():
        return {"movie_nfo_lib": library, "llm": _service_info("models", _Models)}
    return {
        "movie_nfo_lib": library,
        "llm": llm_models(os.environ),
        "ollama_base_url": os.getenv("OLLAMA_BASE_URL"),
        "ollama_model": os.getenv("OLLAMA_MODEL"),
        "ollama_model_fallback": os.getenv("OLLAMA_MODEL_FALLBACK"),
    }


def llm_budgets() -> dict[str, Any]:
    from movie_metadata import llm_client

    if llm_client.enabled():
        return _service_info("budgets", _Budgets)
    from movie_metadata import llm_router

    try:
        data = llm_router.budget_status(os.environ, config.config_dir() / "llm_budgets.sqlite")
        return _Budgets.model_validate(data, strict=True).model_dump()
    except (OSError, sqlite3.Error, ValueError):
        raise HTTPException(503, "LLM budget unavailable") from None
