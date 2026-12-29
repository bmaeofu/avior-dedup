"""Tests für den Scan-Loop: vorhandene NFOs, Artwork-Modi, Summary-Labels."""
from contextlib import contextmanager
from io import StringIO
from pathlib import Path
from threading import Event, local

import pytest

from movie_metadata import llm
from movie_metadata.config import RunConfig
from avior_dedup.scraper import file_processor, scan as scan_module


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


@pytest.mark.parametrize("second_result", ["created", "no_match", "no_detail"])
def test_fallback_allows_next_search_but_orders_nfo_and_marker_writes(
    tmp_path, monkeypatch, second_result
):
    for name in ("Alpha.mkv", "Bravo.mkv"):
        (tmp_path / name).touch()
    if second_result == "created":
        (tmp_path / "Bravo.mp4").touch()

    monkeypatch.setattr(scan_module, "ensure_llm_preflight", lambda *a, **kw: None)
    monkeypatch.setattr(llm, "independent_decisions_enabled", lambda: True)
    real_scope = llm.plot_comparison_scope
    worker = local()
    second_ready = Event()
    searches = []
    writes = []

    @contextmanager
    def scope(on_fallback, before_write):
        worker.fallback = on_fallback

        def ordered_write():
            if worker.title == "Bravo":
                second_ready.set()
            before_write()

        with real_scope(on_fallback, ordered_write):
            yield

    def search(*args, base_path, **kwargs):
        worker.title = Path(base_path).name
        searches.append(worker.title)
        if worker.title == "Alpha":
            worker.fallback()
            assert second_ready.wait(5), "Bravo did not reach its write during Alpha's fallback"
            return {"id": 1}, 1.0
        if second_result == "no_match":
            return None, 0.0
        return {"id": 2}, 1.0

    def fetch(movie_id, media_type):
        if movie_id == 2 and second_result == "no_detail":
            return {}
        return {"detail": {"id": movie_id}}

    def persist(bundle, movie_id, base_path, nfo_path, *args):
        writes.append(Path(nfo_path).name)
        Path(nfo_path).write_text("<movie/>", encoding="utf-8")

    mark_failed = file_processor.mark_failed

    def mark(base_path):
        writes.append(Path(base_path).name + ".scrapefail")
        mark_failed(base_path)

    monkeypatch.setattr(llm, "plot_comparison_scope", scope)
    monkeypatch.setattr(file_processor, "find_matching_candidate_single_query", search)
    monkeypatch.setattr(file_processor, "fetch_tmdb_bundle", fetch)
    monkeypatch.setattr(file_processor, "populate_and_persist_nfo", persist)
    monkeypatch.setattr(file_processor, "mark_failed", mark)
    out = StringIO()
    summary = scan_module.run_create_missing_nfo_scan(
        str(tmp_path), "out.txt", RunConfig(scan_all=True, use_plot_similarity=True), out, None
    )

    assert searches == ["Alpha", "Bravo"]
    second_file = "Bravo.nfo" if second_result == "created" else "Bravo.scrapefail"
    assert writes == ["Alpha.nfo", second_file]
    assert (tmp_path / second_file).exists()
    assert summary.scanned == (3 if second_result == "created" else 2)
    assert summary.created == (2 if second_result == "created" else 1)
    assert summary.exists == int(second_result == "created")
    assert summary.skipped == int(second_result == "no_match")
    assert summary.failed == int(second_result == "no_detail")
    text = out.getvalue()
    assert text.index("Alpha.mkv") < text.index("Bravo.mkv") < text.index("SUMMARY:")
