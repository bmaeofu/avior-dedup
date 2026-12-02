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
    assert (cfg_dir / "dedup" / "suffixes.yaml").is_file()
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
