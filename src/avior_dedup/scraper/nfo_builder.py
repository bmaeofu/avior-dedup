"""NFO aus einem TMDb-Bundle oder einem geprüften OMDb-Film erstellen."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from typing import Any, TextIO

from movie_metadata.config import RunConfig
from movie_metadata.apis import fetch_omdb_imdb_data_with_fallback
from movie_metadata.text_utils import has_min_words
from movie_metadata.nfo_xml import (
    load_and_populate_nfo_from_template,
    persist_nfo_and_refresh,
    upsert_rating,
    set_default_to_highest_votes,
    update_nfo_updated_date,
    set_tag_text,
)
from movie_metadata.llm import ensure_llm_preflight  # re-export für CLI-Nutzung

from .logging_utils import emit


def populate_and_persist_nfo(
    tmdb_bundle: dict[str, Any],
    tmdb_id: int | None,
    base_path: str,
    nfo_path: str,
    outfile: TextIO | None,
    log_file: TextIO | None,
    cfg: RunConfig,
    txt_year: int | str | None,
    txt_description: str | None,
    mkv_path: str,
) -> None:
    """Befüllt die NFO-Vorlage aus dem Film-Bundle und persistiert sie.

    Args:
        tmdb_bundle: Bundle mit `detail`, `imdb_id`, `plot`, Ratings.
        tmdb_id: TMDb-ID oder None für einen geprüften OMDb-Film.
        base_path: Datei-Pfad ohne Endung (für .plot.txt/-Refresh).
        nfo_path: Zielpfad der `.nfo`-Datei.
        outfile/log_file: Log-Streams.
        cfg: Lauf-Konfiguration.
        txt_year/txt_description: Aufnahme-Metadaten (für Plot-Fallback/Jahr-Check).
        mkv_path: Pfad der Ausgangs-Videodatei (nur für Log-Zeilen).
    """
    tmdb_detail = (tmdb_bundle or {}).get("detail") or {}
    if not tmdb_detail:
        return

    imdb_id = tmdb_bundle.get("imdb_id")
    omdb_result = tmdb_bundle.get("omdb")
    if tmdb_id is None:
        if not re.fullmatch(r"tt[0-9]+", imdb_id or ""):
            raise ValueError("OMDb movie requires an IMDb ID")
    elif "omdb" not in tmdb_bundle:
        search_title = (tmdb_detail.get("title") or "").strip()
        search_year = (tmdb_detail.get("release_date") or "")[:4].strip()
        omdb_result = fetch_omdb_imdb_data_with_fallback(imdb_id, search_title or None, search_year or None)
    if omdb_result and omdb_result.get("imdb_id"):
        if imdb_id and imdb_id != omdb_result["imdb_id"] and "omdb" in tmdb_bundle:
            raise ValueError("OMDb result belongs to a different movie")
        imdb_id = omdb_result["imdb_id"]
    if not tmdb_detail.get("poster_path") and omdb_result and omdb_result.get("poster_url"):
        tmdb_detail["omdb_poster_url"] = omdb_result["poster_url"]

    # Bevorzugter Plot: TMDb-Plot, sonst Aufnahme-Beschreibung.
    preferred_plot = ((tmdb_bundle or {}).get("plot") or "").strip()
    if not has_min_words(preferred_plot, cfg.plot_min_words):
        preferred_plot = (txt_description or "").strip()
    if preferred_plot:
        tmdb_detail["overview"] = preferred_plot

    root = load_and_populate_nfo_from_template(tmdb_detail, imdb_id=imdb_id)

    # Die Vorlage enthält auch für reine IMDb-Filme einen leeren TMDb-Platzhalter.
    for provider, value in (("tmdb", tmdb_id), ("imdb", imdb_id)):
        uid = root.find(f"uniqueid[@type='{provider}']")
        if not value:
            if uid is not None:
                root.remove(uid)
            continue
        if uid is None:
            uid = ET.SubElement(root, "uniqueid", {"type": provider})
        uid.text = str(value)
        if provider == "tmdb" or tmdb_id is None:
            uid.set("default", "true")
    if tmdb_id is None:
        set_tag_text(root, "id", imdb_id)

    # --- Ratings (TMDb + IMDb via OMDb) ---
    ratings_node = root.find("ratings")
    if ratings_node is None:
        ratings_node = ET.SubElement(root, "ratings")
    tmdb_rating = (tmdb_bundle or {}).get("tmdb_rating")
    if tmdb_id is not None and tmdb_rating is not None:
        upsert_rating(
            ratings_node,
            name="themoviedb",
            max_value=10,
            value=tmdb_rating,
            votes=(tmdb_bundle or {}).get("tmdb_votes"),
            is_default=False,
        )

    if omdb_result:
        imdb_rating = omdb_result.get("imdb_rating")
        imdb_votes = omdb_result.get("imdb_votes")
        if imdb_rating is not None:
            upsert_rating(
                ratings_node,
                name="imdb",
                max_value=10,
                value=imdb_rating,
                votes=imdb_votes,
                is_default=False,
            )

    set_default_to_highest_votes(ratings_node)

    # --- Jahr-Prüfung (± max_abs_year_deviation) ---
    if txt_year is not None:
        max_abs_year_deviation = getattr(cfg, "max_abs_year_deviation", 4)
        try:
            nfo_year_str = (root.findtext("year") or "").strip()
            if nfo_year_str:
                nfo_year = int(re.search(r"\d{4}", nfo_year_str).group(0))
                src_year = int(re.search(r"\d{4}", str(txt_year)).group(0))
                if abs(nfo_year - src_year) > max_abs_year_deviation:
                    emit(
                        f"CREATE NFO WARN: {mkv_path} - year mismatch "
                        f"nfo={nfo_year} src={src_year} > {max_abs_year_deviation}",
                        outfile,
                        log_file,
                    )
        except Exception:
            pass

    # --- Status-/Datums-Tags + Persistenz ---
    set_tag_text(root, "nfostatus", "created", prefer_at_end=True)
    update_nfo_updated_date(root)
    persist_nfo_and_refresh(ET.ElementTree(root), nfo_path, base_path, root, outfile, log_file, cfg=cfg)
    emit(f"CREATE NFO: created {nfo_path}", outfile, log_file)
