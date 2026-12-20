"""Atomic file writes for server-managed configuration files.

A crash mid-write leaves the previous file intact — readers never see a
half-written configuration. The temp file is created in the target's own
directory so ``os.replace`` stays a same-filesystem rename.
"""

from __future__ import annotations

import os
import tempfile
from typing import Any

import yaml


def atomic_write_text(path: str, text: str) -> None:
    """Write ``text`` through a temp file in the target dir, then os.replace."""
    directory = os.path.dirname(path) or "."
    fd, temporary = tempfile.mkstemp(
        dir=directory, prefix=".tmp-", suffix="-" + os.path.basename(path)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        os.replace(temporary, path)
    except BaseException:
        try:
            os.remove(temporary)
        except OSError:
            pass
        raise


def atomic_write_yaml(path: str, data: Any) -> None:
    """Serialize ``data`` as YAML and write it atomically."""
    atomic_write_text(path, yaml.dump(data, allow_unicode=True))
