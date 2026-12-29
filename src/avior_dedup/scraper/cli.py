"""CLI-Einstiegspunkt des Scrapers (argparse).

Portiert aus dem bisherigen `C:\\repos\\scraper\\src\\scraper\\main.py`:
parst die Kommandozeile, verdrahtet `RunConfig`, öffnet die Output-Datei
(`scraper_output.txt`) und startet den Scan. Die Log-Datei (`addrating_log.txt`)
wird bewusst NICHT mehr angelegt — der zweite Stream geht nach `/dev/null`.
"""

from __future__ import annotations

import argparse
import os
import sys

from movie_metadata.config import RunConfig
from movie_metadata.llm import ensure_llm_preflight, DEEPMODEL, LLM_TIMEOUT

from avior_dedup.permissions import apply_runtime_umask

from .scan import run_create_missing_nfo_scan


def _build_parser() -> argparse.ArgumentParser:
    """Baut den Argument-Parser für den Scraper-CLI."""
    parser = argparse.ArgumentParser(
        description="Create missing .nfo files for video files"
    )
    parser.add_argument(
        "source_dir",
        nargs="?",
        default=".",
        help="Directory to scan (default: current dir)",
    )
    parser.add_argument(
        "output_file",
        nargs="?",
        default="scraper_output.txt",
        help="Output summary file (default: scraper_output.txt)",
    )
    parser.add_argument(
        "--recursive", "-r",
        action="store_true",
        help="Scan subdirectories recursively",
    )
    parser.add_argument(
        "--skip-series",
        action="store_true",
        help="Skip files with episode indicators (S01E02, (7), 2x07, etc.)",
    )
    parser.add_argument(
        "--plot-min-words",
        type=int,
        default=10,
        help="Minimum plot word count (default: 10)",
    )
    parser.add_argument(
        "--plot-llm-threshold",
        type=float,
        default=0.80,
        help="Minimum LLM plot similarity for relaxed fallback candidates (default: 0.80)",
    )
    parser.add_argument(
        "--low-score-threshold",
        type=float,
        default=12.0,
        help="Low score threshold (default: 12.0)",
    )
    parser.add_argument(
        "--year-diff-threshold",
        type=int,
        default=3,
        help="Year difference threshold (default: 3)",
    )
    parser.add_argument(
        "--use-plot-similarity",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Enable LLM plot similarity comparison (default: enabled; --no-use-plot-similarity disables)",
    )
    parser.add_argument(
        "--write-plot-comparison-data",
        action="store_true",
        help="Write .plot.txt comparison files",
    )
    parser.add_argument(
        "--llm-candidate-min-score",
        type=float,
        default=3.0,
        help="Min score before invoking LLM plot comparison (default: 3.0)",
    )
    parser.add_argument(
        "--max-tokens-deep",
        type=int,
        default=100,
        help="Start token budget for deep LLM calls (default: 100)",
    )
    parser.add_argument(
        "--nfo-template",
        type=str,
        default=None,
        help="Path to NFO template file (default: bundled movie_metadata/nfo_template.nfo)",
    )
    parser.add_argument(
        "--yearless-fallback",
        action="store_true",
        help="Allow fallback TMDB searches that drop the year filter (default: off)",
    )
    parser.add_argument(
        "--multilevel-query",
        action="store_true",
        help="Alte per-Jahr-Suchstrategie verwenden (default: neue Einzel-Query-Strategie)",
    )
    parser.add_argument(
        "--scan-all",
        action="store_true",
        help="Bypass the positive-selection genre filter and process every file",
    )
    parser.add_argument(
        "--exclude-failed",
        type=int,
        default=60,
        help="Tage, die ein fehlgeschlagener Scrape ausgeschlossen bleibt (0 = deaktiviert; default: 60)",
    )
    parser.add_argument(
        "--use-runtime-to-validate",
        action="store_true",
        help="Runtime-Plausibilitäts-Check beim Match aktivieren (Recording-Länge vs. Kandidaten-Runtime)",
    )
    parser.add_argument(
        "--runtime-upper-pct",
        type=int,
        default=10,
        help="Obergrenze: Kandidat max. X%% länger als Recording (default: 10)",
    )
    parser.add_argument(
        "--runtime-lower-pct-short",
        type=int,
        default=30,
        help="Minus-Toleranz für Recording <= 15 min (default: 30)",
    )
    parser.add_argument(
        "--runtime-lower-pct-mid",
        type=int,
        default=20,
        help="Minus-Toleranz für 15 < Recording <= 60 min (default: 20)",
    )
    parser.add_argument(
        "--runtime-lower-pct-long",
        type=int,
        default=15,
        help="Minus-Toleranz für Recording > 60 min (default: 15)",
    )
    parser.add_argument(
        "--update-missing-artwork",
        action="store_true",
        help="Vorhandene NFOs um fehlende Poster-/Fanart-TMDb-URLs ergänzen",
    )
    parser.add_argument(
        "--delete-scrapefail-marker",
        action="store_true",
        help="Alle .scrapefail-Marker im Quellverzeichnis vor dem Scan löschen",
    )
    parser.add_argument(
        "--report-artwork",
        action="store_true",
        help="Vorhandene NFOs nur auf fehlendes/ungültiges Poster oder Fanart prüfen (ohne Änderung)",
    )
    parser.add_argument(
        "--mark-artwork-problems",
        action="store_true",
        help="nfostatus='check nfo file poster tag' bei fehlendem/veraltetem Poster setzen",
    )
    parser.add_argument(
        "--ignored-dirs",
        default="",
        help="Komma-getrennte Verzeichnisse/Pfade, die beim Scan übersprungen werden",
    )
    return parser


