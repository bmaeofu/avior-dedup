"""File-scoped jobs using the two existing metadata writers."""

from __future__ import annotations

import asyncio
import json
import os
import secrets
from dataclasses import dataclass, field
from pathlib import Path
from time import monotonic
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from movie_metadata.suffixes import VIDEO_SUFFIXES
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from avior_dedup import config
from avior_dedup.server import addrating_routes, fs_browse, history, scraper_routes, selection_settings
from avior_dedup.server.subprocess_manager import SubprocessRunManager, python_argv


def _authenticate(request: Request) -> None:
    token = os.environ.get("AVIOR_DEDUP_API_TOKEN", "").strip()
    if not token:
        return
    scheme, _, supplied = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not secrets.compare_digest(supplied.encode(), token.encode()):
        raise HTTPException(401, "Invalid credentials", headers={"WWW-Authenticate": "Bearer"})


router = APIRouter(prefix="/api/selection/jobs", tags=["selection"], dependencies=[Depends(_authenticate)])
candidate_router = APIRouter(prefix="/api/selection/candidates", tags=["selection"], dependencies=[Depends(_authenticate)])


class _StrictRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class SelectionRequest(_StrictRequest):
    action: Literal["rescrape", "add_rating"]
    paths: list[str] = Field(min_length=1)


class _ManualRequest(_StrictRequest):
    action: Literal["manual"]
    paths: list[str] = Field(min_length=1, max_length=1)
    session: str = Field(min_length=1)
    candidate_id: str = Field(min_length=1)


class _Search(_StrictRequest):
    path: str
    op: Literal["search"]


class _Continue(_StrictRequest):
    path: str
    session: str = Field(min_length=1)
    op: Literal["more", "assess", "titles"]


class _Episodes(_StrictRequest):
    path: str
    session: str = Field(min_length=1)
    op: Literal["episodes"]
    series_id: str = Field(min_length=1)
    season: int = Field(ge=0)


class _Suggest(_StrictRequest):
    path: str
    session: str = Field(min_length=1)
    op: Literal["suggest"]
    series_id: str = Field(min_length=1)


class _Choice(_StrictRequest):
    kind: Literal["movie", "episode"]
    tmdb_id: int | None = Field(gt=0)
    imdb_id: str | None = Field(pattern=r"^tt[0-9]+$")
    tmdb_series_id: int | None = Field(gt=0)
    imdb_series_id: str | None = Field(pattern=r"^tt[0-9]+$")
    season: int | None = Field(ge=0)
    episode: int | None = Field(ge=1)
    fingerprint: str = Field(pattern=r"^[a-f0-9]{64}$")
    score: float | int | None = Field(allow_inf_nan=False)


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


_PUBLIC_FIELDS = (
    "id", "kind", "title", "original_title", "year", "runtime", "plot", "tmdb_id", "imdb_id",
    "series_title", "season", "episode", "score", "plot_sim_score", "fit", "reason",
)
_RECORDING_FIELDS = ("source", "source_year", "recording_title", "recording_info", "recording_plot")


def _public_row(row: dict) -> dict:
    public = {key: row.get(key) for key in _PUBLIC_FIELDS}
    for key in ("countries", "cast", "seasons"):
        public[key] = list(row.get(key) or ())
    return public


