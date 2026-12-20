"""Sibling-set resolution and moves.

The suffix tables live in ONE shared module
(``avior_dedup.sibling_sets``) imported by searchmove, move_transcoded and
add_rating alike — the contract for which files belong to one movie/episode
set. `.batch.log` is intentionally NOT part of the set.
"""

from __future__ import annotations

import os
import shutil
import uuid
from dataclasses import dataclass
from typing import Callable

from avior_dedup.permissions import copy_dir_permissions


def _size(path: str) -> int | None:
    """File size in bytes, or None when unavailable."""
    try:
        return os.path.getsize(path)
    except OSError:
        return None


def safe_move_file(source: str, dest: str, log: Callable[[str], None]) -> tuple[bool, str]:
    """Move one file without ever overwriting or losing data.

    Returns ``(moved, kind)`` with kind in ``rename|copy|conflict|error``.
    Guarantees:
    * an existing destination is never overwritten (``os.rename`` would do so
      silently on Linux) — reported as ``conflict``;
    * the destination size is verified against the source;
    * on the copy fallback the source is deleted only after a verified copy;
    * on any failure the source is left untouched.

    Failure mode after a committed rename: if the destination size does not
    match, the file is renamed back to ``source`` so nothing sits unverified at
    the destination with the source gone. If that restore fails, the caller
    gets ``(False, "error")`` with a CRITICAL log line — the file remains at
    the destination, unverified, and must not be counted as a success.
    """
    if os.path.lexists(dest):
        return False, "conflict"
    src_size = _size(source)
    try:
        os.rename(source, dest)
    except OSError as rename_exc:
        # cross-device or similar: copy to a temp name, verify, then swap
        temporary = f"{dest}.partial-{uuid.uuid4().hex[:8]}"
        try:
            shutil.copy2(source, temporary)
            if _size(temporary) != src_size:
                raise OSError("size mismatch after copy")
            if os.path.lexists(dest):
                raise OSError("destination appeared during copy")
            os.rename(temporary, dest)
        except OSError as copy_exc:
            try:
                os.remove(temporary)
            except OSError:
                pass
            log(f"COPY ERROR: {source} -> {dest} ({copy_exc}) — source left untouched")
            return False, "error"
        if _size(dest) != src_size:
            log(f"VERIFY ERROR: {dest} size mismatch after copy — source kept at {source}")
            return False, "error"
        try:
            os.remove(source)
        except OSError as remove_exc:
            log(f"WARNING: copied to {dest} but could not remove source {source} ({remove_exc})")
        log(f"MOVE COPY: {source} -> {dest} (rename failed: {rename_exc})")
        return True, "copy"
    if _size(dest) != src_size:
        # rename committed, but the file at dest does not match the source:
        # put it back so the source is never gone with data unverified
        try:
            os.rename(dest, source)
        except OSError as restore_exc:
            log(f"VERIFY ERROR: {dest} size mismatch after rename; CRITICAL: "
                f"restore to {source} failed ({restore_exc}) — file left at "
                "the destination unverified")
            return False, "error"
        log(f"VERIFY ERROR: {dest} size mismatch after rename — "
            f"source restored to {source}")
        return False, "error"
    log(f"MOVE RENAME: {source} -> {dest}")
    return True, "rename"

def safe_move_dir(source: str, dest: str, log: Callable[[str], None]) -> tuple[bool, str]:
    """Move one directory without ever overwriting or losing data.

    Same contract as ``safe_move_file`` for directories: an existing
    destination is a conflict (POSIX ``os.rename`` would silently replace an
    empty directory), the move is one atomic same-filesystem rename, and if
    the destination does not verify as the moved directory afterwards, the
    rename is rolled back.
    """
    if os.path.lexists(dest):
        return False, "conflict"
    try:
        os.rename(source, dest)
    except OSError as exc:
        log(f"MOVE ERROR: {source} -> {dest} ({exc}) — source left untouched")
        return False, "error"
    if not os.path.isdir(dest):
        # rename committed, but the destination is not the directory we
        # moved: put it back so the source is never gone unverified
        try:
            os.rename(dest, source)
        except OSError as restore_exc:
            log(f"VERIFY ERROR: {dest} is not a directory; CRITICAL: "
                f"restore to {source} failed ({restore_exc})")
            return False, "error"
        log(f"VERIFY ERROR: {dest} is not a directory — source restored to {source}")
        return False, "error"
    log(f"MOVE DIR: {source} -> {dest}")
    return True, "rename"


# --- ONE shared sibling table (see avior_dedup.sibling_sets) ------------------
# Previously a verbatim copy of the searchmove table with local additions;
# now imported so sibling detection cannot diverge between modules.
from avior_dedup.sibling_sets import (  # noqa: F401 — re-exported contract
    MD_CANDIDATES,
    RELATED_SUFFIXES,
    STRIP_EXTENSIONS,
    VIDEO_SUFFIXES,
    strip_to_stem,
)
# ------------------------------------------------------------------------------


def find_related_files(
    path: str,
    directory_file_index: dict[str, dict[str, str]] | None = None,
) -> list[str]:
    """All files sharing the video's stem in the same directory.

    ``directory_file_index`` is shared by one scan/apply run. Each directory
    is listed once, avoiding repeated filesystem scans for every sibling set.
    """
    directory, filename = os.path.split(path)
    search_dir = directory or "."
    stem = strip_to_stem(filename)
    if directory_file_index is None:
        directory_file_index = {}
    cache_key = os.path.normcase(os.path.abspath(search_dir))
    index = directory_file_index.get(cache_key)
    if index is None:
        try:
            index = {name.casefold(): name for name in os.listdir(search_dir)}
        except OSError:
            return []
        directory_file_index[cache_key] = index

    lower_stem = stem.casefold()
    related: list[str] = []
    seen: set[str] = set()
    for suffix in RELATED_SUFFIXES:
        found = index.get(lower_stem + suffix)
        if found and found not in seen:
            related.append(found)
            seen.add(found)
    if filename not in seen:
        related.append(filename)
    return related

