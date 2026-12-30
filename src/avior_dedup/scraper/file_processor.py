"""Verarbeitung einer einzelnen Videodatei → NFO (Orchestrierung).

Portiert aus dem bisherigen `C:\\repos\\scraper\\src\\scraper\\workflow.py`
(`create_missing_nfo_from_mkv`): Metadaten extrahieren, Genre-Filter,
Suchtitel bauen, Kandidaten-Matcher aufrufen und NFO erzeugen. Delegiert die
Teilschritte an `title_candidates`, `filters` und `nfo_builder`.
"""

from __future__ import annotations

import os
import xml.etree.ElementTree as ET
from typing import Any, TextIO

from movie_metadata import llm
from movie_metadata.config import RunConfig
from movie_metadata.metadata import extract_txt_metadata, has_recording_metadata
from movie_metadata.text_utils import year_from_filename
from movie_metadata.apis import fetch_tmdb_bundle, fetch_omdb_imdb_data_with_fallback
from movie_metadata.nfo_xml import (
    validate_and_update_movie_artwork,
    artwork_url_is_valid,
    movie_artwork_issues,
    set_tag_text,
    persist_nfo_and_refresh,
)
from movie_metadata.candidates import (
    find_matching_candidate_with_year_fallback,
    find_matching_candidate_by_title_contains_plot_fallback,
    find_matching_candidate_single_query,
)

from .logging_utils import emit
from .models import FileStatus
from .filters import is_nonmovie

#: nfostatus-Text für NFOs mit fehlendem oder veraltetem Poster.
ARTWORK_PROBLEM_STATUS = "check nfo file poster tag"
from .title_candidates import build_title_candidates
from .nfo_builder import populate_and_persist_nfo
from .markers import is_recently_failed, mark_failed, clear_marker
from .recovery import recover


def update_missing_artwork_from_nfo(
    nfo_path: str, outfile: TextIO | None, log_file: TextIO | None
) -> FileStatus:
    """Ergänzt fehlendes TMDb-Artwork einer vorhandenen NFO."""
    try:
        root = ET.parse(nfo_path).getroot()
        tmdb_id = root.findtext('uniqueid[@type="tmdb"]')
        if not tmdb_id:
            emit(f"SKIP ARTWORK: keine TMDb-ID: {nfo_path}", outfile, log_file)
            return FileStatus.ARTWORK_NO_TMDB_ID
        issues = movie_artwork_issues(root)
        poster_present = not ({'poster_missing', 'poster_dead'} & set(issues))
        fanart_present = not ({'fanart_missing', 'fanart_dead'} & set(issues))
        if not issues:
            emit(f"SKIP ARTWORK: Poster und Fanart vorhanden und erreichbar: {nfo_path}", outfile, log_file)
            return FileStatus.ARTWORK_EXISTS
        bundle = fetch_tmdb_bundle(int(tmdb_id))
        detail = (bundle or {}).get('detail') or {}
        if not detail:
            emit(f"ERROR ARTWORK: TMDb-Details nicht verfügbar (id={tmdb_id}): {nfo_path}", outfile, log_file)
            return FileStatus.FAILED
        poster_path = (detail.get('poster_path') or '').strip()
        backdrop_path = (detail.get('backdrop_path') or '').strip()
        omdb = None
        if not poster_present and not poster_path:
            imdb_id = root.findtext('uniqueid[@type="imdb"]')
            search_title = (root.findtext('title') or root.findtext('originaltitle') or '').strip()
            search_year = (root.findtext('year') or '')[:4]
            omdb = fetch_omdb_imdb_data_with_fallback(imdb_id, search_title or None, search_year or None)
            candidate = (omdb or {}).get('poster_url')
            if candidate and artwork_url_is_valid(candidate):
                detail['omdb_poster_url'] = candidate
                emit(f"ARTWORK FALLBACK: OMDb-Poster verwendbar: {nfo_path}", outfile, log_file)
            elif candidate:
                emit(f"ARTWORK FALLBACK: OMDb-Poster nicht erreichbar: {nfo_path}", outfile, log_file)
                omdb = None
        artwork_changes: list = []
        if validate_and_update_movie_artwork(nfo_path, detail, (omdb or {}).get('poster_url'), artwork_changes):
            for kind, old_value, new_value in artwork_changes:
                emit(f"ARTWORK OLD: {nfo_path} {kind}={old_value}", outfile, log_file)
                emit(f"ARTWORK NEW: {nfo_path} {kind}={new_value}", outfile, log_file)
            emit(f"UPDATE ARTWORK: {nfo_path}", outfile, log_file)
            return FileStatus.UPDATED_ARTWORK
        poster_source = bool(poster_path or (omdb or {}).get('poster_url'))
        fanart_source = bool(backdrop_path)
        if poster_present and fanart_present:
            reason, status = 'Poster und Fanart bereits vorhanden', FileStatus.ARTWORK_EXISTS
        elif poster_present and not fanart_present and not fanart_source:
            reason, status = 'Poster vorhanden; keine Fanartquelle (TMDb)', FileStatus.ARTWORK_NO_FANART_SOURCE
        elif fanart_present and not poster_present and not poster_source:
            reason, status = 'Fanart vorhanden; keine Posterquelle (TMDb/OMDb)', FileStatus.ARTWORK_NO_POSTER_SOURCE
        elif not poster_present and not fanart_present and not poster_source and not fanart_source:
            reason, status = 'TMDb und OMDb liefern weder Poster noch Fanart', FileStatus.ARTWORK_NO_TMDB_SOURCE
        elif not poster_present and not poster_source:
            reason, status = 'keine Posterquelle (TMDb/OMDb)', FileStatus.ARTWORK_NO_POSTER_SOURCE
        elif not fanart_present and not fanart_source:
            reason, status = 'keine Fanartquelle (TMDb)', FileStatus.ARTWORK_NO_FANART_SOURCE
        else:
            reason, status = 'Artwork nicht geändert', FileStatus.ARTWORK_NO_TMDB_SOURCE
        emit(f"SKIP ARTWORK: {reason}: {nfo_path}", outfile, log_file)
        return status
    except (OSError, ET.ParseError, TypeError, ValueError):
        emit(f"ERROR ARTWORK: ungültige NFO: {nfo_path}", outfile, log_file)
        return FileStatus.FAILED


