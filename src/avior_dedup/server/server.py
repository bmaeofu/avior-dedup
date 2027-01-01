from __future__ import annotations

import asyncio
import os
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import uvicorn
import re
import yaml
from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from collections import Counter
from datetime import datetime

from avior_dedup import config
from avior_dedup.cli import get_numbered_log_file
from avior_dedup.server.atomic import atomic_write_yaml
from avior_dedup.dedup.planner import build_move_plan, execute_move_plan
from avior_dedup.dedup.reporting import sort_and_finalize_log
from avior_dedup.dedup.scanner import find_duplicates, make_media_probe
from avior_dedup.permissions import apply_runtime_umask, ensure_output_permissions
from avior_dedup.server.llm_info import llm_budgets
from avior_dedup.server.progress import JobCancelled, ProgressReporter
from avior_dedup.server.schemas import (
    AddRatingRequest,
    ConfigUpdate,
    JobRequest,
    JobResult,
    JobStatus,
    ProgressSnapshot,
    MoveTranscodedRequest,
    RerunRequest,
    ScraperRequest,
    SearchMoveRequest,
)
from avior_dedup.server.addrating_routes import (
    router as addrating_router,
    start_add_rating_job as _start_add_rating_job,
)
from avior_dedup.server.scraper_routes import (
    router as scraper_router,
    start_scraper_job as _start_scraper_job,
)
from avior_dedup.server.movetranscoded_routes import (
    router as movetranscoded_router,
    start_move_transcoded_job as _start_move_transcoded_job,
)
from avior_dedup.server.searchmove_routes import job_id_for_run as _searchmove_job_id_for_run
from avior_dedup.server.searchmove_routes import router as searchmove_router
from avior_dedup.server.searchmove_routes import start_searchmove_job as _start_searchmove_job
from avior_dedup.server import fs_browse
from avior_dedup.server import history
from avior_dedup.server import source_dirs
from avior_dedup.server import selection_routes, selection_settings


@dataclass
class JobEntry:
    """In-memory state for a running or completed job."""
    status: JobStatus
    reporter: ProgressReporter
    run_id: int | None = None


GIT_HASH = os.getenv("GIT_HASH", "dev")

app = FastAPI(title="avior-dedup API", version="0.1.0")

_jobs: dict[str, JobEntry] = {}
_executor = ThreadPoolExecutor(max_workers=4)

# Register Search & Move routes (independent job storage)
app.include_router(searchmove_router)

# Register Add Rating routes (independent job storage)
app.include_router(addrating_router)

# Register Scraper routes (independent job storage)
app.include_router(scraper_router)

# Register Move Transcoded routes (independent job storage)
app.include_router(movetranscoded_router)
app.include_router(selection_routes.router)
app.include_router(selection_routes.candidate_router)
app.include_router(selection_routes.episode_router)
app.include_router(selection_settings.router)


@app.get("/api/llm/budgets")
def get_llm_budgets() -> dict[str, Any]:
    return llm_budgets()


# ---------------------------------------------------------------------------
# Job runner (runs in thread pool)
# ---------------------------------------------------------------------------

