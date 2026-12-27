from __future__ import annotations

import dataclasses
import os
import re
from collections import Counter, defaultdict
from typing import Callable
import datetime
import time

from avior_dedup.dedup.models import (
    DEFAULT_SELECTION_PRIORITIES,
    FileRecord,
    GroupKeys,
    MoveAction,
    SelectionPriority,
)
from avior_dedup.dedup.scanner import get_video_md
from avior_dedup.dedup.io_utils import read_text
from avior_dedup import config
from avior_dedup.permissions import ensure_output_permissions
from movie_metadata.moves import safe_move_file
from movie_metadata.suffixes import ALL_SUFFIXES, VIDEO_SUFFIXES, match_suffix


def get_group_name(file_path: str, duptype: str, file_to_groupkey: dict[str, GroupKeys]) -> str:
    """Return the grouping name relevant for the given duptype."""
    basename = os.path.basename(file_path)
    if duptype == "exact":
        return basename
    elif duptype == "case":
        return basename.lower()
    elif duptype in ("semantic", "all"):
        keys = file_to_groupkey.get(file_path)
        return keys.semantic if keys else basename
    elif duptype == "both":
        return basename.lower()
    return basename


_TOKEN_RE = re.compile(r"[0-9A-Za-zÄÖÜäöüß]+")




def _series_marker_completeness(path: str) -> int:
    """Return the highest configured episode-marker score in a filename."""
    stem = os.path.splitext(os.path.basename(path))[0]
    best = 0
    for item in config.series_marker_scores():
        pattern = str(item["pattern"])
        try:
            matched = re.search(pattern, stem, flags=re.IGNORECASE) is not None
        except re.error as exc:
            raise ValueError(f"Invalid series marker pattern {pattern!r}: {exc}") from exc
        if matched:
            best = max(best, int(item["points"]))
    return best
_DURATION_TOLERANCES: tuple[tuple[int, int], ...] = (
    (10, 2),
    (60, 3),
    (90, 4),
    (120, 5),
)
_DEFAULT_DURATION_TOLERANCE_MINUTES = 6


