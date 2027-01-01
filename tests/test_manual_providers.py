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
    assert len([c for c in calls if c[0] == 'omdb']) == 1


def test_variants_only_if_no_base_hit_and_case_insensitive_dedup(api, monkeypatch):
    ctx, data, calls = api
    monkeypatch.setattr(providers, 'build_title_candidates', lambda *_: (['Echo', 'echo'], ['ECHO', 'Alias']))
    data['tmdb', 'movie', 'Alias', 1] = {'results': [{'id': 42}]}
    data['movie/42'] = dict(id=42, title='Alias')
    assert providers.search_candidates(ctx, 1)[0]['title'] == 'Alias'
    assert [c[2] for c in calls if isinstance(c, tuple)] == ['Echo'] * 4 + ['Alias'] * 4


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
    assert calls.count('movie/42') == 1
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
