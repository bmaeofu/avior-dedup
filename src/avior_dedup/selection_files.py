"""Selection file safety shared by the preview and the CLI worker."""

import stat
from pathlib import Path


class SelectionError(Exception):
    """An actionable, safe-to-display error without provider URLs or secrets."""


def _regular(path: Path) -> bool:
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return False
    if stat.S_ISLNK(mode):
        raise SelectionError('Symlinks are not supported')
    if not stat.S_ISREG(mode):
        raise SelectionError('Expected a regular file')
    return True
