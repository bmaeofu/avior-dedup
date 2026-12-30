from io import StringIO
import sys
from types import SimpleNamespace
import xml.etree.ElementTree as ET

import pytest
from movie_metadata.config import RunConfig

from avior_dedup.add_rating import processing, ratings
from avior_dedup.selected_recordings import SelectionError


def _choice(kind='movie', **overrides):
    episode = kind == 'episode'
    return dict({
        'kind': kind, 'tmdb_id': 123, 'imdb_id': 'tt1234567',
        'tmdb_series_id': 456 if episode else None,
        'imdb_series_id': 'tt7654321' if episode else None,
        'season': 0 if episode else None, 'episode': 3 if episode else None,
        'score': 4.25, 'fingerprint': 'a' * 64,
    }, **overrides)


def _detail(choice, **overrides):
    return dict({
        **choice, 'title': 'Neu & richtig', 'series_title': 'Die Serie',
        'overview': 'Neuer Plot', 'release_date': '2020-05-04', 'runtime': 44,
        'credits': {'cast': [{'name': 'Alice', 'character': 'Lisa'}]},
        'vote_average': 0, 'vote_count': 0, 'imdb_rating': 8.5, 'imdb_votes': 157,
    }, **overrides)


def _write(path, choice, **overrides):
    from avior_dedup.scraper.manual_nfo import write_manual_nfo

    write_manual_nfo(path, choice, _detail(choice, **overrides), RunConfig(enable_rescraping=True))
    return ET.parse(path).getroot()


def test_fresh_movie_keeps_zero_votes_and_only_selected_ids(tmp_path):
    path = tmp_path / 'movie.nfo'
    path.write_text('<movie><plot>Alt</plot><uniqueid type="tmdb">999</uniqueid>'
                    '<ratings><rating name="old"/></ratings></movie>')
    root = _write(path, _choice())
    assert root.tag == 'movie'
    assert root.findtext('plot') == 'Neuer Plot'
    assert root.findtext('nfostatus') == 'nfo file ok'
    assert root.findtext('avior_manual_match') == 'true'
    assert root.findtext('nfo_score') == '4.25'
    assert root.findtext('nfo_updated')
    assert {u.get('type'): u.text for u in root.findall('uniqueid')} == {'tmdb': '123', 'imdb': 'tt1234567'}
    assert len(root.findall('uniqueid[@default="true"]')) == 1
    assert {r.get('name'): (float(r.findtext('value')), int(r.findtext('votes'))) for r in root.findall('ratings/rating')} == {
        'imdb': (8.5, 157), 'themoviedb': (0, 0),
    }
    assert root.find('ratings/rating[@default="true"]').get('name') == 'imdb'
    assert list(tmp_path.iterdir()) == [path]


def test_imdb_only_movie_omits_unknown_votes_and_score(tmp_path):
    root = _write(tmp_path / 'movie.nfo', _choice(tmdb_id=None, score=None),
                  vote_average=None, vote_count=None, imdb_votes=None)
    assert root.findtext('id') == 'tt1234567'
    assert root.find('uniqueid[@type="tmdb"]') is None
    assert root.findtext('uniqueid[@default="true"]') == 'tt1234567'
    assert root.find('ratings/rating[@name="themoviedb"]') is None
    assert float(root.findtext('ratings/rating[@name="imdb"]/value')) == 8.5
    assert root.find('ratings/rating/votes') is None
    assert root.find('nfo_score') is None


def test_episode_writes_show_and_episode_separately(tmp_path):
    root = _write(tmp_path / 'special.nfo', _choice('episode'))
    assert root.tag == 'episodedetails'
    assert root.find('id') is None
    assert root.find('uniqueid[@type="tmdb"]') is None
    assert root.findtext('uniqueid[@type="tmdb_episode"]') == '123'
    assert root.findtext('uniqueid[@type="imdb"]') == 'tt1234567'
    assert root.findtext('tmdb_series_id') == '456'
    assert root.findtext('imdb_series_id') == 'tt7654321'
    assert root.findtext('showtitle') == 'Die Serie'
    assert root.findtext('title') == 'Neu & richtig'
    assert root.findtext('season') == '0'
    assert root.findtext('episode') == '3'
    assert root.findtext('aired') == '2020-05-04'
    assert root.findtext('year') == '2020'
    assert root.findtext('runtime') == '44'
    assert root.findtext('actor/name') == 'Alice'
    assert root.findtext('plot') == 'Neuer Plot'


@pytest.mark.parametrize('bad', [dict(tmdb_id=555), dict(imdb_id='tt1111111'), dict(season=1),
                                 dict(episode=4), dict(tmdb_series_id=3), dict(kind='movie'),
                                 dict(title=' '), dict(series_title=None), dict(title='N/A')])
def test_rejects_mismatched_details_before_write(tmp_path, bad):
    path = tmp_path / 'special.nfo'
    with pytest.raises(SelectionError):
        _write(path, _choice('episode'), **bad)
    assert not path.exists()


@pytest.mark.parametrize('xml', ['<invalid', '<movie><title>Wrong</title></movie>'])
def test_reparse_rejects_corrupted_output(tmp_path, monkeypatch, xml):
    from avior_dedup.scraper import manual_nfo

    path = tmp_path / 'movie.nfo'
    monkeypatch.setattr(manual_nfo, 'write_xml_tree', lambda *_: path.write_text(xml))
    with pytest.raises(SelectionError):
        _write(path, _choice())


