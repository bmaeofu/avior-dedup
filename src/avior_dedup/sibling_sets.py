"""Shared sibling-set tables and the stem helper.

ONE table for every consumer (searchmove, move_transcoded, add_rating): a
moved/copied recording always takes the same sidecars along, and stem equality
must be byte-identical across modules — divergent copies once silently
dropped subtitles for one module while moving them for another.

Contract:
* ``MD_CANDIDATES`` — sidecar suffixes belonging to one recording stem,
  including the subtitle sidecars (``.srt``/``.ttml``/``.ass``);
* ``VIDEO_SUFFIXES`` — the video files themselves (including ``.mpg``);
* ``RELATED_SUFFIXES`` — the union, longest-first for greedy matching;
* ``STRIP_EXTENSIONS`` — extensions stripped repeatedly from the stem;
* ``strip_to_stem`` — the canonical stem of a media filename
  (``X.mkv.INFO.log`` -> ``X``).

``.batch.log`` is intentionally NOT part of the set.
"""

from __future__ import annotations

import os

MD_CANDIDATES: list[str] = [
    ".txt", ".log", ".mp2", ".mp4", ".mkv", ".ts", ".nfo",
    ".mp2.log", ".mpg.log", ".mkv.log", ".plot.txt",
    "-fanart.jpg", "-poster.jpg", "-landscape.jpg", "-thumb.jpg",
    ".mp4.INFO.log", ".mp2.INFO.log", ".ts.INFO.log", ".mkv.INFO.log",
    # Subtitles belong to the recording and move with it.
    ".srt", ".ttml", ".ass",
]

VIDEO_SUFFIXES: list[str] = [".mkv", ".ts", ".mpg", ".mp4"]

# Unified sibling suffixes (md candidates + video suffixes), ordered
# longest-first so greedy matching strips the right suffix.
RELATED_SUFFIXES: list[str] = sorted(
    set(MD_CANDIDATES + VIDEO_SUFFIXES), key=len, reverse=True
)

# Extensions that should be stripped repeatedly from the stem
# (e.g. "movie.mkv.INFO" -> "movie")
STRIP_EXTENSIONS: frozenset[str] = frozenset(
    {".info", ".mkv", ".ts", ".mpg", ".mp2", ".nfo"}
)


def strip_to_stem(filename: str) -> str:
    """Extract the base stem from a media filename.

    Strips the longest known compound suffix (e.g. ``.mkv.INFO.log``) and
    then repeatedly removes known extensions so that ``movie.mkv.INFO``
    becomes ``movie``. A filename with no known suffix falls back to
    ``os.path.splitext``.
    """
    lower = filename.casefold()
    stem = filename
    for suffix in RELATED_SUFFIXES:
        if lower.endswith(suffix):
            stem = filename[: -len(suffix)]
            break
    else:
        stem = os.path.splitext(filename)[0]

    while True:
        ext = os.path.splitext(stem)[1].casefold()
        if ext in STRIP_EXTENSIONS:
            stem = os.path.splitext(stem)[0]
        else:
            break

    return stem
