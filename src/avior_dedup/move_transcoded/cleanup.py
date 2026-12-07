"""Merge case-variant duplicate series dirs into one spelling.

Linux filesystems are case-sensitive: 'ROTE ROSEN', 'Rote Rosen' and
'rote rosen' are three real directories. Historic runs created such
duplicates from filenames; this module merges their contents into ONE
canonical spelling.

Guarantees:
* applies to EVERY organize root that holds per-series subdirs
  (``cfg.organize_dirs`` — KrimiHD / SerienHD / DokHD);
* never renames a file and never overwrites: an entry whose case-insensitive
  name already exists in the target is moved to
  ``<tv_dir>/.merge_conflicts/<root>/<source-dir>/<entry>`` (hierarchy
  preserved). It MUST live above the genre roots and be hidden: ``PoolIndex``
  walks each root recursively and ``discover_series_dirs`` only skips
  dot-prefixed names, so an in-root quarantine would be counted as pool
  occurrences and indexed as a series dir.
* a sibling dir is removed only after it is empty;
* NEVER overwrites and NEVER deletes on failure: an existing destination is
  never clobbered (``os.rename`` would silently overwrite on Linux), the
  quarantine path is made unique (``name__N``) so a re-run cannot clobber a
  previously parked duplicate, and a failed rename leaves the source in place
  (no copy/delete fallback);
* every moved entry is size-verified after the move, and the run asserts that
  every entry seen is accounted for (moved/quarantined/skipped/failed);
* dry run by default — nothing is touched unless ``apply`` is set;
* ABORTS without changing anything when the path resolves case-insensitively
  (two spellings share one st_dev/st_ino — SMB from Windows, or shfs): the
  "variants" are then one directory and merging would be a self-move. Never
  work around this via a raw array disk (see AGENTS.md — user shares only);
* every planned move is recorded as ``<new-path>|<original-dir>`` so it can
  be replayed backwards.

The filesystem operations are injectable for tests (``fs``).
"""
from __future__ import annotations

import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from .config import Config, version_label
from .series import known_series_index, normalize_name, pick_canonical_spelling

CONFLICT_DIR = ".merge_conflicts"

REPORT_NAME = "merge_report.txt"
SUMMARY_NAME = "merge_summary.txt"


def sibling_path(path: str, name: str) -> str:
    """``name`` next to ``path``, preserving the original separators.

    ``pathlib.Path.with_name`` normalizes separators per OS (on Windows a
    POSIX path such as ``/state/undo.txt`` would become ``\\state\\...``),
    which breaks container-style config paths when driven from Windows.
    """
    cut = max(path.rfind("/"), path.rfind("\\"))
    return (path[: cut + 1] if cut >= 0 else "") + name


def report_paths(undo_path: str, prefix: str = "merge") -> tuple[str, str]:
    """(report, summary) paths next to the undo log (i.e. in the state dir).

    ``prefix`` keeps the actions apart: ``merge_report.txt`` vs.
    ``collapse_report.txt`` — otherwise one action would overwrite the other's
    report.
    """
    return (sibling_path(undo_path, f"{prefix}_report.txt"),
            sibling_path(undo_path, f"{prefix}_summary.txt"))


def _unique_dest(fs: Any, dest: str) -> str:
    """``dest`` or ``dest__N`` (first free slot) — never an existing path.

    Quarantine must never clobber: a second merge run would otherwise
    overwrite a previously parked duplicate.
    """
    if not fs.lexists(dest):
        return dest
    directory, name = fs.dirname(dest), fs.basename(dest)
    stem, ext = os.path.splitext(name)
    index = 1
    while True:
        candidate = fs.join(directory, f"{stem}__{index}{ext}")
        if not fs.lexists(candidate):
            return candidate
        index += 1


