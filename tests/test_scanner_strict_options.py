"""Tests for the strict duplicate-grouping options (txt year, video duration)."""

from __future__ import annotations

from itertools import permutations
from pathlib import Path

import pytest

from avior_dedup.dedup import scanner
from avior_dedup.dedup.scanner import _cluster_by_duration, find_duplicates


def _base(path: Path, name: str, txt_year: int | None = None, nfo_year: int | None = None) -> None:
    Path(path, name + ".log").write_text("x", encoding="utf-8")
    if txt_year is not None:
        Path(path, name + ".txt").write_text(
            f"Info=Spielfilm Deutschland {txt_year}\n", encoding="utf-8"
        )
    if nfo_year is not None:
        Path(path, name + ".nfo").write_text(
            f"<movie><year>{nfo_year}</year></movie>", encoding="utf-8"
        )


def test_nfo_year_missing_on_both_sides_still_groups(tmp_path):
    _base(tmp_path, "Film (2019)")
    _base(tmp_path, "Film")
    assert len(_groups(tmp_path, require_identical_nfo_year=True)) == 1

def test_nfo_year_known_and_missing_stay_separate(tmp_path):
    _base(tmp_path, "Film (2019)", nfo_year=2019)
    _base(tmp_path, "Film")
    assert _groups(tmp_path, require_identical_nfo_year=True) == []


def _groups(path: Path, **opts) -> list:
    groups, _ = find_duplicates(
        str(path),
        duptype="semantic",
        remove_episode_nos=False,
        remove_non_episode_parens=True,
        semantic_prefixes=[],
        **opts,
    )
    return groups


# ---------------------------------------------------------------------------
# _cluster_by_duration
# ---------------------------------------------------------------------------

def test_cluster_within_tolerance():
    clusters = _cluster_by_duration([("/a", 100.0), ("/b", 103.0), ("/c", 105.0)], 0.05)
    assert len(clusters) == 1
    assert sorted(clusters[0]) == ["/a", "/b", "/c"]


def test_cluster_outside_tolerance_splits():
    clusters = _cluster_by_duration([("/a", 100.0), ("/b", 103.0), ("/d", 200.0)], 0.05)
    assert len(clusters) == 2
    assert sorted(clusters[0]) == ["/a", "/b"]
    assert clusters[1] == ["/d"]


def test_cluster_drops_missing_duration():
    clusters = _cluster_by_duration([("/a", 100.0), ("/b", None), ("/c", 103.0)], 0.05)
    assert len(clusters) == 1
    assert sorted(clusters[0]) == ["/a", "/c"]


# ---------------------------------------------------------------------------
# require_identical_txt_year
# ---------------------------------------------------------------------------

def test_txt_year_different_not_duplicates(tmp_path):
    _base(tmp_path, "Film (2019)", txt_year=2019)
    _base(tmp_path, "Film", txt_year=2020)
    assert _groups(tmp_path, require_identical_txt_year=True) == []


def test_txt_year_identical_groups(tmp_path):
    _base(tmp_path, "Film (2019)", txt_year=2019)
    _base(tmp_path, "Film", txt_year=2019)
    assert len(_groups(tmp_path, require_identical_txt_year=True)) == 1


def test_txt_year_missing_on_both_sides_still_groups(tmp_path):
    _base(tmp_path, "Film (2019)")
    _base(tmp_path, "Film")
    assert len(_groups(tmp_path, require_identical_txt_year=True)) == 1


def test_txt_year_known_and_missing_stay_separate(tmp_path):
    _base(tmp_path, "Film (2019)", txt_year=2019)
    _base(tmp_path, "Film")
    assert _groups(tmp_path, require_identical_txt_year=True) == []


# ---------------------------------------------------------------------------
# require_videoduration_match
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("duration, expected_groups", [(3700.0, 1), (5000.0, 0)])
def test_videoduration_match_uses_actual_video_names(tmp_path, duration, expected_groups):
    durations = {
        str(tmp_path / "Film (2019).MkV"): 3600.0,
        str(tmp_path / "Film.MKV"): duration,
    }
    for path in durations:
        _base(tmp_path, Path(path).stem)
        Path(path).touch()
    groups = _groups(
        tmp_path, require_videoduration_match=True,
        probe=lambda path: (durations[path], None, None),
    )
    assert len(groups) == expected_groups


# ---------------------------------------------------------------------------
# Probe progress forwarding (ffprobe phase during planning)
# ---------------------------------------------------------------------------

