"""Orchestration: plan the moves (dry run), then apply the plan (real moves).

The CLI is plan-based: ``run_transfer``/``run_organize`` classify everything and
write ``moveplan.txt`` (one ``<source-video>|<destination-dir>`` line per set);
``--apply`` runs ``apply_plan`` which executes the plan, honours '#'-prefixed
disqualification lines, and resets the plan file to its header.
"""

from __future__ import annotations

import os
import re
import shutil
import tempfile
from collections import Counter
import time
from datetime import datetime
from typing import Callable

from avior_dedup.permissions import copy_dir_permissions
from movie_metadata.metadata import epg_description
from movie_metadata.moves import move_set
from movie_metadata.suffixes import VIDEO_SUFFIXES, strip_to_stem

from .classify import (
    Target,
    classify_organize,
    classify_transfer,
    epg_fields,
    has_episode_marker,
    marker_series_name,
    _match_rule,
)
from .config import Config
from .pool import PoolIndex
from .llm_genre import (
    UNKNOWN,
    build_genre_context,
    genre_llm_configured,
    suggest_genres,
)
from .series import discover_series_dirs, known_series_index, normalize_name, pick_canonical_spelling

PLAN_HEADER = (
    "# move_transcoded move plan — one set per line: <source-video>|<destination-dir>\n"
    "# Disqualify a move by deleting its line or prefixing it with '#'.\n"
)

UNDO_HEADER = (
    "# move_transcoded undo log — one applied set per line: <current-video>|<original-dir>\n"
    "# Restore with: python -m move_transcoded --undo (moves every line back).\n"
)

# Split plan files generated after moveplan.txt is complete: transfer lines by
# destination genre, organize lines by genre root. They are informational
# extracts (.txt) — moveplan.txt alone is consumed by --apply.
SPLIT_PLAN_FILES = {
    "dok": "moveplan_dok.txt",
    "serien": "moveplan_serie.txt",
    "krimi": "moveplan_krimi.txt",
    "musik": "moveplan_musikvideos.txt",
    "unterhaltung": "moveplan_unterhaltung.txt",
}
ORG_SPLIT_PLAN_FILES = {
    "KrimiHD": "moveplan_org_krimi.txt",
    "SerienHD": "moveplan_org_serie.txt",
    "DokHD": "moveplan_org_dok.txt",
    "Unterhaltung, Kabarret & Comedy": "moveplan_org_unterhaltung.txt",
}


def make_logger(log_path: str | None) -> Callable[[str], None]:
    """Return a 2-way logger: print + append to log file (scraper convention)."""

    def log(line: str) -> None:
        if not line:
            print(flush=True)
            if log_path:
                with open(log_path, "a", encoding="utf-8") as fh:
                    fh.write("\n")
            return
        stamped = f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {line}"
        print(stamped, flush=True)
        if log_path:
            with open(log_path, "a", encoding="utf-8") as fh:
                fh.write(stamped + "\n")

    return log

def next_undo_archive_path(undo_path: str) -> str:
    """First free undo_NNN.txt archive name next to ``undo_path``."""
    directory = os.path.dirname(undo_path) or "."
    index = 1
    while os.path.exists(os.path.join(directory, f"undo_{index:03d}.txt")):
        index += 1
    return os.path.join(directory, f"undo_{index:03d}.txt")


def publish_to_be_moved(plan_path: str, log: Callable[[str], None]) -> str | None:
    """Copy the scan plan to the editable apply plan, preserving both files.

    ``moveplan.txt`` remains the immutable scan result. ``to_be_moved.txt`` is
    the working copy; any previous working copy is preserved with an increasing
    numeric suffix before the new plan is copied over it.
    """
    target = os.path.join(os.path.dirname(plan_path), "to_be_moved.txt")
    try:
        if os.path.exists(target):
            directory = os.path.dirname(target)
            index = 1
            while os.path.exists(os.path.join(directory, f"to_be_moved_{index:03d}.txt")):
                index += 1
            os.replace(target, os.path.join(directory, f"to_be_moved_{index:03d}.txt"))
        shutil.copyfile(plan_path, target)
        log(f"PLAN PUBLISHED: {plan_path} -> {target}")
        return target
    except OSError as exc:
        log(f"PLAN PUBLISH ERROR: {exc}")
        return None


