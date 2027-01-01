"""Durable storage for automatic episode-prefill jobs."""

from __future__ import annotations

import hashlib
import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from avior_dedup import config
from avior_dedup.server.atomic import atomic_write_text

_lock = threading.RLock()
_cache: dict[tuple[str, str], dict[str, Any]] = {}


def _cache_key(client_job_id: str) -> tuple[str, str]:
    return str(job_directory()), client_job_id


def job_directory() -> Path:
    configured = os.environ.get("AVIOR_DEDUP_JOB_DIR", "").strip()
    directory = Path(configured) if configured else config.config_dir() / "episode-prefill-jobs"
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def canonical_payload(payload: dict[str, Any]) -> tuple[str, str]:
    normalized = json.loads(json.dumps(payload, ensure_ascii=False, sort_keys=True))
    text = json.dumps(normalized, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return normalized, hashlib.sha256(text.encode("utf-8")).hexdigest()


def _path(client_job_id: str) -> Path:
    return job_directory() / f"{client_job_id}.json"


def _stamp() -> str:
    return datetime.now(timezone.utc).isoformat()


def load(client_job_id: str) -> dict[str, Any] | None:
    with _lock:
        cached = _cache.get(_cache_key(client_job_id))
        if cached is not None:
            return cached
        try:
            raw = _path(client_job_id).read_text(encoding="utf-8")
            data = json.loads(raw)
        except (OSError, ValueError):
            return None
        if isinstance(data, dict):
            _cache[_cache_key(client_job_id)] = data
            return data
        return None


def save(job: dict[str, Any]) -> None:
    with _lock:
        _cache[_cache_key(job["client_job_id"])] = job
        atomic_write_text(str(_path(job["client_job_id"])), json.dumps(job, ensure_ascii=False))


def new_job(payload: dict[str, Any], payload_hash: str) -> dict[str, Any]:
    normalized, digest = canonical_payload(payload)
    paths = list(normalized.get("paths") or [])
    return {
        "client_job_id": normalized["client_job_id"],
        "series_name": normalized.get("series_name"),
        "timeout_seconds": normalized.get("timeout_seconds"),
        "paths": paths,
        "hints": normalized.get("hints") or {},
        "payload_hash": payload_hash or digest,
        "running": True,
        "cancelled": False,
        "cancel_requested": False,
        "total": len(paths),
        "done": 0,
        "ok": 0,
        "skipped": 0,
        "failed": 0,
        "current": None,
        "error": None,
        "results": [],
        "created_at": _stamp(),
        "started_at": _stamp(),
        "finished_at": None,
    }


def update_result(job: dict[str, Any], result: dict[str, Any]) -> None:
    if len(job["results"]) >= job["total"]:
        return
    job["results"].append(result)
    status = result.get("status")
    if status == "applied":
        job["ok"] += 1
    elif status == "skipped":
        job["skipped"] += 1
    else:
        job["failed"] += 1
    job["done"] = len(job["results"])
    job["current"] = None
    save(job)


def finish(job: dict[str, Any], error: str | None = None) -> None:
    job["running"] = False
    job["current"] = None
    if error is not None:
        job["error"] = error
    job["finished_at"] = _stamp()
    save(job)


def mark_interrupted(job: dict[str, Any]) -> None:
    if job.get("running"):
        job["running"] = False
        job["current"] = None
        job["error"] = "Dedup restarted before the job finished; outcome is unresolved"
        job["finished_at"] = _stamp()
        save(job)


def public_status(job: dict[str, Any]) -> dict[str, Any]:
    pending = []
    for result in job.get("results") or []:
        for work in result.get("afterworks") or []:
            if work.get("status") in ("pending", "conflict"):
                pending.append({"path": result.get("path"), **work})
    return {
        "client_job_id": job["client_job_id"],
        "running": bool(job.get("running")),
        "cancelled": bool(job.get("cancelled")),
        "total": int(job.get("total") or 0),
        "done": int(job.get("done") or 0),
        "ok": int(job.get("ok") or 0),
        "skipped": int(job.get("skipped") or 0),
        "failed": int(job.get("failed") or 0),
        "current": job.get("current"),
        "error": job.get("error"),
        "results": list(job.get("results") or []),
        "pending_afterworks": pending,
    }
