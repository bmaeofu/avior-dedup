"""Read-only provider operations for manual selection and automatic episodes."""

from __future__ import annotations

import math
import re
import time
from collections import OrderedDict
from datetime import date
from email.utils import parsedate_to_datetime
from pathlib import Path

import requests
from movie_metadata import config

from ..selection_files import SelectionError
from .title_candidates import build_title_candidates, recovery_titles

_TMDB = 'TMDb'
_OMDB = 'OMDb'
_SOURCES = (_TMDB, _OMDB)
_MISMATCH = 'Die Anbieterdaten stimmen nicht mit der Auswahl überein.'
_CACHE_LIMIT = 512
_MAX_ATTEMPTS = 3
_RETRY_BACKOFF = (1.0, 2.0)
_RETRY_AFTER_CAP = 10.0
_TMDB_PAGE_LIMIT = 500
_TMDB_RESULT_LIMIT = _TMDB_PAGE_LIMIT * 20
_OMDB_PAGE_LIMIT = 100
_OMDB_RESULT_LIMIT = _OMDB_PAGE_LIMIT * 10
_CACHE_MISS = object()


def _text(value) -> str | None:
    if isinstance(value, str) and value.strip() and value.strip().upper() != 'N/A':
        return value.strip()
    return None


def _number(value) -> int | None:
    if type(value) is int and value >= 0:
        return value
    if isinstance(value, str) and re.fullmatch('[0-9]{1,12}', value):
        return int(value)
    return None


def _rating(value) -> float | None:
    if value is not None and re.fullmatch(r'[0-9]+(?:\.[0-9]+)?', str(value)) and float(value) <= 10:
        return float(value)
    return None


def _imdb(value) -> str | None:
    return value if isinstance(value, str) and re.fullmatch('tt[0-9]+', value) else None


def _year(value) -> int | None:
    prefix = (_text(value) or '')[:4]
    return _number(prefix) if len(prefix) == 4 else None


def _omdb_date(data):
    # OMDb sends English month names even on hosts using another locale.
    released = _text(data.get('Released')) or ''
    try:
        day, month, year = released.split()
        months = ('Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec')
        return date(int(year), months.index(month) + 1, int(day)).isoformat()
    except ValueError:
        year = _year(released) or _year(data.get('Year'))
        return str(year) if year else None


def in_range(ctx: dict, kind: str, year: int | None) -> bool:
    """Apply the same inclusive recording-year window in preview and on apply."""
    reference = ctx.get('source_year')
    return kind == 'series' or not reference or not year or abs(year - int(reference)) <= 4


def _records(value):
    return (item for item in value if isinstance(item, dict)) if isinstance(value, list) else ()


def _names(value):
    if isinstance(value, str):
        return [{'name': name} for part in value.split(',') if (name := _text(part))]
    return [{'name': name} for part in _records(value) if (name := _text(part.get('name')))]


def _tmdb_detail(data, kind, ident):
    media_type = 'movie' if kind == 'movie' else 'tv'
    if _number(data.get('id')) != ident or data.get('media_type', media_type) != media_type:
        raise SelectionError(_MISMATCH)
    title = _text(data.get('title' if kind == 'movie' else 'name'))
    external = data.get('external_ids') or {}
    credits = data.get('credits') or {}
    if not isinstance(external, dict) or not isinstance(credits, dict):
        raise SelectionError(_MISMATCH)
    imdb_id = _imdb(external.get('imdb_id'))
    direct = _imdb(data.get('imdb_id'))
    if not title or (direct and imdb_id and direct != imdb_id):
        raise SelectionError(_MISMATCH)
    cast = [{'name': name, 'character': _text(actor.get('character'))}
            for actor in _records(credits.get('cast') or data.get('guest_stars'))
            if (name := _text(actor.get('name')))]
    date_field = {'movie': 'release_date', 'series': 'first_air_date', 'episode': 'air_date'}[kind]
    seasons = {n for s in _records(data.get('seasons')) if (n := _number(s.get('season_number'))) is not None}
    return dict(kind=kind, tmdb_id=ident, imdb_id=imdb_id or direct, title=title,
                original_title=_text(data.get('original_title' if kind == 'movie' else 'original_name')),
                release_date=_text(data.get(date_field)), runtime=_number(data.get('runtime')) or None,
                overview=_text(data.get('overview')), production_countries=_names(data.get('production_countries')),
                genres=_names(data.get('genres')), credits={'cast': cast}, seasons=sorted(seasons),
                season=_number(data.get('season_number')), episode=_number(data.get('episode_number')),
                vote_average=_rating(data.get('vote_average')), vote_count=_number(data.get('vote_count')),
                imdb_rating=None, imdb_votes=None)


def _omdb_detail(data, kind, ident):
    title = _text(data.get('Title'))
    if not title or data.get('imdbID') != ident or data.get('Type') != kind:
        raise SelectionError(_MISMATCH)
    runtime = re.fullmatch(r'(\d+) min', _text(data.get('Runtime')) or '')
    released = _omdb_date(data)
    total = _number(data.get('totalSeasons')) or 0
    return dict(kind=kind, tmdb_id=None, imdb_id=ident, title=title, original_title=None,
                release_date=released or None, runtime=_number(runtime[1]) if runtime else None,
                overview=_text(data.get('Plot')), production_countries=_names(data.get('Country')),
                genres=_names(data.get('Genre')), credits={'cast': _names(data.get('Actors'))},
                seasons=list(range(1, total + 1)) if kind == 'series' and total <= 1000 else [],
                season=_number(data.get('Season')), episode=_number(data.get('Episode')),
                imdb_series_id=_imdb(data.get('seriesID') or data.get('SeriesID')),
                vote_average=None, vote_count=None, imdb_rating=_rating(data.get('imdbRating')),
                imdb_votes=_number((_text(data.get('imdbVotes')) or '').replace(',', '')))


def _configured_sources() -> set[str]:
    configured = set()
    if getattr(config, 'TMDB_API_KEY', None):
        configured.add(_TMDB)
    if getattr(config, 'OMDB_API_KEY', None):
        configured.add(_OMDB)
    return configured


def new_provider_runtime() -> dict:
    """Create the mutable, shared provider state for one dedup job."""
    return {
        'cache': OrderedDict(),
        'blocked': set(),
        'deadline': None,
        'configured': _configured_sources(),
    }


def _runtime(ctx: dict) -> dict:
    runtime = ctx.get('provider_runtime')
    if not isinstance(runtime, dict):
        runtime = new_provider_runtime()
        ctx['provider_runtime'] = runtime
        return runtime
    if not isinstance(runtime.get('cache'), OrderedDict):
        runtime['cache'] = OrderedDict(runtime.get('cache') or {})
    if not isinstance(runtime.get('blocked'), set):
        runtime['blocked'] = set(runtime.get('blocked') or ())
    runtime.setdefault('deadline', None)
    runtime.setdefault('configured', _configured_sources())
    return runtime


def _cancelled(ctx: dict) -> bool:
    callback = ctx.get('cancelled')
    return bool(callback()) if callable(callback) else False


def _remaining(runtime: dict) -> float | None:
    deadline = runtime.get('deadline')
    if deadline is None:
        return None
    return float(deadline) - time.monotonic()


def _deadline_passed(runtime: dict) -> bool:
    remaining = _remaining(runtime)
    return remaining is not None and remaining <= 0


def _wait_within_deadline(delay: float, runtime: dict) -> bool:
    if delay <= 0:
        return not _deadline_passed(runtime)
    remaining = _remaining(runtime)
    if remaining is None:
        time.sleep(delay)
        return True
    if remaining <= 0 or delay >= remaining:
        return False
    time.sleep(delay)
    return not _deadline_passed(runtime)


def _cache_key(source: str, path: str, params: dict) -> tuple:
    normalized = tuple(sorted(
        (str(key), '' if value is None else str(value))
        for key, value in params.items()
        if str(key).casefold() not in ('api_key', 'apikey')
    ))
    return source, path, normalized


def _cache_get(runtime: dict, key):
    cache = runtime['cache']
    if key not in cache:
        return _CACHE_MISS
    value = cache.pop(key)
    cache[key] = value
    return value


def _cache_put(runtime: dict, key, value) -> None:
    cache = runtime['cache']
    if key in cache:
        cache.move_to_end(key)
    cache[key] = value
    while len(cache) > _CACHE_LIMIT:
        cache.popitem(last=False)


