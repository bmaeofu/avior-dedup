from __future__ import annotations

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
from avior_dedup.dedup.scanner import MediaProbe, get_video_md, make_media_probe, recording_key
from avior_dedup import config, permissions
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
    return record.resolution, record.audio_format or "unknown"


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


_VIDEO_SUFFIXES_FOLDED = frozenset(suffix.casefold() for suffix in VIDEO_SUFFIXES)


def _video_attrs(
    height: str, audio: str, length: str, errors: int, action: str,
) -> list[str]:
    """Each attribute contributes at most once to a video's cross-tab."""
    if action.startswith("KEEP"):
        action = "KEEP"
    elif action.startswith("DUPLICATE"):
        action = "DUPLICATE"
    return list(dict.fromkeys((
        height, audio, "ERRORS" if errors else "OK", length.upper() or "OK", action,
    )))


def _count_video(
    action: str,
    resolution: int | None,
    size: int,
    attrs: list[str],
    counts: dict[str, Counter],
    sizes: dict[str, Counter],
    matrix: dict[str, Counter],
) -> None:
    counts[action][resolution or 0] += 1
    sizes[action][resolution or 0] += size
    for attr in attrs:
        matrix[attr].update(attrs)


def _seed_tier(path: str) -> tuple[int, str]:
    """Order seed candidates for one recording identity.

    Plain ``<stem>.log`` first, then any other log variant, then the video,
    then any remaining file; lexical order within each tier.
    """
    name = os.path.basename(path)
    suffix = match_suffix(name)[1].casefold()
    if suffix == ".log":
        tier = 0
    elif suffix.endswith(".log"):
        tier = 1
    elif suffix in _VIDEO_SUFFIXES_FOLDED:
        tier = 2
    else:
        tier = 3
    return tier, name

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
    *,
    probe: MediaProbe | None = None,
) -> tuple[
    dict[str, MoveAction],
    Counter,
    Counter,
    dict[str, Counter],
    dict[str, Counter],
    dict[str, Counter],
    dict[str, list[str]],
    dict[str, int],
]:
    """Decide what to do with each file.

    Each input group is planned independently: recordings are never merged
    across groups by display name. Every recording identity —
    ``(directory, exact stem)`` from
    :func:`avior_dedup.dedup.scanner.recording_key` — is expanded once from
    the actual directory listing (recognized suffixes only, on-disk spelling
    preserved) and analysed once: exactly one seed per identity is probed via
    ``get_video_md`` and that record is used for the identity's whole sibling
    set. A record is never borrowed from a same-named recording in another
    directory, and a failed bulk probe or a missing returned record stops
    planning before any move is planned.

    Returns (files_to_move, action_counter, size_counter, resolution_by_action,
    resolution_size_by_action, attr_matrix, attrs_by_file, errors_by_file).
    """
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

    t_build_start = time.perf_counter()
    film_info_accumulator = 0.0
    # Cache directory listings; an unreadable directory propagates its OSError
    # instead of silently planning an incomplete sibling set.
    dir_listing_cache: dict[str, set[str]] = {}

    def _dir_listing(dirpath: str) -> set[str]:
        if dirpath not in dir_listing_cache:
            dir_listing_cache[dirpath] = set(os.listdir(dirpath))
        return dir_listing_cache[dirpath]

    def _identity_files(key: tuple[str, str]) -> list[str]:
        """Return every recognized sibling of one recording identity.

        Matching runs against the actual directory entries via ``match_suffix``
        so the on-disk spelling is preserved; files with an unrecognized suffix
        are never added as move targets.
        """
        dirpath, stem = key
        files: list[str] = []
        for name in _dir_listing(dirpath):
            entry_stem, suffix = match_suffix(name)
            if entry_stem == stem and suffix in ALL_SUFFIXES:
                files.append(os.path.join(dirpath, name))
        return sorted(files)

    # Resolve recording identities per group. Groups stay independent; within
    # each identity one seed is kept (plain log, then other log, then video,
    # then any remaining file; lexical order within each tier).
    group_identities: list[dict[tuple[str, str], str]] = []
    seed_by_key: dict[tuple[str, str], str] = {}
    t_expand_start = time.perf_counter()
    for group in groups:
        identities: dict[tuple[str, str], str] = {}
        for f in group:
            key = recording_key(f)
            current = identities.get(key)
            if current is None or _seed_tier(f) < _seed_tier(current):
                identities[key] = f
        if identities:
            group_identities.append(identities)
            for key, f in identities.items():
                current = seed_by_key.get(key)
                if current is None or _seed_tier(f) < _seed_tier(current):
                    seed_by_key[key] = f
    t_expand = time.perf_counter() - t_expand_start
    try:
        log_fn(f"TIMING expand: {t_expand:.3f}s")
    except Exception:
        pass

    # One metadata analysis per recording identity: probe exactly one seed
    # per identity and use that record for the identity's entire sibling set.
    record_by_key: dict[tuple[str, str], FileRecord] = {}
    probe_paths = list(dict.fromkeys(seed_by_key.values()))
    if probe_paths:
        # Re-read the log_include terms once per run so MongoDB changes apply.
        config.invalidate_log_include()
        t_fetch_start = time.perf_counter()
        probe_total = len(probe_paths)

        def _probe_cb(path: str, idx: int) -> None:
            if probe_progress_cb is not None:
                probe_progress_cb(path, idx, probe_total)

        record_by_seed: dict[str, FileRecord] = {}
        if probe is None:
            probe = make_media_probe()
        for rec in get_video_md(probe_paths, log_fn=log_fn, progress_cb=_probe_cb, probe=probe):
            record_by_seed[rec.file] = rec
        t_fetch = time.perf_counter() - t_fetch_start
        film_info_accumulator += t_fetch
        try:
            log_fn(f"TIMING prefetch: {t_fetch:.3f}s for {probe_total} recordings")
        except Exception:
            pass
        for key, seed in seed_by_key.items():
            rec = record_by_seed.get(seed)
            if rec is None:
                # Never fabricate a record (e.g. video_exists inferred from a
                # sidecar's existence): stop before any move is planned.
                raise RuntimeError(f"Metadata analysis returned no record for {seed}")
            record_by_key[key] = rec

    total_groups = len(group_identities)
    for group_idx, identities in enumerate(group_identities):
        if progress_cb is not None:
            # Report planning progress as groups processed / total groups.
            progress_cb(group_idx + 1, total_groups)

        keys = list(identities)
        records = [record_by_key[key] for key in keys]
        valid_records = [r for r in records if r.video_exists]

        if not valid_records:
            representatives = []
        elif keep_resolution_audio_variants:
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
            kept_by_key.setdefault(recording_key(representative.file), representative)

        # One keep reason per selected recording, computed once against the
        # other recordings of the same bucket (all competitors when variants
        # are off) and mapped back to every sibling of that recording.
        reason_by_key: dict[tuple[str, str], str] = {}
        for key, rep in kept_by_key.items():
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
            reason_by_key[key] = determine_keep_reason(
                rep,
                competitors,
                selection_priorities or DEFAULT_SELECTION_PRIORITIES,
                max_errors_when_mc,
                max_duration_diff_longer,
                max_duration_diff_shorter,
            )

        for key in keys:
            rec = record_by_key[key]
            group_name = get_group_name(seed_by_key[key], duptype, file_to_groupkey)
            rep = kept_by_key.get(key)
            identity_files = _identity_files(key)

            res_str = str(rec.resolution or "unknown")
            audio_str = rec.audio_format or "unknown"
            err_count = rec.error_count or 0
            length_flag = ""
            if rec.video_duration is not None and rec.rec_duration is not None:
                difference = rec.video_duration - rec.rec_duration
                if difference > max_duration_diff_longer:
                    length_flag = "longer"
                elif difference < -max_duration_diff_shorter:
                    length_flag = "shorter"
                else:
                    length_flag = "ok"

            if rep is not None:
                action = "KEEP_MC" if rep.multichannel else "KEEP"
                if length_flag in ("longer", "shorter"):
                    action += f"_WITH_{length_flag.upper()}_DURATION"
                elif err_count:
                    action += "_WITH_ERRORS"
                reason = reason_by_key[key]
                attrs = _video_attrs(res_str, audio_str, length_flag, err_count, action)
                for src in identity_files:
                    log_key = (action, src)
                    if log_key in already_logged:
                        continue
                    already_logged.add(log_key)
                    file_size = _get_file_size(src)
                    log_fn(f"[{action}]\t{group_name}\t{src}\t{reason}\t{res_str}\t{audio_str}\t{length_flag}\t{err_count}")
                    action_counter[action] += 1
                    size_counter[action] += file_size
                    if src.lower().endswith(VIDEO_SUFFIXES):
                        _count_video(
                            action, rep.resolution, file_size, attrs,
                            resolution_by_action, resolution_size_by_action, attr_matrix,
                        )
                continue

            if not rec.video_exists:
                dst_root = novideo_target
                action = "NO_VIDEO"
            elif length_flag in ("longer", "shorter"):
                dst_root = error_target
                action = f"DUPLICATE_WITH_{length_flag.upper()}_DURATION"
            elif err_count:
                dst_root = error_target
                action = "DUPLICATE_WITH_ERRORS_MC" if rec.multichannel else "DUPLICATE_WITH_ERRORS"
            else:
                dst_root = target_root
                action = "DUPLICATE"

            attrs_move = [res_str, "NO_VIDEO" if not rec.video_exists else "DUPLICATE"]
            if rec.audio_format:
                attrs_move.append(rec.audio_format)
            if length_flag:
                attrs_move.append(length_flag.upper())
            if err_count:
                attrs_move.append("ERRORS")
            for src in identity_files:
                files_to_move[src] = MoveAction(dst_root, action, group_name, resolution=rec.resolution)
                attrs_by_file[src] = attrs_move
                errors_by_file[src] = err_count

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