def check_nfo_artwork(nfo_path: str) -> str:
    """Read-only: prüft Poster/Fanart einer NFO. Ändert nichts.

    Rückgabe: 'ok' oder eine Kombination aus poster_missing/poster_dead/
    fanart_missing/fanart_dead/legacy_artwork/invalid.
    """
    try:
        root = ET.parse(nfo_path).getroot()
    except (OSError, ET.ParseError):
        return "invalid"
    return ' '.join(movie_artwork_issues(root)) or 'ok'


def mark_artwork_problem(
    nfo_path: str,
    outfile: TextIO | None = None,
    log_file: TextIO | None = None,
    cfg: RunConfig | None = None,
) -> bool:
    """Setzt nfostatus bei Poster-Problemen (fehlend/leer/veralteter Host)."""
    report = check_nfo_artwork(nfo_path)
    if 'poster_missing' not in report and 'poster_dead' not in report:
        return False
    cfg = cfg or RunConfig()
    try:
        tree = ET.parse(nfo_path)
        root = tree.getroot()
    except (OSError, ET.ParseError):
        emit(f"ERROR ARTWORK: ungültige NFO: {nfo_path}", outfile, log_file)
        return False
    set_tag_text(root, 'nfostatus', ARTWORK_PROBLEM_STATUS, prefer_at_end=True)
    persist_nfo_and_refresh(tree, nfo_path, os.path.splitext(nfo_path)[0], root, outfile, log_file, cfg=cfg)
    emit(f"MARK ARTWORK: {ARTWORK_PROBLEM_STATUS}: {nfo_path}", outfile, log_file)
    return True


