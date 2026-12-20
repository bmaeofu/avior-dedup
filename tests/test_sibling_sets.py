"""The three consumers must agree on sibling detection.

ONE shared table (``avior_dedup.sibling_sets``) backs searchmove,
move_transcoded and add_rating: subtitles (``.srt``/``.ttml``/``.ass``) and
``.mpg`` must travel with a recording in every module, and the stem helper
must be byte-identical so no module silently drops or adds sidecars.
"""

from __future__ import annotations

import os

from avior_dedup.add_rating import scanner as add_rating_scanner
from avior_dedup.move_transcoded import mover as move_transcoded_mover
from avior_dedup.searchmove import models as searchmove_models
from avior_dedup.searchmove import mover as searchmove_mover
from avior_dedup.sibling_sets import (
    MD_CANDIDATES,
    RELATED_SUFFIXES,
    STRIP_EXTENSIONS,
    VIDEO_SUFFIXES,
    strip_to_stem,
)

_MODULES = (searchmove_models, move_transcoded_mover, add_rating_scanner)


def _md_candidates(module) -> list[str]:
    """The module's md-candidate table under whichever name it exports."""
    return getattr(module, "MD_CANDIDATES", None) or module.md_candidates


def test_tables_are_identical_across_modules():
    for module in _MODULES:
        assert _md_candidates(module) == MD_CANDIDATES, module.__name__
        assert module.VIDEO_SUFFIXES == VIDEO_SUFFIXES, module.__name__
    assert searchmove_models.RELATED_SUFFIXES == RELATED_SUFFIXES
    assert move_transcoded_mover.RELATED_SUFFIXES == RELATED_SUFFIXES
    assert searchmove_models.STRIP_EXTENSIONS == STRIP_EXTENSIONS
    assert move_transcoded_mover.STRIP_EXTENSIONS == STRIP_EXTENSIONS


def test_subtitle_sidecars_and_mpg_are_in_every_siblings_table():
    for suffix in (".srt", ".ttml", ".ass", ".mpg"):
        assert suffix in MD_CANDIDATES or suffix in VIDEO_SUFFIXES
        assert suffix in RELATED_SUFFIXES
    for module in _MODULES:
        rename_suffixes = list(dict.fromkeys(_md_candidates(module)
                                             + module.VIDEO_SUFFIXES))
        for suffix in (".srt", ".ttml", ".ass", ".mpg"):
            assert suffix in rename_suffixes, (module.__name__, suffix)


def test_find_related_files_agrees_between_searchmove_and_move_transcoded(tmp_path):
    names = [
        "Film A.nfo", "Film A.mkv", "Film A.mpg", "Film A.srt",
        "Film A.ttml", "Film A.ass", "Film A.txt", "Film A.plot.txt",
        "Film A-fanart.jpg", "Film A.batch.log", "Other B.mkv",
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
    expected.discard("Film A.batch.log")  # never part of the set
    assert searchmove_siblings == expected
    assert move_transcoded_siblings == expected


def test_stem_helper_is_shared_and_identical():
    samples = {
        "X.mkv": "X",
        "X.mkv.INFO.log": "X",
        "X.nfo": "X",
        "X.plot.txt": "X",
        "X-fanart.jpg": "X",
        "X.srt": "X",
        "X.mpg": "X",
        "X.batch.log": "X.batch",
        "Film (1999).mkv": "Film (1999)",
    }
    for filename, stem in samples.items():
        assert strip_to_stem(filename) == stem, filename
        assert searchmove_mover._strip_to_stem(filename) == stem, filename
        assert move_transcoded_mover.strip_to_stem(filename) == stem, filename
        assert searchmove_models.strip_to_stem(filename) == stem, filename