@dataclass
class _Session:
    path: str
    ctx: dict
    touched: float = field(default_factory=monotonic)
    page: int = 0
    titles: list[dict] = field(default_factory=list)
    episodes: dict[tuple[str, int], list[dict]] = field(default_factory=dict)
    current: list[dict] = field(default_factory=list)
    public: dict = field(default_factory=lambda: {
        "view": "titles", "has_more": False, "has_unassessed": False, "candidates": [],
        "warnings": [], "suggested_id": None,
    })
    task: asyncio.Task | None = None
    cancelled: bool = False
    stage: str = "search"
    error: str | None = None

    def update(self, req: _Search | _Continue | _Episodes | _Suggest, series: dict | None) -> dict:
        from avior_dedup.scraper import manual_candidates as api

        ctx = self.ctx
        view = self.public["view"]
        rows = self.current
        suggested = None
        load = req.op in ("search", "more")
        if load:
            self.page += 1
            self.titles = rows = api.search_candidates(ctx, self.page)
        elif isinstance(req, _Episodes):
            view = "episodes"
            key = (req.series_id, req.season)
            load = key not in self.episodes
            if load:
                self.episodes[key] = api.episode_candidates(ctx, series, req.season)
            rows = self.episodes[key]
        elif isinstance(req, _Suggest):
            found = api.suggest_episode(ctx, series)
            if found is None:
                view, rows = "titles", self.titles
            else:
                season, episode = found
                view = "episodes"
                key = (req.series_id, season)
                load = key not in self.episodes
                if load:
                    self.episodes[key] = api.episode_candidates(ctx, series, season)
                rows = self.episodes[key]
                row = next((item for item in rows
                            if item.get("season") == season and item.get("episode") == episode), None)
                if row is None:
                    view, rows = "titles", self.titles
                else:
                    suggested = row["id"]
        elif req.op == "titles":
            view, rows = "titles", self.titles

        if rows and load and not self.cancelled:
            self.stage = "score"
            api.rank_candidates(ctx, rows)
        if rows and (load or req.op == "assess") and not self.cancelled:
            self.stage = "chat"
            api.assess_candidates(ctx, rows, more=req.op == "assess")

        self.current = rows
        return {
            "view": view, "has_more": view == "titles" and ctx["has_more"],
            "has_unassessed": any(not row.get("assessed") for row in rows),
            "candidates": [_public_row(row) for row in rows], "warnings": list(ctx["warnings"]),
            "suggested_id": suggested,
        }


# Registry access is confined to the server event loop. While a worker owns the
# mutable provider cache, polling only sees the previous complete projection.
_sessions: dict[str, _Session] = {}


def _expire() -> None:
    cutoff = monotonic() - 1800
    for token, state in list(_sessions.items()):
        if state.task is None and state.touched <= cutoff:
            del _sessions[token]


def _session(token: str, path: str | None = None) -> _Session:
    _expire()
    state = _sessions.get(token)
    if state is None or state.cancelled:
        raise HTTPException(410, "Preview expired or closed")
    if path is not None:
        if state.path != path or state.task is not None or state.error:
            raise HTTPException(409, "Preview busy or no longer valid for this recording")
    state.touched = monotonic()
    return state


def _new_session(path: str, ctx: dict) -> tuple[str, _Session]:
    _expire()
    if len(_sessions) >= 16:
        idle = (key for key, state in _sessions.items() if state.task is None)
        oldest = min(idle, key=lambda key: _sessions[key].touched, default=None)
        if oldest is None:
            raise HTTPException(409, "All previews are busy")
        del _sessions[oldest]
    token = secrets.token_urlsafe(32)
    state = _sessions[token] = _Session(path, ctx)
    ctx.update(warnings=[], has_more=False)
    return token, state


def _context(path: str, existing: bool) -> dict:
    from avior_dedup.scraper.manual_candidates import recording_context
    from avior_dedup.selection_files import SelectionError

    try:
        _validate_paths([path])
        return recording_context(Path(path))
    except (HTTPException, SelectionError, OSError) as exc:
        if existing:
            raise HTTPException(409, "Recording no longer available") from exc
        if isinstance(exc, HTTPException):
            raise
        raise HTTPException(422, "Invalid recording or unreadable metadata") from exc


def _checked_session(token: str, path: str, ctx: dict) -> _Session:
    state = _session(token, path)
    if state.ctx["fingerprint"] != ctx["fingerprint"]:
        raise HTTPException(409, "Recording changed since preview")
    return state


async def _update(token: str, state: _Session, req: _Search | _Continue | _Episodes | _Suggest,
                  series: dict | None) -> None:
    from avior_dedup.selection_files import SelectionError

    try:
        if state.cancelled:
            return
        state.ctx.update(stage=lambda name: setattr(state, "stage", name), cancelled=lambda: state.cancelled)
        state.public = await asyncio.to_thread(state.update, req, series)
        state.stage = "done"
    except SelectionError as exc:
        state.error = str(exc)
        state.stage = "error"
    except Exception:
        # Never forward provider exceptions (which can include API keys).
        state.error = "Candidate preview failed"
        state.stage = "error"
    finally:
        state.ctx.pop("stage", None)
        state.ctx.pop("cancelled", None)
        state.task = None
        state.touched = monotonic()
        if state.cancelled:
            _sessions.pop(token, None)