def _write_reports(report_path: str | None, summary_path: str | None,
                   meta: list[str], rows: list[dict], recorded: list[str]) -> None:
    """Write the detailed run report and the per-group summary table.

    ``meta`` are header lines (mode, config, roots, overrides); ``rows`` holds
    one dict per group (root/target/variants/moves/conflicts); ``recorded`` is
    every line the run logged, so the report is self-contained.
    """
    if report_path:
        try:
            with open(report_path, "w", encoding="utf-8", newline="\n") as fh:
                fh.write("# move_transcoded — merge duplicate series dirs (case variants)\n")
                fh.writelines(f"# {line}\n" for line in meta)
                fh.write("#\n")
                fh.writelines(line + "\n" for line in recorded)
        except OSError:
            pass
    if summary_path:
        line = "-" * 84
        try:
            with open(summary_path, "w", encoding="utf-8", newline="\n") as fh:
                fh.write("# MERGE-DUPLICATES — summary (target spelling per group)\n")
                fh.writelines(f"# {m}\n" for m in meta)
                fh.write("# conflicts are moved to <tv>/.merge_conflicts/<root>/<src-dir>/<file>\n#\n")
                fh.write(f"{'Root':10} {'Target':58} {'Moves':>6} {'Conf':>5}\n{line}\n")
                for row in rows:
                    root = os.path.basename(row["root"].rstrip("/\\"))
                    fh.write(f"{root:10} {row['target']:58.58} {row['moves']:6} {row['conflicts']:5}\n")
                fh.write(f"{line}\n")
                fh.write(f"{'TOTAL':69} {sum(r['moves'] for r in rows):6} "
                         f"{sum(r['conflicts'] for r in rows):5}\n")
                fh.write("\n## Variants per group (target = resulting folder name)\n\n")
                for row in rows:
                    fh.write(f"  -> {row['target']}\n     {row['variants']}\n")
        except OSError:
            pass

UNDO_HEADER = (
    "# move_transcoded merge undo log — one moved entry per line: "
    "<current-path>|<original-dir>\n"
    "# replay backwards to restore; generated by --merge-duplicates\n"
)


def load_merge_overrides(path: str) -> dict[str, str]:
    """Parse ``match = Desired Name`` lines -> {normalize_name(match): target}.

    ``match`` is compared case-insensitively and whitespace-normalized against
    every variant of a group; the first matching line pins that group's target
    spelling. Blank lines and ``#`` comments are ignored.
    """
    overrides: dict[str, str] = {}
    try:
        with open(path, encoding="utf-8") as fh:
            raw_lines = fh.read().splitlines()
    except OSError:
        return overrides
    for raw in raw_lines:
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        match, target = line.split("=", 1)
        match, target = match.strip(), target.strip()
        if match and target:
            overrides[normalize_name(match)] = target
    return overrides


class _RealFs:
    """Default filesystem adapter (thin ``os`` wrapper)."""

    listdir = staticmethod(os.listdir)
    isdir = staticmethod(os.path.isdir)
    makedirs = staticmethod(lambda p: os.makedirs(p, exist_ok=True))
    rename = staticmethod(os.rename)
    rmdir = staticmethod(os.rmdir)
    join = staticmethod(os.path.join)
    dirname = staticmethod(os.path.dirname)
    basename = staticmethod(os.path.basename)

    @staticmethod
    def scandir(path):
        """[(name, is_dir)] via one directory enumeration.

        is_dir() comes from the listing's cached attributes (FindFirstFile on
        Windows), so no per-entry stat round-trip — decisive on SMB shares
        with tens of thousands of entries.
        """
        with os.scandir(path) as it:
            return [(entry.name, entry.is_dir()) for entry in it]

    @staticmethod
    def identity(path):
        """(st_dev, st_ino) or None when it cannot be determined/meaningful."""
        try:
            st = os.stat(path)
        except OSError:
            return None
        if st.st_ino == 0:          # FUSE/FAT may report 0 -> not comparable
            return None
        return (st.st_dev, st.st_ino)

    @staticmethod
    def lexists(path):
        """True when the path exists (no symlink dereference)."""
        return os.path.lexists(path)

    @staticmethod
    def size(path):
        """File size in bytes, or None when unavailable."""
        try:
            return os.path.getsize(path)
        except OSError:
            return None


FS = _RealFs()


def duplicate_groups(roots: list[str], fs: Any = FS) -> list[tuple[str, list[str]]]:
    """Case-insensitive dir-name collisions directly under each root.

    Entries starting with '.' or '_' are scaffolding (hidden dirs, numeric
    dirs, our own ``_merge_conflicts``) and never grouped.
    """
    groups: list[tuple[str, list[str]]] = []
    for root in roots:
        try:
            entries = fs.scandir(root)
        except OSError:
            continue
        by_key: dict[str, list[str]] = {}
        for name, is_dir in entries:
            if name.startswith(".") or name.startswith("_"):
                continue
            if not is_dir:
                continue
            by_key.setdefault(normalize_name(name), []).append(name)
        for key in sorted(by_key):
            names = by_key[key]
            if len(names) > 1:
                groups.append((root, names))
    return groups


