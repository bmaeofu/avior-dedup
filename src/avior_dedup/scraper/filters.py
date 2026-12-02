"""Verzeichnis- und Genre-Filter für den Scrape-Scan.

- Erkennung ignorierter Verzeichnisse (Auswahl pro Lauf, `RunConfig.ignored_dirs`)
- Video-Datei-Endungen
- Positive-Selection-Genre-Filter (Non-Movie überspringen)
"""

from __future__ import annotations

import os
from typing import Any

from movie_metadata.metadata import (
    load_movie_genres as _load_movie_genres,
    is_movie_genre_match,
)

#: Unterstützte Video-Dateiendungen.
VIDEO_SUFFIXES: tuple[str, ...] = (".mkv", ".mp4")


def is_ignored(name: str, relative_path: str, patterns: list[str]) -> bool:
    """Prüft, ob ein Verzeichnis übersprungen werden soll.

    Berücksichtigt versteckte Verzeichnisse (`.`-Präfix) sowie die im Lauf
    ausgewählten Muster (`--ignored-dirs`): exakter Name, Pfad-Präfix oder
    Teilpfad-Segment.
    """
    if name.startswith("."):
        return True
    if relative_path == ".":
        return False
    for pattern in patterns:
        if pattern is None:
            continue
        part = str(pattern).strip().lower()
        if not part:
            continue
        if part == name.lower():
            return True
        if os.path.normpath(relative_path).lower().startswith(os.path.normpath(part).lower() + os.sep):
            return True
        if part in [p.lower() for p in relative_path.replace("\\", "/").split("/")]:
            return True
    return False


def load_movie_genres(source_dir: str) -> list[str] | None:
    """Lädt die Positiv-Selektion-Genre-Keywords (Default oder Override-YAML)."""
    return _load_movie_genres(source_dir)


def is_nonmovie(txt_meta: dict | None, movie_genres: list[str] | None) -> bool:
    """True, wenn die Metadaten-Zeile existiert, aber kein positives Genre-Keyword enthält."""
    txt_meta = txt_meta or {}
    return not is_movie_genre_match(
        txt_meta.get("info_line"),
        txt_meta.get("description_meta_line"),
        movie_genres,
    )
