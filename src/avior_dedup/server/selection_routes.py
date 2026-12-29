"""Authenticated, file-scoped jobs using the two existing metadata writers."""

from __future__ import annotations

import asyncio
import json
import os
import secrets
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from movie_metadata.suffixes import VIDEO_SUFFIXES
from pydantic import BaseModel, ConfigDict, Field

from avior_dedup import config
from avior_dedup.server import addrating_routes, fs_browse, history, scraper_routes, selection_settings
from avior_dedup.server.subprocess_manager import SubprocessRunManager, python_argv


def _authenticate(request: Request) -> None:
    token = os.environ.get("AVIOR_DEDUP_API_TOKEN", "").strip()
    if not token:
        raise HTTPException(503, "Selection API is not configured")
    scheme, _, supplied = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not secrets.compare_digest(supplied.encode(), token.encode()):
        raise HTTPException(401, "Invalid credentials", headers={"WWW-Authenticate": "Bearer"})


router = APIRouter(prefix="/api/selection/jobs", tags=["selection"], dependencies=[Depends(_authenticate)])


class SelectionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    action: Literal["rescrape", "add_rating"]
    paths: list[str] = Field(min_length=1)


def _validate_paths(paths: list[str]) -> None:
    try:
        root = fs_browse.MEDIA_ROOT.resolve(strict=True)
        seen: set[Path] = set()
        for raw in paths:
            path = Path(raw)
            if (not path.is_absolute() or not path.is_relative_to(fs_browse.MEDIA_ROOT)
                    or ".." in path.parts or path.suffix.casefold() not in VIDEO_SUFFIXES
                    or any(char in raw for char in "\r\n\x00")):
                raise ValueError
            resolved = path.resolve(strict=True)
            if (not resolved.is_relative_to(root) or not resolved.is_file()
                    or resolved.suffix.casefold() not in VIDEO_SUFFIXES or resolved in seen):
                raise ValueError
            seen.add(resolved)
    except (OSError, RuntimeError, ValueError) as exc:
        raise HTTPException(400, "Expected distinct existing video files under /media") from exc


@dataclass
class _Job:
    manager: SubprocessRunManager
    paths: list[str]
    current: str | None = None
    summary: dict[str, Any] = field(default_factory=lambda: {"ok": 0, "failed": 0})
    results: list[dict[str, Any]] = field(default_factory=list)

    def progress(self, line: str) -> None:
        # Other CLI output can include status lines too. Only accept the
        # selected worker's ordered current/result pairs for this request.
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            return
        if not isinstance(event, dict):
            return
        with self.manager.start_lock:
            if len(self.results) == len(self.paths):
                return
            expected = self.paths[len(self.results)]
            if event.get("current") == expected:
                self.current = expected
            result = event.get("result")
            if (isinstance(result, dict) and result.get("path") == expected
                    and isinstance(result.get("ok"), bool)):
                self.results.append(result)
                self.summary["ok" if result["ok"] else "failed"] += 1
                if not result["ok"]:
                    self.summary.setdefault("first_error", result.get("error"))
                self.current = None


# Selections are serialized across both managers. Keep recent polling results
# bounded independently of the persistent run history.
_jobs: dict[int, _Job] = {}


def _job(job_id: int) -> _Job:
    job = _jobs.get(job_id)
    if job is None:
        raise HTTPException(404, "Selection job not found")
    return job


@router.post("", status_code=201)
async def start_selection(req: SelectionRequest) -> dict[str, str]:
    await asyncio.to_thread(_validate_paths, req.paths)
    scraper, rating = scraper_routes._manager, addrating_routes._manager
    try:
        flags = selection_settings.load_flags(req.action)
        rating_flags = selection_settings.load_flags("add_rating") if req.action == "rescrape" else None
        cwd = str(config.module_dir("scraper")) if req.action == "rescrape" else None
    except (OSError, ValueError) as exc:
        raise HTTPException(500, "Cannot read selection settings") from exc
    argv = python_argv("avior_dedup.selected_recordings", req.action, *req.paths, "--", *flags)
    params = {"action": req.action, "paths": req.paths, "flags": flags}
    if rating_flags is not None:
        manager, reserved = scraper, rating
        argv.extend(["--", *rating_flags])
        params["rating_flags"] = rating_flags
    else:
        manager, reserved = rating, scraper

    # Always acquire in the same order. begin() dispatches a thread that
    # takes start_lock before spawning, so both reservations precede writes.
    with scraper.start_lock, rating.start_lock:
        if scraper.active_run_id is not None or rating.active_run_id is not None:
            raise HTTPException(409, "A metadata job is already running")
        run_id = history.record_run(manager.module, "selection", params)
        job = _Job(manager, req.paths)
        manager.begin(run_id, argv, cwd=cwd, summary=job.summary)
        reserved.active_run_id = run_id
        run = manager.runs[run_id]
        run.reserved = reserved
        run.on_status = job.progress
        if len(_jobs) >= 100:
            del _jobs[next(iter(_jobs))]
        _jobs[run_id] = job
    return {"job_id": str(run_id)}


@router.get("/{job_id}")
async def get_selection(job_id: int) -> dict[str, Any]:
    job = _job(job_id)
    with job.manager.start_lock:
        run = job.manager.runs[job_id]
        running = run.state == "running"
        done, total = len(job.results), len(job.paths)
        error = run.error
        if not running and not error and done != total:
            error = "Worker returned incomplete results"
        return {
            "running": running, "total": total, "done": done, "ok": job.summary["ok"],
            "failed": job.summary["failed"], "current": job.current if running else None,
            "error": error, "results": job.results.copy() if running else job.results,
        }
