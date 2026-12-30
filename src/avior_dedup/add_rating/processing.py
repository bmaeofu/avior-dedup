"""add_rating-ui.processing — extracted from add_rating.py.

Contains: addrating2xmlfile. Processing logic unchanged.
"""

# -*- coding: utf-8 -*-
import argparse
import os
import hashlib
from dataclasses import dataclass, replace
from datetime import datetime
from enum import Enum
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
from movie_metadata import llm as llm_runtime
from movie_metadata.config import (
    APILimitReachedException, OMDB_API_KEY, TRAKT_KEY,
    DEEPMODEL, FASTMODEL, LLM_TIMEOUT, DEBUG_LLM_SELECTION,
    max_tokens_fast, max_tokens_deep_expl, RunConfig,
)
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
    CLIENTS, PREFERRED, FALLBACK, client,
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




from movie_metadata.suffixes import ALL_SUFFIXES
from .plot import _plot_needs_update, _extract_movie_ids
from .ratings import fetch_ratings, rating_with_highest_vote, print_existing_ratings, add_ratings_status_tag
from .helpers import _remove_xml_tags, _clear_tags_if_present, _build_nfostatus_marker_text
from .rescrape import start_rescraping


def _changed_tags_from_diff(diff_lines) -> list[str]:
    """Names of XML elements changed in a unified diff, excluding the date tag.

    Used to describe an UPDATED that has no rating-entry changes, so the log
    does not end in a bare "UPDATED: <path> - ".
    """
    tags: set[str] = set()
    for line in diff_lines or ():
        if not line.startswith(('+', '-')) or line.startswith(('+++', '---')):
            continue
        for match in re.finditer(r'<([A-Za-z_][\w.:-]*)', line):
            tags.add(match.group(1))
    tags.discard('nfo_updated')
    return sorted(tags)


def _write_score_tags(root, nfo_score, year_diff, plot_sim_status, plot_sim_score, plot_sim_model=None) -> bool:
    """Synchronize score tags, plot-score provenance, and year difference in the NFO."""
    changed = False

    # nfo_score
    try:
        score_text = f"{float(nfo_score):.2f}"
    except (TypeError, ValueError):
        score_text = str(nfo_score) if nfo_score is not None else ""
    if score_text:
        old = (root.findtext('nfo_score') or '').strip()
        if old != score_text:
            set_tag_text(root, 'nfo_score', score_text, prefer_at_end=True)
            changed = True
    elif _remove_xml_tags(root, ('nfo_score',)):
        changed = True

    # nfo_score_type reflects whether plot similarity affected this score, including reuse of a valid cached result.
    type_val = 'plot' if plot_sim_status in ('llm', 'cached') and plot_sim_score is not None else 'base'
    old_type = (root.findtext('nfo_score_type') or '').strip()
    if old_type != type_val:
        set_tag_text(root, 'nfo_score_type', type_val, prefer_at_end=True)
        changed = True

    # nfo_score_plot_comp is redundant; plot_sim_score is the sole stored plot score.
    if _remove_xml_tags(root, ('nfo_score_plot_comp',)):
        changed = True
    if plot_sim_status == 'llm' and plot_sim_score is not None:
        if plot_sim_model:
            old_model = (root.findtext('plot_sim_score_model') or '').strip()
            if old_model != plot_sim_model:
                set_tag_text(root, 'plot_sim_score_model', plot_sim_model, prefer_at_end=True)
                changed = True
        elif _remove_xml_tags(root, ('plot_sim_score_model',)):
            changed = True
    elif root.findtext('plot_sim_score') is None and _remove_xml_tags(root, ('plot_sim_score_model',)):
        changed = True

    # year_diff — aktualisieren; wenn nicht mehr bestimmbar (None), veralteten Wert entfernen.
    if year_diff is not None:
        diff_text = str(year_diff)
        old_diff = (root.findtext('year_diff') or '').strip()
        if old_diff != diff_text:
            set_tag_text(root, 'year_diff', diff_text, prefer_at_end=True)
            changed = True
    elif _remove_xml_tags(root, ('year_diff',)):
        changed = True

    return changed

def _invalidate_plot_similarity_cache_if_changed(root, previous_plot: str | None) -> bool:
    """Remove an NFO-cached plot score when a rescrape changed its source plot."""
    current_plot = root.findtext('plot')
    if (current_plot or '').strip() == (previous_plot or '').strip():
        return False
    _remove_xml_tags(root, ('plot_sim_score', 'plot_sim_score_date', 'plot_sim_score_model'))
    return True


class RatingStatus(Enum):
    PROCESSED = 'processed'
    FILM_CHANGED = 'film changed'
    SKIPPED = 'skipped'
    FAILED = 'failed'


IMAGE_SUFFIXES = sorted({
    suffix for suffix in ALL_SUFFIXES if suffix.lower().endswith(('.jpg', '.jpeg', '.png'))
} | {'.jpg', '.jpeg', '.png'})


