from pathlib import Path
from types import SimpleNamespace

import pytest
import requests
from movie_metadata import config

from avior_dedup.selected_recordings import SelectionError
from avior_dedup.scraper import manual_providers as providers


@pytest.fixture
def api(monkeypatch):
    monkeypatch.setattr(config, 'TMDB_API_KEY', 'private-tmdb')
    monkeypatch.setattr(config, 'OMDB_API_KEY', 'private-omdb')
    calls = []
    responses = {}

    def get(url, *, params, timeout, allow_redirects):
        assert timeout == 10 and not allow_redirects
        assert not {'year', 'y', 'first_air_date_year'} & params.keys()
        if url == 'https://www.omdbapi.com/':
            if 's' in params:
                key = ('omdb', params['type'], params['s'], params['page'])
                default = {'Response': 'False', 'Error': 'Movie not found!'}
            else:
                key = (params['i'], params['Season']) if 'Season' in params else params['i']
                assert 'Season' in params or params['plot'] == 'full'
                default = None
        else:
            assert url.startswith('https://api.themoviedb.org/3/')
            assert params['language'] == 'de-DE'
            path = url.split('/3/', 1)[1]
            if path.startswith('search/'):
                key = ('tmdb', path.split('/')[1], params['query'], params['page'])
                default = {'results': [], 'total_pages': 0}
            else:
                key = path
                default = None
        calls.append(key)
        data = responses.get(key, default)
        assert data is not None, key
        if isinstance(data, Exception):
            raise data
        return SimpleNamespace(status_code=data if isinstance(data, int) else 200, json=lambda: data)

    monkeypatch.setattr(requests, 'get', get)
    monkeypatch.setattr(providers.time, 'sleep', lambda seconds: None)
    ctx = dict(video=Path('Echo.mkv'), meta={'title': 'Echo'}, source_year=2020,
               warnings=[], stage=lambda _: None, cancelled=lambda: False)
    return ctx, responses, calls


def omdb(number, kind='movie', **kwargs):
    return dict(Response='True', Title='Echo', imdbID=f'tt{number}', Type=kind, **kwargs)


def test_year_filter_before_and_after_details_paging_and_merging(api):
    ctx, data, calls = api
    data['tmdb', 'movie', 'Echo', 1] = {'results': [
        {'id': i, 'release_date': f'{year}-01-01'}
        for i, year in enumerate((2015, 2016, 2024, 2025, 2020), 1)], 'total_pages': 2}
    data['tmdb', 'movie', 'Echo', 2] = {'results': [{'id': 2}, {'id': 6}], 'total_pages': 2}
    data['omdb', 'movie', 'Echo', 1] = {'Search': [omdb(2), omdb(7), omdb(8, Year='2015')], 'totalResults': '3'}
    data['movie/2'] = dict(id=2, title='Echo', release_date='2016-01-01', external_ids={'imdb_id': 'tt2'})
    data['movie/3'] = dict(id=3, title='Echo', release_date='2024-01-01')
    data['movie/5'] = dict(id=5, title='Echo', release_date='2025-01-01')
    data['movie/6'] = dict(id=6, title='Echo', imdb_id='tt7')
    data['tt2'] = omdb(2, Plot='Story', imdbVotes='1,002', imdbRating='7.1', Runtime='90 min', Actors='A, B')
    data['tt7'] = omdb(7, Year='N/A', Plot='N/A')
    rows = providers.search_candidates(ctx, 1)
    assert ctx['has_more'] and not ctx['warnings']
    assert {r['year'] for r in rows} == {2016, 2024, None}
    merged = next(r for r in rows if r['tmdb_id'] == 2)
    assert (merged['plot'], merged['cast'], merged['runtime']) == ('Story', ['A', 'B'], 90)
    assert merged['detail']['imdb_votes'] == 1002
    single = next(r for r in rows if r['imdb_id'] == 'tt7')
    assert single['tmdb_id'] is None and single['plot'] is None
    merged.update(score=80, fit=20, assessed=True)
    more = providers.search_candidates(ctx, 2)
    assert not ctx['has_more']
    assert sorted(r['tmdb_id'] for r in more) == [2, 3, 6]
    assert next(r for r in more if r['tmdb_id'] == 2)['fit'] == 20
    assert calls.count('movie/2') == calls.count('tt2') == calls.count('tt7') == 1
    assert len([c for c in calls if isinstance(c, tuple)]) == 5


def test_filtered_page_can_advance_and_no_reference_year_keeps_old_films(api):
    ctx, data, _ = api
    for page in [1, 2]:
        data['omdb', 'movie', 'Echo', page] = {'Search': [omdb(page, Year='1990')], 'totalResults': '11'}
    assert not providers.search_candidates(ctx, 1) and ctx['has_more']
    ctx['source_year'] = None
    data['tt2'] = omdb(2, Year='1990')
    assert providers.search_candidates(ctx, 2)[0]['year'] == 1990
    assert not ctx['has_more']