def _retry_after(response) -> float | None:
    headers = getattr(response, 'headers', None)
    if not headers:
        return None
    try:
        raw = headers.get('Retry-After') or headers.get('retry-after')
    except (AttributeError, TypeError):
        return None
    if raw is None:
        return None
    text = str(raw).strip()
    try:
        seconds = float(text)
    except ValueError:
        try:
            seconds = parsedate_to_datetime(text).timestamp() - time.time()
        except (TypeError, ValueError, OverflowError):
            return None
    if not math.isfinite(seconds) or seconds < 0:
        return None
    return min(seconds, _RETRY_AFTER_CAP)


def _retryable_status(code) -> bool:
    return code == 429 or (type(code) is int and 500 <= code <= 599)


class _Step:
    """One operation's provider access through the shared job runtime."""

    def __init__(self, ctx, runtime: dict | None = None):
        self.ctx = ctx
        self.runtime = runtime if runtime is not None else _runtime(ctx)
        self.blocked = self.runtime['blocked']
        self.cache = ctx.setdefault('_provider_details', {})

    def warn(self, message):
        warnings = self.ctx.setdefault('warnings', [])
        if message not in warnings:
            warnings.append(message)

    def _interpret(self, source, data):
        if not isinstance(data, dict) or not data or data.get('success') is False:
            return 'invalid', None
        if source == _OMDB and data.get('Response') == 'False':
            error = str(data.get('Error') or '').lower()
            if 'limit' in error or 'quota' in error:
                return 'quota', None
            if 'not found' in error or 'no data' in error or 'not available' in error:
                return 'missing', None
            return 'invalid', None
        return 'ok', data

    def request(self, source, path='', **params):
        """Return (status, data) with status ok/missing/unavailable/deadline/cancelled."""
        runtime = self.runtime
        if _cancelled(self.ctx):
            return 'cancelled', None
        if _deadline_passed(runtime):
            self.warn(f'{source}: Zeitlimit erreicht.')
            return 'deadline', None
        if source in runtime['blocked']:
            return 'unavailable', None
        if source == _TMDB:
            url = f'https://api.themoviedb.org/3/{path}'
            key = config.TMDB_API_KEY
            full_params = dict(params, api_key=key, language='de-DE')
        else:
            url = 'https://www.omdbapi.com/'
            key = config.OMDB_API_KEY
            full_params = dict(params, apikey=key)
        cache_key = _cache_key(source, path, full_params)
        cached = _cache_get(runtime, cache_key)
        if cached is not _CACHE_MISS:
            return ('missing', None) if cached == {} else ('ok', cached)
        if not key:
            self.warn(f'{source}: API-Schlüssel fehlt.')
            runtime['blocked'].add(source)
            return 'unavailable', None

        attempt = 0
        while True:
            attempt += 1
            if _cancelled(self.ctx):
                return 'cancelled', None
            if _deadline_passed(runtime):
                self.warn(f'{source}: Zeitlimit erreicht.')
                return 'deadline', None
            remaining = _remaining(runtime)
            timeout = 10 if remaining is None else min(10.0, max(0.001, remaining))
            response = None
            retryable = False
            retry_after = None
            try:
                response = requests.get(url, params=full_params, timeout=timeout,
                                        allow_redirects=False)
            except requests.Timeout:
                retryable = True
            except (requests.RequestException, OSError):
                # Request exceptions may contain credentials. Never forward their text.
                self.warn(f'{source}: Anfrage fehlgeschlagen.')
                runtime['blocked'].add(source)
                return 'unavailable', None
            except ValueError:
                self.warn(f'{source}: Anfrage fehlgeschlagen.')
                return 'unavailable', None
            else:
                if _deadline_passed(runtime):
                    self.warn(f'{source}: Zeitlimit erreicht.')
                    return 'deadline', None
                code = getattr(response, 'status_code', 200)
                if code == 200:
                    try:
                        data = response.json()
                    except (TypeError, ValueError):
                        self.warn(f'{source}: Anfrage fehlgeschlagen.')
                        return 'unavailable', None
                    outcome, payload = self._interpret(source, data)
                    if outcome == 'ok':
                        _cache_put(runtime, cache_key, payload)
                        return 'ok', payload
                    if outcome == 'missing':
                        _cache_put(runtime, cache_key, {})
                        return 'missing', None
                    if outcome == 'quota':
                        runtime['blocked'].add(source)
                        self.warn(f'{source}: Anfragelimit erreicht.')
                        return 'unavailable', None
                    self.warn(f'{source}: Anfrage fehlgeschlagen.')
                    return 'unavailable', None
                if _retryable_status(code):
                    retryable = True
                    retry_after = _retry_after(response)
                elif code == 404:
                    return 'missing', None
                else:
                    self.warn(f'{source}: Anfrage fehlgeschlagen.')
                    return 'unavailable', None
            if retryable:
                if attempt >= _MAX_ATTEMPTS:
                    runtime['blocked'].add(source)
                    if response is not None and getattr(response, 'status_code', None) == 429:
                        self.warn(f'{source}: Anfragelimit erreicht.')
                    else:
                        self.warn(f'{source}: Anfrage fehlgeschlagen.')
                    return 'unavailable', None
                base = _RETRY_BACKOFF[min(attempt - 1, len(_RETRY_BACKOFF) - 1)]
                delay = min(_RETRY_AFTER_CAP, max(base, retry_after or 0.0))
                if not _wait_within_deadline(delay, runtime):
                    self.warn(f'{source}: Zeitlimit erreicht.')
                    return 'deadline', None
                continue

    def get(self, source, path='', **params):
        status, data = self.request(source, path, **params)
        if status == 'ok':
            return data
        if status == 'missing':
            return {}
        return None

    def detail(self, source, kind, ident, *, parent=None, season=None, episode=None):
        key = source, kind, ident
        if key in self.cache:
            return self.cache[key]
        if source in self.runtime['blocked']:
            return None
        if source == _TMDB:
            path = f'movie/{ident}' if kind == 'movie' else f'tv/{ident}'
            if kind == 'episode':
                path = f'tv/{parent}/season/{season}/episode/{episode}'
            status, data = self.request(source, path, append_to_response='credits,external_ids')
            if status == 'ok' and data and kind == 'episode' and data.get('show_id', parent) != parent:
                raise SelectionError(_MISMATCH)
            detail = _tmdb_detail(data, kind, ident) if status == 'ok' and data else None
        else:
            status, data = self.request(source, i=ident, plot='full')
            detail = _omdb_detail(data, kind, ident) if status == 'ok' and data else None
        if not detail:
            self.warn(f'{source}: Details nicht verfügbar.')
            return None
        self.cache[key] = detail
        return detail

    def resolve(self, kind, tmdb_id, imdb_id, *, series=None, season=None, episode=None, exact=False):
        parent = series['tmdb_id'] if series else None
        imdb_parent = series['imdb_id'] if series else None
        tmdb = omdb = None
        if tmdb_id:
            tmdb = self.detail(_TMDB, kind, tmdb_id, parent=parent, season=season, episode=episode)
            if not tmdb:
                raise SelectionError('TMDb-Details nicht verfügbar.')
            if exact and imdb_id and tmdb['imdb_id'] and tmdb['imdb_id'] != imdb_id:
                raise SelectionError(_MISMATCH)
            if not exact:
                imdb_id = tmdb['imdb_id']
            if series and (tmdb['season'], tmdb['episode']) != (season, episode):
                raise SelectionError(_MISMATCH)
        if imdb_id and (tmdb is None or getattr(config, 'OMDB_API_KEY', None)):
            try:
                omdb = self.detail(_OMDB, kind, imdb_id)
                if omdb and series:
                    if (omdb['season'], omdb['episode']) != (season, episode):
                        raise SelectionError(_MISMATCH)
                    if imdb_parent and omdb['imdb_series_id'] != imdb_parent:
                        raise SelectionError(_MISMATCH)
            except SelectionError:
                if exact or not tmdb:
                    raise
                self.warn(_MISMATCH)
                omdb = imdb_id = None
        if not (tmdb or omdb):
            raise SelectionError('OMDb-Details nicht verfügbar.')
        detail = dict(tmdb or omdb, imdb_id=imdb_id, tmdb_series_id=parent, imdb_series_id=imdb_parent,
                      series_title=series['title'] if series else None)
        if tmdb and omdb:
            for key in ('overview', 'runtime', 'production_countries', 'genres', 'release_date'):
                if not tmdb[key]:
                    detail[key] = omdb[key]
            if not tmdb['credits']['cast']:
                detail['credits'] = omdb['credits']
            detail['seasons'] = sorted(set(tmdb['seasons']).union(omdb['seasons']))
            detail.update(imdb_rating=omdb['imdb_rating'], imdb_votes=omdb['imdb_votes'])
        detail['year'] = _year(detail['release_date'])
        return detail