def build_run_config(args: argparse.Namespace) -> RunConfig:
    """Translate scraper CLI settings for both scans and explicit recordings."""
    cfg = RunConfig()
    cfg.create_missing_nfo = True
    cfg.create_missing_nfo_skip_series = args.skip_series
    cfg.recursive = args.recursive
    cfg.plot_min_words = args.plot_min_words
    cfg.plot_llm_threshold = args.plot_llm_threshold
    cfg.low_score_threshold = args.low_score_threshold
    cfg.year_diff_threshold = args.year_diff_threshold
    cfg.use_plot_similarity = args.use_plot_similarity
    cfg.write_plot_comparison_data = args.write_plot_comparison_data
    cfg.llm_candidate_min_score = args.llm_candidate_min_score
    cfg.max_tokens_deep = args.max_tokens_deep
    cfg.yearless_fallback = args.yearless_fallback
    cfg.multilevel_query = args.multilevel_query
    cfg.scan_all = args.scan_all
    cfg.exclude_failed_days = args.exclude_failed
    cfg.use_runtime_validation = args.use_runtime_to_validate
    cfg.delete_scrapefail_marker = args.delete_scrapefail_marker
    cfg.report_artwork = args.report_artwork
    cfg.mark_artwork_problems = args.mark_artwork_problems
    cfg.ignored_dirs = [part.strip() for part in args.ignored_dirs.split(",") if part.strip()]
    cfg.runtime_upper_pct = args.runtime_upper_pct
    cfg.runtime_lower_pct_short = args.runtime_lower_pct_short
    cfg.runtime_lower_pct_mid = args.runtime_lower_pct_mid
    cfg.runtime_lower_pct_long = args.runtime_lower_pct_long
    cfg.update_missing_artwork = args.update_missing_artwork
    return cfg


def main() -> None:
    """CLI-Einstieg: parse args, verdrahte RunConfig, starte den Scan."""
    apply_runtime_umask()
    args = _build_parser().parse_args()
    source_dir = os.path.abspath(args.source_dir)
    if not os.path.isdir(source_dir):
        print(f"ERROR: source_dir is not a directory: {source_dir}")
        sys.exit(1)

    output_file = args.output_file
    cfg = build_run_config(args)

    if args.use_plot_similarity:
        try:
            ensure_llm_preflight(DEEPMODEL, timeout=LLM_TIMEOUT)
        except Exception as exc:
            print(f"LLM preflight FAILED: {exc}")
            sys.exit(2)

    # log_file dient nur als zweiter Stream (identischer Inhalt zu output_file);
    # addrating_log.txt wird deshalb nicht mehr angelegt, sondern nach /dev/null geleitet.
    with open(output_file, "w", encoding="utf-8") as outfile, open(
        os.devnull, "w", encoding="utf-8"
    ) as log_file:
        result = run_create_missing_nfo_scan(source_dir, output_file, cfg, outfile, log_file)

    # a completed scan is a success regardless of how many NFOs were created
    # or updated; only exceptions or API-limit aborts exit non-zero
    sys.exit(0)


if __name__ == "__main__":
    main()
