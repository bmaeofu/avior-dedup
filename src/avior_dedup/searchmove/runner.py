"""Job orchestrator for Search & Move.

Follows the same progress-callback pattern as the dedup feature:
three phases (scanning, searching, executing) with cancellation support.
"""

from __future__ import annotations

import os
from collections import Counter
from collections.abc import Callable
from datetime import datetime
from functools import lru_cache
from time import monotonic

from avior_dedup.searchmove.models import (
    ActivityMode,
    SearchMatch,
    SearchMoveJobResult,
)
from movie_metadata.suffixes import match_suffix
from avior_dedup.searchmove.mover import (
    JobFiles, _directory_cache_key, _KNOWN_RELATED_SUFFIXES, process_match,
)
from avior_dedup.searchmove.parser import parse_search_expression
from avior_dedup.searchmove.searcher import _directory_entries_lower, search_text_file, search_xml_file


def run_search_move_job(
    source: str,
    dest: str,
    mode: ActivityMode,
    extensions: list[str],
    search_expressions: list[str],
    ignored_directories: list[str] | None = None,
    recursive: bool = False,
    preserve_dirs: bool = False,
    progress_cb: Callable[..., None] | None = None,
    log_fn: Callable[[str], None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
    output_path: str | None = None,
    log_path: str | None = None,
) -> SearchMoveJobResult:
    """Run the full search-move pipeline.

    Args:
        source: File or directory to search.
        dest: Destination directory for moved/copied files.
        mode: What to do with matched files.
        extensions: File extensions to search (e.g. ``[".nfo", ".txt"]``).
        search_expressions: CLI-style boolean expressions.
        recursive: Whether to search subdirectories.
        progress_cb: Called with keyword arguments for progress updates.
        log_fn: Called with log messages (tab-separated).
        cancel_check: Returns ``True`` if the job should be cancelled.
        output_path: Path to write the match results file.

    Returns:
        Aggregated job result.
    """
    if log_fn is None:
        log_fn = lambda msg: None  # noqa: E731
    if progress_cb is None:
        progress_cb = lambda **kw: None  # noqa: E731
    if cancel_check is None:
        cancel_check = lambda: False  # noqa: E731

    search_groups = parse_search_expression(search_expressions)
    files = JobFiles()
    entries = lru_cache(maxsize=4096)(_directory_entries_lower)
    dest = files.resolve(dest)
    started_at = monotonic()
    started_dt = datetime.now()

    # Collect files to search
    scan_started_at = monotonic()
    progress_cb(phase="scanning", current_dir=source)
    files_to_search = _collect_files(
        source,
        extensions,
        recursive,
        ignored_directories or [],
        progress_cb,
        cancel_check,
    )

    # Search phase
    search_started_at = monotonic()
    matches: list[SearchMatch] = []
    total = len(files_to_search)
    progress_cb(phase="searching", files_scanned=0, dirs_total=total, groups_found=0)

    # Open output file for writing match results and header with parameters
    out_handle = None
    if output_path:
        os.makedirs(os.path.dirname(output_path) or ".", exist_ok=True)
        out_handle = open(output_path, "a", encoding="utf-8")
        try:
            out_handle.write(f"Job_Start:\t{started_dt.strftime('%Y-%m-%d %H:%M:%S')}\n")
            out_handle.write(f"Source:\t{source}\n")
            out_handle.write(f"Dest:\t{dest}\n")
            out_handle.write(f"Mode:\t{mode.name if hasattr(mode, 'name') else str(mode)}\n")
            out_handle.write(f"Extensions:\t{','.join(extensions or [])}\n")
            out_handle.write(f"Recursive:\t{recursive}\n")
            out_handle.write(f"Preserve_Dirs:\t{preserve_dirs}\n")
            out_handle.write(f"Ignored_Directories:\t{','.join(ignored_directories or [])}\n")
            out_handle.write(f"Search_Expressions:\t{','.join(search_expressions or [])}\n")
            # Include output and log paths for easier discovery
            try:
                out_handle.write(f"Output_File:\t{os.path.abspath(output_path)}\n")
            except Exception:
                out_handle.write(f"Output_File:\t{output_path}\n")
            if log_path:
                try:
                    out_handle.write(f"Log_Path:\t{os.path.abspath(log_path)}\n")
                except Exception:
                    out_handle.write(f"Log_Path:\t{log_path}\n")
            out_handle.write("---\n")
        except Exception:
            # fail-safe: do not abort job due to logging problems
            pass

    log_fn(f"Datum: {started_dt.strftime('%y-%m-%d %H:%M:%S')}")
    # Write job parameters to the main job log (searchmove_log.txt)
    try:
        log_fn(f"Source:\t{source}")
        log_fn(f"Dest:\t{dest}")
        log_fn(f"Mode:\t{mode.name if hasattr(mode, 'name') else str(mode)}")
        log_fn(f"Extensions:\t{','.join(extensions or [])}")
        log_fn(f"Recursive:\t{recursive}")
        log_fn(f"Preserve_Dirs:\t{preserve_dirs}")
        log_fn(f"Ignored_Directories:\t{','.join(ignored_directories or [])}")
        log_fn(f"Search_Expressions:\t{','.join(search_expressions or [])}")
        # Also write the output file path into the main job log header
        if output_path:
            try:
                log_fn(f"Output_File:\t{os.path.abspath(output_path)}")
            except Exception:
                log_fn(f"Output_File:\t{output_path}")
        if log_path:
            try:
                log_fn(f"Log_Path:\t{os.path.abspath(log_path)}")
            except Exception:
                log_fn(f"Log_Path:\t{log_path}")
    except Exception:
        # Defensive: do not fail job start because of logging
        pass

    # Record scan duration (time to collect files) and run the search loop
    try:
        scan_seconds = monotonic() - scan_started_at

        for i, file_path in enumerate(files_to_search):
            if cancel_check():
                raise SearchMoveCancelled

            # Heartbeat before expensive matching (XML parse / SMB sibling checks)
            progress_cb(
                phase="searching",
                current_file=file_path,
                files_scanned=i,
                dirs_total=total,
                groups_found=len(matches),
            )

            ext = os.path.splitext(file_path)[1].lower()
            if ext == ".nfo":
                match = search_xml_file(file_path, search_groups, entries=entries)
            else:
                match = search_text_file(file_path, search_groups, entries=entries)

            if match is not None:
                matches.append(match)
                # Append match info to the current inline 'Searching:' status
                # so the output looks like: "Searching: 2/353 MATCH FOUND: ..."
                # Emit a complete status line including the updated scanned
                # count so the match is visible even for the final file.
                scanned = i + 1
                print(
                    f"\rSearching: {scanned}/{total} MATCH FOUND: {match.file_path}  -->  {match.matched_expression}  [Found: {match.found_values}]",
                    end="\r\n",
                    flush=True,
                )
                if out_handle:
                    out_handle.write(f"{match.file_path}\t{match.matched_expression}\t{match.found_values}\n")

            progress_cb(
                phase="searching",
                current_file=file_path,
                files_scanned=i + 1,
                dirs_total=total,
                groups_found=len(matches),
            )
        # Record search duration
        search_seconds = monotonic() - search_started_at

        # Execute phase — move/copy/delete matched file sets
        action_counter: Counter[str] = Counter()
        execute_started_at = monotonic()
        units: dict[tuple[str, ...], SearchMatch] = {}
        for match in matches:
            directory, name = os.path.split(match.file_path)
            stem, suffix = match_suffix(name)
            if suffix.casefold() in _KNOWN_RELATED_SUFFIXES:
                key = ("set", _directory_cache_key(directory), stem.lower())
            else:
                key = ("file", os.path.abspath(match.file_path))
            units.setdefault(key, match)
        total_actions = len(units)
        files_acted = 0
        progress_cb(phase="executing", files_moved=0, total_files_to_move=total_actions)

        for i, match in enumerate(units.values()):
            if cancel_check():
                raise SearchMoveCancelled

            # Heartbeat before processing this match (video + its siblings = 1 unit).
            progress_cb(
                phase="executing",
                current_file=match.file_path,
                files_moved=files_acted,
                total_files_to_move=total_actions,
            )

            # Pass preserve_dirs and source to mover so destination structure
            # can mirror the source when requested.
            records = process_match(match.file_path, dest, mode, log_fn, source, preserve_dirs, files=files)
            for rec in records:
                action_counter[rec.status] += 1

            files_acted = i + 1
            progress_cb(
                phase="executing",
                current_file=match.file_path,
                files_moved=files_acted,
                total_files_to_move=total_actions,
            )

        # Record execute and total durations
        execute_seconds = monotonic() - execute_started_at
        total_seconds = monotonic() - started_at

        # Append summary statistics and timestamps to the results file if present
        if out_handle:
            try:
                ended_dt = datetime.now()
                out_handle.write("--- JOB SUMMARY ---\n")
                out_handle.write(f"Job_End:\t{ended_dt.strftime('%Y-%m-%d %H:%M:%S')}\n")
                out_handle.write(f"Duration_Seconds:\t{total_seconds:.3f}\n")
                out_handle.write(f"Files_Scanned:\t{total}\n")
                out_handle.write(f"Files_Matched:\t{len(matches)}\n")
                out_handle.write(f"Action_Counts:\t{dict(action_counter)}\n")
                for k, v in dict(action_counter).items():
                    out_handle.write(f"Action_{k}:\t{v}\n")
                out_handle.write("--- END JOB SUMMARY ---\n")
            except Exception:
                pass
    finally:
        # close the results file on EVERY exit path — a cancelled job raises
        # SearchMoveCancelled mid-loop and must not leak the handle (which
        # locks the file on Windows/SMB)
        if out_handle:
            try:
                out_handle.close()
            except Exception:
                pass

    log_path_out = os.path.join(dest, "log.txt")
    return SearchMoveJobResult(
        files_scanned=total,
        files_matched=len(matches),
        action_counts=dict(action_counter),
        matches=matches,
        log_path=log_path_out,
        scan_seconds=scan_seconds,
        search_seconds=search_seconds,
        execute_seconds=execute_seconds,
        total_seconds=total_seconds,
    )


class SearchMoveCancelled(Exception):
    """Raised when ``cancel_check`` signals cancellation mid-job.

    The server maps this to its ``JobCancelled`` so a cancelled run is
    recorded as cancelled, not as failed.
    """


# keep the historical internal name working for existing imports
_Cancelled = SearchMoveCancelled


def _collect_files(
    source: str,
    extensions: list[str],
    recursive: bool,
    ignored_directories: list[str] | None,
    progress_cb: Callable[..., None],
    cancel_check: Callable[[], bool],
) -> list[str]:
    """Walk the source path and collect files matching the requested extensions."""
    files: list[str] = []
    scan_count = 0
    update_every = 250
    ignored_names = {os.path.basename(x).strip().lower() for x in (ignored_directories or []) if (x or "").strip()}
    ignored_paths = {os.path.abspath(x).strip().lower() for x in (ignored_directories or []) if (x or "").strip()}

    def _is_ignored_dir(path: str) -> bool:
        abs_path = os.path.abspath(path).lower()
        base = os.path.basename(abs_path).lower()
        return abs_path in ignored_paths or base in ignored_names

    if os.path.isfile(source):
        ext = os.path.splitext(source)[1]
        if not extensions or ext in extensions:
            files.append(source)
            scan_count = 1
        progress_cb(phase="scanning", current_dir=os.path.dirname(source) or source, files_scanned=scan_count)
        return files

    if recursive:
        for dirpath, dirnames, filenames in os.walk(source):
            if cancel_check():
                raise SearchMoveCancelled
            dirnames[:] = [d for d in dirnames if not _is_ignored_dir(os.path.join(dirpath, d))]
            progress_cb(phase="scanning", current_dir=dirpath, files_scanned=scan_count)
            for fname in filenames:
                ext = os.path.splitext(fname)[1]
                if not extensions or ext in extensions:
                    files.append(os.path.join(dirpath, fname))
                    scan_count += 1
                    if scan_count % update_every == 0:
                        progress_cb(phase="scanning", current_dir=dirpath, files_scanned=scan_count)
        progress_cb(phase="scanning", current_dir=source, files_scanned=scan_count)
    else:
        progress_cb(phase="scanning", current_dir=source, files_scanned=scan_count)
        try:
            with os.scandir(source) as entries:
                for entry in entries:
                    if cancel_check():
                        raise SearchMoveCancelled
                    if entry.is_dir() and _is_ignored_dir(entry.path):
                        continue
                    if entry.is_file():
                        ext = os.path.splitext(entry.name)[1]
                        if not extensions or ext in extensions:
                            files.append(entry.path)
                            scan_count += 1
                            if scan_count % update_every == 0:
                                progress_cb(phase="scanning", current_dir=source, files_scanned=scan_count)
            progress_cb(phase="scanning", current_dir=source, files_scanned=scan_count)
        except OSError as e:
            print(f"Error scanning directory {source}: {e}")

    return files
