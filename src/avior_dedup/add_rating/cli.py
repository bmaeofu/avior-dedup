"""CLI entry point for the add_rating pipeline.

argparse collects the raw arguments, Pydantic (``AddRatingConfig``) validates
them, and ``to_run_config()`` maps them onto the library's ``RunConfig`` for
the unchanged processing pipeline.
"""

import argparse
import os
import sys

from movie_metadata.config import DEEPMODEL, LLM_TIMEOUT, RunConfig
from movie_metadata.llm import (
    describe_llm_models,
    ensure_llm_preflight,
    model_for_client,
)

from .config import AddRatingConfig
from .scanner import search_path, run_log_description_selftest

from avior_dedup.permissions import apply_runtime_umask


def build_parser() -> argparse.ArgumentParser:
    """Return the argparse parser for all add_rating flags."""
    parser = argparse.ArgumentParser(
        description="Add ratings to .nfo files or create missing .nfo for .mkv/.mp4 files"
    )
    parser.add_argument('source_dir', nargs='?', default='.',
                        help='Source directory to search for .nfo files (non-recursive by default)')
    parser.add_argument('output_file', nargs='?', default='rating_output.txt',
                        help='Output file for results (default: rating_output.txt)')
    parser.add_argument('--log-file', default=None,
                        help='Path for the log file (default: <source_dir>/addrating_log.txt)')
    parser.add_argument('--max-days', type=int, default=None,
                        help='Maximum days since last update (default: always process)')
    parser.add_argument('--max-days-plot', type=int, default=None,
                        help='Maximum days since last update for using stored plot similarity (default: always process)')
    parser.add_argument('--low-score-threshold', type=float, default=12.0,
                        help='Threshold for low score checks (rescrape/extra validation), default: 12.0')
    parser.add_argument('--year-diff-threshold', type=int, default=3,
                        help='Threshold for year difference checks used for rescrape decisions, default: 3')
    parser.add_argument('--plot-min-words', type=int, default=10,
                        help='Minimum number of words required for a plot to be considered meaningful, default: 10')
    parser.add_argument('--plot-llm-threshold', type=float, default=0.80,
                        help='Minimum LLM plot similarity for relaxed fallback candidates (default: 0.80)')
    parser.add_argument('--all-nfo-ok', action='store_true',
                        help='Mark all NFO files as ok if title or originaltitle does not matche filename')
    parser.add_argument('--nfostatus-reset', action='store_true',
                        help='Reset nfostatus to "nfo file ok" for all files')
    parser.add_argument('--print-score', action='store_true',
                        help='Print score to stdout')
    parser.add_argument('--remove-ratings', action='store_true',
                        help='Remove existing ratings from NFO files')
    parser.add_argument('--update-nfo', action='store_true',
                        help='Force re-fetch of ratings and plot from TMDb/OMDb on every run (--max-days still applies)')
    parser.add_argument('--recursive', action='store_true',
                        help='Search source directory recursively (default: only top level)')
    parser.add_argument('--use-plot-similarity', action=argparse.BooleanOptionalAction,
                        default=True,
                        help='Use plot similarity for score calculation (default: enabled; --no-use-plot-similarity disables)')
    parser.add_argument('--write-plot-comparison-data', action='store_true',
                        help='Write plot comparison data to filename.plot.txt')
    parser.add_argument('--remove-orphan-md', action='store_true',
                        help='Remove orphan metadata files')
    parser.add_argument('--clean-nfo-filenames', action='store_true',
                        help='Trim leading/trailing spaces and "-" from .nfo filenames before processing')
    parser.add_argument('--enable-rescraping', action='store_true',
                        help='When score < low-score-threshold or year_diff > year-diff-threshold, rescrape NFO using .txt/.log data and TMDB')
    parser.add_argument('--llm-candidate-min-score', type=float, default=3.0,
                        help='Minimum preliminary nfo_score required for a TMDB candidate to be sent to the LLM for plot comparison (default: 3.0)')
    parser.add_argument('--max-tokens-deep', type=int, default=100,
                        help='Start token budget for deep LLM calls (default: 100)')
    parser.add_argument('--selftest-log-extraction', action='store_true',
                        help='Run selftest for log description extraction and exit')
    parser.add_argument('--selftest-dir', default=os.path.join('Test', 'extraction of description'),
                        help='Directory with .log/.mkv.log files for --selftest-log-extraction')
    parser.add_argument('--print-change-reason', action='store_true',
                        help='When true, print a short diff of what changed in the .nfo when an UPDATED message is emitted')
    parser.add_argument('--print-recognized-meta-data', action='store_true',
                        help='When true, print which years/countries were recognized from meta files and which source produced them (Info/Description/Timer/Log)')
    parser.add_argument('--yearless-fallback', action='store_true',
                        help='Allow fallback TMDB/IMDb searches that drop the year filter (relaxed LLM-based and title-contains-without-year fallbacks)')
    parser.add_argument('--multilevel-query', action='store_true',
                        help='Alte per-Jahr-Suchstrategie verwenden (default: neue Einzel-Query-Strategie)')
    return parser


def main() -> None:
    """Parse args, validate via Pydantic, and run the processing pipeline."""
    apply_runtime_umask()
    args = build_parser().parse_args()

    # Pydantic validiert Typen und Grenzen (z. B. max_days >= 0).
    cfg_model = AddRatingConfig(**vars(args))

    if cfg_model.selftest_log_extraction:
        ok = run_log_description_selftest(cfg_model.selftest_dir)
        sys.exit(0 if ok else 1)

    cfg: RunConfig = cfg_model.to_run_config()

    # Fail fast: when LLM plot similarity is enabled, both a running instance
    # and the requested model must be available before any file processing starts.
    if cfg.use_plot_similarity:
        try:
            selected_key = ensure_llm_preflight(DEEPMODEL, timeout=LLM_TIMEOUT)
            selected_model = model_for_client(selected_key, DEEPMODEL)
            print(f"LLM preflight OK: instance={selected_key} model={selected_model}")
            print(f"LLM-Modelle: {describe_llm_models(DEEPMODEL)}")
        except Exception as e:
            print(f"LLM preflight FAILED: {e}")
            sys.exit(2)

    if not search_path(
        cfg_model.source_dir,
        cfg_model.output_file,
        cfg,
        log_file=cfg_model.log_file,
    ):
        sys.exit(1)


if __name__ == '__main__':
    main()