def test_build_move_plan_reports_probe_progress(tmp_path, monkeypatch):
    from avior_dedup.dedup import planner
    monkeypatch.setattr(scanner.config, "log_include_terms", lambda: [])

    log = tmp_path / "Film.log"
    log.write_text("x", encoding="utf-8")
    calls: list[tuple[str, int, int]] = []

    planner.build_move_plan(
        groups=[[str(log)]],
        target_root=str(tmp_path),
        error_target=str(tmp_path),
        novideo_target=str(tmp_path),
        max_errors_when_mc=0,
        duptype="semantic",
        file_to_groupkey={},
        log_fn=lambda msg: None,
        probe_progress_cb=lambda path, current, total: calls.append((path, current, total)),
    )

    assert calls, "probe progress callback was not invoked"
    assert calls[-1][1] == calls[-1][2] == 1


# ---------------------------------------------------------------------------
# Parallel probing: order preserved, progress reported for every file
# ---------------------------------------------------------------------------

def test_get_video_md_parallel_preserves_order_and_reports(tmp_path, monkeypatch):
    monkeypatch.setattr(scanner.config, "log_include_terms", lambda: [])

    files = []
    for i in range(25):
        base = tmp_path / f"Film {i:02d}"
        (tmp_path / f"Film {i:02d}.log").write_text("1\n2\n", encoding="utf-8")
        base.with_suffix(".mkv").write_bytes(b"x")
        files.append(str(base.with_suffix(".mkv")))

    seen: list[str] = []
    records = scanner.get_video_md(
        files, progress_cb=lambda path, idx: seen.append(path),
        probe=lambda path: (100.0, None, None),
    )

    # Order must match the input list exactly.
    assert [r.file for r in records] == files
    # Every file reported exactly once.
    assert len(seen) == len(files)
    assert set(seen) == set(files)


# ---------------------------------------------------------------------------
# discard_groups_with_distinct_episodes
# ---------------------------------------------------------------------------

def _groups_ep(path: Path, remove_episode_nos: bool = True, **opts) -> list:
    groups, _ = find_duplicates(
        str(path),
        duptype="semantic",
        remove_episode_nos=remove_episode_nos,
        remove_non_episode_parens=True,
        semantic_prefixes=[],
        **opts,
    )
    return groups


def _pair(tmp_path, stem, title, info=""):
    Path(tmp_path, stem + ".log").write_text("x", encoding="utf-8")
    Path(tmp_path, stem + ".txt").write_text(
        f"Title={title}\nInfo={info}\n", encoding="utf-8"
    )


def test_distinct_episodes_discarded(tmp_path):
    _pair(tmp_path, "Raumpatrouille (1_7) - Orion", "Raumpatrouille (1/7)", "Orion")
    _pair(tmp_path, "Raumpatrouille (2_7) - Orion", "Raumpatrouille (2/7)", "Orion")
    groups = _groups_ep(tmp_path, discard_groups_with_distinct_episodes=True)
    assert groups == []


def test_distinct_episodes_in_info_are_discarded(tmp_path):
    _pair(tmp_path, "Documentary (1_3) - Shared title", "Documentary", "Shared title (1/3)")
    _pair(tmp_path, "Documentary (2_3) - Shared title", "Documentary", "Shared title (2/3)")
    assert _groups_ep(tmp_path, discard_groups_with_distinct_episodes=True) == []


def test_same_episode_different_numbering_kept(tmp_path):
    _pair(tmp_path, "Poirot (8_71) - Kidnapper", "Poirot (8/71)", "Kidnapper")
    _pair(tmp_path, "Poirot (S01_E08) - Kidnapper", "Poirot (S01/E08)", "Kidnapper")
    groups = _groups_ep(tmp_path, discard_groups_with_distinct_episodes=True)
    assert len(groups) == 1


def test_option_is_noop_without_remove_episode_nos(tmp_path):
    _pair(tmp_path, "Raumpatrouille (1_7) - Orion", "Raumpatrouille (1/7)", "Orion")
    _pair(tmp_path, "Raumpatrouille (2_7) - Orion", "Raumpatrouille (2/7)", "Orion")
    # Without stripping the numbers keep the names apart -> no group either way.
    assert _groups_ep(tmp_path, remove_episode_nos=False, discard_groups_with_distinct_episodes=True) == []


