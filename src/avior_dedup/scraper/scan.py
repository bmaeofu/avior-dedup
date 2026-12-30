"""Verzeichnis-Scan-Schleife für das Erzeugen fehlender NFO-Dateien.

Portiert aus dem bisherigen `C:\\repos\\scraper\\src\\scraper\\workflow.py`
(`run_create_missing_nfo_scan`): durchläuft das Quellverzeichnis (rekursiv oder
flach), überspringt Episoden/Non-Movie und ruft pro Datei
`create_missing_nfo_from_mkv` auf. Zählt die Ergebnisse in einem
pydantic-`ScanSummary`.
"""

from __future__ import annotations

import os
import importlib.metadata
import sys
from collections.abc import Iterator
from datetime import datetime
from functools import partial
from typing import TextIO

from movie_metadata.config import RunConfig
from movie_metadata.metadata import is_probably_episode_filename
from movie_metadata.apis import APILimitReachedException
from movie_metadata.llm import ensure_llm_preflight, DEEPMODEL, LLM_TIMEOUT, describe_llm_models
from movie_metadata.suffixes import VIDEO_SUFFIXES

from avior_dedup.plot_scan import OrderedPlotScan
from .logging_utils import emit
from .models import FileStatus, ScanSummary
from .filters import (
    is_ignored,
    load_movie_genres,
)
from .file_processor import (
    create_missing_nfo_from_mkv,
    update_missing_artwork_from_nfo,
    check_nfo_artwork,
    mark_artwork_problem,
)

def _package_version(name: str) -> str:
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return "unbekannt"


def _library_revision() -> str:
    """Im Build installierte Library-Ref (verlässlicher als __version__)."""
    ref = os.environ.get("MOVIE_NFO_LIB_REF")
    if ref:
        return ref
    try:
        import movie_metadata

        return getattr(movie_metadata, "__version__", "unbekannt")
    except Exception:
        return "unbekannt"


def _app_commit() -> str:
    """Commit-Hash des Images (im Docker-Build erzeugt)."""
    value = os.environ.get("APP_COMMIT")
    if value:
        return value
    path = os.environ.get("APP_COMMIT_FILE")
    if path and os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as handle:
                return handle.read().strip() or "unbekannt"
        except OSError:
            pass
    return "unbekannt"

def _artwork_mode_label(cfg: RunConfig) -> str:
    """Was in diesem Lauf mit vorhandenen NFOs passiert (Artwork-Modus)."""
    if cfg.report_artwork:
        return "Report (nur prüfen, keine Änderung)"
    if cfg.mark_artwork_problems:
        return "nfostatus markieren"
    if cfg.update_missing_artwork:
        return "fehlende/defekte Bildinformationen ergänzen"
    return "inaktiv (vorhandene NFOs bleiben unberührt)"


def _omdb_poster_fallback_label(cfg: RunConfig) -> str:
    """OMDb-Poster wird nur genutzt, wenn TMDb keinen liefert."""
    if cfg.report_artwork or cfg.mark_artwork_problems:
        return "inaktiv (dieser Lauf schreibt kein Artwork)"
    return "aktiv (nur wenn TMDb kein Poster liefert)"


def _video_paths(source_dir: str, recursive: bool, ignored_patterns: list[str]) -> Iterator[str]:
    walker = os.walk(source_dir) if recursive else [(source_dir, [], os.listdir(source_dir))]
    for root_dir, dirs, files in walker:
        relative = os.path.relpath(root_dir, source_dir)
        dirs[:] = [
            d for d in dirs
            if not is_ignored(d, os.path.join(relative, d), ignored_patterns)
        ]
        for fname in sorted(files):
            lower = fname.lower()
            if any(lower.endswith(suf) for suf in VIDEO_SUFFIXES):
                yield os.path.join(root_dir, fname)


