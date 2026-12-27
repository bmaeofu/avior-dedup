from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from avior_dedup.dedup.models import SelectionPriority


class JobRequest(BaseModel):
    """Request parameters for a duplicate scan or move."""
    mode: Literal["m", "f"]
    source: str
    target: str
    ignored_directories: list[str] = Field(default_factory=list)
    logname: str = "dedup_log.txt"
    duptype: Literal["case", "exact", "semantic", "both", "all"] = "case"
    error_target: str | None = None
    novideo_target: str | None = None
    max_errors_when_mc: int = 0
    max_duration_diff_longer: int = 600
    max_duration_diff_shorter: int = 240
    selection_priorities: list[SelectionPriority] = Field(
        default_factory=lambda: [
            SelectionPriority.MULTICHANNEL,
            SelectionPriority.RESOLUTION,
            SelectionPriority.FEWER_ERRORS,
            SelectionPriority.LOG_INCLUDE,
            SelectionPriority.YEAR_MATCH,
            SelectionPriority.SERIES_MARKER_COMPLETENESS,
            SelectionPriority.CLOSEST_DURATION,
            SelectionPriority.RECORDING_DATE,
        ]
    )
    keep_resolution_audio_variants: bool = False
    semantic_prefixes: list[str] = Field(default_factory=lambda: [r"terra\s*x\s*-\s*"])
    remove_episode_nos: bool = False
    remove_spaces: bool = False
    remove_non_episode_parens: bool = False
    replace_underscores: bool = False
    require_identical_nfo_year: bool = False
    require_identical_txt_year: bool = False
    require_videoduration_match: bool = False
    discard_groups_with_distinct_episodes: bool = False


class RerunRequest(BaseModel):
    """Body for repeating a stored run; only the mode may be overridden."""
    mode: str | None = None


class ProgressSnapshot(BaseModel):
    phase: str = ""
    current_file: str | None = None
    current_dir: str | None = None
    dirs_completed: int = 0
    dirs_total: int = 0
    files_scanned: int = 0
    groups_found: int = 0
    files_planned: int = 0
    files_moved: int = 0
    total_files_to_move: int = 0
    probe_done: int = 0
    probe_total: int = 0


class JobResult(BaseModel):
    files_scanned: int
    groups_found: int
    action_counts: dict[str, int]
    action_sizes: dict[str, int] = {}
    log_path: str | None


# ---------------------------------------------------------------------------
# Search & Move schemas
# ---------------------------------------------------------------------------

class SearchMoveRequest(BaseModel):
    mode: Literal["copy", "move", "delete", "test"]
    source: str
    dest: str
    ignored_directories: list[str] = Field(default_factory=list)
    extensions: list[str] = Field(default_factory=lambda: [".nfo"])
    search_expressions: list[str]
    recursive: bool = False
    preserve_dirs: bool = False
    logname: str = "searchmove_log.txt"


class SearchMoveMatchEntry(BaseModel):
    file_path: str
    matched_expression: str
    found_values: str


class SearchMoveResult(BaseModel):
    files_scanned: int
    files_matched: int
    action_counts: dict[str, int]
    matches: list[SearchMoveMatchEntry] = []
    log_path: str | None


# ---------------------------------------------------------------------------
# Add Rating schemas
# ---------------------------------------------------------------------------

class AddRatingRequest(BaseModel):
    source_dir: str
    output_file: str = "rating_output.txt"
    flags: list[str] = Field(default_factory=list)


class SourceDirCreate(BaseModel):
    path: str


# ---------------------------------------------------------------------------
# Scraper schemas
# ---------------------------------------------------------------------------

class MoveTranscodedRequest(BaseModel):
    kind: str
    only: str | None = None
    undo_file: str | None = None
    targets: dict[str, str] | None = None
    retry_run: str | None = None


class ScraperRequest(BaseModel):
    source_dir: str
    output_file: str = "scraper_output.txt"
    flags: list[str] = Field(default_factory=list)


class GenresUpdate(BaseModel):
    genres: list[str]


class IgnoredDirsUpdate(BaseModel):
    dirs: list[str]


# ---------------------------------------------------------------------------
# Shared schemas
# ---------------------------------------------------------------------------

class JobStatus(BaseModel):
    job_id: str
    state: str
    progress: ProgressSnapshot | None = None
    result: JobResult | SearchMoveResult | None = None
    error: str | None = None


class ConfigUpdate(BaseModel):
    content: Any