def addrating2xmlfile(path, outfile, log_file, cfg: RunConfig | None = None) -> RatingStatus:

    """
    max_days: Maximale Anzahl Tage seit letzter Aktualisierung. 
              Falls None, wird immer verarbeitet.
    """
    
    if cfg is None:
        cfg = RunConfig()

    filename = os.path.splitext(os.path.basename(path))[0]
    base_path = os.path.splitext(path)[0]

    try:
        tree = ET.parse(path)
        root = tree.getroot()
        # Capture original XML snapshot for change-reason diffs
        try:
            original_xml_lines = ET.tostring(root, encoding='utf-8').decode('utf-8').splitlines()
        except Exception:
            original_xml_lines = None
    except Exception as e:
        print(f'XML parse error for {path}: {e}')
        return RatingStatus.FAILED

    outcome = RatingStatus.PROCESSED
    originaltitle = root.findtext('originaltitle')
    title = root.findtext('title')
    used_source = None
    new_val = None
    new_votes = None
    changed = False
    created_entries = []
    updated_entries = []
    plot_sim_display = "N/A"
   
    ratings_node = insert_ratings_after_originaltitle(root)
    if dedupe_ratings_by_name(ratings_node):
        changed = True
    def_elem, def_val, def_votes = get_rating(ratings_node, 'default')
    imdb_elem, imdb_val, imdb_votes = get_rating(ratings_node, 'imdb')
    tmdb_elem, tmdb_val, tmdb_votes = get_rating(ratings_node, 'themoviedb')
    nfo_plot = root.findtext('plot')
    plot_needs_update = _plot_needs_update(nfo_plot, cfg.plot_min_words)

    # Prüfe das Datums-Tag
    if cfg.max_days is not None and cfg.max_days > 0:
        last_updated = root.findtext('nfo_updated')
        if last_updated is not None:
            try:
                last_date = datetime.strptime(last_updated, '%Y-%m-%d').date()
                today = datetime.now().date()
                days_diff = (today - last_date).days
                
                if days_diff < cfg.max_days:
                    msg = f'SKIP: {path} - aktualisiert vor {days_diff} Tagen (max_days={cfg.max_days})'
                    print(msg)
                    outfile.write(msg + '\n')
                    log_file.write(msg + '\n')
                    print_existing_ratings(ratings_node, path, outfile, log_file)
                    return RatingStatus.SKIPPED
            except ValueError:
                # Ungültiges Datumsformat, trotzdem verarbeiten
                pass
        else:
            # Kein Datum vorhanden, trotzdem verarbeiten
            pass

    manual_match = root.findtext('avior_manual_match') == 'true'
    nfostatus = 'nfo file ok' if manual_match else root.findtext('nfostatus')

    if cfg.remove_ratings:
        removed_count = 0
        for rating_elem in list(ratings_node.findall('rating')):
            ratings_node.remove(rating_elem)
            removed_count += 1

        # Keep metadata up to date even in reset mode.
        update_nfo_updated_date(root)

        ratings_status = root.find('ratings_status')
        if ratings_status is not None:
            root.remove(ratings_status)

        # Defer actual write to centralized writer at function end
        changed = True

        msg = f'REMOVED ALL RATINGS: {path} - removed {removed_count} rating entries'
        print(msg)
        outfile.write(msg + '\n')
        log_file.write(msg + '\n')



    # ============ STEP 1: nfostatus_reset - MUST BE FIRST ============
    # If nfostatus_reset flag is set, reset nfostatus to empty string for ALL files
    if cfg.nfostatus_reset and (nfostatus is not None) and nfostatus.strip() != '' and "nfo file ok" not in nfostatus:
        marker_tag = 'nfostatus'
        marker_text = ''
        set_tag_text(root, marker_tag, marker_text, prefer_at_end=True)

        # Mark as changed; actual write deferred to centralized writer
        changed = True
        etree_indent(root)
        nfostatus = root.findtext('nfostatus')  # Re-read after reset
    else:
        # ============ STEP 2: all_nfo_ok - Only if nfostatus_reset was NOT set ============
        # Only executed if nfostatus_reset was NOT set
        if cfg.all_nfo_ok and (nfostatus is not None and "Check nfo file" in nfostatus):
