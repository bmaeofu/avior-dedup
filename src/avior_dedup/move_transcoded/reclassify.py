"""Read-only audit of existing genre directories.

The current folder of a recording is context, never proof: file names, EPG
metadata and the configured chat model decide whether a directory sits in the
right genre root. Results are written as Markdown and CSV reports; nothing in
the media pool is changed.
"""

from __future__ import annotations

import csv
import os
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, Sequence

from movie_metadata.metadata import epg_description

from . import classify
from .config import Config, module_data_dir, version_label
from .llm_genre import Settings, Verdict, suggest_genres
from .mover import VIDEO_SUFFIXES
from .series import normalize_name

AUDIT_CACHE_NAME = "llm_genre_audit_cache.json"
SAMPLES_PER_DIR = 3
CORRECTION = "correction"
REVIEW = "review"
MIXED = "mixed"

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
    """One reported directory."""

    directory: str
    current_root: str
    proposed_target: str
    llm_genre: str
    reason: str
    evidence: str
    category: str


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
            path=base_path,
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
    for root in roots:
        top = os.path.join(media_root, root)
        for dirpath, dirnames, filenames in os.walk(top):
            dirnames[:] = [name for name in dirnames if not name.startswith(".")]
            if prefixes and os.path.normpath(dirpath) == os.path.normpath(top):
                dirnames[:] = [
                    name for name in dirnames
                    if any(f"{root}/{name}".casefold().startswith(p) for p in prefixes)
                ]
            label = os.path.relpath(dirpath, media_root).replace(os.sep, "/")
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
           verdicts: dict[str, Verdict], cfg: Config) -> Row | None:
    current_genre = next(
        (genre for genre, root in _root_genres(cfg).items()
         if root == current_root.casefold()),
        "",
    )
    answers = [verdicts.get(normalize_name(sample.stem)) for sample in samples]
    answers = [answer for answer in answers if answer is not None]
    if not answers:
        return None
    if not current_genre:
        return Row(label, current_root, "-", "unknown",
                   "Genre-Verzeichnis nicht in der Config", "", REVIEW)
    genres = {answer.genre for answer in answers}
    if len(genres) > 1:
        return Row(label, current_root, "-", "mixed",
                   "Proben widersprechen einander", "", MIXED)

    answer = answers[0]
    genre = answer.genre
    if genre == current_genre:
        return None
    if genre not in cfg.genres:
        return Row(label, current_root, "-", genre,
                   "; ".join(sorted({_text(item.reason) for item in answers if item.reason}))
                   or "kein gültiges Genre", "", REVIEW)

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
        return Row(label, current_root, _target(genre, cfg), genre,
                   "; ".join(sorted(reasons)) or "nur LLM-Evidenz",
                   matched[0][1] if matched else "", REVIEW)
    if contradicting and not film_hint:
        return Row(label, current_root, _target(genre, cfg), genre,
                   "; ".join(sorted(reasons)) or "widersprüchliche Regeln",
                   f"{strong[0] if strong else (matched[0][1] if matched else '')}"
                   f" / {contradicting[0]}",
                   REVIEW)
    return Row(label, current_root, _target(genre, cfg), genre,
               "; ".join(sorted(reasons)),
               f"{strong[0] if strong else 'EPG/Plot: Spielfilm'}", CORRECTION)


def _write_reports(report_dir: Path, summary: Summary, cfg: Config,
                   settings: Settings | None) -> tuple[str, str]:
    report_dir.mkdir(parents=True, exist_ok=True)
    markdown = report_dir / "reclassify_report.md"
    csv_path = report_dir / "reclassify_report.csv"
    counts = summary.counts()
    model = settings.model if settings else ""
    lines = [
        "# Reclassification audit",
        "",
        f"- Generated: {datetime.now().isoformat(timespec='seconds')}",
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
        lines += ["| Directory | Current | Proposed | Genre | Reason | Evidence |",
                  "|---|---|---|---|---|---|"]
        for row in rows:
            cells = (row.directory, row.current_root, row.proposed_target,
                     row.llm_genre, row.reason, row.evidence)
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
        writer.writerow(("directory", "current_root", "proposed_target",
                         "llm_genre", "reason", "evidence", "category"))
        for row in summary.rows:
            writer.writerow((row.directory, row.current_root,
                             row.proposed_target, row.llm_genre,
                             row.reason, row.evidence, row.category))
    return str(markdown), str(csv_path)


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
    settings = settings or Settings.from_env()
    media_root = media_root or cfg.media_root
    target_dir = Path(report_dir) if report_dir is not None else Path(cfg.log_file).parent
    if not target_dir.is_absolute():
        target_dir = module_data_dir() / target_dir
    roots = list(roots if roots is not None else cfg.organize_dirs)
    stats: dict[str, int] = {"failed_chunks": 0, "aborted": 0}

    log(f"RECLASSIFY AUDIT: roots={roots} media_root={media_root} "
        f"model={settings.model or '(not configured)'} "
        "fallback=LLM_CHAT_PAID_* on quota")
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
        )

    verdicts = (suggester or default_suggester)(
        [(sample.stem, sample.epg, sample.plot) for sample in items],
        cfg, set(cfg.genres), log, settings, stats,
    )

    summary = Summary(scanned=len(samples_by_dir))
    for label, samples in samples_by_dir.items():
        row = _judge(label, label.split("/", 1)[0], samples, verdicts, cfg)
        if row is not None:
            summary.rows.append(row)
        elif not any(normalize_name(sample.stem) in verdicts for sample in samples):
            summary.unresolved += 1
    summary.failed_chunks = stats.get("failed_chunks", 0)
    summary.aborted = bool(stats.get("aborted", 0))

    markdown, csv_path = _write_reports(target_dir, summary, cfg, settings)
    log(f"RECLASSIFY AUDIT SUMMARY: {summary.counts()} — {markdown}, {csv_path}")
    return summary.counts()
