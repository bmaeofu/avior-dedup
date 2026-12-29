"""Caller-owned genre classification via the shared transport."""

import json
import pytest

from movie_metadata import llm_client
from avior_dedup.move_transcoded import llm_genre as genre
from avior_dedup.move_transcoded.config import Config


def test_audit_and_transfer_keep_separate_local_caches(monkeypatch, tmp_path):
    monkeypatch.setattr(genre, 'module_data_dir', lambda: tmp_path)
    import os
    for name in list(os.environ):
        if name.startswith(('LLM_', 'OLLAMA_')):
            monkeypatch.delenv(name)
    monkeypatch.setenv('LLM_SERVICE_URL', 'http://service.invalid')
    routes = tuple(llm_client.RemoteRoute(name, api, name, typed=True)
                   for name, api in [('primary', 'decisions'), ('secondary', 'systemone')])
    monkeypatch.setattr(llm_client, 'discover', lambda: llm_client.Catalog(1, False, {'decision': routes}, None))
    requests = []
    calls = []
    reads = []

    def service(operation, payload=None, **kwargs):
        requests.append(operation)
        assert str(tmp_path) not in json.dumps(payload)
        assert set(payload) == {'id', 'input_text', 'questions'}
        calls.append(payload['id'])
        if payload['id'] == 'primary':
            answers = {'1_dok': {'type': 'noul', 'noul': 0.9}, '2_kri': {'type': 'noul', 'noul': 0.46}}
        else:
            assert 'Alpha' not in payload['input_text'] and 'Bravo' in payload['input_text']
            answers = {'kri': {'type': 'noul', 'noul': 0.7}}
        return {'answers': answers, 'model': payload['id'], 'usage': {'total_tokens': 10}}

    def context(path, stem, epg, plot):
        reads.append(stem)
        return f'Label: {stem}'

    monkeypatch.setattr(llm_client, 'request', service)
    monkeypatch.setattr(genre, 'build_genre_context', context)
    logs = []
    for cache in ['audit.json', 'audit.json', 'transfer.json']:
        verdicts = genre.suggest_genres([('Alpha', ''), ('Bravo', '')], Config(), {'dok', 'krimi'},
                                        logs.append, cache_name=cache,
                                        video_paths={s: str(tmp_path / s) for s in ('alpha', 'bravo')})
        assert {k: v.genre for k, v in verdicts.items()} == {'alpha': 'dok', 'bravo': 'krimi'}
    assert calls == ['primary', 'secondary'] * 2
    assert requests == ['decisions'] * 4
    assert reads == ['Alpha', 'Bravo'] * 2
    assert 'private-secret' not in str(logs)
    assert any('Alpha -> dok' in line for line in logs)


def test_service_failure_never_uses_local_providers(monkeypatch):
    monkeypatch.setenv('LLM_SERVICE_URL', 'http://service.invalid')
    monkeypatch.setattr(llm_client, 'request', lambda *args: (_ for _ in ()).throw(RuntimeError('down')))
    stats = {}
    result = genre.suggest_genres([('A', '')], Config(), {'dok'}, lambda _: None, stats=stats)
    assert result == {} and stats['aborted'] == 1


@pytest.mark.parametrize('status', [404, 422, 429, 503, 200])
def test_chat_escalates_only_on_quota_and_refreshes_stale_route(monkeypatch, tmp_path, status):
    monkeypatch.setenv('LLM_SERVICE_URL', 'http://service.invalid')
    monkeypatch.setattr(genre, 'module_data_dir', lambda: tmp_path)
    calls = []
    first, replacement, paid = [llm_client.RemoteRoute(name, 'openai', name)
                                for name in ('free', 'new', 'paid')]
    catalogs = iter(llm_client.Catalog(i, False, {'chat': (route,)}, paid)
                    for i, route in enumerate((first, replacement)))
    monkeypatch.setattr(llm_client, 'discover', lambda: next(catalogs))

    def complete(route, messages, **kwargs):
        calls.append(route.model)
        if route == first and status != 200:
            raise llm_client.ServiceError(status, 'failed')
        content = 'invalid' if route == first else '{"1":"dok"}'
        return {'choices': [{'message': {'content': content}}]}

    monkeypatch.setattr(llm_client.RemoteRoute, 'complete', complete)
    result = genre.suggest_genres([('Alpha', '')], Config(), {'dok'}, print)
    assert calls == ['free'] + {404: ['new'], 429: ['paid']}.get(status, [])
    assert bool(result) == (status in (404, 429))


def test_stale_paid_route_refresh_does_not_repeat_free_request(monkeypatch, tmp_path):
    monkeypatch.setenv('LLM_SERVICE_URL', 'http://service.invalid')
    monkeypatch.setattr(genre, 'module_data_dir', lambda: tmp_path)
    free, paid, replacement = [llm_client.RemoteRoute(name, 'openai', name)
                               for name in ('free', 'old-paid', 'new-paid')]
    catalogs = iter(llm_client.Catalog(i, False, {'chat': (free,)}, route)
                    for i, route in enumerate((paid, replacement)))
    monkeypatch.setattr(llm_client, 'discover', lambda: next(catalogs))
    calls = []

    def complete(route, messages):
        calls.append(route.model)
        if route != replacement:
            raise llm_client.ServiceError(429 if route == free else 404, 'failed')
        return {'choices': [{'message': {'content': '{"1":"dok"}'}}]}

    monkeypatch.setattr(llm_client.RemoteRoute, 'complete', complete)
    stats = {}
    result = genre.suggest_genres([('Alpha', '')], Config(), {'dok'}, print, stats=stats)
    assert calls == ['free', 'old-paid', 'new-paid']
    assert result['alpha'].genre == 'dok'
    assert not stats['aborted']
