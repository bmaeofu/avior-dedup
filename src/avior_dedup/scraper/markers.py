"""Marker-Dateien für fehlgeschlagene Scrape-Versuche.

Eine leere Datei `<name>.scrapefail` als Geschwister der `.mkv` markiert den
letzten fehlgeschlagenen Scrape-Versuch. Das mtime der Datei dient als
"letzter Versuch"-Zeitstempel (Linux hat keine zuverlässige Birth-Time; da die
Datei leer neu erzeugt wird, entspricht mtime dem Erstellungszeitpunkt).
"""

from __future__ import annotations

import os
import time

#: Dateiendung der Fehlschlag-Marker.
MARKER_SUFFIX = ".scrapefail"

#: Sekunden pro Tag für die Zeitberechnung.
_SECONDS_PER_DAY = 86400


def marker_path(base_path: str) -> str:
    """Pfad der Marker-Datei für die gegebene Datei (ohne Endung)."""
    return base_path + MARKER_SUFFIX


def is_recently_failed(base_path: str, exclude_days: int) -> bool:
    """True, wenn ein Marker existiert und jünger als `exclude_days` Tage ist.

    `exclude_days <= 0` deaktiviert den Ausschluss (kein Marker-Check).
    """
    if exclude_days <= 0:
        return False
    path = marker_path(base_path)
    if not os.path.exists(path):
        return False
    try:
        age = time.time() - os.path.getmtime(path)
    except OSError:
        return False
    return age < exclude_days * _SECONDS_PER_DAY


def mark_failed(base_path: str) -> None:
    """Erzeugt (bzw. aktualisiert) den Fehlschlag-Marker; mtime = jetzt."""
    try:
        with open(marker_path(base_path), "w", encoding="utf-8"):
            pass
    except OSError:
        pass


def clear_marker(base_path: str) -> None:
    """Entfernt den Fehlschlag-Marker (z. B. nach einem erfolgreichen Scrape)."""
    try:
        path = marker_path(base_path)
        if os.path.exists(path):
            os.remove(path)
    except OSError:
        pass
