"""Example sidecars carried over from add_rating-ui/Test/1.

The 20 files copied into test-data/add_rating/add-rating-ui-examples are the
ones that were not already present in test-data/add_rating. They keep the
extraction cases of the original consumer runnable in this repository.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from movie_metadata.metadata import (
    extract_log_meta_year_and_countries,
    extract_txt_meta_year_and_countries,
)

FIXTURES = Path(__file__).resolve().parents[1] / "test-data" / "add_rating" / "add-rating-ui-examples"


@pytest.mark.parametrize(
    ("name", "year"),
    [
        ("... und dann kam Wanda.txt", "2014"),
        ("... und dann kam Polly.txt", "2003"),
    ],
)
def test_txt_examples_keep_their_year(name: str, year: str | None) -> None:
    lines = (FIXTURES / name).read_text(encoding="utf-8", errors="replace").splitlines()
    result = extract_txt_meta_year_and_countries(lines)
    assert (result[0] or None) == year


def test_old_log_example_keeps_its_year() -> None:
    lines = (FIXTURES / "Tsunami - Das Leben danach.log").read_text(
        encoding="utf-8", errors="replace"
    ).splitlines()
    result = extract_log_meta_year_and_countries(lines)
    assert result[0] == "2012"


def test_all_copied_sidecars_are_readable() -> None:
    files = [p for p in FIXTURES.iterdir() if p.is_file()]
    assert len(files) == 20
    for path in files:
        if path.suffix.lower() in {".txt", ".log", ".nfo", ".plot.txt"}:
            assert path.read_text(encoding="utf-8", errors="replace")
