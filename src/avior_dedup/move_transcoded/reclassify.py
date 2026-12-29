"""Read-only audit of existing genre directories.

The current folder of a recording is context, never proof: file names, EPG
metadata and the configured Decisions/chat genre model decide whether a
directory sits in the right genre root. Results are written as Markdown and CSV
reports; nothing in the media pool is changed.
"""

from __future__ import annotations

import csv
import hashlib
import json
import os
import re
from collections import Counter
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Sequence

from avior_dedup.permissions import copy_dir_permissions
from movie_metadata.metadata import epg_description
from movie_metadata.moves import move_set_atomic, safe_move_dir

from . import classify
from .config import Config, module_data_dir, version_label
from movie_metadata import llm_client
from movie_metadata.llm_chat import Settings
from .llm_genre import (
    Verdict,
    _fallback_cache_name,
    suggest_genres,
)
from movie_metadata.suffixes import VIDEO_SUFFIXES
from .transfer import next_undo_archive_path
from .series import normalize_name

AUDIT_CACHE_NAME = "llm_genre_audit_cache.json"
SAMPLES_PER_DIR = 3
CORRECTION = "correction"
REVIEW = "review"
MIXED = "mixed"
DIRECTORY = "directory"
FILE = "file"

REPORT_FILE = "reclassify_report.json"
APPROVAL_FILE = "reclassify_approved.json"
PLAN_FILE = "reclassify_moveplan.txt"
UNDO_FILE = "reclassify_undo.txt"
UNDO_HEADER = "# reclassify undo: <new path>|<original parent>|<directory|file>\n"
ERROR_LOG_PREFIX = "reclassify_errors_run_"
RETRY_PREFIX = "# retry="
_RUN_ID_RE = re.compile(r"^[A-Za-z0-9_.-]+$")

Suggester = Callable[
    [list[tuple[str, str, str]], Config, set[str], Callable[[str], None],
     Settings | None, dict[str, int]],
    dict[str, Verdict],
]


@dataclass(frozen=True)
class Sample:
    """One representative recording of a directory."""

    path: str
    stem: str
    epg: str
    plot: str
    evidence: dict[str, tuple[str, str]]  # genre -> (strength, text)


@dataclass(frozen=True)
class Row:
    """One reported directory or one file of a mixed directory."""

    id: str
    directory: str
    current_root: str
    proposed_target: str
    llm_genre: str
    reason: str
    evidence: str
    category: str
    scope: str
    source_path: str


def _row(
    directory: str,
    current_root: str,
    proposed_target: str,
    llm_genre: str,
    reason: str,
    evidence: str,
    category: str,
    source_path: str = "",
) -> Row:
    scope = FILE if source_path and os.path.isfile(source_path) else DIRECTORY
    key = f"{directory}|{source_path}|{proposed_target}|{llm_genre}"
    return Row(
        id=hashlib.sha256(key.encode("utf-8")).hexdigest()[:16],
        directory=directory,
        current_root=current_root,
        proposed_target=proposed_target,
        llm_genre=llm_genre,
        reason=reason,
        evidence=evidence,
        category=category,
        scope=scope,
        source_path=source_path,
    )


@dataclass
class Summary:
    rows: list[Row] = field(default_factory=list)
    scanned: int = 0
    unresolved: int = 0
    failed_chunks: int = 0
    aborted: bool = False

    @property
    def corrections(self) -> int:
        return sum(row.category == CORRECTION for row in self.rows)

    @property
    def review(self) -> int:
        return sum(row.category == REVIEW for row in self.rows)

    @property
    def mixed(self) -> int:
        return sum(row.category == MIXED for row in self.rows)

    def counts(self) -> dict[str, int]:
        return {
            "scanned": self.scanned,
            "corrections": self.corrections,
            "review": self.review,
            "mixed": self.mixed,
            "unresolved": self.unresolved,
            "failed_chunks": self.failed_chunks,
            "aborted": int(self.aborted),
        }


def _evidence(stem: str, title: str, info: str, plot: str,
              cfg: Config) -> dict[str, tuple[str, str]]:
    """Genre evidence from the deterministic rules, with a strength label."""
    found: dict[str, tuple[str, str]] = {}

    def add(genre: str | None, strength: str, text: str) -> None:
        if genre and genre not in found:
            found[genre] = (strength, text)

    add(classify._match_rule(cfg.epg_genre_rules, f"{title} {info}"),
        "strong", "EPG-Metazeile")
    add(classify._match_title_rule(cfg.title_genre_rules, title),
        "strong", "EPG-Titel")
    add(classify._match_rule(cfg.description_genre_rules, plot),
        "strong", "EPG-Beschreibung")
    add(classify._match_rule(cfg.filename_keyword_rules, stem),
        "weak", "Dateiname")
    series = normalize_name(stem)
    for genre_key, keywords in (
        ("krimi", cfg.krimi_series_keywords),
        ("dok", cfg.dok_series_keywords),
        ("musik", cfg.musik_series_keywords),
    ):
        if any(keyword.casefold() in series for keyword in keywords):
            add(genre_key, "weak", "Serienname")
    override = cfg.series_genre_overrides.get(series)
    if override:
        add(override, "strong", "Serien-Override")
    known = cfg.known_series.get(series)
    if known and known.casefold() in cfg.genres:
        add(known.casefold(), "strong", "bekannte Serie")
    return found