# "Hammer & Sichl-Folge 3_ Peggys Neuer"  /  "Himmelstal-Folge 1_ Die Besucherin"
FOLGE_DIR_RE = re.compile(r"^(?P<series>.+?)[- ]Folge\s+\d+", re.IGNORECASE)
# "Madita - Der Ausflug"  /  "Frau Temme sucht das Glück-Folge 3_ Alles nach Plan"
DASH_DIR_RE = re.compile(r"^(?P<series>.+?) - \S", re.IGNORECASE)


def load_collapse_skips(path: str | None) -> set[str]:
    """Casefolded directory names that must never be collapsed.

    Needed because the dash rule cannot distinguish an episode dir from a real
    sibling series (`Terra X` vs. `Terra X - History`). List the keepers here.
    """
    if not path:
        return set()
    try:
        with open(path, encoding="utf-8") as fh:
            lines = fh.read().splitlines()
    except OSError:
        return set()
    return {line.strip().casefold() for line in lines
            if line.strip() and not line.strip().startswith("#")}


def _collapse_target(name: str, by_key: dict[str, str], skips: set[str]) -> str | None:
    """Existing sibling series dir that ``name`` belongs into, or None."""
    if name.casefold() in skips:
        return None
    for pattern in (FOLGE_DIR_RE, DASH_DIR_RE):
        match = pattern.match(name)
        if not match:
            continue
        candidate = match.group("series").strip()
        if not candidate or candidate.casefold() == name.casefold():
            continue
        target = by_key.get(candidate.casefold())
        if target and target != name:
            return target
    return None


