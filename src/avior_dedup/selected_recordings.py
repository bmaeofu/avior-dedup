"""Run the scraper and/or add_rating on explicit recordings, never a scan."""

from __future__ import annotations

import json
import math
import os
import shutil
import sys
import xml.etree.ElementTree as ET
from contextlib import ExitStack, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, TextIO

from movie_metadata.config import DEEPMODEL, LLM_TIMEOUT, RunConfig
from movie_metadata.llm import ensure_llm_preflight
from movie_metadata.metadata import is_probably_episode_filename
from movie_metadata.suffixes import VIDEO_SUFFIXES

from .add_rating import cli as rating_cli
from .add_rating.config import AddRatingConfig
from .add_rating.processing import IMAGE_SUFFIXES, RatingStatus, addrating2xmlfile
from .permissions import apply_runtime_umask
from .scraper import cli as scraper_cli
from .scraper.file_processor import create_missing_nfo_from_mkv
from .scraper.filters import load_movie_genres
from .scraper.models import FileStatus
from .selection_files import SelectionError, _regular
from .nfo_lock import recording_lock

MEDIA_ROOT = Path('/media')
# Same recording metadata probes as movie_metadata.metadata.extract_txt_metadata.
_METADATA = ('.txt', '.log', '.mkv.log', '.mp2.log', '.ts.log', '.mpg.log')


def _snapshot(root: ET.Element) -> dict[str, Any]:
    def text(tag: str) -> str | None:
        return (root.findtext(tag) or '').strip() or None

    def number(tag: str, *, integer: bool = False) -> int | float | None:
        try:
            value = float((text(tag) or '').replace(',', '.'))
        except ValueError:
            return None
        if not math.isfinite(value):
            return None
        return int(value) if integer else value

    return {
        'tmdb_id': next(((uid.text or '').strip() or None for uid in root.findall('uniqueid')
                         if (uid.get('type') or '').lower() == 'tmdb'), None),
        'title': text('title'), 'year': text('year'), 'runtime': number('runtime', integer=True),
        'nfo_score': number('nfo_score'), 'plot_sim_score': number('plot_sim_score'),
        'year_diff': number('year_diff', integer=True), 'nfo_score_type': text('nfo_score_type'),
        'nfo_status': text('nfostatus') or text('NFO_status') or text('nfo_status'),
    }


def _configs(action: str, flags: list[str]) -> tuple[RunConfig | None, RunConfig]:
    scraper = None
    if action == 'rescrape':
        split = flags.index('--')
        scraper = scraper_cli.build_run_config(scraper_cli._build_parser().parse_args(flags[:split]))
        flags = flags[split + 1:]
    elif action != 'add_rating':
        raise ValueError('Unknown selection action')
    rating = AddRatingConfig(**vars(rating_cli.build_parser().parse_args(flags))).to_run_config()
    # Discrepancies are explicitly selected for re-evaluation. A new NFO also
    # carries today's date, which must not exclude it from the second stage.
    rating.nfostatus_reset = True
    if scraper is not None:
        rating.max_days = None
    return scraper, rating


def _validate(video: Path) -> None:
    if (not video.is_relative_to(MEDIA_ROOT) or '..' in video.parts
            or video.suffix.lower() not in VIDEO_SUFFIXES
            or video.resolve() != video or not _regular(video)):
        raise SelectionError('Invalid or missing recording under /media')


def _publish(video: Path, staged: Path, original: bytes | None, updated: bytes,
             status: RatingStatus, scraped: bool, write_plot: bool, *,
             manual: bool = False, locked: bool = False) -> None:
    """Commit the NFO last. Undo sidecar changes if publication fails."""
    if not locked:
        with recording_lock(video):
            _publish(video, staged, original, updated, status, scraped, write_plot,
                     manual=manual, locked=True)
        return
    _validate(video)
    nfo = video.with_suffix('.nfo')
    if original is None:
        if _regular(nfo):
            raise SelectionError('NFO changed during processing')
    elif not _regular(nfo) or nfo.read_bytes() != original:
        raise SelectionError('NFO changed during processing')
    if updated != original and original is not None:
        shutil.copymode(nfo, staged)
    remove = set(IMAGE_SUFFIXES) if status == RatingStatus.FILM_CHANGED else set()
    if scraped:
        remove.add('.scrapefail')
    outputs = remove if manual else {'-poster.jpg', '-fanart.jpg'} | remove
    if write_plot:
        outputs.add('.plot.txt')

    with ExitStack() as rollback:
        for suffix in outputs:
            source = staged.parent / (video.stem + suffix)
            replace = _regular(source)
            if not replace and suffix not in remove:
                continue
            dest = video.parent / source.name
            if _regular(dest):
                backup = staged.parent / (suffix + '.bak')
                dest.replace(backup)
                rollback.callback(backup.replace, dest)
            if replace:
                source.replace(dest)
                rollback.callback(dest.unlink, missing_ok=True)
        if updated != original:
            staged.replace(nfo)
        rollback.pop_all()


def _manual(video: Path, staged: Path, original: bytes | None, choice: dict, rating: RunConfig) -> bytes:
    from .scraper.manual_candidates import fetch_choice, recording_context
    from .scraper.manual_nfo import write_manual_nfo
    from .scraper.manual_providers import in_range

    def checked_context() -> dict:
        ctx = recording_context(video, require_nfo=False)
        if ctx['fingerprint'] != choice['fingerprint']:
            raise SelectionError('Recording changed since preview')
        return ctx

    ctx = checked_context()
    detail = fetch_choice(choice)
    if not in_range(ctx, choice['kind'], detail['year']):
        raise SelectionError('Release year outside the recording’s four-year tolerance')
    with recording_lock(video):
        checked_context()
        write_manual_nfo(staged, choice, detail, rating)
        updated = staged.read_bytes()
        checked_context()
        _publish(video, staged, original, updated, RatingStatus.PROCESSED,
                 scraped=True, write_plot=False, manual=True, locked=True)
    return updated