def create_missing_nfo_from_mkv(
    mkv_path: str,
    outfile: TextIO | None,
    log_file: TextIO | None,
    cfg: RunConfig | None = None,
    movie_genres: list[str] | None = None,
) -> FileStatus:
    """Erzeugt für eine Videodatei eine `.nfo`, falls noch keine existiert.

    Args:
        mkv_path: Pfad der Videodatei.
        outfile/log_file: Log-Streams.
        cfg: Lauf-Konfiguration (default: neue `RunConfig`).
        movie_genres: Positiv-Selektion-Genre-Keywords (aus `load_movie_genres`).

    Returns:
        `FileStatus` mit dem Ergebnis der Verarbeitung.
    """
    cfg = cfg or RunConfig()

    base_path, _ = os.path.splitext(mkv_path)
    nfo_path = base_path + ".nfo"

    # Bereits vorhandenes NFO überspringen.
    if os.path.exists(nfo_path):
        emit(f"SKIP CREATE NFO: already exists: {nfo_path}", outfile, log_file)
        return FileStatus.EXISTS

    # Fehlschlag-Ausschluss: kürzlich fehlgeschlagener Scrape → überspringen.
    if is_recently_failed(base_path, getattr(cfg, "exclude_failed_days", 0)):
        emit(f"SKIP FAILED-EXCLUDED: {mkv_path} (früherer Versuch fehlgeschlagen, Ausschluss aktiv)", outfile, log_file)
        return FileStatus.SKIPPED_EXCLUDED

    filename = os.path.basename(base_path)

    # --- Metadaten einmal extrahieren (keine doppelten .txt/.log-Reads) ---
    txt_meta = extract_txt_metadata(base_path) or {}
    txt_year = txt_meta.get("year")
    txt_description = txt_meta.get("description")
    txt_title = txt_meta.get("title")

    # Nur-Dateiname-Modus: keine verwertbaren .txt/.log-Metadaten → Score-Bewertung
    # hat keine Vergleichsbasis. Es zählen dann Dateiname-Titel, ein Originaltitel in
    # Klammern und das Jahr aus dem Dateinamen.
    filename_only = not has_recording_metadata(txt_meta)
    filename_year = year_from_filename(filename) if filename_only else None
    search_year = txt_year if txt_year is not None else filename_year
    if filename_only:
        emit(
            f"DATEINAME-MODUS: {mkv_path} - keine .txt/.log-Metadaten; "
            f"Score-Bewertung entfällt, Suche mit Titel/Jahr aus dem Dateinamen "
            f"(Jahr={search_year or 'unbekannt'})",
            outfile, log_file,
        )

    # Positive-Selection-Filter: Non-Movie (Magazine, Shows, ...) überspringen.
    if not getattr(cfg, "scan_all", False) and is_nonmovie(txt_meta, movie_genres):
        emit(f"SKIP NON-MOVIE: {mkv_path} - no movie genre keyword in metadata line", outfile, log_file)
        return FileStatus.SKIPPED_NONMOVIE

    # --- Suchtitel-Kandidaten bauen (Basis + Umlautvarianten getrennt) ---
    info_original = (txt_meta.get("bracketed_text_from_infoline") or "").strip()
    base_titles, variant_titles = build_title_candidates(filename, txt_title, info_original)
    if not base_titles and not variant_titles:
        emit(f"CREATE NFO SKIP: {mkv_path} - no search term available", outfile, log_file)
        return FileStatus.SKIPPED

    def _search(titles: list[str]) -> Any:
        """Führt den Kandidaten-Matcher aus (alte oder neue Suchstrategie)."""
        if cfg.multilevel_query and not filename_only:
            best, _best_score = find_matching_candidate_with_year_fallback(
                titles, txt_year, txt_description,
                cfg.max_year_offset, outfile, log_file, cfg.plot_min_words,
                base_path=base_path, cfg=cfg,
            )
            if best is None and txt_year is not None:
                # Ohne txt_year war die Suche bereits jahr-los → Fallback wäre redundant.
                best, _best_score = find_matching_candidate_by_title_contains_plot_fallback(
                    titles, txt_description, outfile, log_file, cfg.plot_min_words,
                    base_path=base_path, cfg=cfg,
                )
            return best
        # NEUE Standard-Suche: EIN no-year Query + lokale Jahr-Filterung.
        # Im Nur-Dateiname-Modus immer diese Strategie: ohne Vergleichsdaten ist die
        # per-Jahr-Strategie ebenso scoreabhängig und damit unbrauchbar.
        best, _best_score = find_matching_candidate_single_query(
            titles, search_year, txt_description,
            outfile, log_file, cfg.plot_min_words,
            base_path=base_path, txt_duration=txt_meta.get("duration"), cfg=cfg,
            filename_only=filename_only,
        )
        return best

    # Stufe 1: Basis-Titel (Priorität 1–3).
    emit(f"CREATE NFO SEARCH TITLES: {mkv_path} - {base_titles}", outfile, log_file)
    best = _search(base_titles)

    # Stufe 2: Umlautvarianten NUR, wenn die Basis-Titel keinen Treffer ergaben.
    if best is None and variant_titles:
        emit(
            f"CREATE NFO SEARCH TITLES (Umlautvarianten): {mkv_path} - {variant_titles}",
            outfile,
            log_file,
        )
        best = _search(variant_titles)

    if best is not None:
        tmdb_bundle = fetch_tmdb_bundle(best['id'], media_type=best.get('media_type', 'movie'))
        tmdb_id = best['id']
    else:
        def report(message: str) -> None:
            emit(f"RECOVERY: {message}", outfile, log_file)

        tmdb_bundle = None
        if not filename_only:
            try:
                tmdb_bundle, series = recover(base_titles, txt_meta, base_path, cfg, report)
            except RuntimeError as error:
                emit(f"CREATE NFO ERROR: {mkv_path} - recovery unavailable ({type(error).__name__})",
                     outfile, log_file)
                return FileStatus.FAILED
            if series:
                llm.before_plot_write()
                clear_marker(base_path)
                emit(f"SKIP SERIES: {mkv_path} - {series}", outfile, log_file)
                return FileStatus.SKIPPED_SERIES
        if not tmdb_bundle:
            emit(f"CREATE NFO FAIL: {mkv_path} - no verified match for {base_titles} year={txt_year}",
                 outfile, log_file)
            llm.before_plot_write()
            mark_failed(base_path)
            return FileStatus.SKIPPED
        tmdb_id = tmdb_bundle.get('tmdb_id')
        report(f"Verified: TMDb={tmdb_id} IMDb={tmdb_bundle.get('imdb_id')}")

    tmdb_detail = (tmdb_bundle or {}).get("detail") or {}
    if not tmdb_detail:
        emit(f"CREATE NFO FAIL: {mkv_path} - could not fetch TMDB detail for id={tmdb_id}", outfile, log_file)
        llm.before_plot_write()
        mark_failed(base_path)
        return FileStatus.FAILED

    llm.before_plot_write()
    populate_and_persist_nfo(
        tmdb_bundle,
        tmdb_id,
        base_path,
        nfo_path,
        outfile,
        log_file,
        cfg,
        txt_year,
        txt_description,
        mkv_path,
    )
    clear_marker(base_path)
    return FileStatus.CREATED