@candidate_router.post("", status_code=202)
async def preview(req: _Search | _Continue | _Episodes | _Suggest) -> dict[str, str]:
    series = None
    if isinstance(req, _Search):
        token, state = _new_session(req.path, await asyncio.to_thread(_context, req.path, False))
    else:
        token = req.session
        _session(token, req.path)
        ctx = await asyncio.to_thread(_context, req.path, True)
        state = _checked_session(token, req.path, ctx)
        if isinstance(req, _Episodes):
            series = next((row for row in state.titles if row["kind"] == "series" and row["id"] == req.series_id), None)
            if series is None or req.season not in series["seasons"]:
                raise HTTPException(422, "Unknown series or season")
        elif isinstance(req, _Suggest):
            series = next((row for row in state.titles if row["kind"] == "series" and row["id"] == req.series_id), None)
            if series is None:
                raise HTTPException(422, "Unknown series")
        elif ((req.op == "more" and not state.public["has_more"])
              or (req.op == "assess" and not state.public["has_unassessed"])
              or (req.op == "titles" and state.public["view"] != "episodes")):
            raise HTTPException(422, "Operation unavailable for this preview")
    state.stage = {"assess": "chat", "episodes": "details"}.get(req.op, "search")
    state.task = asyncio.create_task(_update(token, state, req, series))
    return {"session": token}


@candidate_router.get("/{session}")
async def preview_status(session: str) -> dict:
    state = _session(session)
    return {
        "session": session, "path": state.path, "running": state.task is not None,
        "stage": state.stage, "error": state.error, **state.public,
        **{key: state.ctx.get(key) for key in _RECORDING_FIELDS},
    }


@candidate_router.delete("/{session}", status_code=204)
async def discard_preview(session: str) -> Response:
    state = _session(session)
    state.cancelled = True
    if state.task is None:
        del _sessions[session]
    return Response(status_code=204)


def _choice(state: _Session, candidate_id: str) -> str:
    row = next((row for row in state.current if row["id"] == candidate_id), None)
    if not row or row["kind"] == "series":
        raise HTTPException(422, "Select a movie or an episode")
    values = {key: row.get(key) for key in _Choice.model_fields}
    values["fingerprint"] = state.ctx["fingerprint"]
    try:
        choice = _Choice.model_validate(values)
    except ValidationError as exc:
        raise HTTPException(422, "Invalid candidate identity") from exc
    if not (choice.tmdb_id or choice.imdb_id):
        raise HTTPException(422, "Missing candidate identity")
    if choice.kind == "episode":
        if (choice.season is None or choice.episode is None
                or (choice.tmdb_id and not choice.tmdb_series_id)
                or (not choice.tmdb_id and not choice.imdb_series_id)):
            raise HTTPException(422, "Incomplete episode identity")
    elif any(value is not None for value in (choice.season, choice.episode, choice.tmdb_series_id, choice.imdb_series_id)):
        raise HTTPException(422, "Unexpected episode identity")
    return choice.model_dump_json()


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
async def start_selection(req: SelectionRequest | _ManualRequest) -> dict[str, str]:
    if isinstance(req, _ManualRequest):
        _session(req.session, req.paths[0])
        ctx = await asyncio.to_thread(_context, req.paths[0], True)
    else:
        await asyncio.to_thread(_validate_paths, req.paths)
    scraper, rating = scraper_routes._manager, addrating_routes._manager
    try:
        action = "rescrape" if req.action == "manual" else req.action
        flags = selection_settings.load_flags(action)
        rating_flags = selection_settings.load_flags("add_rating") if action == "rescrape" else None
        cwd = str(config.module_dir("scraper")) if action == "rescrape" else None
    except (OSError, ValueError) as exc:
        raise HTTPException(500, "Cannot read selection settings") from exc
    args = [*req.paths, "--", *flags]
    params = {"action": req.action, "paths": req.paths, "flags": flags}
    if rating_flags is not None:
        manager, reserved = scraper, rating
        args.extend(["--", *rating_flags])
        params["rating_flags"] = rating_flags
    else:
        manager, reserved = rating, scraper

    # Always acquire in the same order. begin() dispatches a thread that
    # takes start_lock before spawning, so both reservations precede writes.
    with scraper.start_lock, rating.start_lock:
        if isinstance(req, _ManualRequest):
            state = _checked_session(req.session, req.paths[0], ctx)
            args.insert(0, _choice(state, req.candidate_id))
        argv = python_argv("avior_dedup.selected_recordings", req.action, *args)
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
        if isinstance(req, _ManualRequest):
            del _sessions[req.session]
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
