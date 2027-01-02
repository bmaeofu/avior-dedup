"""Selected recordings: validate the whole selection before dispatching either writer."""

from __future__ import annotations

import json
import threading
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from avior_dedup.server import (
    addrating_routes, fs_browse, history, scraper_routes, selection_routes, selection_settings,
    subprocess_manager,
)

URL = '/api/selection/jobs'
CANDIDATES = '/api/selection/candidates'
AUTH = {'Authorization': 'Bearer selection-test'}


@pytest.fixture()
def jobs(tmp_path, monkeypatch):
    root = tmp_path / 'media'
    root.mkdir()
    video = root / 'Film 1.MKV'
    video.touch()
    monkeypatch.setattr(fs_browse, 'MEDIA_ROOT', root)
    monkeypatch.setenv('AVIOR_DEDUP_API_TOKEN', 'selection-test')
    monkeypatch.setattr(history, '_db_path', lambda: tmp_path / 'history.sqlite')
    monkeypatch.setattr(history, '_schema_initialized', False)
    monkeypatch.setattr(selection_routes, '_jobs', {})
    monkeypatch.setattr(selection_routes.config, 'module_dir', lambda name: tmp_path)
    monkeypatch.setattr(selection_settings, 'load_flags', lambda action: ['--' + action])
    managers = []
    for module in (scraper_routes, addrating_routes):
        manager = subprocess_manager.SubprocessRunManager(module._manager.module)
        monkeypatch.setattr(module, '_manager', manager)
        managers.append(manager)
    app = FastAPI()
    app.include_router(selection_routes.candidate_router)
    monkeypatch.setattr(selection_routes, '_sessions', {})
    monkeypatch.setenv('AVIOR_DEDUP_JOB_DIR', str(tmp_path / 'episode-jobs'))
    monkeypatch.setattr(selection_routes, '_episode_threads', {})
    monkeypatch.setattr(selection_routes, '_episode_cancel', {})
    monkeypatch.setattr(selection_routes, '_episode_active_id', None)
    monkeypatch.setattr(selection_routes, '_episode_sentinel', None)
    app.include_router(selection_routes.episode_router)
    for module in (selection_routes, scraper_routes, addrating_routes):
        app.include_router(module.router)
    with TestClient(app) as client:
        yield client, video
    for manager in managers:
        manager.executor.shutdown()


def _wait_episode_job(client, client_job_id):
    for _ in range(100):
        response = client.get(
            f'/api/selection/episode-prefill/jobs/{client_job_id}', headers=AUTH,
        )
        if response.status_code != 200 or not response.json()['running']:
            return response
        time.sleep(0.02)
    raise AssertionError('episode prefill job did not finish')


def test_episode_prefill_job_validation_idempotency_and_status(jobs, monkeypatch):
    import avior_dedup.episode_prefill as worker

    client, video = jobs
    identifier = 'client-job-123456'
    payload = {
        'client_job_id': identifier, 'series_name': 'Show', 'timeout_seconds': 60,
        'paths': [str(video)], 'hints': {str(video): {'season': 1, 'episode': 2}},
    }
    seen = []

    def fake(payload, *, progress=None, cancel_requested=None):
        seen.append(payload)
        result = {
            'path': payload['paths'][0], 'status': 'skipped', 'reason': 'no_title',
            'ok': False, 'afterworks': [],
        }
        progress({'current': payload['paths'][0]})
        progress({'result': result})
        return [result]

    monkeypatch.setattr(worker, 'run_episode_prefill_job', fake)
    response = client.post('/api/selection/episode-prefill/jobs', headers=AUTH, json=payload)
    assert response.status_code == 202
    final = _wait_episode_job(client, identifier)
    data = final.json()
    assert (data['done'], data['ok'], data['skipped'], data['failed']) == (1, 0, 1, 0)
    assert data['results'][0]['reason'] == 'no_title'
    assert client.post('/api/selection/episode-prefill/jobs', headers=AUTH, json=payload).status_code == 202
    changed = dict(payload, timeout_seconds=61)
    assert client.post('/api/selection/episode-prefill/jobs', headers=AUTH, json=changed).status_code == 409
    assert client.get('/api/selection/episode-prefill/jobs/missing-job-id', headers=AUTH).status_code == 404
    assert client.delete(f'/api/selection/episode-prefill/jobs/{identifier}', headers=AUTH).status_code == 202
    assert len(seen) == 1
    for bad in (
        dict(payload, timeout_seconds=14),
        dict(payload, hints={'/other/file.mkv': {'season': 1, 'episode': 1}}),
        dict(payload, paths=['/outside/Film.mkv']),
        dict(payload, client_job_id=''),
    ):
        assert client.post('/api/selection/episode-prefill/jobs', headers=AUTH, json=bad).status_code in (400, 422)


