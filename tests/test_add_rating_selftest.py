"""Extraction selftest against the copied add_rating fixtures."""

from __future__ import annotations

from pathlib import Path

from avior_dedup.add_rating.scanner import run_log_description_selftest

_FIXTURES = (
    Path(__file__).resolve().parent.parent
    / "test-data"
    / "add_rating"
    / "extraction of description"
)


def test_log_description_selftest_passes():
    assert _FIXTURES.is_dir(), f"missing fixtures: {_FIXTURES}"
    assert run_log_description_selftest(str(_FIXTURES)) is True
