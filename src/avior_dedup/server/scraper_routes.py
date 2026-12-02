"""API router for scraper jobs.

Runs the scraper CLI as a subprocess (``python -m avior_dedup.scraper``),
captures its output line by line into the shared run history and streams it
over a WebSocket.  Only one scraper job runs at a time; the other modules are
unaffected.  Also serves the editable ``movie_genres.yaml`` (inside
``MEDIA_DIR``) and the scraper's own ignored-directories list.
"""

from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any

from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect

from avior_dedup import config
from avior_dedup.server import history
from avior_dedup.server.schemas import (
    GenresUpdate,
    IgnoredDirsUpdate,
    ScraperRequest,
    SourceDirCreate,
)

router = APIRouter(prefix="/api/scraper", tags=["scraper"])

# Lines that carry user-visible results (scraper-ui parity).
RESULT_PATTERNS = [
    "CREATE NFO:",
    "CREATE NFO FAIL:",
    "SKIP NON-MOVIE:",
    "SUMMARY:",
]

IGNORED_DIRS_FILE = "scraper_ignored_dirs.yaml"
IGNORED_DIRS_HEADER = "# Vom Scraper ignorierte Verzeichnisse (ein Eintrag pro Zeile)"


@dataclass
class _ScraperRun:
    """In-memory state for a running or completed scraper run."""

    run_id: int
    state: str
    loop: asyncio.AbstractEventLoop
    process: subprocess.Popen | None = None
    error: str | None = None
    cancelled: bool = False
    queues: list[asyncio.Queue] = field(default_factory=list)


_executor = ThreadPoolExecutor(max_workers=1)
_runs: dict[int, _ScraperRun] = {}
_active_run_id: int | None = None
_start_lock = threading.Lock()


def _media_dir() -> str:
    return os.getenv("MEDIA_DIR", "/media")


def _broadcast(run: _ScraperRun, message: dict[str, Any]) -> None:
    for queue in list(run.queues):
        try:
            run.loop.call_soon_threadsafe(queue.put_nowait, message)
        except RuntimeError:
            # Event loop already closed (server shutdown) – drop the message.
            pass


def _run(run_id: int, source_dir: str, output_file: str, flags: list[str]) -> None:
    """Execute one scraper CLI run in a worker thread."""
    global _active_run_id
    run = _runs.get(run_id)
    if run is None:
        return

    state = "failed"
    try:
        if run.cancelled:
            state = "cancelled"
        else:
            args = [sys.executable, "-m", "avior_dedup.scraper", source_dir]
            if output_file:
                args.append(output_file)
            args.extend(flags)
            env = {
                **os.environ,
                "PYTHONUNBUFFERED": "1",
                "PYTHONIOENCODING": "utf-8",
                "APP_COMMIT": os.getenv("GIT_HASH", ""),
            }
            # The library looks for movie_genres.yaml in the scanned directory
            # and then in ./; run from the module's config directory so the
            # app-wide genre override applies without touching the media share.
            run_cwd = str(config.module_dir("scraper"))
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
                    cwd=run_cwd,
                )
            except OSError as exc:
                run.error = str(exc)
                state = "failed"
            else:
                run.process = proc
                saw_summary = False
                api_limit = False
                if proc.stdout is not None:
                    for raw in proc.stdout:
                        line = raw.rstrip("\r\n")
                        if not line or line.startswith("__STATUS__"):
                            continue
                        saw_summary = saw_summary or line.startswith("SUMMARY:")
                        api_limit = api_limit or line.startswith("API limit reached")
                        history.append_run_log(run_id, line)
                        _broadcast(run, {"type": "log", "line": line})
                proc.wait()
                if run.cancelled:
                    state = "cancelled"
                elif proc.returncode == 0 or (saw_summary and not api_limit):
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
        summary: dict[str, Any] = {"output_file": output_file}
        if run.error:
            summary["error"] = run.error
        try:
            history.finish_run(run_id, state, summary)
        except Exception:
            pass
        _broadcast(run, {"type": "status", "state": state, "error": run.error})
        with _start_lock:
            _active_run_id = None


def start_scraper_job(req: ScraperRequest) -> int:
    """Start a scraper run and return the new run id.

    Raises ``HTTPException`` for a missing source directory, a missing TMDb
    key (checked at job start so the server runs without it) and while another
    scraper job is running.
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
        source_dir, os.path.basename(req.output_file or "scraper_output.txt")
    )

    with _start_lock:
        if _active_run_id is not None:
            raise HTTPException(
                status_code=409, detail="A scraper job is already running"
            )

        params = {
            "source_dir": source_dir,
            "output_file": output_file,
            "flags": list(req.flags),
        }
        run_id = history.record_run("scraper", "run", params)

        _active_run_id = run_id
        run = _ScraperRun(run_id=run_id, state="running", loop=asyncio.get_running_loop())
        _runs[run_id] = run
        _executor.submit(_run, run_id, source_dir, output_file, params["flags"])

    return run_id


# ---------------------------------------------------------------------------
# REST endpoints
# ---------------------------------------------------------------------------

@router.post("/jobs", response_model=dict[str, str], status_code=201)
async def create_scraper_job(req: ScraperRequest) -> dict[str, str]:
    """Start a scraper job. Returns the run id as ``job_id``."""
    return {"job_id": str(start_scraper_job(req))}


@router.get("/runs/{run_id}")
async def get_scraper_run(run_id: int) -> dict[str, Any]:
    """Return a run's history row and its captured output lines."""
    row = history.get_run(run_id)
    if row is None or row["module"] != "scraper":
        raise HTTPException(status_code=404, detail="Run not found")
    return {"run": row, "lines": history.list_run_log(run_id)}


