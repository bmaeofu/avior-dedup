"""Rotate the module's state files into dated archives before a new scan.

Ported from the standalone app's web worker: state files were archived into
``<state>/YYYY-MM-DD`` and only the ten newest dates were kept. The CLI scan
must do the same, because the integrated app runs the CLI instead of that
worker.

Safety rules:
* only KNOWN state filenames are archived — an operator's file dropped into
  the state dir must never be swept away;
* only directories named ``YYYY-MM-DD`` are pruned by retention — any other
  subdirectory is foreign and stays;
* archive destinations are collision-free — a re-run on the same day never
  overwrites a previously archived file.
"""

from __future__ import annotations

import re
import shutil
from datetime import datetime
from pathlib import Path
from typing import Callable

# Files this module itself writes into the state dir. Anything else found
# there belongs to someone else and must not be moved.
KNOWN_STATE_FILES: frozenset[str] = frozenset({
    "transfer.log", "moveplan.txt", "undo.txt", "to_be_moved.txt",
    "merge_undo.txt", "merge_report.txt", "merge_summary.txt",
    "single_movie_undo.txt", "single_movie_report.txt",
    "single_movie_summary.txt",
    "collapse_undo.txt", "collapse_report.txt", "collapse_summary.txt",
    "reclassify_report.json", "reclassify_approved.json",
    "reclassify_moveplan.txt", "reclassify_undo.txt",
    "llm_genre_audit_cache.json",
    "moveplan_dok.txt", "moveplan_serie.txt", "moveplan_krimi.txt",
    "moveplan_musikvideos.txt", "moveplan_unterhaltung.txt",
    "moveplan_org_krimi.txt", "moveplan_org_serie.txt",
    "moveplan_org_dok.txt", "moveplan_org_unterhaltung.txt",
})

# Numbered siblings of the known files (undo_001.txt, to_be_moved_001.txt,
# reclassify_errors_run_<id>_<stamp>.log).
KNOWN_STATE_PREFIXES: tuple[str, ...] = (
    "undo_", "to_be_moved_", "reclassify_errors_run_",
)

# Retention only ever prunes our own dated archive directories.
DATE_DIR_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _is_known_state_file(name: str) -> bool:
    """True when the module itself writes a file with this name."""
    return name in KNOWN_STATE_FILES or name.startswith(KNOWN_STATE_PREFIXES)


def _unique_destination(archive: Path, source: Path) -> Path:
    """A free destination for ``source`` inside ``archive`` — never a clobber."""
    destination = archive / source.name
    if not destination.exists():
        return destination
    stamp = datetime.now().strftime("%H%M%S")
    candidate = archive / f"{source.stem}-{stamp}{source.suffix}"
    index = 1
    while candidate.exists():
        candidate = archive / f"{source.stem}-{stamp}__{index}{source.suffix}"
        index += 1
    return candidate


def archive_state_before_scan(state_dir: str, log: Callable[[str], None]) -> None:
    """Move known state files into a dated folder and keep ten dated archives."""
    state = Path(state_dir)
    state.mkdir(parents=True, exist_ok=True)
    files = [
        path for path in state.iterdir()
        if path.is_file() and _is_known_state_file(path.name)
    ]
    if files:
        archive = state / datetime.now().strftime("%Y-%m-%d")
        archive.mkdir(exist_ok=True)
        for source in files:
            destination = _unique_destination(archive, source)
            shutil.move(str(source), str(destination))
        log(f"STATE ARCHIVE: {len(files)} Datei(en) nach {archive} verschoben")

    # Retention prunes ONLY our own dated archive dirs — a foreign
    # subdirectory (operator notes, mounted data) is never touched.
    archives = sorted(
        (path for path in state.iterdir()
         if path.is_dir() and DATE_DIR_RE.match(path.name)),
        key=lambda path: path.stat().st_mtime,
        reverse=True,
    )
    for old_archive in archives[10:]:
        shutil.rmtree(old_archive)
        log(f"STATE ARCHIVE: altes Archiv gelöscht: {old_archive}")