def _sample_dir(dir_path: str, label: str, cfg: Config) -> list[Sample]:
    """Pick up to three recordings, preferring files with EPG sidecars."""
    candidates: list[tuple[int, str, str]] = []
    try:
        entries = sorted(os.listdir(dir_path))
    except OSError:
        return []
    for name in entries:
        if name.startswith("."):
            continue
        base, ext = os.path.splitext(name)
        if ext.casefold() not in VIDEO_SUFFIXES:
            continue
        base_path = os.path.join(dir_path, base)
        if os.path.exists(base_path + ".txt"):
            priority = 0
        elif os.path.exists(base_path + ".log"):
            priority = 1
        else:
            priority = 2
        candidates.append((priority, base_path, name))

    candidates.sort(key=lambda item: (item[0], item[2].casefold()))
    samples: list[Sample] = []
    seen: set[str] = set()
    for _, base_path, name in candidates:
        base = os.path.splitext(name)[0]
        if base in seen:
            continue
        seen.add(base)
        title, info, text = classify.epg_fields(base_path)
        plot = epg_description(text)
        epg = " ".join(f"{key}={value}" for key, value in
                       (("title", title), ("info", info)) if value)
        samples.append(Sample(
            path=os.path.join(dir_path, name),
            stem=f"{label}/{base}",
            epg=epg,
            plot=plot,
            evidence=_evidence(base, title, info, plot, cfg),
        ))
        if len(samples) >= SAMPLES_PER_DIR:
            break
    return samples


def _scan(cfg: Config, media_root: str, roots: Sequence[str],
          only: Sequence[str] | None = None) -> dict[str, list[Sample]]:
    """Directory label -> representative samples, hidden dirs excluded."""
    result: dict[str, list[Sample]] = {}
    prefixes = [name.strip().casefold() for name in only if name.strip()] if only else []
    # The genre roots live under <media_root>/tv (see Config.tv_dir), not
    # directly under media_root.
    tv_root = os.path.join(media_root, "tv")
    for root in roots:
        top = os.path.join(tv_root, root)
        for dirpath, dirnames, filenames in os.walk(top):
            dirnames[:] = [name for name in dirnames if not name.startswith(".")]
            if prefixes and os.path.normpath(dirpath) == os.path.normpath(top):
                dirnames[:] = [
                    name for name in dirnames
                    if any(f"{root}/{name}".casefold().startswith(p) for p in prefixes)
                ]
            label = os.path.relpath(dirpath, tv_root).replace(os.sep, "/")
            samples = _sample_dir(dirpath, label, cfg)
            if samples:
                result[label] = samples
    return result


def _root_genres(cfg: Config) -> dict[str, str]:
    """Genre key -> existing root name (casefolded) for the organize roots.

    The dataclass defaults use Windows separators and nested targets such as
    ``DokHD\\DokHD5``; the shipped YAML uses ``DokHD``. Only the top-level
    component identifies the root here.
    """
    roots = {root.casefold() for root in cfg.organize_dirs}
    found: dict[str, str] = {}
    for genre, path in cfg.genres.items():
        top = re.split(r"[\\/]", path)[0].casefold()
        if top in roots:
            found[genre] = top
    return found


def _target(genre: str, cfg: Config) -> str:
    if genre == "filme":
        source = cfg.active_sources[0] if cfg.active_sources else "hd720"
        directory = cfg.source_dirs.get(source, source).replace("\\", "/")
        return f"{directory} (zum Scrapen)"
    return cfg.genres.get(genre, genre).replace("\\", "/")


def _text(value: str) -> str:
    return " ".join(value.split())


