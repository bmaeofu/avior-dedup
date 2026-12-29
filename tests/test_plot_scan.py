"""Offline integration of the scan scheduler with the Decisions transport."""

from io import StringIO
from threading import Event
from types import SimpleNamespace

import pytest
from movie_metadata import llm
from movie_metadata.config import RunConfig
from movie_metadata.llm_provider import ConfiguredEndpoint

from avior_dedup.plot_scan import OrderedPlotScan


@pytest.fixture
def endpoints(monkeypatch):
    monkeypatch.setenv('LLM_DECISION_INDEPENDENT_QUOTAS', '1')
    clients = {}
    for key, model in ((llm.PREFERRED, 'first'), (llm.FALLBACK, 'second')):
        endpoint = ConfiguredEndpoint('decisions', 'https://example.test', model, 'offline')
        clients[key] = dict(endpoint=endpoint, client=endpoint, model=model, base_url=endpoint.base_url)
    monkeypatch.setattr(llm, 'CLIENTS', clients)
    monkeypatch.setattr(llm, 'active_client_key', llm.PREFERRED)
    monkeypatch.setattr(llm, '_active_client_model', 'first')
    return clients


def response(status, score=0.1):
    return SimpleNamespace(status_code=status, headers={}, json=lambda: {
        'answers': {'same_movie': {'type': 'noul', 'noul': score}},
    })


def test_fallback_is_the_only_opportunity_for_overlap(endpoints, monkeypatch):
    first_fallback = Event()
    second_primary = Event()
    calls, written, completed = [], [], []
    output, log = StringIO(), StringIO()

    def post(url, json, **kwargs):
        model, path = json['model'], json['input']
        if path == 'b.nfo':
            assert first_fallback.wait(3)
        calls.append((model, path))
        if path == 'a.nfo':
            if model == 'first':
                return response(503)
            first_fallback.set()
            assert second_primary.wait(3)
        elif path == 'b.nfo':
            second_primary.set()
        return response(200)

    def process(path, out, logfile, cfg):
        _, finish, _, _, model = llm.run_llm('first', '', path)
        out.write(path)
        logfile.write(model)
        llm.before_plot_write()
        written.append(path)
        return finish, model

    monkeypatch.setattr(llm.requests, 'post', post)
    with OrderedPlotScan(RunConfig(use_plot_similarity=True), output, log) as jobs:
        for path in ('a.nfo', 'b.nfo', 'c.nfo'):
            jobs.submit(path, process, lambda p, result, error: completed.append((p, result, error)))
    assert calls == [('first', 'a.nfo'), ('second', 'a.nfo'), ('first', 'b.nfo'), ('first', 'c.nfo')]
    assert written == ['a.nfo', 'b.nfo', 'c.nfo']
    assert output.getvalue() == 'a.nfob.nfoc.nfo'
    assert log.getvalue() == 'secondfirstfirst'
    assert completed == [(p, ('stop', m), None) for p, m in zip(written, ['second', 'first', 'first'])]


def test_fatal_previous_result_blocks_next_writes(endpoints, monkeypatch):
    prepared = Event()
    written = []

    def post(url, json, **kwargs):
        if json['model'] == 'first':
            return response(503)
        assert prepared.wait(3)
        return response(200)

    def process(path, out, logfile, cfg):
        if path == 'a.nfo':
            llm.run_llm('first', '', path)
            raise RuntimeError('stop')
        prepared.set()
        llm.before_plot_write()
        written.append(path)

    def complete(path, result, error):
        if error:
            raise SystemExit(1)

    monkeypatch.setattr(llm.requests, 'post', post)
    with pytest.raises(SystemExit):
        with OrderedPlotScan(RunConfig(use_plot_similarity=True), None, None) as jobs:
            jobs.submit('a.nfo', process, complete)
            jobs.submit('b.nfo', process, complete)
    assert prepared.is_set()
    assert written == []


@pytest.mark.parametrize('enabled', [False, True])
def test_same_stem_observes_previous_output(endpoints, monkeypatch, tmp_path, enabled):
    monkeypatch.setenv('LLM_DECISION_INDEPENDENT_QUOTAS', '1' if enabled else '0')
    monkeypatch.setattr(llm.requests, 'post', lambda url, json, **kw: response(503 if json['model'] == 'first' else 200))
    target = tmp_path / 'Film.nfo'
    results = []

    def process(path, out, logfile, cfg):
        if target.exists():
            return 'exists'
        llm.run_llm('first', '', path)
        llm.before_plot_write()
        target.write_text(path)
        return 'created'

    with OrderedPlotScan(RunConfig(use_plot_similarity=True), None, None) as jobs:
        for path in ('Film.mkv', 'Film.mp4'):
            jobs.submit(path, process, lambda p, result, error: results.append(result))
    assert results == ['created', 'exists']
    assert target.read_text() == 'Film.mkv'
