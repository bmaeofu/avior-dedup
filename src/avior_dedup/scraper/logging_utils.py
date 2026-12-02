"""3-Wege-Logging-Helfer für den Scraper.

Jede Ausgabezeile des Scrapers geht an drei Ziele: stdout, die Output-Datei
(z. B. `scraper_output.txt`) und die Log-Datei. Dieses Modul bündelt das
bisherige `print(msg)` + `outfile.write(...)` + `log_file.write(...)`-Muster.
"""

from __future__ import annotations

from typing import TextIO


def emit(msg: str, outfile: TextIO | None = None, log_file: TextIO | None = None) -> None:
    """Schreibt eine Zeile an alle drei Streams (stdout, Output-, Log-Datei).

    Args:
        msg: Die auszugebende Zeile.
        outfile: Optionaler Stream für die Output-Datei.
        log_file: Optionaler Stream für die Log-Datei.
    """
    print(msg)
    if outfile is not None:
        outfile.write(msg + "\n")
    if log_file is not None:
        log_file.write(msg + "\n")
