"""Shared helpers for starting module run subprocesses."""

from __future__ import annotations

import os


def next_free_output_file(source_dir: str, name: str) -> str:
    """Return a non-conflicting output path inside *source_dir*.

    ``rating_output.txt`` stays as-is when free; otherwise the first unused
    ``rating_output_001.txt``, ``rating_output_002.txt``, … is returned.
    Directory components in *name* are discarded so the output always stays
    inside the source directory.
    """
    filename = os.path.basename((name or "").strip()) or "rating_output.txt"
    candidate = os.path.join(source_dir, filename)
    if not os.path.exists(candidate):
        return candidate
    stem, ext = os.path.splitext(filename)
    counter = 1
    while True:
        candidate = os.path.join(source_dir, f"{stem}_{counter:03d}{ext}")
        if not os.path.exists(candidate):
            return candidate
        counter += 1
