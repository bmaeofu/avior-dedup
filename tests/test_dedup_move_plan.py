"""Focused tests for dedup execute_move_plan using the central move primitive."""

from __future__ import annotations

import os
from collections import Counter
from pathlib import Path

import pytest

from avior_dedup import permissions
from avior_dedup.dedup import planner
from avior_dedup.dedup.models import FileRecord, MoveAction


@pytest.mark.parametrize(
    ("case", "expected"),
    [
        ("success", "DUPLICATE"),
        ("existing", "SKIP_EXISTS"),
        ("race", "SKIP_EXISTS"),
        ("missing", "ERROR_MOVE"),
        ("failed", "ERROR_MOVE"),
        ("blocked_parent", "ERROR_MOVE"),
        ("find", "DUPLICATE"),
    ],
)
def test_execute_move_plan_records_one_outcome(tmp_path: Path, monkeypatch, case, expected) -> None:
    source_root = tmp_path / "src"
    dest_root = tmp_path / "dest"
    source = source_root / "Dir" / "A.mkv"
    dst = dest_root / "Dir" / "A.mkv"
    source.parent.mkdir(parents=True)
    if case != "missing":
        source.write_bytes(b"NEW")
    if case in {"existing", "find"}:
        dst.parent.mkdir(parents=True)
        dst.write_bytes(b"EXISTING")
    elif case == "blocked_parent":
        dest_root.mkdir()
        dst.parent.write_bytes(b"file")
    elif case in {"race", "failed"}:
        kind = "conflict" if case == "race" else "denied\tby\nserver"
        monkeypatch.setattr(planner, "safe_move_file", lambda *args: (False, kind))

    lines: list[str] = []
    counts, sizes = Counter(), Counter()
    heights, height_sizes, matrix = planner.execute_move_plan(
        {str(source): MoveAction(str(dest_root), "DUPLICATE", "A", resolution=2160)},
        str(source_root),
        "f" if case == "find" else "m",
        counts,
        lines.append,
        size_counter=sizes,
        attrs_by_file={str(source): ["MC", "DUPLICATE", "OK", "OK"]},
    )

    size = 0 if case == "missing" else 3
    assert counts == {expected: 1}
    assert sizes == {expected: size}
    assert heights == {expected: {2160: 1}}
    assert height_sizes == {expected: {2160: size}}
    assert matrix["OK"]["OK"] == 1
    assert matrix["2160"]["DUPLICATE"] == int(expected == "DUPLICATE")
    rows = [
        line.split("\t") for line in lines
        if line.startswith(("[DUPLICATE]", "[SKIP_EXISTS]", "[ERROR_MOVE]"))
    ]
    assert len(rows) == 1
    row = rows[0]
    assert row[:3] == [f"[{expected}]", "A", str(source)]
    assert row[4:] == ["2160", "unknown", "ok", "0"]
    assert row[3].startswith(str(dst))
    assert "\n" not in row[3]
    if expected == "ERROR_MOVE":
        assert row[3] != str(dst)
    if case == "failed":
        assert "denied by server" in row[3]
    if case == "success":
        assert dst.read_bytes() == b"NEW"
        assert not source.exists()
    elif case != "missing":
        assert source.read_bytes() == b"NEW"
    if case in {"existing", "find"}:
        assert dst.read_bytes() == b"EXISTING"


def test_execution_continues_after_io_error(tmp_path: Path, monkeypatch) -> None:
    dest = tmp_path / "dest"
    first, second = tmp_path / "A.mkv", tmp_path / "B.mkv"
    first.write_bytes(b"first")
    second.write_bytes(b"second")
    real_move = planner.safe_move_file

    def move(src, dst, log):
        if src == str(first):
            raise PermissionError("denied")
        return real_move(src, dst, log)

    monkeypatch.setattr(planner, "safe_move_file", move)
    counts, sizes = Counter(), Counter()
    lines = []
    planner.execute_move_plan(
        {str(p): MoveAction(str(dest), "DUPLICATE", p.stem) for p in (first, second)},
        str(tmp_path), "m", counts, lines.append, size_counter=sizes,
    )
    assert counts == {"ERROR_MOVE": 1, "DUPLICATE": 1}
    assert sizes == {"ERROR_MOVE": 5, "DUPLICATE": 6}
    assert first.read_bytes() == b"first"
    assert (dest / second.name).read_bytes() == b"second"


