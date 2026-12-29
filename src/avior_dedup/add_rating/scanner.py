"""add_rating-ui.scanner — extracted from add_rating.py.

Contains: search_path, run_log_description_selftest. Processing logic unchanged.
"""

# -*- coding: utf-8 -*-
import argparse
import os
import hashlib
from dataclasses import dataclass, replace
from datetime import datetime
import xml.etree.ElementTree as ET
import re
import time
from typing import Any
import sys
from difflib import SequenceMatcher
import unicodedata
import difflib
import threading
from openai import OpenAI
import logging

# --- movie_metadata shared library imports ---
from movie_metadata.config import (
    APILimitReachedException, OMDB_API_KEY, TRAKT_KEY,
    DEEPMODEL, FASTMODEL, LLM_TIMEOUT, DEBUG_LLM_SELECTION,
    max_tokens_fast, max_tokens_deep_expl, RunConfig,
)
from movie_metadata.llm import describe_llm_models
from movie_metadata.text_utils import (
    read_text, has_min_words, normalize_title, similarity,
    parse_runtime, extract_description, add_title_candidate,
)
from movie_metadata.metadata import (
    COUNTRY_HINT_PATTERN, split_country_list_simple as _split_country_list_simple,
    split_country_list, canonical_country_keys, build_country_variants,
    normalize_country_shorthand_text, extract_txt_metadata,
    extract_txt_meta_year_and_countries, extract_log_meta_year_and_countries,
    is_probably_episode_filename, country_map, country_shorthand_map,
    _extract_log_metadata,
)
from movie_metadata.apis import (
    get_best_tmdb_plot,
    search_tmdb_by_title, fetch_tmdb_movie_bundle,
    fetch_omdb_imdb_data,
)
from movie_metadata.llm import (
    CLIENTS, PREFERRED, FALLBACK, client, active_client_key,
    ensure_llm_preflight, get_client_for_call, run_llm,
    run_llm_with_retries, smart_compare, smart_compare_cached,
    compare_nfo_with_external, has_meaningful_content,
    write_plot_comparison_file, extract_score_and_expl,
    SYSTEM_PROMPT_INITIAL, FAST_PROMPT, DEEP_PROMPT, DEEP_PROMPT_SCORE_ONLY,
)
from movie_metadata.nfo_xml import (
    etree_indent, write_xml_tree, persist_nfo_and_refresh,
    insert_ratings_after_originaltitle, upsert_rating,
    set_tag_text, get_or_create_tag, set_default_to_highest_votes,
    update_nfo_updated_date, build_nfo_root_from_tmdb_detail,
    load_and_populate_nfo_from_template, get_template_tag_order,
    find_insert_index_before_fileinfo, find_insert_index_by_template,
    STATUS_TAGS_AT_END,
    dedupe_ratings_by_name, get_rating,
)
from movie_metadata.candidates import (
    search_tmdb_candidates_for_titles,
    find_matching_candidate_with_year_fallback,
    find_matching_candidate_by_title_contains_plot_fallback,
    find_matching_candidate_single_query,
)




from avior_dedup.plot_scan import OrderedPlotScan
from .processing import addrating2xmlfile
from .helpers import _remove_xml_tags

from movie_metadata.suffixes import ALL_SUFFIXES, VIDEO_SUFFIXES


def _emit(msg: str, outfile, log_file) -> None:
    """3-way output line: stdout + output file + log file."""
    print(msg)
    outfile.write(msg + '\n')
    log_file.write(msg + '\n')


