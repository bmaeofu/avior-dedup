from __future__ import annotations

from pathlib import Path

from avior_dedup.dedup.scanner import find_duplicates, recording_key


def test_recording_key_is_directory_and_exact_stem(tmp_path: Path) -> None:
    a = tmp_path / "a"
    b = tmp_path / "b"
    a.mkdir()
    b.mkdir()

    assert recording_key(str(a / "Film.log")) == (str(a), "Film")
    assert recording_key(str(a / "Film.mkv.log")) == (str(a), "Film")
    assert recording_key(str(b / "Film.log")) == (str(b), "Film")
    assert recording_key(str(a / "Film.log")) != recording_key(str(b / "Film.log"))
    assert recording_key(str(a / "Other.log")) == (str(a), "Other")


def _recording(tmp_path: Path, folder: str, *, plain_log=True, compound_log=False,
               video=True, extra=()) -> Path:
    d = tmp_path / folder
    d.mkdir(parents=True, exist_ok=True)
    if plain_log:
        (d / "Film.log").write_text("15:00:02 Start\n", encoding="utf-8")
    if compound_log:
        (d / "Film.mkv.log").write_text("15:00:02 Start\n", encoding="utf-8")
    if video:
        (d / "Film.mkv").write_bytes(b"video")
    for name in extra:
        (d / name).write_text("x", encoding="utf-8")
    return d


def test_case_duplicate_detection_uses_unicode_casefold(tmp_path: Path) -> None:
    """Case-insensitive matching should treat STRASSE and Straße as equal."""
    d1 = tmp_path / "a"
    d2 = tmp_path / "b"
    d1.mkdir()
    d2.mkdir()

    (d1 / "Der Weg in die Straße.nfo").write_text("", encoding="utf-8")
    (d2 / "Der Weg in die STRASSE.nfo").write_text("", encoding="utf-8")

    groups, _ = find_duplicates(str(tmp_path), "case", False, [])

    assert len(groups) == 1
    assert len(groups[0]) == 2


def test_semantic_duplicate_detection_matches_simple_case_difference(tmp_path: Path) -> None:
    """Semantic matching should group plain case differences reliably."""
    d1 = tmp_path / "a"
    d2 = tmp_path / "b"
    d1.mkdir()
    d2.mkdir()

    (d1 / "Aus lauter Liebe zu Dir.nfo").write_text("", encoding="utf-8")
    (d2 / "Aus lauter Liebe zu dir.nfo").write_text("", encoding="utf-8")

    groups, _ = find_duplicates(str(tmp_path), "semantic", False, [])

    assert len(groups) == 1
    assert len(groups[0]) == 2


def test_group_holds_one_seed_per_recording_preferring_plain_log(tmp_path: Path) -> None:
    _recording(tmp_path, "a", extra=("Film.srt", "Film.batch.log"))
    _recording(tmp_path, "b", compound_log=True, plain_log=False, extra=("Film.nfo",))

    groups, file_to_groupkey = find_duplicates(str(tmp_path), "semantic", False, [])

    assert len(groups) == 1
    assert groups[0] == [str(tmp_path / "a" / "Film.log"), str(tmp_path / "b" / "Film.mkv.log")]
    # Every scanned path of both recordings is still mapped.
    for folder in ("a", "b"):
        for p in (tmp_path / folder).iterdir():
            assert str(p) in file_to_groupkey
    # Both recordings are separate identities with the same exact stem.
    assert file_to_groupkey[str(tmp_path / "a" / "Film.log")].exact == "Film"
    assert file_to_groupkey[str(tmp_path / "b" / "Film.mkv.log")].exact == "Film"


def test_seed_falls_back_to_video_then_remaining_file(tmp_path: Path) -> None:
    # No logs at all: the video is the seed.
    _recording(tmp_path, "a", plain_log=False, compound_log=False)
    groups, _ = find_duplicates(str(tmp_path), "semantic", False, [])
    assert groups == []  # A single recording cannot be a duplicate.

    # Only sidecar files: any remaining file seeds the recording.
    _recording(tmp_path, "b", plain_log=False, compound_log=False, video=False,
               extra=("Film.nfo", "Film.txt"))
    groups, _ = find_duplicates(str(tmp_path), "semantic", False, [])
    assert len(groups) == 1
    assert groups[0] == [
        str(tmp_path / "a" / "Film.mkv"),
        str(tmp_path / "b" / "Film.nfo"),
    ]


def test_plain_log_in_one_folder_keeps_other_folders_compound_log(tmp_path: Path) -> None:
    # Regression: the plain log in folder a must not drop the compound log of
    # the same-named recording in folder b from the file set.
    _recording(tmp_path, "a", extra=("Film.nfo",))
    _recording(tmp_path, "b", plain_log=False, compound_log=True, extra=("Film.nfo",))

    groups, file_to_groupkey = find_duplicates(
        str(tmp_path), "semantic", False, [], require_identical_nfo_year=True
    )

    assert len(groups) == 1
    assert {Path(fp).parent.name for fp in groups[0]} == {"a", "b"}
    assert str(tmp_path / "b" / "Film.mkv.log") in file_to_groupkey
    assert str(tmp_path / "b" / "Film.nfo") in file_to_groupkey


def test_union_find_merges_overlapping_exact_and_case_candidates(tmp_path: Path) -> None:
    # 'Film.log' exists in a and b (exact), 'film.log' in c (case-only with b).
    _recording(tmp_path, "a")
    _recording(tmp_path, "b")
    (tmp_path / "c").mkdir()
    (tmp_path / "c" / "film.log").write_text("15:00:02 Start\n", encoding="utf-8")

    groups = find_duplicates(str(tmp_path), "both", False, [])[0]

    # One merged component across the three recordings, not two groups.
    assert len(groups) == 1
    assert {Path(fp).name for fp in groups[0]} == {"Film.log", "film.log"}
    assert {Path(fp).parent.name for fp in groups[0]} == {"a", "b", "c"}


def test_same_named_recordings_with_different_audio_layouts_both_survive(tmp_path: Path) -> None:
    # 5.0 in a (plain log) and 5.1 in b (compound log only): both recordings
    # stay separate identities and contribute one seed each.
    a = _recording(tmp_path, "a")
    b = _recording(tmp_path, "b", plain_log=False, compound_log=True)
    (a / "Film.log").write_text(
        "15:00:02 Start\n15:00:04 Audio: AC3 Audio 5.0 / 448 kbps\n", encoding="utf-8"
    )
    (b / "Film.mkv.log").write_text(
        "15:00:02 Start\n15:00:04 Audio: AC3 Audio 5.1 / 448 kbps\n", encoding="utf-8"
    )

    groups, _ = find_duplicates(str(tmp_path), "semantic", False, [])

    assert len(groups) == 1
    assert groups[0] == [str(a / "Film.log"), str(b / "Film.mkv.log")]


def test_unknown_suffix_never_becomes_a_move_seed(tmp_path):
    for folder in ("a", "b"):
        _recording(tmp_path, folder, plain_log=False, video=False, extra=("Film.private",))
    groups, keys = find_duplicates(str(tmp_path), "all", False, [])
    assert not groups
    assert set(keys) == {str(tmp_path / folder / "Film.private") for folder in ("a", "b")}
