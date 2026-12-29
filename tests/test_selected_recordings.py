"""Explicit selection jobs never process a directory or expose a partial NFO."""

import json
from datetime import date
from pathlib import Path

import pytest
from movie_metadata.metadata import extract_txt_metadata

from avior_dedup import selected_recordings as worker
from avior_dedup.add_rating.processing import RatingStatus
from avior_dedup.scraper.models import FileStatus

OFF = '--no-use-plot-similarity'
OLD = b'<movie><title>Old</title><nfostatus>Check nfo file</nfostatus><nfo_score>4,5</nfo_score></movie>'
NEW = b'<movie><title>New</title><uniqueid type="tmdb">123</uniqueid><year>2025</year></movie>'


@pytest.fixture
def video(tmp_path, monkeypatch):
    monkeypatch.setattr(worker, 'MEDIA_ROOT', tmp_path)
    path = tmp_path / 'Film.1.mkv'
    path.touch()
    path.with_suffix('.nfo').write_bytes(OLD)
    return path


def events(capsys):
    return [json.loads(line.removeprefix('__STATUS__'))
            for line in capsys.readouterr().out.splitlines() if line.startswith('__STATUS__')]


def test_rescrape_then_rate_with_independent_settings(video, monkeypatch, capsys):
    other = video.with_name('Other.nfo')
    other.write_bytes(OLD)
    video.with_suffix('.txt').write_text('Duration=01:35:00\n')
    (video.parent / 'movie_genres.yaml').write_text('movie_genres: [Drama]')
    video.with_suffix('.scrapefail').touch()

    def scrape(path, out, log, cfg, movie_genres):
        assert Path(path).name == video.name
        assert movie_genres == ['drama']
        assert cfg.use_runtime_validation and extract_txt_metadata(str(Path(path).with_suffix('')))['duration'] == 95
        assert not Path(path).with_suffix('.nfo').exists()
        assert cfg.scan_all and cfg.low_score_threshold == 8
        Path(path).with_suffix('.nfo').write_bytes(NEW)
        return FileStatus.CREATED

    def rate(path, out, log, cfg):
        assert Path(path).read_bytes() == NEW
        assert video.with_suffix('.nfo').read_bytes() == OLD
        assert cfg.low_score_threshold == 15 and cfg.nfostatus_reset
        assert not cfg.max_days and not cfg.use_plot_similarity
        Path(path).with_suffix('.plot.txt').write_text('comparison')
        return RatingStatus.PROCESSED

    monkeypatch.setattr(worker, 'create_missing_nfo_from_mkv', scrape)
    monkeypatch.setattr(worker, 'addrating2xmlfile', rate)
    worker.run_selected('rescrape', [str(video)], [
        OFF, '--scan-all', '--use-runtime-to-validate', '--exclude-failed', '0',
        '--low-score-threshold', '8', '--',
        OFF, '--max-days', '7', '--low-score-threshold', '15', '--write-plot-comparison-data',
    ])
    current, result = events(capsys)
    assert current == {'current': str(video)}
    row = result['result']
    assert row['ok'] and row['changed'] and row['tmdb_id'] == 123
    assert row['before']['nfo_score'] == 4.5 and row['after']['title'] == 'New'
    assert video.with_suffix('.nfo').read_bytes() == NEW
    assert video.with_suffix('.plot.txt').read_text() == 'comparison'
    assert not video.with_suffix('.scrapefail').exists()
    assert other.read_bytes() == OLD


@pytest.mark.parametrize('outcome', ['exception', 'invalid', 'failed'])
def test_discrepancy_rating_failure_keeps_original_and_continues(video, monkeypatch, capsys, outcome):
    next_video = video.with_name('Second.mp4')
    next_video.touch()
    next_video.with_suffix('.nfo').write_bytes(OLD)

    def rate(path, out, log, cfg):
        assert cfg.nfostatus_reset and cfg.update_nfo
        if Path(path).stem == video.stem:
            Path(path).write_bytes(b'<broken' if outcome == 'invalid' else NEW)
            if outcome == 'exception':
                raise OSError('write failed')
            if outcome == 'failed':
                return RatingStatus.FAILED
        return RatingStatus.PROCESSED

    monkeypatch.setattr(worker, 'addrating2xmlfile', rate)
    worker.run_selected('add_rating', [str(video), str(next_video)], [OFF, '--update-nfo'])
    _, first, current, second = events(capsys)
    assert not first['result']['ok'] and first['result']['before']['title'] == 'Old'
    assert video.with_suffix('.nfo').read_bytes() == OLD
    assert current == {'current': str(next_video)}
    assert second['result']['ok'] and not second['result']['changed']


