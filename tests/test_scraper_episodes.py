"""Offline checks for the scraper's TV-only recovery stage."""

import pytest

from avior_dedup.scraper import episodes


@pytest.fixture
def catalog(monkeypatch):
    responses = {}

    def get(path, **params):
        key = params['query'] if path == 'search/tv' else path
        return responses.pop(key)

    monkeypatch.setattr(episodes, 'tmdb_get', get)
    return responses


def series(name, year):
    return {'results': [{'id': 42, 'name': name, 'first_air_date': f'{year}-01-01'}]}


def episode(name, number, year):
    return {'name': name, 'episode_number': number, 'air_date': f'{year}-03-02'}


@pytest.mark.parametrize(('title', 'show', 'name', 'year', 'number'), [
    ('Peter Strohm: Rendezvous in Berlin', 'Peter Strohm', 'Rendezvous in Berlin', 1989, 9),
    ('Mord oder Watt? Die wilde Hilde', 'Mord oder Watt?', 'Die wilde Hilde', 2026, 3),
    ('Die Unverbesserlichen und ihr Optimismus', 'Die Unverbesserlichen',
     'Die Unverbesserlichen und ihr Optimismus', 1967, 3),
    ('Die Unverbesserlichen und ihre Sorgen', 'Die Unverbesserlichen',
     'Die Unverbesserlichen und ihre Sorgen', 1968, 4),
    ('Die Unverbesserlichen und ihr Stolz', 'Die Unverbesserlichen',
     'Die Unverbesserlichen und ihr Stolz', 1971, 7),
    ('Heimatgeschichten: Osterfeuer', 'Heimatgeschichten', 'Osterfeuer', 2006, 65),
])
def test_exact_series_and_episode(catalog, title, show, name, year, number):
    catalog[show.rstrip('?')] = series(show, year - 2)
    catalog['tv/42/season/1'] = {'episodes': [episode(name, number, year)]}
    result = episodes.find_episode([title], {'year': str(year)}, [])
    assert show in result and f'S01E{number:02}' in result and name in result


def test_second_season_with_normalized_title_and_hint(catalog):
    catalog['Peter Strohm'] = series('Peter Strohm', 1989)
    catalog['tv/42/season/1'] = {'episodes': [episode('Rendezvous in Berlin', 9, 1989)]}
    catalog['tv/42/season/2'] = {'episodes': [episode('Der Schulfreund', 4, 1991)]}
    assert 'S02E04' in episodes.find_episode(['Peter Strohm Der Schulfreund'], {'year': 1991}, ['Peter Strohm'])


def test_later_season_selected_by_year_without_walking_every_season(catalog):
    catalog['Long Running Show'] = series('Long Running Show', 1990)
    catalog['tv/42/season/1'] = {'episodes': [episode('Pilot', 1, 1990)]}
    catalog['tv/42/season/2'] = {'episodes': [episode('More', 1, 1991)]}
    catalog['tv/42'] = {'seasons': [{'season_number': n, 'air_date': f'{1989+n}-05-04'} for n in range(1, 18)]}
    catalog['tv/42/season/14'] = {'episodes': [episode('Finale', 6, 2003)]}
    assert 'S14E06' in episodes.find_episode(['Long Running Show: Finale'], {'year': 2003}, [])


def test_year_conflict_does_not_skip_movie(catalog):
    catalog['Heimatgeschichten'] = series('Heimatgeschichten', 1994)
    catalog['tv/42/season/1'] = {'episodes': [episode('Osterfeuer', 65, 2006)]}
    assert episodes.find_episode(['Heimatgeschichten: Osterfeuer'], {'year': 1999}, []) is None


def test_numbered_part_needs_actual_two_part_season(catalog):
    catalog['Der Flug der Störche'] = series('Der Flug der Störche', 2013)
    catalog['tv/42/season/1'] = {'episodes': [episode('Folge 1', 1, 2013), episode('Folge 2', 2, 2013)]}
    assert 'S01E02' in episodes.find_episode(['Der Flug der Störche 2'], {}, [])


def test_sequel_is_not_a_named_tv_episode(catalog):
    catalog['Ein anderer Film'] = series('Ein anderer Film', 2013)
    catalog['tv/42/season/1'] = {'episodes': [episode('Start', 1, 2013), episode('Ende', 2, 2013)]}
    assert episodes.find_episode(['Ein anderer Film 2'], {'year': 2013}, []) is None


def test_video_diary_identifies_series_without_inventing_episode(catalog):
    catalog['Anne Frank Video-Tagebuch'] = series('Anne Frank Video-Tagebuch', 2021)
    catalog['tv/42/season/1'] = {'episodes': [episode('Anfang', 1, 2021), episode('Ende', 2, 2021)]}
    result = episodes.find_episode(['Das Anne Frank Video-Tagebuch'], {'year': 2020}, [])
    assert result == 'Anne Frank Video-Tagebuch'


def test_unrelated_hint_or_shared_movie_title_does_not_trigger_tv_search(catalog):
    assert episodes.find_episode(['Osterfeuer'], {'year': 2006}, ['Heimatgeschichten', 'Osterfeuer']) is None
    assert episodes.find_episode(['Ein ganz normaler Film'], {}, []) is None


def test_similar_series_cannot_supply_episode(catalog):
    catalog['Peter Strohm'] = series('Peter Strohm Junior', 1991)
    assert episodes.find_episode(['Peter Strohm: Der Schulfreund'], {'year': 1991}, []) is None


def test_similar_episode_is_not_enough(catalog):
    catalog['Peter Strohm'] = series('Peter Strohm', 1991)
    catalog['tv/42/season/1'] = {'episodes': [episode('Der alte Schulfreund', 4, 1991)]}
    assert episodes.find_episode(['Peter Strohm: Der Schulfreund'], {'year': 1991}, []) is None


def test_duplicate_candidates_and_long_lists_have_bounded_searches(catalog):
    titles = ['Serie: Titel', 'Serie: Titel', 'Andere: Titel', 'Dritte: Titel', 'Vierte: Titel']
    for name in ('Serie', 'Andere', 'Dritte'):
        catalog[name] = {'results': []}
    assert episodes.find_episode(titles, {}, []) is None


def test_catalog_text_cannot_inject_log_lines(catalog):
    catalog['Peter Strohm'] = series('Peter\nStrohm', 1991)
    catalog['tv/42/season/1'] = {'episodes': [episode('Der\r\nSchulfreund', 4, 1991)]}
    result = episodes.find_episode(['Peter Strohm: Der Schulfreund'], {'year': 1991}, [])
    assert result.splitlines() == ['Peter Strohm S01E04 – Der Schulfreund']


def test_transport_failure_is_not_a_negative_lookup(monkeypatch):
    def unavailable(*args, **kwargs):
        raise RuntimeError('TMDb request failed')

    monkeypatch.setattr(episodes, 'tmdb_get', unavailable)
    with pytest.raises(RuntimeError, match='TMDb request failed'):
        episodes.find_episode(['Peter Strohm: Der Schulfreund'], {'year': 1991}, [])
