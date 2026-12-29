"""Genre classification via the data-only LLM service protocol."""

import json
from types import SimpleNamespace

from movie_metadata import llm_client, llm_service
from movie_metadata.llm_budget import budget_database
from avior_dedup.move_transcoded import llm_genre as genre
from avior_dedup.move_transcoded.config import Config


def test_audit_and_transfer_keep_separate_local_caches(monkeypatch, tmp_path):
    monkeypatch.setattr(genre, 'module_data_dir', lambda: tmp_path)
    import os
    for name in list(os.environ):
        if name.startswith(('LLM_', 'OLLAMA_')):
            monkeypatch.delenv(name)
    monkeypatch.setenv('LLM_SERVICE_URL', 'http://service.invalid')
    # Deliberately separate service configuration from the consumer payload.
    for prefix, api, model in [('LLM_DECISION_', 'decisions', 'primary'),
                               ('LLM_DECISION_FALLBACK_', 'systemone', 'secondary')]:
        for field, value in {'API': api, 'BASE_URL': 'https://provider.invalid/v1',
                             'MODEL': model, 'API_KEY': 'private-secret'}.items():
            monkeypatch.setenv(prefix + field, value)
    requests = []
    calls = []
    reads = []

    def service(operation, payload=None):
        requests.append(operation)
        assert 'private-secret' not in json.dumps(payload)
        assert str(tmp_path) not in json.dumps(payload)
        return llm_service.handle(operation, payload or {})

    def provider(url, json, headers, **options):
        calls.append(json['model'])
        if json['model'] == 'primary':
            answers = {'1_dok': {'type': 'noul', 'noul': 0.9}, '2_kri': {'type': 'noul', 'noul': 0.1}}
        else:
            assert 'Alpha' not in json['state'] and 'Bravo' in json['state']
            answers = {'kri': {'type': 'noul', 'noul': 0.7}}
        return SimpleNamespace(status_code=200, json=lambda: {'answers': answers}, headers={})

    def context(path, stem, epg, plot):
        reads.append(stem)
        return f'Label: {stem}'

    monkeypatch.setattr(llm_client, 'request', service)
    monkeypatch.setattr('requests.post', provider)
    monkeypatch.setattr(genre, 'build_genre_context', context)
    logs = []
    with budget_database(tmp_path / 'ledger.sqlite'):
        for cache in ['audit.json', 'audit.json', 'transfer.json']:
            verdicts = genre.suggest_genres([('Alpha', ''), ('Bravo', '')], Config(), {'dok', 'krimi'},
                                            logs.append, cache_name=cache,
                                            video_paths={s: str(tmp_path / s) for s in ('alpha', 'bravo')})
            assert {k: v.genre for k, v in verdicts.items()} == {'alpha': 'dok', 'bravo': 'krimi'}
    assert calls == ['primary', 'secondary'] * 2
    assert requests.count('classify') == 2
    assert reads == ['Alpha', 'Bravo'] * 2
    assert 'private-secret' not in str(logs)
    assert any('Alpha -> dok' in line for line in logs)


def test_service_failure_never_uses_local_providers(monkeypatch):
    monkeypatch.setenv('LLM_SERVICE_URL', 'http://service.invalid')
    monkeypatch.setattr(llm_client, 'request', lambda *args: (_ for _ in ()).throw(RuntimeError('down')))
    stats = {}
    result = genre.suggest_genres([('A', '')], Config(), {'dok'}, lambda _: None, stats=stats)
    assert result == {} and stats['aborted'] == 1
