"""Offline regression cases from the HD720 scraper run."""

from io import StringIO
from pathlib import Path

import pytest
from movie_metadata.config import RunConfig

from avior_dedup.scraper import file_processor, recovery, scan
from avior_dedup.scraper.models import FileStatus
from avior_dedup.scraper.title_candidates import recovery_titles


@pytest.mark.parametrize('title,query', [
    ('Die Workation', 'Workation'),
    ('Das tapfere Schneiderlein op Platt', 'Das tapfere Schneiderlein'),
    ('Jeanne Dielman, 23 Quai de Commerce, 1080 Bruxelles', 'Jeanne Dielman'),
    ('Krügers Odysee', 'Krügers'),
    ('Küss die Hand, Kryger', 'Küss die Hand'),
    ('Meine Straße in Warschau: Die Wilcza', 'Wilcza'),
    ('Neu in unserer Familie: Zwei Eltern zuviel', 'Neu in unserer Familie: Zwei Eltern zu viel'),
    ('Vier Drillinge sind einer zuviel', 'Vier Drillinge sind einer zu viel'),
])
def test_extra_search_terms(title, query):
    terms = recovery_titles([title])
    assert query in terms and title not in terms
    assert len(terms) == len(set(terms)) <= 6


@pytest.fixture
def recording(tmp_path, monkeypatch):
    video = tmp_path / 'Die Workation.mkv'
    video.touch()
    video.with_suffix('.txt').write_text(
        'Title=Die Workation\nInfo=Spielfilm Frankreich 2024\nDuration=00:45:00\n'
        'Description=Der Musikjournalist Ivan trifft in seinem Urlaub am Fluss die junge Mutter Léa und ihren Sohn Jojo.\n',
        encoding='utf-8',
    )
    monkeypatch.setattr(file_processor, 'find_matching_candidate_single_query', lambda *a, **k: (None, None))
    monkeypatch.setattr(recovery, 'tmdb_get', lambda path, **params: {'results': []})
    monkeypatch.setattr(recovery.omdb, 'lookup', lambda title, year: None)
    monkeypatch.setattr(recovery.omdb, 'enrich', lambda bundle, movie=None: None)
    monkeypatch.setattr(recovery, 'suggest_titles', lambda *a: ([], []))
    monkeypatch.setattr(recovery, 'confirm_match', lambda *a: False)
    monkeypatch.setattr(recovery, 'find_episode', lambda *a: None)
    monkeypatch.setattr(recovery, 'fetch_tmdb_bundle', lambda *a, **k: pytest.fail('unexpected detail fetch'))
    return video


def movie():
    return {'detail': {'id': 1455916, 'title': 'Les Tracances', 'release_date': '2025-01-01',
                       'runtime': 46, 'production_countries': [{'name': 'France'}],
                       'overview': 'Der Musikjournalist Ivan trifft in seinem Urlaub am Fluss die junge Mutter Léa und ihren Sohn Jojo.'},
            'tmdb_id': 1455916, 'imdb_id': 'tt37513548'}


def run(video, **options):
    cfg = RunConfig(scan_all=True, exclude_failed_days=0, **options)
    return file_processor.create_missing_nfo_from_mkv(str(video), StringIO(), None, cfg)


