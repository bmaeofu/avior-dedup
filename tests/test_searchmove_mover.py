from __future__ import annotations

import shutil
from pathlib import Path
from unittest.mock import Mock

import pytest

from avior_dedup.searchmove import mover
from avior_dedup.searchmove.models import ActivityMode


def test_find_related_files_reuses_directory_cache(monkeypatch, tmp_path: Path):
    directory = tmp_path
    (directory / "Movie.nfo").write_text("", encoding="utf-8")
    (directory / "Movie.mkv").write_text("", encoding="utf-8")
    (directory / "Movie.plot.txt").write_text("", encoding="utf-8")

    files = mover.JobFiles()
    local_os = Mock(wraps=mover.os)
    monkeypatch.setattr(mover, "os", local_os)

    first = mover.find_related_files(str(directory / "Movie.nfo"), files=files)
    second = mover.find_related_files(str(directory / "Movie.plot.txt"), files=files)

    assert local_os.scandir.call_count == 1
    assert any(Path(path).name == "Movie.mkv" for path in first)
    assert any(Path(path).name == "Movie.nfo" for path in second)


def test_standalone_actions_use_current_siblings(tmp_path: Path):
    matched = tmp_path / "Movie.nfo"
    video = tmp_path / "Movie.mkv"
    matched.touch()
    assert mover.get_action_sources(str(matched)) == [str(matched)]
    video.touch()
    assert set(mover.get_action_sources(str(matched))) == {str(matched), str(video)}
    video.unlink()
    assert mover.get_action_sources(str(matched)) == [str(matched)]


@pytest.mark.parametrize("mode", [ActivityMode.MOVE, ActivityMode.DELETE])
def test_unreadable_source_index_aborts_action(monkeypatch, tmp_path: Path, mode):
    matched = tmp_path / "Movie.nfo"
    video = tmp_path / "Movie.mkv"
    matched.write_bytes(b"metadata")
    video.write_bytes(b"video")
    dest = tmp_path / "dest"
    local_os = Mock(wraps=mover.os)
    local_os.scandir.side_effect = PermissionError("cannot enumerate")
    monkeypatch.setattr(mover, "os", local_os)

    with pytest.raises(PermissionError, match="cannot enumerate"):
        mover.process_match(str(matched), str(dest), mode, lambda _: None)

    assert matched.read_bytes() == b"metadata"
    assert video.read_bytes() == b"video"
    assert not dest.exists()


def test_move_updates_both_job_indexes(tmp_path: Path):
    files = mover.JobFiles()
    matched = tmp_path / "Movie.nfo"
    matched.touch()
    dest = tmp_path / "dest"
    dest.mkdir()
    target = dest / matched.name
    assert not mover.find_related_files(str(target), files=files)

    mover.process_match(str(matched), str(dest), ActivityMode.MOVE, lambda _: None, files=files)

    assert not mover.find_related_files(str(matched), files=files)
    assert [Path(p) for p in mover.find_related_files(str(target), files=files)] == [target]


def test_process_match_skips_existing_dest(tmp_path: Path):
    src_dir = tmp_path / "src"
    dest_dir = tmp_path / "dest"
    src_dir.mkdir()
    dest_dir.mkdir()

    matched = src_dir / "Movie.nfo"
    matched.write_text("", encoding="utf-8")
    (src_dir / "Movie.mkv").write_text("", encoding="utf-8")
    (dest_dir / "Movie.nfo").write_text("already here", encoding="utf-8")

    records = mover.process_match(str(matched), str(dest_dir), ActivityMode.COPY, lambda _msg: None)

    assert any(record.status == "already exists" for record in records)


def test_ensure_dest_dir_recreates_removed_directory(tmp_path: Path):
    dest = tmp_path / "dest"
    files = mover.JobFiles()

    files._ensure_dest_dir(str(dest))
    assert dest.is_dir()

    shutil.rmtree(dest)
    files._ensure_dest_dir(str(dest))
    assert dest.is_dir()


def test_process_match_survives_dest_dir_removed_between_jobs(tmp_path: Path):
    src = tmp_path / "src"
    dest = tmp_path / "dest"
    src.mkdir()
    matched = src / "Movie.nfo"
    matched.write_text("", encoding="utf-8")

    first = mover.process_match(str(matched), str(dest), ActivityMode.COPY, lambda _msg: None)
    assert [record.status for record in first] == ["copied"]

    shutil.rmtree(dest)
    second = mover.process_match(str(matched), str(dest), ActivityMode.COPY, lambda _msg: None)
    assert [record.status for record in second] == ["copied"]


def test_execute_file_action_reports_missing_source(tmp_path: Path):
    dest = tmp_path / "dest"
    dest.mkdir()
    lines: list[str] = []

    record = mover.execute_file_action(
        str(tmp_path / "gone.nfo"), str(dest / "gone.nfo"), ActivityMode.MOVE, lines.append
    )

    assert record.status == "error: source not found"
    assert lines[-1].endswith("source not found")


def test_execute_file_action_reports_missing_destination_dir(tmp_path: Path):
    src = tmp_path / "Movie.nfo"
    src.write_text("", encoding="utf-8")
    lines: list[str] = []

    record = mover.execute_file_action(
        str(src), str(tmp_path / "missing" / "Movie.nfo"), ActivityMode.MOVE, lines.append
    )

    assert record.status == "error: destination directory missing"
    assert lines[-1].endswith("destination directory missing")


def test_move_mode_moves_to_free_destination(tmp_path: Path):
    src = tmp_path / "src" / "Movie.nfo"
    src.parent.mkdir()
    src.write_bytes(b"payload")
    dest = tmp_path / "dest" / "Movie.nfo"
    dest.parent.mkdir()
    lines: list[str] = []

    record = mover.execute_file_action(
        str(src), str(dest), ActivityMode.MOVE, lines.append
    )

    assert record.status == "moved"
    assert not src.exists()
    assert dest.read_bytes() == b"payload"
    assert lines[-1].endswith("\tmoved")


def test_move_mode_never_overwrites_an_existing_destination(tmp_path: Path):
    src = tmp_path / "src" / "Movie.nfo"
    (tmp_path / "src").mkdir()
    src.write_text("NEW", encoding="utf-8")
    dest = tmp_path / "dest" / "Movie.nfo"
    (tmp_path / "dest").mkdir()
    dest.write_text("EXISTING", encoding="utf-8")
    lines: list[str] = []

    record = mover.execute_file_action(
        str(src), str(dest), ActivityMode.MOVE, lines.append
    )

    assert record.status == "already exists"
    assert dest.read_text(encoding="utf-8") == "EXISTING"
    assert src.read_text(encoding="utf-8") == "NEW"
    assert any("Destination already exists" in line for line in lines)


def test_copy_mode_never_overwrites_despite_stale_directory_cache(
        tmp_path: Path):
    # the destination appears AFTER the directory cache was populated — the
    # old cache-based check would have clobbered it silently
    src = tmp_path / "src" / "Movie.nfo"
    (tmp_path / "src").mkdir()
    src.write_text("NEW", encoding="utf-8")
    dest_dir = tmp_path / "dest"
    dest_dir.mkdir()

    files = mover.JobFiles()
    mover.find_related_files(str(dest_dir / "unrelated.nfo"), files=files)
    dest = dest_dir / "Movie.nfo"
    dest.write_text("EXISTING", encoding="utf-8")

    record = mover.execute_file_action(
        str(src), str(dest), ActivityMode.COPY, lambda _msg: None, files=files
    )

    assert record.status == "already exists"
    assert dest.read_text(encoding="utf-8") == "EXISTING"
    assert src.exists()
