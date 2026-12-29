"""Persist the safe subset of each start form used for selected recordings."""

from pathlib import Path
import re
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict

from avior_dedup import config
from avior_dedup.server.atomic import atomic_write_text

router = APIRouter(prefix="/api/selection/settings")
Action = Literal["rescrape", "add_rating"]


class SelectionSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    switches: dict[str, bool]
    numbers: dict[str, str]


# Keys also define the editable fields in CliRunForm. Directory operations,
# deletion, status resets, paths and arbitrary CLI arguments are never stored.
_DEFAULTS = {
    "rescrape": SelectionSettings(
        switches={
            "--skip-series": True,
            "--scan-all": False,
            "--use-plot-similarity": True,
            "--yearless-fallback": False,
            "--use-runtime-to-validate": False,
        },
        numbers={
            "--exclude-failed": "60",
            "--runtime-upper-pct": "10",
            "--runtime-lower-pct-short": "30",
            "--runtime-lower-pct-mid": "20",
            "--runtime-lower-pct-long": "15",
            "--low-score-threshold": "12",
            "--plot-llm-threshold": "0.8",
        },
    ),
    "add_rating": SelectionSettings(
        switches={
            "--use-plot-similarity": True,
            "--write-plot-comparison-data": True,
            "--enable-rescraping": False,
            "--update-nfo": False,
            "--yearless-fallback": False,
            "--multilevel-query": False,
        },
        numbers={
            "--max-days": "0",
            "--max-days-plot": "60",
            "--low-score-threshold": "12",
            "--year-diff-threshold": "2",
            "--plot-min-words": "10",
            "--plot-llm-threshold": "0.8",
            "--llm-candidate-min-score": "3",
        },
    ),
}


def _path(action: str) -> Path:
    if action not in _DEFAULTS:
        raise ValueError("Unknown selection action")
    module = "scraper" if action == "rescrape" else "add_rating"
    return config.module_dir(module) / "selection.json"


def _validate(action: str, settings: SelectionSettings) -> None:
    defaults = _DEFAULTS[action]
    switches = settings.switches
    if switches.keys() != defaults.switches.keys() or settings.numbers.keys() != defaults.numbers.keys():
        raise ValueError("Unsupported or missing selection options")
    if switches.get("--multilevel-query") and not switches["--enable-rescraping"]:
        raise ValueError("--multilevel-query requires --enable-rescraping")
    for flag, text in settings.numbers.items():
        if not text:  # An empty form field delegates to the CLI default.
            continue
        if flag in ("--low-score-threshold", "--llm-candidate-min-score", "--plot-llm-threshold"):
            if not re.fullmatch(r"(?:[0-9]{1,10}(?:\.[0-9]{0,16})?|\.[0-9]{1,16})", text):
                raise ValueError(f"Invalid decimal value for {flag}")
            if flag == "--plot-llm-threshold":
                if float(text) > 1:
                    raise ValueError(f"{flag} must be between 0 and 1")
            elif float(text) <= 0:
                raise ValueError(f"{flag} must be positive")
        elif not re.fullmatch(r"[0-9]{1,9}", text) or (flag == "--plot-min-words" and int(text) == 0):
            raise ValueError(f"Invalid integer value for {flag}")


def _load(action: str) -> SelectionSettings:
    path = _path(action)
    try:
        settings = SelectionSettings.model_validate_json(path.read_bytes())
    except FileNotFoundError:
        return _DEFAULTS[action]
    _validate(action, settings)
    return settings


def load_flags(action: str) -> list[str]:
    """Return validated arguments in the same format as the module's start form."""
    settings = _load(action)
    flags = []
    for flag, enabled in settings.switches.items():
        if enabled:
            flags.append(flag)
        elif flag == "--use-plot-similarity":
            flags.append("--no-use-plot-similarity")
    for flag, text in settings.numbers.items():
        if text:
            if action == "rescrape":
                flags.append(f"{flag}={text}")
            else:
                flags.extend((flag, text))
    return flags


@router.get("/{action}")
def get_settings(action: Action) -> SelectionSettings:
    try:
        return _load(action)
    except (OSError, ValueError) as exc:
        raise HTTPException(500, "Cannot read selection settings") from exc


@router.put("/{action}")
def put_settings(action: Action, settings: SelectionSettings) -> SelectionSettings:
    try:
        _validate(action, settings)
        atomic_write_text(str(_path(action)), settings.model_dump_json(indent=2) + "\n")
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except OSError as exc:
        raise HTTPException(500, "Cannot save selection settings") from exc
    return settings