def test_rating_only_change_keeps_disabled_plot_output(video, monkeypatch, capsys):
    plot = video.with_suffix('.plot.txt')
    plot.write_text('existing')

    def rate(path, *args):
        Path(path).write_bytes(OLD.replace(b'</movie>', b'<votes>1000</votes></movie>'))
        Path(path).with_suffix('.plot.txt').write_text('updated')
        return RatingStatus.PROCESSED

    monkeypatch.setattr(worker, 'addrating2xmlfile', rate)
    worker.run_selected('add_rating', [str(video)], [OFF])
    result = events(capsys)[1]['result']
    assert result['changed'] and result['before'] == result['after']
    assert plot.read_text() == 'existing'


def test_recent_nfo_skip_is_not_reported_as_success(video, capsys):
    original = f'<movie><nfo_updated>{date.today()}</nfo_updated></movie>'.encode()
    video.with_suffix('.nfo').write_bytes(original)
    worker.run_selected('add_rating', [str(video)], [OFF, '--max-days', '3'])
    row = events(capsys)[1]['result']
    assert not row['ok'] and 'skip' in row['error'].lower()
    assert video.with_suffix('.nfo').read_bytes() == original


def test_recent_scrapefail_excludes_only_selected_recording(video, monkeypatch, capsys):
    marker = video.with_suffix('.scrapefail')
    marker.touch()
    monkeypatch.setattr(worker, 'create_missing_nfo_from_mkv', lambda *args, **kwargs: pytest.fail('excluded'))
    worker.run_selected('rescrape', [str(video)], [OFF, '--exclude-failed', '4', '--', OFF])
    result = events(capsys)[1]['result']
    assert not result['ok'] and 'excluded' in result['error'].lower()
    assert marker.exists() and video.with_suffix('.nfo').read_bytes() == OLD


@pytest.mark.parametrize('status', [FileStatus.SKIPPED, FileStatus.CREATED])
def test_skip_or_second_stage_failure_preserves_nfo(video, monkeypatch, capsys, status):
    def scrape(path, *args, **kwargs):
        Path(path).with_suffix('.nfo').write_bytes(NEW)
        return status

    monkeypatch.setattr(worker, 'create_missing_nfo_from_mkv', scrape)
    monkeypatch.setattr(worker, 'addrating2xmlfile', lambda *args: RatingStatus.FAILED)
    worker.run_selected('rescrape', [str(video)], [OFF, '--', OFF])
    assert not events(capsys)[1]['result']['ok']
    assert video.with_suffix('.nfo').read_bytes() == OLD


def test_failed_nfo_commit_restores_comparison_and_artwork(video, monkeypatch, capsys):
    nfo = video.with_suffix('.nfo')
    plot = video.with_suffix('.plot.txt')
    poster = video.with_name(video.stem + '-poster.jpg')
    plot.write_text('old')
    poster.write_bytes(b'poster')
    replace = Path.replace

    def fail_commit(source, target):
        if target == nfo:
            raise OSError('cannot replace NFO')
        return replace(source, target)

    def rate(path, *args):
        Path(path).write_bytes(NEW)
        Path(path).with_suffix('.plot.txt').write_text('new')
        return RatingStatus.FILM_CHANGED

    monkeypatch.setattr(Path, 'replace', fail_commit)
    monkeypatch.setattr(worker, 'addrating2xmlfile', rate)
    worker.run_selected('add_rating', [str(video)], [OFF, '--write-plot-comparison-data'])
    assert not events(capsys)[1]['result']['ok']
    assert plot.read_text() == 'old' and poster.read_bytes() == b'poster'
    assert nfo.read_bytes() == OLD


def test_preflight_failure_reports_every_file_without_provider_details(video, monkeypatch, capsys):
    def fail(*args, **kwargs):
        raise RuntimeError('secret')

    monkeypatch.setattr(worker, 'ensure_llm_preflight', fail)
    monkeypatch.setattr(worker, 'create_missing_nfo_from_mkv', lambda *args: pytest.fail('must not scrape'))
    worker.run_selected('rescrape', [str(video), str(video.with_name('Other.mkv'))], [OFF, '--'])
    _, first, _, second = events(capsys)
    for result in (first['result'], second['result']):
        assert not result['ok'] and result['error'] == 'LLM preflight failed'
    assert video.with_suffix('.nfo').read_bytes() == OLD


@pytest.mark.parametrize('suffix', ['.nfo', '.txt', '.mkv'])
def test_symlinks_not_followed(video, monkeypatch, capsys, suffix):
    target = video.with_name('Other.nfo')
    target.write_bytes(OLD)
    link = video.with_suffix(suffix)
    link.unlink(missing_ok=True)
    try:
        link.symlink_to(target)
    except OSError as exc:
        pytest.skip(str(exc))
    monkeypatch.setattr(worker, 'addrating2xmlfile', lambda *args: pytest.fail('unsafe path'))
    worker.run_selected('add_rating', [str(video)], [OFF])
    assert not events(capsys)[1]['result']['ok']
    assert target.read_bytes() == OLD and link.is_symlink()
