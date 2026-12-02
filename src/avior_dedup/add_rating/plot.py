"""add_rating-ui.plot — extracted from add_rating.py.

Contains: _plot_needs_update, _extract_movie_ids, _extract_query_year, score_movie. Processing logic unchanged.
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





def _plot_needs_update(plot_text, min_words=10):
    text = (plot_text or "").strip()
    if not text:
        return True
    words = re.findall(r"\b\w+\b", text)
    return len(words) < min_words



def _extract_movie_ids(xml_root):
    tmdb_id = None
    imdb_id = None

    for uniqueid in xml_root.findall('uniqueid'):
        uid_type = (uniqueid.get('type') or '').strip().lower()
        uid_text = (uniqueid.text or '').strip()
        if uid_type == 'tmdb' and uid_text.isdigit():
            tmdb_id = int(uid_text)
        elif uid_type == 'imdb' and uid_text:
            imdb_id = uid_text

    legacy_id = (xml_root.findtext('id') or '').strip()
    if not imdb_id and legacy_id.lower().startswith('tt'):
        imdb_id = legacy_id

    return tmdb_id, imdb_id



def _extract_query_year(*values):
    for candidate in values:
        match = re.search(r'\b(?:19|20)\d{2}\b', (candidate or '').strip())
        if match:
            return match.group(0)
    return None



def score_movie(result, title, originaltitle, year):
    """
    Bewertet ein TMDB-Suchergebnis basierend auf Titel-Ähnlichkeit und Jahr.
    Gibt einen Score zwischen 0-100 zurück.
    """
    score = 0
    
    # Titel-Vergleich (max 60 Punkte)
    result_title = result.get("title", "")
    result_original_title = result.get("original_title", "")
    
    # Vergleiche mit normalisierten Titeln
    title_sim = similarity(title, result_title)
    original_title_sim = similarity(originaltitle, result_original_title) if originaltitle else 0
    
    # Auch Kreuzvergleich (title mit original_title und umgekehrt)
    cross_sim1 = similarity(title, result_original_title) if originaltitle else 0
    cross_sim2 = similarity(originaltitle, result_title) if originaltitle else 0
    
    # Nimm besten Match
    best_title_sim = max(title_sim, original_title_sim, cross_sim1, cross_sim2)
    score += best_title_sim * 60
    
    # Jahr-Vergleich (max 40 Punkte)
    if year:
        result_year = result.get("release_date", "")[:4]
        if result_year == year:
            score += 40
        elif result_year:
            try:
                year_diff = abs(int(year) - int(result_year))
                if year_diff <= 1:
                    score += 30
                elif year_diff <= 2:
                    score += 20
            except (ValueError, TypeError):
                pass
    
    return score


    # Alles nach dem ersten '[' entfernen
    text = text.split('[', 1)[0]

    return text.strip()



    """Resolve tokens in `country_list` to canonical country keys.

    If `strict` is True, only return canonical keys that match `country_map` or
    `country_shorthand_map`. Any raw tokens that cannot be resolved are appended
    to `unmatched` (if provided) and not returned when strict=True.
    """
    keys = set()
    # Flatten country_list into whitespace tokens so we can combine adjacent
    # words into multi-word country aliases (e.g. 'vereinigtes königreich').
    flat_tokens = []
    for country_value in country_list or []:
        for part in split_country_list(country_value):
            part = (part or '').strip()
            if not part:
                continue
            # split on whitespace to get individual words; we'll try combining
            flat_tokens.extend([w for w in re.split(r'\s+', part) if w])

    i = 0
    L = len(flat_tokens)
    while i < L:
        matched = False
        # Try 3-word, then 2-word, then 1-word combinations
        for take in (3, 2, 1):
            if i + take > L:
                continue
            phrase = ' '.join(flat_tokens[i:i+take]).strip()
            raw_tok = phrase
            c = phrase.lower()
            if not c:
                continue
            nc = _norm_str(c)
            # Try matching the full phrase against canonical map and aliases
            for canonical, aliases in country_map.items():
                if nc == _norm_str(canonical) or any(nc == _norm_str(a) for a in aliases):
                    keys.add(canonical.lower())
                    matched = True
                    break
            if matched:
                i += take
                break
        if not matched:
            # No multi-word match; fall back to single token handling
            raw_tok = flat_tokens[i]
            c = raw_tok.strip().lower()
            nc = _norm_str(c)
            matched_single = False
            for canonical, aliases in country_map.items():
                if nc == _norm_str(canonical) or any(nc == _norm_str(a) for a in aliases):
                    keys.add(canonical.lower())
                    matched_single = True
                    break
            if not matched_single:
                if strict:
                    if unmatched is not None:
                        unmatched.append(raw_tok.strip())
                    # do not add raw token when in strict mode
                else:
                    # Skip adding known genre stopwords as canonical country keys
                    if _norm_str(c) not in NORM_GENRE_STOPWORDS:
                        keys.add(c)
            i += 1

    return keys



