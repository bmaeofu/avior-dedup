"""Tests für den Nur-Dateiname-Modus.

Ohne `.txt`/`.log` gibt es keine Vergleichsbasis für die Score-Bewertung; dann
gewinnt der nächstliegende TMDb-Treffer (Jahr aus dem Dateinamen als Filter).
"""
import xml.etree.ElementTree as ET
from pathlib import Path

from movie_metadata import candidates as cand_module
from movie_metadata import nfo_xml
from movie_metadata.config import RunConfig
from avior_dedup.scraper import file_processor, nfo_builder
from avior_dedup.scraper.models import FileStatus


def _cand(movie_id: int, title: str, year: int, original: str | None = None) -> dict:
    return {
        "id": movie_id,
        "title": title,
        "original_title": original or title,
        "release_date": f"{year}-01-01",
        "media_type": "movie",
    }


def _prepare(tmp_path: Path, name: str) -> Path:
    video = tmp_path / name
    video.write_bytes(b"")
    return video


def _offline(monkeypatch, pool: list[dict], allow_score: bool = False) -> None:
    monkeypatch.setattr(cand_module, "search_tmdb_candidates_for_titles", lambda *a, **k: pool)
    monkeypatch.setattr(
        cand_module, "fetch_tmdb_bundle", lambda *a, **k: {"detail": {"runtime": 130}}
    )
    monkeypatch.setattr(
        cand_module, "build_nfo_root_from_tmdb_detail", lambda _d: ET.fromstring("<movie />")
    )

    if allow_score:
        monkeypatch.setattr(
            cand_module, "compare_nfo_with_external", lambda *a, **k: (99.0, 0.0, None, "ok", "")
        )
    else:
        def fail_score(*_a, **_k):
            raise AssertionError("Score-Bewertung darf ohne .txt/.log nicht laufen")

        monkeypatch.setattr(cand_module, "compare_nfo_with_external", fail_score)
    # Kein Netz: Artwork- und OMDb-Aufrufe abschalten.
    monkeypatch.setattr(nfo_xml, "_url_returns_image", lambda _url: True)
    monkeypatch.setattr(nfo_builder, "fetch_omdb_imdb_data_with_fallback", lambda *a, **k: None)


def test_filename_only_creates_nfo_from_closest_hit(tmp_path, monkeypatch, capsys):
    video = _prepare(tmp_path, "Dogma (1999).mkv")
    _offline(monkeypatch, [_cand(1832, "Dogma", 1999), _cand(999, "Dogma 2", 2001)])
    monkeypatch.setattr(
        file_processor,
        "fetch_tmdb_bundle",
        lambda movie_id, media_type="movie": {
            "detail": {"title": "Dogma", "release_date": "1999-05-21", "runtime": 130}
        },
    )

    status = file_processor.create_missing_nfo_from_mkv(
        str(video), None, None, RunConfig(scan_all=True)
    )

    out = capsys.readouterr().out
    assert status == FileStatus.CREATED
    assert "DATEINAME-MODUS" in out
    assert "nächster TMDb-Treffer: 'Dogma'" in out
    nfo = tmp_path / "Dogma (1999).nfo"
    assert nfo.exists()
    assert ET.parse(nfo).getroot().findtext("title") == "Dogma"


def test_filename_only_uses_original_title_in_brackets(tmp_path, monkeypatch, capsys):
    video = _prepare(tmp_path, "Der Duft der grünen Papaya (Mùi du du xanh) (1993).mkv")
    _offline(monkeypatch, [
        _cand(11216, "The Scent of Green Papaya", 1993, original="Mùi đu đủ xanh"),
        _cand(999, "Green Papaya Stories", 1993),
    ])
    monkeypatch.setattr(
        file_processor,
        "fetch_tmdb_bundle",
        lambda movie_id, media_type="movie": {
            "detail": {"title": "Der Duft der grünen Papaya", "release_date": "1993-06-08"}
        },
    )

    status = file_processor.create_missing_nfo_from_mkv(
        str(video), None, None, RunConfig(scan_all=True)
    )

    assert status == FileStatus.CREATED
    assert "nächster TMDb-Treffer: 'The Scent of Green Papaya'" in capsys.readouterr().out


def test_metadata_present_keeps_score_path(tmp_path, monkeypatch, capsys):
    video = _prepare(tmp_path, "Dogma (1999).mkv")
    (tmp_path / "Dogma (1999).txt").write_text(
        "Titel: Dogma\nInfo=Spielfilm USA 1999\n", encoding="utf-8"
    )
    _offline(monkeypatch, [_cand(1832, "Dogma", 1999)], allow_score=True)
    monkeypatch.setattr(
        file_processor,
        "fetch_tmdb_bundle",
        lambda movie_id, media_type="movie": {
            "detail": {"title": "Dogma", "release_date": "1999-05-21"}
        },
    )

    status = file_processor.create_missing_nfo_from_mkv(
        str(video), None, None, RunConfig(scan_all=True)
    )

    out = capsys.readouterr().out
    assert status == FileStatus.CREATED
    assert "DATEINAME-MODUS" not in out
    assert "nfo_score=99.0" in out


RECORDER_LOG = """ServusTV HD Deutschland (AC3) 13.04.2024

E:\\Recording\\Dont Look Up-ServusTV HD Deutschland (AC3).ts

Device: Professional DVB Digital TV DVBS2 (1)

01:30:01 / 00:00:00 (~ 0,00 MB) Start
01:30:03 / 00:00:02 (~ 0,76 MB) PID 4920: H.264 Video, 16:9, fhdp, 25 fps
03:23:00 / 01:52:58 (~ 7040,84 MB) Stop

avior-go info
avior-go-2 - Thursday 2026-09-17 19:08:55 +0200 CEST

OriginalPath: /recording_pool/Manual/Dont Look Up (2021).mkv
Recorded/Length: 112m/-1m
Audio: MULTI
EncodeParams: []

Encoder Info:
OutputPath: /media/transcoded/HD1080/Dont Look Up (2021).mkv
Duration: 47m58.549137929s
Parameters: -n -qsv_device /dev/dri/renderD129 -hwaccel qsv -i /recording_pool/Manual/Dont Look Up (2021).mkv
"""


def test_recorder_log_without_metadata_uses_filename_mode(tmp_path, monkeypatch, capsys):
    """Ein Recorder-/Encoder-Log ohne EPG-Daten ist keine Vergleichsbasis (Praxis: Dont Look Up)."""
    video = _prepare(tmp_path, "Dont Look Up (2021).mkv")
    (tmp_path / "Dont Look Up (2021).log").write_text(RECORDER_LOG, encoding="utf-8")
    _offline(monkeypatch, [
        _cand(646380, "Don't Look Up", 2021),
        _cand(100, "Don't look up - Das Böse kommt von oben", 2009),
        _cand(300, "Don't Look Up", 2020),
    ])
    monkeypatch.setattr(
        file_processor,
        "fetch_tmdb_bundle",
        lambda movie_id, media_type="movie": {
            "detail": {"title": "Don't Look Up", "release_date": "2021-12-07", "runtime": 145}
        },
    )

    status = file_processor.create_missing_nfo_from_mkv(
        str(video), None, None, RunConfig(scan_all=True)
    )

    out = capsys.readouterr().out
    assert status == FileStatus.CREATED
    assert "DATEINAME-MODUS" in out
    assert "Jahr=2021" in out
    assert "nächster TMDb-Treffer: 'Don't Look Up' (id=646380, 2021)" in out
    assert (tmp_path / "Dont Look Up (2021).nfo").exists()