def collapse_episode_dirs(
    cfg: Config,
    log: Callable[[str], None],
    apply: bool = False,
    fs: Any = FS,
    undo_path: str | None = None,
    report_path: str | None = None,
    summary_path: str | None = None,
    skips_path: str | None = None,
) -> dict:
    """Merge per-episode directories into their existing series directory.

    Historical runs created one directory per episode when the existing series
    dir did not match: e.g. ``Hammer & Sichl-Folge 1_ …`` because
    ``sichl-folge`` counts as one token versus the dir name ``Hammer & Sichl``
    (``longest_prefix_match`` compares tokens), or ``Madita - Der Ausflug``.
    Both shapes are collapsed into the sibling dir ``<Series>`` **when that
    directory already exists** — no new target is ever invented, nothing is
    overwritten, sizes are verified, only emptied dirs are removed and every
    entry must be accounted for. ``skips_path`` lists dir names to leave alone
    (the dash rule cannot tell an episode dir from a real sibling series).
    """
    recorded: list[str] = []
    _sink = log

    def log(message: str) -> None:          # noqa: F811 — wraps the caller's log
        recorded.append(message)
        _sink(message)

    summary = {"groups": 0, "entries_seen": 0, "moved": 0, "conflicts": 0,
               "skipped_existing": 0, "removed_dirs": 0, "errors": 0,
               "verified": True}
    undo_lines: list[str] = []
    rows: list[dict] = []
    meta = [
        f"generated : {datetime.now():%Y-%m-%d %H:%M:%S}",
        f"version   : {version_label()}",
        f"mode      : {'apply' if apply else 'dry run'}",
        f"roots     : {cfg.organize_dirs}",
        f"tv        : {cfg.tv_dir}",
        f"action    : collapse <Series>-Folge N / <Series> - <episode> dirs into <Series>",
        f"skips     : {sorted(load_collapse_skips(skips_path)) or '-'}",
    ]
    skips = load_collapse_skips(skips_path)

    for root_name in cfg.organize_dirs:
        root = fs.join(cfg.tv_dir, root_name)
        try:
            entries = fs.scandir(root)
        except OSError:
            continue
        dirs = {name for name, is_dir in entries if is_dir}
        by_key = {}
        for name in dirs:
            by_key.setdefault(name.casefold(), name)
        for source in sorted(dirs):
            if source.startswith(".") or source.startswith("_"):
                continue
            target_name = _collapse_target(source, by_key, skips)
            if not target_name:
                continue
            source_dir = fs.join(root, source)
            # an episode dir holds only files; a nested dir means real structure
            try:
                if any(is_dir for _name, is_dir in fs.scandir(source_dir)):
                    log(f"COLLAPSE SKIP: {source_dir} (contains subdirectories)")
                    continue
            except OSError:
                continue
            target = fs.join(root, target_name)
            summary["groups"] += 1
            row = {"root": root, "target": target_name, "variants": [source],
                   "moves": 0, "conflicts": 0}
            rows.append(row)
            log(f"COLLAPSE: {source_dir} -> {target}")
            try:
                entries_to_move = sorted(fs.listdir(source_dir))
            except OSError as exc:
                log(f"COLLAPSE ERROR: cannot list {source_dir} ({exc})")
                summary["errors"] += 1
                continue
            try:
                target_names = {n.casefold() for n in fs.listdir(target)}
            except OSError:
                target_names = set()
            for entry in entries_to_move:
                src = fs.join(source_dir, entry)
                summary["entries_seen"] += 1
                if entry.casefold() in target_names:
                    log(f"COLLAPSE SKIP: {src} (already in {target} — left in place)")
                    summary["skipped_existing"] += 1
                    summary["errors"] += 1
                    summary["verified"] = False
                    continue
                dest = fs.join(target, entry)
                log(f"COLLAPSE MOVE: {src} -> {dest}")
                if not apply:
                    summary["moved"] += 1
                    row["moves"] += 1
                    target_names.add(entry.casefold())
                    continue
                if fs.lexists(dest):
                    log(f"COLLAPSE SKIP: {src} -> {dest} (destination exists — left in place)")
                    summary["skipped_existing"] += 1
                    summary["errors"] += 1
                    summary["verified"] = False
                    continue
                expected = fs.size(src)
                try:
                    fs.rename(src, dest)
                except OSError as exc:
                    log(f"COLLAPSE ERROR: {src} -> {dest} ({exc}) — source left untouched")
                    summary["errors"] += 1
                    summary["verified"] = False
                    continue
                actual = fs.size(dest)
                if expected is not None and actual != expected:
                    log(f"COLLAPSE VERIFY ERROR: {dest} has {actual} bytes, "
                        f"expected {expected} (source {src})")
                    summary["errors"] += 1
                    summary["verified"] = False
                    continue
                summary["moved"] += 1
                row["moves"] += 1
                target_names.add(entry.casefold())
                undo_lines.append(f"{dest}|{source_dir}")
            if apply:
                try:
                    if fs.listdir(source_dir):
                        log(f"COLLAPSE KEEP: {source_dir} (not empty)")
                    else:
                        fs.rmdir(source_dir)
                        summary["removed_dirs"] += 1
                        log(f"COLLAPSE RMDIR: {source_dir} (empty)")
                except OSError as exc:
                    log(f"COLLAPSE ERROR: cannot remove {source_dir} ({exc})")
                    summary["errors"] += 1

    if apply:
        accounted = summary["moved"] + summary["skipped_existing"]
        unaccounted = summary["entries_seen"] - accounted - summary["errors"]
        if unaccounted != 0:
            summary["verified"] = False
            log(f"COLLAPSE VERIFY ERROR: {summary['entries_seen']} entries seen but "
                f"{accounted} accounted for (+{summary['errors']} errors)")
        else:
            log(f"COLLAPSE VERIFY: all {summary['entries_seen']} entries accounted for")
        if undo_path and undo_lines:
            try:
                with open(undo_path, "w", encoding="utf-8", newline="\n") as fh:
                    fh.write(UNDO_HEADER)
                    fh.writelines(line + "\n" for line in undo_lines)
                log(f"COLLAPSE UNDO: wrote {len(undo_lines)} entries to {undo_path}")
            except OSError as exc:
                log(f"COLLAPSE ERROR: cannot write undo log {undo_path} ({exc})")
                summary["errors"] += 1
    log(f"COLLAPSE SUMMARY: {summary}")
    _write_reports(report_path, summary_path, meta, rows, recorded)
    return summary