def test_episode_prefill_job_busy_and_cancel_semantics(jobs, monkeypatch):
    import avior_dedup.episode_prefill as worker

    client, video = jobs
    payload = {
        'client_job_id': 'busy-job-123456', 'series_name': 'Show', 'timeout_seconds': 60,
        'paths': [str(video)], 'hints': {},
    }
    seen = []

    def fake(payload, *, progress=None, cancel_requested=None):
        seen.append(payload)
        return []

    monkeypatch.setattr(worker, 'run_episode_prefill_job', fake)
    scraper_routes._manager.active_run_id = 99
    try:
        assert client.post('/api/selection/episode-prefill/jobs', headers=AUTH, json=payload).status_code == 409
    finally:
        scraper_routes._manager.active_run_id = None
    assert not seen


def test_preview_suggests_episode_and_falls_back_to_titles(preview, monkeypatch):
    client, video, manual_candidates = preview
    status = _step(client, video)
    token = status['session']
    assert status['suggested_id'] is None
    suggested = _step(client, video, 'suggest', session=token, series_id='series')
    assert suggested['view'] == 'episodes'
    assert suggested['suggested_id'] == 'ep'
    assert suggested['candidates'][0]['episode'] == 1
    monkeypatch.setattr(manual_candidates, 'suggest_episode', lambda ctx, series: None)
    fallback = _step(client, video, 'suggest', session=token, series_id='series')
    assert fallback['view'] == 'titles'
    assert fallback['suggested_id'] is None
    assert fallback['candidates'][0]['id'] == 'series'
    assert client.post(CANDIDATES, headers=AUTH, json=dict(
        path=str(video), op='suggest', session=token, series_id='unknown',
    )).status_code == 422


def test_configured_token_rejects_missing_or_wrong_credentials(jobs):
    client, video = jobs
    data = {'action': 'rescrape', 'paths': [str(video)]}
    for headers in ({}, {'Authorization': 'Bearer wrong'}, {'Authorization': 'Basic selection-test'}):
        assert client.post(URL, headers=headers, json=data).status_code == 401
        assert client.get(URL + '/1', headers=headers).status_code == 401
        assert client.post(CANDIDATES, headers=headers, json={'op': 'search', 'path': str(video)}).status_code == 401
        assert client.get(CANDIDATES + '/token', headers=headers).status_code == 401
        assert client.delete(CANDIDATES + '/token', headers=headers).status_code == 401
    assert client.delete(URL + '/1', headers=AUTH).status_code == 405
    assert history.list_runs() == []


@pytest.mark.parametrize('token', [None, '', '  '])
def test_unconfigured_token_allows_submission_and_polling(jobs, monkeypatch, token):
    client, video = jobs
    if token is None:
        monkeypatch.delenv('AVIOR_DEDUP_API_TOKEN')
    else:
        monkeypatch.setenv('AVIOR_DEDUP_API_TOKEN', token)
    manager = addrating_routes._manager
    monkeypatch.setattr(manager.executor, 'submit', lambda *args: None)
    response = client.post(URL, json={'action': 'add_rating', 'paths': [str(video)]})
    assert response.status_code == 201
    status = client.get(f"{URL}/{response.json()['job_id']}")
    assert status.status_code == 200
    assert status.json()['running'] and status.json()['total'] == 1


def test_rejects_entire_invalid_selection(jobs):
    client, video = jobs
    folder = video.parent / 'directory.mkv'
    folder.mkdir()
    sidecar = video.with_suffix('.nfo')
    sidecar.touch()
    outside = video.parent.parent / 'outside.mkv'
    outside.touch()
    data = {'action': 'add_rating', 'paths': [str(video)]}
    for bad in ('', video.name, outside, sidecar, folder, video.with_name('missing.mkv'),
                folder / '..' / video.name, str(video) + '\x00.mkv'):
        invalid = dict(data, paths=[str(video), str(bad)])
        assert client.post(URL, headers=AUTH, json=invalid).status_code == 400
    for extra in ({'flags': []}, {'paths': []}, {'action': 'other'}, {'paths': [1]}):
        assert client.post(URL, headers=AUTH, json={**data, **extra}).status_code == 422
    assert history.list_runs() == []