def _judge(label: str, current_root: str, samples: list[Sample],
           verdicts: dict[str, Verdict], cfg: Config) -> list[Row]:
    current_genre = next(
        (genre for genre, root in _root_genres(cfg).items()
         if root == current_root.casefold()),
        "",
    )
    answers = [verdicts.get(normalize_name(sample.stem)) for sample in samples]
    answers = [answer for answer in answers if answer is not None]
    if not answers:
        return []
    if not current_genre:
        return [_row(label, current_root, "-", "unknown",
                     "Genre-Verzeichnis nicht in der Config", "", REVIEW)]
    genres = {answer.genre for answer in answers}
    if len(genres) > 1:
        rows = []
        for sample in samples:
            answer = verdicts.get(normalize_name(sample.stem))
            if answer is None:
                continue
            rows.append(_row(
                label, current_root, _target(answer.genre, cfg), answer.genre,
                _text(answer.reason) or "Proben widersprechen einander",
                "Probe aus gemischtem Verzeichnis", MIXED, sample.path,
            ))
        return rows or [_row(label, current_root, "-", "mixed",
                             "Proben widersprechen einander", "", MIXED)]

    answer = answers[0]
    genre = answer.genre
    if genre == current_genre:
        return []
    if genre not in cfg.genres:
        return [_row(label, current_root, "-", genre,
                     "; ".join(sorted({_text(item.reason) for item in answers if item.reason}))
                     or "kein gültiges Genre", "", REVIEW)]

    reasons = {_text(item.reason) for item in answers if item.reason}
    matched = [
        sample.evidence[genre]
        for sample in samples if genre in sample.evidence
    ]
    strong = [text for strength, text in matched if strength == "strong"]
    contradicting = [
        text for sample in samples
        for other, (strength, text) in sample.evidence.items()
        if other != genre and strength == "strong"
    ]
    film_hint = genre == "filme" and any(
        "film" in f"{sample.epg} {sample.plot}".casefold() for sample in samples
    )
    if not strong and not film_hint:
        return [_row(label, current_root, _target(genre, cfg), genre,
                     "; ".join(sorted(reasons)) or "nur LLM-Evidenz",
                     matched[0][1] if matched else "", REVIEW)]
    if contradicting and not film_hint:
        return [_row(label, current_root, _target(genre, cfg), genre,
                     "; ".join(sorted(reasons)) or "widersprüchliche Regeln",
                     f"{strong[0] if strong else (matched[0][1] if matched else '')}"
                     f" / {contradicting[0]}",
                     REVIEW)]
    return [_row(label, current_root, _target(genre, cfg), genre,
                 "; ".join(sorted(reasons)),
                 f"{strong[0] if strong else 'EPG/Plot: Spielfilm'}", CORRECTION)]