def _rename_cleaned_sibling_set(root_dir, old_base, new_base, outfile, log_file) -> bool:
    """Rename the complete sibling set ``old_base.*`` to ``new_base.*``, or nothing.

    Pre-checks every destination first: one existing target aborts the whole
    set before anything is touched. If a rename fails mid-set, the already
    renamed files are rolled back so the set never ends up half-renamed.
    Returns True when every existing sibling (including the ``.nfo`` itself)
    carries the cleaned name afterwards; False after a full rollback.
    """
    rename_suffixes = ALL_SUFFIXES
    planned: list[tuple[str, str]] = []
    for suffix in rename_suffixes:
        old_path = os.path.join(root_dir, old_base + suffix)
        new_path = os.path.join(root_dir, new_base + suffix)
        if not os.path.exists(old_path):
            continue
        if os.path.exists(new_path):
            _emit(f'SKIP RENAME FILE: target already exists: {new_path}', outfile, log_file)
            _emit(f'RENAME SET ABORTED: {old_base} -> {new_base} (nothing renamed)', outfile, log_file)
            return False
        planned.append((old_path, new_path))
    moved: list[tuple[str, str]] = []
    for old_path, new_path in planned:
        try:
            os.rename(old_path, new_path)
        except OSError as exc:
            _emit(f'ERROR renaming file {old_path}: {exc}', outfile, log_file)
            for moved_old, moved_new in reversed(moved):
                try:
                    os.rename(moved_new, moved_old)
                    _emit(f'RENAMED FILE (rollback): {moved_new} -> {moved_old}', outfile, log_file)
                except OSError as rollback_exc:
                    _emit(f'ERROR rolling back {moved_new}: {rollback_exc}', outfile, log_file)
            _emit(f'RENAME SET ABORTED: {old_base} -> {new_base} (rolled back)', outfile, log_file)
            return False
        moved.append((old_path, new_path))
        _emit(f'RENAMED FILE: {old_path} -> {new_path}', outfile, log_file)
    return True


def _library_revision() -> str:
    """Installierte bzw. gepinnte Library-Ref für den Lauf-Kopf."""
    ref = os.getenv('MOVIE_NFO_LIB_REF')
    if ref:
        return ref
    try:
        from importlib.metadata import version
        return version('movie-metadata')
    except Exception:
        return 'unbekannt'


def _run_config_lines(source_dir: str, output_file: str, log_path: str, cfg: RunConfig) -> list[str]:
    """Kopfzeilen mit Quell-/Zielverzeichnissen und effektiven Parametern."""
    return [
        f'ADD RATING MODE - scanning {os.path.abspath(source_dir)}',
        'Run-Konfiguration:',
        f'  Quellverzeichnis: {source_dir}',
        f'  Output-Datei: {os.path.abspath(output_file)}',
        f'  Log-Datei: {log_path}',
        f'  rekursiv: {cfg.recursive}',
        f'  Plot-Vergleich (LLM): {cfg.use_plot_similarity}',
        f'  Plot-Vergleichsdaten schreiben: {cfg.write_plot_comparison_data}',
        f'  Rescraping bei Problemen: {cfg.enable_rescraping}',
        f'  NFO neu abrufen (--update-nfo): {cfg.update_nfo}',
        f'  Score ausgeben: {cfg.print_score}',
        f'  Erkannte Metadaten ausgeben: {cfg.print_recognized_meta_data}',
        f'  Änderungsgrund ausgeben: {cfg.print_change_reason}',
        f'  Bewertungen entfernen: {cfg.remove_ratings}',
        f'  Verwaiste Metadaten entfernen: {cfg.remove_orphan_md}',
        f'  Alle NFOs als OK markieren: {cfg.all_nfo_ok}',
        f'  nfostatus zurücksetzen: {cfg.nfostatus_reset}',
        f'  Suche ohne Jahr (--yearless-fallback): {cfg.yearless_fallback}',
        f'  Alte Mehrjahres-Suche (--multilevel-query): {cfg.multilevel_query}',
        f'  max_days: {cfg.max_days}',
        f'  max_days_plot: {cfg.max_days_plot}',
        f'  low-score-threshold: {cfg.low_score_threshold}',
        f'  year-diff-threshold: {cfg.year_diff_threshold}',
        f'  plot_min_words: {cfg.plot_min_words}',
        f'  plot_llm_threshold: {cfg.plot_llm_threshold}',
        f'  llm_candidate_min_score: {cfg.llm_candidate_min_score}',
        f'  max_tokens_deep: {cfg.max_tokens_deep}',
        f'  movie_nfo_lib: {_library_revision()}',
        f'  LLM-Modelle: {describe_llm_models(DEEPMODEL)}',
    ]

