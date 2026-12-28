"""API router for scraper jobs.

Runs the scraper CLI as a subprocess (``python -m avior_dedup.scraper``),
captures its output line by line into the shared run history and streams it
over a WebSocket.  Only one scraper job runs at a time; the other modules are
unaffected.  Also serves the editable ``movie_genres.yaml`` (in the scraper
module's config directory) and the scraper's own ignored-directories list.
"""

from __future__ import annotations

import os
from typing import Any

import yaml
from fastapi import APIRouter, HTTPException, WebSocket

from avior_dedup import config
from avior_dedup.server import history
from avior_dedup.server import source_dirs
from avior_dedup.server.atomic import atomic_write_text
from avior_dedup.server.llm_info import llm_models_label
from avior_dedup.server.schemas import (
    GenresUpdate,
    IgnoredDirsUpdate,
    ScraperRequest,
    SourceDirCreate,
)
from avior_dedup.server.subprocess_manager import (
    SubprocessRunManager,
    python_argv,
    stream_run_websocket,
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

# one CLI subprocess run at a time; shared machinery in subprocess_manager
_manager = SubprocessRunManager("scraper")


def start_scraper_job(req: ScraperRequest) -> int:
    """Start a scraper run and return the new run id.

    Raises ``HTTPException`` for a missing source directory, a missing TMDb
    key (checked at job start so the server runs without it) and while another
    scraper job is running.
    """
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

    with _manager.start_lock:
        if _manager.active_run_id is not None:
            raise HTTPException(
                status_code=409, detail="A scraper job is already running"
            )

        params = {
            "source_dir": source_dir,
            "output_file": output_file,
            "flags": list(req.flags),
        }
        run_id = history.record_run("scraper", "run", params)

        argv = python_argv("avior_dedup.scraper", source_dir)
        if output_file:
            argv.append(output_file)
        argv.extend(params["flags"])
        # The library looks for movie_genres.yaml in the scanned directory
        # and then in ./; run from the module's config directory so the
        # app-wide genre override applies without touching the media share.
        _manager.begin(
            run_id, argv,
            env={"APP_COMMIT": os.getenv("GIT_HASH", "")},
            cwd=str(config.module_dir("scraper")),
            summary={"output_file": output_file},
        )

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
    return {"results": history.list_result_lines(_manager.module, RESULT_PATTERNS)}


@router.delete("/runs/{run_id}", status_code=204)
async def cancel_scraper_run(run_id: int) -> None:
    """Cancel a running scraper job."""
    try:
        _manager.cancel(run_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Run not found") from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail="Run is not running") from exc


@router.get("/info")
async def get_scraper_info() -> dict[str, Any]:
    """Return build/LLM information for the scraper header."""
    model = os.getenv("OLLAMA_MODEL")
    return {
        "movie_nfo_lib": os.getenv("MOVIE_NFO_LIB_REF"),
        "ollama_base_url": os.getenv("OLLAMA_BASE_URL"),
        "ollama_model": model,
        "ollama_model_fallback": os.getenv("OLLAMA_MODEL_FALLBACK"),
        "llm_models": llm_models_label(),
    }


@router.get("/source-dirs")
async def get_scraper_source_dirs() -> dict[str, list[dict[str, Any]]]:
    """Return saved source directories."""
    return {"dirs": source_dirs.list_source_dirs("scraper")}


@router.post("/source-dirs", status_code=201)
async def add_scraper_source_dir(body: SourceDirCreate) -> dict[str, Any]:
    """Save a source directory; duplicates are rejected."""
    path = body.path.strip()
    if not path:
        raise HTTPException(status_code=400, detail="path is required")
    try:
        return {"dir": source_dirs.add_source_dir("scraper", path)}
    except ValueError:
        raise HTTPException(status_code=409, detail="Path already saved")


@router.delete("/source-dirs/{dir_id}", status_code=204)
async def delete_scraper_source_dir(dir_id: int) -> None:
    """Remove a saved source directory."""
    if not source_dirs.delete_source_dir("scraper", dir_id):
        raise HTTPException(status_code=404, detail="Entry not found")


# ---------------------------------------------------------------------------
# Genres (<config_dir>/scraper/movie_genres.yaml)
# ---------------------------------------------------------------------------

def _genres_file(create: bool = True) -> str:
    """App-wide genre override; the CLI reads it via its working directory."""
    return str(config.module_dir("scraper", create=create) / "movie_genres.yaml")


def _unreadable(path: str, exc: Exception) -> HTTPException:
    """An existing file must not look empty: saving would then replace it."""
    return HTTPException(
        status_code=500, detail=f"{os.path.basename(path)} cannot be read: {exc}"
    )


def _parse_genres(text: str) -> list[str]:
    """Entries as the CLI reads them: a top-level list or a ``movie_genres:`` key."""
    data = yaml.safe_load(text) or {}
    entries = data if isinstance(data, list) else data.get("movie_genres") or []
    return [str(entry).strip() for entry in entries if str(entry).strip()]


@router.get("/genres")
async def get_scraper_genres() -> dict[str, list[str]]:
    """Return the keyword list used for genre matching."""
    path = _genres_file(create=False)
    try:
        with open(path, "r", encoding="utf-8") as handle:
            entries = _parse_genres(handle.read())
    except FileNotFoundError:
        entries = []
    except (OSError, UnicodeDecodeError, yaml.YAMLError, AttributeError, TypeError) as exc:
        raise _unreadable(path, exc) from exc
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
    # dumped one by one, so entries with YAML syntax in them are quoted
    text = "movie_genres:\n" + "".join(
        f"  {yaml.safe_dump([entry], allow_unicode=True, width=10**6)}" for entry in entries
    )
    try:
        atomic_write_text(_genres_file(), text)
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
    path = _ignored_dirs_file(create=False)
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return {"dirs": _parse_ignored_dirs(handle.read())}
    except FileNotFoundError:
        return {"dirs": []}
    except (OSError, UnicodeDecodeError) as exc:
        raise _unreadable(path, exc) from exc


@router.put("/ignored-dirs", status_code=204)
async def put_scraper_ignored_dirs(body: IgnoredDirsUpdate) -> None:
    """Write the ignored-directory entries (dedup's ignored_dirs.yaml is untouched)."""
    entries = [entry.strip() for entry in body.dirs if entry.strip()]
    text = (IGNORED_DIRS_HEADER + "\n"
            + "".join(f"- {entry}\n" for entry in entries))
    try:
        atomic_write_text(_ignored_dirs_file(), text)
    except OSError as exc:
        raise HTTPException(status_code=500, detail=str(exc))


# ---------------------------------------------------------------------------
# WebSocket — live output stream
# ---------------------------------------------------------------------------

@router.websocket("/ws/runs/{run_id}")
async def ws_scraper_run(websocket: WebSocket, run_id: int) -> None:
    """Replay persisted output, then stream new lines and the final status."""
    await stream_run_websocket(websocket, _manager, run_id)