@router.get("/results")
async def get_scraper_results() -> dict[str, list[dict[str, Any]]]:
    """Return result-bearing log lines across all scraper runs."""
    return {"results": history.list_result_lines(RESULT_PATTERNS)}


@router.delete("/runs/{run_id}", status_code=204)
async def cancel_scraper_run(run_id: int) -> None:
    """Cancel a running scraper job."""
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
async def get_scraper_info() -> dict[str, Any]:
    """Return build/LLM information for the scraper header."""
    model = os.getenv("OLLAMA_MODEL")
    fallback = os.getenv("OLLAMA_MODEL_FALLBACK") or model
    return {
        "media_dir": _media_dir(),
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
async def get_scraper_source_dirs() -> dict[str, list[dict[str, Any]]]:
    """Return saved source directories."""
    return {"dirs": history.list_source_dirs("scraper")}


@router.post("/source-dirs", status_code=201)
async def add_scraper_source_dir(body: SourceDirCreate) -> dict[str, Any]:
    """Save a source directory; duplicates are rejected."""
    path = body.path.strip()
    if not path:
        raise HTTPException(status_code=400, detail="path is required")
    try:
        return {"dir": history.add_source_dir("scraper", path)}
    except sqlite3.IntegrityError:
        raise HTTPException(status_code=409, detail="Path already saved")


@router.delete("/source-dirs/{dir_id}", status_code=204)
async def delete_scraper_source_dir(dir_id: int) -> None:
    """Remove a saved source directory."""
    if not history.delete_source_dir("scraper", dir_id):
        raise HTTPException(status_code=404, detail="Entry not found")


# ---------------------------------------------------------------------------
# Genres (<config_dir>/scraper/movie_genres.yaml)
# ---------------------------------------------------------------------------

def _genres_file(create: bool = True) -> str:
    """App-wide genre override; the CLI reads it via its working directory."""
    return str(config.module_dir("scraper", create=create) / "movie_genres.yaml")


def _parse_genres(text: str) -> list[str]:
    """Collect ``- entry`` lines; works for a top-level list and a ``movie_genres:`` key."""
    entries: list[str] = []
    for raw in text.splitlines():
        stripped = raw.strip()
        if not stripped or stripped.startswith("#") or not stripped.startswith("-"):
            continue
        value = stripped[1:].strip().strip("'\"")
        if value:
            entries.append(value)
    return entries


@router.get("/genres")
async def get_scraper_genres() -> dict[str, list[str]]:
    """Return the keyword list used for genre matching."""
    path = _genres_file(create=False)
    try:
        with open(path, "r", encoding="utf-8") as handle:
            entries = _parse_genres(handle.read())
    except (OSError, UnicodeDecodeError):
        entries = []
    if entries:
        return {"genres": entries}
    try:
        from movie_metadata.metadata import DEFAULT_MOVIE_GENRES

        return {"genres": list(DEFAULT_MOVIE_GENRES)}
    except Exception:
        return {"genres": []}


@router.put("/genres", status_code=204)
async def put_scraper_genres(body: GenresUpdate) -> None:
    """Write the keyword list to ``<config_dir>/movie_genres.yaml``."""
    entries = [entry.strip() for entry in body.genres if entry.strip()]
    if not entries:
        raise HTTPException(status_code=400, detail="genres must not be empty")
    try:
        with open(_genres_file(), "w", encoding="utf-8") as handle:
            handle.write("movie_genres:\n")
            for entry in entries:
                handle.write(f"  - {entry}\n")
    except OSError as exc:
        raise HTTPException(status_code=500, detail=str(exc))


# ---------------------------------------------------------------------------
# Ignored directories (<config_dir>/scraper/scraper_ignored_dirs.yaml)
# ---------------------------------------------------------------------------

def _ignored_dirs_file(create: bool = True) -> str:
    return str(config.module_dir("scraper", create=create) / IGNORED_DIRS_FILE)


def _parse_ignored_dirs(text: str) -> list[str]:
    entries: list[str] = []
    for raw in text.splitlines():
        stripped = raw.strip()
        if not stripped or stripped.startswith("#") or not stripped.startswith("-"):
            continue
        value = stripped[1:].strip().strip("'\"")
        if value:
            entries.append(value)
    return entries


@router.get("/ignored-dirs")
async def get_scraper_ignored_dirs() -> dict[str, list[str]]:
    """Return the saved ignored-directory entries."""
    try:
        with open(_ignored_dirs_file(create=False), "r", encoding="utf-8") as handle:
            return {"dirs": _parse_ignored_dirs(handle.read())}
    except (OSError, UnicodeDecodeError):
        return {"dirs": []}


@router.put("/ignored-dirs", status_code=204)
async def put_scraper_ignored_dirs(body: IgnoredDirsUpdate) -> None:
    """Write the ignored-directory entries (dedup's ignored_dirs.yaml is untouched)."""
    entries = [entry.strip() for entry in body.dirs if entry.strip()]
    try:
        with open(_ignored_dirs_file(), "w", encoding="utf-8") as handle:
            handle.write(IGNORED_DIRS_HEADER + "\n")
            for entry in entries:
                handle.write(f"- {entry}\n")
    except OSError as exc:
        raise HTTPException(status_code=500, detail=str(exc))


# ---------------------------------------------------------------------------
# WebSocket — live output stream
# ---------------------------------------------------------------------------

@router.websocket("/ws/runs/{run_id}")
async def ws_scraper_run(websocket: WebSocket, run_id: int) -> None:
    """Replay persisted output, then stream new lines and the final status."""
    row = history.get_run(run_id)
    if row is None or row["module"] != "scraper":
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
