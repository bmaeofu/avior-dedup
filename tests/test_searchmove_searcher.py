"""Sibling predicates in the text and XML matchers."""

import os
from types import SimpleNamespace

import pytest

from avior_dedup.searchmove import searcher


@pytest.fixture(params=[(searcher.search_text_file, "Movie.txt"), (searcher.search_xml_file, "Movie.nfo")])
def sibling_search(request, tmp_path, monkeypatch):
    search, filename = request.param
    source = tmp_path / filename
    source.write_text("<movie/>", encoding="utf-8")
    # Exercise the case-sensitive fallback without changing the host's os module.
    monkeypatch.setattr(searcher, "os", SimpleNamespace(name="posix", path=os.path, listdir=os.listdir))
    return search, str(source)


def test_unreadable_directory_does_not_match_missing_sibling(sibling_search, monkeypatch):
    search, path = sibling_search

    def denied(directory):
        raise PermissionError(directory)

    monkeypatch.setattr(searcher.os, "listdir", denied)
    with pytest.raises(PermissionError):
        search(path, [[["sibling:.mkv:!exists"]]])


def test_sibling_match_uses_job_directory_entries(sibling_search, tmp_path):
    search, path = sibling_search
    entries = {str(tmp_path): frozenset({"movie.mkv"})}
    assert search(path, [[["sibling:.mkv:exists"]]], entries=entries.__getitem__) is not None
    assert search(path, [[["sibling:.mkv:!exists"]]], entries=entries.__getitem__) is None