def _run_job(job_id: str, req: JobRequest, reporter: ProgressReporter) -> None:
    """Execute the full dedup pipeline, pushing progress via reporter."""
    start_time = None
    try:
        apply_runtime_umask()
        # record job start time explicitly
        start_time = datetime.now().strftime('%d.%m.%Y %H:%M:%S')

        source_root = os.path.abspath(req.source.strip())
        target_root = os.path.abspath(req.target.strip())
        print(f"[avior-dedup] Job {job_id} starting: source={source_root!r}, target={target_root!r}")

        if not os.path.isdir(source_root):
            raise FileNotFoundError(f"Source directory does not exist: {source_root}")

        error_target = (
            os.path.abspath(req.error_target)
            if req.error_target
            else os.path.join(target_root, "errors")
        )
        novideo_target = (
            os.path.abspath(req.novideo_target)
            if req.novideo_target
            else os.path.join(target_root, "no_video")
        )

        os.makedirs(target_root, exist_ok=True)
        os.makedirs(error_target, exist_ok=True)
        os.makedirs(novideo_target, exist_ok=True)
        ensure_output_permissions(target_root, is_dir=True)
        ensure_output_permissions(error_target, is_dir=True)
        ensure_output_permissions(novideo_target, is_dir=True)

        log_path = get_numbered_log_file(os.path.join(target_root, req.logname))
        log_handle = open(log_path, "w", encoding="utf-8")
        ensure_output_permissions(log_path, is_dir=False)

        def log_fn(msg: str) -> None:
            # TIMING diagnostics are switched off: they wrote a second log next
            # to every run and nobody read it.
            try:
                if isinstance(msg, str) and msg.startswith("TIMING"):
                    return
                log_handle.write(msg + "\n")
            except Exception:
                # best-effort logging; ignore to avoid aborting job
                pass

        # --- Phase: scanning ---
        reporter.update(phase="scanning", current_dir=None, dirs_completed=0, dirs_total=0, files_scanned=0)

        def scan_cb(current_dir: str, dirs_completed: int, dirs_total: int, files_scanned: int) -> None:
            if reporter.cancelled:
                raise JobCancelled
            reporter.update(
                phase="scanning",
                current_dir=current_dir,
                dirs_completed=dirs_completed,
                dirs_total=dirs_total,
                files_scanned=files_scanned,
            )

        probe = make_media_probe()
        groups, file_to_groupkey = find_duplicates(
            source_root,
            req.duptype,
            req.remove_episode_nos,
            req.semantic_prefixes,
            req.remove_spaces,
            req.remove_non_episode_parens,
            req.replace_underscores,
            req.require_identical_nfo_year,
            req.require_identical_txt_year,
            req.require_videoduration_match,
            req.discard_groups_with_distinct_episodes,
            req.ignored_directories,
            progress_cb=scan_cb,
            probe=probe,
        )

        reporter.update(phase="planning", groups_found=len(groups))

        # --- Phase: planning ---
        def plan_cb(current: int, total: int) -> None:
            if reporter.cancelled:
                raise JobCancelled
            # `current` is the number of files processed in planning and
            # `total` is the total files to plan. Update the snapshot fields
            # accordingly. `groups_found` was already set before planning.
            reporter.update(phase="planning", files_planned=current, total_files_to_move=total)

        def probe_cb(path: str, current: int, total: int) -> None:
            """Report metadata probing (ffprobe) progress during planning."""
            if reporter.cancelled:
                raise JobCancelled
            reporter.update(
                phase="planning",
                current_file=path,
                probe_done=current,
                probe_total=total,
            )

        files_to_move, action_counter, size_counter, resolution_by_action_build, resolution_size_by_action_build, attr_matrix_build, attrs_by_file, errors_by_file = build_move_plan(
            groups=groups,
            target_root=target_root,
            error_target=error_target,
            novideo_target=novideo_target,
            max_errors_when_mc=req.max_errors_when_mc,
            duptype=req.duptype,
            file_to_groupkey=file_to_groupkey,
            log_fn=log_fn,
            progress_cb=plan_cb,
            probe_progress_cb=probe_cb,
            max_duration_diff_longer=req.max_duration_diff_longer,
            max_duration_diff_shorter=req.max_duration_diff_shorter,
            selection_priorities=req.selection_priorities,
            keep_resolution_audio_variants=req.keep_resolution_audio_variants,
            probe=probe,
        )

        total_to_move = len(files_to_move)
        reporter.update(
            phase="executing",
            total_files_to_move=total_to_move,
            files_moved=0,
        )

        # --- Phase: executing ---
        def exec_cb(current: int, total: int) -> None:
            if reporter.cancelled:
                raise JobCancelled
            reporter.update(phase="executing", files_moved=current, total_files_to_move=total)

        resolution_by_action_move, resolution_size_by_action_move, attr_matrix_move = execute_move_plan(
            files_to_move,
            source_root,
            req.mode,
            action_counter,
            log_fn,
            progress_cb=exec_cb,
            size_counter=size_counter,
            attrs_by_file=attrs_by_file,
            errors_by_file=errors_by_file,
        )

        # Merge build-phase resolution counters (KEEP entries) with move-phase counters
        for action, ctr in resolution_by_action_move.items():
            if action not in resolution_by_action_build:
                resolution_by_action_build[action] = Counter()
            resolution_by_action_build[action].update(ctr)
        for action, sz in resolution_size_by_action_move.items():
            if action not in resolution_size_by_action_build:
                resolution_size_by_action_build[action] = Counter()
            for res_val, v in sz.items():
                resolution_size_by_action_build[action][res_val] += v
        # Merge attribute matrices
        for a, ctr in attr_matrix_move.items():
            if a not in attr_matrix_build:
                attr_matrix_build[a] = Counter()
            attr_matrix_build[a].update(ctr)

        try:
            log_handle.close()
        except Exception:
            pass

        # Build a minimal args-like object for sort_and_finalize_log
        # capture job end time explicitly (useful when running inside containers)
        exec_time = datetime.now().strftime('%d.%m.%Y %H:%M:%S')

        class _Args:
            mode = req.mode
            source = source_root
            target = target_root
            # expose the actual log path so reporting shows it
            logname = log_path
            error_target = req.error_target
            novideo_target = req.novideo_target
            duptype = req.duptype
            max_errors_when_mc = req.max_errors_when_mc
            max_duration_diff_longer = req.max_duration_diff_longer
            max_duration_diff_shorter = req.max_duration_diff_shorter
            selection_priorities = req.selection_priorities
            keep_resolution_audio_variants = req.keep_resolution_audio_variants
            semantic_prefixes = req.semantic_prefixes
            remove_episode_nos = req.remove_episode_nos
            remove_spaces = req.remove_spaces
            remove_non_episode_parens = req.remove_non_episode_parens
            replace_underscores = req.replace_underscores
            require_identical_nfo_year = req.require_identical_nfo_year
            require_identical_txt_year = req.require_identical_txt_year
            require_videoduration_match = req.require_videoduration_match
            discard_groups_with_distinct_episodes = req.discard_groups_with_distinct_episodes
            execution_date = exec_time
            # start_time will be attached after class creation to avoid NameError
            ignored_directories = req.ignored_directories

        # attach start_time to the args-like object
        _args = _Args()
        setattr(_args, 'start_time', start_time)

        sort_and_finalize_log(log_path, action_counter, _args, size_counter, resolution_by_action_build, resolution_size_by_action_build, attr_matrix_build)

        scanned = reporter.snapshot.files_scanned
        print(f"[avior-dedup] Job {job_id} done: files_scanned={scanned}, groups={len(groups)}, actions={dict(action_counter)}")
        result = JobResult(
            files_scanned=scanned,
            groups_found=len(groups),
            action_counts=dict(action_counter),
            action_sizes=dict(size_counter),
            log_path=log_path,
        )
        _jobs[job_id].status = JobStatus(
            job_id=job_id,
            state="completed",
            progress=reporter.snapshot.model_copy(),
            result=result,
        )
        history.finish_run(
            _jobs[job_id].run_id,
            "completed",
            {
                "files_scanned": result.files_scanned,
                "groups_found": result.groups_found,
                "action_counts": result.action_counts,
                "action_sizes": result.action_sizes,
                "log_path": result.log_path,
            },
        )

    except JobCancelled:
        _jobs[job_id].status = JobStatus(
            job_id=job_id,
            state="cancelled",
            progress=reporter.snapshot.model_copy(),
        )
        history.finish_run(_jobs[job_id].run_id, "cancelled")
    except Exception as exc:  # noqa: BLE001
        _jobs[job_id].status = JobStatus(
            job_id=job_id,
            state="failed",
            progress=reporter.snapshot.model_copy(),
            error=str(exc),
        )
        history.finish_run(_jobs[job_id].run_id, "failed", {"error": str(exc)})


