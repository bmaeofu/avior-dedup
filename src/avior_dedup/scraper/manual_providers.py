"""Read-only provider operations for manual selection. Never search by title on apply."""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path

import requests
from movie_metadata import config

from ..selection_files import SelectionError
from .title_candidates import build_title_candidates

_TMDB = 'TMDb'
_OMDB = 'OMDb'
_MISMATCH = 'Die Anbieterdaten stimmen nicht mit der Auswahl überein.'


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


class _Step:
    """One operation's rate limits; only data caches live across operations."""

    def __init__(self, ctx):
        self.ctx = ctx
        self.blocked = set()
        self.cache = ctx.setdefault('_provider_details', {})

    def warn(self, message):
        warnings = self.ctx.setdefault('warnings', [])
        if message not in warnings:
            warnings.append(message)

    def get(self, source, path='', **params):
        if source in self.blocked or self.ctx.get('cancelled', lambda: False)():
            return None
        if source == _TMDB:
            url = f'https://api.themoviedb.org/3/{path}'
            key = config.TMDB_API_KEY
            params.update(api_key=key, language='de-DE')
        else:
            url = 'https://www.omdbapi.com/'
            key = config.OMDB_API_KEY
            params.update(apikey=key)
        if not key:
            self.warn(f'{source}: API-Schlüssel fehlt.')
            self.blocked.add(source)
            return None
        try:
            response = requests.get(url, params=params, timeout=10, allow_redirects=False)
            if response.status_code == 429:
                self.blocked.add(source)
            elif response.status_code == 200:
                data = response.json()
                if isinstance(data, dict) and data and data.get('success') is not False:
                    if data.get('Response') != 'False':
                        return data
                    error = str(data.get('Error')).lower()
                    if 'not found' in error:
                        return {}
                    if 'limit' in error or 'quota' in error:
                        self.blocked.add(source)
        except (requests.RequestException, ValueError):
            # Requests exceptions may contain credentials. Never forward their text.
            pass
        self.warn(f'{source}: Anfragelimit erreicht.' if source in self.blocked else f'{source}: Anfrage fehlgeschlagen.')
        return None

    def detail(self, source, kind, ident, *, parent=None, season=None, episode=None):
        key = source, kind, ident
        if key not in self.cache:
            if source in self.blocked:
                return None
            if source == _TMDB:
                path = f'movie/{ident}' if kind == 'movie' else f'tv/{ident}'
                if kind == 'episode':
                    path = f'tv/{parent}/season/{season}/episode/{episode}'
                data = self.get(source, path, append_to_response='credits,external_ids')
                if data and kind == 'episode' and data.get('show_id', parent) != parent:
                    raise SelectionError(_MISMATCH)
                detail = _tmdb_detail(data, kind, ident) if data else None
            else:
                data = self.get(source, i=ident, plot='full')
                detail = _omdb_detail(data, kind, ident) if data else None
            if not detail:
                self.warn(f'{source}: Details nicht verfügbar.')
            self.cache[key] = detail
        return self.cache[key]

    def resolve(self, kind, tmdb_id, imdb_id, *, series=None, season=None, episode=None, exact=False):
        parent = series['tmdb_id'] if series else None
        imdb_parent = series['imdb_id'] if series else None
        tmdb = omdb = None
        if tmdb_id:
            tmdb = self.detail(_TMDB, kind, tmdb_id, parent=parent, season=season, episode=episode)
            if not tmdb:
                raise SelectionError('TMDb-Details nicht verfügbar.')
            if exact and imdb_id and tmdb['imdb_id'] != imdb_id:
                raise SelectionError(_MISMATCH)
            if not exact:
                imdb_id = tmdb['imdb_id']
            if series and (tmdb['season'], tmdb['episode']) != (season, episode):
                raise SelectionError(_MISMATCH)
        if imdb_id:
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
        if ctx['cancelled']():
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
            if ctx.get('cancelled', lambda: False)():
                break
            ctx['stage']('search')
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


def _queries(ctx):
    meta = ctx['meta']
    base, variants = build_title_candidates(ctx['video'].stem, meta.get('title'), meta.get('bracketed_text_from_infoline'))
    seen = set()
    groups = []
    for terms in (base, variants):
        group = []
        for kind in ('movie', 'series'):
            titles = terms
            if terms is base and kind == 'series' and meta.get('series'):
                titles = [*terms, meta['series']]
            for title in titles:
                key = kind, title.casefold()
                if key not in seen:
                    seen.add(key)
                    group.extend((source, kind, title) for source in (_TMDB, _OMDB))
        groups.append(group)
    return groups


def _search_page(step, queries, page):
    hits, more = [], []
    for source, kind, title in queries:
        if step.ctx['cancelled']():
            break
        if source == _TMDB:
            path = 'search/movie' if kind == 'movie' else 'search/tv'
            data = step.get(source, path, query=title, page=page)
            if not data:
                continue
            results = data.get('results')
            last = min(500, _number(data.get('total_pages')) or 1)
        else:
            data = step.get(source, s=title, type=kind, page=page)
            if not data:
                continue
            results = data.get('Search')
            last = min(100, ((_number(data.get('totalResults')) or 0) + 9) // 10)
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
        if not queries or ctx['cancelled']():
            continue
        ctx['stage']('search')
        hits, pending = _search_page(step, queries, page)
        more.extend(pending)
        ctx['stage']('details')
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
    ctx['stage']('search')
    hits = []
    for source in (_TMDB, _OMDB):
        hits.extend(_season_source_hits(ctx, step, series_row, season, source))
    ctx['stage']('details')
    rows = []
    _rows(ctx, step, hits, rows, series_row, season)
    cache[key] = rows
    return rows


def fetch_choice(choice: dict) -> dict:
    """Refresh only the confirmed provider identities, without the preview cache."""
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
    step = _Step({})
    series = None
    if kind == 'episode':
        if (type(season) is not int or season < 0 or type(episode) is not int or episode < 1
                or (tid and not parent) or (not tid and not imdb_parent)):
            raise SelectionError(_MISMATCH)
        series = step.resolve('series', parent, imdb_parent, exact=True)
    elif any(value is not None for value in (parent, imdb_parent, season, episode)):
        raise SelectionError(_MISMATCH)
    return step.resolve(kind, tid, iid, series=series, season=season, episode=episode, exact=True)
