"""File operations — move, copy, delete matched file sets."""

from __future__ import annotations

import os
import shutil
from collections.abc import Callable
from functools import lru_cache
from avior_dedup.permissions import copy_dir_permissions

from avior_dedup.searchmove.models import ActivityMode, MoveRecord
from movie_metadata.moves import safe_move_file
from movie_metadata.suffixes import ALL_SUFFIXES, strip_to_stem


_KNOWN_RELATED_SUFFIXES: tuple[str, ...] = tuple(
    suffix.casefold() for suffix in ALL_SUFFIXES
)


# Shared stem helper from movie_metadata.suffixes.
_strip_to_stem = strip_to_stem


def _directory_cache_key(directory: str) -> str:
    """Return a stable cache key for a directory path."""
    return os.path.normcase(os.path.abspath(directory or "."))


class JobFiles:
    """Directory lookups and successful file changes for a single job."""

    def __init__(self) -> None:
        self.index: dict[str, dict[str, str]] = {}
        self.ensured: set[str] = set()
        self.resolve = lru_cache(maxsize=512)(_resolve_case_insensitive)

    def _get_directory_file_index(self, directory: str) -> dict[str, str]:
        key = _directory_cache_key(directory)
        entries = self.index.get(key)
        if entries is None:
            with os.scandir(directory) as it:
                entries = {entry.name.lower(): entry.path for entry in it if entry.is_file()}
            self.index[key] = entries
        return entries

    def _cache_add_file(self, path: str) -> None:
        directory, filename = os.path.split(path)
        entries = self.index.get(_directory_cache_key(directory))
        if entries is not None:
            entries[filename.lower()] = path

    def _cache_remove_file(self, path: str) -> None:
        directory, filename = os.path.split(path)
        entries = self.index.get(_directory_cache_key(directory))
        if entries is not None:
            entries.pop(filename.lower(), None)

    def _ensure_dest_dir(self, path: str) -> str:
        if path not in self.ensured or not os.path.isdir(path):
            os.makedirs(path, exist_ok=True)
            self.ensured.add(path)
        return path


def find_related_files(path: str, *, files: JobFiles | None = None) -> list[str]:
    """Find all files sharing the same base stem in the same directory.

    Given ``/media/movie.nfo``, returns paths like ``movie.mkv``,
    ``movie.txt``, ``movie-fanart.jpg``, etc.
    """
    directory, filename = os.path.split(path)
    search_dir = directory or "."
    stem = _strip_to_stem(filename)
    if files is None:
        files = JobFiles()
    entries = files._get_directory_file_index(search_dir)

    lower_stem = stem.lower()

    related: list[str] = []
    seen: set[str] = set()
    for suffix in _KNOWN_RELATED_SUFFIXES:
        wanted = lower_stem + suffix
        found = entries.get(wanted)
        if found and found not in seen:
            related.append(found)
            seen.add(found)

    return related


def get_action_sources(path: str, *, files: JobFiles | None = None) -> list[str]:
    """Return all source files that will be acted on for one match."""
    related = find_related_files(path, files=files)
    if related:
        return related
    if os.path.isfile(path):
        return [path]
    return []


def execute_file_action(
    src: str,
    dst: str,
    mode: ActivityMode,
    log_fn: Callable[[str], None],
    *,
    files: JobFiles | None = None,
) -> MoveRecord:
    """Perform a single file action (copy/move/delete/test).

    Returns a ``MoveRecord`` describing what happened.
    """
    # TEST mode should avoid expensive SMB stat/exists checks.
    if mode == ActivityMode.TEST:
        log_fn(f"{src}\t{dst}\ttest run")
        return MoveRecord(src=src, dst=dst, status="test run")

    # Never overwrite: ``os.rename``/``shutil.move``/``shutil.copy2`` all
    # clobber an existing destination silently on POSIX. One lexists stat is
    # authoritative on every filesystem — the directory cache can be stale
    # when files appear mid-job (observed in Docker/SMB setups).
    if mode != ActivityMode.DELETE and os.path.lexists(dst):
        log_fn(f"{src}\t{dst}\tDestination already exists")
        return MoveRecord(src=src, dst=dst, status="already exists")

    if files is None:
        files = JobFiles()
    try:
        if mode == ActivityMode.COPY:
            shutil.copy2(src, dst)
            files._cache_add_file(dst)
            log_fn(f"{src}\t{dst}\tcopied")
            return MoveRecord(src=src, dst=dst, status="copied")
        elif mode == ActivityMode.MOVE:
            moved_ok, kind = safe_move_file(src, dst, log_fn)
            if moved_ok:
                files._cache_remove_file(src)
                files._cache_add_file(dst)
                log_fn(f"{src}\t{dst}\tmoved")
                return MoveRecord(src=src, dst=dst, status="moved")
            if kind == "conflict":
                log_fn(f"{src}\t{dst}\tDestination already exists")
                return MoveRecord(src=src, dst=dst, status="already exists")
            if not os.path.exists(src):
                log_fn(f"{src}\t{dst}\tsource not found")
                return MoveRecord(src=src, dst=dst, status="error: source not found")
            if not os.path.isdir(os.path.dirname(os.path.abspath(dst))):
                log_fn(f"{src}\t{dst}\terror: destination directory missing")
                return MoveRecord(src=src, dst=dst, status="error: destination directory missing")
            log_fn(f"{src}\t{dst}\t{kind}")
            return MoveRecord(src=src, dst=dst, status=f"error: {kind}")
        elif mode == ActivityMode.DELETE:
            os.remove(src)
            files._cache_remove_file(src)
            log_fn(f"{src}\t\tdeleted")
            return MoveRecord(src=src, dst="", status="deleted")
        else:  # defensive fallback
            log_fn(f"{src}\t{dst}\ttest run")
            return MoveRecord(src=src, dst=dst, status="test run")
    except FileNotFoundError:
        # ``shutil.move``/``copy2`` raise FileNotFoundError for a missing source
        # *and* for a missing destination directory. Distinguish both, otherwise
        # an absent target directory is reported as "source not found".
        if os.path.exists(src):
            log_fn(f"{src}\t{dst}\terror: destination directory missing")
            return MoveRecord(src=src, dst=dst, status="error: destination directory missing")
        log_fn(f"{src}\t{dst}\tsource not found")
        return MoveRecord(src=src, dst=dst, status="error: source not found")
    except IOError as e:
        log_fn(f"{src}\t{dst}\t{e}")
        return MoveRecord(src=src, dst=dst, status=f"error: {e}")