def test_suggest_episode_from_title_across_seasons_and_caches(api):
    ctx, data, calls = api
    ctx['video'] = Path('The Killer Inside - Rache.mkv')
    ctx['recording_title'] = 'The Killer Inside'
    ctx['recording_info'] = 'Rache'
    ctx['source_year'] = 2015
    series = dict(id='series:12', kind='series', title='The Killer Inside',
                  original_title='Mensonges', seasons=[1, 2], tmdb_id=12, imdb_id=None)
    data['tv/12/season/1'] = {'season_number': 1, 'episodes': [
        {'episode_number': 1, 'name': 'Andere', 'air_date': '2014-01-01'}]}
    data['tv/12/season/2'] = {'season_number': 2, 'episodes': [
        {'id': 33, 'episode_number': 3, 'name': 'Rache', 'air_date': '2015-02-01'}]}
    data['tv/12/season/2/episode/3'] = dict(
        id=33, name='Rache', air_date='2015-02-01', season_number=2, episode_number=3,
    )
    assert providers.suggest_episode(ctx, series) == (2, 3)
    assert providers.suggest_episode(ctx, series) == (2, 3)
    assert calls.count('tv/12/season/1') == calls.count('tv/12/season/2') == 1
    episodes = providers.episode_candidates(ctx, series, 2)
    assert [episode['episode'] for episode in episodes] == [3]
    assert calls.count('tv/12/season/2') == 1


def test_suggest_episode_uses_omdb_when_tmdb_is_absent(api):
    ctx, data, _ = api
    ctx['video'] = Path('Show - Echo.mkv')
    ctx['recording_title'] = 'Show'
    ctx['recording_info'] = 'Echo'
    ctx['source_year'] = 2020
    series = dict(id='series:1', kind='series', title='Show', original_title=None,
                  seasons=[1], tmdb_id=None, imdb_id='tt1')
    data[('tt1', 1)] = {'Season': '1', 'Episodes': [
        {'Episode': '4', 'Title': 'Echo', 'Released': '5 Jun 2020'}]}
    assert providers.suggest_episode(ctx, series) == (1, 4)


def test_suggest_episode_returns_none_without_title_match(api):
    ctx, data, _ = api
    ctx['video'] = Path('Show - Unknown.mkv')
    ctx['recording_title'] = 'Show'
    ctx['recording_info'] = 'Unknown'
    series = dict(id='series:1', kind='series', title='Show', original_title=None,
                  seasons=[1], tmdb_id=12, imdb_id=None)
    data['tv/12/season/1'] = {'season_number': 1, 'episodes': [
        {'episode_number': 1, 'name': 'Echo', 'air_date': '2020-01-01'}]}
    assert providers.suggest_episode(ctx, series) is None


def test_old_series_specials_exact_episode_details_and_season_cache(api):
    ctx, data, calls = api
    ctx['meta']['series'] = 'Show'
    data['tmdb', 'tv', 'Show', 1] = {'results': [{'id': 12, 'first_air_date': '1990-01-01'}]}
    data['tv/12'] = dict(id=12, name='Show', first_air_date='1990-01-01', seasons=[{'season_number': 0}])
    data['tv/12/season/0'] = {'season_number': 0, 'episodes': [
        dict(id=31, episode_number=1, air_date='1990-01-01'),
        dict(id=32, episode_number=2, air_date='2020-01-01')]}
    data['tv/12/season/0/episode/2'] = dict(id=32, name='Special', air_date='2020-01-01',
                                            season_number=0, episode_number=2, vote_count=0, vote_average=0)
    series, = providers.search_candidates(ctx, 1)
    assert series['year'] == 1990 and series['seasons'] == [0]
    assert not any(isinstance(c, str) and '/season/' in c for c in calls)
    for _ in range(2):
        episode, = providers.episode_candidates(ctx, series, 0)
        assert (episode['title'], episode['year'], episode['episode']) == ('Special', 2020, 2)
        assert episode['tmdb_series_id'] == 12 and episode['tmdb_id'] == 32
    assert calls.count('tv/12/season/0/episode/2') == 1
    assert providers.fetch_choice(episode)['vote_count'] == 0


def test_omdb_only_episode_resolves_parent_and_rejects_reassigned_episode(api):
    ctx, data, calls = api
    data['omdb', 'series', 'Echo', 1] = {'Search': [omdb(1, 'series', Year='1990–')]}
    data['tt1'] = omdb(1, 'series', totalSeasons='2', Year='1990–')
    data['tt1', 2] = dict(Season='2', Episodes=[dict(imdbID='tt9', Episode='3', Released='5 Jun 2020')])
    data['tt9'] = omdb(9, 'episode', SeriesID='tt1', Season='2', Episode='3', Released='5 Jun 2020')
    series, = providers.search_candidates(ctx, 1)
    assert series['seasons'] == [1, 2]
    ep, = providers.episode_candidates(ctx, series, 2)
    assert ep['imdb_series_id'] == 'tt1' and ep['detail']['release_date'] == '2020-06-05'
    detail = providers.fetch_choice(ep)
    assert detail['series_title'] == 'Echo' and detail['year'] == 2020
    assert providers.in_range(ctx, 'episode', detail['year'])
    data['tt9']['SeriesID'] = 'tt4'
    with pytest.raises(SelectionError):
        providers.fetch_choice(ep)
    assert calls.count('tt9') == 3


@pytest.mark.parametrize('bad', [dict(id=13), dict(imdb_id='tt5'), dict(title='N/A'), dict(media_type='tv')])
def test_no_replacement_on_wrong_identity_or_missing_primary_title(api, bad):
    _, data, _ = api
    data['movie/12'] = dict(id=12, title='Echo', imdb_id='tt3') | bad
    with pytest.raises(SelectionError):
        providers.fetch_choice(dict(kind='movie', tmdb_id=12, imdb_id='tt3'))


