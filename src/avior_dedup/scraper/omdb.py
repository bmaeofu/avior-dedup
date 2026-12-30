"""OMDb movie recovery, separate from the normal matcher's title fallback."""

from __future__ import annotations

import re
from datetime import date

import requests
from movie_metadata import apis, config

from .catalog import tmdb_get


_IMDB_ID = re.compile(r"tt[0-9]+")
_MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()


class Unavailable(RuntimeError):
    """OMDb failed; verified TMDb results can still be used."""


def _text(value: str | None) -> str:
    text = (value or "").strip()
    return "" if text.upper() == "N/A" else text


def _release_date(released: str, year: str) -> str:
    # OMDb month names are English, regardless of the machine's locale.
    if released:
        try:
            day, month, yyyy = released.split()
            return date(int(yyyy), _MONTHS.index(month) + 1, int(day)).isoformat()
        except ValueError:
            pass
    return year if re.fullmatch(r"[0-9]{4}", year) else ""


def _movie(**query) -> dict | None:
    if not config.OMDB_API_KEY:
        return None
    try:
        response = requests.get(
            "https://www.omdbapi.com/",
            params={"apikey": config.OMDB_API_KEY, "type": "movie", "plot": "full", **query},
            timeout=10, allow_redirects=False,
        )
        if response.status_code != 200:
            raise Unavailable(f"OMDb HTTP {response.status_code}")
        data = response.json()
    except (requests.RequestException, ValueError):
        # Request exceptions can include the complete URL with the API key.
        raise Unavailable("OMDb request failed") from None
    if not isinstance(data, dict):
        raise Unavailable("Invalid OMDb response")
    if data.get("Response") != "True":
        if data.get("Error") == "Movie not found!":
            return None
        if data.get("Error") == "Request limit reached!":
            raise Unavailable("OMDb request limit reached")
        raise Unavailable("OMDb lookup failed")

    imdb_id = _text(data.get("imdbID"))
    if data.get("Type") != "movie" or not _IMDB_ID.fullmatch(imdb_id):
        return None
    if "i" in query and imdb_id != query["i"]:
        return None

    def names(field: str) -> list[dict]:
        return [{"name": name} for part in _text(data.get(field)).split(",") if (name := _text(part))]

    title = _text(data.get("Title"))
    if not title:
        return None
    year = _text(data.get("Year"))
    plot = _text(data.get("Plot"))
    runtime = re.fullmatch(r"(\d+) min", _text(data.get("Runtime")))
    poster = apis._normalize_omdb_poster_url(_text(data.get("Poster")))
    detail = {
        "title": title, "imdb_id": imdb_id, "overview": plot,
        "release_date": _release_date(_text(data.get("Released")), year),
        "runtime": int(runtime[1]) if runtime else None,
        "genres": names("Genre"), "production_countries": names("Country"),
        "production_companies": names("Production"), "mpaa": _text(data.get("Rated")),
        "omdb_poster_url": poster,
        "credits": {
            "cast": names("Actors"),
            "crew": [{**person, "job": role} for role in ("Director", "Writer") for person in names(role)],
        },
    }
    return {
        "detail": detail, "imdb_id": imdb_id, "plot": plot,
        "tmdb_id": None, "tmdb_rating": None, "tmdb_votes": None,
        "omdb": {
            "imdb_id": imdb_id, "title": title, "year": year, "plot": plot, "poster_url": poster,
            "imdb_rating": apis._parse_omdb_float(data.get("imdbRating")),
            "imdb_votes": apis._parse_omdb_votes(data.get("imdbVotes")),
        },
    }


def lookup(title: str, year: int | None) -> dict | None:
    """One exact OMDb query. Only the caller decides whether to relax the year."""
    title = _text(title)
    if not title:
        return None
    return _movie(t=title) if year is None else _movie(t=title, y=year)


def find_movie(imdb_id: str) -> int | None:
    """Resolve a unique TMDb movie, never a TV series or episode."""
    if not _IMDB_ID.fullmatch(imdb_id):
        return None
    results = tmdb_get("find/" + imdb_id, external_source="imdb_id").get("movie_results")
    if not isinstance(results, list):
        raise RuntimeError("Invalid TMDb find response")
    if len(results) != 1:
        return None
    candidate = results[0]
    movie_id = candidate.get("id") if isinstance(candidate, dict) else None
    if type(movie_id) is not int or movie_id <= 0:
        raise RuntimeError("Invalid TMDb movie ID")
    return movie_id


def enrich(bundle: dict, movie: dict | None = None) -> None:
    """Fill gaps using the identified movie only; never retry by title."""
    detail = bundle["detail"]
    imdb_id = _text(bundle.get("imdb_id")) or _text(detail.get("imdb_id"))
    if "omdb" in bundle:
        return
    # An explicit miss also prevents the NFO writer's normal title fallback.
    if movie is None:
        movie = _movie(i=imdb_id) if _IMDB_ID.fullmatch(imdb_id) else None
    elif movie['imdb_id'] != imdb_id:
        raise ValueError('Mismatched IMDb IDs')
    bundle["omdb"] = movie["omdb"] if movie else None
    if not movie:
        return
    bundle["imdb_id"] = imdb_id
    plot = _text(bundle.get("plot")) or _text(detail.get("overview")) or movie["plot"]
    bundle["plot"] = plot
    if not _text(detail.get("overview")):
        detail["overview"] = plot
    for key, value in movie["detail"].items():
        if key == "credits" or not value:
            continue
        current = detail.get(key)
        if not current or (isinstance(current, str) and not _text(current)):
            detail[key] = value

    credits = detail.get("credits") or {}
    detail["credits"] = credits
    source = movie["detail"]["credits"]
    if not credits.get("cast"):
        credits["cast"] = source["cast"]
    crew = credits.get("crew") or []
    roles = {member.get("job") for member in crew}
    if roles.intersection({"Story", "Screenplay"}):
        roles.add("Writer")
    crew.extend(member for member in source["crew"] if member["job"] not in roles)
    credits["crew"] = crew