def search_path(source_dir, output_file, cfg: RunConfig | None = None, log_file: str | None = None) -> bool:
    """Search for .nfo files in source_dir and optionally recurse into subdirectories."""

    if cfg is None:
        cfg = RunConfig()

    def _normalize_ignored_dir_entry(value):
        entry = (value or '').strip().strip('"\'')
        if not entry:
            return None
        entry = entry.replace('/', os.sep).replace('\\', os.sep).strip()
        entry = entry.strip(os.sep)
        return entry.casefold() if entry else None

    def _load_ignored_directories(base_dir):
        script_dir = os.path.dirname(os.path.abspath(__file__)) if '__file__' in globals() else os.getcwd()
        candidate_paths = []
        for candidate in (
            os.path.join(base_dir, 'ignored_dirs.yaml'),
            os.path.join(script_dir, 'ignored_dirs.yaml'),
            os.path.join(os.getcwd(), 'ignored_dirs.yaml'),
        ):
            normalized_candidate = os.path.normcase(os.path.abspath(candidate))
            if normalized_candidate not in candidate_paths:
                candidate_paths.append(normalized_candidate)

        for config_path in candidate_paths:
            if not os.path.isfile(config_path):
                continue

            ignored = set()
            try:
                with open(config_path, 'r', encoding='utf-8') as handle:
                    for raw_line in handle:
                        line = raw_line.strip()
                        if not line or line.startswith('#'):
                            continue
                        if line.startswith('-'):
                            normalized_entry = _normalize_ignored_dir_entry(line[1:])
                            if normalized_entry:
                                ignored.add(normalized_entry)
                return ignored, config_path
            except Exception as e:
                print(f'WARNING: Could not read ignored directories config {config_path}: {e}')
                return set(), config_path

        return set(), None

    def _is_ignored_directory(dir_path, base_dir, ignored_directories):
        if not ignored_directories:
            return False

        dir_name = os.path.basename(dir_path).strip().casefold()
        if dir_name in ignored_directories:
            return True

        try:
            relative_dir = os.path.relpath(dir_path, base_dir)
        except ValueError:
            relative_dir = dir_name
        relative_dir = relative_dir.replace('/', os.sep).replace('\\', os.sep).strip(os.sep).casefold()
        return relative_dir in ignored_directories
    
    # Validiere source_dir
    if not os.path.exists(source_dir):
        print(f'ERROR: Source directory does not exist: {source_dir}')
        return False
    
    if not os.path.isdir(source_dir):
        print(f'ERROR: Source path is not a directory: {source_dir}')
        return False
    
    # Erstelle Verzeichnisse falls nötig
    try:
        output_dir = os.path.dirname(os.path.abspath(output_file))
        if output_dir:
            os.makedirs(output_dir, exist_ok=True)
        
        # log_path ist standardmäßig im source_dir; containerisierte Aufrufe
        # können ihn über log_file nach /data umleiten (verhindert Root-Ownership
        # bzw. Schreibrechte-Probleme im Media-Share).
        log_path = log_file if log_file else os.path.join(source_dir, 'addrating_log.txt')
        
    except Exception as e:
        print(f'ERROR: Cannot create directories: {e}')
        return False

    ignored_directories, ignored_config_path = _load_ignored_directories(source_dir)
    
    header = 'Datum: ' + datetime.now().strftime('%Y-%m-%d %H:%M:%S') + '\n'
    
    # Öffne Dateien mit Fehlerbehandlung
    try:
        with open(output_file, 'w', encoding='utf-8') as outfile:
            try:
                with (
                    open(log_path, 'a', encoding='utf-8') as log_file,
                    OrderedPlotScan(cfg, outfile, log_file) as jobs,
                ):
                    outfile.write(header)
                    log_file.write(header)

                    # Run-Parameter am Anfang von Output-, Log-Datei und stdout
                    # dokumentieren (Gleiches sieht man im GUI-Stream).
                    for line in _run_config_lines(source_dir, output_file, log_path, cfg):
                        print(line)
                        outfile.write(line + '\n')
                        log_file.write(line + '\n')

                    if ignored_config_path:
                        config_msg = (
                            f'IGNORED DIRECTORIES CONFIG: {ignored_config_path} '
                            f'({len(ignored_directories)} entries)'
                        )
                        print(config_msg)
                        outfile.write(config_msg + '\n')
                        log_file.write(config_msg + '\n')
                    
                    # Verarbeite .nfo Dateien
                    processed_count = 0

                    def completed(path, result, error):
                        nonlocal processed_count
                        if error is None:
                            processed_count += 1
                            return
                        if isinstance(error, APILimitReachedException):
                            error_msg = f'API LIMIT ERREICHT: {error}\nScript wird beendet. Verarbeitete Dateien: {processed_count}\n'
                            print(error_msg)
                            outfile.write(error_msg)
                            log_file.write(error_msg)
                            sys.exit(1)
                        error_msg = f'ERROR processing {path}: {error}\n'
                        print(error_msg)
                        outfile.write(error_msg)
                        log_file.write(error_msg)

                    def raise_error(exc):
                        raise exc

                    def directories():
                        if cfg.recursive:
                            yield from os.walk(source_dir, onerror=raise_error)
                        else:
                            yield source_dir, [], [f for f in os.listdir(source_dir)
                                                   if os.path.isfile(os.path.join(source_dir, f))]

                    dir_iter = directories()

                    # per-directory case-insensitive listing index for the
                    # orphan probe; invalidated after any successful rename
                    dir_listing_cache: dict[str, dict[str, str]] = {}
                    while True:
                        try:
                            root_dir, dirs, files = next(dir_iter)
                        except StopIteration:
                            break
                        except OSError as exc:
                            jobs.flush()
                            _emit(f'ERROR: Cannot list source directory {source_dir}: {exc}', outfile, log_file)
                            return False
                        if cfg.recursive and dirs:
                            kept_dirs = []
                            skipped_dirs = []
                            for directory in dirs:
                                directory_path = os.path.join(root_dir, directory)
                                if _is_ignored_directory(directory_path, source_dir, ignored_directories):
                                    skipped_dirs.append(directory_path)
                                else:
                                    kept_dirs.append(directory)
                            if skipped_dirs:
                                jobs.flush()
                                dirs[:] = kept_dirs
                                for skipped_dir in skipped_dirs:
                                    msg = f'SKIP DIRECTORY: {skipped_dir} (ignored_dirs.yaml)'
                                    print(msg)
                                    outfile.write(msg + '\n')
                                    log_file.write(msg + '\n')

                        for file in files:
                            if file.lower().endswith('.nfo'):
                                if cfg.clean_nfo_filenames:
                                    old_name = file
                                    stem, ext = os.path.splitext(old_name)
                                    cleaned_stem = re.sub(r'^[\s-]+|[\s-]+$', '', stem)

                                    if cleaned_stem:
                                        cleaned_name = cleaned_stem + ext
                                        if cleaned_name != old_name:
                                            jobs.flush()
                                            # adopt the cleaned name only when the
                                            # whole set (nfo included) was renamed
                                            if _rename_cleaned_sibling_set(
                                                root_dir, stem, cleaned_stem,
                                                outfile, log_file,
                                            ):
                                                file = cleaned_name
                                                dir_listing_cache.pop(root_dir, None)

                                nfo_path = os.path.join(root_dir, file)
                                filename = os.path.splitext(os.path.basename(nfo_path))[0]
                                if cfg.remove_orphan_md:
                                    # case-insensitive probe via one directory
                                    # listing: a case-sensitive miss would delete
                                    # live metadata next to an existing video
                                    dir_index = dir_listing_cache.get(root_dir)
                                    if dir_index is None:
                                        try:
                                            dir_index = {name.casefold(): name
                                                         for name in os.listdir(root_dir)}
                                        except OSError as exc:
                                            jobs.flush()
                                            _emit(f'ERROR: Cannot verify video siblings in {root_dir}: {exc}', outfile, log_file)
                                            return False
                                        dir_listing_cache[root_dir] = dir_index
                                    video_exists = any(
                                        (filename + suff).casefold() in dir_index
                                        for suff in VIDEO_SUFFIXES
                                    )
                                    current_nfo_key = os.path.normcase(os.path.abspath(nfo_path))
                                    if not video_exists:
                                        for md_suff in ALL_SUFFIXES:
                                            if md_suff in VIDEO_SUFFIXES:
                                                continue
                                            name = dir_index.get((filename + md_suff).casefold())
                                            if name is None:
                                                continue
                                            md_path = os.path.join(root_dir, name)
                                            # never delete the .nfo being processed
                                            if os.path.normcase(os.path.abspath(md_path)) == current_nfo_key:
                                                continue
                                            jobs.flush()
                                            if os.path.exists(md_path):
                                                try:
                                                    os.remove(md_path)
                                                    msg = f'REMOVED ORPHAN MD: {md_path} (no corresponding video files found)'
                                                    print(msg)
                                                    outfile.write(msg + '\n')
                                                    log_file.write(msg + '\n')
                                                except Exception as e:
                                                    msg = f'ERROR removing orphan MD {md_path}: {e}'
                                                    print(msg)
                                                    outfile.write(msg + '\n')
                                                    log_file.write(msg + '\n')
                                jobs.submit(nfo_path, addrating2xmlfile, completed)

                    jobs.flush()
                    summary = f'\nProcessed {processed_count} .nfo files\n'
                    print(summary)
                    outfile.write(summary)
                    log_file.write(summary)
                    
            except IOError as e:
                print(f'ERROR: Cannot open/write log file {log_path}: {e}')
                return False
                
    except IOError as e:
        print(f'ERROR: Cannot open/write output file {output_file}: {e}')
        return False
    return True



