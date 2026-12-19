"""API router for move_transcoded jobs.

Runs the move_transcoded CLI as a subprocess
(``python -m avior_dedup.move_transcoded``), captures its output line by line
into the shared run history and streams it over a WebSocket.  Only one
move_transcoded job runs at a time; the other modules are unaffected.  Also
serves the editable plan files, the undo history, the merge/collapse reports
and the module's YAML configuration.
"""

from __future__ import annotations

import asyncio
import importlib.metadata
import json
import ntpath
import os
import re
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect

from avior_dedup.server import history
from avior_dedup.server.schemas import MoveTranscodedRequest

router = APIRouter(prefix="/api/movetranscoded", tags=["movetranscoded"])

KINDS = (
    "reclassify_audit",
    "reclassify_apply",
    "reclassify_retry",
    "reclassify_undo",
    "scan",
    "apply",
    "undo",
    "merge_check",
    "merge_apply",
    "collapse_check",
    "collapse_apply",
    "single_movie_check",
    "single_movie_apply",
)

PLAN_FILE_NAMES = (
    "moveplan",
    "to_be_moved",
    "moveplan_serie",
    "moveplan_dok",
    "moveplan_krimi",
    "moveplan_musikvideos",
    "moveplan_unterhaltung",
    "moveplan_org_krimi",
    "moveplan_org_serie",
    "moveplan_org_dok",
    "moveplan_org_unterhaltung",
)


@dataclass
class _MtRun:
    """In-memory state for a running or completed move_transcoded run."""

    run_id: int
    state: str
    loop: asyncio.AbstractEventLoop
    process: subprocess.Popen | None = None
    error: str | None = None
    cancelled: bool = False
    queues: list[asyncio.Queue] = field(default_factory=list)


_executor = ThreadPoolExecutor(max_workers=1)
_runs: dict[int, _MtRun] = {}
_active_run_id: int | None = None
_start_lock = threading.Lock()


def _config_path() -> str:
    """Config file used by the CLI: env override, else the module's default."""
    env = os.getenv("AVIOR_DEDUP_MOVE_TRANSCODED_CONFIG")
    if env:
        return env
    from avior_dedup.move_transcoded.config import default_config_path

    return default_config_path()


def _module_data_dir() -> Any:
    from avior_dedup.move_transcoded.config import module_data_dir

    return module_data_dir()


def _configured_path(path: str) -> str:
    """Absolute (POSIX or Windows) paths pass through, relative ones do not."""
    if path.startswith("/") or os.path.isabs(path) or ntpath.isabs(path):
        return path
    return str(_module_data_dir() / path)


def _load_config() -> Any:
    """Load and validate the module config, mapping errors to HTTP 422."""
    from avior_dedup.move_transcoded.config import load_config

    path = _config_path()
    try:
        return load_config(path)
    except (OSError, ValueError) as exc:
        raise HTTPException(
            status_code=422, detail=f"Configuration invalid: {exc}"
        ) from exc


def _state_dir() -> Any:
    """Directory holding the module's state files (log, plans, audit reports)."""
    configured = Path(_load_config().log_file).parent
    if configured.is_absolute():
        return configured
    return _module_data_dir() / configured


def _plan_path() -> str:
    cfg = _load_config()
    return _configured_path(cfg.plan_file)


def _undo_path() -> str:
    cfg = _load_config()
    return _configured_path(cfg.undo_file)


def _job_flags(kind: str, only: str | None, undo_file: str | None,
               retry_run: str | None = None) -> list[str]:
    """Translate a job kind into the CLI flags it runs with."""
    if kind == "reclassify_audit":
        return ["--reclassify-audit"]
    if kind == "reclassify_apply":
        return ["--reclassify-apply", "--apply"]
    if kind == "reclassify_retry":
        return ["--reclassify-retry", retry_run or "", "--apply"]
    if kind == "reclassify_undo":
        return ["--reclassify-undo"]
    if kind == "scan":
        return []
    if kind == "apply":
        return ["--apply"]
    if kind == "undo":
        flags = ["--undo"]
        if undo_file:
            flags.extend(["--undo-file", undo_file])
        return flags
    if kind == "merge_check":
        flags = ["--merge-duplicates"]
        if only:
            flags.extend(["--merge-only", only])
        return flags
    if kind == "merge_apply":
        flags = ["--merge-duplicates", "--apply"]
        if only:
            flags.extend(["--merge-only", only])
        return flags
    if kind == "collapse_check":
        return ["--collapse-episode-dirs"]
    if kind == "collapse_apply":
        return ["--collapse-episode-dirs", "--apply"]
    if kind == "single_movie_check":
        return ["--single-movie-dirs"]
    return ["--single-movie-dirs", "--apply"]


