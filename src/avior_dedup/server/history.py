"""Persistent run history for dedup and searchmove jobs (SQLite in /config).

Stores every started run together with its full parameters so it can be
repeated later with the same parameters (only the mode is re-selectable).
"""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

from avior_dedup import config

_SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    module TEXT NOT NULL,
    mode TEXT NOT NULL,
    params TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'running',
    created_at TEXT NOT NULL,
    finished_at TEXT,
    summary TEXT
);
CREATE INDEX IF NOT EXISTS idx_runs_module ON runs (module, id DESC);

CREATE TABLE IF NOT EXISTS run_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL,
    line TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_run_log_run ON run_log (run_id, id);
"""


def _db_path() -> Path:
    return config.config_dir() / "run_history.sqlite"


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


_schema_lock = threading.Lock()
_schema_initialized = False


def _connect() -> sqlite3.Connection:
    """Open a connection with a lock-wait budget; no schema work here.

    The schema is created exactly once (``init_db`` at startup, or lazily on
    first use) — running ``executescript`` on every call made each log append
    re-execute DDL under the write lock.
    """
    global _schema_initialized
    conn = sqlite3.connect(str(_db_path()), timeout=5.0)
    conn.row_factory = sqlite3.Row
    # wait up to 5 s for a concurrent writer instead of failing immediately
    conn.execute("PRAGMA busy_timeout = 5000")
    if not _schema_initialized:
        with _schema_lock:
            if not _schema_initialized:
                conn.executescript(_SCHEMA)
                _schema_initialized = True
    return conn


def init_db() -> None:
    """Create the schema once at startup, enable WAL, and mark orphaned
    'running' runs as failed.

    The runner state lives only in memory, so any run still marked 'running'
    at server start belongs to a process that is gone.
    """
    global _schema_initialized
    with _connect() as conn:
        try:
            conn.execute("PRAGMA journal_mode = WAL")
        except sqlite3.Error:
            # WAL is unavailable on some filesystems; keep the default journal
            pass
        _schema_initialized = True
        conn.execute(
            "UPDATE runs SET status='failed', finished_at=? WHERE status='running'",
            (_now(),),
        )


def record_run(module: str, mode: str, params: dict[str, Any]) -> int:
    """Insert a new run and return its id."""
    with _connect() as conn:
        cur = conn.execute(
            "INSERT INTO runs (module, mode, params, status, created_at) VALUES (?, ?, ?, 'running', ?)",
            (module, mode, json.dumps(params, ensure_ascii=False), _now()),
        )
        return int(cur.lastrowid)


def finish_run(run_id: int, status: str, summary: dict[str, Any] | None = None) -> None:
    """Mark a run as finished with a final status and optional summary."""
    with _connect() as conn:
        conn.execute(
            "UPDATE runs SET status=?, finished_at=?, summary=? WHERE id=?",
            (
                status,
                _now(),
                json.dumps(summary, ensure_ascii=False) if summary is not None else None,
                run_id,
            ),
        )


def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "module": row["module"],
        "mode": row["mode"],
        "params": json.loads(row["params"]) if row["params"] else {},
        "status": row["status"],
        "created_at": row["created_at"],
        "finished_at": row["finished_at"],
        "summary": json.loads(row["summary"]) if row["summary"] else None,
    }


def list_runs(module: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
    """Return runs newest-first, optionally filtered by module."""
    with _connect() as conn:
        if module:
            rows = conn.execute(
                "SELECT * FROM runs WHERE module = ? ORDER BY id DESC LIMIT ?",
                (module, limit),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM runs ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
    return [_row_to_dict(r) for r in rows]


def get_run(run_id: int) -> dict[str, Any] | None:
    """Return a single run by id, or None."""
    with _connect() as conn:
        row = conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
    return _row_to_dict(row) if row is not None else None


def delete_run(run_id: int) -> bool:
    """Delete a single run and its log lines. Returns True when a row was removed."""
    with _connect() as conn:
        cur = conn.execute("DELETE FROM runs WHERE id = ?", (run_id,))
        removed = cur.rowcount > 0
        if removed:
            conn.execute("DELETE FROM run_log WHERE run_id = ?", (run_id,))
        return removed


def clear_runs(module: str | None = None) -> int:
    """Delete finished runs (all, or only the given module) and their log lines.

    Active runs stay: their job still writes log lines and a final summary.
    """
    condition = "status != 'running'"
    args: tuple[str, ...] = ()
    if module:
        condition += " AND module = ?"
        args = (module,)
    with _connect() as conn:
        # take the write lock first so no run can finish between the statements
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            f"DELETE FROM run_log WHERE run_id IN (SELECT id FROM runs WHERE {condition})", args
        )
        cur = conn.execute(f"DELETE FROM runs WHERE {condition}", args)
        return int(cur.rowcount)


# ---------------------------------------------------------------------------
# Run log (captured subprocess output, used by add_rating)
# ---------------------------------------------------------------------------

def update_params(run_id: int, params: dict[str, Any]) -> None:
    """Rewrite the stored parameters of a run."""
    with _connect() as conn:
        conn.execute(
            "UPDATE runs SET params = ? WHERE id = ?",
            (json.dumps(params, ensure_ascii=False), run_id),
        )


def append_run_log(run_id: int, line: str) -> None:
    """Append one output line for a run."""
    with _connect() as conn:
        conn.execute(
            "INSERT INTO run_log (run_id, line, created_at) VALUES (?, ?, ?)",
            (run_id, line, _now()),
        )


def list_run_log(run_id: int) -> list[str]:
    """Return the captured output lines of a run in insertion order."""
    with _connect() as conn:
        rows = conn.execute(
            "SELECT line FROM run_log WHERE run_id = ? ORDER BY id", (run_id,)
        ).fetchall()
    return [r["line"] for r in rows]


def list_result_lines(module: str, patterns: list[str]) -> list[dict[str, Any]]:
    """Return one module's result lines, newest run first."""
    if not patterns:
        return []
    where = " OR ".join("l.line LIKE ?" for _ in patterns)
    with _connect() as conn:
        rows = conn.execute(
            "SELECT l.run_id, l.line FROM runs r JOIN run_log l ON l.run_id = r.id "
            f"WHERE r.module = ? AND ({where}) ORDER BY l.run_id DESC, l.id ASC",
            [module, *(f"%{pattern}%" for pattern in patterns)],
        ).fetchall()
    return [{"run_id": r["run_id"], "line": r["line"]} for r in rows]