def _write_plan(
    plan_path: str, lines: list[str], log: Callable[[str], None], prefix: str
) -> bool:
    """Overwrite the plan file with the header plus the given lines (dry run).

    Returns False (after logging ``<prefix> ERROR``) when the file cannot be
    written — an unwritable plan must not abort the run, the caller counts it
    as a summary error instead.
    """
    try:
        with open(plan_path, "w", encoding="utf-8") as fh:
            fh.write(PLAN_HEADER)
            fh.writelines(line + "\n" for line in lines)
    except OSError as exc:
        log(f"{prefix} ERROR: cannot write plan file {plan_path} ({exc})")
        return False
    return True


def _append_plan(
    plan_path: str, lines: list[str], log: Callable[[str], None], prefix: str
) -> bool:
    """Append lines to the plan file (organize runs after transfer in one dry run).

    Returns False (after logging ``<prefix> ERROR``) when the file cannot be
    written; the caller counts it as a summary error.
    """
    try:
        with open(plan_path, "a", encoding="utf-8") as fh:
            fh.writelines(line + "\n" for line in lines)
    except OSError as exc:
        log(f"{prefix} ERROR: cannot write plan file {plan_path} ({exc})")
        return False
    return True


def _dst_genre_key(cfg: Config, dst: str) -> str | None:
    """Genre key whose target dir the destination falls under, or None."""
    for key, path in cfg.genres.items():
        base = os.path.join(cfg.tv_dir, path)
        if dst == base or dst.startswith(base + os.sep):
            return key
    return None


def _series_dir_of(cfg: Config, dst: str) -> tuple[str, str] | None:
    """(genre path, series dir name) when the destination is a per-series
    subdir under a genre root; None for flat genre roots themselves."""
    key = _dst_genre_key(cfg, dst)
    if key is None:
        return None
    genre_path = cfg.genres[key]
    base = os.path.join(cfg.tv_dir, genre_path)
    if dst == base or not dst.startswith(base + os.sep):
        return None
    return genre_path, dst[len(base) + len(os.sep):]


def canonicalize_plan_lines(
    lines: list[str], cfg: Config, existing: dict[str, str]
) -> list[str]:
    """Rewrite series-subdir spellings so one case-insensitive name maps to
    ONE directory across the whole plan.

    ``existing`` maps normalize_name(series) -> authoritative spelling (real
    dirs, or a previous phase's choice); it always wins. Otherwise
    ``pick_canonical_spelling`` picks a mixed-case variant over all-caps /
    all-lower filename artifacts. Linux is case-sensitive, so without this
    'ROTE ROSEN' / 'Rote Rosen' / 'rote rosen' become three directories.
    """
    parsed: list[tuple[str, str, tuple[str, str] | None]] = []
    groups: dict[tuple[str, str], list[str]] = {}
    for line in lines:
        src, dst = line.split("|", 1)
        info = _series_dir_of(cfg, dst)
        parsed.append((src, dst, info))
        if info is not None:
            genre_path, series = info
            groups.setdefault((genre_path, normalize_name(series)), []).append(series)
    chosen = {
        gkey: pick_canonical_spelling(variants, existing)
        for gkey, variants in groups.items()
    }
    out: list[str] = []
    for src, dst, info in parsed:
        if info is not None:
            genre_path, series = info
            canonical = chosen[(genre_path, normalize_name(series))]
            if canonical != series:
                dst = os.path.join(cfg.tv_dir, genre_path, canonical)
        out.append(f"{src}|{dst}")
    return out


def _existing_spellings(
    known_dirs: dict[str, tuple[str, str]],
    extra_lines: list[str] | None = None,
    cfg: Config | None = None,
) -> dict[str, str]:
    """normalize_name(series) -> authoritative spelling, from real dirs and
    (optionally) series dirs already present in an existing plan file."""
    existing = {norm: original for norm, (_root, original) in known_dirs.items()}
    if extra_lines and cfg is not None:
        for line in extra_lines:
            if "|" not in line or line.lstrip().startswith("#"):
                continue
            _src, dst = line.rstrip("\r\n").split("|", 1)
            info = _series_dir_of(cfg, dst)
            if info is not None:
                _genre_path, series = info
                existing.setdefault(normalize_name(series), series)
    return existing