def test_rejects_symlink_escape(jobs):
    client, video = jobs
    outside = video.parent.parent / 'outside.mkv'
    outside.touch()
    link = video.with_name('link.mkv')
    try:
        link.symlink_to(outside)
    except OSError:
        pytest.skip('Creating symbolic links is not permitted')
    data = {'action': 'rescrape', 'paths': [str(link)]}
    assert client.post(URL, headers=AUTH, json=data).status_code == 400


@pytest.mark.parametrize('action', ['rescrape', 'add_rating'])
def test_selection_progress_history_and_exclusion(jobs, monkeypatch, action):
    client, video = jobs
    path = str(video)
    started = threading.Event()
    release = threading.Event()
    launched = []
    result = {'path': path, 'ok': True, 'changed': True}

    class Process:
        returncode = 0

        @property
        def stdout(self):
            yield '__STATUS__' + json.dumps({'current': path})
            started.set()
            assert release.wait(5)
            yield 'processed video'
            yield '__STATUS__' + json.dumps({'result': result})

        def wait(self):
            return self.returncode

    def spawn(argv, **kwargs):
        launched.append((argv, kwargs['env']))
        return Process()

    monkeypatch.setattr(subprocess_manager.subprocess, 'Popen', spawn)
    data = {'action': action, 'paths': [path]}
    response = client.post(URL, headers=AUTH, json=data)
    assert response.status_code == 201
    run_id = int(response.json()['job_id'])
    url = f'{URL}/{run_id}'
    manager = (scraper_routes if action == 'rescrape' else addrating_routes)._manager
    try:
        assert started.wait(2)
        argv, env = launched[0]
        flags = ['--rescrape', '--', '--add_rating'] if action == 'rescrape' else ['--add_rating']
        assert argv[1:] == ['-m', 'avior_dedup.selected_recordings', action, path, '--', *flags]
        assert 'AVIOR_DEDUP_API_TOKEN' not in env
        assert client.get(url, headers=AUTH).json()['current'] == path
        assert client.get(url).status_code == 401
        for other in ('rescrape', 'add_rating'):
            assert client.post(URL, headers=AUTH, json=dict(data, action=other)).status_code == 409
        assert client.delete(f'/api/{"scraper" if action == "rescrape" else "addrating"}/runs/{run_id}').status_code == 404
    finally:
        release.set()
    manager.executor.submit(lambda: None).result(timeout=2)
    assert client.get(url, headers=AUTH).json() == {
        'running': False, 'total': 1, 'done': 1, 'ok': 1, 'failed': 0,
        'current': None, 'error': None, 'results': [result],
    }
    assert history.list_run_log(run_id) == ['processed video']
    assert history.get_run(run_id)['status'] == 'completed'
    assert 'selection-test' not in str(history.get_run(run_id))
    assert scraper_routes._manager.active_run_id is addrating_routes._manager.active_run_id is None


@pytest.mark.parametrize('module', [scraper_routes, addrating_routes])
def test_existing_directory_job_blocks_selection(jobs, module, monkeypatch):
    client, video = jobs
    monkeypatch.setattr(module._manager, 'active_run_id', 42)
    for action in ('rescrape', 'add_rating'):
        data = {'action': action, 'paths': [str(video)]}
        assert client.post(URL, headers=AUTH, json=data).status_code == 409
    assert history.list_runs() == []


def test_partial_worker_failure_preserves_completed_results(jobs, monkeypatch):
    client, video = jobs
    second = video.with_name('second.mkv')
    second.touch()
    failed = {'path': str(video), 'ok': False, 'error': 'Missing metadata'}

    class Process:
        returncode = 1
        stdout = ['__STATUS__' + json.dumps({'result': failed})]

        def wait(self):
            return self.returncode

    monkeypatch.setattr(subprocess_manager.subprocess, 'Popen', lambda *args, **kwargs: Process())
    data = {'action': 'add_rating', 'paths': [str(video), str(second)]}
    run_id = client.post(URL, headers=AUTH, json=data).json()['job_id']
    addrating_routes._manager.executor.submit(lambda: None).result(timeout=2)
    assert client.get(f'{URL}/{run_id}', headers=AUTH).json() == {
        'running': False, 'total': 2, 'done': 1, 'ok': 0, 'failed': 1,
        'current': None, 'error': 'exit code 1', 'results': [failed],
    }
    assert scraper_routes._manager.active_run_id is addrating_routes._manager.active_run_id is None