def _write_reports(report_dir: Path, summary: Summary, cfg: Config,
                   settings: Settings | None) -> tuple[str, str, str]:
    report_dir.mkdir(parents=True, exist_ok=True)
    markdown = report_dir / "reclassify_report.md"
    csv_path = report_dir / "reclassify_report.csv"
    json_path = report_dir / REPORT_FILE
    counts = summary.counts()
    model = settings.model if settings else "LLM service"
    generated = datetime.now().isoformat(timespec="seconds")
    lines = [
        "# Reclassification audit",
        "",
        f"- Generated: {generated}",
        f"- Version: {version_label()}",
        f"- Roots: {', '.join(cfg.organize_dirs)}",
        f"- Model: {model or '(not configured)'}",
        f"- Counts: corrections={counts['corrections']}, review={counts['review']}, "
        f"mixed={counts['mixed']}, unresolved={counts['unresolved']}, "
        f"failed_chunks={counts['failed_chunks']}, aborted={counts['aborted']}",
        "",
    ]
    for title, category in (
        ("Corrections", CORRECTION),
        ("Review", REVIEW),
        ("Mixed directories", MIXED),
    ):
        lines += [f"## {title}", ""]
        rows = [row for row in summary.rows if row.category == category]
        if not rows:
            lines += ["(none)", ""]
            continue
        lines += ["| Directory | Source | Current | Proposed | Genre | Reason | Evidence |",
                  "|---|---|---|---|---|---|---|"]
        for row in rows:
            cells = (row.directory, row.source_path or "-", row.current_root,
                     row.proposed_target, row.llm_genre, row.reason, row.evidence)
            lines.append("| " + " | ".join(
                f"`{_text(cell).replace('|', '\\|')}`" for cell in cells) + " |")
        lines.append("")
    lines += ["## Counts by current root and target", "",
              "| Current | Proposed | Category | Count |",
              "|---|---|---|---|"]
    tally = Counter((row.current_root, row.proposed_target, row.category)
                    for row in summary.rows)
    for (current, target, category), count in sorted(tally.items()):
        lines.append(f"| `{current}` | `{target}` | {category} | {count} |")
    lines.append("")

    with open(markdown, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(lines))
    with open(csv_path, "w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(("id", "directory", "current_root", "proposed_target",
                         "llm_genre", "reason", "evidence", "category",
                         "scope", "source_path"))
        for row in summary.rows:
            writer.writerow((row.id, row.directory, row.current_root,
                             row.proposed_target, row.llm_genre,
                             row.reason, row.evidence, row.category,
                             row.scope, row.source_path))
    with open(json_path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump({
            "generated": generated,
            "version": version_label(),
            "roots": cfg.organize_dirs,
            "model": model,
            "counts": counts,
            "rows": [asdict(row) for row in summary.rows],
        }, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    return str(markdown), str(csv_path), str(json_path)


def clear_audit_cache() -> int:
    """Remove only the audit verdicts, including paid chat fallbacks."""
    folder = module_data_dir()
    deleted = 0
    for name in (AUDIT_CACHE_NAME, _fallback_cache_name(AUDIT_CACHE_NAME)):
        try:
            (folder / name).unlink()
        except FileNotFoundError:
            continue
        deleted += 1
    return deleted


def run_audit(
    cfg: Config,
    log: Callable[[str], None],
    settings: Settings | None = None,
    suggester: Suggester | None = None,
    media_root: str | None = None,
    report_dir: str | Path | None = None,
    roots: Sequence[str] | None = None,
    only: Sequence[str] | None = None,
) -> dict[str, int]:
    """Audit the genre roots; write reports and return the summary counters."""
    if settings is None and not llm_client.enabled():
        settings = Settings.from_env()
    media_root = media_root or cfg.media_root
    target_dir = Path(report_dir) if report_dir is not None else Path(cfg.log_file).parent
    if not target_dir.is_absolute():
        target_dir = module_data_dir() / target_dir
    roots = list(roots if roots is not None else cfg.organize_dirs)
    stats: dict[str, int] = {"failed_chunks": 0, "aborted": 0}

    log(f"RECLASSIFY AUDIT: roots={roots} tv_root={os.path.join(media_root, 'tv')}")
    samples_by_dir = _scan(cfg, media_root, roots, only)
    if only:
        names = [name.strip().casefold() for name in only if name.strip()]
        samples_by_dir = {
            label: samples for label, samples in samples_by_dir.items()
            if any(label.casefold().startswith(name) for name in names)
        }
        log(f"RECLASSIFY AUDIT: restricted to {len(samples_by_dir)} directories")
    items = [sample for samples in samples_by_dir.values() for sample in samples]
    log(f"RECLASSIFY AUDIT: {len(samples_by_dir)} directories, "
        f"{len(items)} samples")

    def default_suggester(
        values: list[tuple[str, str, str]], config: Config, allowed: set[str],
        emit: Callable[[str], None], active: Settings | None,
        counters: dict[str, int],
    ) -> dict[str, Verdict]:
        return suggest_genres(
            values, config, allowed, emit, settings=active,
            cache_name=AUDIT_CACHE_NAME, stats=counters,
            video_paths={normalize_name(sample.stem): sample.path for sample in items},
        )
    verdicts = (suggester or default_suggester)(
        [(sample.stem, sample.epg, sample.plot) for sample in items],
        cfg, set(cfg.genres), log, settings, stats,
    )

    summary = Summary(scanned=len(samples_by_dir))
    for label, samples in samples_by_dir.items():
        rows = _judge(label, label.split("/", 1)[0], samples, verdicts, cfg)
        if rows:
            directory_path = os.path.join(media_root, "tv", *label.split("/"))
            summary.rows.extend(
                replace(row, source_path=directory_path)
                if row.scope == DIRECTORY and not row.source_path else row
                for row in rows
            )
        elif not any(normalize_name(sample.stem) in verdicts for sample in samples):
            summary.unresolved += 1
    summary.failed_chunks = stats.get("failed_chunks", 0)
    summary.aborted = bool(stats.get("aborted", 0))

    markdown, csv_path, json_path = _write_reports(target_dir, summary, cfg, settings)
    log(f"RECLASSIFY AUDIT SUMMARY: {summary.counts()} — {json_path}")
    return summary.counts()


# ---------------------------------------------------------------------------
# Approval, plan and safe execution
# ---------------------------------------------------------------------------

APPROVED_FIELDS = ("id", "directory", "current_root", "proposed_target",
                   "llm_genre", "reason", "evidence", "category", "scope",
                   "source_path", "genre")


def _state_file(data_dir: str | Path, name: str) -> Path:
    path = Path(data_dir) / name
    if not path.is_absolute():
        path = module_data_dir() / path
    return path


def read_report(data_dir: str | Path) -> dict[str, Any]:
    """Read the structured audit report; raise when no audit has completed."""
    path = _state_file(data_dir, REPORT_FILE)
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data.get("rows"), list):
        raise ValueError(f"invalid audit report: {path}")
    return data


def read_approval(data_dir: str | Path) -> dict[str, Any]:
    """Return the approval document, or an empty one before the first save."""
    path = _state_file(data_dir, APPROVAL_FILE)
    if not path.exists():
        return {"generated": "", "report_generated": "", "rows": []}
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data.get("rows"), list):
        raise ValueError(f"invalid approval file: {path}")
    return data


