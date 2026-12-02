"""Tests für den Scan-Loop: vorhandene NFOs, Artwork-Modi, Summary-Labels."""
from pathlib import Path

import pytest

from movie_metadata.config import RunConfig
from avior_dedup.scraper import scan as scan_module


def _prepare(tmp_path: Path) -> Path:
    (tmp_path / "Film.mkv").write_text("video", encoding="utf-8")
    (tmp_path / "Film.nfo").write_text(
        '<movie><title>Film</thumb></movie>', encoding="utf-8"
    )
    return tmp_path


def test_existing_nfo_is_counted_and_logged(tmp_path, capsys):
    source = _prepare(tmp_path)

    summary = scan_module.run_create_missing_nfo_scan(
        str(source), str(source / "out.txt"), RunConfig(), None, None
    )

    assert summary.exists == 1
    assert summary.created == 0
    assert "SKIP CREATE NFO: already exists" in capsys.readouterr().out


def test_no_artwork_work_without_artwork_option(tmp_path, monkeypatch):
    """Ohne Artwork-Option darf keine Artwork-Funktion angefasst werden."""
    source = _prepare(tmp_path)

    def fail(*_args, **_kwargs):
        raise AssertionError("Artwork-Funktion ohne Artwork-Option aufgerufen")

    monkeypatch.setattr(scan_module, "check_nfo_artwork", fail)
    monkeypatch.setattr(scan_module, "mark_artwork_problem", fail)
    monkeypatch.setattr(scan_module, "update_missing_artwork_from_nfo", fail)

    summary = scan_module.run_create_missing_nfo_scan(
        str(source), str(source / "out.txt"), RunConfig(), None, None
    )

    assert summary.exists == 1


@pytest.mark.parametrize(
    ("cfg", "expected"),
    [
        (RunConfig(), "inaktiv (vorhandene NFOs bleiben unberührt)"),
        (RunConfig(report_artwork=True), "Report (nur prüfen, keine Änderung)"),
        (RunConfig(mark_artwork_problems=True), "nfostatus markieren"),
        (RunConfig(update_missing_artwork=True), "fehlende/defekte Bildinformationen ergänzen"),
    ],
)
def test_artwork_mode_label(cfg, expected):
    assert scan_module._artwork_mode_label(cfg) == expected


@pytest.mark.parametrize(
    ("cfg", "expected"),
    [
        (RunConfig(), "aktiv (nur wenn TMDb kein Poster liefert)"),
        (RunConfig(update_missing_artwork=True), "aktiv (nur wenn TMDb kein Poster liefert)"),
        (RunConfig(report_artwork=True), "inaktiv (dieser Lauf schreibt kein Artwork)"),
        (RunConfig(mark_artwork_problems=True), "inaktiv (dieser Lauf schreibt kein Artwork)"),
    ],
)
def test_omdb_poster_fallback_label(cfg, expected):
    assert scan_module._omdb_poster_fallback_label(cfg) == expected


def test_update_mode_does_not_count_exists(tmp_path, monkeypatch):
    """Artwork-Modus ersetzt den Skip-Pfad, nicht ergänzt ihn."""
    from avior_dedup.scraper.models import FileStatus

    source = _prepare(tmp_path)
    monkeypatch.setattr(
        scan_module,
        "update_missing_artwork_from_nfo",
        lambda *_args, **_kwargs: FileStatus.ARTWORK_NO_TMDB_ID,
    )

    summary = scan_module.run_create_missing_nfo_scan(
        str(source), str(source / "out.txt"), RunConfig(update_missing_artwork=True), None, None
    )

    assert summary.artwork_no_tmdb_id == 1
    assert summary.exists == 0


def test_report_mode_does_not_count_exists(tmp_path, monkeypatch, capsys):
    source = _prepare(tmp_path)
    monkeypatch.setattr(scan_module, "check_nfo_artwork", lambda _path: "poster_dead")

    summary = scan_module.run_create_missing_nfo_scan(
        str(source), str(source / "out.txt"), RunConfig(report_artwork=True), None, None
    )

    assert summary.artwork_report_problems == 1
    assert summary.exists == 0
    assert "SKIP CREATE NFO" not in capsys.readouterr().out
