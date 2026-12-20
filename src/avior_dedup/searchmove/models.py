"""Domain types for the Search & Move feature."""

from __future__ import annotations

import enum
from dataclasses import dataclass, field


class ActivityMode(enum.Enum):
    """What to do with matched files."""

    COPY = "copy"
    MOVE = "move"
    DELETE = "delete"
    TEST = "test"


@dataclass
class SearchMatch:
    """A single file that matched a search expression."""

    file_path: str
    matched_expression: str  # e.g. "rating:>5.4 & nfostatus:!exists"
    found_values: str  # e.g. "6.0 | !exists"


@dataclass
class MoveRecord:
    """Result of a single file action (move/copy/delete)."""

    src: str
    dst: str
    status: str  # "moved", "copied", "deleted", "test run", "error", "already exists"


@dataclass
class SearchMoveJobResult:
    """Aggregated result of a complete search-move job."""

    files_scanned: int = 0
    files_matched: int = 0
    action_counts: dict[str, int] = field(default_factory=dict)
    matches: list[SearchMatch] = field(default_factory=list)
    log_path: str | None = None
    # Timing information (seconds)
    scan_seconds: float = 0.0
    search_seconds: float = 0.0
    execute_seconds: float = 0.0
    total_seconds: float = 0.0


# File suffixes considered part of the same media set: ONE shared table for
# every module (see avior_dedup.sibling_sets) so sibling detection cannot
# diverge between searchmove, move_transcoded and add_rating.
from avior_dedup.sibling_sets import (  # noqa: F401 — re-exported contract
    MD_CANDIDATES,
    RELATED_SUFFIXES,
    STRIP_EXTENSIONS,
    VIDEO_SUFFIXES,
    strip_to_stem,
)
