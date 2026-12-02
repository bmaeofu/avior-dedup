"""Tests für die Artwork-Entscheidung in update_missing_artwork_from_nfo.

Regression: vorhandenes, aber nicht mehr erreichbares Artwork (alter TMDb-CDN
`d3gtl9l2a4fn1j.cloudfront.net`) wurde als "bereits vorhanden" übersprungen.
"""
import xml.etree.ElementTree as ET

from movie_metadata import nfo_xml
from avior_dedup.scraper import file_processor
from avior_dedup.scraper.models import FileStatus


def _offline_reachability(monkeypatch):
    """Erreichbarkeitsprüfung offline: veraltete Hosts tot, alles andere erreichbar."""
    def fake(url: str | None) -> bool:
        lowered = (url or "").lower()
        if not lowered:
            return False
        return not any(host in lowered for host in nfo_xml.LEGACY_ARTWORK_HOSTS)

    monkeypatch.setattr(nfo_xml, "_url_returns_image", fake)

CLOUDFRONT_NFO = (
    '<?xml version="1.0" encoding="utf-8"?>\n'
    '<movie>'
    '<title>Der große Sprung</title>'
    '<thumb aspect="poster" preview="http://d3gtl9l2a4fn1j.cloudfront.net/t/p/w500/a.jpg">'
    'http://d3gtl9l2a4fn1j.cloudfront.net/t/p/original/a.jpg</thumb>'
    '<fanart>'
    '<thumb preview="http://d3gtl9l2a4fn1j.cloudfront.net/t/p/w780/b.jpg">'
    'http://d3gtl9l2a4fn1j.cloudfront.net/t/p/original/b.jpg</thumb>'
    '</fanart>'
    '<uniqueid type="tmdb" default="true">46415</uniqueid>'
    '</movie>'
)

VALID_NFO = (
    '<?xml version="1.0" encoding="utf-8"?>\n'
    '<movie>'
    '<title>Gültig</title>'
    '<thumb aspect="poster">https://image.tmdb.org/t/p/original/p.jpg</thumb>'
    '<fanart><thumb>https://image.tmdb.org/t/p/original/f.jpg</thumb></fanart>'
    '<uniqueid type="tmdb" default="true">1</uniqueid>'
    '</movie>'
)


def test_dead_artwork_is_repaired_instead_of_skipped(tmp_path, monkeypatch):
    nfo = tmp_path / "Der große Sprung.nfo"
    nfo.write_text(CLOUDFRONT_NFO, encoding="utf-8")

    _offline_reachability(monkeypatch)
    monkeypatch.setattr(
        file_processor,
        "fetch_tmdb_bundle",
        lambda _tmdb_id: {"detail": {"poster_path": "/new.jpg", "backdrop_path": "/back.jpg"}},
    )

    status = file_processor.update_missing_artwork_from_nfo(str(nfo), None, None)

    assert status == FileStatus.UPDATED_ARTWORK
    root = ET.parse(nfo).getroot()
    assert root.findtext('thumb') == "https://image.tmdb.org/t/p/original/new.jpg"
    assert root.find('fanart').findtext('thumb') == "https://image.tmdb.org/t/p/original/back.jpg"


def test_dead_replacement_artwork_is_not_written(tmp_path, monkeypatch):
    """Ersatz-URLs werden vor dem Schreiben geprüft — auch TMDb-URLs."""
    nfo = tmp_path / "Der große Sprung.nfo"
    nfo.write_text(CLOUDFRONT_NFO, encoding="utf-8")

    monkeypatch.setattr(nfo_xml, "_url_returns_image", lambda _url: False)
    monkeypatch.setattr(
        file_processor,
        "fetch_tmdb_bundle",
        lambda _tmdb_id: {"detail": {"poster_path": "/dead.jpg", "backdrop_path": "/dead_b.jpg"}},
    )

    status = file_processor.update_missing_artwork_from_nfo(str(nfo), None, None)

    # Kein toter Link wird geschrieben; die nicht erreichbaren Einträge werden entfernt.
    assert status == FileStatus.UPDATED_ARTWORK
    root = ET.parse(nfo).getroot()
    assert not root.findtext('thumb')
    assert not root.findtext('fanart/thumb')


def test_valid_artwork_is_skipped_without_tmdb_fetch(tmp_path, monkeypatch):
    nfo = tmp_path / "Gültig.nfo"
    nfo.write_text(VALID_NFO, encoding="utf-8")

    _offline_reachability(monkeypatch)

    def fail_fetch(_tmdb_id):
        raise AssertionError("TMDb darf für gültiges Artwork nicht abgefragt werden")

    monkeypatch.setattr(file_processor, "fetch_tmdb_bundle", fail_fetch)

    status = file_processor.update_missing_artwork_from_nfo(str(nfo), None, None)

    assert status == FileStatus.ARTWORK_EXISTS
