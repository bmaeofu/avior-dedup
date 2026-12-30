"""Pydantic-Modelle für den Scraper-CLI-Teil.

Enthält die domänenspezifischen Datenstrukturen des Scraper-Orchestrierungsteils
(aus dem bisherigen `C:\\repos\\scraper`), typisiert mit Pydantic.
"""

from enum import Enum

from pydantic import BaseModel


class FileStatus(str, Enum):
    """Ergebnis der NFO-Erstellung für eine einzelne Videodatei.

    Werte entsprechen den bisherigen String-Rückgaben von
    `create_missing_nfo_from_mkv`.
    """
    CREATED = "created"
    UPDATED_ARTWORK = "updated_artwork"
    ARTWORK_EXISTS = "artwork_exists"
    ARTWORK_NO_TMDB_ID = "artwork_no_tmdb_id"
    ARTWORK_NO_TMDB_SOURCE = "artwork_no_tmdb_source"
    ARTWORK_NO_POSTER_SOURCE = "artwork_no_poster_source"
    ARTWORK_NO_FANART_SOURCE = "artwork_no_fanart_source"
    ARTWORK_FAILED = "artwork_failed"
    EXISTS = "exists"
    SKIPPED = "skipped"
    FAILED = "failed"
    SKIPPED_NONMOVIE = "skipped_nonmovie"
    SKIPPED_SERIES = "skipped_series"
    #: Übersprungen, weil ein früherer Scrape fehlschlug und der Ausschlusszeitraum
    #: (`exclude_failed_days`) noch nicht abgelaufen ist (.scrapefail-Marker vorhanden).
    SKIPPED_EXCLUDED = "skipped_excluded"


class ScanSummary(BaseModel):
    """Aggregierte Zähler eines kompletten Scans über ein Quellverzeichnis."""

    #: Anzahl geprüfter Videodateien (VIDEO_SUFFIXES) — erklärt Null-Summaries.
    scanned: int = 0
    created: int = 0
    skipped: int = 0
    failed: int = 0
    exists: int = 0
    skipped_series: int = 0
    skipped_nonmovie: int = 0
    skipped_excluded: int = 0
    artwork_exists: int = 0
    artwork_no_tmdb_id: int = 0
    artwork_no_tmdb_source: int = 0
    artwork_no_poster_source: int = 0
    artwork_no_fanart_source: int = 0
    artwork_failed: int = 0
    artwork_report_problems: int = 0
    artwork_marked: int = 0
    updated_artwork: int = 0

    #: Zähler, die nur bei Artwork-Läufen anzuzeigen sind.
    _ARTWORK_FIELDS: tuple[str, ...] = (
        "updated_artwork",
        "artwork_exists",
        "artwork_no_tmdb_id",
        "artwork_no_tmdb_source",
        "artwork_no_poster_source",
        "artwork_no_fanart_source",
        "artwork_failed",
        "artwork_report_problems",
        "artwork_marked",
    )

    def formatted(self) -> str:
        """Stellt die Summary als eine Log-Zeile dar.

        Kern-Zähler (NFO-Erstellung) stehen immer vorn; die Artwork-Zähler werden
        nur angehängt, wenn in diesem Lauf Artwork bearbeitet wurde.
        """
        parts = [
            f"created={self.created}",
            f"exists={self.exists}",
            f"failed={self.failed}",
            f"skipped={self.skipped}",
            f"skipped_series={self.skipped_series}",
            f"skipped_nonmovie={self.skipped_nonmovie}",
            f"skipped_excluded={self.skipped_excluded}",
            f"scanned={self.scanned}",
        ]
        if any(getattr(self, field) for field in self._ARTWORK_FIELDS):
            parts.extend(f"{field}={getattr(self, field)}" for field in self._ARTWORK_FIELDS)
        return " ".join(parts)