def _move_one(
    source: str, dst: str, move: MoveAction, log_fn: Callable[[str], None],
) -> tuple[str, int, str]:
    """Return the sole outcome, resolved source size and destination detail."""
    size = 0
    try:
        if not os.path.exists(source):
            parent = os.path.dirname(source) or os.curdir
            name = os.path.basename(source).lower()
            for entry in os.listdir(parent):
                if entry.lower() == name:
                    resolved = os.path.join(parent, entry)
                    log_fn(f"[CHECK_RESOLVE]\t{move.group_name}\t{source}\tresolved_to={resolved}")
                    source = resolved
                    break

        size = os.path.getsize(source)
        if os.path.lexists(dst):
            return "SKIP_EXISTS", size, dst

        dst_dir = os.path.dirname(dst)
        os.makedirs(dst_dir, exist_ok=True)
        ensure_output_permissions(dst_dir, is_dir=True)
        permissions.copy_dir_permissions(os.path.dirname(source), dst_dir)
        moved, kind = safe_move_file(source, dst, log_fn)
    except OSError as exc:
        return "ERROR_MOVE", size, f"{dst}: {exc}"

    if moved:
        ensure_output_permissions(dst, is_dir=False)
        return move.action, size, dst
    if kind == "conflict":
        return "SKIP_EXISTS", size, dst
    return "ERROR_MOVE", size, f"{dst}: {kind}"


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
    resolution_by_action: dict[str, Counter] = defaultdict(Counter)
    resolution_size_by_action: dict[str, Counter] = defaultdict(Counter)
    attr_matrix: dict[str, Counter] = defaultdict(Counter)
    total = len(files_to_move)
    for idx, (file_path, move) in enumerate(sorted(files_to_move.items()), 1):
        if progress_cb is not None:
            progress_cb(idx, total)

        dst = os.path.join(move.dst_root, os.path.relpath(file_path, source_root))
        if mode == "m":
            action, file_size, detail = _move_one(file_path, dst, move, log_fn)
        else:
            action, file_size, detail = move.action, _get_file_size(file_path), dst

        attrs = attrs_by_file.get(file_path, ()) if attrs_by_file else ()
        err_count = errors_by_file.get(file_path, 0) if errors_by_file else 0
        res_str = str(move.resolution or "unknown")
        # Recorder layouts include both decimal and raw channel-pair labels.
        audio_str = next((a for a in attrs if re.fullmatch(r"\d+[./]\d+", a)), "unknown")
        length_flag = next((a.lower() for a in attrs if a in ("LONGER", "SHORTER", "OK")), "")
        detail = detail.replace("\t", " ").replace("\r", " ").replace("\n", " ")
        log_fn(f"[{action}]\t{move.group_name}\t{file_path}\t{detail}\t{res_str}\t{audio_str}\t{length_flag}\t{err_count}")
        action_counter[action] += 1
        size_counter[action] += file_size
        if file_path.lower().endswith(VIDEO_SUFFIXES):
            _count_video(
                action, move.resolution, file_size,
                _video_attrs(res_str, audio_str, length_flag, err_count, action),
                resolution_by_action, resolution_size_by_action, attr_matrix,
            )
    return resolution_by_action, resolution_size_by_action, attr_matrix
