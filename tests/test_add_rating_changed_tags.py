"""Tests für _changed_tags_from_diff (Beschreibung eines UPDATED ohne Rating-Änderung)."""

from avior_dedup.add_rating.processing import _changed_tags_from_diff


def test_extracts_changed_element_names():
    diff = [
        "--- before",
        "+++ after",
        "@@ -1,3 +1,3 @@",
        "-  <year_diff>54</year_diff>",
        "+  <year_diff>2</year_diff>",
        "-  <nfo_score>10.00</nfo_score>",
        "+  <nfo_score>7.50</nfo_score>",
    ]
    assert _changed_tags_from_diff(diff) == ["nfo_score", "year_diff"]


def test_ignores_nfo_updated_only():
    diff = [
        "--- before",
        "+++ after",
        "-  <nfo_updated>2026-08-01</nfo_updated>",
        "+  <nfo_updated>2026-09-21</nfo_updated>",
    ]
    assert _changed_tags_from_diff(diff) == []


def test_reports_other_tags_alongside_nfo_updated():
    diff = [
        "-  <nfo_updated>2026-08-01</nfo_updated>",
        "+  <nfo_updated>2026-09-21</nfo_updated>",
        "+  <nfo_score_type>base</nfo_score_type>",
    ]
    assert _changed_tags_from_diff(diff) == ["nfo_score_type"]


def test_self_closing_and_attribute_lines():
    diff = [
        "-  <uniqueid type=\"imdb\" />",
        "+  <uniqueid type=\"imdb\">tt0063611</uniqueid>",
    ]
    assert _changed_tags_from_diff(diff) == ["uniqueid"]


def test_handles_empty_input():
    assert _changed_tags_from_diff([]) == []
    assert _changed_tags_from_diff(None) == []