def _resolve_case_insensitive(path: str) -> str:
    """Resolve a path to use the actual on-disk casing of each component.

    Walks the path from root, and for each component looks up the real
    directory name on disk (case-insensitive match). This prevents creating
    ``tobescraped`` when ``ToBeScraped`` already exists, even on systems
    where ``os.path.exists`` is case-insensitive (Windows/SMB).

    Components that don't exist on disk yet are kept as-is.
    """
    parts = os.path.normpath(path).replace("\\", "/").split("/")
    # Handle UNC paths (//server/share/...)
    if path.replace("\\", "/").startswith("//"):
        resolved = "//" + parts[2] + "/" + parts[3]
        remaining = parts[4:]
    elif parts[0].endswith(":"):
        resolved = parts[0] + "/"
        remaining = parts[1:]
    else:
        resolved = parts[0] or "/"
        remaining = parts[1:]

    for part in remaining:
        if not part:
            continue
        # Always list the parent to find the real on-disk name
        try:
            existing = os.listdir(resolved)
            match = next((e for e in existing if e.lower() == part.lower()), None)
            if match:
                resolved = os.path.join(resolved, match)
            else:
                # Doesn't exist yet — keep user-provided casing
                resolved = os.path.join(resolved, part)
        except OSError:
            # Parent doesn't exist either — keep as-is
            resolved = os.path.join(resolved, part)

    return resolved


def process_match(
    matched_path: str,
    dest_dir: str,
    mode: ActivityMode,
    log_fn: Callable[[str], None],
    source_root: str | None = None,
    preserve_dirs: bool = False,
    *,
    files: JobFiles | None = None,
) -> list[MoveRecord]:
    """Move/copy/delete all files related to a matched file.

    Skips the operation if source and destination directories are the same.
    Uses case-insensitive directory resolution to avoid creating duplicate
    directories with different casing.
    """
    src_dir = os.path.dirname(os.path.abspath(matched_path))
    abs_dest = os.path.abspath(dest_dir)

    # Cheap same-dir check first; avoids UNC/listdir work in TEST mode.
    if os.path.normcase(src_dir) == os.path.normcase(abs_dest):
        log_fn(f"{matched_path}\t{abs_dest}\tskipped: source and destination are the same directory")
        return []

    if files is None:
        files = JobFiles()
    related = get_action_sources(matched_path, files=files)
    if not related:
        return []

    if mode != ActivityMode.TEST:
        # If preserving directory structure, compute a destination subdir
        if preserve_dirs and source_root:
            try:
                rel = os.path.relpath(src_dir, start=os.path.abspath(source_root))
            except Exception:
                rel = None
            # Only use rel if it's not navigating up (i.e., not starting with '..')
            if rel and not rel.startswith(os.pardir):
                target_dir = os.path.join(abs_dest, rel)
            else:
                target_dir = abs_dest
            dest_dir = files._ensure_dest_dir(files.resolve(target_dir))
            # Ensure destination directory permissions mirror the source
            try:
                copy_dir_permissions(src_dir, dest_dir)
            except Exception:
                pass
        else:
            dest_dir = files._ensure_dest_dir(files.resolve(abs_dest))
    else:
        dest_dir = abs_dest

    records: list[MoveRecord] = []

    for src in related:
        dst = os.path.join(dest_dir, os.path.basename(src))
        record = execute_file_action(src, dst, mode, log_fn, files=files)
        records.append(record)

    return records
