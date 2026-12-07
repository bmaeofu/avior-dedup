"""Validated YAML configuration loading and atomic saving."""
from __future__ import annotations

import os
import tempfile
from typing import Any

import yaml

from .config import Config, load_config


def validate_config_yaml(raw: str, source_path: str) -> Config:
    data = yaml.safe_load(raw)
    if not isinstance(data, dict):
        raise ValueError("configuration must be a YAML mapping")
    # Write the temp copy to the system temp dir, not alongside the config:
    # load_config resolves no relative paths from the file's own location, and
    # /config (or any root-owned config dir) may not be writable by the runtime
    # user (nobody). System temp is writable by nobody.
    fd, temporary = tempfile.mkstemp(prefix=".config-", text=True)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(raw)
        return load_config(temporary)
    finally:
        try:
            os.unlink(temporary)
        except OSError:
            pass


def load_config_document(path: str) -> tuple[dict[str, Any], str]:
    with open(path, encoding="utf-8") as fh:
        raw = fh.read()
    data = yaml.safe_load(raw)
    if not isinstance(data, dict):
        raise ValueError("configuration must be a YAML mapping")
    validate_config_yaml(raw, path)
    # load_config ignores the retired DVBViewer ``searches_xml`` key; drop it
    # from the structured document too so a save writes it away.
    data.pop("searches_xml", None)
    return data, raw


def save_config_yaml(path: str, raw: str) -> Config:
    config = validate_config_yaml(raw, path)
    directory = os.path.dirname(path) or "."
    fd, temporary = tempfile.mkstemp(prefix=".config-", dir=directory, text=True)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(raw)
        os.replace(temporary, path)
        return config
    except Exception:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise
