"""Read-only recording snapshots, shared scoring and bounded chat assessment."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from movie_metadata import llm, llm_client

from avior_dedup import selected_recordings


@pytest.fixture
def manual():
    from avior_dedup.scraper import manual_candidates
    return manual_candidates


@pytest.fixture
def video(monkeypatch, tmp_path):
    monkeypatch.setattr(selected_recordings, 'MEDIA_ROOT', tmp_path)
    video = tmp_path / 'Film.1981.mkv'
    video.write_bytes(b'video')
    video.with_suffix('.nfo').write_bytes(b'<movie><year>2018</year><plot>wrong</plot></movie>')
    return video


LOG = ('arte HD 06.12.2025\n\nDer Film\n23:45..01:15\n\n'
       'Spielfilm Frankreich 2020 (Le film)\nEin Abenteuer im Jahr 1950.\n'
       '23:45:00 Start\nEncoder Info: USA 1992\n')


def test_txt_wins_even_without_year_and_preview_changes_nothing(manual, video):
    video.with_suffix('.txt').write_bytes(
        b'Series=Die Serie\nTitle=Episode\nInfo=(Original)\nDuration=01:10:00\n'
        b'Description=Im Jahr 1999 beginnt die Reise.\n')
    video.with_suffix('.log').write_text(LOG, encoding='utf-8')
    before = {p: p.read_bytes() for p in video.parent.iterdir()}
    ctx = manual.recording_context(video)
    assert (ctx['source'], ctx['source_year']) == ('txt', None)
    assert ctx['recording_title'] == 'Episode'
    assert ctx['recording_plot'] == 'Im Jahr 1999 beginnt die Reise.'
    assert ctx['meta']['series'] == 'Die Serie'
    assert ctx['meta']['bracketed_text_from_infoline'] == 'Original'
    assert ctx['meta']['duration'] == 70
    rows = [_row('1', None)]
    manual.rank_candidates(ctx, rows)
    assert isinstance(rows[0]['score'], (float, int))
    assert {p: p.read_bytes() for p in video.parent.iterdir()} == before
    video.with_suffix('.log').unlink()
    assert manual.recording_context(video)['fingerprint'] == ctx['fingerprint']


def test_log_only_epg_before_technical_lines(manual, video):
    video.with_suffix('.log').write_bytes(LOG.encode('cp1252'))
    ctx = manual.recording_context(video)
    assert (ctx['source'], ctx['source_year']) == ('log', 2020)
    assert ctx['recording_title'] == 'Der Film'
    assert 'abenteuer' in ctx['recording_plot'].lower()
    assert b'Encoder' not in ctx['sidecar']
    assert ctx['meta']['duration'] == 90
    assert ctx['meta']['bracketed_text_from_infoline'] == 'Le film'


@pytest.mark.parametrize('content', [LOG + 'Removed Filler Data', 'Timer Name: Spielfilm USA 2020', ''])
def test_no_epg_uses_stem_only(manual, video, content):
    video.with_suffix('.log.txt').write_text('Info=Drama USA 2000')
    video.with_suffix('.log').write_text(content)
    ctx = manual.recording_context(video)
    assert (ctx['source'], ctx['source_year'], ctx['sidecar']) == ('none', None, None)
    assert ctx['recording_title'] == video.stem
    assert not ctx['recording_plot']


@pytest.mark.parametrize('suffix,content', [
    ('.log', 'arte HD 06.12.2025\nTitel\n20:15..21:45\nIn Frankreich 1990 beginnt ihre Reise.\n'
             'Encoder Info: USA 2010\nSpielfilm Deutschland 2017'),
    ('.txt', 'Title=Film\nDescription=In Frankreich 1990 beginnt ihre Reise.|Teil zwei'),
])
def test_narrative_and_technical_years_do_not_filter(manual, video, suffix, content):
    video.with_suffix(suffix).write_text(content)
    ctx = manual.recording_context(video)
    assert ctx['source_year'] is None
    assert '1990' in ctx['recording_plot']


@pytest.mark.parametrize('content,year', [
    ('Description=Historienfilm, Tschechien 2017|Ein Abenteuer.', 2017),
    ('Description=Ein Abenteuer.|Großbritannien, 1998', 1998),
])
def test_structured_description_year_is_preserved(manual, video, content, year):
    video.with_suffix('.txt').write_bytes(content.encode('cp1252'))
    assert manual.recording_context(video)['source_year'] == year


def test_log_title_is_not_a_production_year(manual, video):
    video.with_suffix('.log').write_text('arte HD 06.12.2025\nFrankreich 1999\n20:15..21:45\n')
    ctx = manual.recording_context(video)
    assert ctx['recording_title'] == 'Frankreich 1999'
    assert ctx['source_year'] is None


def test_snapshot_detects_changes_without_reading_video(manual, video, monkeypatch):
    read = Path.read_bytes

    def read_sidecar(path):
        assert path != video
        return read(path)

    monkeypatch.setattr(Path, 'read_bytes', read_sidecar)
    txt = video.with_suffix('.txt')
    txt.write_bytes(b'Info=Drama USA 2020')
    ctx = manual.recording_context(video)
    assert ctx['source_year'] == 2020
    identities = [ctx['fingerprint']]
    for suffix, data in [('.txt', b'Info=Drama USA 2019'), ('.nfo', b'<movie/>'), ('.mkv', b'longer')]:
        video.with_suffix(suffix).write_bytes(data)
        identities.append(manual.recording_context(video)['fingerprint'])
    assert len(set(identities)) == 4
    txt.unlink()
    txt.mkdir()
    video.with_suffix('.log').write_text(LOG)
    with pytest.raises(selected_recordings.SelectionError):
        manual.recording_context(video)


def _row(key, score, kind='movie'):
    return dict(id=key, title='Titel', kind=kind, year=1990, score=score, fit=None,
                reason=None, assessed=False, plot='x' * 900, countries=['USA'], cast=['Jane'],
                detail={'title': 'Titel', 'release_date': '1990-01-01', 'vote_average': 8.5})


def test_score_is_unmodified_without_series_year_and_error_is_not_zero(manual, video, monkeypatch):
    video.with_suffix('.txt').write_text('Info=Drama USA 2020')
    video.with_suffix('.log').write_text(LOG)
    ctx = manual.recording_context(video)
    rows = [_row('bad', None), _row('series', None, 'series'), _row('zero', None)]
    roots, plot_roots = [], []

    def compare(root, base, out, log, *, cfg):
        assert not cfg.write_plot_comparison_data and not cfg.print_score
        assert Path(base).name == video.stem and Path(base).parent != video.parent
        assert Path(base + '.txt').exists() and not Path(base + '.log').exists()
        if cfg.use_plot_similarity:
            assert cfg.low_score_threshold == 1000 and cfg.llm_candidate_min_score == 0
            assert cfg.max_days_plot is None
            plot_roots.append(root)
            return [(80, 0.8, None, None, ''), (80, 0.0, None, None, ''),
                    (80, None, None, None, '')][len(plot_roots) - 1]
        assert not cfg.use_plot_similarity
        roots.append(root)
        return [(0, None, None, 'error', 'private'), (3.125, None, None, None, ''),
                (0, None, None, None, '')][len(roots) - 1]

    monkeypatch.setattr(llm, 'compare_nfo_with_external', compare)
    manual.rank_candidates(ctx, rows)
    assert [r['score'] for r in rows] == [3.125, 0, None]
    assert [r['plot_sim_score'] for r in rows] == [0.0, None, 0.8]
    manual.rank_candidates(ctx, [rows[0]])
    assert len(plot_roots) == 3
    assert not roots[1].findtext('year') and roots[0].findtext('year') == '1990'
    assert rows[0]['year'] == 1990 and rows[0]['detail']['release_date'] == '1990-01-01'
    assert 'private' not in str(ctx['warnings'])
    assert 'Plot-Ähnlichkeit nicht verfügbar' in ctx['warnings']


def _chat(monkeypatch, *handlers):
    routes = [SimpleNamespace(complete=handler) for handler in handlers]
    monkeypatch.setattr(llm_client, 'discover', lambda: SimpleNamespace(tasks={'chat': routes}))


def _answer(*results):
    return {'choices': [{'message': {'content': json.dumps({'results': list(results)})}}]}


def _fit(key, value):
    return {'id': key, 'fit': value, 'reason': 'Der Titel passt.'}


def test_assessment_ties_pagination_limits_and_stable_score(manual, video, monkeypatch):
    ctx = manual.recording_context(video)
    ctx['recording_plot'] = 'y' * 2500
    rows = [_row(str(n), 100 - min(n, 9) if n < 12 else 0) for n in range(13)]
    rows[0]['kind'] = 'series'
    calls = []

    def chat(messages, *, response_format):
        assert response_format == {'type': 'json_object'}
        text = messages[-1]['content']
        assert str(video.parent) not in text and 'wrong' not in text and 'vote_average' not in text
        data = json.loads(text)
        assert len(data['recording']['plot']) == 2000
        batch = data['candidates']
        assert 1 <= len(batch) <= 5
        for candidate in batch:
            assert len(candidate['plot']) == 800
            if candidate['id'] == '0':
                assert not candidate.get('year')
        calls.extend(r['id'] for r in batch)
        return _answer(*(_fit(r['id'], int(r['id'])) for r in batch))

    _chat(monkeypatch, chat)
    manual.assess_candidates(ctx, rows)
    assert [r['id'] for r in rows] == [str(i) for i in [*range(9), 11, 10, 9, 12]]
    assert rows[-1]['fit'] is None and not rows[-1]['assessed']
    rows.append(_row('13', 110))
    manual.assess_candidates(ctx, rows)
    assert calls == [str(i) for i in [*range(9), 10, 11, 9, 13]]
    manual.assess_candidates(ctx, rows, more=True)
    assert calls[-1] == '12' and rows[0]['score'] == 110


def test_unscored_rows_are_not_an_unlimited_automatic_tie(manual, video, monkeypatch):
    ctx = manual.recording_context(video)
    rows = [_row(str(n), None) for n in range(12)]
    requests = []

    def chat(messages, **kwargs):
        candidates = json.loads(messages[-1]['content'])['candidates']
        requests.extend(item['id'] for item in candidates)
        return _answer(*(_fit(item['id'], 80) for item in candidates))

    _chat(monkeypatch, chat)
    manual.assess_candidates(ctx, rows)
    assert not requests
    manual.assess_candidates(ctx, rows, more=True)
    assert len(requests) == 10 and sum(row['assessed'] for row in rows) == 10


def test_cancellation_prevents_fallback_and_next_batch(manual, video, monkeypatch):
    ctx = manual.recording_context(video)
    rows = [_row(str(n), n) for n in range(9)]

    def cancel(*args, **kwargs):
        ctx['cancelled'] = lambda: True
        return {'choices': [{'message': {'content': 'not JSON'}}]}

    _chat(monkeypatch, cancel, lambda *a, **kw: pytest.fail('cancelled'))
    manual.assess_candidates(ctx, rows)
    assert all(r['fit'] is None for r in rows)


def test_invalid_or_duplicate_answers_retry_only_unresolved(manual, video, monkeypatch):
    ctx = manual.recording_context(video)
    rows = [_row(str(i), 5) for i in range(5)]

    def first(*args, **kwargs):
        return _answer(_fit('0', 0), _fit('1', 42), _fit('1', 77), _fit('2', True),
                       _fit('3', 101), dict(_fit('4', 100), reason='x' * 301), _fit('foreign', 10))

    def second(messages, **kwargs):
        ids = [r['id'] for r in json.loads(messages[-1]['content'])['candidates']]
        assert ids == ['1', '2', '3', '4']
        return _answer(_fit('1', 90), _fit('0', 100))

    _chat(monkeypatch, first, second)
    manual.assess_candidates(ctx, rows)
    assert [r['fit'] for r in rows] == [90, 0, None, None, None]
    assert all(r['assessed'] for r in rows)
    assert 'KI-Bewertung nicht verfügbar' in ctx['warnings']


@pytest.mark.parametrize('failure', [RuntimeError('secret'), llm_client.ServiceError(422, 'secret')])
def test_unavailable_chat_preserves_list_and_422_stops(manual, video, monkeypatch, failure):
    ctx = manual.recording_context(video)
    rows = [_row('weak', -1), _row('best', 0)]

    def fail(*args, **kwargs):
        raise failure

    if isinstance(failure, llm_client.ServiceError):
        _chat(monkeypatch, fail, lambda *a, **kw: pytest.fail('must stop on 422'))
    else:
        monkeypatch.setattr(llm_client, 'discover', fail)
    manual.assess_candidates(ctx, rows)
    assert [r['id'] for r in rows] == ['best', 'weak']
    assert all(r['fit'] is None and r['reason'] is None for r in rows)
    assert ctx['warnings'] == ['KI-Bewertung nicht verfügbar']


def test_recording_context_without_nfo_has_distinct_fingerprint_state(manual, video):
    with_nfo = manual.recording_context(video)['fingerprint']
    nfo = video.with_suffix('.nfo')
    saved = nfo.read_bytes()
    nfo.unlink()
    with pytest.raises(selected_recordings.SelectionError):
        manual.recording_context(video)
    missing = manual.recording_context(video, require_nfo=False)
    assert missing['fingerprint'] != with_nfo
    assert missing['source'] == 'none' and missing['recording_title'] == video.stem
    nfo.write_bytes(saved)
    assert manual.recording_context(video, require_nfo=False)['fingerprint'] == with_nfo


def test_facade_exports_resolver_and_runtime(manual):
    from avior_dedup.scraper import manual_providers as providers

    assert manual.resolve_episode_match is providers.resolve_episode_match
    assert manual.new_provider_runtime is providers.new_provider_runtime
    assert {'resolve_episode_match', 'new_provider_runtime', 'fetch_choice'} <= set(manual.__all__)