def test_exact_secondary_is_optional_but_cannot_supply_a_different_identity(api):
    _, data, _ = api
    data['movie/12'] = dict(id=12, title='Echo', imdb_id='tt3')
    data['tt3'] = requests.Timeout('private-omdb')
    choice = dict(kind='movie', tmdb_id=12, imdb_id='tt3')
    assert providers.fetch_choice(choice)['imdb_votes'] is None
    data['tt3'] = omdb(3, 'series')
    with pytest.raises(SelectionError):
        providers.fetch_choice(choice)


@pytest.mark.parametrize('error', [429, {'Response': 'False', 'Error': 'Request limit reached!'}])
def test_provider_quota_does_not_stop_other_source_or_leak_details(api, error):
    ctx, data, calls = api
    data['omdb', 'movie', 'Echo', 1] = error
    data['tmdb', 'movie', 'Echo', 1] = {'results': [{'id': 12}]}
    data['movie/12'] = dict(id=12, title='Echo', imdb_id='tt3')
    assert providers.search_candidates(ctx, 1)[0]['title'] == 'Echo'
    assert ctx['warnings'] and 'private-' not in str(ctx['warnings'])
    assert len([c for c in calls if c[0] == 'omdb']) == (3 if error == 429 else 1)


def test_variants_only_if_no_base_hit_and_case_insensitive_dedup(api, monkeypatch):
    ctx, data, calls = api
    monkeypatch.setattr(providers, 'build_title_candidates', lambda *_: (['Echo', 'echo'], ['ECHO', 'Alias']))
    data['tmdb', 'movie', 'Alias', 1] = {'results': [{'id': 42}]}
    data['movie/42'] = dict(id=42, title='Alias')
    assert providers.search_candidates(ctx, 1)[0]['title'] == 'Alias'
    assert [c[2] for c in calls if isinstance(c, tuple)] == ['Echo'] * 4 + ['Alias'] * 4


def test_manual_search_without_sidecar_falls_back_to_series_folder(api):
    ctx, data, calls = api
    ctx['video'] = Path('/media/tv/KrimiHD/Schimanski/Schimanski Schuld und Sühne.mkv')
    ctx['meta'] = {}
    data['tmdb', 'tv', 'Schimanski', 1] = {
        'results': [{'id': 12, 'first_air_date': '1981-01-01'}],
    }
    data['tv/12'] = dict(id=12, name='Schimanski', first_air_date='1981-01-01')
    rows = providers.search_candidates(ctx, 1)
    assert [(row['kind'], row['title']) for row in rows] == [('series', 'Schimanski')]
    assert ('tmdb', 'tv', 'Schimanski', 1) in calls


def test_manual_search_without_sidecar_falls_back_to_broad_title(api):
    ctx, data, _ = api
    ctx['video'] = Path('/media/tv/KrimiHD/Schimanski Schuld und Sühne.mkv')
    ctx['meta'] = {}
    data['tmdb', 'tv', 'Schimanski', 1] = {
        'results': [{'id': 12, 'first_air_date': '1981-01-01'}],
    }
    data['tv/12'] = dict(id=12, name='Schimanski', first_air_date='1981-01-01')
    rows = providers.search_candidates(ctx, 1)
    assert [(row['kind'], row['title']) for row in rows] == [('series', 'Schimanski')]


def test_tmdb_detail_with_bad_response_isolated_from_omdb(api):
    ctx, data, _ = api
    data['tmdb', 'movie', 'Echo', 1] = {'results': [{'id': 1}]}
    data['movie/1'] = dict(id=1, title='Broken', external_ids='invalid')
    data['omdb', 'movie', 'Echo', 1] = {'Search': [omdb(2)]}
    data['tt2'] = omdb(2, Year='2020')
    row, = providers.search_candidates(ctx, 1)
    assert row['imdb_id'] == 'tt2' and ctx['warnings']


def test_episode_must_match_parent_and_coordinates(api):
    _, data, _ = api
    choice = dict(kind='episode', tmdb_id=8, tmdb_series_id=3, season=0, episode=1)
    data['tv/3'] = dict(id=3, name='Show')
    data['tv/3/season/0/episode/1'] = dict(id=8, name='Wrong', season_number=0, episode_number=2)
    with pytest.raises(SelectionError):
        providers.fetch_choice(choice)
    data['tv/3/season/0/episode/1'].update(episode_number=1, show_id=99)
    with pytest.raises(SelectionError):
        providers.fetch_choice(choice)


def test_wrong_optional_provider_identity_does_not_hide_primary_preview(api):
    ctx, data, _ = api
    data['tmdb', 'movie', 'Echo', 1] = {'results': [{'id': 42}]}
    data['movie/42'] = dict(id=42, title='Echo', imdb_id='tt2')
    data['tt2'] = omdb(2, 'series', Plot='Wrong')
    row, = providers.search_candidates(ctx, 1)
    assert row['tmdb_id'] == 42 and not row['plot'] and not row['imdb_id']
    assert ctx['warnings']


