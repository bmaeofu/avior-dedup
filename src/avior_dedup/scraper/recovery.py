"""Recover missed films without treating a search term as evidence of identity."""

from collections.abc import Callable
from dataclasses import replace
from io import StringIO

from movie_metadata.apis import fetch_tmdb_bundle
from movie_metadata.candidates import _runtime_matches
from movie_metadata.config import RunConfig
from movie_metadata.llm import compare_nfo_with_external
from movie_metadata.metadata import canonical_country_keys
from movie_metadata.nfo_xml import build_nfo_root_from_tmdb_detail
from movie_metadata.text_utils import similarity

from . import omdb
from .catalog import tmdb_get
from .episodes import find_episode
from .recovery_chat import confirm_match, recording_session, suggest_titles
from .title_candidates import recovery_titles


def _year_matches(row: dict, year: int | None, cfg: RunConfig) -> bool:
    release = (row.get('release_date') or '')[:4]
    return year is None or (release.isdigit() and abs(int(release) - year) <= cfg.max_year_offset)


def _verified(bundle: dict, titles: list[str], meta: dict, base_path: str,
              cfg: RunConfig, log: Callable[[str], None]) -> bool:
    detail = bundle['detail']
    year = int(meta['year']) if meta.get('year') else None
    if not _year_matches(detail, year, cfg):
        return False
    duration = meta.get('duration') or None
    runtime = detail.get('runtime') or None
    plausible_runtime = _runtime_matches(runtime, duration, cfg)
    if cfg.use_runtime_validation and not plausible_runtime:
        log(f"Runtime mismatch: {runtime} vs {duration}")
        return False
    countries = canonical_country_keys(meta.get('countries'), strict=True)
    produced = canonical_country_keys([c.get('name') or c.get('iso_3166_1')
                                       for c in detail.get('production_countries') or []], strict=True)
    if countries and produced and not countries.intersection(produced):
        log(f"Country mismatch: {detail['title']}")
        return False

    aliases = [detail['title'], detail.get('original_title') or '']
    def closeness(alias: str) -> float:
        return max(similarity(title, alias) for title in titles)

    if bundle.get('tmdb_id') and max(map(closeness, aliases)) < .95:
        data = tmdb_get(f"movie/{bundle['tmdb_id']}/alternative_titles")
        aliases.extend(item['title'] for item in data.get('titles', []) if item.get('title'))
    best_alias = max(aliases, key=closeness)
    name_match = closeness(best_alias)
    # Only the temporary scoring root may use an alternative catalogue title.
    root = build_nfo_root_from_tmdb_detail(detail)
    if name_match > closeness(detail['title']):
        root.find('title').text = best_alias
    quiet = replace(cfg, write_plot_comparison_data=False, print_score=False)
    sink = StringIO()
    score, plot, _, status, explanation = compare_nfo_with_external(root, base_path, sink, sink, quiet)
    log(f"{detail['title']} ({detail.get('release_date', '')[:4]}) "
        f"score={score:.1f} plot={plot} alias={best_alias!r}")
    if explanation == 'Insufficient content in one or both texts':
        plot = None
    if 'error' in status.lower() or (plot is not None and plot < cfg.plot_llm_threshold):
        return False
    # A translated/shortened query is never evidence. Require an independent
    # plot match for unrelated titles and for missing production years.
    if plot is None and (name_match < .85 or year is None):
        return False
    if not plausible_runtime:
        # With the hard gate disabled, only a corroborated TV cut can pass.
        if plot is None or not cfg.use_plot_similarity:
            log('Manual review: running times differ')
            return False
    elif score >= cfg.low_score_threshold:
        return True
    if not cfg.use_plot_similarity or score < max(cfg.llm_candidate_min_score, cfg.low_score_threshold - 3):
        return False
    if plot is None and not (name_match >= .98 and countries.intersection(produced)):
        return False
    accepted = confirm_match(meta, bundle, [name for name in aliases if name])
    log('Overall review: confirmed' if accepted else 'Manual review: insufficient evidence')
    return accepted


