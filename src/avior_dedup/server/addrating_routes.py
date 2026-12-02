"""API router for add_rating jobs.

Runs the add_rating pipeline as a subprocess (``python -m
avior_dedup.add_rating.cli``), captures its output line by line into the
shared run history, and streams it over a WebSocket.  Only one add-rating job
runs at a time; dedup and searchmove are unaffected.
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any

from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect

from avior_dedup import config
from avior_dedup.server import history
from avior_dedup.server import source_dirs
from avior_dedup.server.run_utils import next_free_output_file
from avior_dedup.server.schemas import AddRatingRequest, SourceDirCreate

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


@dataclass
class _ArRun:
    """In-memory state for a running or completed add-rating run."""

    run_id: int
    state: str
    loop: asyncio.AbstractEventLoop
    process: subprocess.Popen | None = None
    error: str | None = None
    cancelled: bool = False
    queues: list[asyncio.Queue] = field(default_factory=list)


_executor = ThreadPoolExecutor(max_workers=1)
_runs: dict[int, _ArRun] = {}
_active_run_id: int | None = None
_start_lock = threading.Lock()


def next_free_output_file(source_dir: str, name: str) -> str:
    """Return a non-conflicting output path inside *source_dir*.

    ``rating_output.txt`` stays as-is when free; otherwise the first unused
    ``rating_output_001.txt``, ``rating_output_002.txt``, … is returned.
    Directory components in *name* are discarded so the output always stays
    inside the source directory.
    """
    filename = os.path.basename((name or "").strip()) or "rating_output.txt"
    candidate = os.path.join(source_dir, filename)
    if not os.path.exists(candidate):
        return candidate
    stem, ext = os.path.splitext(filename)
    counter = 1
    while True:
        candidate = os.path.join(source_dir, f"{stem}_{counter:03d}{ext}")
        if not os.path.exists(candidate):
            return candidate
        counter += 1


def _broadcast(run: _ArRun, message: dict[str, Any]) -> None:
    for queue in list(run.queues):
        try:
            run.loop.call_soon_threadsafe(queue.put_nowait, message)
        except RuntimeError:
            # Event loop already closed (server shutdown) – drop the message.
            pass


def _run(
    run_id: int,
    source_dir: str,
    output_file: str,
    log_path: str,
    flags: list[str],
) -> None:
    """Execute one add-rating CLI run in a worker thread."""
    global _active_run_id
    run = _runs.get(run_id)
    if run is None:
        return

    state = "failed"
    try:
        if run.cancelled:
            state = "cancelled"
        else:
            args = [
                sys.executable,
                "-m",
                "avior_dedup.add_rating.cli",
                source_dir,
                output_file,
                "--log-file",
                log_path,
                *flags,
            ]
            env = {
                **os.environ,
                "PYTHONUNBUFFERED": "1",
                "PYTHONIOENCODING": "utf-8",
            }
            try:
                proc = subprocess.Popen(
                    args,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    bufsize=1,
                    env=env,
                )
            except OSError as exc:
                run.error = str(exc)
                state = "failed"
            else:
                run.process = proc
                if proc.stdout is not None:
                    for raw in proc.stdout:
                        line = raw.rstrip("\r\n")
                        if not line or line.startswith("__STATUS__"):
                            continue
                        history.append_run_log(run_id, line)
                        _broadcast(run, {"type": "log", "line": line})
                proc.wait()
                if run.cancelled:
                    state = "cancelled"
                elif proc.returncode == 0:
                    state = "completed"
                else:
                    state = "failed"
                    run.error = f"exit code {proc.returncode}"
    except Exception as exc:  # noqa: BLE001 - a failing run must not kill the worker
        run.error = str(exc)
        state = "failed"
    finally:
        run.state = state
        run.process = None
        summary: dict[str, Any] = {"output_file": output_file, "log_path": log_path}
        if run.error:
            summary["error"] = run.error
        try:
            history.finish_run(run_id, state, summary)
        except Exception:
            pass
        _broadcast(run, {"type": "status", "state": state, "error": run.error})
        with _start_lock:
            _active_run_id = None


def start_add_rating_job(req: AddRatingRequest) -> int:
    """Start an add-rating run and return the new run id.

    Raises ``HTTPException`` for a missing source directory, a missing TMDb
    key (the standalone app exited the whole process; this server only rejects
    the add-rating start) and while another add-rating job is running.
    """
    global _active_run_id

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

    with _start_lock:
        if _active_run_id is not None:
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

        _active_run_id = run_id
        run = _ArRun(run_id=run_id, state="running", loop=asyncio.get_running_loop())
        _runs[run_id] = run
        _executor.submit(_run, run_id, source_dir, output_file, log_path, params["flags"])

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
    entry = _runs.get(run_id)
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
    row = history.get_run(run_id)
    if row is None or row["module"] != "add_rating":
        await websocket.close(code=4004)
        return

    await websocket.accept()
    run = _runs.get(run_id)

    if run is None or run.state != "running":
        for line in history.list_run_log(run_id):
            await websocket.send_text(json.dumps({"type": "log", "line": line}))
        await websocket.send_text(
            json.dumps({"type": "status", "state": row["status"], "error": None})
        )
        await websocket.close()
        return

    queue: asyncio.Queue = asyncio.Queue()
    run.queues.append(queue)
    try:
        # Subscribe first, then replay: no line can be missed, a duplicate is
        # possible and accepted.
        for line in history.list_run_log(run_id):
            await websocket.send_text(json.dumps({"type": "log", "line": line}))

        if run.state != "running":
            await websocket.send_text(
                json.dumps(
                    {"type": "status", "state": run.state, "error": run.error}
                )
            )
            return

        while True:
            message = await queue.get()
            await websocket.send_text(json.dumps(message))
            if message.get("type") == "status" and message.get("state") != "running":
                break
    except WebSocketDisconnect:
        pass
    finally:
        try:
            run.queues.remove(queue)
        except ValueError:
            pass