def write_split_plans(
    cfg: Config, plan_path: str, log: Callable[[str], None]
) -> None:
    """After moveplan.txt is complete, split it into per-category files:
    ``moveplan_dok|serie|krimi|musikvideos`` (transfer lines by destination
    genre) and ``moveplan_org_dok|org_serie|org_krimi`` (organize lines by root)."""
    try:
        with open(plan_path, encoding="utf-8") as fh:
            raw_lines = fh.read().splitlines()
    except OSError as exc:
        log(f"PLAN SPLIT ERROR: cannot read {plan_path} ({exc})")
        return

    buckets: dict[str, list[str]] = {
        name: [] for name in (*SPLIT_PLAN_FILES.values(), *ORG_SPLIT_PLAN_FILES.values())
    }
    org_bases = {
        os.path.join(cfg.tv_dir, d): name for d, name in ORG_SPLIT_PLAN_FILES.items()
    }
    source_dirs = [os.path.join(cfg.media_root, p) for p in cfg.source_dirs.values()]

    for raw in raw_lines:
        line = raw.strip()
        if not line or line.startswith("#") or "|" not in line:
            continue
        src, dst = line.split("|", 1)
        src_norm = os.path.normpath(src)
        # organize lines: source sits under a tv genre root
        org_bucket = next(
            (name for base, name in org_bases.items()
             if src_norm.startswith(base + os.sep)),
            None,
        )
        if org_bucket is not None:
            buckets[org_bucket].append(line)
            continue
        if any(src_norm.startswith(base + os.sep) for base in source_dirs):
            key = _dst_genre_key(cfg, dst)
            name = SPLIT_PLAN_FILES.get(key or "")
            if name:
                buckets[name].append(line)

    counts: list[str] = []
    for name, lines in buckets.items():
        path = os.path.join(os.path.dirname(plan_path), name)
        try:
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(PLAN_HEADER)
                fh.writelines(line + "\n" for line in lines)
            counts.append(f"{name}={len(lines)}")
        except OSError as exc:
            log(f"PLAN SPLIT ERROR: cannot write {path} ({exc})")
    if counts:
        log("PLAN SPLIT: " + " ".join(counts))


def build_pool(cfg: Config, log: Callable[[str], None]) -> PoolIndex:
    """One shared pool index per run — whole top-level genre trees ('DokHD'
    covers 'DokHD1/2/5' etc.) so majority votes see every occurrence."""
    pool_roots = sorted(
        {re.split(r"[/\\]", v)[0] for v in cfg.genres.values()} | set(cfg.organize_dirs)
    )
    root_to_key = {re.split(r"[/\\]", v)[0]: k for k, v in cfg.genres.items()}
    return PoolIndex(cfg.tv_dir, pool_roots, log=log, root_to_key=root_to_key)


