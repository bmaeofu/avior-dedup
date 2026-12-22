"""Read-only directory browsing inside the container's media share.

The browser is confined to ``/media`` (the UNRAID user share mount): it lists
immediate subdirectories only, never files, never dot-prefixed directories,
and rejects any path that resolves outside the root (including symlink
escapes). Used by the source-path pickers in the web UI.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

MEDIA_ROOT = Path("/media")


class BrowseError(ValueError):
    """The requested path is outside the allowed root or not a directory."""


class BrowseNotFoundError(FileNotFoundError):
    """The requested path does not exist."""


def browse_directories(
    path: str | None,
    root: Path | None = None,
) -> dict[str, Any]:
    """List the immediate subdirectories of ``path`` under ``root``.

    ``path`` is ``None``/empty for the root itself. Returns
    ``{"path", "parent", "dirs"}`` where ``parent`` is ``None`` at the root
    and each entry is ``{"name", "path"}`` sorted case-insensitively.
    """
    base = (root or MEDIA_ROOT).resolve()
    raw = (path or "").strip()
    if not raw:
        target = base
    elif Path(raw).is_absolute():
        target = Path(raw).resolve()
    else:
        raise BrowseError("Only absolute paths under /media are allowed")

    if not target.is_relative_to(base):
        raise BrowseError("Path is outside the allowed root")
    if not target.exists():
        raise BrowseNotFoundError(f"Directory does not exist: {target}")
    if not target.is_dir():
        raise BrowseError("Path is not a directory")

    dirs: list[dict[str, str]] = []
    try:
        with os.scandir(target) as entries:
            for entry in entries:
                if entry.name.startswith("."):
                    continue
                try:
                    resolved = Path(entry.path).resolve()
                except OSError:
                    continue
                if not resolved.is_relative_to(base):
                    continue
                if not resolved.is_dir():
                    continue
                dirs.append({"name": entry.name, "path": str(resolved)})
    except OSError as exc:
        raise BrowseError(f"Cannot read directory: {exc}") from exc

    dirs.sort(key=lambda item: item["name"].casefold())
    return {
        "path": str(target),
        "parent": str(target.parent) if target != base else None,
        "dirs": dirs,
    }