def test_execution_cancellation_precedes_move_and_outcome(tmp_path: Path) -> None:
    source = tmp_path / "A.mkv"
    source.write_bytes(b"video")
    dest = tmp_path / "dest"
    lines, counts = [], Counter()

    def cancel(idx, total):
        raise OSError("cancelled")

    with pytest.raises(OSError, match="cancelled"):
        planner.execute_move_plan(
            {str(source): MoveAction(str(dest), "DUPLICATE", "A")},
            str(tmp_path), "m", counts, lines.append, progress_cb=cancel,
        )
    assert not counts and not lines
    assert not dest.exists()
    assert source.read_bytes() == b"video"


def test_execute_move_plan_resolved_source_permissions_use_current_parent(
    tmp_path: Path, monkeypatch
) -> None:
    source_root = tmp_path / "src"
    dest_root = tmp_path / "dest"
    first_parent = source_root / "a" / "First"
    second_parent = source_root / "b" / "Second"
    first_parent.mkdir(parents=True)
    second_parent.mkdir(parents=True)
    first_source = first_parent / "A.mkv"
    first_source.write_bytes(b"first")
    actual_second = second_parent / "A.mkv"
    actual_second.write_bytes(b"second")
    # Differently cased source path; force the case-insensitive resolution
    # even on a case-insensitive filesystem.
    second_source = str(second_parent / "a.mkv")

    real_exists = os.path.exists

    def fake_exists(path):
        if isinstance(path, str) and path == second_source:
            return False
        return real_exists(path)

    monkeypatch.setattr(planner.os.path, "exists", fake_exists)

    permission_calls: list[tuple[str, str]] = []
    monkeypatch.setattr(
        permissions,
        "copy_dir_permissions",
        lambda src, dst: permission_calls.append((src, dst)),
    )
    lines: list[str] = []
    action_counter: Counter = Counter()

    planner.execute_move_plan(
        {
            str(first_source): MoveAction(
                dst_root=str(dest_root), action="DUPLICATE", group_name="first"
            ),
            second_source: MoveAction(
                dst_root=str(dest_root), action="DUPLICATE", group_name="second"
            ),
        },
        source_root=str(source_root),
        mode="m",
        action_counter=action_counter,
        log_fn=lines.append,
    )

    first_dst_dir = str(dest_root / "a" / "First")
    second_dst_dir = str(dest_root / "b" / "Second")
    assert any(line.startswith("[CHECK_RESOLVE]\tsecond\t") for line in lines)
    assert (str(first_parent), first_dst_dir) in permission_calls
    assert (str(second_parent), second_dst_dir) in permission_calls
    assert all(
        not (src.endswith(str(first_parent)) and dst == second_dst_dir)
        for src, dst in permission_calls
    )
    assert not first_source.exists()
    assert not actual_second.exists()
    assert (dest_root / "a" / "First" / "A.mkv").read_bytes() == b"first"
    assert (dest_root / "b" / "Second" / "A.mkv").read_bytes() == b"second"


# ---------------------------------------------------------------------------
# build_move_plan: recording-identity expansion and per-identity analysis
# ---------------------------------------------------------------------------


def _fake_video_md(records_by_path: dict[str, FileRecord]):
    """Return a get_video_md replacement that records its probe calls."""
    calls: list[list[str]] = []

    def fake(file_list, progress_cb=None, log_fn=None, *, probe):
        calls.append(list(file_list))
        if progress_cb is not None:
            for idx, path in enumerate(file_list):
                progress_cb(path, idx + 1)
        return [records_by_path[path] for path in file_list if path in records_by_path]

    return fake, calls


def _run_plan(
    groups: list[list[str]],
    tmp_path: Path,
    monkeypatch,
    records_by_path: dict[str, FileRecord],
    **kwargs,
):
    fake, calls = _fake_video_md(records_by_path)
    monkeypatch.setattr(planner, "get_video_md", fake)
    lines: list[str] = []
    result = planner.build_move_plan(
        groups=groups,
        target_root=str(tmp_path / "target"),
        error_target=str(tmp_path / "error"),
        novideo_target=str(tmp_path / "novideo"),
        max_errors_when_mc=0,
        duptype="exact",
        file_to_groupkey={},
        log_fn=lines.append,
        **kwargs,
    )
    return result, lines, calls