def _duration_tolerance_bucket(record: FileRecord) -> int:
    """Return a duration-difference bucket using recording-length tolerances."""
    if record.video_duration is None or record.rec_duration is None:
        return 10**9
    duration_minutes = record.rec_duration / 60
    tolerance_minutes = _DEFAULT_DURATION_TOLERANCE_MINUTES
    for below_minutes, candidate in _DURATION_TOLERANCES:
        if duration_minutes < below_minutes:
            tolerance_minutes = candidate
            break
    tolerance_seconds = tolerance_minutes * 60
    difference = abs(record.video_duration - record.rec_duration)
    return int((difference + tolerance_seconds - 1) // tolerance_seconds)



def _sort_key(
    r: FileRecord,
    priorities: list[SelectionPriority],
    max_errors_when_mc: int | None = None,
    max_duration_diff_longer: int = 600,
    max_duration_diff_shorter: int = 240,
) -> tuple:
    """Build a comparable sort key based on the priority list (lower = better).

    For MULTICHANNEL priority: if the record has more errors than
    ``max_errors_when_mc``, its multichannel advantage is ignored (treated as
    non-MC for ranking purposes).
    """
    key: list[float] = []
    for p in priorities:
        if p == SelectionPriority.MULTICHANNEL:
            is_good_mc = bool(r.multichannel)
            if is_good_mc and max_errors_when_mc is not None:
                errors = r.error_count if r.error_count is not None else 0
                if errors > max_errors_when_mc:
                    is_good_mc = False
            key.append(0 if is_good_mc else 1)
        elif p == SelectionPriority.RESOLUTION:
            # Higher resolution should be preferred.
            key.append(-(r.resolution if r.resolution is not None else -10**9))
        elif p == SelectionPriority.FEWER_ERRORS:
            key.append(r.error_count if r.error_count is not None else 10**9)
        elif p == SelectionPriority.CLOSEST_DURATION:
            # Compare tolerance buckets, not individual seconds.
            key.append(_duration_tolerance_bucket(r))
        elif p == SelectionPriority.RECORDING_DATE:
            # newer should be better -> smaller sort key -> use negative ordinal
            key.append(-_recording_ordinal(r))
        elif p == SelectionPriority.YEAR_MATCH:
            # Prefer records where the .nfo year matches the .txt year.
            key.append(0 if _year_matches(r) else 1)
        elif p == SelectionPriority.SERIES_MARKER_COMPLETENESS:
            # Higher marker completeness should sort first.
            key.append(-_series_marker_completeness(r.file))

        elif p == SelectionPriority.LOG_INCLUDE:
            # Prefer the copy that avior-go did not mark as replaceable.
            # Unknown (no log) ranks with the marked copies.
            key.append(0 if r.log_include_match is False else 1)
    return tuple(key)


def select_best_film(
    valid_records: list[FileRecord],
    max_duration_diff_longer: int = 600,
    max_duration_diff_shorter: int = 240,
    selection_priorities: list[SelectionPriority] | None = None,
    max_errors_when_mc: int | None = None,
) -> FileRecord:
    """Select the best recording to keep from a list of valid (video exists) records.

    At least one film is always kept, even if all candidates fall outside the
    duration window.
    """
#    if any("der zuviel" in r.file for r in valid_records):
#        print("debug") 
    if selection_priorities is None:
        selection_priorities = DEFAULT_SELECTION_PRIORITIES

    # Hard exclusion: keep-candidates must have both durations and stay within window.
    keep_candidates = [
        r
        for r in valid_records
        if r.video_duration is not None
        and r.rec_duration is not None
        and (r.video_duration - r.rec_duration) <= max_duration_diff_longer
        and (r.video_duration - r.rec_duration) >= -max_duration_diff_shorter
    ]

    # Guarantee: always keep at least one — fall back to full list if nothing qualifies.
    pool = keep_candidates if keep_candidates else valid_records

    return min(
        pool,
        key=lambda r: _sort_key(
            r,
            selection_priorities,
            max_errors_when_mc,
            max_duration_diff_longer,
            max_duration_diff_shorter,
        ),
    )


def variant_bucket(record: FileRecord) -> tuple[int | None, str]:
    """Return the (resolution, exact audio format) bucket for a record."""
    if record.audio_format:
        audio = record.audio_format
    elif record.multichannel is True:
        audio = "5.1"
    elif record.multichannel is False:
        audio = "2.0"
    else:
        audio = "unknown"
    return record.resolution, audio


def select_variant_representatives(
    valid_records: list[FileRecord],
    max_duration_diff_longer: int = 600,
    max_duration_diff_shorter: int = 240,
    selection_priorities: list[SelectionPriority] | None = None,
    max_errors_when_mc: int | None = None,
) -> list[FileRecord]:
    """Select the best copy for each exact resolution/audio bucket.

    The configured priority list is applied unchanged inside every bucket.
    """
    buckets: dict[tuple[int | None, str], list[FileRecord]] = {}
    for record in valid_records:
        buckets.setdefault(variant_bucket(record), []).append(record)

    return [
        select_best_film(
            bucket,
            max_duration_diff_longer=max_duration_diff_longer,
            max_duration_diff_shorter=max_duration_diff_shorter,
            selection_priorities=selection_priorities,
            max_errors_when_mc=max_errors_when_mc,
        )
        for bucket in buckets.values()
    ]


def _year_matches(r: FileRecord) -> bool:
    """Return True when the record's .nfo year matches its .txt year."""
    return (
        r.nfo_year is not None
        and r.txt_year is not None
        and r.nfo_year == r.txt_year
    )


def _recording_ordinal(r: FileRecord) -> float:
    """Return a comparable recording date, preserving mtime precision."""
    if getattr(r, "rec_date", None):
        try:
            return float(datetime.date.fromisoformat(r.rec_date).toordinal())
        except Exception:
            return 0.0
    if r.mod_date:
        try:
            return float(r.mod_date)
        except Exception:
            return 0.0
    return 0.0


def _reason_for_priority(
    priority: SelectionPriority,
    best: FileRecord,
    others: list[FileRecord],
    max_errors_when_mc: int | None,
    max_duration_diff_longer: int = 600,
    max_duration_diff_shorter: int = 240,
) -> str | None:
    """Return the reason label when *priority* separates `best` from `others`."""
    try:
        if priority == SelectionPriority.MULTICHANNEL:
            if best.multichannel:
                for o in others:
                    if not o.multichannel:
                        # If best has acceptable errors when MC is considered
                        if max_errors_when_mc is None or (best.error_count or 0) <= max_errors_when_mc:
                            return "multichannel"
        elif priority == SelectionPriority.RESOLUTION:
            best_res = best.resolution or 0
            if any((o.resolution or 0) < best_res for o in others):
                return "higher_resolution"
        elif priority == SelectionPriority.FEWER_ERRORS:
            best_err = best.error_count if best.error_count is not None else 10**9
            if any(((o.error_count if o.error_count is not None else 10**9) > best_err) for o in others):
                return "fewer_errors"
        elif priority == SelectionPriority.SERIES_MARKER_COMPLETENESS:
            best_score = _series_marker_completeness(best.file)
            if any(_series_marker_completeness(o.file) < best_score for o in others):
                return "series_marker_completeness"
        elif priority == SelectionPriority.LOG_INCLUDE:
            if best.log_include_match is False and any(o.log_include_match is True for o in others):
                return "no_include_match"
        elif priority == SelectionPriority.RECORDING_DATE:
            if any(_recording_ordinal(o) < _recording_ordinal(best) for o in others):
                return "newer"
        elif priority == SelectionPriority.YEAR_MATCH:
            if _year_matches(best) and any(not _year_matches(o) for o in others):
                return "year_match"
        elif priority == SelectionPriority.CLOSEST_DURATION:
            if any(_duration_tolerance_bucket(o) > _duration_tolerance_bucket(best) for o in others):
                return "closest_duration"
    except Exception:
        return None
    return None
def determine_keep_reason(
    best: FileRecord,
    others: list[FileRecord],
    selection_priorities: list[SelectionPriority],
    max_errors_when_mc: int | None = None,
    max_duration_diff_longer: int = 600,
    max_duration_diff_shorter: int = 240,
) -> str:
    """Return a short reason string why `best` was selected over `others`.

    The first configured priority that separates `best` from `others` names the
    reason: 'multichannel', 'higher_resolution', 'fewer_errors',
    'cleaner_name', 'newer', 'year_match', 'closest_duration'. If none applies,
    return 'selected'.
    """
    for priority in selection_priorities:
        reason = _reason_for_priority(
            priority, best, others, max_errors_when_mc,
            max_duration_diff_longer, max_duration_diff_shorter,
        )
        if reason:
            return reason
    return "selected"


def _get_file_size(path: str) -> int:
    """Return the file size in bytes, or 0 if the file cannot be accessed."""
    try:
        return os.path.getsize(path)
    except OSError:
        return 0


def build_move_plan(
    groups: list[list[str]],
    target_root: str,
    error_target: str,
    novideo_target: str,
    max_errors_when_mc: int,
    duptype: str,
    file_to_groupkey: dict[str, GroupKeys],
    log_fn: Callable[[str], None],
    progress_cb: Callable[[int, int], None] | None = None,
    probe_progress_cb: Callable[[str, int, int], None] | None = None,
    max_duration_diff_longer: int = 600,
    max_duration_diff_shorter: int = 240,
    selection_priorities: list[SelectionPriority] | None = None,
    keep_resolution_audio_variants: bool = False,
) -> tuple[dict[str, MoveAction], Counter, Counter, dict[str, Counter], dict[str, Counter]]:
    """Decide what to do with each file.

    Returns (files_to_move, action_counter, size_counter, resolution_by_action, resolution_size_by_action).
    """
    film_info_cache: dict[str, FileRecord] = {}
    files_to_move: dict[str, MoveAction] = {}
    already_logged: set[tuple[str, str]] = set()
    action_counter: Counter = Counter()
    size_counter: Counter = Counter()
    # Per-action resolution counters for KEEP (since kept files are not in files_to_move)
    resolution_by_action: dict[str, Counter] = defaultdict(Counter)
    resolution_size_by_action: dict[str, Counter] = defaultdict(Counter)
    # Cross-tab attribute matrix: attr -> Counter(attr->count) (KEEP entries only)
    attr_matrix: dict[str, Counter] = defaultdict(Counter)
    # Per-file attribute list for files that will be moved (counted later in execute)
    attrs_by_file: dict[str, list[str]] = {}
    errors_by_file: dict[str, int] = {}
    
    total_groups = len(groups)
    # For finer-grained planning progress, count total files to be processed
    # (after potential expansion) and report progress per file.
    total_files_to_plan = sum(len(g) for g in groups)
    files_processed = 0
    # Limit progress updates to a configurable number of steps to avoid UI/request overhead.
    # Controlled by environment variable `AVIOR_DEDUP_PROGRESS_UPDATES` (default 20).
    try:
        target_updates = int(os.getenv("AVIOR_DEDUP_PROGRESS_UPDATES", "100"))
    except Exception:
        target_updates = 100
    progress_interval = max(1, total_files_to_plan // max(1, target_updates))

    # Expand groups: if caller supplied groups consisting of .log files only
    # (scanner now groups by .log stems), expand each log-file entry into the
    # full set of sibling files that share the same stem in the same
    # directory according to the shared suffix table.
    t_build_start = time.perf_counter()
    film_info_accumulator = 0.0
    t_expand_start = time.perf_counter()
    # Capture the original files passed in via `groups` (before expansion).
    # The caller may pass only a few files (e.g. .log stems); we want to
    # prefetch metadata only for those files, not for every expanded sibling.
    input_files = [f for g in groups for f in g]
    expanded_groups: list[list[str]] = []
    suffixes = ALL_SUFFIXES
    # Cache directory listings to avoid repeated os.path.exists calls
    dir_listing_cache: dict[str, set[str]] = {}
    for group in groups:
        collected: set[str] = set()
        for f in group:
            stem, _ = match_suffix(os.path.basename(f))
            dirpath = os.path.dirname(f)
            if dirpath not in dir_listing_cache:
                try:
                    dir_listing_cache[dirpath] = set(os.listdir(dirpath))
                except OSError:
                    dir_listing_cache[dirpath] = set()
            files_in_dir = dir_listing_cache[dirpath]
            for suf in suffixes:
                candidate_name = stem + suf
                if candidate_name in files_in_dir:
                    collected.add(os.path.join(dirpath, candidate_name))
        if collected:
            expanded_groups.append(sorted(collected))
    # Use expanded groups if expansion produced anything, otherwise keep original
    if expanded_groups:
        groups = expanded_groups
        total_groups = len(groups)
    t_expand = time.perf_counter() - t_expand_start
    try:
        log_fn(f"TIMING expand: {t_expand:.3f}s")
    except Exception:
        pass
    # Merge groups that share the same logical group name (e.g. same
    # semantic key). Scanner can produce separate groups that nevertheless
    # map to the same group name; merge them so planning selects exactly one
    # video-set per logical group.
    merged_groups: dict[str, set[str]] = {}
    for group in groups:
        for f in group:
            try:
                gname = get_group_name(f, duptype, file_to_groupkey)
            except Exception:
                gname = os.path.basename(f)
            merged_groups.setdefault(gname, set()).add(f)
    groups = [sorted(v) for v in merged_groups.values()]
    total_groups = len(groups)

    # Precompute basename/stem/dir for all files in the (possibly expanded and merged) groups
    all_files = [f for g in groups for f in g]
    basename_map: dict[str, str] = {f: os.path.basename(f) for f in all_files}
    stem_map: dict[str, str] = {f: match_suffix(basename_map[f])[0] for f in all_files}
    dir_map: dict[str, str] = {f: os.path.dirname(f) for f in all_files}

    # (No per-group keep tracking here; groups have been merged so planner
    # will naturally select at most one representative per logical group.)

    # Determine which stems actually contain a video file in the (possibly
    # expanded) groups. We only prefetch metadata for input files whose
    # stem appears in a group that contains a video file — otherwise the
    # group will be classified as NO_VIDEO and full metadata isn't needed.
    video_stems = set()
    for f in all_files:
        try:
            if str(f).lower().endswith(VIDEO_SUFFIXES):
                video_stems.add(match_suffix(os.path.basename(f))[0])
        except Exception:
            pass

    # Fetch metadata once for the originally passed-in files whose stems
    # correspond to groups containing video files.
    # Probe metadata for all originally provided input files that are not cached.
    # Previously we limited probing to stems that contained video files; that
    # skipped probing .log inputs. The user requires that get_video_md be used
    # for all input paths (no placeholders), so probe them unconditionally.
    global_uncached = [f for f in dict.fromkeys(input_files) if f not in film_info_cache]
    if global_uncached:
        # Re-read the log_include terms once per run so MongoDB changes apply.
        config.invalidate_log_include()
        t_fetch_start = time.perf_counter()
        probe_total = len(global_uncached)

        def _probe_cb(path: str, idx: int) -> None:
            if probe_progress_cb is not None:
                probe_progress_cb(path, idx, probe_total)

        try:
            for rec in get_video_md(global_uncached, log_fn=log_fn, progress_cb=_probe_cb):
                film_info_cache[rec.file] = rec
        except Exception:
            # Keep going even if metadata probing fails for some files
            pass
        t_fetch = time.perf_counter() - t_fetch_start
        film_info_accumulator += t_fetch
        try:
            log_fn(f"TIMING prefetch: {t_fetch:.3f}s for {len(global_uncached)} files")
        except Exception:
            pass

    # Build a stem -> representative FileRecord map from the probed files
    # so we can apply full metadata to unprobed siblings sharing the same stem.
    stem_prefetched: dict[str, FileRecord] = {}
    try:
        for rec in list(film_info_cache.values()):
            stem = match_suffix(os.path.basename(rec.file))[0]
            # Prefer entries that actually have useful media metadata
            if rec.video_exists and (rec.resolution is not None or rec.video_duration is not None or rec.multichannel is not None):
                if stem not in stem_prefetched:
                    stem_prefetched[stem] = rec
    except Exception:
        stem_prefetched = {}
    # Build a map of the originally prefetched paths -> FileRecord so we can
    # directly lookup by the exact paths that were passed into build_move_plan.
    prefetch_by_path: dict[str, FileRecord] = {rec.file: rec for rec in film_info_cache.values() if rec.file in input_files}

    for group_idx, group in enumerate(groups):
        # Build FileRecords for this group (with caching)
        records: list[FileRecord] = []
        # At this point `film_info_cache` already contains metadata for all
        # uncached paths (fetched once above). Build `records` from the cache.
        for f in group:
            # Use cached metadata when available. If the (expanded) sibling
            # wasn't part of the original input set, create a lightweight
            # placeholder FileRecord so planning can continue without probing.
            rec = film_info_cache.get(f)
            if rec is None:
                # First try direct lookup by expected .log path (same dir, stem + '.log')
                stem = stem_map.get(f, match_suffix(os.path.basename(f))[0])
                dirpath = dir_map.get(f, os.path.dirname(f))
                candidates: list[str] = []
                try:
                    candidates.append(os.path.join(dirpath, stem + ".log"))
                except Exception:
                    pass
                # Also consider any originally prefetched input files that share the same stem
                for p in input_files:
                    if match_suffix(os.path.basename(p))[0] == stem:
                        candidates.append(p)

                rep: FileRecord | None = None
                for cand in candidates:
                    rep = prefetch_by_path.get(cand) or film_info_cache.get(cand)
                    if rep is not None:
                        break

                if rep is not None:
                    # Carry over *every* field from the stem's representative so
                    # a newly added FileRecord field cannot silently be forgotten
                    # here (that is how log_include_match ended up as None).
                    rec = dataclasses.replace(rep, file=f)
                else:
                    exists = os.path.exists(f)
                    mod_date = None
                    try:
                        if exists:
                            mod_date = os.path.getmtime(f)
                    except Exception:
                        mod_date = None
                    rec = FileRecord(file=f, video_exists=exists, mod_date=mod_date)
                film_info_cache[f] = rec
            records.append(rec)

        valid_records = [r for r in records if r.video_exists]

        # Also update progress at group boundary in case some groups had no
        # uncached files (ensures steady progress even when cached entries are used).
        if progress_cb is not None:
            # Report planning progress as groups processed / total groups.
            progress_cb(group_idx + 1, total_groups)

        # Case: no video exists for any file in the group
        if not valid_records:
            for r in records:
                group_name = get_group_name(r.file, duptype, file_to_groupkey)
                files_to_move[r.file] = MoveAction(novideo_target, "NO_VIDEO", group_name, resolution=r.resolution)
            continue

        if keep_resolution_audio_variants:
            representatives = select_variant_representatives(
                valid_records,
                max_duration_diff_longer=max_duration_diff_longer,
                max_duration_diff_shorter=max_duration_diff_shorter,
                selection_priorities=selection_priorities,
                max_errors_when_mc=max_errors_when_mc,
            )
        else:
            representatives = [
                select_best_film(
                    valid_records,
                    max_duration_diff_longer=max_duration_diff_longer,
                    max_duration_diff_shorter=max_duration_diff_shorter,
                    selection_priorities=selection_priorities,
                    max_errors_when_mc=max_errors_when_mc,
                )
            ]

        kept_by_key: dict[tuple[str, str], FileRecord] = {}
        for representative in representatives:
            representative_stem = stem_map.get(
                representative.file,
                match_suffix(os.path.basename(representative.file))[0],
            )
            representative_dir = os.path.dirname(representative.file)
            kept_by_key.setdefault((representative_dir, representative_stem), representative)

        for r in records:
            src = r.file
            group_name = get_group_name(src, duptype, file_to_groupkey)
            src_stem = stem_map.get(src, match_suffix(os.path.basename(src))[0])
            src_dir = dir_map.get(src, os.path.dirname(src))
            rep = kept_by_key.get((src_dir, src_stem))

            # KEEP only the selected representative file and its siblings in
            # the same directory. Files in other directories with the same stem
            # are treated as DUPLICATE.
            if rep is not None:
                base_action = "KEEP_MC" if getattr(rep, "multichannel", False) else "KEEP"
                has_errors = getattr(rep, "error_count", None) is not None and getattr(rep, "error_count", 0) > 0
                has_duration_values = getattr(rep, "video_duration", None) is not None and getattr(rep, "rec_duration", None) is not None
                is_too_long = has_duration_values and (rep.video_duration - rep.rec_duration) > max_duration_diff_longer
                is_too_short = has_duration_values and (rep.video_duration - rep.rec_duration) < -max_duration_diff_shorter

                if is_too_long:
                    action = f"{base_action}_WITH_LONGER_DURATION"
                elif is_too_short:
                    action = f"{base_action}_WITH_SHORTER_DURATION"
                elif has_errors:
                    action = f"{base_action}_WITH_ERRORS"
                else:
                    action = base_action

                key = (action, src)
                if key not in already_logged:
                    file_size = _get_file_size(src)

                    # Representative resolution/audio/length/errors come from rep
                    if getattr(rep, "resolution", None) is not None:
                        if rep.resolution >= 1080:
                            res_str = "1080"
                        elif rep.resolution >= 720:
                            res_str = "720"
                        else:
                            res_str = "unknown"
                    else:
                        res_str = "unknown"

                    if getattr(rep, "audio_format", None):
                        audio_str = rep.audio_format
                    elif getattr(rep, "multichannel", None) is True:
                        audio_str = "MC"
                    elif getattr(rep, "multichannel", None) is False:
                        audio_str = "Stereo"
                    else:
                        audio_str = "unknown"

                    length_flag = ""
                    if has_duration_values:
                        if is_too_long:
                            length_flag = "longer"
                        elif is_too_short:
                            length_flag = "shorter"
                        else:
                            length_flag = "ok"

                    err_count = rep.error_count if getattr(rep, "error_count", None) is not None else 0

                    # For KEEP lines include a reason in the found_path column
                    if keep_resolution_audio_variants:
                        competitors = [
                            candidate
                            for candidate in valid_records
                            if candidate.file != rep.file
                            and variant_bucket(candidate) == variant_bucket(rep)
                        ]
                    else:
                        competitors = [
                            candidate for candidate in valid_records if candidate.file != rep.file
                        ]

                    reason = determine_keep_reason(
                        rep,
                        competitors,
                        selection_priorities or DEFAULT_SELECTION_PRIORITIES,
                        max_errors_when_mc,
                        max_duration_diff_longer,
                        max_duration_diff_shorter,
                    )
                    log_fn(f"[{action}]\t{group_name}\t{src}\t{reason}\t{res_str}\t{audio_str}\t{length_flag}\t{err_count}")
                    action_counter[action] += 1
                    size_counter[action] += file_size
                    # record resolution counters for kept files
                    res = rep.resolution if getattr(rep, "resolution", None) is not None else 0
                    resolution_by_action[action][res] += 1
                    resolution_size_by_action[action][res] += file_size
                    # record attribute flags for this file
                    attrs: list[str] = []
                    if getattr(rep, "audio_format", None):
                        attrs.append(rep.audio_format)
                    if rep.multichannel:
                        attrs.append("MC")
                    if rep.error_count is not None and rep.error_count > 0:
                        attrs.append("ERRORS")
                    if has_duration_values and is_too_long:
                        attrs.append("LONGER")
                    if has_duration_values and is_too_short:
                        attrs.append("SHORTER")
                    if rep.resolution is not None:
                        if rep.resolution >= 1080:
                            attrs.append("1080")
                        elif rep.resolution >= 720:
                            attrs.append("720")
                    # mark as KEEP so we get cross-counts with other attributes
                    attrs.append("KEEP")
                    # ensure attributes are unique to avoid double-counting
                    attrs = list(dict.fromkeys(attrs))
                    for a in attrs:
                        for b in attrs:
                            attr_matrix[a][b] += 1
                    already_logged.add(key)
                continue

            # Determine move destination
            has_errors = r.error_count is not None and r.error_count > 0
            has_duration_values = r.video_duration is not None and r.rec_duration is not None
            is_too_long = has_duration_values and (r.video_duration - r.rec_duration) > max_duration_diff_longer
            is_too_short = has_duration_values and (r.video_duration - r.rec_duration) < -max_duration_diff_shorter

            if not r.video_exists:
                dst_root = novideo_target
                action = "NO_VIDEO"
            elif is_too_long:
                dst_root = error_target
                action = "DUPLICATE_WITH_LONGER_DURATION"
            elif is_too_short:
                dst_root = error_target
                action = "DUPLICATE_WITH_SHORTER_DURATION"
            elif not r.multichannel and has_errors:
                dst_root = error_target
                action = "DUPLICATE_WITH_ERRORS"
            elif r.multichannel and has_errors:
                dst_root = error_target
                action = "DUPLICATE_WITH_ERRORS_MC"
            else:
                dst_root = target_root
                action = "DUPLICATE"

            files_to_move[src] = MoveAction(dst_root, action, group_name, resolution=r.resolution)
            # Collect attributes for moved files to be counted in execute_move_plan
            attrs_move: list[str] = []
            if r.audio_format:
                attrs_move.append(r.audio_format)
            if r.multichannel:
                attrs_move.append("MC")
            if r.error_count is not None and r.error_count > 0:
                attrs_move.append("ERRORS")
            if has_duration_values and is_too_long:
                attrs_move.append("LONGER")
            if has_duration_values and is_too_short:
                attrs_move.append("SHORTER")
            # mark presence of duration values and OK state for files within bounds
            if has_duration_values and not is_too_long and not is_too_short:
                attrs_move.append("OK")
            if r.resolution is not None:
                if r.resolution >= 1080:
                    attrs_move.append("1080")
                elif r.resolution >= 720:
                    attrs_move.append("720")
            attrs_move.append("DUPLICATE")
            # ensure attributes are unique before storing to avoid duplicates
            attrs_move = list(dict.fromkeys(attrs_move))
            attrs_by_file[src] = attrs_move
            # record numeric error count for this file to be used during execute
            errors_by_file[src] = r.error_count if r.error_count is not None else 0

    t_total = time.perf_counter() - t_build_start
    try:
        log_fn(f"TIMING probes_total: {film_info_accumulator:.3f}s build_total: {t_total:.3f}s")
    except Exception:
        pass
    return (
        files_to_move,
        action_counter,
        size_counter,
        resolution_by_action,
        resolution_size_by_action,
        attr_matrix,
        attrs_by_file,
        errors_by_file,
    )


def execute_move_plan(
    files_to_move: dict[str, MoveAction],
    source_root: str,
    mode: str,
    action_counter: Counter,
    log_fn: Callable[[str], None],
    progress_cb: Callable[[int, int], None] | None = None,
    size_counter: Counter | None = None,
    attrs_by_file: dict[str, list[str]] | None = None,
    errors_by_file: dict[str, int] | None = None,
) -> tuple[dict[str, Counter], dict[str, Counter], dict[str, Counter]]:
    """Execute or dry-run the move plan."""
    if size_counter is None:
        size_counter = Counter()
    # Per-action resolution counters: action -> Counter(resolution->count)
    from collections import defaultdict

    resolution_by_action: dict[str, Counter] = defaultdict(Counter)
    resolution_size_by_action: dict[str, Counter] = defaultdict(Counter)
    attr_matrix: dict[str, Counter] = defaultdict(Counter)
    sorted_items = sorted(files_to_move.items())
    total = len(sorted_items)
    for idx, (file_path, move) in enumerate(sorted_items):
        rel = os.path.relpath(file_path, source_root)
        dst = os.path.join(move.dst_root, rel)

        file_size = _get_file_size(file_path)
        # Append error count for moves when available
        err_count = errors_by_file.get(file_path, 0) if errors_by_file is not None else 0
        # Build appended attribute columns for moved files: resolution, audio, length_flag, errors
        # Start with attrs coming from attrs_by_file (if provided)
        attrs_move = []
        if attrs_by_file and file_path in attrs_by_file:
            attrs_move.extend(attrs_by_file[file_path])
        # Normalize resolution
        if getattr(move, "resolution", None) is not None:
            if move.resolution >= 1080:
                res_str = "1080"
            elif move.resolution >= 720:
                res_str = "720"
            else:
                res_str = "unknown"
        else:
            res_str = "unknown"

        audio_format = next(
            (a for a in attrs_move if isinstance(a, str) and "." in a and a[0].isdigit()),
            None,
        )
        if audio_format:
            audio_str = audio_format
        elif "MC" in attrs_move:
            audio_str = "MC"
        elif attrs_move:
            audio_str = "Stereo"
        else:
            audio_str = "unknown"

        length_flag = ""
        if "LONGER" in attrs_move:
            length_flag = "longer"
        elif "SHORTER" in attrs_move:
            length_flag = "shorter"
        elif "OK" in attrs_move:
            length_flag = "ok"

        # err_count is numeric
        # Log with destination and appended attributes
        log_fn(f"[{move.action}]\t{move.group_name}\t{file_path}\t{dst}\t{res_str}\t{audio_str}\t{length_flag}\t{err_count}")
        action_counter[move.action] += 1
        size_counter[move.action] += file_size
        # Only count resolution and attributes for actual video files.
        if str(file_path).lower().endswith(VIDEO_SUFFIXES):
            # Track resolution distribution per action (use 0 for unknown)
            res = move.resolution if getattr(move, "resolution", None) is not None else 0
            resolution_by_action[move.action][res] += 1
            resolution_size_by_action[move.action][res] += file_size
        # attributes for moved file: prefer attrs_by_file from build, but ensure resolution/DUPLICATE tags present
        attrs_move = []
        if attrs_by_file and file_path in attrs_by_file:
            attrs_move.extend(attrs_by_file[file_path])
            # If move.resolution is not available, don't trust resolution tags coming
            # from attrs_by_file (these can be sidecar/meta files). Remove them so
            # resolution counts come only from `move.resolution`.
            if getattr(move, "resolution", None) is None:
                attrs_move = [a for a in attrs_move if a not in ("720", "1080")]
        # normalize resolution tag: remove any existing resolution tags
        # then append the correct tag from move.resolution (if available).
        attrs_move = [a for a in attrs_move if a not in ("720", "1080")]
        if move.resolution is not None:
            if move.resolution >= 1080:
                attrs_move.append("1080")
            elif move.resolution >= 720:
                attrs_move.append("720")
        # ensure DUPLICATE tag
        if "DUPLICATE" not in attrs_move and move.action.startswith("DUPLICATE"):
            attrs_move.append("DUPLICATE")
        # ensure uniqueness before counting to avoid accidental duplicates
        attrs_move = list(dict.fromkeys(attrs_move))
        # Only include attribute counts for actual video files
        if str(file_path).lower().endswith(VIDEO_SUFFIXES):
            for a in attrs_move:
                for b in attrs_move:
                    attr_matrix[a][b] += 1

        if progress_cb is not None:
            progress_cb(idx + 1, total)

        if mode == "m":
            # Establish the resolved source path before any permission copying
            # or destination access so a previous iteration's path can never leak.
            src_to_move = file_path
            exists = os.path.exists(file_path)
            # If source doesn't exist, attempt a case-insensitive resolution
            # in the parent directory (handles Windows/Samba case mismatches).
            if not exists:
                parent = os.path.dirname(file_path) or os.path.sep
                base = os.path.basename(file_path)
                try:
                    for entry in os.listdir(parent):
                        if entry.lower() == base.lower():
                            candidate = os.path.join(parent, entry)
                            log_fn(f"[CHECK_RESOLVE]\t{move.group_name}\t{file_path}\tresolved_to={candidate}")
                            src_to_move = candidate
                            exists = True
                            break
                except Exception as e:
                    log_fn(f"[CHECK_RESOLVE_FAIL]\t{move.group_name}\t{file_path}\t{e}")
            dst_dir = os.path.dirname(dst)
            os.makedirs(dst_dir, exist_ok=True)
            ensure_output_permissions(dst_dir, is_dir=True)
            # Attempt to copy permissions from the source directory to the
            # newly created destination directory so mirrored structure keeps
            # the same POSIX mode/ownership when possible.
            try:
                from avior_dedup.permissions import copy_dir_permissions

                src_dir_perm = os.path.dirname(src_to_move)
                copy_dir_permissions(src_dir_perm, dst_dir)
            except Exception:
                pass
            try:
                if not os.path.exists(dst):
                    try:
                        if not os.path.exists(src_to_move):
                            # Source still missing — log and continue
                            log_fn(f"[ERROR_MOVE]\t{move.group_name}\t{src_to_move}\t{dst}\t[WinError 2] The system cannot find the file specified")
                            action_counter["ERROR_MOVE"] += 1
                        else:
                            # If resolution changed, adjust size counters to reflect actual file
                            actual_size = _get_file_size(src_to_move)
                            if actual_size != file_size:
                                delta = actual_size - file_size
                                size_counter[move.action] += delta
                                # also adjust resolution_size_by_action if applicable
                                if str(src_to_move).lower().endswith(VIDEO_SUFFIXES):
                                    res = move.resolution if getattr(move, "resolution", None) is not None else 0
                                    resolution_size_by_action[move.action][res] += delta

                            moved_ok, kind = safe_move_file(src_to_move, dst, log_fn)
                            if moved_ok:
                                ensure_output_permissions(dst, is_dir=False)
                            elif kind == "conflict":
                                log_fn(f"[SKIP_EXISTS]\t{move.group_name}\t{dst}")
                                action_counter["SKIP_EXISTS"] += 1
                            else:
                                log_fn(f"[ERROR_MOVE]\t{move.group_name}\t{src_to_move}\t{dst}\t{kind}")
                                action_counter["ERROR_MOVE"] += 1
                    except OSError as e:
                        # OS errors (permissions, etc.) — log and continue
                        log_fn(f"[ERROR_MOVE]\t{move.group_name}\t{src_to_move}\t{dst}\t{e}")
                        action_counter["ERROR_MOVE"] += 1
                else:
                    log_fn(f"[SKIP_EXISTS]\t{move.group_name}\t{dst}")
                    action_counter["SKIP_EXISTS"] += 1
            except Exception as e:
                # Catch-all to prevent aborting the run; log and continue
                log_fn(f"[ERROR_MOVE]\t{move.group_name}\t{file_path}\t{dst}\t{e}")
                action_counter["ERROR_MOVE"] += 1
    return resolution_by_action, resolution_size_by_action, attr_matrix