def test_failed_selection_is_visible_in_history(jobs, monkeypatch):
    client, video = jobs
    failed = {'path': str(video), 'ok': False, 'error': 'LLM preflight failed'}

    class Process:
        returncode = 0
        stdout = ['__STATUS__' + json.dumps({'result': failed})]

        def wait(self):
            return self.returncode

    monkeypatch.setattr(subprocess_manager.subprocess, 'Popen', lambda *args, **kwargs: Process())
    data = {'action': 'add_rating', 'paths': [str(video)]}
    run_id = int(client.post(URL, headers=AUTH, json=data).json()['job_id'])
    addrating_routes._manager.executor.submit(lambda: None).result(timeout=2)
    run = history.get_run(run_id)
    assert run['status'] == 'failed'
    assert run['summary']['failed'] == 1
    assert run['summary']['error'] == failed['error']


@pytest.fixture()
def preview(jobs, monkeypatch):
    from avior_dedup import selected_recordings
    from avior_dedup.scraper import manual_candidates

    client, video = jobs
    video.with_suffix('.nfo').write_text('<movie/>')
    monkeypatch.setattr(selected_recordings, 'MEDIA_ROOT', video.parent)

    def search(ctx, page):
        ctx['has_more'] = page == 1
        rows = ctx.setdefault('rows', [])
        if page == 1:
            rows.append(dict(id='series', title='Serie', kind='series', seasons=[0, 1], tmdb_id=34))
        rows.append(dict(id=f'm{page}', title='Film', kind='movie', tmdb_id=page,
                         detail={'private': 'not public'}, score=0, assessed=False))
        return rows

    def episodes(ctx, series, season):
        return [dict(id='ep', title='Episode', kind='episode', tmdb_series_id=series['tmdb_id'],
                     season=season, episode=1, tmdb_id=56, assessed=True, score=12)]

    def suggest(ctx, series):
        return (0, 1)

    def assess(ctx, rows, *, more=False):
        for row in rows:
            if more or row['id'] != 'm1':
                row.update(assessed=True, fit=70, reason='Titel stimmt')

    monkeypatch.setattr(manual_candidates, 'search_candidates', search)
    monkeypatch.setattr(manual_candidates, 'episode_candidates', episodes)
    monkeypatch.setattr(manual_candidates, 'suggest_episode', suggest)
    monkeypatch.setattr(manual_candidates, 'rank_candidates', lambda ctx, rows: None)
    monkeypatch.setattr(manual_candidates, 'assess_candidates', assess)
    return client, video, manual_candidates


def _step(client, video, op='search', **fields):
    response = client.post(CANDIDATES, headers=AUTH, json=dict(path=str(video), op=op, **fields))
    assert response.status_code == 202, response.text
    token = response.json()['session']
    if 'session' in fields:
        assert token == fields['session']
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        status = client.get(f'{CANDIDATES}/{token}', headers=AUTH).json()
        if not status['running']:
            assert status['stage'] == 'done', status
            return status
    pytest.fail('Preview did not finish')


def test_preview_accepts_missing_nfo(jobs, monkeypatch):
    from avior_dedup import selected_recordings
    from avior_dedup.scraper import manual_candidates

    client, video = jobs
    monkeypatch.setattr(selected_recordings, 'MEDIA_ROOT', video.parent)
    monkeypatch.setattr(manual_candidates, 'search_candidates', lambda ctx, page: [])
    response = client.post(CANDIDATES, headers=AUTH, json={'op': 'search', 'path': str(video)})
    assert response.status_code == 202, response.text
    token = response.json()['session']
    for _ in range(100):
        status = client.get(f'{CANDIDATES}/{token}', headers=AUTH).json()
        if not status['running']:
            assert status['stage'] == 'done' and status['error'] is None
            return
        time.sleep(0.01)
    pytest.fail('missing-NFO preview did not finish')


