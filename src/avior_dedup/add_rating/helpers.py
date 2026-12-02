"""add_rating-ui.helpers — extracted from add_rating.py.

Contains: _parse_condition, _remove_xml_tags, _clear_tags_if_present, _build_nfostatus_marker_text. Processing logic unchanged.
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





def _parse_condition(condition_str):
    s = (condition_str or '').strip()
    if not s:
        return None
    parts = re.findall(r'([<>]=?|==)\s*([0-9]+(?:\.[0-9]+)?)', s)
    if parts:
        conds = []
        for op, num in parts:
            n = float(num)
            if op == '>': conds.append(lambda v, n=n: v > n)
            elif op == '>=': conds.append(lambda v, n=n: v >= n)
            elif op == '<': conds.append(lambda v, n=n: v < n)
            elif op == '<=': conds.append(lambda v, n=n: v <= n)
            elif op == '==': conds.append(lambda v, n=n: v == n)
        return lambda v: all(c(v) for c in conds)
    m = re.match(r'^\s*([0-9]+(?:\.[0-9]+)?)\s*[-–—\.]{1,2}\s*([0-9]+(?:\.[0-9]+)?)\s*$', s)
    if m:
        lo, hi = float(m.group(1)), float(m.group(2))
        return lambda v: lo <= v <= hi
    m = re.match(r'^\s*([0-9]+(?:\.[0-9]+)?)\s*$', s)
    if m:
        n = float(m.group(1))
        return lambda v: v == n
    return None



def _remove_xml_tags(root, tag_names):
    removed = False
    for tag_name in tag_names or ():
        for elem in list(root.findall(tag_name)):
            root.remove(elem)
            removed = True
    return removed



def _clear_tags_if_present(root, tree, path, outfile, log_file, tag_names):
    """Remove the given tag names if present (non-empty) and write a
    suitable CLEARED message to outfile and log_file. Returns True if the
    NFO was modified (any tags removed), False otherwise.
    """
    had = {}
    for tag in tag_names or ():
        elem = root.find(tag)
        had[tag] = bool(elem is not None and (elem.text or '').strip())

    removed = _remove_xml_tags(root, tag_names)
    if removed:
        update_nfo_updated_date(root)
        etree_indent(root)
        # Defer actual writing to the centralized writer; caller will set changed flag if needed.

    # Build a user-friendly message
    cleared_tags = [t for t, v in had.items() if v]
    msg = None
    if not cleared_tags:
        return False, had

    # Special-case the common pair wording
    if set(('rescrape_status', 'nfostatus')).issubset(set(cleared_tags)) and len(cleared_tags) == 2:
        msg = f'rescrape_status and nfostatus CLEARED: {path} - no check reasons remain'
    elif len(cleared_tags) == 1:
        msg = f'{cleared_tags[0]} CLEARED: {path} - no check reasons remain'
    else:
        # Join multiple tag names with ' and '
        msg = f"{ ' and '.join(cleared_tags) } CLEARED: {path} - no check reasons remain"

    if msg:
        print(msg)
        try:
            outfile.write(msg + '\n')
            log_file.write(msg + '\n')
        except Exception:
            pass

    return bool(removed), had



def _build_nfostatus_marker_text(reason_to_rescrape, year_diff, plot_sim_score, plot_sim_display, nfo_score, low_score_threshold):
    marker_details = []
    for reason in reason_to_rescrape or []:
        if reason == "year_diff":
            if plot_sim_score is not None:
                marker_details.append(f'year_difference={year_diff} plot_sim={plot_sim_display}')
            else:
                marker_details.append(f'year_difference={year_diff}')
        elif reason == "plot_too_short":
            marker_details.append('plot is empty or too short')
        elif reason == "low_score":
            if plot_sim_score is not None:
                marker_details.append(f'score={nfo_score:.2f} Threshold {low_score_threshold} plot_sim={plot_sim_display}')
            else:
                marker_details.append(f'score={nfo_score:.2f} Threshold {low_score_threshold}')
        else:
            marker_details.append(str(reason))

    if not marker_details:
        return None

    return f"Check nfo file ({'; '.join(marker_details)})"