@pytest.mark.parametrize('source', ['variant', 'chat', 'omdb', 'omdb_outage'])
def test_verified_recovery_reaches_writer(recording, monkeypatch, source):
    bundle = movie()
    def lookup(path, **params):
        if 'alternative_titles' in path:
            return {'titles': [{'title': 'Die Workation'}]}
        wanted = {'variant': 'Workation', 'chat': 'Les Tracances', 'omdb_outage': 'Les Tracances'}.get(source)
        return {'results': [bundle['detail']] if params['query'] == wanted else []}
    monkeypatch.setattr(recovery, 'tmdb_get', lookup)
    monkeypatch.setattr(recovery, 'fetch_tmdb_bundle', lambda *a, **k: bundle)
    if source == 'omdb':
        monkeypatch.setattr(recovery.omdb, 'lookup', lambda title, year: None if year else bundle)
        monkeypatch.setattr(recovery.omdb, 'find_movie', lambda imdb_id: 1455916)
    if source == 'omdb_outage':
        def unavailable(*args):
            raise recovery.omdb.Unavailable('OMDb HTTP 503')
        monkeypatch.setattr(recovery.omdb, 'lookup', unavailable)
    monkeypatch.setattr(recovery, 'suggest_titles', lambda *a: (['Les Tracances'], []) if source in ('chat', 'omdb_outage') else pytest.fail('late fallback'))
    monkeypatch.setattr(recovery, 'compare_nfo_with_external', lambda *a, **k: (12, .98, 1, 'llm', ''))
    def write(bundle, tmdb_id, base_path, path, *args):
        Path(path).write_text(f"{tmdb_id}:{bundle['detail']['title']}")
    monkeypatch.setattr(file_processor, 'populate_and_persist_nfo', write)
    recording.with_suffix('.scrapefail').touch()
    assert run(recording, use_plot_similarity=True) == FileStatus.CREATED
    assert recording.with_suffix('.nfo').read_text() == '1455916:Les Tracances'
    assert not recording.with_suffix('.scrapefail').exists()


@pytest.mark.parametrize('title,original,year', [
    ('Fanny am Strand', 'Fanny à la plage', 2025),
    ('Das Aquarium', 'The Aquarium', 2007),
    ('Wenn du gehst', 'Nie opuszczaj mnie', 2009),
])
def test_translated_title_needs_plot_confirmation(recording, monkeypatch, title, original, year):
    bundle = movie()
    bundle['detail'].update(title=original, release_date=str(year + 1))
    meta = {'title': title, 'year': year}
    cfg = RunConfig(use_plot_similarity=True)
    for plot, accepted in ((None, False), (.21, False), (.93, True)):
        monkeypatch.setattr(recovery, 'compare_nfo_with_external', lambda *a: (13, plot, 1, 'llm', ''))
        assert recovery._verified(bundle, [title], meta, str(recording), cfg, print) is accepted


def test_evidence_and_second_opinion_required_for_borderline_movie(recording, monkeypatch):
    cfg = RunConfig(use_plot_similarity=True)
    meta = {'year': 2004, 'countries': ['Frankreich'], 'title': 'Gefährdeter Bezirk'}
    bundle = movie()
    bundle['detail'].update(runtime=0, title='Le Crime des Renards', release_date='2005', overview='')
    titles = ['Gefährdeter Bezirk', 'Le Crime des renards']
    monkeypatch.setattr(recovery, 'compare_nfo_with_external', lambda *a: (9, 0, 1, 'llm', 'Insufficient content in one or both texts'))
    assert not recovery._verified(bundle, titles, meta, str(recording), cfg, print)
    monkeypatch.setattr(recovery, 'confirm_match', lambda *a: True)
    assert recovery._verified(bundle, titles, meta, str(recording), cfg, print)
    bundle['detail']['release_date'] = '2019'
    assert not recovery._verified(bundle, titles, meta, str(recording), cfg, print)


def test_wrong_country_cannot_be_overridden_by_chat(recording, monkeypatch):
    meta = {'title': 'Mit Liebe gemacht', 'year': 2018, 'countries': ['Tschechien']}
    bundle = movie()
    bundle['detail'].update(title='Made for You with Love', release_date='2019',
                            production_countries=[{'name': 'Canada'}])
    monkeypatch.setattr(recovery, 'confirm_match', lambda *a: True)
    assert not recovery._verified(bundle, [meta['title']], meta, str(recording), RunConfig(), print)