# ---------------------------------------------------------------------------
# REST endpoints
# ---------------------------------------------------------------------------

def _library_version() -> str | None:
    """Pinned movie_metadata ref, or the installed distribution version."""
    ref = os.getenv("MOVIE_NFO_LIB_REF")
    if ref:
        return ref
    try:
        from importlib.metadata import version

        return version("movie-metadata")
    except Exception:
        return None


@app.get("/api/version")
async def get_version() -> dict[str, str | None]:
    """Return the running commit and the movie_metadata library version."""
    return {"git_hash": GIT_HASH, "movie_nfo_lib": _library_version()}


@app.get("/api/fs/dirs")
async def browse_fs_dirs(path: str | None = None) -> dict[str, object]:
    """List subdirectories under /media for the source-path picker."""
    try:
        return fs_browse.browse_directories(path)
    except fs_browse.BrowseNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (fs_browse.BrowseError, OSError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _job_id_for_run(run_id: int) -> str | None:
    """Return the in-memory dedup or Search & Move job of a run, if any."""
    own = next((job_id for job_id, entry in _jobs.items() if entry.run_id == run_id), None)
    return own or _searchmove_job_id_for_run(run_id)


def _start_dedup_job(req: JobRequest) -> tuple[str, int]:
    """Start a dedup job for the given request and return (job_id, run_id)."""
    loop = asyncio.get_running_loop()
    job_id = str(uuid.uuid4())
    reporter = ProgressReporter(loop)

    run_id = history.record_run("dedup", req.mode, req.model_dump(mode="json"))

    _jobs[job_id] = JobEntry(
        status=JobStatus(
            job_id=job_id,
            state="running",
            progress=ProgressSnapshot(),
        ),
        reporter=reporter,
        run_id=run_id,
    )

    loop.run_in_executor(_executor, _run_job, job_id, req, reporter)
    return job_id, run_id


@app.post("/api/jobs", response_model=dict[str, str], status_code=201)
async def create_job(req: JobRequest) -> dict[str, str]:
    """Start a dedup job. Returns job_id and history run_id immediately."""
    job_id, run_id = _start_dedup_job(req)
    return {"job_id": job_id, "run_id": str(run_id)}


@app.get("/api/history")
async def get_history(module: str | None = None) -> dict[str, list[dict]]:
    """Return stored run history (newest first), optionally filtered by module."""
    return {"runs": history.list_runs(module)}


@app.delete("/api/history", status_code=200)
async def clear_history(module: str | None = None) -> dict[str, int]:
    """Delete finished history entries (all, or only the given module)."""
    return {"deleted": history.clear_runs(module)}


@app.get("/api/history/{run_id}")
async def get_history_entry(run_id: int) -> dict[str, Any]:
    """Return one run and, for dedup and Search & Move, its in-memory job id."""
    run = history.get_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Run not found")
    return {"run": run, "job_id": _job_id_for_run(run_id)}


@app.delete("/api/history/{run_id}", status_code=200)
async def delete_history_entry(run_id: int) -> dict[str, bool]:
    """Delete a single history entry."""
    if not history.delete_run(run_id):
        raise HTTPException(status_code=404, detail="Run not found")
    return {"deleted": True}


@app.post("/api/history/{run_id}/rerun", response_model=dict[str, str], status_code=201)
async def rerun_from_history(run_id: int, body: RerunRequest) -> dict[str, str]:
    """Start a new run with the stored parameters; the mode may be overridden."""
    run = history.get_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Run not found")

    if run["mode"] == "selection":
        raise HTTPException(status_code=400, detail="Start selections via /api/selection/jobs")
    params = dict(run["params"])
    if body.mode:
        params["mode"] = body.mode

    if run["module"] == "dedup":
        job_id, new_run_id = _start_dedup_job(JobRequest(**params))
        return {"job_id": job_id, "run_id": str(new_run_id)}
    if run["module"] == "searchmove":
        job_id, new_run_id = _start_searchmove_job(SearchMoveRequest(**params))
        return {"job_id": job_id, "run_id": str(new_run_id)}
    # the CLI modules use the history run id as their job id
    if run["module"] == "add_rating":
        params.pop("log_file", None)
        new_run_id = _start_add_rating_job(AddRatingRequest(**params))
    elif run["module"] == "scraper":
        new_run_id = _start_scraper_job(ScraperRequest(**dict(run["params"])))
    elif run["module"] == "move_transcoded":
        params.pop("flags", None)  # re-derived on start, not a request field
        new_run_id = _start_move_transcoded_job(MoveTranscodedRequest(**params))
    else:
        raise HTTPException(status_code=400, detail=f"Unknown module: {run['module']}")
    return {"job_id": str(new_run_id), "run_id": str(new_run_id)}


@app.get("/api/jobs/{job_id}", response_model=JobStatus)
async def get_job(job_id: str) -> JobStatus:
    """Return current status of a job."""
    entry = _jobs.get(job_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="Job not found")
    # Merge live progress into the stored status for running jobs
    if entry.status.state == "running":
        return JobStatus(
            job_id=job_id,
            state="running",
            progress=entry.reporter.snapshot.model_copy(),
        )
    return entry.status


@app.delete("/api/jobs/{job_id}", status_code=204)
async def cancel_job(job_id: str) -> None:
    """Signal a running job to cancel."""
    entry = _jobs.get(job_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="Job not found")
    entry.reporter.cancelled = True


# ---------------------------------------------------------------------------
# Config endpoints
# ---------------------------------------------------------------------------

_VALID_CONFIG_NAMES = frozenset(config.config_files().keys())


@app.get("/api/config/{name}")
async def get_config(name: str) -> Any:
    """Return parsed YAML config by name."""
    if name not in _VALID_CONFIG_NAMES:
        raise HTTPException(status_code=404, detail=f"Unknown config '{name}'")
    path = config.config_path(name)
    with open(path, "r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


@app.put("/api/config/{name}", status_code=204)
async def put_config(name: str, body: ConfigUpdate) -> None:
    """Overwrite a YAML config file and reload the in-memory cache."""
    if name not in _VALID_CONFIG_NAMES:
        raise HTTPException(status_code=404, detail=f"Unknown config '{name}'")
    if not isinstance(body.content, (dict, list)):
        # a YAML root must be a mapping or a list — anything else (string,
        # number, null) would corrupt the config for every reader
        raise HTTPException(
            status_code=422, detail="Config content must be a mapping or a list"
        )
    path = config.config_path(name)
    atomic_write_yaml(path, body.content)
    config.reload()


# ---------------------------------------------------------------------------
# WebSocket — live progress stream
# ---------------------------------------------------------------------------

@app.websocket("/api/ws/jobs/{job_id}")
async def ws_job_progress(websocket: WebSocket, job_id: str) -> None:
    """Stream ProgressSnapshot JSON at up to 10 msgs/sec (latest-wins throttle)."""
    entry = _jobs.get(job_id)
    if entry is None:
        await websocket.close(code=4004)
        return

    await websocket.accept()
    queue = entry.reporter.subscribe()

    try:
        last_sent = 0.0
        pending: ProgressSnapshot | None = None

        while True:
            # Pull all available snapshots; keep only the latest
            try:
                while True:
                    pending = queue.get_nowait()
            except asyncio.QueueEmpty:
                pass

            now = time.monotonic()
            if pending is not None and (now - last_sent) >= 0.1:
                await websocket.send_text(pending.model_dump_json())
                last_sent = now
                pending = None

            # Check if job finished
            if entry.status.state in ("completed", "failed", "cancelled") and queue.empty():
                # Send final status and close
                await websocket.send_text(entry.status.model_dump_json())
                break

            # Wait briefly for next update or yield control
            try:
                snapshot = await asyncio.wait_for(queue.get(), timeout=0.05)
                pending = snapshot
            except asyncio.TimeoutError:
                pass

    except WebSocketDisconnect:
        pass
    finally:
        entry.reporter.unsubscribe(queue)


# ---------------------------------------------------------------------------
# Static file serving (production frontend build)
# ---------------------------------------------------------------------------

# Path("") resolves to "." and passes is_dir() — an unset env var must fall
# back to the repo's built frontend, never serve from the process CWD
_env_dist = os.getenv("AVIOR_DEDUP_FRONTEND_DIST", "").strip()
_FRONTEND_DIST = (
    Path(_env_dist) if _env_dist
    else Path(__file__).parent.parent.parent.parent / "frontend" / "dist"
)
if _FRONTEND_DIST.is_dir():
    _INDEX_HTML = _FRONTEND_DIST / "index.html"

    # SPA catch-all: serve index.html for Vue Router history-mode routes
    @app.get("/{full_path:path}")
    async def spa_fallback(full_path: str) -> FileResponse:
        # unmatched API paths must return a real 404, not the SPA shell
        if full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="Not found")
        if full_path:
            candidate = (_FRONTEND_DIST / full_path).resolve()
            try:
                # containment: never serve anything outside the frontend dist
                candidate.relative_to(_FRONTEND_DIST.resolve())
            except ValueError:
                raise HTTPException(status_code=404, detail="Not found")
            if candidate.is_file():
                return FileResponse(candidate)
        return FileResponse(_INDEX_HTML)



# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def run() -> None:
    """Start the uvicorn server."""
    host = os.getenv("AVIOR_DEDUP_HOST", "0.0.0.0")
    port = int(os.getenv("AVIOR_DEDUP_PORT", "8642"))
    reload = os.getenv("AVIOR_DEDUP_RELOAD", "").lower() in ("1", "true", "yes")
    try:
        history.init_db()
        source_dirs.migrate_from_history()
    except Exception as exc:  # noqa: BLE001
        print(f"[avior-dedup] WARN: could not initialise run history: {exc}")
    print(f"[avior-dedup] Starting server (commit: {GIT_HASH})")
    uvicorn.run("avior_dedup.server.server:app", host=host, port=port, reload=reload)


if __name__ == "__main__":
    run()
