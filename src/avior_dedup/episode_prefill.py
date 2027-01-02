"""Automatic episode-prefill worker used by the durable Dedup job API."""

from __future__ import annotations

import re
import shutil
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Callable

from movie_metadata.config import RunConfig

from .nfo_lock import NfoLockError, recording_lock
from .scraper.manual_nfo import (
    NfoPreserveError,
    manual_identity,
    merge_manual_nfo,
    write_episode_prefill_nfo,
)
from .selection_files import SelectionError, _regular

_MARKER = '.scrapefail'
_SXXEXX = re.compile(r'(?i)(?:^|[^a-z0-9])s(\d{1,2})[\s._-]*e(\d{1,3})(?:[^a-z0-9]|$)')
_NXN = re.compile(r'(?i)(?:^|[^0-9])(\d{1,2})x(\d{1,3})(?:[^0-9]|$)')
_STAFFEL = re.compile(r'(?i)staffel\s*(\d+).*?folge\s*(\d+)')
_SKIPPED_REASONS = {
    'identity_present', 'no_title', 'season_unknown', 'no_series', 'ambiguous_series',
    'no_episode', 'ambiguous_episode', 'provider_conflict', 'nfo_not_preservable',
}


class _SearchTimeout(Exception):
    pass


class _Cancelled(Exception):
    pass


def _rating_config() -> RunConfig:
    return RunConfig(use_plot_similarity=False, write_plot_comparison_data=False, print_score=False)


def _nfo_bytes(video: Path) -> bytes | None:
    nfo = video.with_suffix('.nfo')
    return nfo.read_bytes() if _regular(nfo) else None


def _parse_identity(data: bytes) -> tuple[bool, bool]:
    """Return (parseable, valid_episode_identity)."""
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        return False, False
    try:
        identity = manual_identity(root)
    except SelectionError:
        return True, False
    return True, identity.get('kind') == 'episode'


def _filename_hint(video: Path, meta: dict) -> tuple[int | None, int | None]:
    season = meta.get('season')
    episode = meta.get('episode')
    season = season if type(season) is int and season >= 0 else None
    episode = episode if type(episode) is int and episode >= 1 else None
    stem = video.stem
    for pattern in (_SXXEXX, _NXN, _STAFFEL):
        match = pattern.search(stem)
        if match:
            first, second = int(match.group(1)), int(match.group(2))
            season = season if season is not None else first
            episode = episode if episode is not None else second
            break
    return season, episode


def _result(path: Path, status: str, reason: str | None = None,
            afterworks: list[dict[str, Any]] | None = None,
            warnings: list[str] | None = None) -> dict[str, Any]:
    return {
        'path': str(path),
        'status': status,
        'reason': reason,
        'ok': status == 'applied',
        'afterworks': afterworks or [],
        'warnings': list(warnings or ()),
    }


def _fail_reason(reason: str | None) -> tuple[str, str]:
    if reason == 'search_timeout':
        return 'failed', 'search_timeout'
    if reason in _SKIPPED_REASONS:
        return 'skipped', reason
    return 'failed', reason or 'provider_unavailable'


def _write_nfo(video: Path, original: bytes | None, choice: dict, detail: dict,
               deadline: float, ctx: dict) -> list[dict[str, Any]]:
    from .scraper.manual_candidates import recording_context

    nfo = video.with_suffix('.nfo')
    marker = video.with_suffix(_MARKER)
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise _SearchTimeout
    try:
        with recording_lock(video, timeout=remaining):
            if time.monotonic() >= deadline:
                raise _SearchTimeout
            try:
                now_ctx = recording_context(video, require_nfo=False)
            except SelectionError as exc:
                raise SelectionError('recording_changed') from exc
            if now_ctx.get('fingerprint') != ctx.get('fingerprint'):
                raise SelectionError('recording_changed')
            if _nfo_bytes(video) != original:
                raise SelectionError('recording_changed')
            marker_before = marker.read_bytes() if _regular(marker) else None
            with TemporaryDirectory(dir=video.parent, prefix='.episode-prefill-') as tmp:
                staged = Path(tmp) / nfo.name
                if original is None:
                    write_episode_prefill_nfo(staged, choice, detail, _rating_config())
                else:
                    merge_manual_nfo(staged, original, choice, detail, _rating_config())
                if time.monotonic() >= deadline:
                    raise _SearchTimeout
                if original is not None:
                    shutil.copymode(nfo, staged)
                staged.replace(nfo)
            afterworks: list[dict[str, Any]] = []
            if marker_before is not None:
                try:
                    if _regular(marker) and marker.read_bytes() == marker_before:
                        marker.unlink()
                        afterworks.append({'kind': 'marker', 'path': str(marker), 'status': 'done'})
                    else:
                        afterworks.append({'kind': 'marker', 'path': str(marker), 'status': 'conflict'})
                except OSError as exc:
                    afterworks.append({
                        'kind': 'marker', 'path': str(marker), 'status': 'pending',
                        'error': str(exc),
                    })
            return afterworks
    except NfoLockError:
        raise
    except NfoPreserveError:
        raise
    except SelectionError:
        raise
    except OSError as exc:
        raise SelectionError('write_failed') from exc