def run_create_missing_nfo_scan(
    source_dir: str,
    output_file: str,
    cfg: RunConfig,
    outfile: TextIO | None,
    log_file: TextIO | None,
) -> ScanSummary:
    """Scannt `source_dir` nach Videodateien (VIDEO_SUFFIXES) ohne `.nfo` und erzeugt NFOs.

    Args:
        source_dir: Zu durchsuchendes Quellverzeichnis.
        output_file: Pfad der Output-Datei (nur für die Run-Konfigurationsanzeige).
        cfg: Lauf-Konfiguration.
        outfile/log_file: Log-Streams.

    Returns:
        `ScanSummary` mit den Ergebnis-Zählern.
    """
    summary = ScanSummary()

    # Preflight: die konfigurierte LLM-Kette (Decisions primär, lokales Ollama als
    # Fallback) muss funktionsfähig sein, wenn Plot-Vergleich aktiv ist.
    if cfg.use_plot_similarity:
        ensure_llm_preflight(DEEPMODEL, timeout=LLM_TIMEOUT)

    ignored_patterns = list(cfg.ignored_dirs)
    movie_genres = load_movie_genres(source_dir)

    emit(
        "Datum: " + datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        outfile,
        log_file,
    )
    emit(f"CREATE MISSING NFO MODE - scanning {source_dir}", outfile, log_file)

    # Run-Konfiguration anzeigen (welche Parameter den Job gestartet haben).
    for line in [
        "Run-Konfiguration:",
        f"  Scraper-Paket: {_package_version('avior-dedup')}",
        f"  App-Commit: {_app_commit()}",
        f"  movie_nfo_lib: {_library_revision()}",
        f"  Artwork-Validator: aktiv (prüft Poster-/Fanart-URLs vor dem Schreiben)",
        f"  Artwork vorhandener NFOs: {_artwork_mode_label(cfg)}",
        f"  OMDb-Poster-Fallback: {_omdb_poster_fallback_label(cfg)}",
        f"  Quellverzeichnis: {source_dir}",
        f"  Output-Datei: {output_file}",
        f"  rekursiv: {cfg.recursive}",
        f"  Serien überspringen: {cfg.create_missing_nfo_skip_series}",
        f"  scan-all: {cfg.scan_all}",
        f"  yearless-fallback: {cfg.yearless_fallback}",
        f"  LLM-Plot-Vergleich: {cfg.use_plot_similarity}",
        f"  LLM-Modelle: {describe_llm_models(DEEPMODEL)}",
        f"  low-score-threshold: {cfg.low_score_threshold}",
        f"  max_year_offset: {cfg.max_year_offset}",
        f"  llm_candidate_min_score: {cfg.llm_candidate_min_score}",
        f"  plot_min_words: {cfg.plot_min_words}",
        f"  plot_llm_threshold: {cfg.plot_llm_threshold}",
        f"  fehlende Bildinformationen ergänzen: {cfg.update_missing_artwork}",
    ]:
        emit(line, outfile, log_file)

    if ignored_patterns:
        emit(f"Ignorierte Verzeichnisse ({len(ignored_patterns)}): {ignored_patterns}", outfile, log_file)
    if movie_genres:
        emit(f"Loaded movie genre filter ({len(movie_genres)} keywords): {movie_genres}", outfile, log_file)

    if cfg.delete_scrapefail_marker:
        marker_count = 0
        marker_roots = os.walk(source_dir) if cfg.recursive else [(source_dir, [], os.listdir(source_dir))]
        for marker_root, _marker_dirs, marker_files in marker_roots:
            for marker_name in marker_files:
                if not marker_name.endswith(".scrapefail"):
                    continue
                try:
                    os.remove(os.path.join(marker_root, marker_name))
                    marker_count += 1
                except OSError as exc:
                    emit(f"WARN DELETE SCRAPEFAIL: {os.path.join(marker_root, marker_name)}: {exc}", outfile, log_file)
        emit(f"DELETE SCRAPEFAIL: {marker_count} Marker gelöscht", outfile, log_file)

    process = partial(create_missing_nfo_from_mkv, movie_genres=movie_genres)

    def completed(path: str, status: FileStatus | None, error: Exception | None) -> None:
        summary.scanned += 1
        if isinstance(error, APILimitReachedException):
            emit("API limit reached. Shutting down.", outfile, log_file)
            emit(f"SUMMARY: {summary.formatted()}", outfile, log_file)
            sys.exit(1)
        if error is not None:
            emit(f"ERROR processing {path}: {error}", outfile, log_file)
            summary.failed += 1
        elif status == FileStatus.CREATED:
            summary.created += 1
        elif status == FileStatus.EXISTS:
            summary.exists += 1
        elif status == FileStatus.SKIPPED_NONMOVIE:
            summary.skipped_nonmovie += 1
        elif status == FileStatus.SKIPPED_SERIES:
            summary.skipped_series += 1
        elif status == FileStatus.SKIPPED:
            summary.skipped += 1
        elif status == FileStatus.SKIPPED_EXCLUDED:
            summary.skipped_excluded += 1
        elif status == FileStatus.FAILED:
            summary.failed += 1

    artwork_mode = cfg.mark_artwork_problems or cfg.report_artwork or cfg.update_missing_artwork
    previous_base = None
    with OrderedPlotScan(cfg, outfile, log_file) as jobs:
        for full_path in _video_paths(source_dir, cfg.recursive, ignored_patterns):
            base_path, _ = os.path.splitext(full_path)
            nfo_path = base_path + ".nfo"
            # Artwork muss auch eine gerade für eine andere Videoendung erzeugte NFO sehen.
            if artwork_mode and base_path == previous_base:
                jobs.flush()
            previous_base = base_path
            if os.path.exists(nfo_path):
                jobs.flush()
                summary.scanned += 1
                if cfg.mark_artwork_problems:
                    if mark_artwork_problem(nfo_path, outfile, log_file, cfg):
                        summary.artwork_marked += 1
                    continue
                if cfg.report_artwork:
                    report = check_nfo_artwork(nfo_path)
                    emit(f"ARTWORK REPORT: {report}: {nfo_path}", outfile, log_file)
                    if report == 'ok':
                        summary.artwork_exists += 1
                    else:
                        summary.artwork_report_problems += 1
                    continue
                if cfg.update_missing_artwork:
                    status = update_missing_artwork_from_nfo(nfo_path, outfile, log_file)
                    if status == FileStatus.UPDATED_ARTWORK:
                        summary.updated_artwork += 1
                    elif status == FileStatus.ARTWORK_EXISTS:
                        summary.artwork_exists += 1
                    elif status == FileStatus.ARTWORK_NO_TMDB_ID:
                        summary.artwork_no_tmdb_id += 1
                    elif status == FileStatus.ARTWORK_NO_TMDB_SOURCE:
                        summary.artwork_no_tmdb_source += 1
                    elif status == FileStatus.ARTWORK_NO_POSTER_SOURCE:
                        summary.artwork_no_poster_source += 1
                    elif status == FileStatus.ARTWORK_NO_FANART_SOURCE:
                        summary.artwork_no_fanart_source += 1
                    elif status == FileStatus.FAILED:
                        summary.artwork_failed += 1
                    continue
                # NFO vorhanden, kein Artwork-Modus: nichts zu tun — sichtbar machen.
                emit(f"SKIP CREATE NFO: already exists: {nfo_path}", outfile, log_file)
                summary.exists += 1
                continue

            if cfg.create_missing_nfo_skip_series and is_probably_episode_filename(os.path.basename(base_path)):
                jobs.flush()
                summary.scanned += 1
                emit(f"SKIP EPISODE: {full_path}", outfile, log_file)
                summary.skipped_series += 1
                continue

            jobs.submit(full_path, process, completed)

    emit(f"SUMMARY: {summary.formatted()}", outfile, log_file)
    return summary
