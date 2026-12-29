"""Shared subprocess run manager for the CLI-backed routers.

scraper, add_rating and move_transcoded all run their CLI as a subprocess,
capture stdout line by line into the shared run history, stream it to
subscribed WebSocket queues, and allow only one active run. The modules
differ only in the argv, extra environment variables, the working directory
and the summary recorded on finish — everything identical lives here.
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any

from fastapi import WebSocket, WebSocketDisconnect

from avior_dedup.server import history

_STATUS_LINE_PREFIX = "__STATUS__"


@dataclass
class SubprocessRun:
    """In-memory state for a running or completed CLI subprocess run."""

    run_id: int
    state: str
    loop: asyncio.AbstractEventLoop
    process: subprocess.Popen | None = None
    error: str | None = None
    cancelled: bool = False
    queues: list[asyncio.Queue] = field(default_factory=list)
    on_status: Callable[[str], None] | None = None
    reserved: SubprocessRunManager | None = None


class SubprocessRunManager:
    """One CLI subprocess run at a time, streamed into history + WebSockets."""

    def __init__(self, module: str) -> None:
        self.module = module
        self.executor = ThreadPoolExecutor(max_workers=1)
        self.runs: dict[int, SubprocessRun] = {}
        self.active_run_id: int | None = None
        self.start_lock = threading.Lock()

    # -- lifecycle -----------------------------------------------------------

    def begin(self, run_id: int, argv: list[str],
              env: dict[str, str] | None = None,
              cwd: str | None = None,
              summary: dict[str, Any] | None = None) -> None:
        """Register the run and dispatch the worker thread.

        Call while holding ``start_lock`` after checking ``active_run_id``;
        must run on the event loop thread (the queue broadcast needs it).
        """
        run = SubprocessRun(run_id=run_id, state="running",
                            loop=asyncio.get_running_loop())
        self.runs[run_id] = run
        self.active_run_id = run_id
        self.executor.submit(self.execute, run_id, argv, env, cwd, summary or {})

    @staticmethod
    def _kill(proc: subprocess.Popen) -> None:
        try:
            proc.kill()
        except ProcessLookupError:
            pass

    def cancel(self, run_id: int) -> None:
        with self.start_lock:
            run = self.runs[run_id]
            # A selected job must not be killed during sidecar publication.
            if run.reserved is not None:
                raise KeyError(run_id)
            if run.state != "running":
                raise RuntimeError("Run is not running")
            if run.cancelled:
                return
            run.cancelled = True
            proc = run.process
        if proc is not None:
            self._kill(proc)

    def execute(self, run_id: int, argv: list[str],
                env: dict[str, str] | None = None,
                cwd: str | None = None,
                summary: dict[str, Any] | None = None) -> None:
        """Run one CLI subprocess in a worker thread and record its outcome."""
        with self.start_lock:
            run = self.runs.get(run_id)
            if run is None:
                return
            cancelled = run.cancelled

        error = None
        state = "cancelled"
        try:
            if not cancelled:
                full_env = {**os.environ, "PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8"}
                if env:
                    full_env.update(env)
                full_env.pop("AVIOR_DEDUP_API_TOKEN", None)
                proc = subprocess.Popen(
                    argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    text=True, encoding="utf-8", errors="replace", bufsize=1,
                    env=full_env, cwd=cwd,
                )
                try:
                    with self.start_lock:
                        run.process = proc
                        cancelled = run.cancelled
                    if cancelled:
                        self._kill(proc)
                    for raw in proc.stdout or ():
                        line = raw.rstrip("\r\n")
                        if not line:
                            continue
                        if line.startswith(_STATUS_LINE_PREFIX):
                            if run.on_status is not None:
                                run.on_status(line[len(_STATUS_LINE_PREFIX):])
                            continue
                        try:
                            history.append_run_log(run_id, line)
                        except Exception:
                            # Telemetry failure does not change the process outcome.
                            pass
                        self.broadcast(run, {"type": "log", "line": line})
                finally:
                    proc.wait()
                state = "completed" if proc.returncode == 0 else "failed"
                if state == "failed":
                    error = f"exit code {proc.returncode}"
                elif run.reserved is not None and summary and not summary["ok"]:
                    state = "failed"
                    error = summary.get("first_error") or "Worker returned no results"
        except Exception as exc:
            state, error = "failed", str(exc)
        finally:
            with self.start_lock:
                if run.cancelled:
                    state, error = "cancelled", None
                run.state, run.error, run.process = state, error, None
            final_summary = dict(summary or {})
            if run.error:
                final_summary["error"] = run.error
            try:
                history.finish_run(run_id, state, final_summary)
            except Exception:
                pass
            self.broadcast(run, {"type": "status", "state": state, "error": run.error})
            with self.start_lock:
                run.on_status = None
                self.active_run_id = None
            if run.reserved is not None:
                with run.reserved.start_lock:
                    run.reserved.active_run_id = None

    # -- streaming -----------------------------------------------------------

    def broadcast(self, run: SubprocessRun, message: dict[str, Any]) -> None:
        """Push one message to every subscribed WebSocket queue."""
        for queue in list(run.queues):
            try:
                run.loop.call_soon_threadsafe(queue.put_nowait, message)
            except RuntimeError:
                # Event loop already closed (server shutdown) – drop the message.
                pass


async def stream_run_websocket(websocket: WebSocket,
                               manager: SubprocessRunManager,
                               run_id: int) -> None:
    """Replay persisted output, then stream new lines and the final status."""
    row = history.get_run(run_id)
    await websocket.accept()
    if row is None or row["module"] != manager.module:
        await websocket.close(code=4004)
        return

    run = manager.runs.get(run_id)
    if run is None or run.state != "running":
        if run is None:
            row = history.get_run(run_id)
            if row is None or row["module"] != manager.module:
                await websocket.close(code=4004)
                return
            state, error = row["status"], (row.get("summary") or {}).get("error")
        else:
            state, error = run.state, run.error
        for line in history.list_run_log(run_id):
            await websocket.send_text(json.dumps({"type": "log", "line": line}))
        await websocket.send_text(
            json.dumps({"type": "status", "state": state, "error": error})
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


def python_argv(module: str, *args: str) -> list[str]:
    """``[sys.executable, -m, module, ...args]`` — the CLI subprocess argv."""
    return [sys.executable, "-m", module, *args]
