import xml.etree.ElementTree as ET

import pytest
import requests
from movie_metadata import config, llm

from avior_dedup.scraper import nfo_builder, omdb


@pytest.fixture
def movie():
    return {
        "Response": "True", "Type": "movie", "imdbID": "tt1234567",
        "Title": "North & South", "Year": "2012", "Released": "24 Dec 2012",
        "Plot": "Two friends set out across the mountains to find a missing child.",
        "Runtime": "103 min", "Genre": "Adventure, Drama", "Country": "France, Germany",
        "Actors": "A. One, B. Two", "Director": "C. Three", "Writer": "D. Four",
        "imdbRating": "7.2", "imdbVotes": "1,234", "Poster": "N/A",
    }


@pytest.fixture
def queries(monkeypatch, movie):
    calls = []

    class Response:
        status_code = 200

        def json(self):
            return movie

    def get(url, *, params, **kwargs):
        assert url == "https://www.omdbapi.com/"
        calls.append(params)
        return Response()

    monkeypatch.setattr(config, "OMDB_API_KEY", "test-key")
    monkeypatch.setattr(requests, "get", get)
    monkeypatch.setattr(llm, "compare_nfo_with_external", lambda *args: None)
    monkeypatch.setattr(nfo_builder, "fetch_omdb_imdb_data_with_fallback", lambda *args: pytest.fail("duplicate query"))
    return calls


def test_omdb_only_xml(tmp_path, queries, movie):
    bundle = omdb.lookup("North & South", 2012)
    assert queries[0]["y"] == 2012
    assert queries[0]["type"] == "movie"
    assert queries[0]["plot"] == "full"
    assert bundle["detail"].get("id") is None
    assert bundle["tmdb_id"] is None
    path = tmp_path / "film.nfo"
    nfo_builder.populate_and_persist_nfo(
        bundle, None, str(tmp_path / "film"), str(path), None, None,
        config.RunConfig(), 2012, None, "film.mkv",
    )
    root = ET.parse(path).getroot()
    assert root.findtext("title") == movie["Title"]
    assert root.findtext("plot") == movie["Plot"]
    assert root.findtext("runtime") == "103"
    assert root.findtext("year") == "2012"
    assert root.findtext("premiered") == "2012-12-24"
    assert [a.text for a in root.findall("actor/name")] == ["A. One", "B. Two"]
    assert root.findtext("director") == "C. Three"
    assert root.findtext("credits") == "D. Four"
    assert [g.text for g in root.findall("genre")] == ["Adventure", "Drama"]
    assert [(u.get("type"), u.get("default"), u.text) for u in root.findall("uniqueid")] == [
        ("imdb", "true", "tt1234567")
    ]
    rating, = root.findall("ratings/rating")
    assert rating.get("name") == "imdb"
    assert rating.get("default") == "true"
    assert float(rating.findtext("value")) == 7.2
    assert rating.findtext("votes") == "1234"


def test_yearless_and_unavailable_values(movie, queries):
    movie.update(Plot="N/A", Runtime="N/A", Actors="N/A", Released="N/A", imdbRating="N/A", imdbVotes="N/A")
    bundle = omdb.lookup("North", None)
    assert "y" not in queries[0]
    assert bundle["detail"]["release_date"] == "2012"
    assert not bundle["plot"] and not bundle["detail"].get("runtime")
    assert not bundle["detail"]["credits"]["cast"]
    assert bundle["omdb"]["imdb_rating"] is None
    assert bundle["omdb"]["imdb_votes"] is None


@pytest.mark.parametrize("fields", [
    {"Response": "False", "Error": "Movie not found!"}, {"Type": "series"},
    {"Type": "episode"}, {"imdbID": "N/A"},
])
def test_lookup_no_movie(movie, queries, fields):
    movie.update(fields)
    assert omdb.lookup("North", 2012) is None
    assert len(queries) == 1


def test_api_errors_are_not_misses_or_secret_leaks(movie, queries, monkeypatch):
    movie.update(Response="False", Error="Request limit reached!")
    with pytest.raises(RuntimeError):
        omdb.lookup("North", None)

    def timeout(*args, **kwargs):
        raise requests.Timeout("url?apikey=test-key")

    monkeypatch.setattr(requests, "get", timeout)
    with pytest.raises(RuntimeError) as error:
        omdb.enrich({"imdb_id": "tt1234567", "detail": {}})
    assert "test-key" not in str(error.value)
    assert error.value.__suppress_context__


def test_enrich_by_id_preserves_existing_fields_and_fills_gaps(queries, movie):
    detail = {
        "id": 42, "title": "Nord", "overview": "Original", "runtime": 97,
        "credits": {"crew": [{"job": "Director", "name": "A. Original"}], "cast": []},
    }
    bundle = {"imdb_id": "tt1234567", "detail": detail, "plot": "Original", "tmdb_rating": 8.5}
    omdb.enrich(bundle)
    assert queries[0]["i"] == "tt1234567" and "t" not in queries[0]
    assert detail["title"] == "Nord" and detail["runtime"] == 97
    assert bundle["plot"] == detail["overview"] == "Original"
    assert bundle["tmdb_rating"] == 8.5
    assert bundle["omdb"]["imdb_votes"] == 1234
    assert detail["credits"]["cast"][0]["name"] == "A. One"
    assert [m["name"] for m in detail["credits"]["crew"]] == ["A. Original", "D. Four"]
    assert detail["production_countries"][0]["name"] == "France"
    empty = {"detail": {"title": "Nord"}, "imdb_id": "tt1234567"}
    omdb.enrich(empty)
    assert empty["plot"] == empty["detail"]["overview"] == movie["Plot"]


def test_no_title_fallback_or_cross_id_enrichment(queries):
    bundle = {"detail": {"title": "Nord"}}
    omdb.enrich(bundle)
    assert not queries
    bundle = {"detail": {"title": "Nord"}, "imdb_id": "tt7654321"}
    omdb.enrich(bundle)
    assert len(queries) == 1
    assert not bundle.get("omdb") and not bundle.get("plot")


def test_enrichment_without_imdb_never_guesses_by_title(tmp_path, queries):
    bundle = {"detail": {"title": "Nord", "id": 42}, "tmdb_rating": 6.8, "tmdb_votes": 18}
    omdb.enrich(bundle)
    path = tmp_path / "film.nfo"
    nfo_builder.populate_and_persist_nfo(
        bundle, 42, str(tmp_path / "film"), str(path), None, None,
        config.RunConfig(), None, None, "film.mkv",
    )
    root = ET.parse(path).getroot()
    assert not queries
    assert root.findtext("uniqueid[@type='tmdb']") == "42"
    assert root.find("uniqueid[@type='imdb']") is None
    assert root.findtext("ratings/rating[@name='themoviedb']/votes") == "18"


def test_find_movie_only(monkeypatch):
    result = {"tv_results": [{"id": 9}], "movie_results": []}

    def find(path, *, external_source):
        assert path == "find/tt1234567" and external_source == "imdb_id"
        return result

    monkeypatch.setattr(omdb, "tmdb_get", find)
    assert omdb.find_movie("tt1234567") is None
    result["movie_results"].append({"id": 41})
    assert omdb.find_movie("tt1234567") == 41
    result.clear()
    with pytest.raises(RuntimeError):
        omdb.find_movie("tt1234567")