def _process(video: Path, scraper: RunConfig | None, rating: RunConfig, log: TextIO,
             result: dict[str, Any], *, choice: dict | None = None) -> None:
    _validate(video)
    nfo = video.with_suffix('.nfo')
    original = nfo.read_bytes() if _regular(nfo) else None
    if original is None and choice is None and scraper is None:
        raise SelectionError('no .nfo beside the recording')
    result['before'] = _snapshot(ET.fromstring(original)) if original is not None else None
    if choice is not None:
        with TemporaryDirectory(dir=video.parent, prefix='.selection-') as tmp:
            updated = _manual(video, Path(tmp) / nfo.name, original, choice, rating)
        after = _snapshot(ET.fromstring(updated))
        result.update(ok=True, tmdb_id=choice['tmdb_id'] if choice['kind'] == 'movie' else None,
                      title=after['title'], year=after['year'], changed=original != updated, after=after)
        return
    if scraper is not None:
        if scraper.create_missing_nfo_skip_series and is_probably_episode_filename(video.stem):
            raise SelectionError('Scraping skipped: episode filename')

    # Keep the exact recording basename for matching. Neither pipeline reads
    # video bytes; only the named EPG inputs need to accompany the staged NFO.
    with TemporaryDirectory(dir=video.parent, prefix='.selection-') as tmp:
        staged = Path(tmp) / nfo.name
        for suffix in _METADATA:
            src = video.with_suffix(suffix)
            if _regular(src):
                shutil.copyfile(src, staged.parent / src.name)
        if scraper is not None:
            genre_file = video.parent / 'movie_genres.yaml'
            if genre_file.is_symlink():
                raise SelectionError('Genre file must not be a symlink')
            genres = load_movie_genres(str(video.parent))
            marker = video.with_suffix('.scrapefail')
            if _regular(marker):
                try:
                    marker.unlink(missing_ok=True)
                except OSError as exc:
                    raise SelectionError('Cannot remove .scrapefail marker') from exc
            status = create_missing_nfo_from_mkv(
                str(staged.parent / video.name), log, log, scraper,
                movie_genres=genres,
            )
            if status != FileStatus.CREATED or not _regular(staged):
                marker = staged.with_suffix('.scrapefail')
                if _regular(marker):
                    _validate(video)
                    target = video.with_suffix('.scrapefail')
                    _regular(target)
                    marker.replace(target)
                raise SelectionError(f'Scraping failed: {status.value}')
        elif original is not None:
            staged.write_bytes(original)
        else:
            raise SelectionError('no .nfo beside the recording')

        outcome = addrating2xmlfile(str(staged), log, log, rating)
        if outcome == RatingStatus.SKIPPED:
            raise SelectionError('Add rating skipped by settings')
        if outcome not in (RatingStatus.PROCESSED, RatingStatus.FILM_CHANGED) or not _regular(staged):
            raise SelectionError('Add rating failed')
        updated = staged.read_bytes()
        after = _snapshot(ET.fromstring(updated))
        try:
            tmdb_id = int(after['tmdb_id'] or '')
        except ValueError:
            tmdb_id = None
        previous_id = (result['before'] or {}).get('tmdb_id')
        if scraper and previous_id and tmdb_id and previous_id != str(tmdb_id):
            outcome = RatingStatus.FILM_CHANGED
        _publish(video, staged, original, updated, outcome, scraper is not None,
                 rating.write_plot_comparison_data)
        result.update(ok=True, tmdb_id=tmdb_id, title=after['title'], year=after['year'],
                      changed=original != updated, after=after)


def _emit(**event: Any) -> None:
    print('__STATUS__' + json.dumps(event), flush=True)


def run_selected(action: str, paths: list[str], flags: list[str], *, choice: dict | None = None) -> None:
    if action == 'manual':
        if len(paths) != 1 or not isinstance(choice, dict):
            raise ValueError('Manual selection requires one recording and one choice')
    elif choice is not None:
        raise ValueError('Unexpected manual choice')
    scraper, rating = _configs('rescrape' if choice is not None else action, flags)
    with open(os.devnull, 'w', encoding='utf-8') as log:
        preflight_failed = False
        if choice is None and (rating.use_plot_similarity or (scraper and scraper.use_plot_similarity)):
            try:
                with redirect_stdout(log):
                    ensure_llm_preflight(DEEPMODEL, timeout=LLM_TIMEOUT)
            except Exception:
                preflight_failed = True
        for path in paths:
            _emit(current=path)
            result = {'path': path, 'ok': False}
            try:
                if preflight_failed:
                    raise SelectionError('LLM preflight failed')
                # Provider logs may include untrusted metadata. Only our own
                # machine-readable status lines belong on the progress channel.
                with redirect_stdout(log):
                    _process(Path(path), scraper, rating, log, result, choice=choice)
            except SelectionError as exc:
                result['error'] = str(exc)
            except ET.ParseError:
                result['error'] = 'Invalid NFO XML'
            except Exception as exc:
                result['error'] = f'Processing failed: {type(exc).__name__}'
            _emit(result=result)


def main() -> None:
    apply_runtime_umask()
    action, *args = sys.argv[1:]
    choice = json.loads(args.pop(0)) if action == 'manual' else None
    split = args.index('--')
    run_selected(action, args[:split], args[split + 1:], choice=choice)


if __name__ == '__main__':
    main()