def process_episode(video: Path, *, series_name: str, season: int | None,
                    episode_hint: int | None, timeout_seconds: int,
                    runtime: dict[str, Any],
                    cancel_requested: Callable[[], bool] | None = None) -> dict[str, Any]:
    """Process one episode; provider/runtime state is shared by the job."""
    from .scraper import manual_candidates as api
    from .scraper.manual_providers import in_range

    started = time.monotonic()
    deadline = started + float(timeout_seconds)
    runtime['deadline'] = deadline
    cancelled = cancel_requested or (lambda: False)

    def check_cancelled() -> None:
        if cancelled():
            raise _Cancelled

    path = video
    check_cancelled()
    if not video.exists():
        return _result(path, 'skipped', 'missing_file')
    try:
        ctx = api.recording_context(video, require_nfo=False)
    except SelectionError as exc:
        if 'no .nfo' in str(exc):
            return _result(path, 'skipped', 'missing_file')
        return _result(path, 'failed', 'write_failed')
    ctx['provider_runtime'] = runtime
    ctx['deadline'] = deadline
    ctx['cancelled'] = cancelled
    ctx['stage'] = lambda _name: None
    try:
        original = _nfo_bytes(video)
    except SelectionError:
        return _result(path, 'skipped', 'nfo_not_preservable')
    if original is not None:
        parseable, valid = _parse_identity(original)
        if not parseable:
            return _result(path, 'skipped', 'nfo_not_preservable')
        if valid:
            return _result(path, 'skipped', 'identity_present')
    hint_season, hint_episode = _filename_hint(video, ctx.get('meta') or {})
    if season is not None:
        hint_season = season
    if episode_hint is not None:
        hint_episode = episode_hint
    if hint_season is None or not isinstance(hint_season, int) or hint_season < 0:
        return _result(path, 'skipped', 'season_unknown')
    if time.monotonic() >= deadline:
        return _result(path, 'failed', 'search_timeout')
    try:
        resolved = api.resolve_episode_match(
            ctx, series_name=series_name, season=hint_season, episode_hint=hint_episode,
        )
    except SelectionError:
        check_cancelled()
        warnings = list(ctx.get('warnings') or ())
        if time.monotonic() >= deadline:
            return _result(path, 'failed', 'search_timeout', warnings=warnings)
        return _result(path, 'failed', 'provider_unavailable', warnings=warnings)
    check_cancelled()
    status = resolved.get('status')
    warnings = list(resolved.get('warnings') or ctx.get('warnings') or ())
    if status != 'unique':
        if status == 'unavailable':
            return _result(path, 'failed', resolved.get('reason') or 'provider_unavailable',
                           warnings=warnings)
        return _result(path, 'skipped', resolved.get('reason') or 'no_episode', warnings=warnings)
    choice = dict(resolved.get('choice') or {})
    detail = resolved.get('detail') or {}
    if not in_range(ctx, 'episode', detail.get('year')):
        return _result(path, 'skipped', 'no_episode', warnings=warnings)
    choice['fingerprint'] = ctx.get('fingerprint')
    if time.monotonic() >= deadline:
        return _result(path, 'failed', 'search_timeout')
    check_cancelled()
    try:
        afterworks = _write_nfo(video, original, choice, detail, deadline, ctx)
    except _SearchTimeout:
        return _result(path, 'failed', 'search_timeout')
    except NfoLockError as exc:
        if time.monotonic() >= deadline or 'timeout' in str(exc).casefold():
            return _result(path, 'failed', 'search_timeout')
        return _result(path, 'failed', 'write_failed')
    except NfoPreserveError:
        return _result(path, 'skipped', 'nfo_not_preservable')
    except SelectionError as exc:
        message = str(exc)
        if message == 'recording_changed':
            return _result(path, 'failed', 'recording_changed')
        return _result(path, 'failed', 'write_failed')
    return _result(path, 'applied', None, afterworks)


def run_episode_prefill_job(payload: dict[str, Any], *,
                            progress: Callable[[dict[str, Any]], None] | None = None,
                            cancel_requested: Callable[[], bool] | None = None) -> list[dict[str, Any]]:
    """Run a series episode-prefill job serially, preserving per-episode results."""
    from .scraper.manual_providers import new_provider_runtime

    runtime = new_provider_runtime()
    series_name = str(payload.get('series_name') or '')
    timeout_seconds = int(payload.get('timeout_seconds'))
    hints = payload.get('hints') or {}
    results: list[dict[str, Any]] = []
    for raw in payload.get('paths') or []:
        if cancel_requested is not None and cancel_requested():
            break
        video = Path(raw)
        if progress is not None:
            progress({'current': str(video)})
        hint = hints.get(raw) if isinstance(hints, dict) else None
        season = hint.get('season') if isinstance(hint, dict) else None
        episode_hint = hint.get('episode') if isinstance(hint, dict) else None
        try:
            result = process_episode(
                video, series_name=series_name, season=season, episode_hint=episode_hint,
                timeout_seconds=timeout_seconds, runtime=runtime,
                cancel_requested=cancel_requested,
            )
        except _Cancelled:
            break
        if cancel_requested is not None and cancel_requested():
            break
        results.append(result)
        if progress is not None:
            progress({'result': result})
    return results
