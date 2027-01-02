"""Automatic episode-prefill worker and its cooperative NFO lock."""

from pathlib import Path
import time
import xml.etree.ElementTree as ET

import pytest

from avior_dedup import episode_prefill
from avior_dedup.selection_files import SelectionError

CHOICE = {
    'kind': 'episode', 'tmdb_id': 123, 'imdb_id': 'tt1234567',
    'tmdb_series_id': 456, 'imdb_series_id': 'tt7654321',
    'season': 1, 'episode': 2, 'score': None,
}
DETAIL = {
    **CHOICE, 'title': 'Folgentitel', 'series_title': 'Serie',
    'original_title': 'Original', 'release_date': '2020-05-04', 'runtime': 44,
    'overview': 'Plot', 'production_countries': [], 'genres': [],
    'credits': {'cast': []}, 'vote_average': 7.5, 'vote_count': 10,
    'imdb_rating': 8.1, 'imdb_votes': 200, 'year': 2020,
}


@pytest.fixture
def video(tmp_path):
    path = tmp_path / 'Serie - Folge.mkv'
    path.write_bytes(b'video')
    return path


def _context(video, fingerprint='a' * 64, meta=None):
    return {
        'video': video, 'source': 'txt', 'sidecar': None, 'meta': meta or {},
        'fingerprint': fingerprint, 'source_year': 2020,
        'recording_title': 'Serie', 'recording_info': 'Folgentitel',
        'recording_plot': 'Plot', 'warnings': [], 'has_more': False,
        'stage': lambda _: None, 'cancelled': lambda: False,
    }


def _fake(monkeypatch, *, resolved=None, context_factory=None):
    from avior_dedup.scraper import manual_candidates as api

    calls = []

    def resolve(ctx, *, series_name, season, episode_hint=None):
        calls.append((series_name, season, episode_hint))
        return resolved or {
            'status': 'unique', 'choice': dict(CHOICE), 'detail': dict(DETAIL),
            'matches': [dict(CHOICE)], 'reason': None,
        }

    monkeypatch.setattr(
        api, 'recording_context',
        context_factory or (lambda path, require_nfo=True: _context(path)),
    )
    monkeypatch.setattr(api, 'resolve_episode_match', resolve)
    return calls


def test_missing_nfo_creates_identity_and_removes_marker_only_on_success(video, monkeypatch):
    _fake(monkeypatch)
    marker = video.with_suffix('.scrapefail')
    marker.write_bytes(b'old')
    result = episode_prefill.process_episode(
        video, series_name='Serie', season=1, episode_hint=2,
        timeout_seconds=60, runtime={},
    )
    assert result['status'] == 'applied' and result['ok']
    root = ET.parse(video.with_suffix('.nfo')).getroot()
    assert root.tag == 'episodedetails'
    assert root.findtext('uniqueid') or root.findtext('uniqueid[@type="tmdb_episode"]')
    assert root.findtext('season') == '1' and root.findtext('episode') == '2'
    assert root.findtext('title') == 'Folgentitel'
    assert root.findtext('nfostatus') == 'created'
    assert root.find('avior_manual_match') is None
    assert not marker.exists()
    assert result['afterworks'][0]['status'] == 'done'


def test_existing_nfo_is_merged_without_losing_content(video, monkeypatch):
    _fake(monkeypatch)
    video.with_suffix('.nfo').write_bytes(
        b'<movie><title>Alt</title><plot>Bestehend</plot>'
        b'<nfostatus>Check nfo file (year_difference=5)</nfostatus>'
        b'<ratings><rating name="imdb" max="10"><value>9.000000</value>'
        b'<votes>5</votes></rating></ratings></movie>'
    )
    result = episode_prefill.process_episode(
        video, series_name='Serie', season=1, episode_hint=2,
        timeout_seconds=60, runtime={},
    )
    assert result['status'] == 'applied'
    root = ET.parse(video.with_suffix('.nfo')).getroot()
    assert root.tag == 'episodedetails'
    assert root.findtext('title') == 'Alt'
    assert root.findtext('plot') == 'Bestehend'
    assert root.findtext('nfostatus') == 'Check nfo file (year_difference=5)'
    assert root.findtext('ratings/rating[@name="imdb"]/value') == '9.000000'
    assert root.find('ratings/rating[@name="themoviedb"]') is not None
    assert root.findtext('tmdb_series_id') == '456'


def test_valid_identity_is_not_overwritten_without_provider_calls(video, monkeypatch):
    calls = _fake(monkeypatch)
    original = (
        b'<episodedetails><title>Alt</title>'
        b'<uniqueid type="tmdb_episode">123</uniqueid>'
        b'<uniqueid type="imdb">tt1234567</uniqueid>'
        b'<tmdb_series_id>456</tmdb_series_id><imdb_series_id>tt7654321</imdb_series_id>'
        b'<season>1</season><episode>2</episode></episodedetails>'
    )
    video.with_suffix('.nfo').write_bytes(original)
    result = episode_prefill.process_episode(
        video, series_name='Serie', season=1, episode_hint=2,
        timeout_seconds=60, runtime={},
    )
    assert result['status'] == 'skipped' and result['reason'] == 'identity_present'
    assert calls == []
    assert video.with_suffix('.nfo').read_bytes() == original