def test_preview_validation_and_expiry(preview, monkeypatch):
    client, video, _ = preview
    path = str(video)
    for fields in (dict(op='search', session=None), dict(op='search', url='no'),
                   dict(op='more'), dict(op='titles', session='x', season=0),
                   dict(op='episodes', session='x', series_id='series', season=True)):
        assert client.post(CANDIDATES, headers=AUTH, json=dict(path=path, **fields)).status_code == 422
    for action in ('rescrape', 'add_rating', 'manual'):
        for fields in (dict(session='x'), dict(candidate_id=None)):
            data = dict(action=action, paths=[path], **fields)
            assert client.post(URL, headers=AUTH, json=data).status_code == 422
    now = 100
    monkeypatch.setattr(selection_routes, 'monotonic', lambda: now)
    token = _step(client, video)['session']
    other = video.with_name('other.mkv')
    other.touch()
    data = dict(action='manual', paths=[str(other)], session=token, candidate_id='m1')
    assert client.post(URL, headers=AUTH, json=data).status_code == 409
    assert client.post(URL, headers=AUTH, json=dict(data, paths=[path, str(other)])).status_code == 422
    now += 1801
    assert client.get(f'{CANDIDATES}/{token}', headers=AUTH).status_code == 410
    assert client.post(URL, headers=AUTH, json=dict(data, paths=[path])).status_code == 410
    assert history.list_runs() == []


def test_preview_navigation_and_stale_recording(preview):
    client, video, _ = preview
    status = _step(client, video)
    token = status['session']
    assert status['has_more'] and status['has_unassessed']
    assert 'private' not in str(status)
    query = dict(path=str(video), session=token, op='episodes', series_id='series', season=2)
    assert client.post(CANDIDATES, headers=AUTH, json=query).status_code == 422
    for bad in ('series', 'unknown', 'ep'):
        data = dict(action='manual', paths=[str(video)], session=token, candidate_id=bad)
        assert client.post(URL, headers=AUTH, json=data).status_code == 422
    status = _step(client, video, 'episodes', session=token, series_id='series', season=0)
    assert status['view'] == 'episodes' and not status['has_more']
    assert status['candidates'][0]['season'] == 0
    assert 'plot_sim_score' in status['candidates'][0]
    assert client.post(URL, headers=AUTH, json=dict(data, candidate_id='m1')).status_code == 422
    assert _step(client, video, 'titles', session=token)['has_more']
    status = _step(client, video, 'more', session=token)
    assert [row['id'] for row in status['candidates']] == ['series', 'm1', 'm2']
    assert not status['has_more']
    assert not _step(client, video, 'assess', session=token)['has_unassessed']
    video.with_suffix('.nfo').write_text('<movie><title>Changed</title></movie>')
    assert client.post(CANDIDATES, headers=AUTH, json=dict(query, season=0)).status_code == 409
    assert client.post(URL, headers=AUTH, json=dict(data, candidate_id='m1')).status_code == 409
    assert history.list_runs() == []


def test_preview_only_evicts_least_recently_used(preview, monkeypatch):
    client, video, _ = preview
    clock = iter(range(10000))
    monkeypatch.setattr(selection_routes, 'monotonic', lambda: next(clock))
    tokens = [_step(client, video)['session'] for _ in range(16)]
    assert client.get(f'{CANDIDATES}/{tokens[0]}', headers=AUTH).is_success
    _step(client, video)
    assert client.get(f'{CANDIDATES}/{tokens[1]}', headers=AUTH).status_code == 410
    assert client.get(f'{CANDIDATES}/{tokens[0]}', headers=AUTH).is_success


def test_rejects_malformed_provider_identity(preview, monkeypatch):
    client, video, api = preview
    rows = [
        dict(id='bad', kind='movie', title='Film', imdb_id='https://invalid/'),
        dict(id='empty', kind='movie', title='Film'),
        dict(id='incomplete', kind='episode', title='Episode', tmdb_id=1, season=0, episode=1),
    ]
    monkeypatch.setattr(api, 'search_candidates', lambda ctx, page: rows)
    session = _step(client, video)['session']
    for row in rows:
        job = dict(action='manual', paths=[str(video)], session=session, candidate_id=row['id'])
        assert client.post(URL, headers=AUTH, json=job).status_code == 422
    assert history.list_runs() == []