def test_invalid_choice_rejected_before_provider_calls(api):
    _, _, calls = api
    for choice in [dict(kind='movie', tmdb_id=True), dict(kind='series', tmdb_id=1),
                   dict(kind='episode', tmdb_id=1, season=0, episode=1),
                   dict(kind='movie', imdb_id='tt1/invalid')]:
        with pytest.raises(SelectionError):
            providers.fetch_choice(choice)
    assert not calls


def test_repeated_unavailable_detail_is_requested_only_once_and_failure_is_sanitized(api):
    ctx, data, calls = api
    data['tmdb', 'movie', 'Echo', 1] = {'results': [{'id': 42}, {'id': 42}]}
    data['movie/42'] = requests.Timeout('https://api.themoviedb.org/?api_key=private-tmdb')
    assert providers.search_candidates(ctx, 1) == []
    assert calls.count('movie/42') == 3
    assert ctx['warnings'] and 'private-' not in str(ctx['warnings']) and 'https:' not in str(ctx['warnings'])


def test_empty_json_response_is_not_a_valid_no_results_page(api):
    ctx, data, _ = api
    data['tmdb', 'movie', 'Echo', 1] = {}
    assert providers.search_candidates(ctx, 1) == []
    assert any('TMDb' in warning for warning in ctx['warnings'])


def test_cancel_stops_requests_between_providers(api):
    ctx, _, calls = api
    ctx['cancelled'] = lambda: bool(calls)
    providers.search_candidates(ctx, 1)
    assert len(calls) == 1


def test_runtime_retry_backoff_retry_after_and_error_cache(monkeypatch):
    monkeypatch.setattr(config, 'TMDB_API_KEY', 'secret-tmdb')
    monkeypatch.setattr(config, 'OMDB_API_KEY', 'secret-omdb')
    runtime = providers.new_provider_runtime()
    assert isinstance(runtime, dict) and runtime['deadline'] is None
    assert runtime['configured'] == {'TMDb', 'OMDb'} and runtime['blocked'] == set()
    sleeps, calls = [], []
    responses = [
        SimpleNamespace(status_code=500, headers={'Retry-After': '20'}),
        SimpleNamespace(status_code=503, headers={}),
        SimpleNamespace(status_code=200, headers={},
                        json=lambda: {'results': [], 'total_pages': 0, 'total_results': 0, 'page': 1}),
    ]

    def get(url, *, params, timeout, allow_redirects):
        calls.append((params.get('api_key') or params.get('apikey'), timeout))
        item = responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    monkeypatch.setattr(requests, 'get', get)
    monkeypatch.setattr(providers.time, 'sleep', lambda seconds: sleeps.append(seconds))
    ctx = {'warnings': [], 'provider_runtime': runtime}
    assert providers._Step(ctx).get('TMDb', 'search/tv', query='Show', page=1)['results'] == []
    assert len(calls) == 3 and sleeps == [10, 2]
    assert len(runtime['cache']) == 1
    assert 'secret-' not in str(runtime['cache'])
    assert providers._Step(ctx).get('TMDb', 'search/tv', query='Show', page=1)['results'] == []
    assert len(calls) == 3

    # Timeouts are retried, then the provider is blocked for the job; nothing failed is cached.
    responses[:] = [requests.Timeout('https://private') for _ in range(3)]
    sleeps.clear()
    assert providers._Step(ctx).get('OMDb', i='tt1', plot='full') is None
    assert len(calls) == 6 and sleeps == [1, 2]
    assert 'OMDb' in runtime['blocked'] and len(runtime['cache']) == 1
    assert providers._Step(ctx).get('OMDb', i='tt2', plot='full') is None
    assert len(calls) == 6
    assert 'private' not in str(ctx['warnings']) and 'https:' not in str(ctx['warnings'])


def test_deadline_limits_waits_and_skips_expired_access(monkeypatch):
    monkeypatch.setattr(config, 'TMDB_API_KEY', 'secret-tmdb')
    monkeypatch.setattr(config, 'OMDB_API_KEY', '')
    runtime = providers.new_provider_runtime()
    runtime['deadline'] = 1.5
    clock, sleeps, calls = [0.0], [], []

    def get(url, *, params, timeout, allow_redirects):
        calls.append(timeout)
        return SimpleNamespace(status_code=500, headers={})

    def sleep(seconds):
        sleeps.append(seconds)
        clock[0] += seconds

    monkeypatch.setattr(requests, 'get', get)
    monkeypatch.setattr(providers.time, 'monotonic', lambda: clock[0])
    monkeypatch.setattr(providers.time, 'sleep', sleep)
    ctx = {'warnings': [], 'provider_runtime': runtime}
    assert providers._Step(ctx).get('TMDb', 'search/tv', query='Show', page=1) is None
    assert len(calls) == 2 and sleeps == [1.0] and calls[0] == 1.5
    assert any('Zeitlimit' in warning for warning in ctx['warnings'])
    runtime['deadline'] = clock[0]
    assert providers._Step(ctx).get('TMDb', 'search/tv', query='Other', page=1) is None
    assert len(calls) == 2