#        if all_nfo_ok:
            # Mark as "nfo file ok" wenn all_nfo_ok option gesetzt und "Check nfo file" vorhanden
            marker_tag = 'nfostatus'
            marker_text = 'nfo file ok'
            set_tag_text(root, marker_tag, marker_text, prefer_at_end=True)

            # Mark as changed; actual write deferred to centralized writer
            changed = True
            etree_indent(root)
            msg = f'{path} - marked <{marker_tag}> as "nfo file ok" (all_nfo_ok option set)'
            print(msg)
            outfile.write(msg + '\n')
            log_file.write(msg + '\n')
            nfostatus = root.findtext('nfostatus')  # Re-read after change

    # ============ STEP 3 & 4: Similarity-Check (but skip if "nfo file ok" is set) ============
    # After nfostatus_reset: nfostatus="" (empty), so the condition below will be False
    # nfo and txt/log comparison and plot similarity check will be performed (nfostatus != "nfo file ok")
    ratings_result = None
    if nfostatus is not None and "nfo file ok" in nfostatus:
        if not manual_match:
            llm_runtime.before_plot_write()
        print(f'{filename} marked as \"nfo file ok\", continue to rating processing')
    else:
        if nfostatus is not None and "Check nfo file" in nfostatus and not cfg.update_nfo:
            print(f'Skipping: {filename} marked as "check nfo file"')
            return RatingStatus.SKIPPED
        # Wenn plot_needs_update: fetch_ratings vorab, damit compare_nfo_with_external einen vollständigen Plot hat
        if plot_needs_update or cfg.update_nfo:
            ratings_result = fetch_ratings(nfo_path=path) or {}
            fetched_plot = (ratings_result.get("plot") or "").strip()
            if has_min_words(fetched_plot, cfg.plot_min_words):
                plot_elem = root.find('plot')
                if plot_elem is None:
                    plot_elem = ET.SubElement(root, 'plot')
                if (plot_elem.text or "").strip() != fetched_plot:
                    plot_elem.text = fetched_plot
                    changed = True
                    msg = f'UPDATED PLOT: {path} - plot text replaced from API source (pre-fetch for comparison)'
                    print(msg)
                    outfile.write(msg + '\n')
                    log_file.write(msg + '\n')
                    nfo_plot = root.findtext('plot')
                else:
                    msg = f'PLOT OK: {path} - plot already exists and matches API source'
                    print(msg)
                    outfile.write(msg + '\n')
                    log_file.write(msg + '\n')
            else:
                msg = f'NO PLOT FOUND: {path} - fetched plot is empty or too short (minimum number of words required: {cfg.plot_min_words})'
                print(msg)
                outfile.write(msg + '\n')
                log_file.write(msg + '\n')
        # Basis Pfad zur zugehörigen nfo-Datei
        base_path = os.path.splitext(path)[0]  # Pfad ohne Extension
        nfo_score, plot_sim_score, year_diff, plot_sim_status, plot_sim_explanation = compare_nfo_with_external(root, base_path, outfile, log_file, cfg)
        llm_runtime.before_plot_write()
        plot_report_used_time = None
        if plot_sim_status == 'llm':
            time_match = re.search(r"Time deepcompare:\s*([0-9.]+s)", plot_sim_explanation or "")
            if time_match:
                plot_report_used_time = time_match.group(1)
        plot_report_used_instance = None
        plot_report_used_model = None
        if plot_sim_status == 'llm':
            plot_report_used_instance = llm_runtime.comparison_client_key()
            plot_report_used_model = llm_runtime.model_for_client(
                plot_report_used_instance, DEEPMODEL
            )

        # Ermittelten Gesamtscore, Typ (base/plot), Plot-Vergleichs-Score und Jahresdifferenz persistieren.
        if _write_score_tags(root, nfo_score, year_diff, plot_sim_status, plot_sim_score, plot_sim_model=plot_report_used_model):
            changed = True

        

        txt_meta_for_reason = extract_txt_metadata(base_path) or {}
        _description = txt_meta_for_reason.get("description")
        txt_plot_for_reason = (_description if isinstance(_description, str) else "").strip()

        # Rescraping-Pruefung: score < low_score_threshold, year_diff > year_diff_threshold, oder Plot zu kurz
        reason_to_rescrape = []
        if year_diff is not None and year_diff > cfg.year_diff_threshold:
            reason_to_rescrape.append("year_diff")
        if nfo_score < cfg.low_score_threshold:
            reason_to_rescrape.append("low_score")
        if (not has_min_words(nfo_plot, cfg.plot_min_words)) or (not has_min_words(txt_plot_for_reason, cfg.plot_min_words)):
            reason_to_rescrape.append("plot_too_short")

        # If enable_rescraping is set, trigger a full rescrape when crucial metadata
        # are missing entirely (year, actors, ratings). This enforces that metadata
        # populated from TMDb/IMDb replace missing video/text-derived values.
        try:
            if getattr(cfg, 'enable_rescraping', False):
                missing_meta = []
                existing_year = (root.findtext('year') or '').strip()
                if not existing_year:
                    missing_meta.append('year')
                existing_actors = [a for a in root.findall('actor') if (a.findtext('name') or '').strip()]
                if not existing_actors:
                    missing_meta.append('actors')
                ratings_check_node = root.find('ratings')
                has_ratings = False
                if ratings_check_node is not None:
                    for r in ratings_check_node.findall('rating'):
                        if (r.findtext('value') or '').strip():
                            has_ratings = True
                            break
                if not has_ratings:
                    missing_meta.append('ratings')

                if missing_meta:
                    reason_to_rescrape.append('missing_metadata')
                    msg = f'MISSING METADATA TRIGGER: {path} - missing={missing_meta} -> scheduling full rescrape'
                    print(msg)
                    outfile.write(msg + '\n')
                    log_file.write(msg + '\n')
        except Exception:
            pass

        rescrape_needed = nfostatus != "nfo file ok" and bool(reason_to_rescrape)

        # If LLM was used for plot comparison, recompute-and-report the final score
        # and set nfostatus depending on low_score_threshold.
        if plot_sim_status == 'llm':
            try:
                msg = f'LLM plot comparison updated score: {nfo_score:.2f} (plot_sim={plot_sim_score})'
            except Exception:
                msg = f'LLM plot comparison updated score: {nfo_score} (plot_sim={plot_sim_score})'
            print(msg)
            outfile.write(msg + '\n')
            log_file.write(msg + '\n')

            if plot_sim_score is not None:
                marker_tag = 'plot_sim_score'
                marker_text = f'{float(plot_sim_score):.4f}'
                marker_elem = root.find(marker_tag)
                last_plot_sim_score = None

                if marker_elem is not None and (marker_elem.text or '').strip() != '':
                    text = (marker_elem.text or '').strip()
                    if text:
                        try:
                            last_plot_sim_score = float(text)
                        except (TypeError, ValueError):
                            last_plot_sim_score = None
                    else:
                        last_plot_sim_score = None

                if last_plot_sim_score is None or abs(last_plot_sim_score - float(plot_sim_score)) > 1e-6:
                    set_tag_text(root, marker_tag, marker_text, prefer_at_end=True)
                    date_marker_tag = 'plot_sim_score_date'
                    date_marker_text = datetime.now().strftime('%Y-%m-%d')
                    set_tag_text(root, date_marker_tag, date_marker_text, prefer_at_end=True)
                    update_nfo_updated_date(root)
                    etree_indent(root)
                    changed = True
                elif last_plot_sim_score is not None:
                    #msg = f'LLM plot comparison score unchanged: {nfo_score:.2f} (plot_sim={plot_sim_score})'
                    date_marker_tag = 'plot_sim_score_date'
                    date_marker_text = datetime.now().strftime('%Y-%m-%d')
                    set_tag_text(root, date_marker_tag, date_marker_text, prefer_at_end=True)
                    changed = True
                    #print(msg)
                    #outfile.write(msg + '\n')
                    #log_file.write(msg + '\n')

            if nfo_score >= cfg.low_score_threshold:
                # Do NOT set 'nfo file ok' automatically here; that flag
                # may only be set manually or via the --all-nfo-ok option.
                # Leave existing nfostatus unchanged when score is acceptable.
                pass
            else:
                plot_sim_display = f"{float(plot_sim_score):.4f}" if plot_sim_score is not None else "N/A"
                marker_text = _build_nfostatus_marker_text(
                    reason_to_rescrape,
                    year_diff,
                    plot_sim_score,
                    plot_sim_display,
                    nfo_score,
                    cfg.low_score_threshold,
                )
                if marker_text:
                    set_tag_text(root, 'nfostatus', marker_text, prefer_at_end=True)
                else:
                    _remove_xml_tags(root, ('nfostatus',))
                    update_nfo_updated_date(root)
                    etree_indent(root)
                    changed = True

        if rescrape_needed and cfg.enable_rescraping:
            plot_before_rescrape = root.findtext('plot')
            rescrape_result = start_rescraping(
                root,
                tree,
                path,
                base_path,
                nfo_score,
                outfile,
                log_file,
                cfg,
                reason_to_rescrape=reason_to_rescrape,
            )
            rescrape_ok = bool(rescrape_result.get("ok"))
            rescrape_nfo_changed = bool(rescrape_result.get("nfo_changed"))
            rescrape_film_changed = bool(rescrape_result.get("film_changed"))
            if not rescrape_ok:
                outcome = RatingStatus.FAILED

            if rescrape_ok and rescrape_nfo_changed:
                if rescrape_film_changed:
                    # Wenn sich der Film geändert hat, sollten auch alle Bilddateien gelöscht werden, da sie ja zum alten Film gehören
                    outcome = RatingStatus.FILM_CHANGED
                    for suffix in IMAGE_SUFFIXES:
                        if suffix.startswith(('.', '-')):
                            candidate_path = f'{base_path}{suffix}'
                        else:
                            candidate_path = f'{base_path}.{suffix}'
                        if os.path.exists(candidate_path):
                            try:
                                os.remove(candidate_path)
                                msg = f'REMOVED IMAGE: {candidate_path} - removed due to rescraping'
                                print(msg)
                                outfile.write(msg + '\n')
                                log_file.write(msg + '\n')
                            except Exception as e:
                                msg = f'ERROR removing image {candidate_path}: {e}'
                                print(msg)
                                outfile.write(msg + '\n')
                                log_file.write(msg + '\n')

                # Ein geänderter NFO-Plot macht den zuvor berechneten Score ungültig.
                nfo_plot = root.findtext('plot')
                plot_changed = _invalidate_plot_similarity_cache_if_changed(root, plot_before_rescrape)

                # NFO wurde geaendert — nochmal bewerten mit den neuen Daten.
                # Dabei .plot.txt immer aktualisieren, damit die Vergleichsdatei
                # den neuen, rescrapten Stand widerspiegelt.
                refresh_cfg = replace(cfg, write_plot_comparison_data=True)
                reuse_plot_provenance = not plot_changed and plot_sim_status == 'llm'
                nfo_score, plot_sim_score, year_diff, plot_sim_status, _ = compare_nfo_with_external(
                    root,
                    base_path,
                    outfile,
                    log_file,
                    refresh_cfg,
                    plot_report_used_instance=(plot_report_used_instance if reuse_plot_provenance else None),
                    plot_report_used_model=(plot_report_used_model if reuse_plot_provenance else None),
                    plot_report_used_time=(plot_report_used_time if reuse_plot_provenance else None),
                )
                # Score-Tags nach dem Rescrape-Refresh auf den finalen Stand aktualisieren.
                refresh_plot_model = (
                    llm_runtime.model_for_client(llm_runtime.comparison_client_key(), DEEPMODEL)
                    if plot_sim_status == 'llm'
                    else None
                )
                if _write_score_tags(
                    root,
                    nfo_score,
                    year_diff,
                    plot_sim_status,
                    plot_sim_score,
                    plot_sim_model=refresh_plot_model,
                ):
                    changed = True
                txt_meta_for_reason = extract_txt_metadata(base_path) or {}
                _description = txt_meta_for_reason.get("description")
                txt_plot_for_reason = (_description if isinstance(_description, str) else "").strip()
                # Rescraping-Pruefung: score < low_score_threshold, year_diff > year_diff_threshold, oder Plot zu kurz
                reason_to_rescrape = []
                if year_diff is not None and year_diff > cfg.year_diff_threshold:
                    reason_to_rescrape.append("year_diff")
                if nfo_score < cfg.low_score_threshold:
                    reason_to_rescrape.append("low_score")
                if (not has_min_words(nfo_plot, cfg.plot_min_words)) or (not has_min_words(txt_plot_for_reason, cfg.plot_min_words)):
                    reason_to_rescrape.append("plot_too_short")

                rescrape_needed = nfostatus != "nfo file ok" and bool(reason_to_rescrape)

                msg = f'RESCRAPE SCORE: {path} - new nfo_score={nfo_score:.2f}'
                print(msg)
                outfile.write(msg + '\n')
                log_file.write(msg + '\n')

                # Keep rescrape_status in sync with the freshly recomputed score.
                rescrape_status_elem = root.find('rescrape_status')
                if rescrape_status_elem is not None:
                    get_or_create_tag(root, 'rescrape_status', prefer_at_end=True)
                    current_rescrape_status = (rescrape_status_elem.text or '').strip()
                    new_score_text = f'new_score={nfo_score:.2f}'
                    if current_rescrape_status:
                        if 'new_score=' in current_rescrape_status:
                            updated_rescrape_status = re.sub(
                                r'new_score=\d+(?:\.\d+)?',
                                new_score_text,
                                current_rescrape_status,
                            )
                        elif current_rescrape_status.endswith(')'):
                            updated_rescrape_status = current_rescrape_status[:-1] + f', {new_score_text})'
                        else:
                            updated_rescrape_status = current_rescrape_status + f' ({new_score_text})'

                        if updated_rescrape_status != current_rescrape_status:
                            set_tag_text(root, 'rescrape_status', updated_rescrape_status, prefer_at_end=True)

                if plot_sim_score is not None:
                    plot_sim_display_after_rescrape = f"{float(plot_sim_score):.4f}"
                else:
                    plot_sim_display_after_rescrape = "N/A"

                marker_text = _build_nfostatus_marker_text(
                    reason_to_rescrape,
                    year_diff,
                    plot_sim_score,
                    plot_sim_display_after_rescrape,
                    nfo_score,
                    cfg.low_score_threshold,
                )
                marker_tag = 'nfostatus'
                if marker_text:
                    set_tag_text(root, marker_tag, marker_text, prefer_at_end=True)
                else:
                    _remove_xml_tags(root, (marker_tag,))

                update_nfo_updated_date(root)
                etree_indent(root)
                changed = True

                if marker_text:
                    msg = f'nfostatus: {path} - {marker_text}'
                    print(msg)
                    outfile.write(msg + '\n')
                    log_file.write(msg + '\n')
                else:
                    # Use helper to clear tags and print appropriate message(s)
                    cleared, had = _clear_tags_if_present(root, tree, path, outfile, log_file, ('nfostatus', 'rescrape_status', 'rescrape_date'))
                    if cleared:
                        changed = True
                # Weiter mit normalem Rating-Processing (kein return)

            elif rescrape_ok and not rescrape_nfo_changed:
                msg = f'RESCRAPE NO-CHANGE: {path} - workflow ok, but no NFO change (film_changed={rescrape_film_changed})'
                print(msg)
                outfile.write(msg + '\n')
                log_file.write(msg + '\n')

            if rescrape_ok and rescrape_nfo_changed:
                if plot_sim_score is not None:
                    plot_sim_display_after_rescrape = f"{float(plot_sim_score):.4f}"
                else:
                    plot_sim_display_after_rescrape = "N/A"

                marker_text = _build_nfostatus_marker_text(
                    reason_to_rescrape,
                    year_diff,
                    plot_sim_score,
                    plot_sim_display_after_rescrape,
                    nfo_score,
                    cfg.low_score_threshold,
                )
                marker_tag = 'nfostatus'
                if marker_text:
                    set_tag_text(root, marker_tag, marker_text, prefer_at_end=True)
                    update_nfo_updated_date(root)
                    etree_indent(root)
                    changed = True
                    msg = f'NFOSTATUS: {path} - {marker_text}'
                    print(msg)
                    outfile.write(msg + '\n')
                    log_file.write(msg + '\n')
                else:
                    cleared, had = _clear_tags_if_present(root, tree, path, outfile, log_file, ('nfostatus', 'rescrape_status', 'rescrape_date'))
                    if cleared:
                        changed = True

        if rescrape_needed and cfg is not None and not cfg.enable_rescraping:
            # Nur wenn NICHT rescraped wurde: altes Verhalten fuer low-score Faelle

            if plot_sim_score is not None:
                plot_sim_display = f"{float(plot_sim_score):.4f}"
            else:
                plot_sim_display = "N/A"

            marker_text = _build_nfostatus_marker_text(
                reason_to_rescrape,
                year_diff,
                plot_sim_score,
                plot_sim_display,
                nfo_score,
                cfg.low_score_threshold,
            )
            marker_tag = 'nfostatus'
            if marker_text:
                set_tag_text(root, marker_tag, marker_text, prefer_at_end=True)
                update_nfo_updated_date(root)
                etree_indent(root)

                # Early exit path: write only if actual XML diff exists
                try:
                    new_xml_lines = ET.tostring(root, encoding='utf-8').decode('utf-8').splitlines()
                    diff_lines = list(difflib.unified_diff(original_xml_lines or [], new_xml_lines, fromfile='before', tofile='after', lineterm=''))
                except Exception:
                    diff_lines = ['__diff_failed__']

                if diff_lines:
                    try:
                        if not persist_nfo_and_refresh(tree, path, base_path, root, outfile, log_file, cfg):
                            return RatingStatus.FAILED
                    except Exception:
                        return RatingStatus.FAILED
                    changed = True

                msg = f'NFOSTATUS: {path} - {marker_text}'
                print(msg)
                outfile.write(msg + '\n')
                log_file.write(msg + '\n')
                return outcome  # Ratings werden hier nicht abgefragt
            else:
                cleared, had = _clear_tags_if_present(root, tree, path, outfile, log_file, ('nfostatus', 'rescrape_status', 'rescrape_date'))
                if cleared:
                    changed = True

        else:
            # Clear the tags if present and print an appropriate message
            cleared, had = _clear_tags_if_present(root, tree, path, outfile, log_file, ('nfostatus', 'rescrape_status', 'rescrape_date'))
            if cleared:
                changed = True

    # ... hier folgen alle bisherigen Rating-Updates (IMDb, TMDB, Default-Handling usw.) ...
    # für die Vollversion einfach den bisherigen Code nach dieser Stelle einfügen
    maxrating, maxvalue, maxvotes=rating_with_highest_vote(ratings_node)  # Get current rating with highest votes before any changes

    ratings_snapshot_before = None
    rating_query = (
        cfg.update_nfo or def_elem is not None or
        ((imdb_elem is None or imdb_val == 0) and (tmdb_elem is None or tmdb_val == 0))
        or (maxrating is not None and maxvotes is not None and maxvotes < 10)
        or plot_needs_update
    )
    if rating_query and manual_match:
        from ..scraper.manual_nfo import apply_manual_ratings

        ratings_result = fetch_ratings(nfo_path=path)
        if ratings_result.get('error'):
            msg = f"ERROR: {path} - {ratings_result['error']}"
            print(msg)
            outfile.write(msg + '\n')
            log_file.write(msg + '\n')
            return RatingStatus.FAILED
        ratings_snapshot_before = ET.tostring(ratings_node, encoding='unicode')
        apply_manual_ratings(
            ratings_node, tmdb_rating=ratings_result['tmdb_rating'], tmdb_votes=ratings_result['tmdb_votes'],
            imdb_rating=ratings_result['imdb_rating'], imdb_votes=ratings_result['imdb_votes'],
        )
    elif rating_query:
        if ratings_result is None:
            ratings_result = fetch_ratings(nfo_path=path) or {}

        # Zustand der Rating-Einträge vor dem Abfrage-Update merken, damit danach
        # feststellbar ist, ob ein Abruf wirklich einen Eintrag geändert hat.
        ratings_snapshot_before = ET.tostring(ratings_node, encoding='unicode')

        # Missing IDs in NFO anlegen, wenn durch fetch_ratings verfügbar.
        def _preferred_uniqueid_insert_index():
            children = list(root)
            for idx in range(len(children) - 1, -1, -1):
                if children[idx].tag == 'uniqueid':
                    return idx + 1

            id_elem = root.find('id')
            if id_elem is not None:
                return children.index(id_elem) + 1

            first_genre = root.find('genre')
            if first_genre is not None:
                return children.index(first_genre)

            return len(children)

        def _ensure_uniqueid(uid_type: str, uid_value: object, is_default: bool = False) -> tuple[bool, bool]:
            """Ensure one uniqueid and return (changed, was_missing)."""
            text_value = str(uid_value).strip() if uid_value is not None else ""
            elem = next(
                (u for u in root.findall('uniqueid') if (u.get('type') or '').lower() == uid_type),
                None,
            )
            was_missing = elem is None or not (elem.text or '').strip()
            if not text_value:
                return False, was_missing

            if elem is None:
                attrs = {'type': uid_type}
                if is_default:
                    attrs['default'] = 'true'
                elem = ET.Element('uniqueid', attrs)
                elem.text = text_value
                root.insert(_preferred_uniqueid_insert_index(), elem)
                return True, True

            if not (elem.text or '').strip():
                elem.text = text_value
                if is_default:
                    elem.set('default', 'true')
                return True, True

            return False, False

        for uid_type, result_key, is_default in (
            ('imdb', 'imdb_id', True),
            ('tmdb', 'tmdb_id', False),
        ):
            changed_id, was_missing = _ensure_uniqueid(
                uid_type, ratings_result.get(result_key), is_default=is_default
            )
            if was_missing:
                if changed_id:
                    msg = f'UNIQUEID UPDATED: {path} - {uid_type} ergänzt ({ratings_result.get(result_key)})'
                else:
                    msg = f'UNIQUEID MISSING: {path} - {uid_type} konnte nicht ergänzt werden (kein API-Wert)'
                print(msg)
                outfile.write(msg + '\n')
                log_file.write(msg + '\n')
            if changed_id:
                changed = True

        # Plot ergänzen, wenn im NFO leer oder zu kurz (<10 Worte)
        # Re-evaluate: Pre-fetch könnte den Plot bereits aktualisiert haben
        plot_needs_update = _plot_needs_update(root.findtext('plot'), min_words=cfg.plot_min_words)
        fetched_plot = (ratings_result.get("plot") or "").strip()
        if plot_needs_update and has_min_words(fetched_plot, cfg.plot_min_words):
            plot_elem = root.find('plot')
            if plot_elem is None:
                plot_elem = ET.SubElement(root, 'plot')
            old_plot = (plot_elem.text or "").strip()
            if old_plot != fetched_plot:
                plot_elem.text = fetched_plot
                changed = True
                msg = f'UPDATED PLOT: {path} - plot text replaced from API source'
                print(msg)
                outfile.write(msg + '\n')
                log_file.write(msg + '\n')
                nfo_plot = root.findtext('plot')
            else:
                msg = f'PLOT OK: {path} - plot already exists and matches API source'
                print(msg)
                outfile.write(msg + '\n')
                log_file.write(msg + '\n')
        elif plot_needs_update:
            msg = f'NO PLOT FOUND: {path} - fetched plot is too short or empty (< 10 words)'
            print(msg)
            outfile.write(msg + '\n')
            log_file.write(msg + '\n')

        if nfostatus!="nfo file ok" and (nfo_plot is None or not has_min_words(nfo_plot, cfg.plot_min_words)):  # Wenn Plot leer oder zu kurz -> Check
            marker_tag = 'nfostatus'
            current_infostatus=root.findtext(marker_tag)
            if current_infostatus and "(score=" in current_infostatus:
                # Bereits markiert, füge Score und Plot-Similarity hinzu
                marker_text = f'{current_infostatus} (score={nfo_score} plot_sim={plot_sim_display})'
                # msg = f'UPDATED MARKER: {path} - updated <{marker_tag}> to: {marker_text}'
                #print(msg)
                #outfile.write(msg + '\n')
                #log_file.write(msg + '\n')
            else:
                marker_text = f'Check nfo file (plot is empty or too short)'
            set_tag_text(root, marker_tag, marker_text, prefer_at_end=True)
            update_nfo_updated_date(root)
            etree_indent(root)
            changed = True
            msg = f'{path} - {marker_text}'
            print(msg)
            outfile.write(msg + '\n')
            log_file.write(msg + '\n')

        """
        if nfo_score < cfg.low_score_threshold:  # Threshold definieren, z.B. <10 Punkte -> Check
            marker_tag = 'nfostatus'
            current_infostatus=root.findtext(marker_tag)
            if current_infostatus and "plot is empty or too short" in current_infostatus:
                # Bereits markiert, füge Score und Plot-Similarity hinzu
                marker_text = f'{current_infostatus} (score={nfo_score} plot_sim={plot_sim_display})'
                # msg = f'UPDATED MARKER: {path} - updated <{marker_tag}> to: {marker_text}'
                #print(msg)
                #outfile.write(msg + '\n')
                #log_file.write(msg + '\n')
            else:
                marker_text = f'Check nfo file (score={nfo_score} plot_sim={plot_sim_display})'
            if root.find(marker_tag) is None:
                ET.SubElement(root, marker_tag).text = marker_text
            else:
                root.find(marker_tag).text = marker_text
            update_nfo_updated_date(root)
            etree_indent(root)
            tree.write(path, encoding='utf-8', xml_declaration=True)
            msg = f'LOW SCORE: {path} - {marker_text}'
            print(msg)
            outfile.write(msg + '\n')
            log_file.write(msg + '\n')
            return  # Ratings werden hier nicht abgefragt
        """

        # only update if we find better ones (more votes or significantly different value)
        # 1. IMDb
        new_imdb_val = ratings_result.get("imdb_rating")
        new_imdb_votes = ratings_result.get("imdb_votes")

        if new_imdb_val and new_imdb_val > 0:
            used_source = 'imdb'
            if imdb_elem is None:
                imdb_elem, _created, _changed = upsert_rating(
                    ratings_node,
                    name='imdb',
                    max_value='10',
                    value=new_imdb_val,
                    votes=new_imdb_votes or 0,
                    is_default=True,
                )
                created_entries.append(('imdb', new_imdb_val, new_imdb_votes))
                changed |= _changed
            else:
                # update existing only if different
                if new_imdb_votes is not None and new_imdb_votes > imdb_votes:
                    try:
                        if abs((new_imdb_val or 0) - imdb_val) > 1e-6 or new_imdb_votes > imdb_votes:
                            updated_entries.append(('imdb', imdb_val, new_imdb_val, imdb_votes, new_imdb_votes))
                            changed = True
                    except Exception:
                        updated_entries.append(('imdb', imdb_val, new_imdb_val, imdb_votes, new_imdb_votes))
                        changed = True

            if changed and imdb_elem is not None:
                imdb_elem, _created, _changed = upsert_rating(
                    ratings_node,
                    name='imdb',
                    max_value='10',
                    value=new_imdb_val,
                    votes=new_imdb_votes or 0,
                    is_default=True,
                )
                changed |= _changed
            else:
                is_default = ' (default)' if imdb_elem.get('default') == 'true' else ''
                msg = f'OK:\t{path}\timdb={imdb_val}\tvotes={imdb_votes}{is_default}'
                print(msg)
                outfile.write(msg + '\n')
                log_file.write(msg + '\n')

        # 2. TMDB
        new_tmdb_val = ratings_result.get("tmdb_rating")
        new_tmdb_votes = ratings_result.get("tmdb_votes")

        if new_tmdb_val and new_tmdb_val > 0:
            used_source = 'themoviedb'
            if tmdb_elem is None:
                tmdb_elem, _created, _changed = upsert_rating(
                    ratings_node,
                    name='themoviedb',
                    max_value='10',
                    value=new_tmdb_val,
                    votes=new_tmdb_votes or 0,
                    is_default=False,
                )
                created_entries.append(('themoviedb', new_tmdb_val, new_tmdb_votes))
                changed |= _changed
            else:
                # update existing only if different
                if new_tmdb_votes is not None and new_tmdb_votes > tmdb_votes:
                    try:
                        if abs((new_tmdb_val or 0) - tmdb_val) > 1e-6 or new_tmdb_votes != tmdb_votes:
                            updated_entries.append(('themoviedb', tmdb_val, new_tmdb_val, tmdb_votes, new_tmdb_votes))
                            changed = True
                    except Exception:
                        updated_entries.append(('themoviedb', tmdb_val, new_tmdb_val, tmdb_votes, new_tmdb_votes))
                        changed = True

            if changed and tmdb_elem is not None:
                tmdb_elem, _created, _changed = upsert_rating(
                    ratings_node,
                    name='themoviedb',
                    max_value='10',
                    value=new_tmdb_val,
                    votes=new_tmdb_votes or 0,
                    is_default=False,
                )
                changed |= _changed
            else:
                is_default = ' (default)' if tmdb_elem.get('default') == 'true' else ''
                msg = f'OK:\t{path}\tthemoviedb={tmdb_val}\tvotes={tmdb_votes}{is_default}'
                print(msg)
                outfile.write(msg + '\n')
                log_file.write(msg + '\n')

    # Ensure correct default="true" on highest votes rating
    default_changed, default_rating, default_value, default_votes = set_default_to_highest_votes(ratings_node)
    if default_changed:
        changed = True

    # Hat der TMDb/OMDb-Abruf die Rating-Einträge tatsächlich verändert?
    ratings_changed_by_query = bool(
        rating_query
        and ratings_snapshot_before is not None
        and ET.tostring(ratings_node, encoding='unicode') != ratings_snapshot_before
    )
    
    if manual_match:
        changed |= ratings_changed_by_query
    if default_changed and default_rating:
        msg = f'CHANGED DEFAULT:\t{path}\tnew default:\t{default_rating}={default_value:.6f}\tvotes={default_votes}'
        print(msg)
        outfile.write(msg + '\n')
        log_file.write(msg + '\n')

    # Entferne <rating name="default"> wenn es nicht default="true" hat
    removed_default = False
    for r in list(ratings_node.findall('rating')):
        if (r.get('name') or '').lower() == 'default' and r.get('default') != 'true':
            # Prüfe ob es ein anderes Rating mit default="true" gibt
            has_other_default = False
            for other in ratings_node.findall('rating'):
                if other is not r and other.get('default') == 'true':
                    has_other_default = True
                    break
            
            # Nur entfernen wenn es ein anderes Rating mit default="true" gibt
            if has_other_default:
                ratings_node.remove(r)
                removed_default = True

    if removed_default:
        changed = True
        # Finde das neue Default-Rating
        default_rating = None
        for r in ratings_node.findall('rating'):
            if r.get('default') == 'true':
                default_rating = r.get('name')
                break
        
        if default_rating:
            msg = f'REMOVED: <rating name="default"> from {path} - new default: {default_rating}'
        else:
            msg = f'REMOVED: <rating name="default"> from {path} - no default rating set'
        
        print(msg)
        outfile.write(msg + '\n')
        log_file.write(msg + '\n')

    no_ratings = (
        ratings_node.find('rating') is None if manual_match else
        not created_entries and not updated_entries and (imdb_val == 0 or imdb_elem is None)
        and (tmdb_val == 0 or tmdb_elem is None)
    )
    if changed:
        # Ein durch TMDb/OMDb-Abruf geänderter Rating-Eintrag wird mit dem
        # heutigen Datum dokumentiert.
        if ratings_changed_by_query:
            today_str = datetime.now().strftime('%Y-%m-%d')
            if (root.findtext('ratings_updated') or '').strip() != today_str:
                set_tag_text(root, 'ratings_updated', today_str, prefer_at_end=True)

        # Update nfo_updated date
        update_nfo_updated_date(root)

        if no_ratings and (def_val == 0 or def_elem is None):
            add_ratings_status_tag(root, ratings_node, "no ratings found")
        else:
            # Entferne den ratings_status Tag, wenn er existiert, da jetzt Bewertungen gefunden wurden
            ratings_status = root.find('ratings_status')
            if ratings_status is not None:
                root.remove(ratings_status)

        # Compute XML diff against original snapshot; only persist and print UPDATED if there is a real diff
        change_diff = None
        has_real_change = True
        if original_xml_lines is not None:
            try:
                new_xml = ET.tostring(root, encoding='utf-8').decode('utf-8')
                new_xml_lines = new_xml.splitlines()
                diff_lines = list(difflib.unified_diff(original_xml_lines, new_xml_lines, fromfile='before', tofile='after', lineterm=''))
                if diff_lines:
                    change_diff = diff_lines
                    has_real_change = True
                else:
                    has_real_change = False
            except Exception:
                # If diff computation fails, fall back to assuming change to avoid losing updates
                has_real_change = True

        if not has_real_change:
            # No actual XML changes -> treat as no update
            changed = False
        else:
            # Persist changes mit ElementTree
            try:
                etree_indent(root)
                if manual_match:
                    write_xml_tree(tree, path)
                elif not persist_nfo_and_refresh(tree, path, base_path, root, outfile, log_file, cfg):
                    return RatingStatus.FAILED
            except Exception as e:
                msg = f'ERROR writing {path}: {e}'
                print(msg)
                outfile.write(msg + '\n')
                log_file.write(msg + '\n')
                return RatingStatus.FAILED

            # Build status message: list created and updated entries
            parts = []
            for c in created_entries:
                parts.append(f'ADDED {c[0]}={c[1]:.6f} votes={c[2]}')
            for u in updated_entries:
                parts.append(f'UPDATED {u[0]} {u[1]:.6f}->{u[2]:.6f} votes {u[3]}->{u[4]}')
            if not parts and change_diff:
                changed_tags = _changed_tags_from_diff(change_diff)
                parts.append(
                    'geänderte Tags: ' + ', '.join(changed_tags)
                    if changed_tags
                    else 'nur nfo_updated'
                )

            msg = f'UPDATED: {path} - ' + '; '.join(parts)
            print(msg)
            outfile.write(msg + '\n')
            log_file.write(msg + '\n')
            if change_diff and getattr(cfg, 'print_change_reason', False):
                hdr = f'CHANGE_REASON: {path} - diff (unified):'
                print(hdr)
                outfile.write(hdr + '\n')
                log_file.write(hdr + '\n')
                for line in change_diff:
                    print(line)
                    outfile.write(line + '\n')
                    log_file.write(line + '\n')
    else:
        # Nur wenn keine IMDb und keine TMDB Ratings gefunden wurden
        if no_ratings:
            if def_elem is not None and def_val > 0:
                msg = f'NO NEW RATING: {path}'
            else:
                # Update nfo_updated date
                update_nfo_updated_date(root)
                add_ratings_status_tag(root, ratings_node, "no ratings found")
                # Persist changes mit ElementTree only if XML actually changed
                try:
                    new_xml_lines = ET.tostring(root, encoding='utf-8').decode('utf-8').splitlines()
                    diff_lines = list(difflib.unified_diff(original_xml_lines or [], new_xml_lines, fromfile='before', tofile='after', lineterm=''))
                except Exception:
                    diff_lines = ['__diff_failed__']

                if diff_lines:
                    try:
                        etree_indent(root)
                        if manual_match:
                            write_xml_tree(tree, path)
                        elif not persist_nfo_and_refresh(tree, path, base_path, root, outfile, log_file, cfg):
                            return RatingStatus.FAILED
                    except Exception as e:
                        msg = f'ERROR writing {path}: {e}'
                        print(msg)
                        outfile.write(msg + '\n')
                        log_file.write(msg + '\n')
                        return RatingStatus.FAILED
                msg = f'NO RATING FOUND: {path}'
            print(msg)
            outfile.write(msg + '\n')
            log_file.write(msg + '\n')
    
    print_existing_ratings(ratings_node, path, outfile, log_file)
    return outcome