def merge_duplicates(
    cfg: Config,
    log: Callable[[str], None],
    apply: bool = False,
    known_series: dict[str, str] | None = None,
    fs: Any = FS,
    undo_path: str | None = None,
    overrides_path: str | None = None,
    report_path: str | None = None,
    summary_path: str | None = None,
    only: list[str] | None = None,
) -> dict:
    """Merge case-variant series dirs under every organize root.

    Dry run (``apply=False``) only logs the plan. With ``apply`` the entries
    are moved and emptied siblings removed. ``known_series`` (normalized name ->
    spelling) and ``overrides_path`` (optional) are authoritative for the target
    spelling; ``known_series`` defaults to the config's ``known_series`` list.
    ``report_path`` /
    ``summary_path`` (optional) receive the self-contained run report and the
    per-group summary table. ``only`` (optional) restricts the run to groups
    whose spelling matches one of the given names (case-insensitive) — used to
    validate a single group before touching the rest.
    """
    # record every emitted line so the report is self-contained
    recorded: list[str] = []
    _sink = log

    def log(message: str) -> None:          # noqa: F811 — wraps the caller's log
        recorded.append(message)
        _sink(message)

    roots = [fs.join(cfg.tv_dir, d) for d in cfg.organize_dirs]
    groups = duplicate_groups(roots, fs=fs)
    summary = {"groups": 0, "entries_seen": 0, "moved": 0, "conflicts": 0,
               "skipped_existing": 0, "removed_dirs": 0,
               "indistinct_groups": 0, "filtered_out": 0,
               "errors": 0, "verified": True}
    undo_lines: list[str] = []
    rows: list[dict] = []
    # Optional restriction to specific groups (validate one group first). The
    # filter is applied BEFORE the abort pre-scan so an unrelated broken group
    # cannot block a single-group test.
    only_keys = {normalize_name(name) for name in only} if only else None
    if only_keys is not None:
        kept = []
        for root, names in groups:
            if any(normalize_name(n) in only_keys for n in names):
                kept.append((root, names))
            else:
                summary["filtered_out"] += 1
        if not kept:
            log(f"MERGE FILTER: no group matches {sorted(only_keys)} — nothing to do")
        groups = kept
    meta = [
        f"generated : {datetime.now():%Y-%m-%d %H:%M:%S}",
        f"version   : {version_label()}",
        f"mode      : {'apply' if apply else 'dry run'}",
        f"roots     : {cfg.organize_dirs}",
        f"tv        : {cfg.tv_dir}",
        f"overrides : {overrides_path or '-'}",
        f"filter    : {sorted(only_keys) if only_keys else '-'}",
    ]
    if known_series is None:
        known_series = {
            key: spelling
            for key, (spelling, _genre) in known_series_index(cfg.known_series).items()
        }
    overrides = load_merge_overrides(overrides_path) if overrides_path else {}
    authoritative = {**known_series, **overrides}   # explicit overrides win
    used_overrides: set[str] = set()

    # Fail fast on a case-insensitive view (SMB from Windows, or shfs): when
    # two spellings resolve to the SAME directory (identical st_dev/st_ino) the
    # variants are not separate dirs — moving would be a self-move and any
    # rmdir/empty-check unreliable. Abort the WHOLE run before touching
    # anything. Never work around this via a raw array disk (see AGENTS.md).
    indistinct: list[tuple[str, list[str]]] = []
    for root, names in groups:
        seen: dict[Any, list[str]] = {}
        for name in names:
            ident = fs.identity(fs.join(root, name))
            if ident is not None:
                seen.setdefault(ident, []).append(name)
        clash = next((v for v in seen.values() if len(v) > 1), None)
        if clash is not None:
            indistinct.append((root, clash))
    if indistinct:
        summary["indistinct_groups"] = len(indistinct)
        summary["errors"] = 1
        for root, clash in indistinct[:3]:
            log(f"MERGE ABORT: {root} — {clash} resolve to ONE directory")
        if len(indistinct) > 3:
            log(f"MERGE ABORT: … and {len(indistinct) - 3} more group(s)")
        log("MERGE ABORT: the path resolves case-insensitively (SMB from Windows "
            "or a case-insensitive filesystem). Nothing was changed. Run this "
            "inside the Linux container on the user share, not via SMB.")
        log(f"MERGE SUMMARY: {summary}")
        _write_reports(report_path, summary_path, meta, rows, recorded)
        return summary

    for root, names in groups:
        summary["groups"] += 1
        row = {"root": root, "target": "", "variants": sorted(names), "moves": 0, "conflicts": 0}
        rows.append(row)
        for variant in names:
            key = normalize_name(variant)
            if key in overrides:
                used_overrides.add(key)
        canonical = pick_canonical_spelling(names, authoritative)
        row["target"] = canonical
        moved_before, conflicts_before = summary["moved"], summary["conflicts"]
        target = fs.join(root, canonical)
        log(f"MERGE GROUP: {root} -> '{canonical}' (variants: {names})")
        try:
            target_names = {n.casefold() for n in fs.listdir(target)}
        except OSError:
            # an override may prescribe a spelling no current dir uses; the
            # target is then created and the siblings' contents move into it
            # (a directory rename). Dry run: treat it as empty.
            target_names = set()
            if apply:
                fs.makedirs(target)

        for name in names:
            if name == canonical:
                continue
            src_dir = fs.join(root, name)
            try:
                entries = sorted(fs.listdir(src_dir))
            except OSError as exc:
                log(f"MERGE ERROR: cannot list {src_dir} ({exc})")
                summary["errors"] += 1
                continue
            for entry in entries:
                src = fs.join(src_dir, entry)
                summary["entries_seen"] += 1
                if entry.casefold() in target_names:
                    base = fs.join(cfg.tv_dir, CONFLICT_DIR, fs.basename(root), name)
                    dest = _unique_dest(fs, fs.join(base, entry))
                    kind, summary_key = "CONFLICT", "conflicts"
                else:
                    dest = fs.join(target, entry)
                    kind, summary_key = "MOVE", "moved"
                log(f"MERGE {kind}: {src} -> {dest}")
                if not apply:
                    summary[summary_key] += 1
                    if kind == "MOVE":
                        target_names.add(entry.casefold())
                    continue
                # ---- apply: never overwrite, never delete on failure --------
                if fs.lexists(dest):
                    log(f"MERGE SKIP: {src} -> {dest} (destination exists — left in place)")
                    summary["skipped_existing"] += 1
                    summary["errors"] += 1
                    summary["verified"] = False
                    continue
                expected_size = fs.size(src)
                try:
                    fs.makedirs(fs.dirname(dest))
                    fs.rename(src, dest)
                except OSError as exc:
                    # no copy/delete fallback: a failed move must leave the
                    # source untouched rather than risk a partial copy
                    log(f"MERGE ERROR: {src} -> {dest} ({exc}) — source left untouched")
                    summary["errors"] += 1
                    continue
                actual_size = fs.size(dest)
                if expected_size is not None and actual_size != expected_size:
                    log(f"MERGE VERIFY ERROR: {dest} has {actual_size} bytes, "
                        f"expected {expected_size} (source {src})")
                    summary["errors"] += 1
                    summary["verified"] = False
                    continue
                summary[summary_key] += 1
                if kind == "MOVE":
                    target_names.add(entry.casefold())
                undo_lines.append(f"{dest}|{src_dir}")
            if apply:
                try:
                    if fs.listdir(src_dir):
                        log(f"MERGE KEEP: {src_dir} (not empty)")
                    else:
                        fs.rmdir(src_dir)
                        summary["removed_dirs"] += 1
                        log(f"MERGE RMDIR: {src_dir} (empty)")
                except OSError as exc:
                    log(f"MERGE ERROR: cannot remove {src_dir} ({exc})")
                    summary["errors"] += 1
        row["moves"] = summary["moved"] - moved_before
        row["conflicts"] = summary["conflicts"] - conflicts_before

    for key in sorted(set(overrides) - used_overrides):
        log(f"MERGE OVERRIDE unused: '{key}' matched no group (typo?)")

    if apply and undo_path and undo_lines:
        try:
            with open(undo_path, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(UNDO_HEADER)
                fh.writelines(line + "\n" for line in undo_lines)
            log(f"MERGE UNDO: wrote {len(undo_lines)} entries to {undo_path}")
        except OSError as exc:
            log(f"MERGE ERROR: cannot write undo log {undo_path} ({exc})")
            summary["errors"] += 1

    log(f"MERGE SUMMARY: {summary}")
    # Accounting guard: every entry seen must be accounted for as moved,
    # quarantined, skipped (existing destination) or failed. A mismatch means
    # the run did something it did not report — never silently accept that.
    if apply:
        accounted = summary["moved"] + summary["conflicts"] + summary["skipped_existing"]
        unaccounted = summary["entries_seen"] - accounted - summary["errors"]
        if unaccounted != 0:
            summary["verified"] = False
            log(f"MERGE VERIFY ERROR: {summary['entries_seen']} entries seen but "
                f"{accounted} accounted for (+{summary['errors']} errors) — "
                f"{unaccounted} unaccounted; inspect the source dirs")
        else:
            log(f"MERGE VERIFY: all {summary['entries_seen']} entries accounted for "
                f"(moved={summary['moved']}, quarantined={summary['conflicts']}, "
                f"skipped={summary['skipped_existing']}, errors={summary['errors']})")
    _write_reports(report_path, summary_path, meta, rows, recorded)
    return summary