def test_response_cache_is_lru_and_key_excludes_secrets(monkeypatch):
    monkeypatch.setattr(config, 'TMDB_API_KEY', 'secret-tmdb')
    monkeypatch.setattr(config, 'OMDB_API_KEY', '')
    runtime = providers.new_provider_runtime()
    ctx = {'warnings': [], 'provider_runtime': runtime}
    seen = []

    def get(url, *, params, timeout, allow_redirects):
        seen.append(params['query'])
        number = len(seen)
        return SimpleNamespace(status_code=200, headers={}, json=lambda: {
            'page': 1, 'total_pages': 0, 'total_results': 0, 'results': [],
            'marker': number,
        })

    monkeypatch.setattr(requests, 'get', get)
    for index in range(513):
        assert providers._Step(ctx).get('TMDb', 'search/tv', query=f'q{index}', page=1)['marker'] == index + 1
    assert len(runtime['cache']) == 512
    assert 'secret-tmdb' not in str(runtime['cache']) and 'TMDB_API_KEY' not in str(runtime['cache'])
    assert providers._Step(ctx).get('TMDb', 'search/tv', query='q0', page=1)['marker'] == 514
    assert len(seen) == 514 and len(runtime['cache']) == 512
    assert providers._Step(ctx).get('TMDb', 'search/tv', query='q512', page=1)['marker'] == 513
    assert len(seen) == 514


def test_fetch_choice_reuses_supplied_runtime_cache(api):
    ctx, data, calls = api
    data['movie/12'] = dict(id=12, title='Echo', imdb_id='tt3')
    data['tt3'] = omdb(3)
    choice = dict(kind='movie', tmdb_id=12, imdb_id='tt3')
    assert providers.fetch_choice(choice, ctx=ctx)['tmdb_id'] == 12
    assert providers.fetch_choice(choice, ctx=ctx)['tmdb_id'] == 12
    assert calls.count('movie/12') == 1 and calls.count('tt3') == 1


def _tmdb_show(data, *, episode_name='Pilot', air_date='2020-06-05', external_imdb=None,
               episode_external=None, episodes=None):
    data['tmdb', 'tv', 'Show', 1] = {
        'page': 1, 'total_pages': 1, 'total_results': 1,
        'results': [{'id': 12, 'name': 'Show', 'original_name': 'Show'}],
    }
    detail = {
        'id': 12, 'name': 'Show', 'original_name': 'Show', 'first_air_date': '1990-01-01',
        'seasons': [{'season_number': 1}],
    }
    if external_imdb:
        detail['external_ids'] = {'imdb_id': external_imdb}
    data['tv/12'] = detail
    items = episodes if episodes is not None else [{
        'id': 33, 'episode_number': 3, 'name': episode_name, 'air_date': air_date,
    }]
    data['tv/12/season/1'] = {'season_number': 1, 'episodes': items}
    if episodes is None:
        episode = {
            'id': 33, 'name': episode_name, 'air_date': air_date,
            'season_number': 1, 'episode_number': 3,
        }
        if episode_external:
            episode['external_ids'] = {'imdb_id': episode_external}
        data['tv/12/season/1/episode/3'] = episode


def _omdb_show(data, *, episode=3, episode_title='Pilot', episode_imdb='tt9', released='5 Jun 2020'):
    data['omdb', 'series', 'Show', 1] = {
        'Search': [{'Title': 'Show', 'imdbID': 'tt1', 'Type': 'series', 'Year': '1990–'}],
        'totalResults': '1',
    }
    data['tt1'] = {
        'Response': 'True', 'Title': 'Show', 'imdbID': 'tt1', 'Type': 'series',
        'totalSeasons': '1', 'Plot': 'Serie',
    }
    data[('tt1', 1)] = {
        'Season': '1', 'Episodes': [{
            'Episode': str(episode), 'Title': episode_title,
            'Released': released, 'imdbID': episode_imdb,
        }],
    }
    data[episode_imdb] = {
        'Response': 'True', 'Title': episode_title, 'imdbID': episode_imdb, 'Type': 'episode',
        'SeriesID': 'tt1', 'Season': '1', 'Episode': str(episode),
        'Released': released, 'imdbRating': '8.1', 'imdbVotes': '1,000',
    }


def _resolver_ctx(ctx):
    ctx['video'] = Path('Show - Pilot.mkv')
    ctx['meta'] = {'title': 'Show', 'series': 'Show'}
    return ctx


def test_resolver_unique_episode_with_both_providers_and_final_validation(api):
    ctx, data, calls = api
    _resolver_ctx(ctx)
    _tmdb_show(data, external_imdb='tt1', episode_external='tt9')
    _omdb_show(data)
    result = providers.resolve_episode_match(ctx, series_name='Show', season=1, episode_hint=3)
    assert result['status'] == 'unique' and result['reason'] is None
    assert result['checked'] == ['TMDb', 'OMDb'] and result['not_checked'] == []
    assert result['series']['tmdb_id'] == 12 and result['series']['imdb_id'] == 'tt1'
    assert result['choice'] == {
        'kind': 'episode', 'tmdb_id': 33, 'imdb_id': 'tt9',
        'tmdb_series_id': 12, 'imdb_series_id': 'tt1',
        'season': 1, 'episode': 3, 'score': None,
    }
    assert result['matches'][0]['source'] == 'TMDb'
    assert result['matches'][0]['sources'] == ['TMDb', 'OMDb']
    assert (result['matches'][0]['season'], result['matches'][0]['episode']) == (1, 3)
    assert result['matches'][0]['exact'] is True
    assert result['detail']['year'] == 2020 and result['detail']['imdb_rating'] == 8.1
    assert not any(isinstance(call, str) and ('/season/0' in call or '/season/2' in call)
                   for call in calls)
    before = list(calls)
    again = providers.resolve_episode_match(ctx, series_name='Show', season=1, episode_hint=3)
    assert again['status'] == 'unique' and calls == before