def _broadcast(run: _MtRun, message: dict[str, Any]) -> None:
    for queue in list(run.queues):
        try:
            run.loop.call_soon_threadsafe(queue.put_nowait, message)
        except RuntimeError:
            # Event loop already closed (server shutdown) – drop the message.
            pass


def _run(run_id: int, config_path: str, kind: str, flags: list[str]) -> None:
    """Execute one move_transcoded CLI run in a worker thread."""
    global _active_run_id
    run = _runs.get(run_id)
    if run is None:
        return

    state = "failed"
    try:
        if run.cancelled:
            state = "cancelled"
        else:
            argv = [
                sys.executable,
                "-m",
                "avior_dedup.move_transcoded",
                "--config",
                config_path,
                *flags,
            ]
            env = {
                **os.environ,
                "PYTHONUNBUFFERED": "1",
                "PYTHONIOENCODING": "utf-8",
                "APP_COMMIT": os.getenv("GIT_HASH", ""),
                "AVIOR_DEDUP_RUN_ID": str(run_id),
            }
            try:
                proc = subprocess.Popen(
                    argv,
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
        summary: dict[str, Any] = {"kind": kind, "flags": flags}
        if run.error:
            summary["error"] = run.error
        try:
            history.finish_run(run_id, state, summary)
        except Exception:
            pass
        _broadcast(run, {"type": "status", "state": state, "error": run.error})
        with _start_lock:
            _active_run_id = None


def start_move_transcoded_job(req: MoveTranscodedRequest) -> int:
    """Start a move_transcoded run and return the new run id.

    Raises ``HTTPException`` for an unknown kind, an invalid configuration, a
    missing undo history file and while another job of this module runs.
    """
    global _active_run_id

    if req.kind not in KINDS:
        raise HTTPException(status_code=400, detail="unknown job kind")

    config_path = _config_path()
    from avior_dedup.move_transcoded.config import load_config

    try:
        load_config(config_path)
    except (OSError, ValueError) as exc:
        raise HTTPException(
            status_code=400, detail=f"Configuration invalid: {exc}"
        ) from exc

    if req.undo_file and not os.path.isfile(req.undo_file):
        raise HTTPException(status_code=404, detail="undo history file not found")

    if req.kind == "reclassify_retry":
        if not req.retry_run:
            raise HTTPException(status_code=400, detail="retry_run is required")
        from avior_dedup.move_transcoded import reclassify

        try:
            reclassify.error_log_path_for(_state_dir(), req.retry_run)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
    flags = _job_flags(req.kind, req.only, req.undo_file, req.retry_run)
    if req.kind == "single_movie_apply" and req.targets is not None:
        flags.extend(["--single-movie-targets", json.dumps(req.targets, ensure_ascii=False)])

    with _start_lock:
        if _active_run_id is not None:
            raise HTTPException(
                status_code=409, detail="A move_transcoded job is already running"
            )

        params = {
            "kind": req.kind,
            "only": req.only,
            "undo_file": req.undo_file,
            "targets": req.targets,
            "retry_run": req.retry_run,
            "flags": list(flags),
        }
        run_id = history.record_run("move_transcoded", req.kind, params)

        _active_run_id = run_id
        run = _MtRun(run_id=run_id, state="running", loop=asyncio.get_running_loop())
        _runs[run_id] = run
        _executor.submit(_run, run_id, config_path, req.kind, flags)

    return run_id


# ---------------------------------------------------------------------------
# REST endpoints
# ---------------------------------------------------------------------------

@router.post("/jobs", response_model=dict[str, str], status_code=201)
async def create_move_transcoded_job(req: MoveTranscodedRequest) -> dict[str, str]:
    """Start a move_transcoded job. Returns the run id as ``job_id``."""
    return {"job_id": str(start_move_transcoded_job(req))}


@router.get("/runs/{run_id}")
async def get_move_transcoded_run(run_id: int) -> dict[str, Any]:
    """Return a run's history row and its captured output lines."""
    row = history.get_run(run_id)
    if row is None or row["module"] != "move_transcoded":
        raise HTTPException(status_code=404, detail="Run not found")
    return {"run": row, "lines": history.list_run_log(run_id)}


@router.delete("/runs/{run_id}", status_code=204)
async def cancel_move_transcoded_run(run_id: int) -> None:
    """Cancel a running move_transcoded job."""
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


@router.get("/status")
async def get_move_transcoded_status() -> dict[str, Any]:
    """Build information shown in the module header."""
    runs = history.list_runs("move_transcoded", limit=1)
    return {
        "status": "ok",
        "application": "move_transcoded",
        "version": importlib.metadata.version("avior-dedup"),
        "commit": os.getenv("GIT_HASH"),
        "config_path": _config_path(),
        "last_job": runs[0] if runs else None,
    }


@router.get("/plan")
async def get_move_transcoded_plan() -> dict[str, Any]:
    """Current move plan entries with the phase counts."""
    from avior_dedup.move_transcoded.plan import read_plan

    path = _plan_path()
    if not os.path.exists(path):
        return {"entries": [], "transfer": 0, "organize": 0}
    document = read_plan(path)
    return {
        "entries": [entry.__dict__ for entry in document.entries],
        "transfer": sum(entry.phase == "transfer" for entry in document.entries),
        "organize": sum(entry.phase == "organize" for entry in document.entries),
    }


@router.patch("/plan")
async def patch_move_transcoded_plan(changes: dict[str, bool]) -> dict[str, Any]:
    """Enable/disable plan entries; rejects unknown ids (plan changed)."""
    from avior_dedup.move_transcoded.plan import read_plan, write_plan

    path = _plan_path()
    document = read_plan(path)
    entries = {entry.id: entry for entry in document.entries}
    if any(entry_id not in entries for entry_id in changes):
        raise HTTPException(status_code=409, detail="plan changed; rescan before editing")
    for entry_id, enabled in changes.items():
        if not isinstance(enabled, bool):
            raise HTTPException(status_code=422, detail="enabled values must be boolean")
        entries[entry_id].enabled = enabled
    write_plan(document, path)
    return {"updated": len(changes)}


def _editable_plan_path(name: str) -> str:
    if name not in PLAN_FILE_NAMES:
        raise HTTPException(status_code=404, detail="unknown plan file")
    moveplan = _plan_path()
    if name == "moveplan":
        return moveplan
    from avior_dedup.move_transcoded.cleanup import sibling_path

    return sibling_path(moveplan, f"{name}.txt")


@router.get("/plan-files/{name}")
async def read_move_transcoded_plan_file(name: str) -> dict[str, str]:
    """Read one editable plan file (empty content when it does not exist)."""
    path = _editable_plan_path(name)
    if not os.path.exists(path):
        return {"name": name, "content": ""}
    with open(path, encoding="utf-8") as handle:
        return {"name": name, "content": handle.read()}


@router.put("/plan-files/{name}")
async def save_move_transcoded_plan_file(name: str, payload: dict[str, str]) -> dict[str, Any]:
    """Atomically overwrite one editable plan file."""
    path = _editable_plan_path(name)
    content = payload.get("content")
    if not isinstance(content, str):
        raise HTTPException(status_code=422, detail="content must be text")
    directory = os.path.dirname(path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    temporary = os.path.join(directory, f".{os.path.basename(path)}.tmp")
    with open(temporary, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(content)
    os.replace(temporary, path)
    return {"status": "saved", "path": path, "lines": len(content.splitlines())}


@router.get("/undo-history")
async def get_move_transcoded_undo_history() -> dict[str, list[str]]:
    """Undo archives next to the configured undo file, newest first."""
    current = _undo_path()
    directory = os.path.dirname(current) or "."
    try:
        names = sorted(
            (n for n in os.listdir(directory) if re.fullmatch(r"undo_.*\.txt", n)),
            reverse=True,
        )
    except OSError:
        names = []
    files = [os.path.join(directory, n) for n in names]
    if os.path.exists(current):
        files.insert(0, current)
    return {"files": files}


@router.get("/reclassify-report")
async def get_reclassify_report() -> dict[str, Any]:
    """Structured audit report, saved approvals and their staleness."""
    from avior_dedup.move_transcoded import reclassify

    data_dir = _state_dir()
    try:
        report = reclassify.read_report(data_dir)
        approval = reclassify.read_approval(data_dir)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="no audit report yet") from exc
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=422, detail=f"invalid audit data: {exc}") from exc
    stale = bool(
        approval["rows"] and approval.get("report_generated") != report.get("generated")
    )
    return {"report": report, "approval": approval, "stale": stale}


@router.put("/reclassify-approval")
async def put_reclassify_approval(payload: dict[str, Any]) -> dict[str, Any]:
    """Atomically save the approved audit rows (unknown ids are rejected)."""
    from avior_dedup.move_transcoded import reclassify

    data_dir = _state_dir()
    try:
        approval = reclassify.save_approval(data_dir, payload)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="no audit report yet") from exc
    except (OSError, ValueError, TypeError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"status": "saved", "rows": len(approval["rows"])}


