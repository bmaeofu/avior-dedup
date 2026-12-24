"""Every consumer must use the shared suffix table.

``movie_metadata.suffixes`` is the only definition of video and sibling
suffixes. Searchmove, Move Transcoded, Add Rating and Scraper must agree on
subtitles, ``.batch.log``, ``.scrapefail``, images and video extensions, and
the stem/order helpers must be identical so no module drops or invents
sidecars.
"""

from __future__ import annotations

import os

from avior_dedup.add_rating import scanner as add_rating_scanner
from avior_dedup.move_transcoded import mover as move_transcoded_mover
from avior_dedup.scraper import scan as scraper_scan
from avior_dedup.searchmove import mover as searchmove_mover
from movie_metadata.suffixes import (
    ALL_SUFFIXES,
    STRIP_EXTENSIONS,
    VIDEO_SUFFIXES,
    match_suffix,
    strip_to_stem,
)


def test_consumers_use_the_shared_tables():
    assert move_transcoded_mover.ALL_SUFFIXES == ALL_SUFFIXES
    assert add_rating_scanner.ALL_SUFFIXES == ALL_SUFFIXES
    assert searchmove_mover.ALL_SUFFIXES == ALL_SUFFIXES
    assert move_transcoded_mover.ALL_SUFFIXES is ALL_SUFFIXES
    assert add_rating_scanner.ALL_SUFFIXES is ALL_SUFFIXES
    assert searchmove_mover.ALL_SUFFIXES is ALL_SUFFIXES
    assert scraper_scan.VIDEO_SUFFIXES == VIDEO_SUFFIXES
    assert ".mp2" not in VIDEO_SUFFIXES


def test_every_sibling_category_is_in_the_single_table():
    for suffix in (".srt", ".ttml", ".ass", ".mp4", ".batch.log", ".scrapefail",
                   "-keyart.jpg", "-landscape.jpg", ".mkv.INFO.log",
                   ".mp4.INFO.log"):
        assert suffix in ALL_SUFFIXES
    for recording_only in (".ts", ".mpg", ".mp2"):
        assert recording_only not in ALL_SUFFIXES
        assert recording_only not in VIDEO_SUFFIXES
    assert STRIP_EXTENSIONS
    assert match_suffix("Film.mkv.INFO.log") == ("Film", ".mkv.INFO.log")


def test_find_related_files_agrees_between_searchmove_and_move_transcoded(tmp_path):
    names = [
        "Film A.nfo", "Film A.mkv", "Film A.mp4", "Film A.srt",
        "Film A.ttml", "Film A.ass", "Film A.txt", "Film A.plot.txt",
        "Film A.mkv.INFO.log", "Film A.mp4.INFO.log", "Film A-fanart.jpg",
        "Film A-keyart.jpg", "Film A.batch.log", "Film A.scrapefail",
        "Other B.mkv",
    ]
    for name in names:
        (tmp_path / name).write_text("x", encoding="utf-8")

    searchmove_mover._DIRECTORY_FILE_INDEX_CACHE.clear()

    searchmove_siblings = {
        os.path.basename(p)
        for p in searchmove_mover.find_related_files(str(tmp_path / "Film A.nfo"))
    }
    move_transcoded_siblings = {
        os.path.basename(p)
        for p in move_transcoded_mover.find_related_files(str(tmp_path / "Film A.nfo"))
    }

    expected = {name for name in names if name.startswith("Film A")}
    assert searchmove_siblings == expected
    assert move_transcoded_siblings == expected


def test_stem_helper_is_shared_and_identical():
    samples = {
        "X.mkv": "X",
        "X.mkv.INFO.log": "X",
        "X.mp4": "X",
        "X.mp4.INFO.log": "X",
        "X.nfo": "X",
        "X.plot.txt": "X",
        "X-fanart.jpg": "X",
        "X-keyart.jpg": "X",
        "X.srt": "X",
        "X.batch.log": "X",
        "X.scrapefail": "X",
        "Film (1999).mkv": "Film (1999)",
    }
    for filename, stem in samples.items():
        assert strip_to_stem(filename) == stem, filename
        assert searchmove_mover._strip_to_stem(filename) == stem, filename
        assert move_transcoded_mover.strip_to_stem(filename) == stem, filename
