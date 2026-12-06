"""Parsing and safe editing of move plans."""
from __future__ import annotations

import hashlib
import os
import tempfile
from dataclasses import dataclass

from .transfer import PLAN_HEADER


@dataclass
class PlanEntry:
    id: str
    phase: str
    source: str
    destination: str
    enabled: bool = True


@dataclass
class PlanDocument:
    lines: list[str]
    entries: list[PlanEntry]


def _entry_id(source: str, destination: str, index: int) -> str:
    return hashlib.sha256(f"{index}\0{source}\0{destination}".encode()).hexdigest()[:16]


def read_plan(path: str) -> PlanDocument:
    with open(path, encoding="utf-8") as fh:
        lines = fh.read().splitlines()
    entries: list[PlanEntry] = []
    for index, raw in enumerate(lines):
        stripped = raw.lstrip()
        if not stripped or stripped.startswith("#") or "|" not in raw:
            continue
        source, destination = raw.split("|", 1)
        root = os.path.basename(os.path.normpath(destination))
        phase = "organize" if root not in {"DokHD", "FilmeHD", "MusikvideosHD", "Unterhaltung, Kabarret & Comedy"} and ("SerienHD" in destination or "KrimiHD" in destination) else "transfer"
        entries.append(PlanEntry(_entry_id(source, destination, index), phase, source, destination))
    return PlanDocument(lines, entries)


def write_plan(document: PlanDocument, path: str) -> None:
    by_id = {entry.id: entry for entry in document.entries}
    output: list[str] = []
    for index, raw in enumerate(document.lines):
        if "|" not in raw or raw.lstrip().startswith("#"):
            output.append(raw)
            continue
        source, destination = raw.split("|", 1)
        entry = by_id.get(_entry_id(source, destination, index))
        output.append(raw if entry is None or entry.enabled else "# " + raw)
    directory = os.path.dirname(path) or "."
    fd, temporary = tempfile.mkstemp(prefix=".moveplan-", dir=directory, text=True)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write("\n".join(output) + ("\n" if output else ""))
        os.replace(temporary, path)
    except Exception:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise
