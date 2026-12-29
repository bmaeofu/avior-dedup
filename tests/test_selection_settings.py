"""Selection jobs use only persisted, module-scoped CLI options."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from avior_dedup import config
from avior_dedup.server.selection_settings import load_flags, router


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(config, '_CONFIG_DIR', tmp_path)
    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as client:
        yield client


RATING = '/api/selection/settings/add_rating'
SCRAPER = '/api/selection/settings/rescrape'


def test_first_run_matches_form_arguments(client):
    assert load_flags('rescrape') == [
        '--skip-series', '--use-plot-similarity', '--exclude-failed=60', '--runtime-upper-pct=10',
        '--runtime-lower-pct-short=30', '--runtime-lower-pct-mid=20', '--runtime-lower-pct-long=15',
        '--low-score-threshold=12', '--plot-llm-threshold=0.8',
    ]
    assert load_flags('add_rating') == [
        '--use-plot-similarity', '--write-plot-comparison-data',
        '--max-days', '0', '--max-days-plot', '60', '--low-score-threshold', '12',
        '--year-diff-threshold', '2', '--plot-min-words', '10', '--plot-llm-threshold', '0.8',
        '--llm-candidate-min-score', '3',
    ]


def test_settings_are_independent_and_empty_numbers_use_cli_default(client, tmp_path):
    rating = client.get(RATING).json()
    rating['switches']['--use-plot-similarity'] = False
    rating['numbers']['--max-days'] = ''
    rating['numbers']['--year-diff-threshold'] = '5'
    assert client.put(RATING, json=rating).status_code == 200
    scraper = client.get(SCRAPER).json()
    scraper['numbers']['--low-score-threshold'] = '1.5'
    assert client.put(SCRAPER, json=scraper).status_code == 200
    assert client.get(RATING).json() == rating
    assert '--low-score-threshold=1.5' in load_flags('rescrape')
    assert '--use-plot-similarity' in load_flags('rescrape')
    flags = load_flags('add_rating')
    assert '--no-use-plot-similarity' in flags
    assert '--max-days' not in flags
    assert flags[flags.index('--year-diff-threshold') + 1] == '5'
    assert (tmp_path / 'add_rating' / 'selection.json').is_file()
    assert (tmp_path / 'scraper' / 'selection.json').is_file()


@pytest.mark.parametrize('url,group,key,value', [
    (RATING, 'switches', '--recursive', True),
    (RATING, 'switches', '--remove-ratings', True),
    (RATING, 'switches', '--multilevel-query', True),
    (RATING, 'switches', '--update-nfo', 'false'),
    (RATING, 'numbers', '--log-file', 'out.log'),
    (RATING, 'numbers', '--plot-min-words', '0'),
    (RATING, 'numbers', '--max-days', '2.5'),
    (SCRAPER, 'switches', '--delete-scrapefail-marker', True),
    (SCRAPER, 'numbers', '--runtime-upper-pct', '--recursive'),
    (SCRAPER, 'numbers', '--plot-llm-threshold', '1.1'),
    (SCRAPER, 'numbers', '--low-score-threshold', 'NaN'),
])
def test_bad_options_cannot_replace_settings(client, url, group, key, value):
    before = client.get(url).json()
    changed = client.get(url).json()
    changed[group][key] = value
    assert client.put(url, json=changed).status_code == 422
    assert client.get(url).json() == before


def test_revalidate_settings_from_disk(client, tmp_path):
    assert client.put(SCRAPER, json=client.get(SCRAPER).json()).is_success
    (tmp_path / 'scraper' / 'selection.json').write_text(
        '{"switches":{"--ignored-dirs":true},"numbers":{}}', encoding='utf-8'
    )
    with pytest.raises(ValueError):
        load_flags('rescrape')
    assert client.get(SCRAPER).status_code == 500
    assert client.get('/api/selection/settings/other').status_code == 422