def test_distinct_episode_option_keeps_unknown_episode_metadata(tmp_path):
    for stem in ("Mystery Show (1) - Episode", "Mystery Show (2) - Episode"):
        Path(tmp_path, stem + ".log").write_text("x", encoding="utf-8")
    assert len(_groups_ep(tmp_path, discard_groups_with_distinct_episodes=True)) == 1


def test_distinct_episode_option_does_not_bypass_series_keep_keywords(tmp_path):
    # 'raumpatrouille' is in series_keep_episode_nos, so same-episode files
    # remain separate instead of being normalized into a candidate group.
    _pair(tmp_path, "Raumpatrouille (1_7) - Orion", "Raumpatrouille (1/7)", "Orion")
    _pair(tmp_path, "Raumpatrouille (S01_E01) - Orion", "Raumpatrouille (S01/E01)", "Orion")
    assert _groups_ep(tmp_path, discard_groups_with_distinct_episodes=True) == []


def test_episode_id_helpers():
    from avior_dedup.dedup.scanner import _episode_ids_consistent

    assert _episode_ids_consistent([(None, 1), (None, 2)]) is False
    assert _episode_ids_consistent([(None, 8), (1, 8)]) is True
    assert _episode_ids_consistent([(1, 10), (2, 12)]) is False
    assert _episode_ids_consistent([(1, 10), (2, 10)]) is False
    assert _episode_ids_consistent([(None, 3), None]) is True
    assert _episode_ids_consistent([None, None]) is True


@pytest.mark.parametrize("ids", permutations([(None, 1), (1, 1), (2, 1)]))
def test_conflicting_seasons_fail_in_every_order(ids):
    from avior_dedup.dedup.scanner import _episode_ids_consistent

    # Two known seasons for the same episode are ambiguous regardless of order;
    # the unknown season next to them does not resolve the conflict.
    assert _episode_ids_consistent(ids) is False


def test_unknown_season_beside_single_known_season_is_not_a_conflict():
    from avior_dedup.dedup.scanner import _episode_ids_consistent

    assert _episode_ids_consistent([(None, 1), (1, 1)]) is True
    assert _episode_ids_consistent([(1, 1), (2, 1), (None, 1)]) is False


def test_distinct_seasons_same_episode_discarded_at_scanner_level(tmp_path):
    _pair(tmp_path, "Ambiguous Show (1_5) - X", "Ambiguous Show (S01/E05)", "X")
    _pair(tmp_path, "Ambiguous Show (2_5) - X", "Ambiguous Show (S02/E05)", "X")
    groups = _groups_ep(tmp_path, discard_groups_with_distinct_episodes=True)
    assert groups == []


# ---------------------------------------------------------------------------
# Recording identity: strict boundaries in every mode
# ---------------------------------------------------------------------------

def _four_folders(tmp_path, *, nfo=True, txt=True, years=(1990, 1990, 2020, 2020)):
    source = tmp_path / "source"
    for folder, year in zip("ABCD", years):
        d = source / folder
        d.mkdir(parents=True)
        (d / "Film.log").write_text("15:00:02 Start\n", encoding="utf-8")
        (d / "Film.mkv").write_bytes(b"video")
        if txt:
            (d / "Film.txt").write_text(
                f"Info=Spielfilm Deutschland {year}\n", encoding="utf-8"
            )
        if nfo:
            (d / "Film.nfo").write_text(
                f"<movie><year>{year}</year></movie>", encoding="utf-8"
            )
    return source


def _find_mode(path, mode, **opts):
    return scanner.find_duplicates(
        str(path),
        duptype=mode,
        remove_episode_nos=False,
        remove_non_episode_parens=True,
        semantic_prefixes=[],
        **opts,
    )[0]


@pytest.mark.parametrize("mode", ["exact", "case", "both", "semantic", "all"])
def test_strict_nfo_year_partitions_in_every_mode(tmp_path, mode):
    source = _four_folders(tmp_path)
    groups = _find_mode(source, mode, require_identical_nfo_year=True)
    # Two year partitions, one seed per recording, all four siblings recorded.
    assert len(groups) == 2
    assert all(len(g) == 2 for g in groups)
    seeds_by_group = [[Path(fp).parent.name for fp in g] for g in groups]
    assert seeds_by_group == [["A", "B"], ["C", "D"]]
    assert all(Path(fp).name == "Film.log" for g in groups for fp in g)


