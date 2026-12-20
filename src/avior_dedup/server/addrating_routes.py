"""API router for add_rating jobs.

Runs the add_rating pipeline as a subprocess (``python -m
avior_dedup.add_rating.cli``), captures its output line by line into the
shared run history, and streams it over a WebSocket.  Only one add-rating job
runs at a time; dedup and searchmove are unaffected.
"""

from __future__ import annotations

import os
from typing import Any

from fastapi import APIRouter, HTTPException, WebSocket

from avior_dedup import config
from avior_dedup.server import history
from avior_dedup.server import source_dirs
from avior_dedup.server.schemas import AddRatingRequest, SourceDirCreate
from avior_dedup.server.subprocess_manager import (
    SubprocessRunManager,
    python_argv,
    stream_run_websocket,
)

router = APIRouter(prefix="/api/addrating", tags=["addrating"])

# Lines that carry user-visible results (add_rating-ui parity).
RESULT_PATTERNS = [
    "UPDATED:",
    "ADDED",
    "CHANGED DEFAULT:",
    "REMOVED: <rating",
    "NO RATING FOUND:",
    "LOW SCORE:",
    "RESCRAPE",
    "OK:\t",
    "RATINGS:",
]


# one CLI subprocess run at a time; shared machinery in subprocess_manager
_manager = SubprocessRunManager("add_rating")




def start_add_rating_job(req: AddRatingRequest) -> int:
    """Start an add-rating run and return the new run id.

    Raises ``HTTPException`` for a missing source directory, a missing TMDb
    key (the standalone app exited the whole process; this server only rejects
    the add-rating start) and while another add-rating job is running.
    """
    source_dir = os.path.abspath(req.source_dir.strip())
    if not os.path.isdir(source_dir):
        raise HTTPException(
            status_code=400, detail=f"Source directory does not exist: {source_dir}"
        )
    if not os.getenv("TMDB_API_KEY"):
        raise HTTPException(status_code=400, detail="TMDB_API_KEY is not set")

    output_file = os.path.join(
        source_dir, os.path.basename(req.output_file or "rating_output.txt")
    )

    with _manager.start_lock:
        if _manager.active_run_id is not None:
            raise HTTPException(
                status_code=409, detail="An add-rating job is already running"
            )

        params = {
            "source_dir": source_dir,
            "output_file": output_file,
            "flags": list(req.flags),
        }
        run_id = history.record_run("add_rating", "run", params)
        log_path = str(config.module_dir("add_rating") / f"addrating_{run_id}.log")
        params["log_file"] = log_path
        history.update_params(run_id, params)

        argv = python_argv(
            "avior_dedup.add_rating.cli", source_dir, output_file,
            "--log-file", log_path, *params["flags"],
        )
        _manager.begin(
            run_id, argv,
            summary={"output_file": output_file, "log_path": log_path},
        )

    return run_id


# ---------------------------------------------------------------------------
# REST endpoints
# ---------------------------------------------------------------------------

@router.post("/jobs", response_model=dict[str, str], status_code=201)
async def create_add_rating_job(req: AddRatingRequest) -> dict[str, str]:
    """Start an add-rating job. Returns the run id as ``job_id``."""
    return {"job_id": str(start_add_rating_job(req))}


@router.get("/runs/{run_id}")
async def get_add_rating_run(run_id: int) -> dict[str, Any]:
    """Return a run's history row and its captured output lines."""
    row = history.get_run(run_id)
    if row is None or row["module"] != "add_rating":
        raise HTTPException(status_code=404, detail="Run not found")
    return {"run": row, "lines": history.list_run_log(run_id)}


@router.get("/results")
async def get_add_rating_results() -> dict[str, list[dict[str, Any]]]:
    """Return result-bearing log lines across all add-rating runs."""
    return {"results": history.list_result_lines(RESULT_PATTERNS)}


@router.delete("/runs/{run_id}", status_code=204)
async def cancel_add_rating_run(run_id: int) -> None:
    """Cancel a running add-rating job."""
    entry = _manager.runs.get(run_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="Run not found")
    if entry.state != "running":
        raise HTTPException(status_code=409, detail="Run is not running")
    entry.cancelled = True
    proc = entry.process
    if proc is not None:
        try:
            proc.kill()
        except ProcessLookupError:
            pass


@router.get("/info")
async def get_add_rating_info() -> dict[str, Any]:
    """Return build/LLM information for the add-rating header."""
    model = os.getenv("OLLAMA_MODEL")
    fallback = os.getenv("OLLAMA_MODEL_FALLBACK") or model
    return {
        "movie_nfo_lib": os.getenv("MOVIE_NFO_LIB_REF"),
        "ollama_base_url": os.getenv("OLLAMA_BASE_URL"),
        "ollama_model": model,
        "ollama_model_fallback": os.getenv("OLLAMA_MODEL_FALLBACK"),
        "llm_models": (
            f"ollama_instance={model or '-'}, "
            f"fallback_ollama_instance={fallback or '-'}"
        ),
    }


@router.get("/source-dirs")
async def get_add_rating_source_dirs() -> dict[str, list[dict[str, Any]]]:
    """Return saved source directories."""
    return {"dirs": source_dirs.list_source_dirs("add_rating")}


@router.post("/source-dirs", status_code=201)
async def add_add_rating_source_dir(body: SourceDirCreate) -> dict[str, Any]:
    """Save a source directory; duplicates are rejected."""
    path = body.path.strip()
    if not path:
        raise HTTPException(status_code=400, detail="path is required")
    try:
        return {"dir": source_dirs.add_source_dir("add_rating", path)}
    except ValueError:
        raise HTTPException(status_code=409, detail="Path already saved")


@router.delete("/source-dirs/{dir_id}", status_code=204)
async def delete_add_rating_source_dir(dir_id: int) -> None:
    """Remove a saved source directory."""
    if not source_dirs.delete_source_dir("add_rating", dir_id):
        raise HTTPException(status_code=404, detail="Entry not found")


# ---------------------------------------------------------------------------
# WebSocket — live output stream
# ---------------------------------------------------------------------------

@router.websocket("/ws/runs/{run_id}")
async def ws_add_rating_run(websocket: WebSocket, run_id: int) -> None:
    """Replay persisted output, then stream new lines and the final status."""
    await stream_run_websocket(websocket, _manager, run_id)
