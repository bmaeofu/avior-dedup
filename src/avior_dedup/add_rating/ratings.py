"""add_rating-ui.ratings — extracted from add_rating.py.

Contains: fetch_ratings, rating_with_highest_vote, print_existing_ratings, add_ratings_status_tag. Processing logic unchanged.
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
    search_tmdb_by_title, fetch_tmdb_movie_bundle, fetch_tmdb_bundle,
    fetch_omdb_imdb_data_with_fallback, fetch_tmdb_by_imdb_id,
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




from .plot import _extract_movie_ids, _extract_query_year, _plot_needs_update, score_movie
from .helpers import _remove_xml_tags

def fetch_ratings(nfo_path=None):

    result: dict[str, Any] = {
        "tmdb_id": None,
        "imdb_id": None,
        "imdb_rating": None,
        "imdb_votes": None,
        "tmdb_rating": None,
        "tmdb_votes": None,
        "plot": None
    }

    try:
        title = None
        originaltitle = None
        tmdb_id = None
        imdb_id = None
        query_year = None
        nfo_plot = None

        filmname = None
        fnfirstpart = None
        episode = None

        # --------------------------------------------------
        # NFO lesen
        # --------------------------------------------------

        if nfo_path:
            nfo_root = ET.parse(nfo_path).getroot()
            if nfo_root.findtext('avior_manual_match') == 'true':
                from ..scraper.manual_nfo import manual_identity
                from ..selection_files import SelectionError

                try:
                    identity = manual_identity(nfo_root)
                    from ..scraper.manual_candidates import fetch_choice

                    detail = fetch_choice(identity)
                except SelectionError as exc:
                    result['error'] = str(exc)
                    return result

                # tmdb_id in the regular rating result denotes a movie, never an episode.
                result.update(
                    tmdb_id=identity['tmdb_id'] if identity['kind'] == 'movie' else None,
                    imdb_id=identity['imdb_id'],
                    tmdb_rating=detail.get('vote_average'),
                    tmdb_votes=detail.get('vote_count'),
                    imdb_rating=detail.get('imdb_rating'),
                    imdb_votes=detail.get('imdb_votes'),
                    plot=detail.get('overview'),
                )
                return result

            try:
                title = nfo_root.findtext('title')
                originaltitle = nfo_root.findtext('originaltitle')
                nfo_plot = nfo_root.findtext('plot')

                filmname = os.path.splitext(os.path.basename(nfo_path))[0]
                fnparts = filmname.split("-")
                fnfirstpart = fnparts[0].strip() if fnparts else filmname
                episode = filmname.split("Rosamunde Pilcher ")[1] if "Rosamunde Pilcher " in filmname else None

                titles_to_try = []
                add_title_candidate(titles_to_try, title)
                add_title_candidate(titles_to_try, originaltitle)
                add_title_candidate(titles_to_try, filmname)
                add_title_candidate(titles_to_try, fnfirstpart)
                add_title_candidate(titles_to_try, episode)

                # ✅ NFO priorisieren (nur wenn gut)
                if has_min_words(nfo_plot):
                    result["plot"] = nfo_plot

                tmdb_id, imdb_id = _extract_movie_ids(nfo_root)

                year_text = (nfo_root.findtext('year') or '').strip()
                premiered_text = (nfo_root.findtext('premiered') or '').strip()

                query_year = _extract_query_year(year_text, premiered_text)
                if imdb_id:
                    result["imdb_id"] = imdb_id
                if tmdb_id:
                    result["tmdb_id"] = tmdb_id
            except Exception:
                pass

        # --------------------------------------------------
        # Strategy 1: TMDB direct lookup
        # --------------------------------------------------

        if tmdb_id:
            tmdb_bundle = fetch_tmdb_movie_bundle(tmdb_id)
            if tmdb_bundle:
                result["tmdb_id"] = tmdb_bundle.get("tmdb_id")
                result["tmdb_rating"] = tmdb_bundle.get("tmdb_rating")
                result["tmdb_votes"] = tmdb_bundle.get("tmdb_votes")

                better_plot = tmdb_bundle.get("plot")
                if has_min_words(better_plot) and not has_min_words(result.get("plot")):
                    result["plot"] = better_plot

                imdb_id = tmdb_bundle.get("imdb_id")
                if imdb_id:
                    result["imdb_id"] = imdb_id

        # --------------------------------------------------
        # Strategy 2: TMDB search
        # --------------------------------------------------

        if imdb_id and not tmdb_id:
            # An IMDb-only NFO already identifies the film. Never attach a
            # similarly named TMDb movie when the exact external ID is absent.
            resolved = fetch_tmdb_by_imdb_id(imdb_id, title or originaltitle, query_year)
            if resolved and resolved.get("imdb_id") in (None, imdb_id):
                for key in ("tmdb_id", "tmdb_rating", "tmdb_votes"):
                    result[key] = resolved.get(key)
                if not result["plot"]:
                    result["plot"] = resolved.get("plot")
        elif not result["tmdb_id"] or result["tmdb_votes"] == 0:


            for search_title in titles_to_try:
                results = search_tmdb_by_title(search_title, query_year)
                search_year = query_year
                best = None
                best_score = 0

                for result_item in (results or [])[:5]:
                    score = score_movie(result_item, search_title, originaltitle, query_year)
                    if score > best_score:
                        best_score = score
                        best = result_item

                # Fernsehfilme und abweichende TMDb-Jahre erneut ohne Jahresfilter suchen.
                if best is None or best_score < 40:
                    relaxed_results = search_tmdb_by_title(search_title, None)
                    for result_item in (relaxed_results or [])[:10]:
                        score = score_movie(result_item, search_title, originaltitle, query_year)
                        if score > best_score:
                            best_score = score
                            best = result_item
                            search_year = None

                if best_score < 40 or best is None:
                    time.sleep(0.2)
                    continue

                result["tmdb_id"] = best.get("id")
                try:
                    result["tmdb_rating"] = float(best.get("vote_average", 0))
                except (TypeError, ValueError):
                    result["tmdb_rating"] = None
                try:
                    result["tmdb_votes"] = int(best.get("vote_count", 0))
                except (TypeError, ValueError):
                    result["tmdb_votes"] = None

                media_type = best.get("media_type", "movie")
                tmdb_bundle = fetch_tmdb_bundle(best.get("id"), media_type=media_type, current_plot=best.get("overview"))
                if tmdb_bundle:
                    better_plot = tmdb_bundle.get("plot")
                    if has_min_words(better_plot) and not has_min_words(result.get("plot")):
                        result["plot"] = better_plot
                    imdb_id = tmdb_bundle.get("imdb_id")
                    if imdb_id:
                        result["imdb_id"] = imdb_id
                break

        # --------------------------------------------------
        # IMDb rating via OMDb (inkl. Fallback, wenn TMDb keine imdb_id liefert)
        # --------------------------------------------------

        if result["imdb_id"] or title:
            omdb_result = fetch_omdb_imdb_data_with_fallback(
                result["imdb_id"],
                title or originaltitle,
                query_year,
            )
            if omdb_result:
                result["imdb_rating"] = omdb_result.get("imdb_rating")
                result["imdb_votes"] = omdb_result.get("imdb_votes")
                if not result["imdb_id"] and omdb_result.get("imdb_id"):
                    result["imdb_id"] = omdb_result["imdb_id"]
                    resolved = fetch_tmdb_by_imdb_id(
                        result["imdb_id"], title or originaltitle, query_year
                    )
                    if resolved:
                        result["tmdb_id"] = resolved.get("tmdb_id")
                        result["tmdb_rating"] = resolved.get("tmdb_rating")
                        result["tmdb_votes"] = resolved.get("tmdb_votes")
                        if resolved.get("plot") and not has_min_words(result.get("plot")):
                            result["plot"] = resolved["plot"]
                        if resolved.get("imdb_id"):
                            result["imdb_id"] = resolved["imdb_id"]
                omdb_plot = omdb_result.get("plot")

        #if not has_min_words(result.get("plot")):
        #    plot_description = fetch_ofdb_plot(imdb_id=result.get("imdb_id"))
        #    print(f"OFDB Plot: {plot_description}")
        #    if has_min_words(plot_description):
        #        if len(plot_description) > len(result.get("plot", "")):
        #            result["plot"] = plot_description
        #    else:
        #        for search_title in titles_to_try:
        #            plot_description = fetch_ofdb_plot(title=search_title)
        #            print(f"OFDB Plot ({search_title}): {plot_description}")
        #            if has_min_words(plot_description):
        #                if len(plot_description) > len(result.get("plot", "")):
        #                    result["plot"] = plot_description
        #                    break           
        # --------------------------------------------------
        # 🔥 FINALER FALLBACK: Wikipedia
        # --------------------------------------------------

#        if not has_min_words(result.get("plot")):
#            wiki_plot = fetch_wikipedia_plot(title, originaltitle)

#            if has_min_words(wiki_plot):
#                result["plot"] = wiki_plot


    except APILimitReachedException:
        raise
    except Exception as e:
        print("Rating fetch error:", e)
        return result

    return result



def rating_with_highest_vote(ratings_node):
    """return rating with highest vote and values as tuple (rating_name, value, votes) or (None, None, None) 
    """
    ratings = ratings_node.findall('rating')
    if not ratings:
        return None, None, None
    
    # Find rating with highest votes
    max_votes = -1
    max_rating = None
    max_value = None
    for r in ratings:
        try:
            votes = int((r.findtext('votes') or '0').replace(',', ''))
        except (ValueError, TypeError):
            votes = 0
        
        if votes > max_votes:
            max_votes = votes
            max_rating = r
            try:
                max_value = float(r.findtext('value') or 0)
            except ValueError:
                max_value = 0
    
    return max_rating, max_value, max_votes



def print_existing_ratings(ratings_node, path, outfile, log_file):
    """print existing ratings
    """
    ratings = ratings_node.findall('rating')
    if not ratings:
        return None, None, None
    
    # Find rating with highest votes
    max_votes = -1
    max_rating = None
    max_value = None
    rating_name=""
    
    for r in ratings:
        try:
            votes = int((r.findtext('votes') or '0').replace(',', ''))
        except (ValueError, TypeError):
            votes = 0

        try:
            value = float(r.findtext('value') or 0)
        except ValueError:
            value = 0

        try:
            rating_name = r.get('name') or ""
        except ValueError:
            rating_name = ""
        
        if votes > max_votes:
            max_votes = votes
            max_rating = r
            max_value = value
            max_rating_name = rating_name

        is_default = ' (default)' if r.get('default') == 'true' else ''
        msg = f'RATINGS:\t{path}\t{rating_name}\tvalue={value}\tvotes={votes}{is_default}'
        print(msg)
        outfile.write(msg + '\n')
        log_file.write(msg + '\n')
   
    return max_rating, max_value, max_votes



def add_ratings_status_tag(root, ratings_node, status_text="no ratings found"):
    """Update or create the nfo_updated tag with today's date."""
    ratings_status = root.find('ratings_status')
    
    if ratings_status is None:
        # Element am Ende der movie-Node einfügen
        ratings_status = ET.SubElement(root, 'ratings_status')
    
    ratings_status.text = status_text



