"""Focused tests for dedup execute_move_plan using the central move primitive."""

from __future__ import annotations

import os
from collections import Counter
from pathlib import Path

from avior_dedup import permissions
from avior_dedup.dedup import planner
from avior_dedup.dedup.models import MoveAction


def test_execute_move_plan_moves_to_free_destination(tmp_path: Path) -> None:
    source_root = tmp_path / "src"
    dest_root = tmp_path / "dest"
    source_dir = source_root / "Dir"
    source_dir.mkdir(parents=True)
    source = source_dir / "A.mkv"
    source.write_bytes(b"payload")
    lines: list[str] = []
    action_counter: Counter = Counter()

    planner.execute_move_plan(
        {str(source): MoveAction(dst_root=str(dest_root), action="DUPLICATE", group_name="A")},
        source_root=str(source_root),
        mode="m",
        action_counter=action_counter,
        log_fn=lines.append,
    )

    assert not source.exists()
    assert (dest_root / "Dir" / "A.mkv").read_bytes() == b"payload"
    assert action_counter["DUPLICATE"] == 1


def test_execute_move_plan_skips_existing_destination(tmp_path: Path) -> None:
    source_root = tmp_path / "src"
    dest_root = tmp_path / "dest"
    source_dir = source_root / "Dir"
    source_dir.mkdir(parents=True)
    source = source_dir / "A.mkv"
    source.write_bytes(b"NEW")
    existing = dest_root / "Dir" / "A.mkv"
    existing.parent.mkdir(parents=True)
    existing.write_bytes(b"EXISTING")
    lines: list[str] = []
    action_counter: Counter = Counter()

    planner.execute_move_plan(
        {str(source): MoveAction(dst_root=str(dest_root), action="DUPLICATE", group_name="A")},
        source_root=str(source_root),
        mode="m",
        action_counter=action_counter,
        log_fn=lines.append,
    )

    assert action_counter["SKIP_EXISTS"] == 1
    assert any(line.startswith("[SKIP_EXISTS]\tA\t") for line in lines)
    assert existing.read_bytes() == b"EXISTING"
    assert source.read_bytes() == b"NEW"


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