def test_more_keeps_previous_results_visible_until_complete(preview, monkeypatch):
    client, video, api = preview
    status = _step(client, video)
    token = status['session']
    started, release = threading.Event(), threading.Event()

    def more(ctx, page):
        ctx['rows'][0]['title'] = 'Unpublished'
        started.set()
        assert release.wait(3)
        raise ValueError('https://private?api_key=SECRET')

    monkeypatch.setattr(api, 'search_candidates', more)
    data = dict(path=str(video), session=token, op='more')
    assert client.post(CANDIDATES, headers=AUTH, json=data).status_code == 202
    try:
        assert started.wait(2)
        during = client.get(f'{CANDIDATES}/{token}', headers=AUTH).json()
        assert during['running'] and during['candidates'] == status['candidates']
    finally:
        release.set()
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        after = client.get(f'{CANDIDATES}/{token}', headers=AUTH).json()
        if not after['running']:
            break
    assert after['stage'] == 'error' and after['error']
    assert after['candidates'] == status['candidates'] and 'SECRET' not in str(after)
    assert client.post(CANDIDATES, headers=AUTH, json=data).status_code == 409


def test_busy_preview_and_cancellation(preview, monkeypatch):
    client, video, api = preview
    started, release, cancelled = threading.Event(), threading.Event(), threading.Event()

    def search(ctx, page):
        ctx['stage']('details')
        started.set()
        assert release.wait(3)
        if ctx['cancelled']():
            cancelled.set()
        return []

    monkeypatch.setattr(api, 'search_candidates', search)
    data = dict(path=str(video), op='search')
    token = client.post(CANDIDATES, headers=AUTH, json=data).json()['session']
    url = f'{CANDIDATES}/{token}'
    try:
        assert started.wait(2)
        assert client.get(url, headers=AUTH).json()['stage'] == 'details'
        more = dict(data, op='more', session=token)
        assert client.post(CANDIDATES, headers=AUTH, json=more).status_code == 409
        job = dict(action='manual', paths=[str(video)], session=token, candidate_id='m1')
        assert client.post(URL, headers=AUTH, json=job).status_code == 409
        assert client.delete(url, headers=AUTH).is_success
        assert client.get(url, headers=AUTH).status_code == 410
    finally:
        release.set()
    assert cancelled.wait(2)
    assert history.list_runs() == []


@pytest.mark.parametrize('candidate_id', ['m1', 'ep'])
def test_manual_consumes_only_on_successful_start(preview, monkeypatch, candidate_id):
    client, video, _ = preview
    token = _step(client, video)['session']
    if candidate_id == 'ep':
        _step(client, video, 'episodes', session=token, series_id='series', season=0)
    data = dict(action='manual', paths=[str(video)], session=token, candidate_id=candidate_id)
    scraper, rating = scraper_routes._manager, addrating_routes._manager
    rating.active_run_id = 42
    assert client.post(URL, headers=AUTH, json=data).status_code == 409
    rating.active_run_id = None
    calls = []
    monkeypatch.setattr(scraper.executor, 'submit', lambda fn, run_id, argv, *args: calls.append(argv))
    result = client.post(URL, headers=AUTH, json=data)
    assert result.status_code == 201
    run_id = int(result.json()['job_id'])
    assert rating.active_run_id == scraper.active_run_id == run_id
    assert token not in str(history.get_run(run_id)) + str(calls)
    argv, = calls
    assert argv[3] == 'manual'
    assert argv[5:] == [str(video), '--', '--rescrape', '--', '--add_rating']
    choice = json.loads(argv[4])
    assert set(choice) == {'kind', 'tmdb_id', 'imdb_id', 'tmdb_series_id', 'imdb_series_id',
                           'season', 'episode', 'score', 'fingerprint'}
    if candidate_id == 'ep':
        assert (choice['tmdb_id'], choice['tmdb_series_id'], choice['season'], choice['episode']) == (56, 34, 0, 1)
    else:
        assert choice['tmdb_id'] == 1 and choice['score'] == 0
    assert client.get(f'{CANDIDATES}/{token}', headers=AUTH).status_code == 410
    assert client.post(URL, headers=AUTH, json=data).status_code == 410