@recording_session()
def recover(titles: list[str], meta: dict, base_path: str, cfg: RunConfig,
            log: Callable[[str], None]) -> tuple[dict | None, str | None]:
    """Return a validated movie bundle or a confirmed TV label, never generated metadata."""
    year = int(meta['year']) if meta.get('year') else None
    seen_movies: set[int] = set()
    seen_imdb: set[str] = set()
    searched: set[str] = set()
    imdb_queries: set[str] = set()
    omdb_failure = None

    def supplement(bundle: dict) -> None:
        nonlocal omdb_failure
        if omdb_failure is None:
            try:
                omdb.enrich(bundle)
                return
            except omdb.Unavailable as exc:
                omdb_failure = exc
                log(str(exc))
        # Never allow a later title lookup to substitute an unrelated IMDb ID.
        bundle['omdb'] = None

    def check_movie(movie_id: int, imdb_movie: dict | None = None) -> dict | None:
        if movie_id in seen_movies:
            return None
        seen_movies.add(movie_id)
        bundle = fetch_tmdb_bundle(movie_id, media_type='movie')
        detail = (bundle or {}).get('detail') or {}
        if detail.get('id') != movie_id or not detail.get('title'):
            raise RuntimeError('Invalid TMDb movie detail')
        if imdb_movie:
            imdb_id = imdb_movie['imdb_id']
            if bundle.get('imdb_id') not in (None, imdb_id):
                return None
            bundle['imdb_id'] = imdb_id
            omdb.enrich(bundle, imdb_movie)
        if bundle.get('imdb_id'):
            seen_imdb.add(bundle['imdb_id'])
        if not all(detail.get(key) for key in ('runtime', 'overview', 'production_countries', 'release_date', 'credits')):
            supplement(bundle)
        if not _verified(bundle, titles, meta, base_path, cfg, log):
            return None
        if 'omdb' not in bundle:
            supplement(bundle)
        return bundle

    def search_movies(terms: list[str]) -> dict | None:
        for query in terms:
            if query.casefold() in searched:
                continue
            searched.add(query.casefold())
            rows = tmdb_get('search/movie', query=query).get('results')
            if not isinstance(rows, list):
                raise RuntimeError('Invalid TMDb search response')
            log(f'TMDb {query!r}: {len(rows)}')
            # Bound fan-out from generic fragments; prefer close catalogue titles.
            pool = [row for row in rows if row.get('id') and row['id'] not in seen_movies
                    and _year_matches(row, year, cfg)]
            pool.sort(key=lambda row: max(similarity(query, row.get(key) or '')
                                          for key in ('title', 'original_title')), reverse=True)
            for row in pool[:3]:
                if bundle := check_movie(row['id']):
                    return bundle
        return None

    def search_imdb(terms: list[str]) -> dict | None:
        nonlocal omdb_failure
        if omdb_failure is not None:
            return None
        for query in terms:
            if query.casefold() in imdb_queries:
                continue
            imdb_queries.add(query.casefold())
            for search_year in ([year, None] if year else [None]):
                try:
                    candidate = omdb.lookup(query, search_year)
                except omdb.Unavailable as exc:
                    omdb_failure = exc
                    log(str(exc))
                    return None
                if not candidate or candidate['imdb_id'] in seen_imdb:
                    continue
                imdb_id = candidate['imdb_id']
                seen_imdb.add(imdb_id)
                if not _year_matches(candidate['detail'], year, cfg):
                    continue
                log(f'OMDb {query!r}: {imdb_id}')
                movie_id = omdb.find_movie(imdb_id)
                if movie_id:
                    if bundle := check_movie(movie_id, candidate):
                        return bundle
                elif _verified(candidate, titles, meta, base_path, cfg, log):
                    return candidate
        return None

    if cfg.create_missing_nfo_skip_series:
        if episode := find_episode(titles, meta, []):
            return None, episode
    # Revisit the original titles for weak matches missing aliases or OMDb data.
    if bundle := search_movies(titles + recovery_titles(titles)):
        return bundle, None
    if bundle := search_imdb(titles):
        return bundle, None
    if cfg.use_plot_similarity:
        suggestions, hints = suggest_titles(titles, meta)
        if cfg.create_missing_nfo_skip_series and hints:
            if episode := find_episode(titles, meta, hints):
                return None, episode
        if bundle := search_movies(suggestions) or search_imdb(suggestions):
            return bundle, None
    if omdb_failure is not None:
        raise omdb_failure
    return None, None
