"""CLI entry point.

    python -m avior_dedup.move_transcoded          # dry-run: transfer + organize plan
    python -m avior_dedup.move_transcoded --apply  # execute the moves (records undo.txt)
    python -m avior_dedup.move_transcoded --undo   # restore the last applied moves
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from avior_dedup.permissions import apply_runtime_umask

from .config import default_config_path, load_config, module_data_dir, version_label
from movie_metadata import llm_client
from movie_metadata.llm_chat import Settings, describe_paid_fallback
from .state_archive import archive_state_before_scan
from .cleanup import collapse_episode_dirs, consolidate_single_movie_dirs, merge_duplicates, report_paths, sibling_path
from .transfer import apply_plan, build_pool, make_logger, next_undo_archive_path, publish_to_be_moved, run_organize, run_transfer, write_split_plans

# Selectable genre types for --genres (Dokumentationen ist der dritte Typ).
GENRE_CHOICES = ("serien", "krimi", "dok")


def _genres_arg(value: str) -> str:
    """Validate a --genres value: comma-separated subset of serien,krimi,dok,
    or the single token 'all'. Returns the normalized (deduped) string."""
    tokens = [t.strip() for t in value.split(",") if t.strip()]
    if not tokens:
        raise argparse.ArgumentTypeError("empty genre list")
    if tokens == ["all"]:
        return "all"
    bad = sorted(set(tokens) - set(GENRE_CHOICES))
    if bad:
        raise argparse.ArgumentTypeError(
            f"unknown genre(s): {bad} (choose from {', '.join(GENRE_CHOICES)} or 'all')"
        )
    return ",".join(dict.fromkeys(tokens))


def _parse_single_movie_targets(value: str | None) -> dict[str, str] | None:
    """Parse a JSON object or a file with ``<group-id> = <target>`` lines."""
    if value is None:
        return None
    raw = value.strip()
    if not raw.startswith("{"):
        path = Path(value)
        if path.is_file():
            raw = path.read_text(encoding="utf-8").strip()
    if raw.startswith("{"):
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("targets JSON must be an object")
        return {str(key): str(target) for key, target in data.items()}
    result: dict[str, str] = {}
    for line in raw.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            raise ValueError(f"expected '<group-id> = <target>': {line}")
        key, target = line.split("=", 1)
        if key.strip():
            result[key.strip()] = target.strip()
    return result


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="move_transcoded",
        description="Move transcoded files into the tv media pool and group loose series.",
    )
    # --apply: store_true — ohne den Schalter läuft alles im Dry-Run (nur Plan).
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--apply", action="store_true", help="actually move files (default is dry-run)")
    action.add_argument("--dry-run", action="store_true", help="plan only, change nothing (this is the default)")
    action.add_argument("--undo", action="store_true", help="restore the moves recorded in undo.txt")
    action.add_argument(
        "--reclassify-audit", action="store_true",
        help="read-only audit of the existing genre directories; writes reports, moves nothing",
    )
    parser.add_argument(
        "--reclassify-apply", action="store_true",
        help="build a move plan from reclassify_approved.json and apply it "
             "(combine with --apply; default dry-run)",
    )
    parser.add_argument(
        "--reclassify-undo", action="store_true",
        help="restore the last --reclassify-apply using reclassify_undo.txt",
    )
    parser.add_argument(
        "--reclassify-retry", default=None, metavar="RUN_ID",
        help="re-run the retry lines from one run's reclassify error log "
             "(combine with --apply; default dry-run)",
    )
    parser.add_argument(
        "--reclassify-only", default=None, metavar="NAMES",
        help="comma-separated directory labels to restrict --reclassify-audit to "
             "(e.g. 'KrimiHD/SOKO,SerienHD/Babylon')",
    )
    parser.add_argument(
        "--collapse-episode-dirs", action="store_true",
        help="merge per-episode dirs ('<Series>-Folge N…', '<Series> - <episode>') "
             "into the existing '<Series>' dir (combine with --apply; default dry-run)",
    )
    parser.add_argument(
        "--collapse-skips", default=None, metavar="PATH",
        help="file with directory names never to collapse "
             "(default: collapse_skips.txt next to the config)",
    )
    parser.add_argument(
        "--single-movie-dirs", action="store_true",
        help="find directories holding only one movie plus its sibling files, "
             "group them under a proposed common target directory and consolidate "
             "the selected groups (combine with --apply; default dry-run)",
    )
    parser.add_argument(
        "--single-movie-targets", default=None, metavar="JSON_OR_PATH",
        help="JSON object or file with '<group-id> = <target>' lines selecting "
             "groups and their common target directory; omitted groups are left alone",
    )
    parser.add_argument(
        "--single-movie-llm", action="store_true",
        help="review single-movie directory proposals with LLM_CHAT_MODEL "
             "(opt-in; algorithmic proposals are kept when no model is configured)",
    )
    parser.add_argument(
        "--merge-duplicates", action="store_true",
        help="merge case-variant duplicate series dirs under the organize roots "
             "(combine with --apply to execute; default is a dry-run report)",
    )
    parser.add_argument(
        "--merge-only", default=None, metavar="NAMES",
        help="comma-separated group name(s) to restrict --merge-duplicates to "
             "(case-insensitive); use one group to validate before the rest",
    )
    parser.add_argument(
        "--merge-overrides", default=None, metavar="PATH",
        help="file with 'match = Desired Name' lines pinning target spellings "
             "(default: merge_overrides.txt next to the config)",
    )
    parser.add_argument(
        "--genres", type=_genres_arg, default="all", metavar="GENRES",
        help="comma-separated genre scope: serien,krimi,dok or all (default: all)",
    )
    parser.add_argument(
        "--undo-file", default=None, metavar="PATH",
        help="undo history file for --undo (default: undo_file from the config)",
    )
    parser.add_argument(
        "--config", default=default_config_path(), metavar="PATH",
        help=f"path to config.yaml (default: {default_config_path()})",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    apply_runtime_umask()
    args = build_parser().parse_args(argv)
    config_path = args.config
    try:
        cfg = load_config(config_path)
    except (OSError, ValueError) as exc:
        print(f"ERROR: cannot load config '{config_path}': {exc}", file=sys.stderr)
        return 1

    data_dir = module_data_dir()
    log_path = str(data_dir / cfg.log_file)
    # Fail once with an actionable message instead of a traceback on the first
    # log line: a bind-mounted state dir created by Docker is root-owned, while
    # the container runs as nobody (uid 99/gid 100).
    try:
        os.makedirs(os.path.dirname(log_path) or ".", exist_ok=True)
        with open(log_path, "a", encoding="utf-8"):
            pass
    except OSError as exc:
        print(
            f"ERROR: cannot write log file '{log_path}': {exc}\n"
            "The state directory must exist and be writable by the container "
            "user (uid 99/gid 100).",
            file=sys.stderr,
        )
        return 1
    log = make_logger(log_path)
    actions = (
        args.undo, args.reclassify_audit, args.reclassify_apply,
        args.reclassify_undo, bool(args.reclassify_retry), args.collapse_episode_dirs,
        args.single_movie_dirs, args.merge_duplicates,
    )
    if sum(bool(action) for action in actions) > 1:
        print("ERROR: only one action flag may be used at a time", file=sys.stderr)
        return 2
    plan_path = str(data_dir / cfg.plan_file)
    undo_path = str(data_dir / cfg.undo_file)
    state_dir = Path(cfg.log_file).parent
    if not state_dir.is_absolute():
        state_dir = data_dir / state_dir
    log(version_label())
    if llm_client.enabled():
        log("LLM: central service; provider selection and quotas managed remotely")
    elif Settings.from_env().enabled():
        # Log whether the explicitly configured paid chat fallback is ready.
        describe_paid_fallback(log)

    if args.reclassify_audit:
        from .reclassify import REPORT_FILE, run_audit

        log("")
        log("NEUER VORGANG: reclassify-audit (read-only)")
        try:
            summary = run_audit(
                cfg, log,
                only=args.reclassify_only.split(",") if args.reclassify_only else None,
            )
        except (OSError, ValueError) as exc:
            print(f"ERROR: reclassification audit failed: {exc}", file=sys.stderr)
            return 1
        report_path = state_dir / REPORT_FILE
        if not report_path.exists():
            print(f"ERROR: no audit report was written: {report_path}", file=sys.stderr)
            return 1
        if summary.get("aborted"):
            # A quota stop needs a re-run; the partial report is not the result.
            return 1
        if summary.get("failed_chunks"):
            log(f"RECLASSIFY AUDIT: completed with warnings — "
                f"{summary['failed_chunks']} failed chunk(s), "
                f"{summary.get('unresolved', '?')} unresolved; report: {report_path}")
        return 0

    if args.reclassify_apply:
        from .reclassify import apply_approved_plan, build_approved_plan

        log("")
        log(f"NEUER VORGANG: reclassify-apply ({'apply' if args.apply else 'dry run'})")
        try:
            build_approved_plan(cfg, state_dir, log)
            summary = apply_approved_plan(
                cfg, state_dir, log, apply=args.apply,
                run_id=os.getenv("AVIOR_DEDUP_RUN_ID"),
            )
        except (OSError, ValueError) as exc:
            print(f"ERROR: reclassify apply failed: {exc}", file=sys.stderr)
            return 1
        return 1 if summary["errors"] > 0 else 0

    if args.reclassify_retry:
        from .reclassify import apply_retry_plan

        log("")
        log(f"NEUER VORGANG: reclassify-retry run={args.reclassify_retry} "
            f"({'apply' if args.apply else 'dry run'})")
        try:
            summary = apply_retry_plan(
                cfg, state_dir, log, args.reclassify_retry, apply=args.apply)
        except (OSError, ValueError) as exc:
            print(f"ERROR: reclassify retry failed: {exc}", file=sys.stderr)
            return 1
        return 1 if summary["errors"] > 0 else 0

    if args.reclassify_undo:
        from .reclassify import undo_approved_plan

        log("")
        log("NEUER VORGANG: reclassify-undo")
        try:
            summary = undo_approved_plan(state_dir, log)
        except OSError as exc:
            print(f"ERROR: reclassify undo failed: {exc}", file=sys.stderr)
            return 1
        return 1 if summary["errors"] > 0 else 0

    if args.genres == "all":
        scope = set(cfg.genres)
    else:
        scope = set(args.genres.split(","))
    if args.collapse_episode_dirs:
        if args.undo:
            print("ERROR: --collapse-episode-dirs cannot be combined with --undo", file=sys.stderr)
            return 2
        collapse_undo = sibling_path(undo_path, "collapse_undo.txt")
        collapse_report, collapse_summary = report_paths(collapse_undo, "collapse")
        collapse_skips = args.collapse_skips or sibling_path(
            config_path, "collapse_skips.txt"
        )
        log("")
        log(f"NEUER VORGANG: collapse-episode-dirs ({'apply' if args.apply else 'dry run'}) "
            f"— roots={cfg.organize_dirs}; skips={collapse_skips}")
        summary = collapse_episode_dirs(
            cfg, log, apply=args.apply, undo_path=collapse_undo,
            report_path=collapse_report, summary_path=collapse_summary,
            skips_path=collapse_skips,
        )
        if summary.get("indistinct_groups"):
            print(
                f"ERROR: merge aborted: {summary['indistinct_groups']} group(s) resolve "
                "to one directory (case-insensitive view) — nothing was changed",
                file=sys.stderr,
            )
            return 1
        return 1 if summary["errors"] > 0 or summary.get("rename_errors", 0) > 0 else 0
    if args.single_movie_dirs:
        if args.undo:
            print("ERROR: --single-movie-dirs cannot be combined with --undo", file=sys.stderr)
            return 2
        try:
            single_targets = _parse_single_movie_targets(args.single_movie_targets)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            print(f"ERROR: invalid --single-movie-targets: {exc}", file=sys.stderr)
            return 2
        single_undo = sibling_path(undo_path, "single_movie_undo.txt")
        single_report, single_summary = report_paths(single_undo, "single_movie")
        log("")
        log(f"NEUER VORGANG: single-movie-dirs ({'apply' if args.apply else 'dry run'}) "
            f"— roots={cfg.organize_dirs}; llm={'on' if args.single_movie_llm else 'off'}"
            + (f"; groups={len(single_targets)}" if single_targets is not None else ""))
        summary = consolidate_single_movie_dirs(
            cfg, log, apply=args.apply, undo_path=single_undo,
            report_path=single_report, summary_path=single_summary,
            targets=single_targets, llm_optimize=args.single_movie_llm,
        )
        return 1 if (summary["errors"] > 0
                     or summary.get("rename_errors", 0) > 0) else 0
    if args.merge_duplicates:
        if args.undo:
            print("ERROR: --merge-duplicates cannot be combined with --undo", file=sys.stderr)
            return 2
        merge_undo = sibling_path(undo_path, "merge_undo.txt")
        merge_report, merge_summary = report_paths(merge_undo)
        merge_overrides = args.merge_overrides or sibling_path(
            config_path, "merge_overrides.txt"
        )
        log("")
        log(f"NEUER VORGANG: merge-duplicates ({'apply' if args.apply else 'dry run'}) "
            f"— roots={cfg.organize_dirs}; overrides={merge_overrides}"
            + (f"; only={args.merge_only}" if args.merge_only else ""))
        summary = merge_duplicates(
            cfg, log, apply=args.apply, undo_path=merge_undo,
            overrides_path=merge_overrides,
            report_path=merge_report, summary_path=merge_summary,
            only=[n.strip() for n in args.merge_only.split(",") if n.strip()] if args.merge_only else None,
        )
        if summary.get("indistinct_groups"):
            print(
                f"ERROR: merge aborted: {summary['indistinct_groups']} group(s) resolve "
                "to one directory (case-insensitive view) — nothing was changed",
                file=sys.stderr,
            )
            return 1
        return 1 if summary["errors"] > 0 or summary.get("rename_errors", 0) > 0 else 0
    if args.apply:
        reviewed_plan = str(Path(plan_path).with_name("to_be_moved.txt"))
        log("")
        log(f"NEUER VORGANG: apply — Basis {reviewed_plan}; schreibt {undo_path} "
            f"(wird beim nächsten Apply archiviert als {next_undo_archive_path(undo_path)})")
        summary = apply_plan(cfg, log, reviewed_plan, scope, undo_path=undo_path)
        return 1 if summary["errors"] > 0 else 0
    if args.undo:
        undo_path = args.undo_file or undo_path
        log("")
        log(f"NEUER VORGANG: undo — verwendet {undo_path}")
        summary = apply_plan(cfg, log, undo_path, scope)
        return 1 if summary["errors"] > 0 else 0

    # Same rotation the standalone app's scan worker did: keep the previous
    # plans/undo/log in a dated folder before writing the new ones.
    archive_state_before_scan(os.path.dirname(plan_path) or ".", log)
    log("")
    log(f"NEUER VORGANG: scan — schreibt {plan_path} und {Path(plan_path).with_name('to_be_moved.txt')}")

    pool = build_pool(cfg, log)
    transfer_summary = run_transfer(cfg, log, plan_path, scope, pool=pool)
    organize_summary = run_organize(cfg, log, plan_path, scope, pool=pool)
    write_split_plans(cfg, plan_path, log)
    if transfer_summary["errors"] > 0 or organize_summary["errors"] > 0:
        return 1
    publish_to_be_moved(plan_path, log)
    return 0


if __name__ == "__main__":
    sys.exit(main())
