"""Rotate the module's state files into dated archives before a new scan.

Ported from the standalone app's web worker: state files were archived into
``<state>/YYYY-MM-DD`` and only the ten newest dates were kept. The CLI scan
must do the same, because the integrated app runs the CLI instead of that
worker.
"""

from __future__ import annotations

import shutil
from datetime import datetime
from pathlib import Path
from typing import Callable


def archive_state_before_scan(state_dir: str, log: Callable[[str], None]) -> None:
    """Move loose state files into a dated folder and keep ten dated archives."""
    state = Path(state_dir)
    state.mkdir(parents=True, exist_ok=True)
    files = [path for path in state.iterdir() if path.is_file()]
    if files:
        archive = state / datetime.now().strftime("%Y-%m-%d")
        archive.mkdir(exist_ok=True)
        for source in files:
            destination = archive / source.name
            if destination.exists():
                destination = archive / (
                    f"{source.stem}-{datetime.now():%H%M%S}{source.suffix}"
                )
            shutil.move(str(source), str(destination))
        log(f"STATE ARCHIVE: {len(files)} Datei(en) nach {archive} verschoben")

    archives = sorted(
        (path for path in state.iterdir() if path.is_dir()),
        key=lambda path: path.stat().st_mtime,
        reverse=True,
    )
    for old_archive in archives[10:]:
        shutil.rmtree(old_archive)
        log(f"STATE ARCHIVE: altes Archiv gelöscht: {old_archive}")