def test_resolver_accepts_tmdb_empty_auxiliary_terms(api):
    ctx, data, _ = api
    _resolver_ctx(ctx)
    _tmdb_show(data, external_imdb='tt1', episode_external='tt9')
    _omdb_show(data)
    for term in ('Show - Pilot', 'Pilot'):
        data['tmdb', 'tv', term, 1] = {
            'page': 1, 'total_pages': 1, 'total_results': 0, 'results': [],
        }
    result = providers.resolve_episode_match(ctx, series_name='Show', season=1, episode_hint=3)
    assert result['status'] == 'unique' and result['reason'] is None


def test_resolver_unconfigured_provider_is_not_checked(api, monkeypatch):
    ctx, data, calls = api
    monkeypatch.setattr(providers.config, 'OMDB_API_KEY', '')
    _resolver_ctx(ctx)
    _tmdb_show(data, external_imdb='tt1', episode_external='tt9')
    result = providers.resolve_episode_match(ctx, series_name='Show', season=1)
    assert result['status'] == 'unique'
    assert result['checked'] == ['TMDb'] and result['not_checked'] == ['OMDb']
    assert not any(isinstance(call, tuple) and call[0] == 'omdb' for call in calls)
    assert not result['warnings']


def test_resolver_omdb_only_episode(api, monkeypatch):
    ctx, data, calls = api
    monkeypatch.setattr(providers.config, 'TMDB_API_KEY', '')
    _resolver_ctx(ctx)
    _omdb_show(data)
    result = providers.resolve_episode_match(ctx, series_name='Show', season=1)
    assert result['status'] == 'unique'
    assert result['checked'] == ['OMDb'] and result['not_checked'] == ['TMDb']
    assert result['choice']['tmdb_id'] is None and result['choice']['tmdb_series_id'] is None
    assert result['choice']['imdb_id'] == 'tt9' and result['choice']['imdb_series_id'] == 'tt1'
    assert result['detail']['year'] == 2020 and result['detail']['imdb_rating'] == 8.1
    assert not any(isinstance(call, tuple) and call[0] == 'tmdb' for call in calls)


def test_resolver_multiple_series_and_unproven_merge_are_ambiguous_series(api, monkeypatch):
    ctx, data, calls = api
    monkeypatch.setattr(providers.config, 'OMDB_API_KEY', '')
    _resolver_ctx(ctx)
    data['tmdb', 'tv', 'Show', 1] = {
        'page': 1, 'total_pages': 1, 'total_results': 2,
        'results': [{'id': 12, 'name': 'Show'}, {'id': 13, 'name': 'Show'}],
    }
    for tid in (12, 13):
        data[f'tv/{tid}'] = {
            'id': tid, 'name': 'Show', 'first_air_date': '1990-01-01',
            'seasons': [{'season_number': 1}],
        }
    result = providers.resolve_episode_match(ctx, series_name='Show', season=1)
    assert result['status'] == 'ambiguous' and result['reason'] == 'ambiguous_series'
    assert result['matches'] == [] and len(result['series_matches']) == 2
    assert not any(isinstance(call, str) and '/season/' in call for call in calls)


def test_resolver_cross_provider_identities_need_shared_id(api):
    ctx, data, calls = api
    _resolver_ctx(ctx)
    _tmdb_show(data, external_imdb=None)
    _omdb_show(data)
    result = providers.resolve_episode_match(ctx, series_name='Show', season=1)
    assert result['status'] == 'ambiguous' and result['reason'] == 'ambiguous_series'
    assert not any(isinstance(call, str) and '/season/' in call for call in calls)


def test_resolver_requires_configured_provider_match_and_no_network_error_for_missing_season(api):
    ctx, data, calls = api
    _resolver_ctx(ctx)
    _tmdb_show(data, external_imdb='tt1', episode_external='tt9')
    _omdb_show(data, episode_title='Andere')
    data[('tt1', 1)] = requests.Timeout('https://private')
    result = providers.resolve_episode_match(ctx, series_name='Show', season=1)
    assert result['status'] == 'unavailable' and result['reason'] == 'provider_unavailable'
    # OMDb was still asked for the one requested season after the TMDb hit.
    assert ('tt1', 1) in calls
    assert not any(isinstance(call, str) and call.endswith('/season/2') for call in calls)


def test_resolver_missing_season_confirmed_is_no_episode_not_unavailable(api, monkeypatch):
    ctx, data, calls = api
    monkeypatch.setattr(providers.config, 'OMDB_API_KEY', '')
    _resolver_ctx(ctx)
    _tmdb_show(data, external_imdb='tt1', episode_external='tt9')
    data['tv/12/season/1'] = {'season_number': 1, 'episodes': []}
    result = providers.resolve_episode_match(ctx, series_name='Show', season=1)
    assert result['status'] == 'none' and result['reason'] == 'no_episode'
    assert result['choice'] is None


