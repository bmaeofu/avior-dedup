from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Optional


class SelectionPriority(str, Enum):
    """Criteria for selecting the best film, applied in configured list order."""
    MULTICHANNEL = "multichannel"
    RESOLUTION = "resolution"
    FEWER_ERRORS = "fewer_errors"
    RECORDING_DATE = "recording_date"
    CLOSEST_DURATION = "closest_duration"
    YEAR_MATCH = "year_match"
    SERIES_MARKER_COMPLETENESS = "series_marker_completeness"
    LOG_INCLUDE = "log_include"


DEFAULT_SELECTION_PRIORITIES = [
    SelectionPriority.MULTICHANNEL,
    SelectionPriority.RESOLUTION,
    SelectionPriority.FEWER_ERRORS,
    SelectionPriority.LOG_INCLUDE,
    SelectionPriority.YEAR_MATCH,
    SelectionPriority.SERIES_MARKER_COMPLETENESS,
    SelectionPriority.CLOSEST_DURATION,
    SelectionPriority.RECORDING_DATE,
]


@dataclass
class GroupKeys:
    """Grouping keys for a single file, used to determine display names."""
    exact: str
    lower: str = ""
    semantic: str = ""


@dataclass
class FileRecord:
    file: str
    video_exists: bool
    error_count: Optional[int] = None
    mod_date: Optional[float] = None
    multichannel: Optional[bool] = None
    audio_format: Optional[str] = None
    resolution: Optional[int] = None
    video_duration: Optional[float] = None
    rec_duration: Optional[int] = None
    rec_date: Optional[str] = None
    nfo_year: Optional[int] = None
    txt_year: Optional[int] = None
    # True when the .log matches an avior-go log_include term, i.e. the copy is
    # marked for replacement. None when no log could be analysed.
    log_include_match: Optional[bool] = None


@dataclass
class MoveAction:
    dst_root: str
    action: str
    group_name: str
    resolution: Optional[int] = None