def run_log_description_selftest(test_dir):
    """Run a focused selftest for log description extraction.
    Fails if extracted descriptions contain technical recorder/encoder lines.
    """
    if not os.path.isdir(test_dir):
        print(f'SELFTEST ERROR: Directory not found: {test_dir}')
        return False

    log_files = [
        os.path.join(test_dir, name)
        for name in os.listdir(test_dir)
        if name.lower().endswith(('.log', '.mkv.log'))
    ]

    if not log_files:
        print(f'SELFTEST ERROR: No .log/.mkv.log files found in: {test_dir}')
        return False

    base_paths = sorted({
        os.path.splitext(path)[0].replace('.mkv', '')
        for path in log_files
    })

    technical_marker_pattern = re.compile(
        r'(?:'
        r'^\d{1,2}:\d{2}:\d{2}\s+(?:start|stop|video:|audio:)|'
        r'\btotal\s+size\b|\bavior-go\s+info\b|\bvdr-u\b|'
        r'\boriginalpath:|\brecorded/length:|\bencodeparams:|'
        r'\bmodule\s+results:|\bencoder\s+info:|\boutputpath:|'
        r'\bduration:|\bparameters:'
        r')',
        re.IGNORECASE | re.MULTILINE
    )

    passed = 0
    failed = 0
    print(f'SELFTEST START: log description extraction in {test_dir}')

    for base_path in base_paths:
        meta = _extract_log_metadata(base_path) or {}
        _description = meta.get('description')
        description = (_description if isinstance(_description, str) else '').strip()
        file_label = os.path.basename(base_path)

        has_technical_leak = bool(description and technical_marker_pattern.search(description))
        if has_technical_leak:
            failed += 1
            preview = description[:220].replace('\n', ' ')
            print(f"FAIL: {file_label} - technical lines leaked into description: {preview}")
        else:
            passed += 1
            desc_len = len(description)
            print(f"PASS: {file_label} - description_len={desc_len}, year={meta.get('year')}, country={meta.get('country')}")

    total = passed + failed
    print(f'SELFTEST SUMMARY: total={total}, passed={passed}, failed={failed}')
    return failed == 0