def test_plan_reports_video_formats_without_counting_sidecars(tmp_path: Path, monkeypatch) -> None:
    records = {}
    for stem, height, audio in [("A", 2160, None), ("B", 576, "5.0")]:
        video = tmp_path / f"{stem}.mkv"
        video.write_bytes(b"film")
        video.with_suffix(".nfo").write_bytes(b"nfo")
        records[str(video)] = FileRecord(
            file=str(video), video_exists=True, resolution=height, multichannel=True,
            audio_format=audio, video_duration=60, rec_duration=60,
        )

    result, lines, _ = _run_plan([list(records)], tmp_path, monkeypatch, records)
    moves, counts, sizes, heights, height_sizes, matrix, attrs, errors = result
    assert counts == {"KEEP_MC": 2}
    assert sizes == {"KEEP_MC": 7}
    assert heights == {"KEEP_MC": {2160: 1}}
    assert height_sizes == {"KEEP_MC": {2160: 4}}
    assert matrix["2160"]["KEEP"] == 1
    assert matrix["OK"]["OK"] == 1
    moved_heights, moved_sizes, moved_matrix = planner.execute_move_plan(
        moves, str(tmp_path), "f", counts, lines.append, size_counter=sizes,
        attrs_by_file=attrs, errors_by_file=errors,
    )
    assert counts["DUPLICATE"] == 2 and sizes["DUPLICATE"] == 7
    assert moved_heights == {"DUPLICATE": {576: 1}}
    assert moved_sizes == {"DUPLICATE": {576: 4}}
    assert moved_matrix["576"]["5.0"] == 1
    for line in lines:
        if line.startswith("[KEEP_MC]"):
            assert line.split("\t")[4:] == ["2160", "unknown", "ok", "0"]
        elif line.startswith("[DUPLICATE]"):
            assert line.split("\t")[4:] == ["576", "5.0", "ok", "0"]


def test_build_move_plan_expands_identity_once_and_skips_unrecognized(
    tmp_path: Path, monkeypatch
) -> None:
    rec_dir = tmp_path / "Rec"
    rec_dir.mkdir()
    recognized = [
        "Film.mkv",
        "Film.log",
        "Film.mkv.log",
        "Film.mkv.INFO.log",
        "Film.batch.log",
        "Film.nfo",
        "Film.plot.txt",
        "Film.srt",
        "Film-poster.jpg",
    ]
    for name in recognized:
        (rec_dir / name).write_bytes(b"x")
    # Unrecognized suffix and a different recording must never become targets.
    (rec_dir / "Film.xyz").write_bytes(b"x")
    (rec_dir / "Other.mkv").write_bytes(b"x")

    seed = str(rec_dir / "Film.log")
    result, lines, calls = _run_plan(
        [[seed]], tmp_path, monkeypatch, {seed: FileRecord(file=seed, video_exists=True, resolution=1080)}
    )
    files_to_move, action_counter = result[0], result[1]

    # One analysis for the one recording, using the plain log seed.
    assert calls == [[seed]]
    assert files_to_move == {}
    keep_srcs = [line.split("\t")[2] for line in lines if line.startswith("[KEEP]\t")]
    assert sorted(os.path.basename(p) for p in keep_srcs) == sorted(recognized)
    assert action_counter["KEEP"] == len(recognized)
    assert all("Film.xyz" not in line and "Other.mkv" not in line for line in lines)
    assert all("Film.xyz" not in p and "Other.mkv" not in p for p in files_to_move)