def _rows(ctx, step, hits, rows, series=None, season=None):
    by_tmdb = {(r['kind'], r['tmdb_id']): r for r in rows if r['tmdb_id']}
    by_imdb = {(r['kind'], r['imdb_id']): r for r in rows if r['imdb_id']}
    for source, kind, hit in hits:
        if _cancelled(ctx):
            break
        tmdb = source == _TMDB
        tid = _number(hit.get('id')) if tmdb else None
        iid = None if tmdb else _imdb(hit.get('imdbID'))
        if not (tid or iid) or (kind, tid) in by_tmdb or (kind, iid) in by_imdb:
            continue
        if not tmdb and hit.get('Type', kind) != kind:
            continue
        episode = None
        if series:
            episode = _number(hit.get('episode_number' if tmdb else 'Episode'))
            if not episode or _number(hit.get('season_number' if tmdb else 'Season', season)) != season:
                continue
            date = hit.get('air_date') if tmdb else _omdb_date(hit)
        else:
            date = hit.get('release_date' if kind == 'movie' else 'first_air_date') if tmdb else hit.get('Year')
        if not in_range(ctx, kind, _year(date)):
            continue
        try:
            detail = step.resolve(kind, tid, iid, series=series, season=season, episode=episode)
        except SelectionError as exc:
            step.warn(str(exc))
            continue
        year = detail['year'] or _year(date)
        if not in_range(ctx, kind, year):
            continue
        if not detail['release_date'] and year:
            detail['release_date'] = str(year)
            detail['year'] = year
        iid = detail['imdb_id']
        previous = by_imdb.get((kind, iid))
        if previous and previous['tmdb_id']:
            continue
        row = {k: detail[k] for k in ('kind', 'title', 'original_title', 'runtime', 'tmdb_id', 'imdb_id',
                                     'tmdb_series_id', 'imdb_series_id', 'series_title', 'season', 'episode', 'seasons')}
        row.update(id=previous['id'] if previous else f'{kind}:{tid or iid}', year=year, plot=detail['overview'],
                   cast=[p['name'] for p in detail['credits']['cast']],
                   countries=[p['name'] for p in detail['production_countries']],
                   score=None, plot_sim_score=None, fit=None, reason=None, assessed=False, detail=detail)
        if previous:
            rows.remove(previous)
        rows.append(row)
        if tid:
            by_tmdb[kind, tid] = row
        if iid:
            by_imdb[kind, iid] = row


_TITLE_SPLIT = re.compile(r'\s+[-–—:]\s+|\s*[|]\s*')


def _title_key(value) -> str:
    return ' '.join(re.findall(r'[^\W_]+', str(value).casefold())) if isinstance(value, str) else ''


def _episode_title_candidates(ctx: dict, series_row: dict) -> list[str]:
    meta = ctx.get('meta') or {}
    series_keys = {
        key for key in (
            _title_key(series_row.get('title')),
            _title_key(series_row.get('original_title')),
            _title_key(meta.get('series')),
        ) if key
    }
    candidates: list[str] = []

    def add(value) -> None:
        key = _title_key(value)
        if key and key not in series_keys and key not in candidates:
            candidates.append(key)

    add(ctx.get('hint_episode_title'))
    add(ctx.get('recording_info'))
    add(meta.get('bracketed_text_from_infoline'))
    add(ctx.get('recording_title'))
    video = ctx.get('video')
    if video is not None:
        stem = Path(str(video)).stem
        for part in _TITLE_SPLIT.split(stem):
            add(part)
        add(stem)
    return candidates


def _title_match_score(episode_title, candidates: list[str]) -> int:
    key = _title_key(episode_title)
    if not key:
        return 0
    words = key.split()
    best = 0
    for candidate in candidates:
        if key == candidate:
            best = max(best, 1000 + len(words))
            continue
        if len(words) < 2 or len(candidate.split()) < 2:
            continue
        if f' {key} ' in f' {candidate} ' or f' {candidate} ' in f' {key} ':
            best = max(best, 500 + min(len(words), len(candidate.split())))
    return best


def _season_source_hits(ctx: dict, step: _Step, series_row: dict, season: int, source: str) -> list:
    ident = series_row.get('tmdb_id' if source == _TMDB else 'imdb_id')
    if not ident:
        return []
    cache = ctx.setdefault('_provider_season_hits', {})
    key = series_row['id'], season, source
    if key in cache:
        return cache[key]
    if source == _TMDB:
        data = step.get(source, f'tv/{ident}/season/{season}')
        season_key, episodes_key = 'season_number', 'episodes'
    else:
        data = step.get(source, i=ident, Season=season)
        season_key, episodes_key = 'Season', 'Episodes'
    hits = []
    if data:
        if _number(data.get(season_key, season)) != season:
            step.warn(_MISMATCH)
        else:
            hits = [(source, 'episode', item) for item in _records(data.get(episodes_key))]
    cache[key] = hits
    return hits


def suggest_episode(ctx: dict, series_row: dict) -> tuple[int, int] | None:
    """Suggest one episode of a selected series from the recording's title."""
    if series_row.get('kind') != 'series':
        return None
    cache = ctx.setdefault('_provider_suggestions', {})
    key = series_row['id']
    if key in cache:
        return cache[key]
    candidates = _episode_title_candidates(ctx, series_row)
    if not candidates:
        cache[key] = None
        return None
    seasons = sorted(
        (season for season in series_row.get('seasons') or [] if type(season) is int),
        key=lambda season: (season == 0, season),
    )
    step = _Step(ctx)
    best = None
    for source, ident in ((_TMDB, series_row.get('tmdb_id')), (_OMDB, series_row.get('imdb_id'))):
        if not ident:
            continue
        for season in seasons:
            if _cancelled(ctx):
                break
            stage = ctx.get('stage')
            if callable(stage):
                stage('search')
            for _, kind, hit in _season_source_hits(ctx, step, series_row, season, source):
                if kind != 'episode':
                    continue
                title = _text(hit.get('name')) if source == _TMDB else _text(hit.get('Title'))
                episode = _number(hit.get('episode_number')) if source == _TMDB else _number(hit.get('Episode'))
                if not episode:
                    continue
                score = _title_match_score(title, candidates)
                if not score:
                    continue
                released = hit.get('air_date') if source == _TMDB else _omdb_date(hit)
                year = _year(released)
                reference = ctx.get('source_year')
                distance = abs(year - int(reference)) if year and reference else 9999
                rank = -score, distance, season, episode
                if best is None or rank < best[0]:
                    best = (rank, season, episode, score, source)
            if best and best[3] >= 1000 and best[4] == source:
                break
        if best and best[3] >= 1000:
            break
    result = (best[1], best[2]) if best and best[3] >= 500 else None
    cache[key] = result
    return result


def _episode_candidate_pairs(ctx: dict, series_row: dict) -> list[tuple[int, int]]:
    """Exact-title candidates across every provider season (fallback only)."""
    if series_row.get('kind') != 'series':
        return []
    candidates = _episode_title_candidates(ctx, series_row)
    if not candidates:
        return []
    seasons = sorted(
        (season for season in series_row.get('seasons') or [] if type(season) is int),
        key=lambda season: (season == 0, season),
    )
    step = _Step(ctx)
    pairs: list[tuple[int, int]] = []
    for source, ident in ((_TMDB, series_row.get('tmdb_id')), (_OMDB, series_row.get('imdb_id'))):
        if not ident:
            continue
        for season in seasons:
            if _cancelled(ctx):
                return pairs
            for _, kind, hit in _season_source_hits(ctx, step, series_row, season, source):
                if kind != 'episode':
                    continue
                title = _text(hit.get('name')) if source == _TMDB else _text(hit.get('Title'))
                episode = _number(hit.get('episode_number')) if source == _TMDB else _number(hit.get('Episode'))
                if not episode or _title_match_score(title, candidates) < 1000:
                    continue
                pair = (season, episode)
                if pair not in pairs:
                    pairs.append(pair)
    return pairs