def test_reparse_rejects_replaced_episode_id(tmp_path, monkeypatch):
    from avior_dedup.scraper import manual_nfo

    def corrupt(tree, path):
        tree.find('uniqueid[@type="tmdb_episode"]').text = '999'
        tree.write(path)

    monkeypatch.setattr(manual_nfo, 'write_xml_tree', corrupt)
    with pytest.raises(SelectionError):
        _write(tmp_path / 'episode.nfo', _choice('episode'))


def test_rejects_using_parent_imdb_id_for_episode(tmp_path):
    with pytest.raises(SelectionError):
        _write(tmp_path / 'episode.nfo', _choice('episode', imdb_id='tt7654321'))


def test_manual_episode_without_episode_id_never_falls_back_to_movie(tmp_path, monkeypatch):
    path = tmp_path / 'episode.nfo'
    path.write_text('<episodedetails><avior_manual_match>true</avior_manual_match><title>Test</title>'
                    '<tmdb_series_id>456</tmdb_series_id><season>0</season><episode>3</episode></episodedetails>')
    monkeypatch.setattr('requests.Session.request', lambda *_a, **_kw: pytest.fail('unexpected request'))
    monkeypatch.setattr(ratings, 'fetch_omdb_imdb_data_with_fallback', lambda *_: pytest.fail('title fallback'))
    result = ratings.fetch_ratings(path)
    assert result['tmdb_id'] is None and result['error']


@pytest.mark.parametrize('choice', [_choice('episode'), _choice(tmdb_id=None),
                                    _choice('episode', tmdb_id=None, tmdb_series_id=None)])
def test_add_rating_refreshes_only_pinned_identity(tmp_path, monkeypatch, choice):
    path = tmp_path / 'item.nfo'
    _write(path, choice, vote_average=None, vote_count=None)
    seen = []

    def fetch(identity):
        seen.append(identity)
        return _detail(choice, vote_average=7.6 if choice['tmdb_id'] else None, vote_count=20, imdb_votes=243)

    monkeypatch.setitem(sys.modules, 'avior_dedup.scraper.manual_candidates', SimpleNamespace(fetch_choice=fetch))
    monkeypatch.setattr('requests.Session.request', lambda *_a, **_kw: pytest.fail('unexpected request'))
    monkeypatch.setattr(processing, 'start_rescraping', lambda *_a, **_kw: pytest.fail('rescrape'))
    cfg = RunConfig(update_nfo=True, max_days=0, enable_rescraping=True)
    assert processing.addrating2xmlfile(str(path), StringIO(), StringIO(), cfg) == processing.RatingStatus.PROCESSED
    assert seen == [{k: v for k, v in choice.items() if k not in ('score', 'fingerprint')}]
    root = ET.parse(path).getroot()
    assert root.find('uniqueid[@type="tmdb"]') is None
    assert root.findtext('ratings/rating[@name="imdb"]/votes') == '243'
    if choice['tmdb_id']:
        assert root.findtext('ratings/rating[@name="themoviedb"]/votes') == '20'
        assert root.findtext('uniqueid[@type="tmdb_episode"]') == '123'
    assert root.findtext('nfo_score') == '4.25'


def test_manual_refresh_preserves_zero_and_unknown_counts_without_comparing(tmp_path, monkeypatch):
    path = tmp_path / 'episode.nfo'
    choice = _choice('episode')
    _write(path, choice, vote_average=None, vote_count=None, imdb_rating=None, imdb_votes=None)
    detail = _detail(choice, imdb_votes=None)
    monkeypatch.setitem(sys.modules, 'avior_dedup.scraper.manual_candidates',
                        SimpleNamespace(fetch_choice=lambda identity: detail))
    monkeypatch.setattr(processing, 'persist_nfo_and_refresh', lambda *_: pytest.fail('unexpected comparison'))
    cfg = RunConfig(update_nfo=True, max_days=0)
    assert processing.addrating2xmlfile(str(path), StringIO(), StringIO(), cfg) == processing.RatingStatus.PROCESSED
    root = ET.parse(path).getroot()
    assert root.findtext('ratings/rating[@name="themoviedb"]/votes') == '0'
    assert root.find('ratings/rating[@name="imdb"]/votes') is None
    assert root.find('ratings_status') is None


def test_missing_optional_ratings_do_not_trigger_plot_review(tmp_path, monkeypatch):
    path = tmp_path / 'movie.nfo'
    choice = _choice(imdb_id=None)
    _write(path, choice, vote_average=None, vote_count=None, imdb_rating=None, imdb_votes=None)
    monkeypatch.setitem(sys.modules, 'avior_dedup.scraper.manual_candidates',
                        SimpleNamespace(fetch_choice=lambda identity: _detail(
                            identity, vote_average=None, vote_count=None, imdb_rating=None, imdb_votes=None)))
    monkeypatch.setattr(processing, 'persist_nfo_and_refresh', lambda *_: pytest.fail('unexpected comparison'))
    cfg = RunConfig(update_nfo=True, max_days=0)
    assert processing.addrating2xmlfile(str(path), StringIO(), StringIO(), cfg) == processing.RatingStatus.PROCESSED
    assert ET.parse(path).find('ratings/rating') is None
