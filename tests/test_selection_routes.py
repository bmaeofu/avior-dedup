"""Selected recordings: validate the whole selection before dispatching either writer."""

from __future__ import annotations

import json
import threading

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from avior_dedup.server import (
    addrating_routes, fs_browse, history, scraper_routes, selection_routes, selection_settings,
    subprocess_manager,
)

URL = '/api/selection/jobs'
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
    for module in (selection_routes, scraper_routes, addrating_routes):
        app.include_router(module.router)
    with TestClient(app) as client:
        yield client, video
    for manager in managers:
        manager.executor.shutdown()


def test_configured_token_rejects_missing_or_wrong_credentials(jobs):
    client, video = jobs
    data = {'action': 'rescrape', 'paths': [str(video)]}
    for headers in ({}, {'Authorization': 'Bearer wrong'}, {'Authorization': 'Basic selection-test'}):
        assert client.post(URL, headers=headers, json=data).status_code == 401
        assert client.get(URL + '/1', headers=headers).status_code == 401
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
