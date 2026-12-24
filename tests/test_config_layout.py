"""Tests for the module-scoped config directory layout."""

from __future__ import annotations

import pytest

from avior_dedup import config


@pytest.fixture()
def cfg_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("AVIOR_DEDUP_CONFIG_DIR", str(tmp_path))
    config.reload()
    config._CONFIG_DIR = None
    yield tmp_path
    config.reload()
    config._CONFIG_DIR = None


def test_bundled_configs_are_seeded_into_module_dirs(cfg_dir):
    assert config.ignored_dirs()

    assert (cfg_dir / "dedup" / "ignored_dirs.yaml").is_file()
    assert not (cfg_dir / "dedup" / "suffixes.yaml").exists()
    assert "suffixes" not in config.config_files()
    assert (cfg_dir / "searchmove" / "searchmove_paths.yaml").is_file()
    assert not (cfg_dir / "ignored_dirs.yaml").exists()


def test_legacy_flat_files_are_migrated(cfg_dir):
    (cfg_dir / "ignored_dirs.yaml").write_text("- legacy\n", encoding="utf-8")

    assert config.ignored_dirs() == {"legacy"}
    assert (cfg_dir / "dedup" / "ignored_dirs.yaml").is_file()
    assert not (cfg_dir / "ignored_dirs.yaml").exists()


def test_config_path_points_into_module_dir(cfg_dir):
    paths = {name: config.config_path(name) for name in config.config_files()}

    assert paths["ignored_dirs"] == cfg_dir / "dedup" / "ignored_dirs.yaml"
    assert paths["searchmove_paths"] == cfg_dir / "searchmove" / "searchmove_paths.yaml"
    assert all(path.is_file() for path in paths.values())


def test_module_dir_creates_and_returns_path(cfg_dir):
    scraper_dir = config.module_dir("scraper")

    assert scraper_dir == cfg_dir / "scraper"
    assert scraper_dir.is_dir()


def test_legacy_scraper_files_are_migrated(cfg_dir):
    legacy_dirs = "# Vom Scraper ignorierte Verzeichnisse\n- @eaDir\n"
    legacy_genres = "movie_genres:\n  - drama\n"
    (cfg_dir / "scraper_ignored_dirs.yaml").write_text(legacy_dirs, encoding="utf-8")
    (cfg_dir / "movie_genres.yaml").write_text(legacy_genres, encoding="utf-8")

    scraper_dir = config.module_dir("scraper")

    assert (scraper_dir / "scraper_ignored_dirs.yaml").read_text(encoding="utf-8") == legacy_dirs
    assert (scraper_dir / "movie_genres.yaml").read_text(encoding="utf-8") == legacy_genres
    assert not (cfg_dir / "scraper_ignored_dirs.yaml").exists()
    assert not (cfg_dir / "movie_genres.yaml").exists()


def test_root_addrating_logs_move_into_module_dir(cfg_dir):
    legacy = cfg_dir / "addrating_7.log"
    legacy.write_text("log\n", encoding="utf-8")

    add_rating_dir = config.module_dir("add_rating")

    assert (add_rating_dir / "addrating_7.log").read_text(encoding="utf-8") == "log\n"
    assert not legacy.exists()