def move_set(
    video_path: str,
    dst_dir: str,
    dry_run: bool,
    log: Callable[[str], None],
    directory_file_index: dict[str, dict[str, str]] | None = None,
) -> tuple[int, int]:
    """Move the complete sibling set of ``video_path`` into ``dst_dir``."""
    related = find_related_files(video_path, directory_file_index)
    dst_exists = os.path.isdir(dst_dir)
    existing = (
        {name.casefold() for name in os.listdir(dst_dir)} if dst_exists else set()
    )

    moved = 0
    conflicts = 0
    errors = 0
    for name in related:
        dest = os.path.join(dst_dir, name)
        if name.casefold() in existing:
            log(f"CONFLICT: {os.path.join(os.path.dirname(video_path), name)} -> {dest} (destination exists)")
            conflicts += 1
            continue
        if dry_run:
            log(f"WOULD MOVE: {os.path.join(os.path.dirname(video_path), name)} -> {dest}")
            continue
        try:
            if not os.path.isdir(dst_dir):
                os.makedirs(dst_dir, exist_ok=True)
                # mirror the source dir's mode/ownership (avior-dedup pattern)
                # so Samba users can manage the new directory
                copy_dir_permissions(os.path.dirname(video_path) or ".", dst_dir)
            source = os.path.join(os.path.dirname(video_path), name)
            moved_ok, kind = safe_move_file(source, dest, log)
            if kind == "conflict":
                # stale listing: the destination showed up after we checked
                log(f"CONFLICT: {source} -> {dest} (destination exists)")
                conflicts += 1
                continue
            if not moved_ok:
                errors += 1
                continue
            existing.add(name.casefold())
            moved += 1
        except OSError as exc:
            log(f"ERROR: {os.path.join(os.path.dirname(video_path), name)} -> {dest} ({exc})")
            errors += 1

    return moved, conflicts, errors


@dataclass(frozen=True)
class AtomicMoveResult:
    """Outcome of an all-or-nothing sibling-set move."""

    ok: bool
    conflicts: int = 0
    errors: int = 0
    files_moved: int = 0
    files_rolled_back: int = 0
    reasons: tuple[str, ...] = ()


def move_set_atomic(
    video_path: str,
    dst_dir: str,
    dry_run: bool,
    log: Callable[[str], None],
    directory_file_index: dict[str, dict[str, str]] | None = None,
) -> AtomicMoveResult:
    """Move a video and every sibling, or move nothing at all.

    Preflight checks every source and destination. If any file fails during
    the move, already moved files are rolled back to their original directory.
    A set counts as successful only when every file arrived.
    """
    names = find_related_files(video_path, directory_file_index)
    source_dir = os.path.dirname(video_path) or "."
    sources = [os.path.join(source_dir, name) for name in names]
    reasons: list[str] = []
    conflicts = 0
    errors = 0

    if not os.path.isfile(video_path):
        errors += 1
        reasons.append(f"video missing: {video_path}")
    for source in sources:
        if not os.path.isfile(source):
            errors += 1
            reasons.append(f"source missing: {source}")
            continue
        destination = os.path.join(dst_dir, os.path.basename(source))
        if os.path.lexists(destination):
            conflicts += 1
            reasons.append(f"destination exists: {destination}")

    if reasons:
        log(f"RECLASSIFY SET ABORTED: {video_path} -> {dst_dir}: "
            + "; ".join(reasons))
        return AtomicMoveResult(False, conflicts, errors, 0, 0, tuple(reasons))

    if dry_run:
        for source in sources:
            log(f"WOULD MOVE: {source} -> "
                f"{os.path.join(dst_dir, os.path.basename(source))}")
        return AtomicMoveResult(True, 0, 0, len(sources), 0)

    created_dir = not os.path.isdir(dst_dir)
    if created_dir:
        try:
            os.makedirs(dst_dir, exist_ok=True)
            copy_dir_permissions(os.path.dirname(video_path) or ".", dst_dir)
        except OSError as exc:
            log(f"RECLASSIFY SET ERROR: cannot create {dst_dir}: {exc}")
            return AtomicMoveResult(False, 0, 1, 0, 0, (str(exc),))

    moved: list[tuple[str, str]] = []
    for source in sources:
        destination = os.path.join(dst_dir, os.path.basename(source))
        ok, kind = safe_move_file(source, destination, log)
        if ok:
            moved.append((source, destination))
            continue
        errors += 1
        reasons.append(f"{kind}: {source} -> {destination}")
        rolled_back = 0
        for original, current in reversed(moved):
            restored, _ = safe_move_file(current, original, log)
            if restored:
                rolled_back += 1
            else:
                reasons.append(f"rollback failed: {current} -> {original}")
        if created_dir:
            try:
                os.rmdir(dst_dir)
            except OSError:
                pass
        log(f"RECLASSIFY SET ROLLBACK: {video_path} -> {dst_dir}: "
            f"{rolled_back}/{len(moved)} file(s) restored")
        return AtomicMoveResult(False, conflicts, errors, len(moved),
                                rolled_back, tuple(reasons))

    return AtomicMoveResult(True, 0, 0, len(moved), 0)
