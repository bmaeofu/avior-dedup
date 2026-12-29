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

import json
import os
import re
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from movie_metadata import llm_chat, llm_client, llm_router
from movie_metadata.suffixes import VIDEO_SUFFIXES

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
                   meta: list[str], rows: list[dict], recorded: list[str],
                   title: str = "merge duplicate series dirs (case variants)",
                   summary_title: str = "MERGE-DUPLICATES — summary (target spelling per group)") -> None:
    """Write the detailed run report and the per-group summary table.

    ``meta`` are header lines (mode, config, roots, overrides); ``rows`` holds
    one dict per group (root/target/variants/moves/conflicts); ``recorded`` is
    every line the run logged, so the report is self-contained.
    """
    if report_path:
        try:
            with open(report_path, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(f"# move_transcoded — {title}\n")
                fh.writelines(f"# {line}\n" for line in meta)
                fh.write("#\n")
                fh.writelines(line + "\n" for line in recorded)
        except OSError:
            pass
    if summary_path:
        line = "-" * 84
        try:
            with open(summary_path, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(f"# {summary_title}\n")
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

    @staticmethod
    def read_text(path):
        """First 3000 characters of a sidecar, or \"\" when unreadable."""
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                return fh.read(3000)
        except OSError:
            return ""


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


_TITLE_LINE_RE = re.compile(r"^Title=(.*)$", re.MULTILINE | re.IGNORECASE)
_TITLE_PART_SUFFIX_RE = re.compile(r"\s*\(\s*\d+\s*[/_]\s*\d+\s*\)\s*$")
_TITLE_MARKER_SUFFIX_RE = re.compile(r"\s*\(\s*\d{1,4}\s*\)\s*$")


def _is_video_name(name: str) -> bool:
    return name.casefold().endswith(VIDEO_SUFFIXES)


_EPISODE_MARKER_SUFFIX_RE = re.compile(
    r"\s*\(\s*(?:s\d+_e\d+|\d+(?:_\d+)?)\s*\)\s*$", re.IGNORECASE
)
_COPY_SUFFIX_RE = re.compile(r"_\d+\s*$")
_PART_SUFFIX_RE = re.compile(r"\s+teil\s+\d+\s*$", re.IGNORECASE)


def _episode_stem_key(video_name: str) -> str:
    """Episode stem without copy/part markers, for same-episode recordings."""
    stem = video_name.rsplit(".", 1)[0] if "." in video_name else video_name
    for _ in range(2):
        cleaned = _COPY_SUFFIX_RE.sub("", stem.strip())
        cleaned = _EPISODE_MARKER_SUFFIX_RE.sub("", cleaned).strip()
        cleaned = _PART_SUFFIX_RE.sub("", cleaned).strip()
        if cleaned == stem:
            break
        stem = cleaned
    return " ".join(stem.casefold().split())


def _boundary_after(text: str, length: int) -> bool:
    return length >= len(text) or not text[length].isalnum()


def _fs_read_text(fs: Any, path: str) -> str:
    reader = getattr(fs, "read_text", None)
    if reader is None:
        return ""
    try:
        return reader(path)
    except OSError:
        return ""


def _sidecar_title(fs: Any, root_dir: str, dir_name: str, movie: str) -> str:
    stem = movie.rsplit(".", 1)[0]
    for ext in (".txt", ".log", ".nfo"):
        text = _fs_read_text(fs, fs.join(root_dir, dir_name, stem + ext))
        match = _TITLE_LINE_RE.search(text)
        if match and match.group(1).strip():
            return match.group(1).strip()
    return ""


def _single_movie_info(fs: Any, root_dir: str, dir_name: str) -> dict[str, Any] | None:
    """Directory holding recordings of one episode plus sidecar siblings.

    Usually that is exactly one video; multiple recordings are accepted only
    when their stems differ solely by copy/part markers, e.g. ``… Schwan.mkv``
    and ``… Schwan (2_3).mkv`` in a per-episode directory.
    """
    dir_path = fs.join(root_dir, dir_name)
    try:
        entries = fs.scandir(dir_path)
    except OSError:
        return None
    if any(is_dir for _name, is_dir in entries):
        return None
    files = [name for name, is_dir in entries if not is_dir]
    videos = sorted(name for name in files if _is_video_name(name))
    if not videos or len({_episode_stem_key(name) for name in videos}) != 1:
        return None
    return {
        "name": dir_name,
        "movie": videos[0],
        "movies": videos,
        "movie_count": len(videos),
        "siblings": len(files) - len(videos),
    }


_GENERIC_TOKENS = frozenset({
    "mit", "dem", "der", "die", "das", "den", "des", "ein", "eine", "einen",
    "einem", "einer", "eines", "und", "oder", "von", "vom", "zu", "zum", "zur",
    "in", "im", "auf", "aus", "durch", "für", "fuer", "über", "ueber", "unter",
    "vor", "nach", "an", "am", "ans", "ins", "beim", "ohne", "gegen", "zwischen",
    "entlang", "rund",
})


def _has_content_token(name: str) -> bool:
    """True when a proposed directory name contains a substantive word.

    Common prefixes such as ``Mit dem`` (Rad/Zug) are only function words and
    must never become a series directory or group unrelated titles.
    """
    tokens = re.findall(r"[a-zäöüß]+", name.casefold())
    return any(token not in _GENERIC_TOKENS and len(token) >= 3 for token in tokens)


def _trim_common_prefix(common: str) -> str:
    cut = max(common.rfind(" "), common.rfind("-"), common.rfind("_"))
    if cut <= 0:
        return ""
    base = common[:cut].rstrip(" -_.,;:")
    return base if len(base) >= 4 else ""


def _common_base_candidates(names: list[str]) -> list[tuple[str, int]]:
    buckets: dict[str, list[str]] = defaultdict(list)
    for name in names:
        tokens = name.casefold().split()
        if not tokens:
            continue
        key = " ".join(tokens[:2]) if len(tokens) >= 2 else tokens[0]
        buckets[key].append(name)
    bases: set[str] = set()
    for bucket in buckets.values():
        if len(bucket) < 2:
            continue
        for index, first in enumerate(bucket):
            for second in bucket[index + 1:]:
                limit = min(len(first), len(second))
                pos = 0
                while pos < limit and first[pos].casefold() == second[pos].casefold():
                    pos += 1
                base = _trim_common_prefix(first[:pos])
                if base:
                    bases.add(base)
    result: list[tuple[str, int]] = []
    for base in sorted(bases):
        support = sum(
            1 for name in names
            if _matches_base(name, base)
        )
        if support >= 2:
            result.append((base, 0))
    return result


def _dir_base_candidates(name: str, title: str) -> list[tuple[str, int]]:
    base_name = name.casefold()
    found: list[tuple[str, int]] = []

    def add(base: str, priority: int) -> None:
        base = base.strip()
        if base and len(base) < len(name) and base_name.startswith(base.casefold()) \
                and _boundary_after(name, len(base)):
            found.append((base, priority))

    match = FOLGE_DIR_RE.match(name)
    if match:
        add(match.group("series"), 1)
    if title:
        clean = title.strip()
        if ":" in clean:
            add(clean.split(":", 1)[0], 2)
        stripped = _TITLE_MARKER_SUFFIX_RE.sub(
            "", _TITLE_PART_SUFFIX_RE.sub("", clean)
        ).strip()
        if stripped:
            add(stripped, 2)
            if " - " in stripped:
                add(stripped.split(" - ", 1)[0], 1)
    if " - " in name:
        add(name.split(" - ", 1)[0], 1)
    return found


def _title_colon_prefix(title: str) -> str:
    """Series prefix before ':' in an EPG title (org repeated-prefix rule)."""
    if ":" not in title:
        return ""
    clean = title.split(":", 1)[0].strip()
    clean = _TITLE_MARKER_SUFFIX_RE.sub(
        "", _TITLE_PART_SUFFIX_RE.sub("", clean)
    ).strip()
    return clean


def _matches_base(name: str, base: str) -> bool:
    return (len(base) < len(name)
            and name.casefold().startswith(base.casefold())
            and _boundary_after(name, len(base)))


def _single_movie_groups_for_root(
    root_name: str, root_dir: str, fs: Any
) -> list[dict[str, Any]]:
    try:
        entries = fs.scandir(root_dir)
    except OSError:
        return []
    all_dirs = sorted(
        name for name, is_dir in entries
        if is_dir and not name.startswith((".", "_"))
    )
    candidates: list[dict[str, Any]] = []
    for name in all_dirs:
        info = _single_movie_info(fs, root_dir, name)
        if info is not None:
            info["title"] = _sidecar_title(fs, root_dir, name, info["movie"])
            candidates.append(info)
    if not candidates:
        return []
    candidate_names = [item["name"] for item in candidates]

    bases: dict[str, tuple[str, int]] = {}

    def register(base: str, priority: int) -> None:
        key = normalize_name(base)
        if not key or not _has_content_token(base):
            return
        previous = bases.get(key)
        if previous is None or priority > previous[1]:
            bases[key] = (base, priority)

    for item in candidates:
        for base, priority in _dir_base_candidates(item["name"], item["title"]):
            register(base, priority)
    for base, priority in _common_base_candidates(candidate_names):
        register(base, priority)

    token_buckets: dict[str, list[str]] = defaultdict(list)
    for name in candidate_names:
        tokens = name.split()
        if tokens:
            token_buckets[tokens[0].casefold()].append(name)
    supports: dict[str, int] = {}
    for key, (base, _priority) in bases.items():
        first = base.split()[0].casefold() if base.split() else ""
        supports[key] = sum(
            1 for name in token_buckets.get(first, ())
            if _matches_base(name, base)
        )

    colon_support: dict[str, int] = defaultdict(int)
    for item in candidates:
        prefix = _title_colon_prefix(item.get("title", ""))
        if prefix:
            colon_support[normalize_name(prefix)] += 1

    by_casefold = {name.casefold(): name for name in all_dirs}
    assigned: dict[str, dict[str, Any]] = {}
    for item in candidates:
        name = item["name"]
        colon_prefix = _title_colon_prefix(item.get("title", ""))
        if colon_prefix and colon_support.get(normalize_name(colon_prefix), 0) >= 2 \
                and _matches_base(name, colon_prefix):
            existing = by_casefold.get(colon_prefix.casefold())
            proposed = existing or colon_prefix
            target_exists = existing is not None
            key = normalize_name(proposed)
            bucket = assigned.setdefault(
                key,
                {"root": root_name, "proposed_target": proposed,
                 "target_exists": target_exists, "directories": []},
            )
            if target_exists:
                bucket["target_exists"] = True
            bucket["directories"].append(item)
            continue
        existing_prefix = None
        for candidate in all_dirs:
            if candidate == name or len(candidate) >= len(name):
                continue
            if name.casefold().startswith(candidate.casefold()) \
                    and _boundary_after(name, len(candidate)):
                if existing_prefix is None or len(candidate) > len(existing_prefix):
                    existing_prefix = candidate
        if existing_prefix:
            proposed = existing_prefix
            target_exists = True
        else:
            eligible = []
            for key, (base, priority) in bases.items():
                if supports.get(key, 0) < 2 or not _matches_base(name, base):
                    continue
                eligible.append((supports[key], priority, len(base), base))
            if not eligible:
                continue
            proposed = max(eligible)[3]
            existing = by_casefold.get(proposed.casefold())
            if existing is not None:
                proposed = existing
                target_exists = True
            else:
                target_exists = False
        if normalize_name(proposed) == normalize_name(name):
            continue
        key = normalize_name(proposed)
        bucket = assigned.setdefault(
            key,
            {"root": root_name, "proposed_target": proposed,
             "target_exists": target_exists, "directories": []},
        )
        if target_exists:
            bucket["target_exists"] = True
        bucket["directories"].append(item)

    groups = []
    for bucket in assigned.values():
        directories = sorted(bucket["directories"], key=lambda item: item["name"])
        source_names = [item["name"] for item in directories]
        if not bucket["target_exists"] and len(directories) < 2:
            continue
        target = bucket["proposed_target"]
        options: list[str] = []
        seen_options: set[str] = set()

        def add_option(value: str) -> None:
            key = normalize_name(value)
            if key and key not in seen_options:
                seen_options.add(key)
                options.append(value)

        add_option(target)
        for existing in all_dirs:
            if existing in source_names:
                continue
            if existing.casefold() == target.casefold():
                add_option(existing)
                continue
            if any(
                len(existing) < len(src)
                and src.casefold().startswith(existing.casefold())
                and _boundary_after(src, len(existing))
                for src in source_names
            ):
                add_option(existing)
        groups.append({
            "id": f"{root_name}|{target}",
            "root": root_name,
            "proposed_target": target,
            "target_exists": bool(bucket["target_exists"]),
            "target_options": options,
            "directories": [
                {
                    "name": item["name"],
                    "movie": item["movie"],
                    "movies": item["movies"],
                    "movie_count": item["movie_count"],
                    "siblings": item["siblings"],
                    "title": item.get("title", ""),
                }
                for item in directories
            ],
        })
    return groups


def single_movie_dir_groups(
    cfg: Config,
    fs: Any = FS,
    llm_optimize: bool = False,
    log: Callable[[str], None] | None = None,
) -> list[dict[str, Any]]:
    """Single-movie directories grouped under a proposed common target name.

    A candidate directory contains recordings of a single episode plus their
    sibling files (multiple recordings only when they differ solely by
    copy/part markers); nested directories and multi-episode directories are
    ignored. Targets can be an existing shorter sibling directory or a
    proposed new name derived from the directory names and their EPG
    ``Title=`` sidecars. With ``llm_optimize=True`` the algorithmic proposals
    are additionally reviewed by the configured service or chat model (opt-in;
    failures keep the algorithmic result). Dry-run helper: it never changes
    the filesystem.
    """
    groups: list[dict[str, Any]] = []
    for root_name in cfg.organize_dirs:
        root_dir = fs.join(cfg.tv_dir, root_name)
        groups.extend(_single_movie_groups_for_root(root_name, root_dir, fs))
    if llm_optimize:
        return optimize_single_movie_groups_with_llm(
            groups, cfg, log or (lambda _message: None), fs=fs
        )
    return groups


_SINGLE_MOVIE_LLM_SYSTEM = """\
Du prüfst Vorschläge zum Zusammenfassen von Einzel-Film-Verzeichnissen in einer \
Mediathek. Pro Gruppe bekommst du Verzeichnisnamen, Filme, EPG-Titel, den \
algorithmischen Zielvorschlag, vorhandene Optionen und Beispiele vorhandener \
Filme in bestehenden Zielverzeichnissen.

Aufgabe pro Gruppe:
- "keep": Der Vorschlag ist ein sinnvoller gemeinsamer Serien-/Reihenname. \
Ein Vorschlag nur aus Füllwörtern (z. B. "Mit dem") ist nie sinnvoll.
- "change": Besserer gemeinsamer Name. Er muss ein echter Serien-/Reihentitel \
oder ein existierendes Zielverzeichnis sein, kurz und ohne Episodentitel. \
Bevorzuge existierende Verzeichnisse, wenn ihre vorhandenen Filme zur Gruppe \
passen. Ein EPG-Titel vor ":" ist ein starker Hinweis auf den Seriennamen.
- "drop": Die Verzeichnisse gehören nicht zusammen (z. B. "Mit dem Rad auf \
Irland" und "Mit dem Zug von Berlin nach Peking" haben keine gemeinsame Serie) \
oder kein sinnvoller gemeinsamer Name existiert. Nichts raten.

Erfinde keine Verzeichnisse, die nicht als Option, Präfix eines Verzeichnis-/
Filmnamens oder vorhandenes Verzeichnis in der Gruppe vorkommen.

Antworte AUSSCHLIESSLICH mit JSON:
{"reviews": [{"index": 1, "action": "keep|change|drop", "target": "", "grund": "kurz"}]}
Genau ein Eintrag pro Gruppe. "grund" höchstens 12 Wörter auf Deutsch."""


def _sample_movies(fs: Any, dir_path: str, limit: int = 12) -> list[str]:
    try:
        names = fs.listdir(dir_path)
    except OSError:
        return []
    return sorted(name for name in names if _is_video_name(name))[:limit]


def _target_dir_exists(fs: Any, cfg: Config, root: str, target: str) -> bool:
    try:
        return bool(fs.isdir(fs.join(cfg.tv_dir, root, target)))
    except OSError:
        return False


def _valid_llm_target(cfg: Config, fs: Any, group: dict[str, Any], target: str) -> bool:
    """Accept an LLM target only when it is grounded in this group's data."""
    target = target.strip()
    if not _valid_target_name(target) or not _has_content_token(target) or len(target) > 120:
        return False
    key = normalize_name(target)
    if any(normalize_name(option) == key for option in group.get("target_options", [])):
        return True
    for item in group.get("directories", []):
        if normalize_name(item.get("name", "")) == key:
            return True
        if _matches_base(item.get("name", ""), target):
            return True
        for movie in item.get("movies") or ([item.get("movie")] if item.get("movie") else []):
            stem = str(movie).rsplit(".", 1)[0]
            if normalize_name(stem) == key or _episode_stem_key(str(movie)) == key:
                return True
    return _target_dir_exists(fs, cfg, str(group.get("root", "")), target)


def _parse_single_movie_reviews(text: str, count: int) -> dict[int, tuple[str, str, str]]:
    """Lenient parsing of the LLM review JSON into ``{index: (action, target, reason)}``."""
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.strip("`")
        cleaned = cleaned.split("\n", 1)[1] if "\n" in cleaned else cleaned
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("no JSON object in the answer")
    data = json.loads(cleaned[start:end + 1])
    items = data.get("reviews") if isinstance(data, dict) else None
    if not isinstance(items, list):
        items = data.get("assignments") if isinstance(data, dict) else None
    if not isinstance(items, list):
        items = []
    result: dict[int, tuple[str, str, str]] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        index = item.get("index")
        if not isinstance(index, int) or not 1 <= index <= count:
            continue
        raw_action = str(item.get("action") or item.get("status") or item.get("verdict") or "").casefold()
        target = str(item.get("target") or item.get("ziel") or item.get("vorschlag") or "").strip()
        reason = ""
        for key in ("grund", "reason", "begruendung", "begründung", "rationale"):
            value = item.get(key)
            if isinstance(value, str) and value.strip():
                reason = " ".join(value.split())[:200]
                break
        if any(word in raw_action for word in ("drop", "split", "trenn", "keine", "no_merge", "no-merge")):
            action = "drop"
        elif any(word in raw_action for word in ("change", "änder", "aender", "rename", "neu")):
            action = "change"
        elif raw_action:
            action = "keep"
        elif target:
            action = "change"
        else:
            action = "keep"
        result[index] = (action, target, reason)
    return result


def optimize_single_movie_groups_with_llm(
    groups: list[dict[str, Any]],
    cfg: Config,
    log: Callable[[str], None],
    fs: Any = FS,
    settings: llm_chat.Settings | None = None,
) -> list[dict[str, Any]]:
    """Review proposals via the service or an explicitly configured chat session.

    Opt-in only: returns the input unchanged when no chat model is configured
    or the request fails. ``drop`` verdicts remove a group (the directories
    are left alone); ``change`` verdicts are accepted only when the target is
    grounded in the group's directories, titles, options or existing dirs.
    """
    if not groups:
        return groups
    if llm_client.enabled():
        session = None
        chunk_size = 10
        try:
            catalog = llm_client.discover()
        except (RuntimeError, ValueError):
            log("SINGLE MOVIE LLM ERROR: service discovery failed — keeping algorithmic proposals")
            return groups
        route = llm_router.fixed_chat(catalog)
        if route is None:
            log("SINGLE MOVIE LLM: no fixed chat model — keeping algorithmic proposals")
            return groups
        model = route.model
        refreshed = False
    else:
        settings = settings or llm_chat.Settings.from_env()
        if not settings.enabled():
            log("SINGLE MOVIE LLM: disabled (LLM_CHAT_BASE_URL/LLM_CHAT_MODEL not set) — keeping algorithmic proposals")
            return groups
        chunk_size = max(1, min(10, int(settings.chunk_size or 10)))
        session = llm_chat.ChatSession(settings)
        model = settings.model
    log(f"SINGLE MOVIE LLM REQUEST: groups={len(groups)} chunk_size={chunk_size} model={model}")
    optimized: list[dict[str, Any]] = []
    for chunk_start in range(0, len(groups), chunk_size):
        chunk = groups[chunk_start:chunk_start + chunk_size]
        payload = []
        for index, group in enumerate(chunk, start=1):
            root_dir = fs.join(cfg.tv_dir, str(group.get("root", "")))
            existing: dict[str, list[str]] = {}
            for option in list(group.get("target_options", []))[:4]:
                sample = _sample_movies(fs, fs.join(root_dir, str(option)))
                if sample:
                    existing[str(option)] = sample
            payload.append({
                "index": index,
                "id": group.get("id"),
                "root": group.get("root"),
                "vorschlag": group.get("proposed_target"),
                "ziel_existiert": bool(group.get("target_exists")),
                "optionen": group.get("target_options", []),
                "verzeichnisse": [
                    {
                        "name": item.get("name"),
                        "filme": item.get("movies") or ([item.get("movie")] if item.get("movie") else []),
                        "epg_titel": item.get("title", ""),
                    }
                    for item in group.get("directories", [])
                ],
                "vorhandene_filme": existing,
            })
        user = (
            "Gruppen:\n" + json.dumps(payload, ensure_ascii=False, indent=1)
            + "\n\nAntworte mit dem JSON-Objekt aus der Anweisung."
        )
        messages = [
            {"role": "system", "content": _SINGLE_MOVIE_LLM_SYSTEM},
            {"role": "user", "content": user},
        ]
        try:
            if session is None:
                route = llm_router.fixed_chat(catalog)
                if route is None:
                    optimized.extend(groups[chunk_start:])
                    break
                using_paid = False
                while True:
                    try:
                        response = route.complete(messages)
                        break
                    except llm_client.ServiceError as exc:
                        if exc.status_code == 429 and not using_paid and catalog.paid is not None:
                            log("SINGLE MOVIE LLM FALLBACK: quota")
                            route = catalog.paid
                            using_paid = True
                        elif exc.status_code == 404 and not refreshed:
                            refreshed = True
                            catalog = llm_client.discover()
                            replacement = catalog.paid if using_paid else llm_router.fixed_chat(catalog)
                            if replacement is None or replacement.id == route.id:
                                raise
                            route = replacement
                        else:
                            raise
                model = response.get("model", route.model)
                answer = response["choices"][0]["message"]["content"]
                if not isinstance(answer, str):
                    raise ValueError("invalid review answer")
            else:
                answer = session.ask(messages, lambda message: log(f"SINGLE MOVIE LLM {message}"))
            reviews = _parse_single_movie_reviews(answer, len(chunk))
        except (OSError, ValueError, LookupError, TypeError, RuntimeError) as exc:
            detail = str(exc) if isinstance(exc, llm_chat.RequestError) else type(exc).__name__
            log(f"SINGLE MOVIE LLM ERROR: {detail} — keeping algorithmic proposals")
            if isinstance(exc, llm_client.ServiceError) and exc.status_code in (404, 422, 429):
                optimized.extend(groups[chunk_start:])
                break
            optimized.extend(chunk)
            continue
        for index, group in enumerate(chunk, start=1):
            action, target, reason = reviews.get(index, ("keep", "", ""))
            if action == "drop":
                log(f"SINGLE MOVIE LLM DROP: {group.get('id')} — {reason or 'keine gemeinsame Serie'}")
                continue
            reviewed = dict(group)
            if action == "change" and target and normalize_name(target) != normalize_name(str(group.get("proposed_target", ""))):
                if _valid_llm_target(cfg, fs, group, target):
                    reviewed["proposed_target"] = target.strip()
                    reviewed["id"] = f"{group.get('root')}|{target.strip()}"
                    options = [target.strip()]
                    for option in group.get("target_options", []):
                        if normalize_name(str(option)) != normalize_name(target.strip()):
                            options.append(option)
                    reviewed["target_options"] = options
                    reviewed["target_exists"] = _target_dir_exists(fs, cfg, str(group.get("root", "")), target.strip())
                    reviewed["llm_action"] = "change"
                    reviewed["llm_reason"] = reason
                    log(f"SINGLE MOVIE LLM CHANGE: {group.get('id')} -> {target.strip()} — {reason}")
                else:
                    reviewed["llm_action"] = "keep"
                    reviewed["llm_reason"] = reason
                    log(f"SINGLE MOVIE LLM REJECTED: {group.get('id')} -> {target!r} is not grounded — keeping proposal")
            else:
                reviewed["llm_action"] = "keep"
                reviewed["llm_reason"] = reason
                if reason:
                    log(f"SINGLE MOVIE LLM KEEP: {group.get('id')} — {reason}")
            optimized.append(reviewed)
    if session is not None and session.active is not settings:
        model = f"{session.active.model} (fallback from {model})"
    log(f"SINGLE MOVIE LLM SUMMARY: groups_in={len(groups)} groups_out={len(optimized)} model={model}")
    return optimized


def _valid_target_name(name: str) -> bool:
    return bool(name) and name not in (".", "..") and "/" not in name and "\\" not in name


def consolidate_single_movie_dirs(
    cfg: Config,
    log: Callable[[str], None],
    apply: bool = False,
    fs: Any = FS,
    targets: dict[str, str] | None = None,
    undo_path: str | None = None,
    report_path: str | None = None,
    summary_path: str | None = None,
    llm_optimize: bool = False,
) -> dict:
    """Move files from single-movie directories into chosen common directories.

    ``targets`` maps group ids to the desired common target name; omitted groups
    are not touched. Without ``targets`` every proposed group is selected using
    its suggested target. New target directories are created only in apply
    mode. Moves never overwrite, size-verify every file, remove a source dir
    only when emptied, and record undo lines in ``<dest>|<source-dir>`` form.
    """
    recorded: list[str] = []
    _sink = log

    def log(message: str) -> None:          # noqa: F811
        recorded.append(message)
        _sink(message)

    groups = single_movie_dir_groups(cfg, fs=fs, llm_optimize=llm_optimize, log=log)
    by_id = {group["id"]: group for group in groups}
    selected: list[tuple[dict[str, Any], str]] = []
    summary = {"groups": 0, "entries_seen": 0, "moved": 0, "conflicts": 0,
               "skipped_existing": 0, "removed_dirs": 0, "new_dirs": 0,
               "errors": 0, "rename_errors": 0, "verified": True}
    if targets is None:
        selected = [(group, group["proposed_target"]) for group in groups]
    else:
        for group_id, target in sorted(targets.items()):
            group = by_id.get(group_id)
            if group is None:
                log(f"SINGLE MOVIE SKIP: unknown group '{group_id}'")
                summary["errors"] += 1
                continue
            selected.append((
                group,
                target if isinstance(target, str) and target.strip()
                else group["proposed_target"],
            ))

    undo_lines: list[str] = []
    rows: list[dict] = []
    meta = [
        f"generated : {datetime.now():%Y-%m-%d %H:%M:%S}",
        f"version   : {version_label()}",
        f"mode      : {'apply' if apply else 'dry run'}",
        f"roots     : {cfg.organize_dirs}",
        f"tv        : {cfg.tv_dir}",
        "action    : merge single-movie directories into chosen common target dirs",
        f"llm_review: {'on' if llm_optimize else 'off'}",
    ]
    for group, target_name in selected:
        target_name = target_name.strip()
        if not _valid_target_name(target_name):
            log(f"SINGLE MOVIE SKIP: invalid target '{target_name}' for {group['id']}")
            summary["errors"] += 1
            continue
        root_dir = fs.join(cfg.tv_dir, group["root"])
        source_names = [item["name"] for item in group["directories"]]
        try:
            root_entries = fs.listdir(root_dir)
        except OSError:
            root_entries = []
        actual_target = target_name
        for entry in root_entries:
            if entry.casefold() == target_name.casefold():
                actual_target = entry
                break
        target_dir = fs.join(root_dir, actual_target)
        if fs.lexists(target_dir) and not fs.isdir(target_dir):
            log(f"SINGLE MOVIE SKIP: target is not a directory {target_dir}")
            summary["errors"] += 1
            continue
        target_exists = fs.isdir(target_dir)
        if actual_target in source_names:
            source_names = [name for name in source_names if name != actual_target]
        if not target_exists and apply:
            fs.makedirs(target_dir)
            summary["new_dirs"] += 1
            log(f"SINGLE MOVIE TARGET: created {target_dir}")
        if target_exists:
            try:
                target_names = {name.casefold() for name in fs.listdir(target_dir)}
            except OSError:
                target_names = set()
        else:
            target_names = set()
        summary["groups"] += 1
        row = {"root": root_dir, "target": actual_target,
               "variants": [item["name"] for item in group["directories"]],
               "moves": 0, "conflicts": 0}
        rows.append(row)
        log(f"SINGLE MOVIE GROUP: {group['id']} -> {target_dir} "
            f"(dirs={[item['name'] for item in group['directories']]})")
        for source in source_names:
            source_dir = fs.join(root_dir, source)
            try:
                entries_to_move = sorted(fs.listdir(source_dir))
            except OSError as exc:
                log(f"SINGLE MOVIE ERROR: cannot list {source_dir} ({exc})")
                summary["errors"] += 1
                continue
            for entry in entries_to_move:
                src = fs.join(source_dir, entry)
                summary["entries_seen"] += 1
                if entry.casefold() in target_names:
                    log(f"SINGLE MOVIE SKIP: {src} (already in {target_dir} — left in place)")
                    summary["skipped_existing"] += 1
                    summary["verified"] = False
                    continue
                if fs.isdir(src):
                    log(f"SINGLE MOVIE SKIP: {src} (subdirectory — left in place)")
                    summary["skipped_existing"] += 1
                    summary["verified"] = False
                    continue
                dest = fs.join(target_dir, entry)
                log(f"SINGLE MOVIE MOVE: {src} -> {dest}")
                if not apply:
                    summary["moved"] += 1
                    row["moves"] += 1
                    target_names.add(entry.casefold())
                    continue
                if fs.lexists(dest):
                    log(f"SINGLE MOVIE SKIP: {src} -> {dest} (destination exists — left in place)")
                    summary["skipped_existing"] += 1
                    summary["verified"] = False
                    continue
                expected = fs.size(src)
                try:
                    fs.rename(src, dest)
                except OSError as exc:
                    log(f"SINGLE MOVIE ERROR: {src} -> {dest} ({exc}) — source left untouched")
                    summary["rename_errors"] += 1
                    summary["verified"] = False
                    continue
                # record the undo line the moment the rename committed — a
                # later size mismatch must not lose the undo record
                undo_lines.append(f"{dest}|{source_dir}")
                actual = fs.size(dest)
                if expected is not None and actual != expected:
                    log(f"SINGLE MOVIE VERIFY ERROR: {dest} has {actual} bytes, "
                        f"expected {expected} (source {src})")
                    summary["rename_errors"] += 1
                    summary["verified"] = False
                    continue
                summary["moved"] += 1
                row["moves"] += 1
                target_names.add(entry.casefold())
            if apply:
                try:
                    if fs.listdir(source_dir):
                        log(f"SINGLE MOVIE KEEP: {source_dir} (not empty)")
                    else:
                        fs.rmdir(source_dir)
                        summary["removed_dirs"] += 1
                        log(f"SINGLE MOVIE RMDIR: {source_dir} (empty)")
                except OSError as exc:
                    log(f"SINGLE MOVIE ERROR: cannot remove {source_dir} ({exc})")
                    summary["errors"] += 1
    if apply:
        # per-entry accounting uses only the per-entry counters; group-level
        # errors (listing, rmdir, undo write) never inflate it
        accounted = (summary["moved"] + summary["skipped_existing"]
                     + summary["rename_errors"])
        unaccounted = summary["entries_seen"] - accounted
        if unaccounted != 0:
            summary["verified"] = False
            log(f"SINGLE MOVIE VERIFY ERROR: {summary['entries_seen']} entries seen but "
                f"{accounted} accounted for")
        else:
            log(f"SINGLE MOVIE VERIFY: all {summary['entries_seen']} entries accounted for")
        if undo_path and undo_lines:
            try:
                with open(undo_path, "w", encoding="utf-8", newline="\n") as fh:
                    fh.write("# move_transcoded single-movie-dir undo log — one moved entry per line: "
                             "<current-path>|<original-dir>\n")
                    fh.writelines(line + "\n" for line in undo_lines)
                log(f"SINGLE MOVIE UNDO: wrote {len(undo_lines)} entries to {undo_path}")
            except OSError as exc:
                log(f"SINGLE MOVIE ERROR: cannot write undo log {undo_path} ({exc})")
                summary["errors"] += 1
    log(f"SINGLE MOVIE SUMMARY: {summary}")
    _write_reports(
        report_path, summary_path, meta, rows, recorded,
        title="merge single-movie directories into common target dirs",
        summary_title="SINGLE-MOVIE-DIRS — summary (target per group)",
    )
    return summary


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
               "rename_errors": 0, "verified": True}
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
                    summary["verified"] = False
                    continue
                expected = fs.size(src)
                try:
                    fs.rename(src, dest)
                except OSError as exc:
                    log(f"COLLAPSE ERROR: {src} -> {dest} ({exc}) — source left untouched")
                    summary["rename_errors"] += 1
                    summary["verified"] = False
                    continue
                # record the undo line the moment the rename committed — a
                # later size mismatch must not lose the undo record
                undo_lines.append(f"{dest}|{source_dir}")
                actual = fs.size(dest)
                if expected is not None and actual != expected:
                    log(f"COLLAPSE VERIFY ERROR: {dest} has {actual} bytes, "
                        f"expected {expected} (source {src})")
                    summary["rename_errors"] += 1
                    summary["verified"] = False
                    continue
                summary["moved"] += 1
                row["moves"] += 1
                target_names.add(entry.casefold())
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
        # per-entry accounting uses only the per-entry counters; group-level
        # errors (listing, rmdir, undo write) never inflate it
        accounted = summary["moved"] + summary["skipped_existing"] + summary["rename_errors"]
        unaccounted = summary["entries_seen"] - accounted
        if unaccounted != 0:
            summary["verified"] = False
            log(f"COLLAPSE VERIFY ERROR: {summary['entries_seen']} entries seen but "
                f"{accounted} accounted for")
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
               "errors": 0, "rename_errors": 0, "verified": True}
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
                    summary["rename_errors"] += 1
                    continue
                # record the undo line the moment the rename committed — a
                # later size mismatch must not lose the undo record
                undo_lines.append(f"{dest}|{src_dir}")
                actual_size = fs.size(dest)
                if expected_size is not None and actual_size != expected_size:
                    log(f"MERGE VERIFY ERROR: {dest} has {actual_size} bytes, "
                        f"expected {expected_size} (source {src})")
                    summary["rename_errors"] += 1
                    summary["verified"] = False
                    continue
                summary[summary_key] += 1
                if kind == "MOVE":
                    target_names.add(entry.casefold())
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
        # per-entry accounting uses only the per-entry counters; group-level
        # errors (listing, rmdir, undo write) never inflate it
        accounted = (summary["moved"] + summary["conflicts"]
                     + summary["skipped_existing"] + summary["rename_errors"])
        unaccounted = summary["entries_seen"] - accounted
        if unaccounted != 0:
            summary["verified"] = False
            log(f"MERGE VERIFY ERROR: {summary['entries_seen']} entries seen but "
                f"{accounted} accounted for — {unaccounted} unaccounted; "
                "inspect the source dirs")
        else:
            log(f"MERGE VERIFY: all {summary['entries_seen']} entries accounted for "
                f"(moved={summary['moved']}, quarantined={summary['conflicts']}, "
                f"skipped={summary['skipped_existing']}, rename_errors={summary['rename_errors']})")
    _write_reports(report_path, summary_path, meta, rows, recorded)
    return summary