@pytest.mark.parametrize("mode", ["exact", "case", "both", "semantic", "all"])
def test_no_strict_options_single_group_in_every_mode(tmp_path, mode):
    source = _four_folders(tmp_path)
    groups = _find_mode(source, mode)
    assert len(groups) == 1
    assert len(groups[0]) == 4
    assert {Path(fp).parent.name for fp in groups[0]} == set("ABCD")


@pytest.mark.parametrize("mode", ["exact", "case", "both", "semantic", "all"])
def test_strict_txt_year_partitions_in_every_mode(tmp_path, mode):
    source = _four_folders(tmp_path, nfo=False)
    groups = _find_mode(source, mode, require_identical_txt_year=True)
    assert len(groups) == 2
    assert all(len(g) == 2 for g in groups)
    assert [[Path(fp).parent.name for fp in g] for g in groups] == [["A", "B"], ["C", "D"]]


def test_strict_year_with_missing_metadata_never_pairs(tmp_path):
    source = _four_folders(tmp_path, nfo=False, txt=False)
    # Without any year metadata all recordings fall into the None bucket and group.
    groups = _find_mode(source, "semantic", require_identical_nfo_year=True)
    assert len(groups) == 1
    assert {Path(fp).parent.name for fp in groups[0]} == set("ABCD")
    # A known year next to a missing one never pairs.
    (source / "A" / "Film.nfo").write_text(
        "<movie><year>1990</year></movie>", encoding="utf-8"
    )
    groups = _find_mode(source, "semantic", require_identical_nfo_year=True)
    assert len(groups) == 1
    assert {Path(fp).parent.name for fp in groups[0]} == {"B", "C", "D"}


def test_duration_clusters_within_year_partitions(tmp_path):
    source = _four_folders(tmp_path)
    durations = {"A": 100.0, "B": 105.0, "C": 200.0, "D": 210.0}
    groups = _find_mode(
        source, "semantic",
        require_identical_nfo_year=True, require_videoduration_match=True,
        probe=lambda path: (durations[Path(path).parent.name], None, None),
    )
    # No cross-partition actions: exactly one cluster per year.
    assert len(groups) == 2
    assert [[Path(fp).parent.name for fp in g] for g in groups] == [["A", "B"], ["C", "D"]]


def test_duration_match_groups_and_splits(tmp_path):
    source = _four_folders(tmp_path, years=(1990, 1990, 1990, 1990))
    durations = {"A": 100.0, "B": 105.0, "C": 200.0, "D": 210.0}
    groups = _find_mode(
        source, "semantic", require_videoduration_match=True,
        probe=lambda path: (durations[Path(path).parent.name], None, None),
    )
    assert sorted(sorted(Path(fp).parent.name for fp in g) for g in groups) == [["A", "B"], ["C", "D"]]


@pytest.mark.parametrize("other_duration", [106.0, None])
def test_duration_mismatch_or_missing_prevents_pairing(tmp_path, other_duration):
    source = _four_folders(tmp_path, years=(1990, 1990, 1990, 1990))
    values = {"A": 100.0, "B": other_duration}
    groups = _find_mode(
        source, "semantic", require_videoduration_match=True,
        probe=lambda path: (values.get(Path(path).parent.name), None, None),
    )
    assert groups == []


def test_duration_probed_once_per_recording_per_component(tmp_path):
    source = _four_folders(tmp_path, years=(1990, 1990, 1990, 1990))
    # Extra sidecars per recording must not multiply the probe calls.
    for folder in "ABCD":
        (source / folder / "Film.srt").write_text("", encoding="utf-8")
        (source / folder / "Film.batch.log").write_text("x", encoding="utf-8")
    calls: list[str] = []

    def probe(path):
        calls.append(path)
        return 100.0, None, None

    groups = _find_mode(source, "semantic", require_videoduration_match=True, probe=probe)
    assert len(groups) == 1
    assert sorted(calls) == [str(source / folder / "Film.mkv") for folder in "ABCD"]


def test_batch_and_info_logs_do_not_define_a_recording_for_strict_discovery(tmp_path):
    d1 = tmp_path / "a"
    d2 = tmp_path / "b"
    d1.mkdir()
    d2.mkdir()
    (d1 / "Film.batch.log").write_text("x", encoding="utf-8")
    (d2 / "Film.mkv.INFO.log").write_text("x", encoding="utf-8")
    assert _find_mode(tmp_path, "semantic", require_identical_nfo_year=True) == []
    # Without strict options the normalized names still group.
    assert len(_find_mode(tmp_path, "semantic")) == 1