def _queries(ctx):
    meta = ctx['meta']
    base, variants = build_title_candidates(ctx['video'].stem, meta.get('title'), meta.get('bracketed_text_from_infoline'))
    seen = set()
    groups = []

    def group_for(terms, *, series_only_extra=()):
        group = []
        for kind in ('movie', 'series'):
            titles = [*terms, *(series_only_extra if kind == 'series' else ())]
            for title in titles:
                key = kind, title.casefold()
                if key not in seen:
                    seen.add(key)
                    group.extend((source, kind, title) for source in (_TMDB, _OMDB))
        return group

    groups.append(group_for(base, series_only_extra=(meta['series'],) if meta.get('series') else ()))
    groups.append(group_for(variants))
    # Without sidecars there is no .txt title or series hint. Keep the exact
    # file name first, then fall back to the folder name and broader title
    # variants so a recording can still be matched manually.
    fallback = []
    parent = ctx['video'].parent.name.strip()
    if len(parent) >= 2 and not parent.isdecimal():
        fallback.append(parent)
    for title in recovery_titles([*base, *variants]):
        if title.casefold() not in {item.casefold() for item in fallback}:
            fallback.append(title)
    for title in fallback:
        group = group_for([title])
        if group:
            groups.append(group)
    return groups


def _search_page(step, queries, page):
    hits, more = [], []
    for source, kind, title in queries:
        if _cancelled(step.ctx):
            break
        if source == _TMDB:
            path = 'search/movie' if kind == 'movie' else 'search/tv'
            data = step.get(source, path, query=title, page=page)
            if not data:
                continue
            results = data.get('results')
            last = min(_TMDB_PAGE_LIMIT, _number(data.get('total_pages')) or 1)
        else:
            data = step.get(source, s=title, type=kind, page=page)
            if not data:
                continue
            results = data.get('Search')
            last = min(_OMDB_PAGE_LIMIT, ((_number(data.get('totalResults')) or 0) + 9) // 10)
        if not isinstance(results, list):
            step.warn(f'{source}: Ungültige Suchantwort.')
            continue
        if page < last:
            more.append((source, kind, title))
        hits.extend((source, kind, hit) for hit in _records(results))
    return hits, more


def search_candidates(ctx: dict, page: int) -> list[dict]:
    """Fetch one page per active query; retain rows and assessments across pages."""
    step = _Step(ctx)
    rows = ctx.setdefault('_provider_titles', [])
    if page == 1:
        groups = _queries(ctx)
    else:
        groups = [ctx.get('_provider_more', [])]
    more = []
    for queries in groups:
        if not queries or _cancelled(ctx):
            continue
        stage = ctx.get('stage')
        if callable(stage):
            stage('search')
        hits, pending = _search_page(step, queries, page)
        more.extend(pending)
        if callable(stage):
            stage('details')
        _rows(ctx, step, hits, rows)
        if rows:
            break
    ctx['_provider_more'] = more
    ctx['has_more'] = bool(more)
    return rows


def episode_candidates(ctx: dict, series_row: dict, season: int) -> list[dict]:
    if series_row['kind'] != 'series' or type(season) is not int or season not in series_row['seasons']:
        raise SelectionError('Ungültige Staffel.')
    step = _Step(ctx)
    cache = ctx.setdefault('_provider_episodes', {})
    key = series_row['id'], season
    if key in cache:
        return cache[key]
    stage = ctx.get('stage')
    if callable(stage):
        stage('search')
    hits = []
    for source in (_TMDB, _OMDB):
        hits.extend(_season_source_hits(ctx, step, series_row, season, source))
    if callable(stage):
        stage('details')
    rows = []
    _rows(ctx, step, hits, rows, series_row, season)
    cache[key] = rows
    return rows


def fetch_choice(choice: dict, ctx: dict | None = None) -> dict:
    """Refresh only the confirmed provider identities, optionally reusing a job runtime."""
    kind = choice.get('kind')
    tid, iid = choice.get('tmdb_id'), choice.get('imdb_id')
    parent, imdb_parent = choice.get('tmdb_series_id'), choice.get('imdb_series_id')
    season, episode = choice.get('season'), choice.get('episode')
    if kind not in ('movie', 'episode') or not (tid or iid):
        raise SelectionError(_MISMATCH)
    for ident in (tid, parent):
        if ident is not None and (type(ident) is not int or ident <= 0):
            raise SelectionError(_MISMATCH)
    for ident in (iid, imdb_parent):
        if ident is not None and not _imdb(ident):
            raise SelectionError(_MISMATCH)
    context = ctx if isinstance(ctx, dict) else {}
    step = _Step(context)
    series = None
    if kind == 'episode':
        if (type(season) is not int or season < 0 or type(episode) is not int or episode < 1
                or (tid and not parent) or (not tid and not imdb_parent)):
            raise SelectionError(_MISMATCH)
        series = step.resolve('series', parent, imdb_parent, exact=True)
    elif any(value is not None for value in (parent, imdb_parent, season, episode)):
        raise SelectionError(_MISMATCH)
    return step.resolve(kind, tid, iid, series=series, season=season, episode=episode, exact=True)


# --- Strict automatic episode resolver -------------------------------------


def _resolver_result(ctx: dict, runtime: dict, status: str, reason: str | None, *,
                     series=None, matches=None, choice=None, detail=None,
                     episode_hint=None) -> dict:
    configured = runtime.get('configured') or ()
    checked = [source for source in _SOURCES if source in configured]
    return {
        'status': status,
        'reason': reason,
        'checked': checked,
        'not_checked': [source for source in _SOURCES if source not in checked],
        'series': series,
        'matches': list(matches or ()),
        'choice': choice,
        'detail': detail,
        'episode_hint': episode_hint,
        'warnings': list(ctx.get('warnings') or ()),
    }


def _tmdb_search_pages(step: _Step, term: str):
    hits: list[dict] = []
    page = 1
    expected_pages = expected_total = None
    raw_count = 0
    while True:
        if _cancelled(step.ctx):
            return 'cancelled', []
        status, data = step.request(_TMDB, 'search/tv', query=term, page=page)
        if status == 'deadline':
            return 'deadline', []
        if status == 'cancelled':
            return 'cancelled', []
        if status != 'ok' or not isinstance(data, dict):
            return 'unavailable', []
        results = data.get('results')
        if not isinstance(results, list) or any(not isinstance(item, dict) for item in results):
            return 'unavailable', []
        total_pages = data.get('total_pages')
        if type(total_pages) is not int or total_pages < 0:
            return 'unavailable', []
        page_field = data.get('page')
        if page_field is not None and (type(page_field) is not int or page_field != page):
            return 'unavailable', []
        total_results = data.get('total_results')
        if total_pages == 0:
            if results or (total_results is not None and (type(total_results) is not int or total_results != 0)):
                return 'unavailable', []
            if expected_pages not in (None, 0):
                return 'unavailable', []
            return 'ok', []
        if total_pages > _TMDB_PAGE_LIMIT:
            return 'unavailable', []
        # TMDb reports an empty search as total_results=0 with total_pages=1.
        if type(total_results) is int and total_results == 0:
            if results or total_pages != 1:
                return 'unavailable', []
            if expected_pages not in (None, 0, 1):
                return 'unavailable', []
            return 'ok', []
        if type(total_results) is not int or total_results <= 0:
            return 'unavailable', []
        if total_results > _TMDB_RESULT_LIMIT or total_results > total_pages * 20:
            return 'unavailable', []
        if expected_total is None:
            expected_total, expected_pages = total_results, total_pages
        elif total_results != expected_total or total_pages != expected_pages:
            return 'unavailable', []
        if not results and page < total_pages:
            return 'unavailable', []
        hits.extend(results)
        raw_count += len(results)
        if page >= total_pages:
            if raw_count != expected_total:
                return 'unavailable', []
            return 'ok', hits
        page += 1


def _omdb_search_pages(step: _Step, term: str):
    hits: list[dict] = []
    page = 1
    expected_total = None
    while True:
        if _cancelled(step.ctx):
            return 'cancelled', []
        status, data = step.request(_OMDB, s=term, type='series', page=page)
        if status == 'deadline':
            return 'deadline', []
        if status == 'cancelled':
            return 'cancelled', []
        if status == 'missing':
            return ('ok', []) if page == 1 else ('unavailable', [])
        if status != 'ok' or not isinstance(data, dict):
            return 'unavailable', []
        total = _number(data.get('totalResults'))
        if total is None or total > _OMDB_RESULT_LIMIT:
            return 'unavailable', []
        if expected_total is None:
            expected_total = total
        elif total != expected_total:
            return 'unavailable', []
        if total == 0:
            if page != 1:
                return 'unavailable', []
            results = data.get('Search')
            if results not in (None, []):
                return 'unavailable', []
            return 'ok', []
        results = data.get('Search')
        if not isinstance(results, list) or any(not isinstance(item, dict) for item in results):
            return 'unavailable', []
        pages = (total + 9) // 10
        if pages > _OMDB_PAGE_LIMIT or page > pages:
            return 'unavailable', []
        expected_len = 10 if page < pages else total - (page - 1) * 10
        if len(results) != expected_len:
            return 'unavailable', []
        hits.extend(results)
        if page >= pages:
            return 'ok', hits
        page += 1


def _series_terms(ctx: dict) -> list[str]:
    meta = ctx.get('meta') or {}
    video = ctx.get('video')
    stem = Path(str(video)).stem if video is not None else ''
    base, variants = build_title_candidates(stem, meta.get('title'), meta.get('bracketed_text_from_infoline'))
    terms: list[str] = []
    seen: set[str] = set()
    for value in [*(base or ()), *(variants or ()), meta.get('series')]:
        if not isinstance(value, str):
            continue
        term = value.strip()
        key = term.casefold()
        if term and key not in seen:
            seen.add(key)
            terms.append(term)
    return terms


def _series_result(identity: dict) -> dict:
    detail = identity.get('detail') or {}
    return {
        'id': f"series:{identity.get('tmdb_id') or identity.get('imdb_id')}",
        'kind': 'series',
        'title': identity.get('title'),
        'original_title': identity.get('original_title'),
        'year': identity.get('year'),
        'release_date': identity.get('release_date'),
        'runtime': identity.get('runtime'),
        'plot': identity.get('overview'),
        'overview': identity.get('overview'),
        'countries': [item['name'] for item in identity.get('production_countries') or []],
        'cast': [item['name'] for item in (identity.get('credits') or {}).get('cast') or []],
        'seasons': list(identity.get('seasons') or []),
        'tmdb_id': identity.get('tmdb_id'),
        'imdb_id': identity.get('imdb_id'),
        'tmdb_series_id': identity.get('tmdb_id'),
        'imdb_series_id': identity.get('imdb_id'),
        'source': identity.get('source'),
        'detail': detail,
    }


def _new_series_identity(source: str, detail: dict) -> dict:
    identity = dict(detail)
    identity['by_source'] = {source: detail}
    identity['sources'] = [source]
    identity['source'] = source
    identity['year'] = _year(detail.get('release_date'))
    identity['imdb_id'] = detail.get('imdb_id')
    identity['tmdb_id'] = detail.get('tmdb_id')
    return identity


def _absorb_series_identity(target: dict, source: str, detail: dict) -> None:
    target['by_source'][source] = detail
    target['sources'].append(source)
    target['source'] = '+'.join(target['sources'])
    target['tmdb_id'] = target.get('tmdb_id') or detail.get('tmdb_id')
    target['imdb_id'] = target.get('imdb_id') or detail.get('imdb_id')
    for key in ('overview', 'runtime', 'production_countries', 'genres', 'release_date'):
        if not target.get(key) and detail.get(key):
            target[key] = detail[key]
    if not (target.get('credits') or {}).get('cast') and (detail.get('credits') or {}).get('cast'):
        target['credits'] = detail['credits']
    target['seasons'] = sorted(set(target.get('seasons') or ()).union(detail.get('seasons') or ()))
    target['year'] = _year(target.get('release_date'))
    if source == _TMDB:
        target['title'] = detail.get('title')
        target['original_title'] = detail.get('original_title')
    elif not target.get('title'):
        target['title'] = detail.get('title')
        target['original_title'] = detail.get('original_title')


def _series_title_matches(detail: dict, target: str) -> bool:
    if not target:
        return False
    return (_title_key(detail.get('title')) == target
            or _title_key(detail.get('original_title')) == target)


def _tmdb_series_identity(step: _Step, tid: int, target: str):
    status, data = step.request(_TMDB, f'tv/{tid}', append_to_response='credits,external_ids')
    if status == 'deadline':
        return 'deadline', None
    if status == 'cancelled':
        return 'cancelled', None
    if status != 'ok' or not isinstance(data, dict):
        return 'unavailable', None
    raw_seasons = data.get('seasons')
    if not isinstance(raw_seasons, list) or any(
            not isinstance(item, dict) or type(item.get('season_number')) is not int
            or item.get('season_number') < 0 for item in raw_seasons):
        return 'unavailable', None
    try:
        detail = _tmdb_detail(data, 'series', tid)
    except SelectionError:
        return 'unavailable', None
    if not _series_title_matches(detail, target):
        return 'skip', None
    return 'ok', detail


def _omdb_series_identity(step: _Step, iid: str, target: str):
    status, data = step.request(_OMDB, i=iid, plot='full')
    if status == 'deadline':
        return 'deadline', None
    if status == 'cancelled':
        return 'cancelled', None
    if status != 'ok' or not isinstance(data, dict):
        return 'unavailable', None
    if _number(data.get('totalSeasons')) is None:
        return 'unavailable', None
    try:
        detail = _omdb_detail(data, 'series', iid)
    except SelectionError:
        return 'unavailable', None
    if not _series_title_matches(detail, target):
        return 'skip', None
    return 'ok', detail


def _find_series(step: _Step, terms: list[str], target: str, configured: list[str]):
    hits = {source: [] for source in configured}
    failed = False
    for source in configured:
        for term in terms:
            if _cancelled(step.ctx):
                return 'cancelled', None
            if source == _TMDB:
                outcome, found = _tmdb_search_pages(step, term)
            else:
                outcome, found = _omdb_search_pages(step, term)
            if outcome == 'deadline':
                return 'deadline', None
            if outcome == 'cancelled':
                failed = True
                continue
            if outcome != 'ok':
                failed = True
                continue
            hits[source].extend(found)
    if failed:
        return 'unavailable', None
    tmdb_identities: dict[int, dict] = {}
    omdb_identities: dict[str, dict] = {}
    for source in configured:
        for hit in hits[source]:
            if not isinstance(hit, dict):
                continue
            if source == _TMDB:
                tid = _number(hit.get('id'))
                if not tid or tid in tmdb_identities:
                    continue
                name = _text(hit.get('name'))
                original = _text(hit.get('original_name'))
                if name or original:
                    if target not in {_title_key(name), _title_key(original)}:
                        continue
                outcome, detail = _tmdb_series_identity(step, tid, target)
                if outcome == 'deadline':
                    return 'deadline', None
                if outcome == 'cancelled':
                    return 'cancelled', None
                if outcome == 'unavailable':
                    return 'unavailable', None
                if outcome == 'ok':
                    tmdb_identities[tid] = detail
            else:
                iid = _imdb(hit.get('imdbID'))
                if not iid or iid in omdb_identities:
                    continue
                if hit.get('Type', 'series') != 'series':
                    continue
                title = _text(hit.get('Title'))
                if title and _title_key(title) != target:
                    continue
                outcome, detail = _omdb_series_identity(step, iid, target)
                if outcome == 'deadline':
                    return 'deadline', None
                if outcome == 'cancelled':
                    return 'cancelled', None
                if outcome == 'unavailable':
                    return 'unavailable', None
                if outcome == 'ok':
                    omdb_identities[iid] = detail
    merged = [_new_series_identity(_TMDB, detail) for detail in tmdb_identities.values()]
    for imdb_id, detail in omdb_identities.items():
        match = next((item for item in merged
                      if item.get('imdb_id') and item['imdb_id'] == imdb_id), None)
        if match is None:
            merged.append(_new_series_identity(_OMDB, detail))
        else:
            _absorb_series_identity(match, _OMDB, detail)
    if not merged:
        return 'none', []
    if len(merged) != 1:
        return 'ambiguous', merged
    return 'ok', merged[0]


def _tmdb_season_items(step: _Step, identity: dict, season: int):
    tid = identity.get('tmdb_id')
    if not tid:
        return 'missing_id', []
    source_detail = (identity.get('by_source') or {}).get(_TMDB)
    seasons = source_detail.get('seasons') if source_detail is not None else identity.get('seasons')
    if season not in (seasons or ()):
        return 'ok', []
    status, data = step.request(_TMDB, f'tv/{tid}/season/{season}')
    if status == 'deadline':
        return 'deadline', []
    if status == 'cancelled':
        return 'cancelled', []
    if status == 'missing':
        return 'ok', []
    if status != 'ok' or not isinstance(data, dict):
        return 'unavailable', []
    season_field = data.get('season_number')
    if season_field is not None:
        if type(season_field) is not int or season_field != season:
            return 'conflict', []
    episodes = data.get('episodes')
    if not isinstance(episodes, list):
        return 'unavailable', []
    items = []
    seen = set()
    for item in episodes:
        if not isinstance(item, dict):
            return 'unavailable', []
        episode = item.get('episode_number')
        if type(episode) is not int or episode < 1:
            return 'unavailable', []
        if episode in seen:
            return 'conflict', []
        seen.add(episode)
        name = item.get('name')
        if name is not None and not isinstance(name, str):
            return 'unavailable', []
        items.append({
            'source': _TMDB, 'episode': episode, 'title': _text(name),
            'air_date': _text(item.get('air_date')), 'tmdb_id': _number(item.get('id')),
            'imdb_id': None,
        })
    return 'ok', items


def _omdb_season_items(step: _Step, identity: dict, season: int):
    iid = identity.get('imdb_id')
    if not iid:
        return 'missing_id', []
    source_detail = (identity.get('by_source') or {}).get(_OMDB)
    if source_detail is not None and season > 0:
        total = len(source_detail.get('seasons') or ())
        if season > total:
            return 'ok', []
    status, data = step.request(_OMDB, i=iid, Season=season)
    if status == 'deadline':
        return 'deadline', []
    if status == 'cancelled':
        return 'cancelled', []
    if status == 'missing':
        return 'ok', []
    if status != 'ok' or not isinstance(data, dict):
        return 'unavailable', []
    season_field = data.get('Season')
    if season_field is not None:
        if _number(season_field) != season:
            return 'conflict', []
    episodes = data.get('Episodes')
    if not isinstance(episodes, list):
        return 'unavailable', []
    items = []
    seen = set()
    for item in episodes:
        if not isinstance(item, dict):
            return 'unavailable', []
        episode = _number(item.get('Episode'))
        if episode is None or episode < 1:
            return 'unavailable', []
        if episode in seen:
            return 'conflict', []
        seen.add(episode)
        title = item.get('Title')
        if title is not None and not isinstance(title, str):
            return 'unavailable', []
        items.append({
            'source': _OMDB, 'episode': episode, 'title': _text(title),
            'air_date': _omdb_date(item), 'tmdb_id': None,
            'imdb_id': _imdb(item.get('imdbID')),
        })
    return 'ok', items


def _tmdb_episode_detail(step: _Step, identity: dict, season: int, item: dict):
    tid = identity.get('tmdb_id')
    if not tid:
        return 'unavailable', None
    status, data = step.request(
        _TMDB, f'tv/{tid}/season/{season}/episode/{item["episode"]}',
        append_to_response='credits,external_ids')
    if status == 'deadline':
        return 'deadline', None
    if status == 'cancelled':
        return 'cancelled', None
    if status != 'ok' or not isinstance(data, dict):
        return 'unavailable', None
    if data.get('show_id', tid) != tid:
        return 'conflict', None
    episode_id = _number(data.get('id'))
    if not episode_id:
        return 'unavailable', None
    if item.get('tmdb_id') and item['tmdb_id'] != episode_id:
        return 'conflict', None
    try:
        detail = _tmdb_detail(data, 'episode', episode_id)
    except SelectionError as exc:
        return ('conflict' if str(exc) == _MISMATCH else 'unavailable'), None
    if detail.get('season') != season or detail.get('episode') != item['episode']:
        return 'conflict', None
    return 'ok', detail


def _omdb_episode_detail(step: _Step, identity: dict, season: int, item: dict):
    imdb_id = item.get('imdb_id')
    if not imdb_id:
        return 'unavailable', None
    status, data = step.request(_OMDB, i=imdb_id, plot='full')
    if status == 'deadline':
        return 'deadline', None
    if status == 'cancelled':
        return 'cancelled', None
    if status != 'ok' or not isinstance(data, dict):
        return 'unavailable', None
    try:
        detail = _omdb_detail(data, 'episode', imdb_id)
    except SelectionError as exc:
        return ('conflict' if str(exc) == _MISMATCH else 'unavailable'), None
    if detail.get('season') != season or detail.get('episode') != item['episode']:
        return 'conflict', None
    if not identity.get('imdb_id') or detail.get('imdb_series_id') != identity['imdb_id']:
        return 'conflict', None
    return 'ok', detail


def _episode_match_entry(source: str, identity: dict, season: int, episode: int,
                         title, exact: bool, *, tmdb_id=None, imdb_id=None,
                         sources=None) -> dict:
    names = list(sources) if sources else ([source] if source else [])
    return {
        'season': season,
        'episode': episode,
        'title': title,
        'exact': exact,
        'source': names[0] if names else source,
        'sources': names,
        'tmdb_id': tmdb_id,
        'imdb_id': imdb_id,
        'tmdb_series_id': identity.get('tmdb_id'),
        'imdb_series_id': identity.get('imdb_id'),
    }


def _episode_item_detail(step: _Step, source: str, identity: dict, season: int, item: dict):
    if source == _TMDB:
        return _tmdb_episode_detail(step, identity, season, item)
    return _omdb_episode_detail(step, identity, season, item)


def _match_source_items(step: _Step, source: str, identity: dict, season: int,
                        items: list[dict], candidates: list[str],
                        target_episode: int | None = None):
    titled = [item for item in items if item.get('title') is not None]
    untitled = [item for item in items if item.get('title') is None]
    exact: list[tuple[dict, dict | None]] = []
    partial: list[dict] = []
    outcome_error = None
    for item in titled:
        score = _title_match_score(item['title'], candidates)
        if score >= 1000:
            exact.append((item, None))
        elif score >= 500:
            partial.append(_episode_match_entry(
                source, identity, season, item['episode'], item['title'], False,
                tmdb_id=item.get('tmdb_id'), imdb_id=item.get('imdb_id')))
    if target_episode is None:
        for item in untitled:
            if _cancelled(step.ctx):
                return 'cancelled', [], []
            status, detail = _episode_item_detail(step, source, identity, season, item)
            if status in ('deadline', 'cancelled'):
                return status, [], []
            if status == 'conflict':
                outcome_error = 'conflict'
                continue
            if status != 'ok' or not detail:
                outcome_error = outcome_error or 'unavailable'
                continue
            title = detail.get('title')
            score = _title_match_score(title, candidates)
            if score >= 1000:
                exact.append((
                    {'source': source, 'episode': detail.get('episode') or item['episode'],
                     'title': title, 'air_date': detail.get('release_date'),
                     'tmdb_id': detail.get('tmdb_id'), 'imdb_id': detail.get('imdb_id')},
                    detail))
            elif score >= 500:
                partial.append(_episode_match_entry(
                    source, identity, season, item['episode'], title, False,
                    tmdb_id=detail.get('tmdb_id'), imdb_id=detail.get('imdb_id')))
    if outcome_error and not exact:
        return outcome_error, [], partial
    if len(exact) > 1:
        listing = [_episode_match_entry(
            source, identity, season, item['episode'], item.get('title'), True,
            tmdb_id=item.get('tmdb_id'), imdb_id=item.get('imdb_id')) for item, _ in exact]
        return 'ambiguous', listing, partial
    if exact:
        item, prefetched = exact[0]
        if target_episode is not None and item['episode'] != target_episode:
            return 'conflict', [], partial
        detail = prefetched
        if detail is None:
            status, detail = _episode_item_detail(step, source, identity, season, item)
            if status in ('deadline', 'cancelled', 'conflict', 'unavailable'):
                return status, [], partial
            if not detail:
                return 'unavailable', [], partial
        if _title_match_score(detail.get('title'), candidates) < 1000:
            return 'conflict', [], partial
        if detail.get('season') != season or detail.get('episode') != item['episode']:
            return 'conflict', [], partial
        entry = _episode_match_entry(
            source, identity, season, detail['episode'], detail.get('title'), True,
            tmdb_id=detail.get('tmdb_id'), imdb_id=detail.get('imdb_id'), sources=(source,))
        return 'ok', [(entry, detail)], partial
    if target_episode is not None:
        matched = [item for item in items if item.get('episode') == target_episode]
        if len(matched) > 1:
            return 'conflict', [], partial
        if not matched:
            return 'ok', [], partial
        item = matched[0]
        status, detail = _episode_item_detail(step, source, identity, season, item)
        if status in ('deadline', 'cancelled', 'conflict', 'unavailable'):
            return status, [], partial
        if not detail:
            return 'unavailable', [], partial
        if detail.get('season') != season or detail.get('episode') != target_episode:
            return 'conflict', [], partial
        entry = _episode_match_entry(
            source, identity, season, target_episode, detail.get('title'), True,
            tmdb_id=detail.get('tmdb_id'), imdb_id=detail.get('imdb_id'), sources=(source,))
        return 'ok', [(entry, detail)], partial
    return 'ok', [], partial


def _resolve_episode_flow(ctx: dict, runtime: dict, *, series_name: str,
                          season, episode_hint, checked: list[str]):
    if not isinstance(series_name, str) or not _title_key(series_name):
        return _resolver_result(ctx, runtime, 'none', 'no_title', episode_hint=episode_hint)
    if season is None:
        return _resolver_result(ctx, runtime, 'none', 'season_unknown', episode_hint=episode_hint)
    if type(season) is not int or season < 0:
        raise SelectionError('Ungültige Staffel.')
    if episode_hint is not None and (type(episode_hint) is not int or episode_hint < 1):
        raise SelectionError('Ungültige Folge.')
    if not checked:
        return _resolver_result(ctx, runtime, 'unavailable', 'provider_unavailable',
                                episode_hint=episode_hint)
    if _deadline_passed(runtime):
        return _resolver_result(ctx, runtime, 'unavailable', 'search_timeout',
                                episode_hint=episode_hint)
    target = _title_key(series_name)
    terms = _series_terms(ctx)
    if not terms:
        return _resolver_result(ctx, runtime, 'none', 'no_title', episode_hint=episode_hint)
    placeholder = {'title': series_name, 'original_title': None}
    candidates = _episode_title_candidates(ctx, placeholder)
    if not candidates:
        return _resolver_result(ctx, runtime, 'none', 'no_title', episode_hint=episode_hint)
    step = _Step(ctx, runtime)
    outcome, identity = _find_series(step, terms, target, checked)
    if outcome == 'deadline':
        return _resolver_result(ctx, runtime, 'unavailable', 'search_timeout', episode_hint=episode_hint)
    if outcome == 'cancelled':
        return _resolver_result(ctx, runtime, 'unavailable', 'provider_unavailable', episode_hint=episode_hint)
    if outcome == 'unavailable':
        return _resolver_result(ctx, runtime, 'unavailable', 'provider_unavailable', episode_hint=episode_hint)
    if outcome == 'none':
        return _resolver_result(ctx, runtime, 'none', 'no_series', episode_hint=episode_hint)
    if outcome == 'ambiguous':
        series_matches = []
        for item in identity or ():
            try:
                series_matches.append(_series_result(item))
            except Exception:
                continue
        result = _resolver_result(ctx, runtime, 'ambiguous', 'ambiguous_series',
                                  matches=[], episode_hint=episode_hint)
        result['series_matches'] = series_matches
        return result

    series = _series_result(identity)
    season_outcomes: dict[str, tuple[str, list[dict]]] = {}
    failed = conflict = deadline = False
    for source in checked:
        if source == _TMDB:
            status, items = _tmdb_season_items(step, identity, season)
        else:
            status, items = _omdb_season_items(step, identity, season)
        if status == 'deadline':
            deadline = True
            break
        if status == 'cancelled':
            failed = True
            continue
        if status == 'missing_id':
            failed = True
            continue
        if status == 'unavailable':
            failed = True
            continue
        if status == 'conflict':
            conflict = True
            continue
        season_outcomes[source] = (status, items)
    if deadline:
        return _resolver_result(ctx, runtime, 'unavailable', 'search_timeout',
                                series=series, episode_hint=episode_hint)
    if conflict:
        return _resolver_result(ctx, runtime, 'ambiguous', 'provider_conflict',
                                series=series, matches=[], episode_hint=episode_hint)
    if failed or len(season_outcomes) != len(checked):
        return _resolver_result(ctx, runtime, 'unavailable', 'provider_unavailable',
                                series=series, episode_hint=episode_hint)

    resolved: dict[str, tuple[dict, dict]] = {}
    partial_matches: list[dict] = []
    ambiguous_matches: list[dict] = []
    failed = conflict = deadline = ambiguous = False
    for source in checked:
        _, items = season_outcomes[source]
        status, exact, partial = _match_source_items(step, source, identity, season, items, candidates)
        partial_matches.extend(partial)
        if status == 'deadline':
            deadline = True
            break
        if status == 'cancelled':
            failed = True
            continue
        if status == 'unavailable':
            failed = True
            continue
        if status == 'conflict':
            conflict = True
            continue
        if status == 'ambiguous':
            ambiguous = True
            ambiguous_matches.extend(exact)
            continue
        if exact:
            entry, detail = exact[0]
            resolved[source] = (entry, detail)
    if deadline:
        return _resolver_result(ctx, runtime, 'unavailable', 'search_timeout',
                                series=series, episode_hint=episode_hint)
    if conflict:
        return _resolver_result(ctx, runtime, 'ambiguous', 'provider_conflict',
                                series=series, matches=ambiguous_matches + partial_matches,
                                episode_hint=episode_hint)
    if ambiguous:
        matches = ambiguous_matches + [entry for entry, _ in resolved.values()] + partial_matches
        return _resolver_result(ctx, runtime, 'ambiguous', 'ambiguous_episode',
                                series=series, matches=matches, episode_hint=episode_hint)
    if failed:
        return _resolver_result(ctx, runtime, 'unavailable', 'provider_unavailable',
                                series=series, matches=[entry for entry, _ in resolved.values()],
                                episode_hint=episode_hint)

    events = list(resolved.values())
    numbers = {detail.get('episode') for _, detail in events}
    if len(numbers) > 1:
        return _resolver_result(ctx, runtime, 'ambiguous', 'provider_conflict',
                                series=series,
                                matches=[entry for entry, _ in events] + partial_matches,
                                episode_hint=episode_hint)
    target_episode = None
    if numbers:
        target_episode = next(iter(numbers))
        if type(target_episode) is not int or target_episode < 1:
            return _resolver_result(ctx, runtime, 'ambiguous', 'provider_conflict',
                                    series=series,
                                    matches=[entry for entry, _ in events] + partial_matches,
                                    episode_hint=episode_hint)
        if episode_hint is not None and target_episode != episode_hint:
            return _resolver_result(ctx, runtime, 'ambiguous', 'provider_conflict',
                                    series=series,
                                    matches=[entry for entry, _ in events] + partial_matches,
                                    episode_hint=episode_hint)
    elif episode_hint is not None:
        target_episode = episode_hint
    if target_episode is None:
        return _resolver_result(ctx, runtime, 'none', 'no_episode', series=series,
                                matches=partial_matches, episode_hint=episode_hint)

    unresolved = [source for source in checked if source not in resolved]
    if unresolved:
        failed = conflict = deadline = ambiguous = False
        for source in unresolved:
            _, items = season_outcomes[source]
            status, exact, _partial = _match_source_items(
                step, source, identity, season, items, candidates,
                target_episode=target_episode,
            )
            if status == 'deadline':
                deadline = True
                break
            if status == 'cancelled':
                failed = True
                continue
            if status == 'unavailable':
                failed = True
                continue
            if status == 'conflict':
                conflict = True
                continue
            if status == 'ambiguous':
                ambiguous = True
                ambiguous_matches.extend(exact)
                continue
            if exact:
                resolved[source] = exact[0]
        if deadline:
            return _resolver_result(ctx, runtime, 'unavailable', 'search_timeout',
                                    series=series, episode_hint=episode_hint)
        if conflict:
            return _resolver_result(ctx, runtime, 'ambiguous', 'provider_conflict',
                                    series=series,
                                    matches=[entry for entry, _ in resolved.values()] + partial_matches,
                                    episode_hint=episode_hint)
        if ambiguous:
            matches = ambiguous_matches + [entry for entry, _ in resolved.values()] + partial_matches
            return _resolver_result(ctx, runtime, 'ambiguous', 'ambiguous_episode',
                                    series=series, matches=matches, episode_hint=episode_hint)
        if failed:
            return _resolver_result(ctx, runtime, 'unavailable', 'provider_unavailable',
                                    series=series,
                                    matches=[entry for entry, _ in resolved.values()] + partial_matches,
                                    episode_hint=episode_hint)
        if not resolved:
            return _resolver_result(ctx, runtime, 'none', 'no_episode', series=series,
                                    matches=partial_matches, episode_hint=episode_hint)
        if len(resolved) != len(checked):
            return _resolver_result(ctx, runtime, 'ambiguous', 'provider_conflict',
                                    series=series,
                                    matches=[entry for entry, _ in resolved.values()] + partial_matches,
                                    episode_hint=episode_hint)

    entries = [resolved[source][0] for source in checked if source in resolved]
    details = {source: resolved[source][1] for source in resolved}
    episode_numbers = {detail.get('episode') for detail in details.values()}
    if len(episode_numbers) != 1:
        return _resolver_result(ctx, runtime, 'ambiguous', 'provider_conflict',
                                series=series, matches=entries + partial_matches,
                                episode_hint=episode_hint)
    episode = next(iter(episode_numbers))
    if type(episode) is not int or episode < 1:
        return _resolver_result(ctx, runtime, 'ambiguous', 'provider_conflict',
                                series=series, matches=entries + partial_matches,
                                episode_hint=episode_hint)
    if episode_hint is not None and episode != episode_hint:
        return _resolver_result(ctx, runtime, 'ambiguous', 'provider_conflict',
                                series=series, matches=entries + partial_matches,
                                episode_hint=episode_hint)

    tmdb_detail = details.get(_TMDB)
    omdb_detail = details.get(_OMDB)
    tmdb_id = tmdb_detail.get('tmdb_id') if tmdb_detail else None
    imdb_id = tmdb_detail.get('imdb_id') if tmdb_detail else None
    if omdb_detail:
        omdb_id = omdb_detail.get('imdb_id')
        if imdb_id and omdb_id and imdb_id != omdb_id:
            return _resolver_result(ctx, runtime, 'ambiguous', 'provider_conflict',
                                    series=series, matches=entries + partial_matches,
                                    episode_hint=episode_hint)
        imdb_id = imdb_id or omdb_id
    primary_title = (tmdb_detail or omdb_detail or {}).get('title')
    sources = [source for source in checked if source in resolved]
    merged_match = _episode_match_entry(
        sources[0], identity, season, episode, primary_title, True,
        tmdb_id=tmdb_id, imdb_id=imdb_id, sources=sources)
    matches = [merged_match] + partial_matches
    choice = {
        'kind': 'episode',
        'tmdb_id': tmdb_id,
        'imdb_id': imdb_id,
        'tmdb_series_id': identity.get('tmdb_id'),
        'imdb_series_id': identity.get('imdb_id'),
        'season': season,
        'episode': episode,
        'score': None,
    }
    try:
        detail = fetch_choice(choice, ctx=ctx)
    except SelectionError as exc:
        if _deadline_passed(runtime):
            return _resolver_result(ctx, runtime, 'unavailable', 'search_timeout',
                                    series=series, matches=matches, episode_hint=episode_hint)
        if str(exc) == _MISMATCH:
            return _resolver_result(ctx, runtime, 'ambiguous', 'provider_conflict',
                                    series=series, matches=matches, episode_hint=episode_hint)
        return _resolver_result(ctx, runtime, 'unavailable', 'provider_unavailable',
                                series=series, matches=matches, episode_hint=episode_hint)
    if _deadline_passed(runtime):
        return _resolver_result(ctx, runtime, 'unavailable', 'search_timeout',
                                series=series, matches=matches, episode_hint=episode_hint)
    if detail.get('season') != season or detail.get('episode') != episode:
        return _resolver_result(ctx, runtime, 'ambiguous', 'provider_conflict',
                                series=series, matches=matches, episode_hint=episode_hint)
    if not in_range(ctx, 'episode', detail.get('year')):
        return _resolver_result(ctx, runtime, 'none', 'no_episode', series=series,
                                matches=matches, episode_hint=episode_hint)
    return _resolver_result(ctx, runtime, 'unique', None, series=series, matches=matches,
                            choice=choice, detail=detail, episode_hint=episode_hint)


def _fallback_episode_match(ctx: dict, runtime: dict, *, series_name: str,
                           original: dict, checked: list[str]) -> dict | None:
    """Resolve a failed season hint through exact title candidates in all seasons."""
    series = original.get('series')
    if not isinstance(series, dict):
        return None
    pairs = _episode_candidate_pairs(ctx, series)
    if not pairs:
        return None
    if _deadline_passed(runtime):
        return _resolver_result(ctx, runtime, 'unavailable', 'search_timeout',
                                series=series, episode_hint=original.get('episode_hint'))
    verified: list[dict] = []
    for season, episode in pairs:
        if _deadline_passed(runtime):
            return _resolver_result(ctx, runtime, 'unavailable', 'search_timeout',
                                    series=series, episode_hint=original.get('episode_hint'))
        result = _resolve_episode_flow(
            ctx, runtime, series_name=series_name, season=season,
            episode_hint=episode, checked=checked,
        )
        if result.get('status') == 'unique':
            verified.append(result)
    if not verified:
        return None
    if len(verified) == 1:
        return verified[0]
    # Same-season duplicates remain ambiguous: title/LLM scores cannot prove
    # which of two identically titled episodes the recording contains.
    if len({result['choice']['season'] for result in verified}) == 1:
        return None
    from . import manual_candidates as manual_api

    rows: list[dict] = []
    by_id: dict[str, dict] = {}
    for result in verified:
        choice = result['choice']
        detail = result['detail']
        series_row = result.get('series') or series
        row_id = (f"episode:{choice.get('tmdb_id') or choice.get('imdb_id')}:"
                  f"{choice['season']}:{choice['episode']}")
        row = {
            'id': row_id, 'kind': 'episode',
            'title': detail.get('title') or '',
            'original_title': detail.get('original_title'),
            'tmdb_id': choice.get('tmdb_id'), 'imdb_id': choice.get('imdb_id'),
            'tmdb_series_id': choice.get('tmdb_series_id'),
            'imdb_series_id': choice.get('imdb_series_id'),
            'series_title': detail.get('series_title') or series_row.get('title'),
            'season': choice['season'], 'episode': choice['episode'],
            'year': detail.get('year'), 'runtime': detail.get('runtime'),
            'plot': detail.get('overview'),
            'cast': [item.get('name') for item in (detail.get('credits') or {}).get('cast') or []],
            'countries': [item.get('name') for item in detail.get('production_countries') or []],
            'detail': detail, 'score': None, 'plot_sim_score': None,
            'fit': None, 'reason': None, 'assessed': False,
        }
        rows.append(row)
        by_id[row_id] = result
    try:
        manual_api.rank_candidates(ctx, rows)
        manual_api.assess_candidates(ctx, rows)
    except Exception:
        return None
    def rank_value(row: dict) -> tuple:
        score, fit = row.get('score'), row.get('fit')
        return (
            score is not None, score if isinstance(score, (int, float)) else -1,
            fit is not None, fit if isinstance(fit, (int, float)) else -1,
        )
    rows.sort(key=rank_value, reverse=True)
    if len(rows) > 1 and rank_value(rows[0]) == rank_value(rows[1]):
        return None
    if rank_value(rows[0])[0] is False and rank_value(rows[0])[2] is False:
        return None
    return by_id.get(rows[0]['id'])


def resolve_episode_match(ctx: dict, *, series_name: str, season: int | None,
                          episode_hint: int | None = None) -> dict:
    """Strictly resolve exactly one episode of one series for automatic writing."""
    runtime = _runtime(ctx)
    configured = runtime.get('configured') or ()
    checked = [source for source in _SOURCES if source in configured]
    result = _resolve_episode_flow(
        ctx, runtime, series_name=series_name, season=season,
        episode_hint=episode_hint, checked=checked,
    )
    if (result.get('reason') in ('no_episode', 'ambiguous_episode')
            and result.get('series')):
        fallback = _fallback_episode_match(
            ctx, runtime, series_name=series_name, original=result, checked=checked,
        )
        if fallback is not None:
            return fallback
    return result