def run_transfer(
    cfg: Config, log: Callable[[str], None], plan_path: str, scope: set[str],
    pool: PoolIndex | None = None,
) -> dict:
    """Transfer planning: classify every video in every active source and write
    the move plan (one ``<video>|<dst>`` line per set) to ``plan_path``.

    A missing/unreadable source is logged as ERROR and skipped — one dead
    folder does not stop the rest; ``summary['errors'] > 0`` makes main()
    exit 1.
    """
    started = time.perf_counter()
    known_dirs = discover_series_dirs(cfg.tv_dir, cfg.organize_dirs)
    known_series = known_series_index(cfg.known_series)
    log(f"TRANSFER MODE: planning (dry run)")
    log(
        f"TRANSFER INFO: known series dirs={len(known_dirs)} "
        f"known_series={len(known_series)}"
    )

    # In-memory pool index for the genre-root fallback; shared across phases
    # when the caller passes one in (built lazily on first use, see pool.py).
    if pool is None:
        pool = build_pool(cfg, log)

    summary = {"scanned": 0, "planned": 0, "queued": 0, "skipped": 0,
               "excluded": 0, "out_of_scope": 0, "errors": 0, "llm": 0,
               "weak": 0, "llm_overridden": 0, "by_kind": {}}
    plan_lines: list[str] = []
    # two-pass: first collect EPG titles per video, then classify with the
    # set of repeated titles (series without numeric episode markers)
    title_counts: Counter[str] = Counter()
    pending: list[tuple[str, str, str, str, str]] = []
    queued: list[tuple[str, str, str, str]] = []
    # keyword-only genre guesses: the LLM gets a second opinion before planning
    weak: list[tuple[str, str, str, str, Target]] = []

    for source in cfg.active_sources:
        sub = cfg.source_dirs.get(source, "")
        source_dir = os.path.join(cfg.media_root, sub) if sub else ""
        if not source_dir or not os.path.isdir(source_dir):
            log(f"TRANSFER ERROR: source_dir is not a directory: {source_dir or source}")
            summary["errors"] += 1
            continue

        log(f"TRANSFER MODE: scanning {source_dir}")
        try:
            entries = sorted(os.listdir(source_dir))
        except OSError as exc:
            log(f"TRANSFER ERROR: cannot list {source_dir} ({exc})")
            summary["errors"] += 1
            continue

        for name in entries:
            video_path = os.path.join(source_dir, name)
            if not os.path.isfile(video_path):
                continue  # scratch subdirs are never recursed
            if not name.casefold().endswith(VIDEO_SUFFIXES):
                continue

            summary["scanned"] += 1
            stem = strip_to_stem(name)
            title, info, text = epg_fields(os.path.join(source_dir, stem))
            if title:
                title_counts[title] += 1
            pending.append((video_path, stem, title, info, text))

    scan_finished = time.perf_counter()
    log(f"TRANSFER TIMING: source_scan={scan_finished - started:.3f}s videos={summary['scanned']}")
    # >=2 recordings sharing one EPG Title= are a series without numeric
    # markers ('Wolfssommer - Blutige Spuren - Alte Wunden' etc.); titles of
    # the form 'Prefix: Episode' additionally yield a series prefix
    # ('Arne Dahl: Bußestunde' + 'Arne Dahl: Rosenrot' -> 'Arne Dahl').
    repeated_titles = {t for t, c in title_counts.items() if c >= 2}
    prefix_counts: Counter[str] = Counter()
    # A series-level description signal applies to every episode. DVB/EPG
    # exports are inconsistent: often only one episode contains
    # 'Dokureihe' in Description=.
    description_by_series: dict[str, str] = {}
    for _video_path, _stem, _title, _info, _text in pending:
        series_name = marker_series_name(_stem)
        if series_name:
            key = _match_rule(cfg.description_genre_rules, _text)
            if key is not None:
                description_by_series[series_name.casefold()] = key
    for t in title_counts:
        if ":" in t:
            prefix_counts[t.split(":", 1)[0].strip()] += title_counts[t]
    repeated_prefixes = {p for p, c in prefix_counts.items() if c >= 2}
    description_by_series: dict[str, str] = {}
    for _video_path, _stem, _title, _info, _text in pending:
        _series = marker_series_name(_stem)
        if _series:
            _key = _match_rule(cfg.description_genre_rules, _text)
            if _key is not None:
                description_by_series[_series.casefold()] = _key

    for video_path, stem, title, info, text in pending:
            # epg = Info+Title metadata zone; the full text goes to the
            # description-rule tier (specific event phrases only).
            epg = f"{info} {title}".strip()
            series_name = marker_series_name(stem)
            inherited_description = description_by_series.get(series_name.casefold()) if series_name else None
            classification_text = text
            if inherited_description is not None and _match_rule(cfg.description_genre_rules, text) is None:
                classification_text = f"{text} {inherited_description}"
            target = classify_transfer(
                stem, epg, cfg.tv_dir, known_dirs, cfg,
                known_series=known_series,
                title=title, text=classification_text, pool=pool, repeated_titles=repeated_titles,
                repeated_prefixes=repeated_prefixes,
            )
            summary["by_kind"][target.kind] = summary["by_kind"].get(target.kind, 0) + 1

            # Excluded genres (feature films): recognized but NEVER moved — the
            # user processes them manually after scraping.
            if target.genre in cfg.excluded_genres:
                warn = ""
                if has_episode_marker(stem):
                    # episode markers define a series — exclusion is only
                    # legitimate via an explicit title rule (e.g. KlassiXS)
                    warn = " — WARNING: episode marker present; only an explicit title rule should exclude this"
                log(f"TRANSFER EXCLUDED: {video_path} (genre '{target.genre}' — handled manually after scraping){warn}")
                summary["excluded"] += 1
                continue

            if target.genre is not None and target.genre not in scope:
                log(f"TRANSFER OUT_OF_SCOPE: {video_path} (genre '{target.genre}' not in scope {sorted(scope)})")
                summary["out_of_scope"] = summary.get("out_of_scope", 0) + 1
                continue

            if target.kind == "skip":
                log(f"TRANSFER SKIP: {video_path} ({target.reason})")
                summary["skipped"] += 1
                continue

            if target.kind == "queue":
                # no rule matched: the LLM fallback gets one batched chance
                # further down; without a verdict the file stays in the source.
                queued.append((video_path, stem, epg, epg_description(text)))
                continue

            if target.confidence == "weak":
                # only a keyword heuristic decided this genre — confirm it with
                # the LLM instead of trusting the substring match.
                weak.append((video_path, stem, epg, epg_description(text), target))
                continue

            dst = target.dst_dir
            plan_lines.append(f"{video_path}|{dst}")
            summary["planned"] += 1
            log(f"TRANSFER PLAN: {video_path} -> {dst} ({target.reason})")
    if queued or weak:
        # ONE batched request for everything the rules could not classify AND
        # for every keyword-only genre guess; cached verdicts answer re-scans
        # without any request.
        contexts = {}
        if genre_llm_configured():
            contexts.update({
                normalize_name(stem): build_genre_context(video_path, stem, epg, plot)
                for video_path, stem, epg, plot in queued
            })
            contexts.update({
                normalize_name(stem): build_genre_context(video_path, stem, epg, plot)
                for video_path, stem, epg, plot, _target in weak
            })
        candidates = [(stem, epg, plot) for _path, stem, epg, plot in queued]
        candidates += [
            (stem, epg, plot) for _path, stem, epg, plot, _target in weak
        ]
        verdicts = suggest_genres(candidates, cfg, scope, log, contexts=contexts)

        for video_path, stem, _epg, _plot, target in weak:
            summary["weak"] += 1
            verdict = verdicts.get(normalize_name(stem))
            if verdict is not None and verdict.genre == UNKNOWN:
                summary["queued"] += 1
                log(f"TRANSFER QUEUE: {video_path} (LLM unsure"
                    + (f": {verdict.reason}" if verdict.reason else "")
                    + ") — left in source")
                continue
            if verdict is not None and verdict.genre in cfg.excluded_genres:
                # the model recognized a film/show: those are never moved
                summary["queued"] += 1
                log(f"TRANSFER QUEUE: {video_path} (LLM: "
                    f"'{verdict.genre}' — handled manually after scraping)")
                continue
            if verdict is not None and verdict.genre != target.genre:
                dst = os.path.join(cfg.tv_dir, cfg.genres[verdict.genre])
                summary["llm_overridden"] += 1
                log(f"LLM GENRE OVERRIDE: {stem}: keyword rule "
                    f"'{target.genre}' -> {verdict.label()}")
                reason = (f"LLM genre '{verdict.genre}' overrides keyword rule "
                          f"'{target.genre}'"
                          + (f" — {verdict.reason}" if verdict.reason else ""))
            elif verdict is not None:
                dst = target.dst_dir
                reason = (f"{target.reason} — LLM bestätigt"
                          + (f": {verdict.reason}" if verdict.reason else ""))
            elif cfg.weak_genre_fallback == "queue":
                summary["queued"] += 1
                log(f"TRANSFER QUEUE: {video_path} (keyword guess "
                    f"'{target.genre}' unconfirmed) — left in source")
                continue
            else:
                dst = target.dst_dir
                reason = f"{target.reason} — keyword guess, unverified"
            plan_lines.append(f"{video_path}|{dst}")
            summary["planned"] += 1
            log(f"TRANSFER PLAN: {video_path} -> {dst} ({reason})")

        for video_path, stem, _epg, _plot in queued:
            verdict = verdicts.get(normalize_name(stem))
            if verdict is not None and verdict.genre in cfg.excluded_genres:
                summary["queued"] += 1
                log(f"TRANSFER QUEUE: {video_path} (LLM: "
                    f"'{verdict.genre}' — handled manually after scraping)")
                continue
            if verdict is not None and verdict.genre == UNKNOWN:
                summary["queued"] += 1
                log(f"TRANSFER QUEUE: {video_path} (LLM unsure"
                    + (f": {verdict.reason}" if verdict.reason else "")
                    + ") — left in source")
                continue
            if verdict is None:
                summary["queued"] += 1
                log(
                    f"TRANSFER QUEUE: {video_path} (no rule matched) — left in "
                    "source; re-run after config/LLM fixes"
                )
                continue
            dst = os.path.join(cfg.tv_dir, cfg.genres[verdict.genre])
            plan_lines.append(f"{video_path}|{dst}")
            summary["planned"] += 1
            summary["llm"] += 1
            log(f"TRANSFER PLAN: {video_path} -> {dst} "
                f"(LLM genre '{verdict.genre}'"
                + (f" — {verdict.reason}" if verdict.reason else "") + ")")

    if queued or weak:
        log(f"LLM GENRE SUMMARY: weak={summary['weak']} "
            f"queue_promoted={summary['llm']} "
            f"overridden={summary['llm_overridden']} "
            f"verdicts={len(verdicts)}")

    classify_finished = time.perf_counter()
    log(f"TRANSFER TIMING: classification={classify_finished - scan_finished:.3f}s total={classify_finished - started:.3f}s")

    plan_lines = canonicalize_plan_lines(
        plan_lines, cfg, _existing_spellings(known_dirs)
    )

    if not _write_plan(plan_path, plan_lines, log, "TRANSFER"):
        summary["errors"] += 1
    log(
        f"TRANSFER SUMMARY: scanned={summary['scanned']} planned={summary['planned']} "
        f"queued={summary['queued']} skipped={summary['skipped']} "
        f"excluded={summary['excluded']} out_of_scope={summary['out_of_scope']} "
        f"errors={summary['errors']} llm={summary['llm']} "
        f"weak={summary['weak']} llm_overridden={summary['llm_overridden']} "
        f"by_kind={summary['by_kind']}"
    )
    log(f"TRANSFER TIMING: total={time.perf_counter() - started:.3f}s")
    return summary


