"""Tests für die Summary-Zeile des Scans (Kern-Zähler vs. Artwork-Zähler)."""
from avior_dedup.scraper.models import ScanSummary


def test_creation_run_shows_core_counters_without_artwork_noise():
    summary = ScanSummary(created=3, exists=2, failed=1, scanned=6)

    line = summary.formatted()

    assert "created=3" in line
    assert "exists=2" in line
    assert "failed=1" in line
    assert "scanned=6" in line
    assert "artwork_" not in line


def test_artwork_counters_are_added_when_used():
    summary = ScanSummary(scanned=5, updated_artwork=2, artwork_exists=3)

    line = summary.formatted()

    assert "updated_artwork=2" in line
    assert "artwork_exists=3" in line
    assert "artwork_no_poster_source=0" in line
    assert "created=0" in line


def test_empty_run_is_explained_by_scanned_zero():
    line = ScanSummary().formatted()

    assert line.startswith("created=0 exists=0 failed=0")
    assert line.endswith("scanned=0")
