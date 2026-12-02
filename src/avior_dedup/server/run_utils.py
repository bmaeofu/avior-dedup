"""Shared helpers for starting module run subprocesses."""

from __future__ import annotations

import os
import re


def _retry_base_name(source_dir: str, filename: str) -> str:
    """Strip one trailing retry counter when it belongs to an existing chain.

    ``rating_output_001.txt`` becomes ``rating_output.txt`` when that file
    exists, so repeated retries count on as _002, _003 … instead of stacking
    suffixes. A name like ``movies_2026.txt`` is kept when the stripped base
    does not exist — the suffix is then part of the name, not a counter.
    """
    stem, ext = os.path.splitext(filename)
    match = re.match(r"^(.*)_\d{3,}$", stem)
    if match:
        stripped = match.group(1) + ext
        if os.path.exists(os.path.join(source_dir, stripped)):
            return stripped
    return filename


def next_free_output_file(source_dir: str, name: str) -> str:
    """Return a non-conflicting output path inside *source_dir*.

    ``rating_output.txt`` stays as-is when free; otherwise the first unused
    ``rating_output_001.txt``, ``rating_output_002.txt``, … is returned.
    Directory components in *name* are discarded so the output always stays
    inside the source directory.
    """
    filename = os.path.basename((name or "").strip()) or "rating_output.txt"
    filename = _retry_base_name(source_dir, filename)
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
