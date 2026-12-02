"""Tests for retry output naming."""

from __future__ import annotations

from pathlib import Path

from avior_dedup.server.run_utils import next_free_output_file


def test_uses_default_name_when_free(tmp_path: Path):
    assert Path(next_free_output_file(str(tmp_path), "rating_output.txt")).name == "rating_output.txt"


def test_increments_past_existing_files(tmp_path: Path):
    (tmp_path / "rating_output.txt").write_text("x", encoding="utf-8")
    (tmp_path / "rating_output_001.txt").write_text("x", encoding="utf-8")

    assert Path(next_free_output_file(str(tmp_path), "rating_output.txt")).name == "rating_output_002.txt"


def test_strips_directory_components(tmp_path: Path):
    result = next_free_output_file(str(tmp_path), "/some/other/rating_output.txt")

    assert Path(result).parent == tmp_path
    assert Path(result).name == "rating_output.txt"


def test_custom_name_keeps_stem_and_extension(tmp_path: Path):
    (tmp_path / "movies.txt").write_text("x", encoding="utf-8")

    assert Path(next_free_output_file(str(tmp_path), "movies.txt")).name == "movies_001.txt"


def test_repeated_retries_count_on_instead_of_stacking(tmp_path: Path):
    """Retrying a retry must produce _002, not rating_output_001_001.txt."""
    (tmp_path / "rating_output.txt").write_text("x", encoding="utf-8")
    (tmp_path / "rating_output_001.txt").write_text("x", encoding="utf-8")

    name = Path(
        next_free_output_file(str(tmp_path), "rating_output_001.txt")
    ).name

    assert name == "rating_output_002.txt"


def test_counter_like_suffix_without_base_is_kept(tmp_path: Path):
    """movies_2026.txt is a name, not a retry chain — count from it."""
    (tmp_path / "movies_2026.txt").write_text("x", encoding="utf-8")

    name = Path(next_free_output_file(str(tmp_path), "movies_2026.txt")).name

    assert name == "movies_2026_001.txt"