def test_resolver_provider_conflict_between_episode_numbers(api):
    ctx, data, calls = api
    _resolver_ctx(ctx)
    _tmdb_show(data, external_imdb='tt1', episode_external=None)
    _omdb_show(data, episode=4)
    result = providers.resolve_episode_match(ctx, series_name='Show', season=1)
    assert result['status'] == 'ambiguous' and result['reason'] == 'provider_conflict'


def test_resolver_multiple_matching_episodes_are_ambiguous_episode_without_detail_calls(api, monkeypatch):
    ctx, data, calls = api
    monkeypatch.setattr(providers.config, 'OMDB_API_KEY', '')
    _resolver_ctx(ctx)
    _tmdb_show(data, external_imdb='tt1', episodes=[
        {'id': 33, 'episode_number': 3, 'name': 'Pilot', 'air_date': '2020-06-05'},
        {'id': 34, 'episode_number': 4, 'name': 'Pilot', 'air_date': '2020-06-06'},
    ])
    result = providers.resolve_episode_match(ctx, series_name='Show', season=1)
    assert result['status'] == 'ambiguous' and result['reason'] == 'ambiguous_episode'
    assert len([m for m in result['matches'] if m['exact']]) == 2
    assert not any(isinstance(call, str) and call.endswith('/episode/3') for call in calls)


def test_resolver_partial_title_is_never_accepted_for_automation(api, monkeypatch):
    ctx, data, calls = api
    monkeypatch.setattr(providers.config, 'OMDB_API_KEY', '')
    _resolver_ctx(ctx)
    ctx['recording_info'] = 'Pilot Returns'
    _tmdb_show(data, episode_name='The Pilot Returns', external_imdb='tt1')
    result = providers.resolve_episode_match(ctx, series_name='Show', season=1)
    assert result['status'] == 'none' and result['reason'] == 'no_episode'
    assert result['choice'] is None
    assert result['matches'] and all(m['exact'] is False for m in result['matches'])
    assert not any(isinstance(call, str) and call.endswith('/episode/3') for call in calls)


def test_resolver_episode_year_out_of_range_and_conflicting_hint(api, monkeypatch):
    ctx, data, _ = api
    monkeypatch.setattr(providers.config, 'OMDB_API_KEY', '')
    _resolver_ctx(ctx)
    _tmdb_show(data, air_date='2010-01-01', external_imdb='tt1')
    out_of_range = providers.resolve_episode_match(ctx, series_name='Show', season=1)
    assert out_of_range['status'] == 'none' and out_of_range['reason'] == 'no_episode'
    assert out_of_range['choice'] is None
    conflict = providers.resolve_episode_match(ctx, series_name='Show', season=1, episode_hint=9)
    assert conflict['status'] == 'ambiguous' and conflict['reason'] == 'provider_conflict'


def test_resolver_none_unknown_and_invalid_inputs(api, monkeypatch):
    ctx, data, calls = api
    _resolver_ctx(ctx)
    monkeypatch.setattr(providers.config, 'OMDB_API_KEY', '')
    assert providers.resolve_episode_match(ctx, series_name='', season=1)['reason'] == 'no_title'
    assert providers.resolve_episode_match(ctx, series_name='Show', season=None)['reason'] == 'season_unknown'
    no_series = providers.resolve_episode_match(ctx, series_name='Show', season=1)
    assert (no_series['status'], no_series['reason']) == ('none', 'no_series')
    with pytest.raises(SelectionError):
        providers.resolve_episode_match(ctx, series_name='Show', season=-1)
    with pytest.raises(SelectionError):
        providers.resolve_episode_match(ctx, series_name='Show', season=1, episode_hint=0)


def test_resolver_falls_back_to_other_season_by_exact_title(api, monkeypatch):
    ctx, data, _ = api
    _resolver_ctx(ctx)
    ctx['recording_info'] = 'Pilot'
    _tmdb_show(data, external_imdb='tt1', episode_external='tt9')
    data['tv/12']['seasons'] = [{'season_number': 0}, {'season_number': 1}]
    data['tv/12/season/0'] = {'season_number': 0, 'episodes': []}
    _omdb_show(data)
    data[('tt1', 0)] = {'Season': '0', 'Episodes': []}
    result = providers.resolve_episode_match(ctx, series_name='Show', season=0, episode_hint=1)
    assert result['status'] == 'unique' and result['choice']['season'] == 1
    assert result['choice']['episode'] == 3


