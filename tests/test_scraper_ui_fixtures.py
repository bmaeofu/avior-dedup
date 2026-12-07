"""Example videos with siblings carried over from movie-scraper-ui/Test/tobescraped.

The original UI shipped 66 small video/sibling examples. They are the inputs
for the scraper's metadata decision, so they stay testable in this repository.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from movie_metadata.metadata import extract_txt_metadata

FIXTURES = Path(__file__).resolve().parents[1] / "test-data" / "scraper" / "tobescraped"


@pytest.mark.parametrize(
    ("name", "year", "duration"),
    [
        ("Benedetta", "2021", 127),
        ("Der Flug des Phönix", "2004", 102),
        ("Der Tod eines Handlungsreisenden", "1985", 145),
    ],
)
def test_example_video_siblings_extract_the_expected_metadata(
    name: str, year: str, duration: int
) -> None:
    result = extract_txt_metadata((FIXTURES / name).as_posix())
    assert result is not None
    assert result["year"] == year
    assert result["duration"] == duration
    assert result["description"]


def test_every_example_video_has_a_sibling_and_parses() -> None:
    videos = sorted(FIXTURES.glob("*.mkv"))
    assert len(videos) == 10
    assert sum(1 for p in FIXTURES.rglob("*") if p.is_file()) == 66
    for video in videos:
        siblings = [p for p in FIXTURES.iterdir() if p.name.startswith(video.stem) and p != video]
        assert siblings, video.name
        assert extract_txt_metadata(video.with_suffix("").as_posix()) is not None
