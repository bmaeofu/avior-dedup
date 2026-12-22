"""add_rating-ui.rescrape — extracted from add_rating.py.

Contains: start_rescraping. Processing logic unchanged.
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
from movie_metadata.text_utils import (
    read_text, has_min_words, normalize_title, similarity,
    parse_runtime, extract_description, add_title_candidate,
    is_quality_tag, strip_quality_tags,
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
    fetch_omdb_imdb_data_with_fallback,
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
    STATUS_TAGS_AT_END, validate_movie_artwork_root,
    dedupe_ratings_by_name, get_rating,
)
from movie_metadata.candidates import (
    search_tmdb_candidates_for_titles,
    find_matching_candidate_with_year_fallback,
    find_matching_candidate_by_title_contains_plot_fallback,
    find_matching_candidate_single_query,
)




from .helpers import _remove_xml_tags
from .plot import _extract_movie_ids, score_movie
from .ratings import fetch_ratings

def _set_artwork_from_tmdb(
    root: ET.Element, tmdb_detail: dict[str, Any], omdb_poster_url: str | None = None
) -> bool:
    """Validiert/repariert Film-Artwork über den zentralen Library-Validator."""
    return validate_movie_artwork_root(root, tmdb_detail, omdb_poster_url)


def _download_artwork(tmdb_detail: dict[str, Any], base_path: str, outfile, log_file) -> bool:
    """Download current TMDb poster/fanart beside the NFO atomically."""
    import urllib.error
    import urllib.request

    downloaded = False
    artwork = (
        ('poster_path', '-poster.jpg', 'poster'),
        ('backdrop_path', '-fanart.jpg', 'fanart'),
    )
    for detail_key, suffix, label in artwork:
        image_path = (tmdb_detail.get(detail_key) or '').strip()
        if not image_path:
            continue
        url = f'https://image.tmdb.org/t/p/original{image_path}'
        target = f'{base_path}{suffix}'
        temporary = f'{target}.tmp'
        try:
            request = urllib.request.Request(url, headers={'User-Agent': 'add-rating-ui/1.0'})
            with urllib.request.urlopen(request, timeout=30) as response, open(temporary, 'wb') as output:
                while chunk := response.read(1024 * 1024):
                    output.write(chunk)
            os.replace(temporary, target)
            downloaded = True
            msg = f'ARTWORK UPDATED: {target}'
            print(msg)
            outfile.write(msg + '\\n')
            log_file.write(msg + '\\n')
        except (OSError, urllib.error.URLError, TimeoutError) as exc:
            try:
                if os.path.exists(temporary):
                    os.remove(temporary)
            except OSError:
                pass
            msg = f'ARTWORK ERROR: {target}: {exc}'
            print(msg)
            outfile.write(msg + '\\n')
            log_file.write(msg + '\\n')

    return downloaded


def start_rescraping(root, tree, path, base_path, nfo_score, outfile, log_file, cfg: RunConfig | None = None, reason_to_rescrape=None):
    """Rescraping: Sucht den richtigen Film basierend auf .txt/.log-Daten und aktualisiert die NFO.
    Returns dict with:
      ok: workflow success
      nfo_changed: NFO content changed and written
      film_changed: matched movie changed (e.g. IMDb/TMDB identity changed)
    """

    if cfg is None:
        cfg = RunConfig()

    result = {
        "ok": False,
        "nfo_changed": False,
        "nfostati_changed": False,
        "film_changed": False,
    }
    nfo_change_log_entries = []
    nfostati_changed = False

    reason_set = set(reason_to_rescrape or [])
    if not reason_set:
        reason_set = {"low_score"}

    do_full_rescrape = bool(reason_set & {"low_score", "year_diff", "missing_metadata"})
    do_plot_update = do_full_rescrape or ("plot_too_short" in reason_set)
    do_metadata_update = do_full_rescrape
    do_rating_update = do_full_rescrape
    do_people_update = do_full_rescrape
    forced_full_rescrape = False

    reason_text = ",".join(sorted(reason_set))
    msg = f'RESCRAPE START: {path} - reason={reason_text}'
    print(msg)
    outfile.write(msg + '\n')
    log_file.write(msg + '\n')

    # Capture original XML snapshot for conditional writes inside rescrape
    try:
        _start_original_xml_lines = ET.tostring(root, encoding='utf-8').decode('utf-8').splitlines()
    except Exception:
        _start_original_xml_lines = None

    def _format_nfo_value(value):
        if value is None:
            return '<none>'
        if isinstance(value, str):
            return value.replace('\r', '\\r').replace('\n', '\\n')
        return repr(value)

    def _log_nfo_change(tag_name, old_value, new_value):
        if old_value == new_value:
            return
        msg_inner = f'NFO CHANGE: {path} - {tag_name}: old={_format_nfo_value(old_value)} | new={_format_nfo_value(new_value)}'
        nfo_change_log_entries.append(msg_inner)

    def _flush_nfo_change_log(log_no_changes=False):
        # Only print/record change details when explicitly requested via config
        if not getattr(cfg, 'print_change_reason', False):
            return

        if nfo_change_log_entries:
            header = f'NFO CHANGE SUMMARY: {path} - {len(nfo_change_log_entries)} change(s)'
            print(header)
            outfile.write(header + '\n')
            log_file.write(header + '\n')
            for entry in nfo_change_log_entries:
                print(entry)
                outfile.write(entry + '\n')
                log_file.write(entry + '\n')
        elif log_no_changes:
            header = f'NFO CHANGE SUMMARY: {path} - no changes'
            print(header)
            outfile.write(header + '\n')
            log_file.write(header + '\n')

    def _serialize_uniqueids(xml_root):
        payload = []
        legacy_id = (xml_root.findtext('id') or '').strip()
        if legacy_id:
            payload.append({'type': 'legacy_id', 'default': None, 'text': legacy_id})
        for uid in xml_root.findall('uniqueid'):
            payload.append({
                'type': (uid.get('type') or '').lower(),
                'default': (uid.get('default') or '').lower() or None,
                'text': (uid.text or '').strip(),
            })
        return payload

    def _serialize_ratings(xml_root):
        ratings_node_inner = xml_root.find('ratings')
        if ratings_node_inner is None:
            return []
        payload = []
        for rating_elem in ratings_node_inner.findall('rating'):
            payload.append({
                'name': (rating_elem.get('name') or '').strip(),
                'max': (rating_elem.get('max') or '').strip(),
                'default': (rating_elem.get('default') or '').strip() or None,
                'value': (rating_elem.findtext('value') or '').strip(),
                'votes': (rating_elem.findtext('votes') or '').strip(),
            })
        return payload

    def _serialize_people(xml_root, tag_name, fields=None):
        payload = []
        if fields is None:
            for elem in xml_root.findall(tag_name):
                payload.append((elem.text or '').strip())
            return payload

        for elem in xml_root.findall(tag_name):
            item = {}
            for field_name in fields:
                item[field_name] = (elem.findtext(field_name) or '').strip()
            payload.append(item)
        return payload

    def _set_text_if_changed(xml_root, tag_name, value, *, insert_before_fileinfo_if_missing=False):
        if value is None:
            return False
        new_text = str(value)
        elem = xml_root.find(tag_name)
        if elem is None:
            elem = set_tag_text(
                xml_root,
                tag_name,
                new_text,
                prefer_before_fileinfo=insert_before_fileinfo_if_missing,
                prefer_at_end=(tag_name in STATUS_TAGS_AT_END),
            )
            _log_nfo_change(tag_name, None, new_text)
            return True
        old_text = elem.text or ''
        if old_text != new_text:
            # Existing tags keep their current position; only value is updated.
            elem.text = new_text
            _log_nfo_change(tag_name, old_text, new_text)
            return True
        return False

    def _replace_tag_block_preserve_position(xml_root, tag_name, new_elements, fallback_index=None):
        existing = list(xml_root.findall(tag_name))
        prefer_at_end = tag_name in STATUS_TAGS_AT_END
        if existing:
            insert_at = list(xml_root).index(existing[0])
            for elem in existing:
                xml_root.remove(elem)
            if prefer_at_end:
                insert_at = len(list(xml_root))
        else:
            if fallback_index is None:
                # Prefer insertion position derived from template order when available
                # Ensure key template placeholders exist (create <fileinfo> if missing)
                try:
                    if tag_name != 'fileinfo' and 'fileinfo' in get_template_tag_order() and xml_root.find('fileinfo') is None:
                        fileinfo_elem = ET.Element('fileinfo')
                        fileinfo_insert = find_insert_index_by_template(xml_root, 'fileinfo')
                        if fileinfo_insert is None:
                            xml_root.insert(len(list(xml_root)), fileinfo_elem)
                        else:
                            xml_root.insert(fileinfo_insert, fileinfo_elem)
                        # record placeholder creation
                        try:
                            nfo_change_log_entries.append(f'NFO PLACEHOLDER CREATED: {path} - added <fileinfo/> placeholder')
                        except Exception:
                            pass

                except Exception:
                    pass

                insert_at = find_insert_index_by_template(xml_root, tag_name)
                if insert_at is None:
                    if prefer_at_end:
                        insert_at = len(list(xml_root))
                    elif tag_name == 'actor':
                        # Keep actor placement after <fileinfo> when no prior actor block exists.
                        insert_at = len(list(xml_root))
                    else:
                        insert_at = find_insert_index_before_fileinfo(xml_root)
            else:
                insert_at = max(0, min(fallback_index, len(list(xml_root))))

        for offset, elem in enumerate(new_elements):
            xml_root.insert(insert_at + offset, elem)

    filename = os.path.splitext(os.path.basename(base_path))[0]
    old_title = root.findtext('title') or filename
    old_year = root.findtext('year') or '?'
    old_tmdb_id, old_imdb_id = _extract_movie_ids(root)

    # Falls plot-only angefordert ist, aber keine TMDB-ID vorhanden ist,
    # auf Full-Rescrape umschalten, damit eine passende TMDB-ID gesucht werden kann.
    if not do_full_rescrape and old_tmdb_id is None:
        forced_full_rescrape = True
        do_full_rescrape = True
        do_plot_update = True
        do_metadata_update = True
        do_rating_update = True
        do_people_update = True
        reason_set.add("missing_tmdb_id")

        msg = f'RESCRAPE FALLBACK: {path} - plot-only without tmdb uniqueid, switching to full rescrape'
        print(msg)
        outfile.write(msg + '\n')
        log_file.write(msg + '\n')

    tmdb_id = None
    new_title_de = (root.findtext('title') or '').strip()
    new_originaltitle = (root.findtext('originaltitle') or '').strip()
    release_date = (root.findtext('premiered') or '').strip()
    new_year = (root.findtext('year') or '').strip() or None
    tmdb_rating = None
    tmdb_votes = None
    reason_text = ",".join(sorted(reason_set))

    if do_full_rescrape:
        # 1. Metadaten aus .txt lesen
        txt_meta = extract_txt_metadata(base_path)
        if txt_meta is None:
            msg = f'RESCRAPE SKIP: {path} - no .txt/.log file found'
            print(msg)
            outfile.write(msg + '\n')
            log_file.write(msg + '\n')
            return result

        txt_year = txt_meta["year"]
        txt_description = txt_meta["description"]
        txt_title = txt_meta["title"]

        bracketed_text_from_infoline = None
        filename = os.path.splitext(os.path.basename(base_path))[0]
        # Quality tags such as "(1080p)" / "(HD, ac3)" are not part of a title.
        filename = strip_quality_tags(filename)
        bracketed_text_match = re.search(r"\s*\(([^)]*)\)$", filename)
        bracketed_text = bracketed_text_match.group(1) if bracketed_text_match else None
        # A bracketed expression that is only digits (a year) or a quality tag is
        # never an alternative title — do not use it as a search title.
        if bracketed_text is not None and (
            bracketed_text.strip().isdigit() or is_quality_tag(bracketed_text)
        ):
            bracketed_text = None
        if bracketed_text is not None:
            filename = re.sub(r"\s*\([^)]*\)$", "", filename)

        txt_path = base_path + ".txt"
        if os.path.exists(txt_path):
            try:
                lines = read_text(txt_path)
                _txt_year, _txt_country_list, _txt_country_keys, info_line, _description_meta_line = extract_txt_meta_year_and_countries(lines, strict=True, unmatched_container=None)
                bracketed_text_match_from_infoline = re.search(r"\s*\(([^)]*)\)$", info_line)
                if bracketed_text_match_from_infoline:
                    _bt = bracketed_text_match_from_infoline.group(1).strip()
                    bracketed_text_from_infoline = None if _bt.isdigit() else _bt
            except Exception:
                bracketed_text_from_infoline = None
        else:
            for ext in [".log", ".mkv.log"]:
                log_path = base_path + ext
                if not os.path.exists(log_path):
                    continue
                try:
                    lines = read_text(log_path)
                    _log_res = extract_log_meta_year_and_countries(
                        lines,
                        split_country_list_func=_split_country_list_simple,
                    )
                    if _log_res is None:
                        txt_year, txt_country_list, txt_country_keys, _txt_genre, bracketed_text_from_log, log_meta_line = (None, [], set(), None, None, None)
                    else:
                        txt_year, txt_country_list, txt_country_keys, _txt_genre, bracketed_text_from_log, log_meta_line = _log_res
                    if bracketed_text_from_log:
                        bracketed_text_from_infoline = bracketed_text_from_log
                    break
                except Exception:
                    continue

        # 2. Suchbegriffe zusammenstellen
        titles_to_try = []

        filename_norm = re.sub(r"\s*\([^)]*\)$", "", os.path.splitext(os.path.basename(base_path))[0])
        filename_norm = filename_norm or filename
        clean_fn = re.sub(r"[^\w\s]", " ", filename_norm)
        clean_fn = re.sub(r"\s+", " ", clean_fn).strip()

        # Special handling: if a title contains a Director's Cut suffix,
        # also add the part before the suffix and a normalized "directors cut" term
        director_suffix_re = re.compile(r"(?P<base>.+?)\s*[-–—:]\s*(?:director[`'’]?s?|directors?)\s*cut\b", re.IGNORECASE)

        def _maybe_add_director_variants(candidate):
            if not candidate:
                return None, []
            s = candidate.strip()
            # safe normalizations used by original extractor (preserve original s for debug/return)
            s = re.sub(r'^\s*FSK\s*\d+\s*', '', s, flags=re.IGNORECASE).strip()
            s = re.sub(r'^\s*<\s*', '', s)
            s = re.sub(r'\s*>\s*$', '', s)
            s = re.sub(r'^\s*\([^)]*\)\s*', '', s)
            s = re.sub(r'\s+[-–—]\s+.*$', '', s).strip()
            s = re.sub(r'\s*\([^)]*\)\s*$', '', s).strip()

            # --- Additional preprocessing specifically for meta matching ---
            proc = s
            # remove bracketed content for matching (but keep original `s` intact)
            proc = re.sub(r'\([^)]*\)', ' ', proc)
            # remove any 'FSK N' occurrences anywhere
            proc = re.sub(r'(?i)\bFSK\s*\d+\b', '', proc)
            # remove common sender/runtime suffixes like ', ZDF 90 Min.' or ' ARTE 112 Min.'
            proc = re.sub(r',?\s*[A-Za-zÄÖÜäöü0-9 &]{2,30}\s*\d{1,3}\s*Min\.?$', '', proc, flags=re.IGNORECASE)
            # replace commas with spaces (so patterns expecting whitespace match)
            proc = re.sub(r'\s*,\s*', ' ', proc)
            # collapse multiple spaces
            proc = re.sub(r'\s+', ' ', proc).strip()
            # remove duplicate consecutive words (e.g. 'Spielfilm Spielfilm')
            proc = re.sub(r'\b(\w+)(?:\s+\1)+\b', r'\1', proc, flags=re.IGNORECASE)

            # find first plausible genre/country token and start there to avoid leading title
            start_match = re.search(r'\b(?:' + r'(?:fernsehfilm|spielfilm|film|serie|dokumentation|komödie|komoedie|tragikomödie|tragikomoedie|drama|thriller|krimi|melodram|melodrama|animationsfilm|zeichentrick|zeichentrickfilm)' + r'|' + COUNTRY_HINT_PATTERN + r')\b', proc, re.IGNORECASE)
            m_year_first = re.search(r'(?:19|20)\d{2}', proc)
            candidate_for_match = proc
            if start_match:
                start_idx = start_match.start()
                if m_year_first:
                    candidate_for_match = proc[start_idx:m_year_first.end()]
                else:
                    candidate_for_match = proc[start_idx:]
            else:
                if m_year_first:
                    candidate_for_match = proc[:m_year_first.end()]
        # include more variants (like in create-nfo) so rescrape can find matches
        add_title_candidate(titles_to_try, bracketed_text)
        add_title_candidate(titles_to_try, bracketed_text_from_infoline)
        add_title_candidate(titles_to_try, filename_norm)
        add_title_candidate(titles_to_try, clean_fn)
        # consider originaltitle from existing NFO (if any)
        try:
            orig_title = (root.findtext('originaltitle') or '').strip()
            add_title_candidate(titles_to_try, orig_title)
        except Exception:
            pass

        add_title_candidate(titles_to_try, txt_title if isinstance(txt_title, str) else None)

        if not titles_to_try:
            msg = f'RESCRAPE SKIP: {path} - no search term available'
            print(msg)
            outfile.write(msg + '\n')
            log_file.write(msg + '\n')
            return result

        msg = f'RESCRAPE SEARCH TITLES: {path} - {titles_to_try}'
        print(msg)
        outfile.write(msg + '\n')
        log_file.write(msg + '\n')

        # Nur bei wahrscheinlichem NFO-Mismatch nach Kandidaten suchen.
        if cfg.multilevel_query:
            # ALTE per-Jahr-Strategie (--multilevel-query)
            best, _best_sim_score = find_matching_candidate_with_year_fallback(
                titles_to_try, txt_year, txt_description,
                cfg.max_year_offset, outfile, log_file, cfg.plot_min_words,
                base_path=base_path, cfg=cfg
            )
            if best is None:
                best, _best_sim_score = find_matching_candidate_by_title_contains_plot_fallback(
                    titles_to_try,
                    txt_description,
                    outfile,
                    log_file,
                    cfg.plot_min_words,
                    base_path=base_path,
                    cfg=cfg,
                )
        else:
            # NEUE Einzel-Query-Strategie (Standard): EIN no-year Query + lokale Jahr-Filterung
            best, _best_sim_score = find_matching_candidate_single_query(
                titles_to_try, txt_year, txt_description,
                outfile, log_file, cfg.plot_min_words,
                base_path=base_path, cfg=cfg,
            )

        if best is None:
            msg = f'RESCRAPE FAIL: {path} - no matching TMDB results found for: {titles_to_try} year={txt_year}'
            print(msg)
            outfile.write(msg + '\n')
            log_file.write(msg + '\n')
            nfostati_changed |= _set_text_if_changed(
                root,
                'rescrape_status',
                f'rescrape failed (no TMDB results, score={nfo_score})'
            )
            nfostati_changed |= _set_text_if_changed(
                root,
                'rescrape_date',
                datetime.now().strftime('%Y-%m-%d')
            )
            old_nfo_updated = root.findtext('nfo_updated')
            update_nfo_updated_date(root)
            _log_nfo_change('nfo_updated', old_nfo_updated, root.findtext('nfo_updated'))
            # Only write if there is a real XML diff to avoid pointless writes
            try:
                new_xml_lines = ET.tostring(root, encoding='utf-8').decode('utf-8').splitlines()
                diff_lines = list(difflib.unified_diff(_start_original_xml_lines or [], new_xml_lines, fromfile='before', tofile='after', lineterm=''))
            except Exception:
                diff_lines = ['__diff_failed__']

                if diff_lines:
                    etree_indent(root)
                    try:
                        persist_nfo_and_refresh(tree, path, base_path, root, outfile, log_file, cfg)
                    except Exception:
                        pass
                _flush_nfo_change_log()
                result["nfo_changed"] = True

            result["nfostati_changed"] = nfostati_changed
            result["ok"] = False
            return result

        tmdb_id = best["id"]
        new_title_de = (best.get("title") or "").strip()
        new_originaltitle = (best.get("original_title") or "").strip()
        release_date = best.get("release_date") or ""
        # Only use TMDb/IMDb release date for year. Do NOT fall back to video metadata (.txt/.log).
        new_year = release_date[:4] if len(release_date) >= 4 else None
        tmdb_rating = best.get("vote_average")
        tmdb_votes = best.get("vote_count")
    else:
        # Plot-only path: keinen Kandidaten-Suchlauf durchführen.
        tmdb_id = old_tmdb_id

    # 5. TMDB-Details abrufen (deutsch + englisch fuer Plot)
    tmdb_bundle = fetch_tmdb_movie_bundle(tmdb_id)
    tmdb_detail = (tmdb_bundle or {}).get("detail") or {}
    new_plot = (tmdb_bundle or {}).get("plot")
    imdb_id = (tmdb_bundle or {}).get("imdb_id")

    # Production countries
    countries = tmdb_detail.get("production_countries") or []

    # OMDB fuer IMDB-Rating (inkl. Fallback, wenn TMDb keine imdb_id liefert)
    imdb_rating = None
    imdb_votes = None
    title_for_search = tmdb_detail.get("title") or new_title_de or ""
    year_for_search = (tmdb_detail.get("release_date") or "")[:4] or (new_year or "")
    omdb_result = fetch_omdb_imdb_data_with_fallback(
        imdb_id, title_for_search or None, year_for_search or None
    )
    if omdb_result:
        imdb_rating = omdb_result.get("imdb_rating")
        imdb_votes = omdb_result.get("imdb_votes")
        if not imdb_id and omdb_result.get("imdb_id"):
            imdb_id = omdb_result["imdb_id"]

    if tmdb_rating is None:
        tmdb_rating = (tmdb_bundle or {}).get("tmdb_rating")
    if tmdb_votes is None:
        tmdb_votes = (tmdb_bundle or {}).get("tmdb_votes")

    # 6. NFO aktualisieren (nur bei echten Änderungen)
    nfo_changed = False

    if do_full_rescrape:
        if _set_artwork_from_tmdb(root, tmdb_detail, (omdb_result or {}).get("poster_url")):
            nfo_changed = True
        # TMDb liefert nur Poster/Fanart-URLs; lokale Dateien werden neben der NFO
        # unter den Kodi-üblichen Namen aktualisiert.
        _download_artwork(tmdb_detail, base_path, outfile, log_file)

    if do_metadata_update:
        nfo_changed |= _set_text_if_changed(
            root,
            'title',
            new_title_de or new_originaltitle or filename,
            insert_before_fileinfo_if_missing=True,
        )
        nfo_changed |= _set_text_if_changed(
            root,
            'originaltitle',
            new_originaltitle or new_title_de,
            insert_before_fileinfo_if_missing=True,
        )
        if new_year:
            nfo_changed |= _set_text_if_changed(
                root,
                'year',
                str(new_year),
                insert_before_fileinfo_if_missing=True,
            )

    if do_plot_update and has_min_words(new_plot, cfg.plot_min_words):
        nfo_changed |= _set_text_if_changed(
            root,
            'plot',
            new_plot,
            insert_before_fileinfo_if_missing=True,
        )

    if do_metadata_update and release_date:
        nfo_changed |= _set_text_if_changed(
            root,
            'premiered',
            release_date,
            insert_before_fileinfo_if_missing=True,
        )

    if do_metadata_update and countries:
        new_countries = []
        for c in countries:
            c_name = c.get("name") or c.get("iso_3166_1") or ""
            c_name = (c_name or '').strip()
            if c_name:
                new_countries.append(c_name)
        old_countries = [((elem.text or '').strip()) for elem in root.findall('country') if (elem.text or '').strip()]
        # Normalize and format country names to match NFO template expectations
        def _format_country_for_nfo(raw_name):
            # Try to resolve to canonical key and produce a nicely capitalized display
            try:
                keys = canonical_country_keys([raw_name], strict=False, unmatched=None)
            except Exception:
                keys = set()
            if keys:
                # prefer the first canonical key
                canonical = sorted(keys)[0]
                # Common display overrides
                display_overrides = {
                    'usa': 'USA',
                    'united states of america': 'United States of America',
                    'united states': 'United States',
                    "cote d'ivoire": "Côte d'Ivoire",
                }
                if canonical in display_overrides:
                    return display_overrides[canonical]
                # Title-case multi-word canonical keys (keep acronyms uppercased)
                if canonical.isupper():
                    return canonical
                return ' '.join([w.capitalize() for w in canonical.split()])
            # Fallback: use raw name with reasonable capitalization
            return ' '.join([w.capitalize() for w in raw_name.split()])

        new_countries_formatted = [_format_country_for_nfo(nc) for nc in new_countries]

        if old_countries != new_countries_formatted:
            new_country_elems = []
            for c_name in new_countries_formatted:
                elem = ET.Element('country')
                elem.text = c_name
                new_country_elems.append(elem)
            _replace_tag_block_preserve_position(root, 'country', new_country_elems)
            _log_nfo_change('country', old_countries, new_countries_formatted)
            # Log which countries were newly added in this run (compared to previous NFO)
            added_now = [c for c in new_countries_formatted if c not in old_countries]
            if added_now:
                msg = f'COUNTRY ADDED NOW: {path} - {added_now}'
                print(msg)
                outfile.write(msg + '\n')
                log_file.write(msg + '\n')
            nfo_changed = True

    film_changed = False
    old_imdb_id_norm = (str(old_imdb_id).strip() if old_imdb_id else None)
    old_tmdb_id_norm = int(old_tmdb_id) if old_tmdb_id is not None else None
    new_imdb_id_norm = old_imdb_id_norm
    new_tmdb_id_norm = old_tmdb_id_norm
    if do_metadata_update:
        old_uniqueids = _serialize_uniqueids(root)
        desired_uniqueids = [
            {'type': 'tmdb', 'default': 'true', 'text': str(tmdb_id).strip()}
        ]
        if imdb_id:
            desired_uniqueids.append({'type': 'imdb', 'default': '', 'text': str(imdb_id).strip()})

        existing_uniqueids = []
        for uid in root.findall('uniqueid'):
            existing_uniqueids.append({
                'type': (uid.get('type') or '').lower(),
                'default': (uid.get('default') or '').lower() or None,
                'text': (uid.text or '').strip(),
            })

        normalized_desired_uniqueids = [
            {
                'type': item['type'],
                'default': (item['default'] or '').lower() or None,
                'text': item['text'],
            }
            for item in desired_uniqueids
        ]

        if existing_uniqueids != normalized_desired_uniqueids or root.find('id') is not None:
            existing_uid_elems = list(root.findall('uniqueid'))
            old_id_elem = root.find('id')
            uid_insert_index = None
            if existing_uid_elems:
                uid_insert_index = list(root).index(existing_uid_elems[0])
            elif old_id_elem is not None:
                uid_insert_index = list(root).index(old_id_elem)

            for uid in root.findall('uniqueid'):
                root.remove(uid)
            if old_id_elem is not None:
                root.remove(old_id_elem)

            new_uid_elems = []
            for item in desired_uniqueids:
                attrib = {'type': item['type']}
                if item['default'] is not None:
                    attrib['default'] = item['default']
                uid_elem = ET.Element('uniqueid', attrib)
                uid_elem.text = item['text']
                new_uid_elems.append(uid_elem)
            _replace_tag_block_preserve_position(root, 'uniqueid', new_uid_elems, fallback_index=uid_insert_index)
            _log_nfo_change('uniqueid', old_uniqueids, _serialize_uniqueids(root))
            nfo_changed = True

        new_imdb_id_norm = (str(imdb_id).strip() if imdb_id else None)
        new_tmdb_id_norm = int(tmdb_id) if tmdb_id is not None else None
        film_changed = (old_imdb_id_norm != new_imdb_id_norm) or (old_tmdb_id_norm != new_tmdb_id_norm)

    if film_changed:
        for tag_name in ('plot_sim_score', 'plot_sim_score_date', 'plot_sim_score_model', 'nfostatus'):
            existing_values = [(elem.text or '').strip() for elem in root.findall(tag_name)]
            if not existing_values:
                continue
            old_value = existing_values[0] if len(existing_values) == 1 else existing_values
            _log_nfo_change(tag_name, old_value, None)
        removed = _remove_xml_tags(root, (
            #'nfo_updated',
            'plot_sim_score',
            'plot_sim_score_date',
            'plot_sim_score_model',
            #'videostatus',
        ))
        nfo_changed |= removed

    # Erfolgreiches Rescrape immer im NFO dokumentieren.
    rescrape_status_text = (
        f'rescrape success[{reason_text}] '
        f'(old_tmdb={old_tmdb_id_norm}, new_tmdb={new_tmdb_id_norm}, '
        f'old_imdb={old_imdb_id_norm}, new_imdb={new_imdb_id_norm}, old_score={nfo_score:.2f})'
    )
    nfostati_changed |= _set_text_if_changed(root, 'rescrape_status', rescrape_status_text)
    nfostati_changed |= _set_text_if_changed(root, 'rescrape_date', datetime.now().strftime('%Y-%m-%d'))

    if do_rating_update:
        old_ratings_state = _serialize_ratings(root)
        desired_ratings = []
        if tmdb_rating and tmdb_votes:
            desired_ratings.append({
                'name': 'themoviedb',
                'max': '10',
                'default': None,
                'value': f'{float(tmdb_rating):.6f}',
                'votes': str(int(tmdb_votes)),
            })

        if imdb_rating and imdb_votes:
            desired_ratings.append({
                'name': 'imdb',
                'max': '10',
                'default': 'true',
                'value': f'{float(imdb_rating):.6f}',
                'votes': str(int(imdb_votes)),
            })

        ratings_node = root.find('ratings')
        if ratings_node is None and desired_ratings:
            ratings_node = insert_ratings_after_originaltitle(root)
            nfo_changed = True

        if ratings_node is not None:
            desired_by_name = {item['name'].lower(): item for item in desired_ratings}
            seen_desired_names = set()

            for r in list(ratings_node.findall('rating')):
                current_name = ((r.get('name') or '').strip()).lower()
                desired = desired_by_name.get(current_name)

                if desired is None:
                    ratings_node.remove(r)
                    nfo_changed = True
                    continue

                if current_name in seen_desired_names:
                    ratings_node.remove(r)
                    nfo_changed = True
                    continue

                seen_desired_names.add(current_name)

                if (r.get('name') or '').strip() != desired['name']:
                    r.set('name', desired['name'])
                    nfo_changed = True

                if (r.get('max') or '').strip() != desired['max']:
                    r.set('max', desired['max'])
                    nfo_changed = True

                desired_default = desired['default']
                current_default = (r.get('default') or '').strip() or None
                if desired_default is None:
                    if 'default' in r.attrib:
                        r.attrib.pop('default', None)
                        nfo_changed = True
                elif current_default != desired_default:
                    r.set('default', desired_default)
                    nfo_changed = True

                value_elem = r.find('value')
                if value_elem is None:
                    value_elem = ET.SubElement(r, 'value')
                    value_elem.text = desired['value']
                    nfo_changed = True
                elif (value_elem.text or '').strip() != desired['value']:
                    value_elem.text = desired['value']
                    nfo_changed = True

                votes_elem = r.find('votes')
                if votes_elem is None:
                    votes_elem = ET.SubElement(r, 'votes')
                    votes_elem.text = desired['votes']
                    nfo_changed = True
                elif (votes_elem.text or '').strip() != desired['votes']:
                    votes_elem.text = desired['votes']
                    nfo_changed = True

            for desired in desired_ratings:
                key = desired['name'].lower()
                if key in seen_desired_names:
                    continue
                attrib = {'name': desired['name'], 'max': desired['max']}
                if desired['default'] is not None:
                    attrib['default'] = desired['default']
                r_elem = ET.SubElement(ratings_node, 'rating', attrib)
                ET.SubElement(r_elem, 'value').text = desired['value']
                ET.SubElement(r_elem, 'votes').text = desired['votes']
                nfo_changed = True

        new_ratings_state = _serialize_ratings(root)
        if old_ratings_state != new_ratings_state:
            _log_nfo_change('ratings', old_ratings_state, new_ratings_state)

    # Actors/Credits nur neu aufbauen, wenn inhaltlich abweichend
    if do_people_update:
        try:
            old_actor_state = _serialize_people(root, 'actor', ('name', 'role', 'order', 'thumb'))
            old_director_state = _serialize_people(root, 'director')
            old_credits_state = _serialize_people(root, 'credits')
            # Credits stammen aus dem TMDb-Bundle, das fetch_tmdb_movie_bundle()
            # aus der Library bereits geladen hat (kein doppelter API-Request).
            credits_data = tmdb_detail.get("credits") or {}
            cast = credits_data.get("cast") or []
            desired_actors = []
            for i, member in enumerate(cast[:10]):
                profile = member.get("profile_path") or ""
                thumb_url = f"http://image.tmdb.org/t/p/original{profile}" if profile else ""
                desired_actors.append({
                    'name': member.get("name") or "",
                    'role': member.get("character") or "",
                    'order': str(i),
                    'thumb': thumb_url,
                })

            existing_actors = []
            for actor in root.findall('actor'):
                existing_actors.append({
                    'name': actor.findtext('name') or '',
                    'role': actor.findtext('role') or '',
                    'order': actor.findtext('order') or '',
                    'thumb': actor.findtext('thumb') or '',
                })

            if existing_actors != desired_actors:
                existing_actor_elems = list(root.findall('actor'))
                actor_insert_index = list(root).index(existing_actor_elems[0]) if existing_actor_elems else None
                new_actor_elems = []
                for actor_data in desired_actors:
                    actor_elem = ET.Element('actor')
                    ET.SubElement(actor_elem, 'name').text = actor_data['name']
                    ET.SubElement(actor_elem, 'role').text = actor_data['role']
                    ET.SubElement(actor_elem, 'order').text = actor_data['order']
                    ET.SubElement(actor_elem, 'thumb').text = actor_data['thumb']
                    new_actor_elems.append(actor_elem)
                _replace_tag_block_preserve_position(root, 'actor', new_actor_elems, fallback_index=actor_insert_index)
                _log_nfo_change('actor', old_actor_state, desired_actors)
                nfo_changed = True

            # Director + Credits (Drehbuch) aus crew
            crew = credits_data.get("crew") or []
            desired_directors = [member.get("name") or "" for member in crew if member.get("job") == "Director"]
            desired_credits = [member.get("name") or "" for member in crew if member.get("job") in ("Screenplay", "Writer")]

            existing_directors = [elem.text or '' for elem in root.findall('director')]
            existing_credits = [elem.text or '' for elem in root.findall('credits')]

            if existing_directors != desired_directors:
                existing_director_elems = list(root.findall('director'))
                director_insert_index = list(root).index(existing_director_elems[0]) if existing_director_elems else None
                new_director_elems = []
                for name in desired_directors:
                    elem = ET.Element('director')
                    elem.text = name
                    new_director_elems.append(elem)
                _replace_tag_block_preserve_position(root, 'director', new_director_elems, fallback_index=director_insert_index)
                _log_nfo_change('director', old_director_state, desired_directors)
                nfo_changed = True

            if existing_credits != desired_credits:
                existing_credit_elems = list(root.findall('credits'))
                credits_insert_index = list(root).index(existing_credit_elems[0]) if existing_credit_elems else None
                new_credit_elems = []
                for name in desired_credits:
                    elem = ET.Element('credits')
                    elem.text = name
                    new_credit_elems.append(elem)
                _replace_tag_block_preserve_position(root, 'credits', new_credit_elems, fallback_index=credits_insert_index)
                _log_nfo_change('credits', old_credits_state, desired_credits)
                nfo_changed = True
        except Exception as e:
            msg = f'WARNING: Could not fetch credits for tmdb_id={tmdb_id}: {e}'
            print(msg)
            outfile.write(msg + '\n')
            log_file.write(msg + '\n')

    # 7. Status setzen
    # Hinweis: Das eigentliche nfostatus-Format wird zentral in addrating2xmlfile
    # via _build_nfostatus_marker_text gesetzt (auch nach Rescrape).

    if nfo_changed:
        old_nfo_updated = root.findtext('nfo_updated')
        update_nfo_updated_date(root)
        _log_nfo_change('nfo_updated', old_nfo_updated, root.findtext('nfo_updated'))
        # Only persist if XML changed compared to snapshot captured at rescrape start
        try:
            new_xml_lines = ET.tostring(root, encoding='utf-8').decode('utf-8').splitlines()
            diff_lines = list(difflib.unified_diff(_start_original_xml_lines or [], new_xml_lines, fromfile='before', tofile='after', lineterm=''))
        except Exception:
            diff_lines = ['__diff_failed__']

        if diff_lines:
            etree_indent(root)
            try:
                persist_nfo_and_refresh(tree, path, base_path, root, outfile, log_file, cfg)
            except Exception:
                pass
        _flush_nfo_change_log()
        msg = f'RESCRAPED[{reason_text}]: {path} - was: {old_title} ({old_year}) tmdb_id={old_tmdb_id} , now: {new_title_de} ({new_year}) tmdb_id={tmdb_id}'
        print(msg)
        outfile.write(msg + '\n')
        log_file.write(msg + '\n')
    else:
        _flush_nfo_change_log(log_no_changes=True)

    result["ok"] = True
    result["nfo_changed"] = nfo_changed
    result["nfostati_changed"] = nfostati_changed
    result["film_changed"] = film_changed
    return result