def test_build_move_plan_probes_one_seed_per_recording(tmp_path: Path, monkeypatch) -> None:
    dir_a = tmp_path / "A"
    dir_b = tmp_path / "B"
    dir_a.mkdir()
    dir_b.mkdir()
    for name in ("Film.log", "Film.mkv", "Film.nfo"):
        (dir_a / name).write_bytes(b"a")
    for name in ("Film.mkv.log", "Film.mkv", "Film.srt"):
        (dir_b / name).write_bytes(b"b")

    seed_a = str(dir_a / "Film.log")
    seed_b = str(dir_b / "Film.mkv.log")
    records = {
        seed_a: FileRecord(file=seed_a, video_exists=True, resolution=720, multichannel=False),
        seed_b: FileRecord(file=seed_b, video_exists=True, resolution=1080, multichannel=True),
    }
    # The group deliberately contains sidecars, not just seeds.
    group = [
        seed_a,
        str(dir_a / "Film.mkv"),
        str(dir_a / "Film.nfo"),
        seed_b,
        str(dir_b / "Film.srt"),
    ]
    probe_events: list[tuple[str, int, int]] = []
    result, lines, calls = _run_plan(
        [group],
        tmp_path,
        monkeypatch,
        records,
        probe_progress_cb=lambda path, idx, total: probe_events.append((path, idx, total)),
    )
    files_to_move = result[0]

    # One bulk analysis with exactly one seed per recording identity.
    assert calls == [[seed_a, seed_b]]
    assert [total for _, _, total in probe_events] == [2, 2]
    # The multichannel 1080 recording is kept; the whole other set moves.
    keep_srcs = {line.split("\t")[2] for line in lines if line.startswith("[KEEP_MC]\t")}
    assert keep_srcs == {
        str(dir_b / "Film.mkv"),
        str(dir_b / "Film.mkv.log"),
        str(dir_b / "Film.srt"),
    }
    assert set(files_to_move) == {
        str(dir_a / "Film.log"),
        str(dir_a / "Film.mkv"),
        str(dir_a / "Film.nfo"),
    }
    assert all(move.action == "DUPLICATE" for move in files_to_move.values())
    assert all(move.resolution == 720 for move in files_to_move.values())


def test_build_move_plan_never_borrows_other_directory_record(
    tmp_path: Path, monkeypatch
) -> None:
    dir_a = tmp_path / "A"
    dir_b = tmp_path / "B"
    dir_a.mkdir()
    dir_b.mkdir()
    (dir_a / "Film.log").write_bytes(b"a")
    (dir_a / "Film.mkv").write_bytes(b"a")
    (dir_b / "Film.mkv").write_bytes(b"b")  # no log in B

    seed_a = str(dir_a / "Film.log")
    seed_b = str(dir_b / "Film.mkv")
    records = {
        seed_a: FileRecord(file=seed_a, video_exists=True, resolution=1080),
        seed_b: FileRecord(file=seed_b, video_exists=True, resolution=None, multichannel=False),
    }
    result, lines, calls = _run_plan([[seed_a, seed_b]], tmp_path, monkeypatch, records)
    files_to_move = result[0]

    assert calls == [[seed_a, seed_b]]
    move_b = files_to_move[str(dir_b / "Film.mkv")]
    assert move_b.action == "DUPLICATE"
    # B's own record: no resolution inherited from A's 1080 recording.
    assert move_b.resolution is None
    assert str(dir_a / "Film.mkv") not in files_to_move
    assert str(dir_a / "Film.log") not in files_to_move


def test_build_move_plan_missing_record_stops_before_moves(
    tmp_path: Path, monkeypatch
) -> None:
    dir_a = tmp_path / "A"
    dir_b = tmp_path / "B"
    dir_a.mkdir()
    dir_b.mkdir()
    for d in (dir_a, dir_b):
        (d / "Film.log").write_bytes(b"x")
        (d / "Film.mkv").write_bytes(b"x")

    seed_a = str(dir_a / "Film.log")
    seed_b = str(dir_b / "Film.log")
    # The bulk probe returns no record for B's seed.
    records = {seed_a: FileRecord(file=seed_a, video_exists=True)}

    fake, calls = _fake_video_md(records)
    monkeypatch.setattr(planner, "get_video_md", fake)

    with pytest.raises(RuntimeError):
        planner.build_move_plan(
            groups=[[seed_a, seed_b]],
            target_root=str(tmp_path / "target"),
            error_target=str(tmp_path / "error"),
            novideo_target=str(tmp_path / "novideo"),
            max_errors_when_mc=0,
            duptype="exact",
            file_to_groupkey={},
            log_fn=lambda msg: None,
        )