def save_approval(data_dir: str | Path, payload: dict[str, Any],
                  report: dict[str, Any] | None = None) -> dict[str, Any]:
    """Validate and atomically store approvals against the current report."""
    report = report or read_report(data_dir)
    by_id = {row["id"]: row for row in report["rows"]}
    incoming = payload.get("rows") if isinstance(payload, dict) else None
    if not isinstance(incoming, list):
        raise ValueError("approval payload must contain a 'rows' list")
    rows: list[dict[str, Any]] = []
    for item in incoming:
        if not isinstance(item, dict) or item.get("id") not in by_id:
            raise ValueError(f"unknown approval id: {item}")
        source = by_id[item["id"]]
        approved = {key: source.get(key, "") for key in APPROVED_FIELDS}
        approved["genre"] = source.get("genre") or source.get("llm_genre", "")
        rows.append(approved)
    data = {
        "generated": datetime.now().isoformat(timespec="seconds"),
        "report_generated": report.get("generated", ""),
        "rows": rows,
    }
    path = _state_file(data_dir, APPROVAL_FILE)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    with open(temporary, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    os.replace(temporary, path)
    return data


def _inside(path: str, root: str) -> bool:
    try:
        return os.path.commonpath([
            os.path.normcase(os.path.abspath(path)),
            os.path.normcase(os.path.abspath(root)),
        ]) == os.path.normcase(os.path.abspath(root))
    except ValueError:
        return False


def _target_dir(genre: str, cfg: Config) -> str:
    if genre == "filme":
        source = cfg.active_sources[0] if cfg.active_sources else "hd720"
        path = cfg.source_dirs.get(source, source)
        base = cfg.media_root
    else:
        path = cfg.genres.get(genre, "")
        base = cfg.tv_dir
    if not path:
        raise ValueError(f"no target configured for genre {genre!r}")
    return os.path.normpath(os.path.join(base, path.replace("\\", "/")))


def build_approved_plan(cfg: Config, data_dir: str | Path,
                        log: Callable[[str], None]) -> str:
    """Create a dedicated move plan from explicitly approved audit rows."""
    report = read_report(data_dir)
    approval = read_approval(data_dir)
    if approval["rows"] and approval.get("report_generated") != report.get("generated"):
        raise ValueError("audit report changed since approval — approve again")
    by_id = {row["id"]: row for row in report["rows"]}
    roots = {os.path.normcase(os.path.abspath(os.path.join(cfg.tv_dir, root)))
             for root in cfg.organize_dirs}
    lines: list[str] = []
    for item in approval["rows"]:
        source = item.get("source_path") or by_id.get(item.get("id"), {}).get("source_path", "")
        if not source:
            log(f"RECLASSIFY SKIP: approved row has no source: {item.get('id')}")
            continue
        source = os.path.normpath(source)
        absolute = os.path.normcase(os.path.abspath(source))
        if not _inside(source, cfg.media_root) or absolute in roots:
            log(f"RECLASSIFY SKIP: source outside media root or genre root: {source}")
            continue
        if not os.path.exists(source):
            log(f"RECLASSIFY SKIP: source missing: {source}")
            continue
        try:
            target = _target_dir(item.get("genre", ""), cfg)
        except ValueError as exc:
            log(f"RECLASSIFY SKIP: {source}: {exc}")
            continue
        if not _inside(target, cfg.media_root):
            log(f"RECLASSIFY SKIP: target outside media root: {target}")
            continue
        if os.path.isfile(source):
            # A single movie from a mixed directory keeps its series subdir.
            current_root = item.get("current_root") or (
                item.get("directory", "").split("/", 1)[0])
            if current_root:
                root_path = os.path.normpath(
                    os.path.join(cfg.tv_dir, current_root))
                relative = os.path.relpath(os.path.dirname(source), root_path)
                if relative not in ("", ".", os.curdir) and not relative.startswith(".."):
                    target = os.path.normpath(os.path.join(target, relative))
        lines.append(f"{source}|{target}")

    path = _state_file(data_dir, PLAN_FILE)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(f"# reclassify plan: {len(lines)} approved row(s)\n")
        for line in lines:
            fh.write(line + "\n")
    log(f"RECLASSIFY PLAN: {path} — {len(lines)} approved row(s)")
    return str(path)


def _read_plan(path: Path) -> list[tuple[str, str]]:
    result: list[tuple[str, str]] = []
    with open(path, encoding="utf-8") as fh:
        for raw in fh:
            line = raw.strip()
            if not line or line.startswith("#") or "|" not in line:
                continue
            source, target = line.split("|", 1)
            result.append((source, target))
    return result


def _effective_run_id(run_id: str | int | None) -> str:
    """Unique run id: server history id, or a generated CLI fallback."""
    if run_id is not None and str(run_id).strip():
        value = str(run_id).strip()
    else:
        value = os.getenv("AVIOR_DEDUP_RUN_ID", "").strip()
    if not value:
        value = f"{datetime.now():%Y%m%d%H%M%S%f}-{os.getpid()}"
    if not _RUN_ID_RE.fullmatch(value):
        raise ValueError(f"invalid run id: {run_id}")
    return value


def _error_log_path(data_dir: str | Path, run_id: str) -> Path:
    return _state_file(
        data_dir,
        f"{ERROR_LOG_PREFIX}{run_id}_{datetime.now():%Y%m%d%H%M%S}.log",
    )


def error_log_path_for(data_dir: str | Path, run_id: str) -> Path:
    """Find the error log of one run (the latest when several exist)."""
    value = str(run_id).strip()
    if not _RUN_ID_RE.fullmatch(value):
        raise ValueError(f"invalid run id: {run_id}")
    matches = sorted(
        Path(data_dir).glob(f"{ERROR_LOG_PREFIX}{value}_*.log"),
        key=lambda path: path.stat().st_mtime,
        reverse=True,
    )
    if not matches:
        raise ValueError(f"no error log for run {value}")
    return matches[0]


def retry_entries(error_log: Path) -> list[tuple[str, str]]:
    """Read the retry lines written for failed sets of one run."""
    entries: list[tuple[str, str]] = []
    for raw in error_log.read_text(encoding="utf-8").splitlines():
        if not raw.startswith(RETRY_PREFIX):
            continue
        pair = raw[len(RETRY_PREFIX):].strip()
        if "|" in pair:
            source, target = pair.split("|", 1)
            entries.append((source, target))
    return entries


def list_error_logs(data_dir: str | Path) -> list[dict[str, Any]]:
    """Summaries for the Audit page's error-log list."""
    result: list[dict[str, Any]] = []
    for path in sorted(Path(data_dir).glob(f"{ERROR_LOG_PREFIX}*.log"),
                       key=lambda item: item.stat().st_mtime, reverse=True):
        text = path.read_text(encoding="utf-8")
        header = dict(
            line[2:].split("=", 1)
            for line in text.splitlines()
            if line.startswith("# ") and "=" in line and not line.startswith(RETRY_PREFIX)
        )
        result.append({
            "name": path.name,
            "run_id": header.get("run_id", ""),
            "datetime": header.get("datetime", ""),
            "retries": sum(1 for line in text.splitlines()
                           if line.startswith(RETRY_PREFIX)),
        })
    return result


def _write_error_log(path: Path, run_id: str, plan_path: str,
                     summary: dict[str, Any],
                     failures: list[tuple[str, str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("# RECLASSIFY ERROR LOG\n")
        fh.write(f"# datetime={datetime.now().isoformat(timespec='seconds')}\n")
        fh.write(f"# run_id={run_id}\n")
        fh.write(f"# plan={plan_path}\n")
        fh.write("# summary: planned={planned} sets_ok={sets_ok} "
                 "sets_failed={sets_failed} files_moved={files_moved} "
                 "files_rolled_back={files_rolled_back} conflicts={conflicts} "
                 "errors={errors}\n".format(**summary))
        for source, target, reason in failures:
            fh.write(f"# ERROR SET: {source} -> {target}\n")
            fh.write(f"# reason={reason}\n")
            fh.write(f"{RETRY_PREFIX}{source}|{target}\n")


def _merge_directory(
    source: str, destination: str, log: Callable[[str], None],
) -> tuple[list[tuple[str, str]], int, int, int, int, tuple[str, ...]]:
    """Merge one source directory into an existing target directory.

    Every sibling set is atomic. If one set fails, all sets already moved for
    this directory are rolled back so the directory is never left half-moved.
    Returns ``(undo_entries, files_moved, files_rolled_back, conflicts,
    errors, reasons)``.
    """
    videos: list[str] = []
    for dirpath, dirnames, filenames in os.walk(source):
        dirnames[:] = [name for name in dirnames if not name.startswith(".")]
        videos.extend(
            os.path.join(dirpath, name) for name in filenames
            if os.path.splitext(name)[1].casefold() in VIDEO_SUFFIXES
        )
    videos.sort(key=lambda path: os.path.relpath(path, source).casefold())
    if not videos:
        return [], 0, 0, 0, 1, ("no video files in source directory",)

    moved: list[tuple[str, str, str, int]] = []
    conflicts = errors = rolled_back = 0
    reasons: list[str] = []
    for video in videos:
        relative = os.path.relpath(os.path.dirname(video), source)
        target_dir = os.path.normpath(
            destination if relative in ("", ".", os.curdir)
            else os.path.join(destination, relative))
        result = move_set_atomic(
            video, target_dir, dry_run=False, log=log,
            copy_dir_permissions=copy_dir_permissions,
        )
        if result.ok:
            moved.append((os.path.join(target_dir, os.path.basename(video)),
                          os.path.dirname(video), target_dir,
                          result.files_moved))
            continue
        conflicts += result.conflicts
        errors += result.errors
        reasons.extend(result.reasons)
        for current, original_parent, _, _ in reversed(moved):
            rollback = move_set_atomic(
                current, original_parent, dry_run=False, log=log,
                copy_dir_permissions=copy_dir_permissions)
            if rollback.ok:
                rolled_back += rollback.files_moved
                log(f"RECLASSIFY SET ROLLBACK: {current} -> {original_parent}")
            else:
                errors += rollback.errors
                reasons.extend(f"rollback failed: {current}"
                               for _ in rollback.reasons)
        break

    if reasons:
        return [], 0, rolled_back, conflicts, errors, tuple(reasons)

    # Only remove directories that became empty; never touch the genre root.
    for dirpath, _, _ in os.walk(source, topdown=False):
        try:
            os.rmdir(dirpath)
        except OSError:
            pass
    undo_entries = [
        (os.path.join(target_dir, os.path.basename(video)), original_parent)
        for video, original_parent, target_dir, _ in moved
    ]
    files_moved = sum(item[3] for item in moved)
    return undo_entries, files_moved, 0, 0, 0, ()


def _apply_entries(cfg: Config, data_dir: str | Path, plan_path: str,
                   entries: list[tuple[str, str]], log: Callable[[str], None],
                   apply: bool, run_id: str) -> dict[str, Any]:
    summary: dict[str, Any] = {
        "planned": len(entries), "moved": 0, "conflicts": 0, "skipped": 0,
        "errors": 0, "sets_ok": 0, "sets_failed": 0, "files_moved": 0,
        "files_rolled_back": 0, "error_log": "",
    }
    if not apply:
        for source, target in entries:
            log(f"WOULD RECLASSIFY: {source} -> {target}")
        log(f"RECLASSIFY APPLY SUMMARY (dry run): {summary}")
        return summary

    log(f"RECLASSIFY APPLY RUN: run_id={run_id} "
        f"datetime={datetime.now().isoformat(timespec='seconds')}")
    failure_log = _error_log_path(data_dir, run_id)
    summary["error_log"] = str(failure_log)
    undo_path = _state_file(data_dir, UNDO_FILE)
    undo_lines: list[str] = []
    if undo_path.exists() and undo_path.stat().st_size > 0:
        archive = next_undo_archive_path(str(undo_path))
        os.replace(undo_path, archive)
        log(f"RECLASSIFY UNDO ARCHIVE: {undo_path} -> {archive}")
    failures: list[tuple[str, str, str]] = []

    for source, target in entries:
        if not os.path.exists(source):
            reason = "source missing"
            log(f"RECLASSIFY SKIP: {reason}: {source}")
            summary["skipped"] += 1
            summary["sets_failed"] += 1
            failures.append((source, target, reason))
            continue
        if os.path.isdir(source):
            destination = os.path.join(target, os.path.basename(source))
            if os.path.lexists(destination):
                if os.path.isdir(destination):
                    (undo, files_moved, rolled_back, conflicts, errors,
                     reasons) = _merge_directory(source, destination, log)
                    if not reasons:
                        summary["moved"] += 1
                        summary["sets_ok"] += 1
                        summary["files_moved"] += files_moved
                        undo_lines.extend(
                            f"{path}|{parent}|{FILE}"
                            for path, parent in undo)
                        log(f"RECLASSIFY MERGED DIR: {source} -> {destination} "
                            f"({len(undo)} set(s), {files_moved} file(s))")
                        continue
                    summary["conflicts"] += conflicts
                    summary["errors"] += errors
                    summary["files_rolled_back"] += rolled_back
                    summary["sets_failed"] += 1
                    reason = "; ".join(reasons)
                    failures.append((source, destination, reason))
                    continue
                reason = "destination exists"
                log(f"CONFLICT: {source} -> {destination} ({reason})")
                summary["conflicts"] += 1
                summary["sets_failed"] += 1
                failures.append((source, destination, reason))
                continue
            moved, kind = safe_move_dir(source, destination, log)
            if not moved:
                if kind == "conflict":
                    reason = "destination exists"
                    log(f"CONFLICT: {source} -> {destination} ({reason})")
                    summary["conflicts"] += 1
                else:
                    reason = "move failed"
                    summary["errors"] += 1
                summary["sets_failed"] += 1
                failures.append((source, destination, reason))
                continue
            summary["moved"] += 1
            summary["sets_ok"] += 1
            undo_lines.append(f"{destination}|{os.path.dirname(source)}|{DIRECTORY}")
            log(f"RECLASSIFY MOVED DIR: {source} -> {destination}")
            continue

        result = move_set_atomic(
            source, target, dry_run=False, log=log,
            copy_dir_permissions=copy_dir_permissions,
        )
        if result.ok:
            summary["moved"] += 1
            summary["sets_ok"] += 1
            summary["files_moved"] += result.files_moved
            undo_lines.append(
                f"{os.path.join(target, os.path.basename(source))}|"
                f"{os.path.dirname(source)}|{FILE}"
            )
            log(f"RECLASSIFY MOVED SET: {source} -> {target} "
                f"({result.files_moved} file(s))")
            continue
        summary["conflicts"] += result.conflicts
        summary["errors"] += result.errors
        summary["sets_failed"] += 1
        summary["files_rolled_back"] += result.files_rolled_back
        failures.append((source, target, "; ".join(result.reasons)))

    if undo_lines:
        undo_path.parent.mkdir(parents=True, exist_ok=True)
        with open(undo_path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(UNDO_HEADER)
            fh.writelines(line + "\n" for line in reversed(undo_lines))
        log(f"RECLASSIFY UNDO: {len(undo_lines)} set(s) recorded in {undo_path}")
    _write_error_log(failure_log, run_id, plan_path, summary, failures)
    log(f"RECLASSIFY ERROR LOG: {failure_log} — "
        f"{summary['sets_failed']} failed set(s)")
    log(f"RECLASSIFY APPLY SUMMARY: {summary}")
    return summary


def apply_approved_plan(cfg: Config, data_dir: str | Path,
                        log: Callable[[str], None], apply: bool = False,
                        run_id: str | int | None = None) -> dict[str, Any]:
    """Apply approved rows; every set succeeds completely or not at all."""
    plan_path = _state_file(data_dir, PLAN_FILE)
    entries = _read_plan(plan_path)
    return _apply_entries(cfg, data_dir, str(plan_path), entries, log, apply,
                          _effective_run_id(run_id))


def apply_retry_plan(cfg: Config, data_dir: str | Path,
                     log: Callable[[str], None], run_id: str,
                     apply: bool = False) -> dict[str, Any]:
    """Re-run the retry lines recorded in one run's error log."""
    error_log = error_log_path_for(data_dir, run_id)
    entries = retry_entries(error_log)
    log(f"RECLASSIFY RETRY: run={run_id} — {len(entries)} failed set(s) "
        f"from {error_log}")
    return _apply_entries(cfg, data_dir, str(error_log), entries, log, apply,
                          f"{run_id}-retry")


def undo_approved_plan(data_dir: str | Path,
                       log: Callable[[str], None]) -> dict[str, int]:
    """Reverse a reclassify apply from its own undo file."""
    undo_path = _state_file(data_dir, UNDO_FILE)
    summary = {"restored": 0, "conflicts": 0, "skipped": 0, "errors": 0}
    with open(undo_path, encoding="utf-8") as fh:
        entries = [raw.strip() for raw in fh
                   if raw.strip() and not raw.strip().startswith("#")]
    for line in entries:
        parts = line.rsplit("|", 2)
        if len(parts) != 3:
            continue
        path, parent, scope = parts
        if not os.path.exists(path):
            log(f"RECLASSIFY UNDO SKIP: missing: {path}")
            summary["skipped"] += 1
            continue
        destination = os.path.join(parent, os.path.basename(path))
        if os.path.lexists(destination):
            log(f"CONFLICT: {path} -> {destination} (destination exists)")
            summary["conflicts"] += 1
            continue
        if scope == DIRECTORY:
            moved, kind = safe_move_dir(path, destination, log)
            if not moved:
                if kind == "conflict":
                    log(f"CONFLICT: {path} -> {destination} (destination exists)")
                    summary["conflicts"] += 1
                else:
                    log(f"RECLASSIFY UNDO ERROR: {path} -> {destination}")
                    summary["errors"] += 1
                continue
        else:
            result = move_set_atomic(
                path, parent, dry_run=False, log=log,
                copy_dir_permissions=copy_dir_permissions,
            )
            summary["conflicts"] += result.conflicts
            summary["errors"] += result.errors
            if not result.ok:
                log(f"RECLASSIFY UNDO FAILED SET: {path} -> {parent}")
                continue
        summary["restored"] += 1
        log(f"RECLASSIFY RESTORED: {path} -> {destination}")
    log(f"RECLASSIFY UNDO SUMMARY: {summary}")
    return summary
