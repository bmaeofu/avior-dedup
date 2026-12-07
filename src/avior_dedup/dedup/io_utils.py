from __future__ import annotations

from pathlib import Path
from typing import Optional

from movie_metadata.text_utils import read_text_raw


def read_text(path: str | Path) -> Optional[str]:
    """Read text with the shared encoding chain; None when the file is absent."""
    try:
        return read_text_raw(path)
    except OSError:
        return None