def run_organize(
    cfg: Config, log: Callable[[str], None], plan_path: str, scope: set[str],
    pool: PoolIndex | None = None,
) -> dict:
    """Organize planning: group loose series episodes under SerienHD/KrimiHD
    into series dirs; appends its plan lines to ``plan_path``."""
    organize_started = time.perf_counter()
    known_dirs_all = discover_series_dirs(cfg.tv_dir, cfg.organize_dirs)
    log(f"ORGANIZE MODE: planning (dry run) for {cfg.organize_dirs}")

    summary = {"scanned": 0, "planned": 0, "left": 0, "skipped": 0,
               "errors": 0, "by_genre": {}}
    plan_lines: list[str] = []
    # Include transfer-plan files whose destination is an organize root. They
    # are not physically there during a dry run, but the final apply executes
    # the plan top-to-bottom, so organization must see their virtual path.
    pending_by_root: dict[str, list[str]] = {root: [] for root in cfg.organize_dirs}
    try:
        with open(plan_path, encoding="utf-8") as fh:
            for raw in fh:
                if not raw.strip() or raw.lstrip().startswith("#") or "|" not in raw:
                    continue
                source, destination = raw.rstrip("\r\n").split("|", 1)
                destination_norm = os.path.normcase(os.path.normpath(destination))
                for root in cfg.organize_dirs:
                    root_path = os.path.join(cfg.tv_dir, root)
                    if destination_norm == os.path.normcase(os.path.normpath(root_path)):
                        filename = os.path.basename(source)
                        if filename.casefold().endswith(VIDEO_SUFFIXES):
                            pending_by_root[root].append(os.path.join(root_path, filename))
                        break
    except OSError as exc:
        log(f"ORGANIZE ERROR: cannot read transfer plan {plan_path} ({exc})")


    root_to_key = {v: k for k, v in cfg.genres.items()}
    if pool is None:
        pool = build_pool(cfg, log)
    for genre_dir in cfg.organize_dirs:
        key = root_to_key.get(genre_dir)
        if key is not None and key not in scope:
            continue
        root_dir = os.path.join(cfg.tv_dir, genre_dir)
        try:
            entries = sorted(os.listdir(root_dir))
        except OSError as exc:
            log(f"ORGANIZE ERROR: cannot list {root_dir} ({exc})")
            summary["errors"] += 1
            continue

        known_dirs_this_root = {
            norm: original
            for norm, (root, original) in known_dirs_all.items()
            if root == genre_dir
        }

        # Existing series dirs are deliberate storage — no relocation.

        candidates = [os.path.join(root_dir, name) for name in entries]
        candidates.extend(pending_by_root[genre_dir])

        # Pre-pass: EPG titles of the loose files; >=2 titles sharing one
        # ':'-prefix form a series ('Arne Dahl: Bußestunde' -> 'Arne Dahl').
        titles: dict[str, str] = {}
        title_counts: Counter[str] = Counter()
        prefix_counts: Counter[str] = Counter()
        for video_path in candidates:
            if not os.path.isfile(video_path):
                continue
            name = os.path.basename(video_path)
            if not name.casefold().endswith(VIDEO_SUFFIXES):
                continue
            title, _info, _text = epg_fields(os.path.join(root_dir, strip_to_stem(name)))
            titles[video_path] = title
            if title:
                title_counts[title] += 1
                if ":" in title:
                    prefix_counts[title.split(":", 1)[0].strip()] += 1
        repeated_titles = {t for t, c in title_counts.items() if c >= 2}
        repeated_prefixes = {p for p, c in prefix_counts.items() if c >= 2}
        dash_counts: Counter[str] = Counter()
        for video_path in titles:
            stem_name = strip_to_stem(os.path.basename(video_path))
            if " - " in stem_name:
                dash_counts[stem_name.split(" - ", 1)[0].casefold()] += 1
        repeated_dash_prefixes = {p for p, c in dash_counts.items() if c >= 2}

        seen_candidates: set[str] = set()
        for video_path in candidates:
            candidate_key = os.path.normcase(os.path.normpath(video_path))
            if candidate_key in seen_candidates:
                continue
            seen_candidates.add(candidate_key)
            name = os.path.basename(video_path)
            is_virtual = video_path in pending_by_root[genre_dir]
            if not is_virtual and not os.path.isfile(video_path):
                continue
            if not name.casefold().endswith(VIDEO_SUFFIXES):
                continue
            stem = strip_to_stem(name)
            target = classify_organize(
                stem, genre_dir, cfg.tv_dir,
                known_dirs_this_root, cfg,
                known_series=known_series_index(cfg.known_series), pool=pool,
                title=titles.get(video_path, ""), repeated_titles=repeated_titles,
                repeated_prefixes=repeated_prefixes,
                repeated_dash_prefixes=repeated_dash_prefixes,
            )

            if target is None:
                summary["left"] += 1
                continue
            if target.kind == "skip":
                summary["skipped"] += 1
                log(f"ORGANIZE SKIP: {video_path} ({target.reason})")
                continue

            # genre distribution of the grouped series (krimi/serien/dok)
            summary["by_genre"][target.genre] = summary["by_genre"].get(target.genre, 0) + 1
            plan_lines.append(f"{video_path}|{target.dst_dir}")
            summary["planned"] += 1
            log(f"ORGANIZE PLAN: {video_path} -> {target.dst_dir} ({target.reason})")

    # Unify series-dir spellings with the transfer phase already in the plan
    # file, plus real dirs — so both phases never create differently-cased
    # duplicates of the same series directory.
    try:
        with open(plan_path, encoding="utf-8") as fh:
            written = fh.read().splitlines()
    except OSError:
        written = []
    plan_lines = canonicalize_plan_lines(
        plan_lines, cfg, _existing_spellings(known_dirs_all, written, cfg)
    )

    if not _append_plan(plan_path, plan_lines, log, "ORGANIZE"):
        summary["errors"] += 1
    log(
        f"ORGANIZE SUMMARY: scanned={summary['scanned']} planned={summary['planned']} "
        f"left={summary['left']} skipped={summary['skipped']} "
        f"errors={summary['errors']} by_genre={summary['by_genre']}"
    )
    log(f"ORGANIZE TIMING: total={time.perf_counter() - organize_started:.3f}s")
    return summary


