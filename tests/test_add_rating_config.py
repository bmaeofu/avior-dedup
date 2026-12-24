"""Tests for AddRatingConfig and the CLI flag surface."""

from __future__ import annotations

import pytest

from avior_dedup.add_rating.cli import build_parser
from avior_dedup.add_rating.config import AddRatingConfig


def test_defaults_map_to_run_config():
    cfg = AddRatingConfig()
    run_cfg = cfg.to_run_config()

    assert run_cfg.low_score_threshold == 12.0
    assert run_cfg.year_diff_threshold == 3
    assert run_cfg.plot_min_words == 10
    assert run_cfg.plot_llm_threshold == 0.80
    assert run_cfg.llm_candidate_min_score == 3.0
    assert run_cfg.remove_ratings is False
    assert run_cfg.nfostatus_reset is False
    assert run_cfg.remove_orphan_md is False
    assert run_cfg.recursive is False


def test_explicit_flags_map_to_run_config():
    cfg = AddRatingConfig(
        recursive=True,
        remove_ratings=True,
        enable_rescraping=True,
        multilevel_query=True,
        max_days=7,
        plot_llm_threshold=0.75,
    )
    run_cfg = cfg.to_run_config()

    assert run_cfg.recursive is True
    assert run_cfg.remove_ratings is True
    assert run_cfg.enable_rescraping is True
    assert run_cfg.multilevel_query is True
    assert run_cfg.max_days == 7
    assert run_cfg.plot_llm_threshold == 0.75


@pytest.mark.parametrize(
    "flag",
    ["--create-missing-nfo", "--create-missing-nfo-skip-series"],
)
def test_parser_rejects_legacy_creation_flags(flag):
    with pytest.raises(SystemExit):
        build_parser().parse_args([flag])


def test_plot_llm_threshold_defaults_to_0_80():
    args = build_parser().parse_args([])
    assert args.plot_llm_threshold == 0.80