def test_resolver_fallback_uses_scores_for_multiple_seasons(api, monkeypatch):
    ctx, data, _ = api
    _resolver_ctx(ctx)
    ctx['recording_info'] = 'Pilot'
    _tmdb_show(data, external_imdb='tt1', episode_external='tt9')
    data['tv/12']['seasons'] = [{'season_number': 0}, {'season_number': 1}, {'season_number': 2}]
    data['tv/12/season/0'] = {'season_number': 0, 'episodes': []}
    data['tv/12/season/1'] = {'season_number': 1, 'episodes': [
        {'id': 33, 'episode_number': 3, 'name': 'Pilot', 'air_date': '2020-06-05'}]}
    data['tv/12/season/2'] = {'season_number': 2, 'episodes': [
        {'id': 34, 'episode_number': 4, 'name': 'Pilot', 'air_date': '2021-06-05'}]}
    data['tv/12/season/1/episode/3'] = {
        'id': 33, 'name': 'Pilot', 'air_date': '2020-06-05',
        'season_number': 1, 'episode_number': 3, 'external_ids': {'imdb_id': 'tt9'}}
    data['tv/12/season/2/episode/4'] = {
        'id': 34, 'name': 'Pilot', 'air_date': '2021-06-05',
        'season_number': 2, 'episode_number': 4, 'external_ids': {'imdb_id': 'tt10'}}
    _omdb_show(data)
    data['tt1']['totalSeasons'] = '2'
    data[('tt1', 0)] = {'Season': '0', 'Episodes': []}
    data[('tt1', 1)] = {'Season': '1', 'Episodes': [
        {'Episode': '3', 'Title': 'Pilot', 'Released': '5 Jun 2020', 'imdbID': 'tt9'}]}
    data[('tt1', 2)] = {'Season': '2', 'Episodes': [
        {'Episode': '4', 'Title': 'Pilot', 'Released': '5 Jun 2021', 'imdbID': 'tt10'}]}
    data['tt9'] = {**omdb(9, 'episode', SeriesID='tt1', Season='1', Episode='3'), 'Title': 'Pilot'}
    data['tt10'] = {**omdb(10, 'episode', SeriesID='tt1', Season='2', Episode='4'), 'Title': 'Pilot'}
    from avior_dedup.scraper import manual_candidates as manual
    def rank(_ctx, rows):
        for row in rows:
            row['score'] = 90 if row['season'] == 2 else 50
        rows.sort(key=lambda row: row['score'], reverse=True)
    monkeypatch.setattr(manual, 'rank_candidates', rank)
    monkeypatch.setattr(manual, 'assess_candidates', lambda _ctx, _rows: None)
    result = providers.resolve_episode_match(ctx, series_name='Show', season=0, episode_hint=1)
    assert result['status'] == 'unique'
    assert (result['choice']['season'], result['choice']['episode']) == (2, 4)


def test_resolver_deadline_and_provider_timeout_are_safe(api, monkeypatch):
    ctx, data, calls = api
    _resolver_ctx(ctx)
    runtime = providers.new_provider_runtime()
    runtime['deadline'] = -1
    ctx['provider_runtime'] = runtime
    timeout = providers.resolve_episode_match(ctx, series_name='Show', season=1)
    assert (timeout['status'], timeout['reason']) == ('unavailable', 'search_timeout')
    assert not calls
    ctx.pop('provider_runtime')
    data['tmdb', 'tv', 'Show', 1] = requests.Timeout('https://private')
    failed = providers.resolve_episode_match(ctx, series_name='Show', season=1)
    assert (failed['status'], failed['reason']) == ('unavailable', 'provider_unavailable')
    assert calls.count(('tmdb', 'tv', 'Show', 1)) == 3
    assert len(calls) == 6
    assert 'private' not in str(failed['warnings']) and 'https:' not in str(failed['warnings'])


def test_resolver_accepts_localized_episode_title_by_number_and_id(api):
    ctx, data, _ = api
    _resolver_ctx(ctx)
    _tmdb_show(data, episode_name='Pilot', external_imdb='tt1', episode_external='tt9')
    _omdb_show(data, episode_title='Pilote')
    result = providers.resolve_episode_match(ctx, series_name='Show', season=1)
    assert result['status'] == 'unique' and result['reason'] is None
    assert result['choice']['tmdb_id'] == 33 and result['choice']['imdb_id'] == 'tt9'
    assert result['matches'][0]['sources'] == ['TMDb', 'OMDb']
    assert (result['matches'][0]['season'], result['matches'][0]['episode']) == (1, 3)


def test_resolver_uses_episode_hint_when_titles_differ(api):
    ctx, data, _ = api
    _resolver_ctx(ctx)
    ctx['recording_info'] = 'Andere Beschreibung'
    _tmdb_show(data, episode_name='Deutscher Titel', external_imdb='tt1', episode_external='tt9')
    _omdb_show(data, episode_title='Titre')
    result = providers.resolve_episode_match(ctx, series_name='Show', season=1, episode_hint=3)
    assert result['status'] == 'unique' and result['reason'] is None
    assert result['choice']['episode'] == 3 and result['choice']['imdb_id'] == 'tt9'


def test_resolver_provider_conflict_when_same_episode_has_different_imdb_ids(api):
    ctx, data, _ = api
    _resolver_ctx(ctx)
    _tmdb_show(data, episode_name='Pilot', external_imdb='tt1', episode_external='tt9')
    _omdb_show(data, episode_title='Pilote', episode_imdb='tt10')
    result = providers.resolve_episode_match(ctx, series_name='Show', season=1, episode_hint=3)
    assert result['status'] == 'ambiguous' and result['reason'] == 'provider_conflict'


def test_resolver_conflicts_when_number_missing_in_other_provider(api):
    ctx, data, _ = api
    _resolver_ctx(ctx)
    _tmdb_show(data, episode_name='Pilot', external_imdb='tt1', episode_external='tt9')
    _omdb_show(data, episode=4, episode_title='Pilote')
    result = providers.resolve_episode_match(ctx, series_name='Show', season=1)
    assert result['status'] == 'ambiguous' and result['reason'] == 'provider_conflict'
