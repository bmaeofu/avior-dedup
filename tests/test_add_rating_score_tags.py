"""Tests für NFO score tags and plot-score cache synchronization."""

import xml.etree.ElementTree as ET

from avior_dedup.add_rating.processing import _invalidate_plot_similarity_cache_if_changed, _write_score_tags


def _root() -> ET.Element:
    r = ET.Element("movie")
    ET.SubElement(r, "title").text = "Test"
    return r


def _tags(r: ET.Element) -> dict[str, str]:
    return {c.tag: (c.text or "") for c in r}


def test_base_has_no_plot_comp():
    r = _root()
    changed = _write_score_tags(r, 12.5, 2, "not-run", None)
    t = _tags(r)
    assert changed is True
    assert t["nfo_score"] == "12.50"
    assert t["nfo_score_type"] == "base"
    assert t["year_diff"] == "2"
    assert "nfo_score_plot_comp" not in t


def test_fresh_llm_score_does_not_write_duplicate_plot_comp():
    r = _root()
    changed = _write_score_tags(r, 18.0, 1, "llm", 0.85)
    t = _tags(r)
    assert changed is True
    assert t["nfo_score"] == "18.00"
    assert t["nfo_score_type"] == "plot"
    assert "nfo_score_plot_comp" not in t
    assert t["year_diff"] == "1"


def test_legacy_plot_comp_is_removed_even_after_fresh_llm_comparison():
    r = _root()
    ET.SubElement(r, "nfo_score_plot_comp").text = "0.8500"
    changed = _write_score_tags(r, 18.0, 1, "llm", 0.9)
    assert changed is True
    assert r.findtext("nfo_score_type") == "plot"
    assert r.findtext("nfo_score_plot_comp") is None



def test_no_change_returns_false():
    r = _root()
    _write_score_tags(r, 12.5, 2, "not-run", None)
    changed = _write_score_tags(r, 12.5, 2, "not-run", None)
    assert changed is False
    assert _tags(r)["nfo_score"] == "12.50"


def test_cached_plot_score_sets_type_plot():
    r = _root()
    changed = _write_score_tags(r, 15.0, 0, "cached", 0.9)
    t = _tags(r)
    assert changed is True
    assert t["nfo_score_type"] == "plot"
    assert "nfo_score_plot_comp" not in t


def test_llm_error_without_score_sets_type_base():
    r = _root()
    _write_score_tags(r, 4.0, 3, "llm error", None)
    assert _tags(r)["nfo_score_type"] == "base"


def test_skipped_low_score_is_base():
    r = _root()
    _write_score_tags(r, 4.0, 3, "skipped-low-score", None)
    assert _tags(r)["nfo_score_type"] == "base"
    assert "nfo_score_plot_comp" not in _tags(r)


def test_year_diff_none_writes_nothing():
    r = _root()
    _write_score_tags(r, 10.0, None, "not-run", None)
    assert "year_diff" not in _tags(r)


def test_year_diff_removed_when_becomes_none():
    # Erst mit Differenz schreiben, dann fällt txt_year weg (year_diff=None) ->
    # der alte Wert muss entfernt werden.
    r = _root()
    _write_score_tags(r, 14.0, 54, "not-run", None)
    assert _tags(r)["year_diff"] == "54"
    changed = _write_score_tags(r, 14.0, None, "not-run", None)
    assert changed is True
    assert "year_diff" not in _tags(r)


def test_rescrape_plot_change_invalidates_cached_similarity():
    r = _root()
    ET.SubElement(r, "plot").text = "Updated plot"
    ET.SubElement(r, "plot_sim_score").text = "0.9500"
    ET.SubElement(r, "plot_sim_score_model").text = "gemma3:4b-it-q4_K_M"

    changed = _invalidate_plot_similarity_cache_if_changed(r, "Previous plot")

    assert changed is True
    assert r.findtext("plot_sim_score") is None
    assert r.findtext("plot_sim_score_date") is None
    assert r.findtext("plot_sim_score_model") is None


def test_rescrape_unchanged_plot_keeps_cached_similarity():
    r = _root()
    ET.SubElement(r, "plot").text = "Same plot"
    ET.SubElement(r, "plot_sim_score").text = "0.9500"
    ET.SubElement(r, "plot_sim_score_date").text = "2026-10-13"
    ET.SubElement(r, "plot_sim_score_model").text = "gemma3:4b-it-q4_K_M"

    changed = _invalidate_plot_similarity_cache_if_changed(r, " Same plot ")

    assert changed is False
    assert r.findtext("plot_sim_score") == "0.9500"
    assert r.findtext("plot_sim_score_date") == "2026-10-13"
    assert r.findtext("plot_sim_score_model") == "gemma3:4b-it-q4_K_M"

def test_llm_plot_score_persists_effective_model():
    r = _root()

    changed = _write_score_tags(r, 18.0, 1, "llm", 0.95, plot_sim_model="gemma3:4b-it-q4_K_M")

    assert changed is True
    assert _tags(r)["plot_sim_score_model"] == "gemma3:4b-it-q4_K_M"


def test_cached_score_keeps_model_that_generated_it():
    r = _root()
    ET.SubElement(r, "plot_sim_score").text = "0.9500"
    ET.SubElement(r, "plot_sim_score_model").text = "gemma3:4b-it-q4_K_M"

    _write_score_tags(r, 18.0, 1, "cached", 0.95)

    assert _tags(r)["plot_sim_score_model"] == "gemma3:4b-it-q4_K_M"

def test_missing_plot_score_removes_stale_model_name():
    r = _root()
    ET.SubElement(r, "plot_sim_score_model").text = "old-model"
    changed = _write_score_tags(r, 5.0, 1, "not-run", None)
    assert changed is True
    assert "plot_sim_score_model" not in _tags(r)