@router.get("/reclassify-error-logs")
async def get_reclassify_error_logs() -> dict[str, list[dict[str, Any]]]:
    """Run-tagged error logs that can be inspected and retried."""
    from avior_dedup.move_transcoded import reclassify

    return {"logs": reclassify.list_error_logs(_state_dir())}


@router.get("/reclassify-error-log")
async def get_reclassify_error_log(name: str) -> dict[str, str]:
    """Return one run's error log by its file name (no path traversal)."""
    from avior_dedup.move_transcoded import reclassify

    if not re.fullmatch(
            rf"{re.escape(reclassify.ERROR_LOG_PREFIX)}[A-Za-z0-9_.-]+\.log", name):
        raise HTTPException(status_code=400, detail="invalid error log name")
    path = _state_dir() / name
    try:
        content = path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="error log not found") from exc
    except OSError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"name": name, "content": content}


@router.get("/reclassify-undo")
async def get_reclassify_undo() -> dict[str, list[str]]:
    """Undo history of reclassify applies, newest first."""
    from avior_dedup.move_transcoded.reclassify import UNDO_FILE

    current = str(_state_dir() / UNDO_FILE)
    directory = os.path.dirname(current) or "."
    try:
        names = sorted(
            (name for name in os.listdir(directory)
             if re.fullmatch(r"reclassify_undo.*\.txt", name)),
            reverse=True,
        )
    except OSError:
        names = []
    files = [os.path.join(directory, name) for name in names]
    if os.path.exists(current) and current not in files:
        files.insert(0, current)
    return {"files": files}


