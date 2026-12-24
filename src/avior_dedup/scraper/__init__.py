"""Scraper-Modul (NFO-Erstellung aus Video-Dateien).

Portiert aus movie-scraper-ui (`scraper/scraper/`); die Kandidaten-/Such-/LLM-
Logik liegt weiterhin in der Bibliothek `movie_metadata`.

Modules are split by concern: `cli` (argparse + RunConfig wiring), `scan`
(directory loop, SUMMARY line), `file_processor` (per-file NFO creation and
artwork handling), `nfo_builder`, `title_candidates`, `filters`, `markers`,
`logging_utils`, `models`.
"""

from .models import FileStatus, ScanSummary
from .scan import run_create_missing_nfo_scan
from .file_processor import create_missing_nfo_from_mkv

__all__ = [
    "FileStatus",
    "ScanSummary",
    "run_create_missing_nfo_scan",
    "create_missing_nfo_from_mkv",
]