def _atomic_write_text(path: str, chunks: list[str]) -> None:
    """Write text through a temp file in the same dir, then ``os.replace``.

    A crash mid-write leaves the original file untouched; readers never see
    a half-written plan or undo log. The temp file lives in the target's
    directory so ``os.replace`` stays a same-filesystem rename.
    """
    directory = os.path.dirname(path) or "."
    fd, temporary = tempfile.mkstemp(
        dir=directory, prefix=".tmp-", suffix="-" + os.path.basename(path)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.writelines(chunks)
        os.replace(temporary, path)
    except BaseException:
        try:
            os.remove(temporary)
        except OSError:
            pass
        raise


def apply_plan(
    cfg: Config,
    log: Callable[[str], None],
    plan_path: str,
    scope: set[str],
    undo_path: str | None = None,
) -> dict:
    """Apply a previously written move plan.

    Lines starting with '#' are disqualified: logged as APPLY DISQUALIFIED and
    skipped. Each applied line moves its complete sibling set via ``move_set``.
    Applied and disqualified lines are consumed; out-of-scope and missing-source
    lines survive in the rewritten plan for a later scoped/unscoped apply.
    When ``undo_path`` is given, every applied set is also recorded there as
    ``<current-video>|<original-dir>`` (append, header once) so ``--undo`` can
    restore the moves.
    """
    apply_started = time.perf_counter()
    summary = {"moved": 0, "disqualified": 0, "skipped": 0,
               "out_of_scope": 0, "conflicts": 0, "errors": 0}
    try:
        with open(plan_path, encoding="utf-8") as fh:
            raw_lines = fh.read().splitlines()
    except OSError as exc:
        log(f"APPLY ERROR: cannot read plan file {plan_path} ({exc})")
        return {**summary, "errors": 1}

    header_lines = set(PLAN_HEADER.splitlines())
    if not any(
        raw.strip() and not raw.strip().startswith("#") and "|" in raw
        for raw in raw_lines
    ):
        log("APPLY INFO: no pending moves in plan")

    kept_lines: list[str] = []
    undo_lines: list[str] = []
    directory_file_index: dict[str, dict[str, str]] = {}

    for raw in raw_lines:
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#"):
            if "|" in line and line not in header_lines:
                log(f"APPLY DISQUALIFIED: {line.lstrip('#').strip()}")
                summary["disqualified"] += 1
            continue
        if "|" not in line:
            continue
        src, dst = line.split("|", 1)
        if not os.path.isfile(src):
            log(f"APPLY SKIP: source missing: {src}")
            summary["skipped"] += 1
            summary["errors"] += 1
            kept_lines.append(raw)  # retry later — source may appear (still encoding)
            continue
        genre = None
        for key, path in cfg.genres.items():
            base = os.path.join(cfg.tv_dir, path)
            if dst == base or dst.startswith(base + os.sep):
                genre = key
                break
        if genre is not None and genre not in scope:
            log(f"APPLY OUT_OF_SCOPE: {line} (genre '{genre}' not in scope {sorted(scope)})")
            summary["out_of_scope"] = summary.get("out_of_scope", 0) + 1
            kept_lines.append(raw)  # survives for a later scoped/unscoped apply
            continue
        moved, conflicts, errors = move_set(
            src, dst, dry_run=False, log=log,
            directory_file_index=directory_file_index,
            copy_dir_permissions=copy_dir_permissions,
        )
        summary["moved"] += moved
        summary["conflicts"] += conflicts
        summary["errors"] += errors
        log(f"APPLY MOVED SET: {src} -> {dst} ({moved} files)")
        if moved > 0 and undo_path:
            undo_lines.append(f"{os.path.join(dst, os.path.basename(src))}|{os.path.dirname(src)}")

    # Undo BEFORE the plan reset: if the process dies between the moves and
    # the plan rewrite, the undo log already records every applied set, and
    # the plan file still lists all lines (a retry reports already-moved
    # sources as missing and keeps them). The reverse order could consume the
    # plan while the undo record is lost. Both writes are atomic so a crash
    # never leaves a half-written file behind.
    if undo_lines and undo_path:
        try:
            if os.path.exists(undo_path) and os.path.getsize(undo_path) > 0:
                archive = next_undo_archive_path(undo_path)
                os.replace(undo_path, archive)
                log(f"APPLY UNDO ARCHIVE: {undo_path} -> {archive}")
            _atomic_write_text(
                undo_path,
                [UNDO_HEADER]
                + [line + "\n" for line in reversed(undo_lines)],
            )
            log(f"APPLY UNDO: {len(undo_lines)} set(s) recorded in {undo_path} (--undo restores)")
        except OSError as exc:
            log(f"APPLY ERROR: cannot write undo file {undo_path} ({exc})")
            summary["errors"] += 1

    try:
        _atomic_write_text(plan_path, [PLAN_HEADER] + [line + "\n" for line in kept_lines])
    except OSError as exc:
        log(f"APPLY ERROR: cannot reset plan file {plan_path} ({exc})")
        summary["errors"] += 1

    log(
        f"APPLY SUMMARY: moved={summary['moved']} disqualified={summary['disqualified']} "
        f"skipped={summary['skipped']} out_of_scope={summary['out_of_scope']} "
        f"conflicts={summary['conflicts']} errors={summary['errors']}"
    )
    log(f"APPLY TIMING: total={time.perf_counter() - apply_started:.3f}s")
    return summary