def _report(prefix: str, undo_name: str) -> dict[str, Any]:
    from avior_dedup.move_transcoded.cleanup import (
        report_paths,
        sibling_path,
    )

    undo = _undo_path()
    report, summary = report_paths(sibling_path(undo, undo_name), prefix)

    def read(path: str) -> str:
        try:
            with open(path, encoding="utf-8") as handle:
                return handle.read()
        except OSError:
            return ""

    return {
        "report_path": report,
        "summary_path": summary,
        "report": read(report),
        "summary": read(summary),
    }


@router.get("/merge-report")
async def get_move_transcoded_merge_report() -> dict[str, Any]:
    """The last merge run's detailed report and per-group summary table."""
    return _report("merge", "merge_undo.txt")


@router.get("/collapse-report")
async def get_move_transcoded_collapse_report() -> dict[str, Any]:
    """The last episode-dir collapse run's report and summary table."""
    return _report("collapse", "collapse_undo.txt")


@router.get("/single-movie-report")
async def get_move_transcoded_single_movie_report() -> dict[str, Any]:
    """The last single-movie directory consolidation report and summary."""
    return _report("single_movie", "single_movie_undo.txt")


@router.get("/single-movie-dirs")
async def get_move_transcoded_single_movie_dirs(llm: bool = False) -> dict[str, Any]:
    """Single-movie directories with proposed common target names.

    With ``?llm=1`` the algorithmic proposals are additionally reviewed by the
    configured ``LLM_CHAT_MODEL`` (opt-in; see cleanup.py).
    """
    from avior_dedup.move_transcoded.cleanup import single_movie_dir_groups

    cfg = _load_config()
    groups = await asyncio.to_thread(single_movie_dir_groups, cfg, llm_optimize=llm)
    return {"groups": groups}


# ---------------------------------------------------------------------------
# Configuration (<config_dir>/move_transcoded/config.yaml)
# ---------------------------------------------------------------------------

@router.get("/config")
async def get_move_transcoded_config() -> dict[str, Any]:
    """Return the parsed configuration together with the raw YAML."""
    from avior_dedup.move_transcoded.config_api import load_config_document

    path = _config_path()
    try:
        data, raw = load_config_document(path)
    except OSError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"data": data, "yaml": raw}


@router.post("/config/validate")
async def validate_move_transcoded_config(payload: dict[str, str]) -> dict[str, str]:
    """Validate a YAML document without writing it."""
    import yaml

    from avior_dedup.move_transcoded.config_api import validate_config_yaml

    try:
        validate_config_yaml(payload["yaml"], _config_path())
    except (KeyError, ValueError, OSError, yaml.YAMLError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"status": "valid"}


@router.put("/config")
async def put_move_transcoded_config(payload: dict[str, str]) -> dict[str, Any]:
    """Validate and atomically save the YAML configuration."""
    import yaml

    from avior_dedup.move_transcoded.config_api import save_config_yaml

    try:
        cfg = save_config_yaml(_config_path(), payload["yaml"])
    except (KeyError, ValueError, OSError, yaml.YAMLError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"status": "saved", "media_root": cfg.media_root}


# ---------------------------------------------------------------------------
# WebSocket — live output stream
# ---------------------------------------------------------------------------

@router.websocket("/ws/runs/{run_id}")
async def ws_move_transcoded_run(websocket: WebSocket, run_id: int) -> None:
    """Replay persisted output, then stream new lines and the final status."""
    row = history.get_run(run_id)
    if row is None or row["module"] != "move_transcoded":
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
                json.dumps({"type": "status", "state": run.state, "error": run.error})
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