def test_build_move_plan_preserves_explicit_no_video(tmp_path: Path, monkeypatch) -> None:
    dir_a = tmp_path / "A"
    dir_b = tmp_path / "B"
    dir_a.mkdir()
    dir_b.mkdir()
    (dir_a / "Film.log").write_bytes(b"a")
    (dir_a / "Film.mkv").write_bytes(b"a")
    # B has sidecars only: its recording explicitly has no video.
    (dir_b / "Film.log").write_bytes(b"b")
    (dir_b / "Film.nfo").write_bytes(b"b")

    seed_a = str(dir_a / "Film.log")
    seed_b = str(dir_b / "Film.log")
    records = {
        seed_a: FileRecord(file=seed_a, video_exists=True, resolution=720, multichannel=False),
        seed_b: FileRecord(file=seed_b, video_exists=False),
    }
    result, lines, calls = _run_plan([[seed_a, seed_b]], tmp_path, monkeypatch, records)
    files_to_move = result[0]

    assert set(files_to_move) == {str(dir_b / "Film.log"), str(dir_b / "Film.nfo")}
    assert all(move.action == "NO_VIDEO" for move in files_to_move.values())
    assert all(move.dst_root == str(tmp_path / "novideo") for move in files_to_move.values())
    assert not any(str(dir_a) in p for p in files_to_move)


def test_build_move_plan_keeps_groups_independent(tmp_path: Path, monkeypatch) -> None:
    # Two groups whose recordings share one display name must not be merged:
    # each group keeps one recording of its own.
    dirs = {}
    for name, resolution in (("A1", 1080), ("B1", 720), ("A2", 1080), ("B2", 720)):
        d = tmp_path / name
        d.mkdir()
        (d / "Film.log").write_bytes(b"x")
        (d / "Film.mkv").write_bytes(b"x")
        dirs[name] = d

    records = {}
    for name, resolution in (("A1", 1080), ("B1", 720), ("A2", 1080), ("B2", 720)):
        seed = str(dirs[name] / "Film.log")
        records[seed] = FileRecord(file=seed, video_exists=True, resolution=resolution, multichannel=False)

    groups = [
        [str(dirs["A1"] / "Film.log"), str(dirs["B1"] / "Film.log")],
        [str(dirs["A2"] / "Film.log"), str(dirs["B2"] / "Film.log")],
    ]
    result, lines, calls = _run_plan(groups, tmp_path, monkeypatch, records)
    files_to_move, action_counter = result[0], result[1]

    keep_dirs = {
        os.path.dirname(line.split("\t")[2]) for line in lines if line.startswith("[KEEP]\t")
    }
    assert keep_dirs == {str(dirs["A1"]), str(dirs["A2"])}
    move_dirs = {os.path.dirname(p) for p in files_to_move}
    assert move_dirs == {str(dirs["B1"]), str(dirs["B2"])}
    assert action_counter["KEEP"] == 4
    assert all(move.action == "DUPLICATE" for move in files_to_move.values())


def test_build_move_plan_propagates_probe_cancellation(tmp_path: Path, monkeypatch) -> None:
    rec_dir = tmp_path / "Rec"
    rec_dir.mkdir()
    (rec_dir / "Film.log").write_bytes(b"x")
    (rec_dir / "Film.mkv").write_bytes(b"x")
    seed = str(rec_dir / "Film.log")
    records = {seed: FileRecord(file=seed, video_exists=True)}

    class _Cancelled(Exception):
        pass

    def cancelling_probe_cb(path: str, idx: int, total: int) -> None:
        raise _Cancelled

    fake, _ = _fake_video_md(records)
    monkeypatch.setattr(planner, "get_video_md", fake)

    with pytest.raises(_Cancelled):
        planner.build_move_plan(
            groups=[[seed]],
            target_root=str(tmp_path / "target"),
            error_target=str(tmp_path / "error"),
            novideo_target=str(tmp_path / "novideo"),
            max_errors_when_mc=0,
            duptype="exact",
            file_to_groupkey={},
            log_fn=lambda msg: None,
            probe_progress_cb=cancelling_probe_cb,
        )