@pytest.mark.parametrize('title,imdb,year', [('Halbwertszeit', 'tt3086268', 2012), ('Einfach ungerecht', 'tt34931944', 2025)])
def test_omdb_only_movie_survives_rating_refresh(recording, monkeypatch, title, imdb, year):
    from avior_dedup.add_rating import ratings
    import xml.etree.ElementTree as ET

    recording = recording.rename(recording.with_name(title + '.mkv'))
    recording.with_suffix('.txt').write_text(
        f'Title={title}\nInfo=Spielfilm Deutschland {year}\nDuration=00:21:00\n', encoding='utf8')
    bundle = {'detail': {'title': title, 'release_date': str(year), 'runtime': 21,
                         'production_countries': [{'name': 'Germany'}]},
              'imdb_id': imdb, 'omdb': {'imdb_id': imdb, 'imdb_rating': 7.5, 'imdb_votes': 100}}
    monkeypatch.setattr(recovery.omdb, 'lookup', lambda *a: bundle)
    monkeypatch.setattr(recovery.omdb, 'find_movie', lambda *a: None)
    assert run(recording) == FileStatus.CREATED
    nfo = recording.with_suffix('.nfo')
    root = ET.parse(nfo).getroot()
    assert root.findtext("uniqueid[@type='imdb']") == imdb
    assert root.find("uniqueid[@type='tmdb']") is None
    monkeypatch.setattr(ratings, 'fetch_tmdb_by_imdb_id', lambda *a: None)
    monkeypatch.setattr(ratings, 'search_tmdb_by_title', lambda *a: pytest.fail('must not replace IMDb identity'))
    monkeypatch.setattr(ratings, 'fetch_omdb_imdb_data_with_fallback', lambda *a: bundle['omdb'])
    result = ratings.fetch_ratings(str(nfo))
    assert result['imdb_id'] == imdb and result['tmdb_id'] is None and result['imdb_rating'] == 7.5


def test_verified_episode_counted_and_old_failure_removed(recording, monkeypatch):
    recording.with_suffix('.scrapefail').touch()
    monkeypatch.setattr(recovery, 'find_episode', lambda *a: 'Example S01E01')
    monkeypatch.setattr(recovery, 'suggest_titles', lambda *a: pytest.fail('LLM disabled'))
    cfg = RunConfig(scan_all=True, exclude_failed_days=0, create_missing_nfo_skip_series=True)
    result = scan.run_create_missing_nfo_scan(str(recording.parent), 'out.txt', cfg, StringIO(), None)
    assert result.skipped_series == 1 and not result.failed
    assert not recording.with_suffix('.scrapefail').exists()
    assert not recording.with_suffix('.nfo').exists()


@pytest.mark.parametrize('title', ['Ach, Carl', 'Für Dich bei mir', 'Ringlstetter. Das Beste 2024', 'Unheimlich intelligent'])
def test_unverified_chat_guesses_never_reach_nfo(recording, monkeypatch, title):
    video = recording.rename(recording.with_name(title + '.mkv'))
    video.with_suffix('.txt').write_text(f'Title={title}\nInfo=Spielfilm Deutschland 2019\n', encoding='utf8')
    monkeypatch.setattr(recovery, 'suggest_titles', lambda *a: (['Invented Title'], []))
    assert run(video, use_plot_similarity=True) == FileStatus.SKIPPED
    assert not video.with_suffix('.nfo').exists()


def test_alternate_title_does_not_replace_catalogue_title(recording, monkeypatch):
    bundle = movie()
    bundle['detail'].update(title='Tata - Vater', runtime=89)
    meta = {'title': 'Diese Gewalt in uns', 'duration': 55, 'year': 2024}
    monkeypatch.setattr(recovery, 'tmdb_get', lambda path: {'titles': [{'title': 'Tata - Diese Gewalt in uns'}]})
    def score(root, *args):
        assert root.findtext('title') == 'Tata - Diese Gewalt in uns'
        return 10.5, .97, 1, 'llm', ''
    monkeypatch.setattr(recovery, 'compare_nfo_with_external', score)
    args = (bundle, [meta['title']], meta, str(recording))
    assert not recovery._verified(*args, RunConfig(use_plot_similarity=True, use_runtime_validation=True), print)
    assert not recovery._verified(*args, RunConfig(use_plot_similarity=True), print)
    assert bundle['detail']['title'] == 'Tata - Vater'


def test_no_match_is_not_a_transport_failure(recording, monkeypatch):
    monkeypatch.setattr(recovery, 'find_episode', lambda *a: pytest.fail('series filtering disabled'))
    assert run(recording) == FileStatus.SKIPPED
    marker = recording.with_suffix('.scrapefail')
    assert marker.exists()
    marker.unlink()
    def outage(*a, **kw):
        raise RuntimeError('TMDb HTTP 503')
    monkeypatch.setattr(recovery, 'tmdb_get', outage)
    assert run(recording) == FileStatus.FAILED
    assert not marker.exists()