def test_invalid_xml_and_missing_season_skip_without_provider_calls(video, monkeypatch):
    calls = _fake(monkeypatch)
    video.with_suffix('.nfo').write_bytes(b'<movie><title>broken')
    result = episode_prefill.process_episode(
        video, series_name='Serie', season=1, episode_hint=2,
        timeout_seconds=60, runtime={},
    )
    assert result['status'] == 'skipped' and result['reason'] == 'nfo_not_preservable'
    video.with_suffix('.nfo').unlink()
    result = episode_prefill.process_episode(
        video, series_name='Serie', season=None, episode_hint=None,
        timeout_seconds=60, runtime={},
    )
    assert result['status'] == 'skipped' and result['reason'] == 'season_unknown'
    assert calls == []


def test_ambiguous_or_timeout_is_reported_without_write(video, monkeypatch):
    video.with_suffix('.nfo').write_bytes(b'<movie><title>Alt</title></movie>')
    calls = _fake(monkeypatch, resolved={
        'status': 'ambiguous', 'reason': 'ambiguous_episode', 'matches': [],
    })
    result = episode_prefill.process_episode(
        video, series_name='Serie', season=1, episode_hint=2,
        timeout_seconds=60, runtime={},
    )
    assert result['status'] == 'skipped' and result['reason'] == 'ambiguous_episode'
    assert video.with_suffix('.nfo').read_bytes() == b'<movie><title>Alt</title></movie>'
    assert calls


def test_cancel_during_episode_stops_without_writing_or_reporting(tmp_path, monkeypatch):
    from avior_dedup.scraper import manual_candidates as api

    first = tmp_path / 'Serie - Eins.mkv'
    second = tmp_path / 'Serie - Zwei.mkv'
    first.write_bytes(b'video')
    second.write_bytes(b'video')
    cancelled = {'value': False}
    calls = []

    def resolve(ctx, *, series_name, season, episode_hint=None):
        calls.append(series_name)
        assert ctx['cancelled']() is False
        cancelled['value'] = True
        return {
            'status': 'unique', 'choice': dict(CHOICE), 'detail': dict(DETAIL),
            'matches': [dict(CHOICE)], 'reason': None,
        }

    monkeypatch.setattr(api, 'recording_context', lambda path, require_nfo=True: _context(path))
    monkeypatch.setattr(api, 'resolve_episode_match', resolve)
    events = []
    paths = [str(first), str(second)]
    results = episode_prefill.run_episode_prefill_job(
        {
            'series_name': 'Serie', 'timeout_seconds': 60, 'paths': paths,
            'hints': {path: {'season': 1, 'episode': 2} for path in paths},
        },
        progress=events.append,
        cancel_requested=lambda: cancelled['value'],
    )
    assert results == []
    assert calls == ['Serie']
    assert not first.with_suffix('.nfo').exists()
    assert not second.with_suffix('.nfo').exists()
    assert [event for event in events if 'result' in event] == []


def test_provider_warnings_are_preserved_for_failed_results(video, monkeypatch):
    video.with_suffix('.nfo').write_bytes(b'<movie><title>Alt</title></movie>')
    _fake(monkeypatch, resolved={
        'status': 'unavailable', 'reason': 'provider_unavailable',
        'warnings': ['OMDb: Anfrage fehlgeschlagen.'], 'matches': [],
    })
    result = episode_prefill.process_episode(
        video, series_name='Serie', season=1, episode_hint=2,
        timeout_seconds=60, runtime={},
    )
    assert result['status'] == 'failed' and result['reason'] == 'provider_unavailable'
    assert result['warnings'] == ['OMDb: Anfrage fehlgeschlagen.']


def test_missing_video_is_skipped(tmp_path):
    result = episode_prefill.process_episode(
        tmp_path / 'missing.mkv', series_name='Serie', season=1, episode_hint=2,
        timeout_seconds=60, runtime={},
    )
    assert result['status'] == 'skipped' and result['reason'] == 'missing_file'


def test_shared_lock_blocks_a_second_writer(tmp_path):
    from avior_dedup.nfo_lock import NfoLockError, recording_lock

    path = tmp_path / 'Film.mkv'
    path.write_bytes(b'video')
    with recording_lock(path):
        started = time.monotonic()
        with pytest.raises(NfoLockError):
            with recording_lock(path, timeout=0.05):
                pass
        assert time.monotonic() - started < 2
    with recording_lock(path, timeout=0.05):
        pass


def test_marker_conflict_is_reported_as_afterwork(video, monkeypatch):
    from avior_dedup import nfo_lock

    _fake(monkeypatch)
    marker = video.with_suffix('.scrapefail')
    marker.write_bytes(b'old')
    original_write = episode_prefill.merge_manual_nfo

    def replace_then_change(staged, original, choice, detail, cfg):
        original_write(staged, original, choice, detail, cfg)
        marker.write_bytes(b'changed')

    video.with_suffix('.nfo').write_bytes(b'<movie><title>Alt</title></movie>')
    monkeypatch.setattr(episode_prefill, 'merge_manual_nfo', replace_then_change)
    result = episode_prefill.process_episode(
        video, series_name='Serie', season=1, episode_hint=2,
        timeout_seconds=60, runtime={},
    )
    assert result['status'] == 'applied'
    assert result['afterworks'][0]['status'] == 'conflict'
    assert marker.read_bytes() == b'changed'
