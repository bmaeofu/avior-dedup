# Central movie move routine in movie_nfo_lib

## Context

The shared library currently centralizes filename suffix definitions in
`movie_nfo_lib/movie_metadata/suffixes.py`, but it has no movie move routine.
The strongest low-level file safety implementation is
`src/avior_dedup/move_transcoded/mover.py` (`safe_move_file`,
`move_set_atomic`, `safe_move_dir`), while the strongest transaction and undo
contract is `DVBviewer_timer/src/avior_mediamanagement/media_moves.py`
(`move_recordings`, `save_last_move`, `undo_last_move`): root containment,
per-recording preflight/rollback, persistent undo manifest, and directory
moves. A multi-source call is partial-success capable: completed source moves
are not rolled back merely because a later source fails. `searchmove`, `dedup`,
and DVBviewer still perform their own `shutil.move` calls.

Goal: one movie move implementation in `movie_nfo_lib` (`movie_metadata.moves`)
used by every module for media-library movie moves, including
`DVBviewer_timer`. Use the DVBviewer transaction/root/undo contract as the
public template, backed by the `move_transcoded` low-level safety guarantees:
no overwrite, verified size, copy fallback only for confirmed cross-device
errors, rollback on verification failure, and root/symlink/containment
validation.

### Scope boundary and proposal (where centralization is not sensible)

Centralize destination movie moves (single files, sibling sets, and the
existing safe directory-move helper). Do not force these different operations
through the movie-move routine:

- `src/avior_dedup/move_transcoded/cleanup.py` (`fs.rename` in
  `merge_duplicates`, `collapse_episode_dirs`, `consolidate_single_movie_dirs`):
  this is a directory-entry merge/collapse with an injectable `MemFs`, dry-run
  accounting, undo lines written at the instant of commit, and deliberately no
  copy fallback. `safe_move_file` restores a mismatched destination and uses
  OS filesystem calls; routing cleanup through it would change those
  guarantees and require a second filesystem abstraction in the library.
  Proposal: keep cleanup's injected-FS rename path unchanged.
- `src/avior_dedup/add_rating/scanner.py::_rename_cleaned_sibling_set`: this
  is an in-place metadata/NFO filename cleanup with its own whole-set
  preflight and rollback contract, not a destination movie move. Proposal: keep
  it separate and do not add an `allow_copy_fallback` branch to the movie move
  routine just for this path.
- `src/avior_dedup/searchmove/mover.py` `ActivityMode.COPY` and
  `ActivityMode.DELETE`: only `ActivityMode.MOVE` is a move; copy/delete keep
  their existing branches.
- `src/avior_dedup/move_transcoded/state_archive.py`,
  `src/avior_dedup/server/atomic.py`, config writes, plan/undo writes, and
  `state_archive`: these move/rewrite state/config/plan files, not movies.
  Keep them on their existing atomic-write helpers.
- `DVBviewer_timer/src/avior_mediamanagement/maintenance.py::move_to_archive`
  and `DVBviewer_timer/tools/consolidate_series_dirs.py`: pool-maintenance and
  CLI batch renames, not the media-library move endpoint. Keep their existing
  behavior; do not route them through `move_recordings`.
- `searchmove/mover.py::find_related_files`: returns full paths and maintains
  a job-local directory cache; it remains a sibling-discovery helper, not a
  move routine (it already uses the shared `movie_metadata.suffixes` table).

If the requirement is later widened to literally every file rename/move,
the cleanup and add-rating paths need a separate design for their injected-FS
and rollback contracts; do not silently change their semantics in this pass.

## Approach

1. **Create the central move module**
   - Add `movie_nfo_lib/movie_metadata/moves.py` as the only movie move implementation.
   - Move the safe low-level primitives from `src/avior_dedup/move_transcoded/mover.py`:
     - `_size(path: str | os.PathLike[str]) -> int | None`
     - `safe_move_file(source, dest, log) -> tuple[bool, str]` with kinds
       `rename|copy|conflict|error`; keep the `os.path.lexists(dest)`
       no-overwrite check, size verification, `.partial-<rand>` copy fallback,
       source deletion only after verified copy, and rename-back restore after
       a committed rename size mismatch. Treat `_size(source) is None` as a
       pre-move error and `_size(dest) is None` as a verification error. Use
       the copy fallback only when `os.rename` reports a confirmed
       cross-device error (`EXDEV` or the corresponding Windows error);
       unrelated rename failures return `(False, "error")` without attempting a
       copy. After a post-copy size mismatch remove the unverified destination
       before returning `(False, "error")`; if removing the copied source fails,
       attempt to remove the new destination and return `(False, "error")`
       instead of reporting success.
     - `safe_move_dir(source, dest, log) -> tuple[bool, str]` with the same
       no-overwrite/rename/restore contract; cross-device directories return
       `(False, "error")` because no copy fallback is allowed for directories.
     - `find_related_files(path, directory_file_index=None) -> list[str]` using
       `ALL_SUFFIXES` and `strip_to_stem` from `movie_metadata.suffixes`; keep
       the existing directory cache and basename-list contract, skip directory
       entries and symlinks (`os.path.isfile(full) and not os.path.islink(full)`),
       and include the supplied filename when it is a regular file. Deduplicate
       by `casefold()` so a lowercase query on a case-insensitive filesystem
       cannot return the same on-disk file twice.
     - `AtomicMoveResult` and `move_set_atomic(...)` from `mover.py`; fix
       `move_set` return annotation to `tuple[int, int, int]` and add optional
       `copy_dir_permissions: Callable[[str, str], None] | None = None` to
       `move_set` and `move_set_atomic`. When creating a missing destination
       directory invoke the callback only when supplied; the library must not
       import `avior_dedup`.
   - Move the DVBviewer transaction/undo API from
     `DVBviewer_timer/src/avior_mediamanagement/media_moves.py` into the same
     module:
     - `MoveResult` with exactly `moved: tuple[dict[str, object], ...] = ()`,
       `skipped: tuple[dict[str, str], ...] = ()`, `errors: tuple[dict[str, str], ...] = ()`.
     - `list_directories(root: str | Path) -> list[str]` with the current
       first-level/non-symlink behavior.
     - `_inside(path: Path, root: Path) -> Path | None` using strict
       `resolve(strict=True)` and `relative_to(root)`; use it for all sources
       and targets.
     - `move_recordings(sources: Iterable[Path], target: Path, *, root: Path, log: Callable[[str], None] = _noop) -> MoveResult`:
       require an existing target directory under `root`; reject sources
       outside root, root itself, duplicate resolved sources, non-file/non-dir
       sources, source symlinks (check the supplied path before resolving it),
       top-level genre roots, target inside a directory source, source already
       in target, and any existing destination entry, including dangling
       symlinks checked with `lexists`, keeping the current DVBviewer skip
       reasons and `moved` entry shape (`path`, `target`, `files`, `kind`).
       For a recording discover siblings with
       `find_related_files` (shared suffix table), require the supplied
       recording to be present, build `entries = [source.parent / name for name
       in sorted(names)]`, and preflight every destination before any move; for
       a directory use `entries = [source]` and destination
       `destination / source.name`. Preflight validation is per move unit
       (recording or directory): one rejected source must not prevent another
       valid source in the same call from moving, preserving the current
       independent-source behavior. Move recording files with `safe_move_file`
       and directories with `safe_move_dir`; after preflight, a `conflict` or
       `error` result rolls back every already moved file with
       `safe_move_file` in reverse order, records rollback failures in `errors`,
       and records the primary failure as `errors` entry `{"path": str(source),
       "error": detail}` (using `kind` and the failing path in `detail`), then
       returns `MoveResult`; never use `shutil.move`.
     - `save_last_move(path: Path, result: MoveResult) -> None` unchanged JSON
       `{"moves": list(result.moved)}` with atomic `.tmp` + `replace`.
     - `undo_last_move(path: Path, *, root: Path, log: Callable[[str], None] = _noop) -> MoveResult`
       copying the DVBviewer validation/rollback structure, replacing every
       `shutil.move` with `safe_move_dir` for directory entries and
       `safe_move_file` for each recording sidecar; preserve manifest
       validation, error strings, rollback of partial restores, and manifest
       unlink on success; no fallback to `shutil.move`. A safe-move failure
       raises an error carrying `kind`, the source and target path into the
       existing rollback path so the manifest stays in place and the restored
       entries are moved back with the same safe primitives.
   - Keep existing log literals (`CONFLICT:`, `WOULD MOVE:`, `MOVE RENAME:`,
     `MOVE COPY:`, `VERIFY ERROR:`, `RECLASSIFY SET ...`); use an optional
     no-op log callback for DVBviewer calls.
   - Update `movie_nfo_lib/AGENTS.md` and `movie_metadata/__init__.py` module
     documentation to name `moves.py` as the only movie move implementation.

2. **Switch `move_transcoded` to the library routine**
   - Delete `src/avior_dedup/move_transcoded/mover.py`; it must contain no
     move implementation after this step.
   - In `src/avior_dedup/move_transcoded/transfer.py`, replace
     `from .mover import move_set` with
     `from movie_metadata.moves import move_set`; import
     `copy_dir_permissions` from `avior_dedup.permissions` and pass it as
     `copy_dir_permissions=copy_dir_permissions` to the `move_set(...)` call in
     `apply_plan` (the call currently around line 788).
   - In `src/avior_dedup/move_transcoded/reclassify.py`, replace
     `from .mover import move_set_atomic, safe_move_dir` with imports from
     `movie_metadata.moves`; import `copy_dir_permissions` and pass it to every
     `move_set_atomic(...)` call (the set-move, rollback, approved-plan, and
     undo calls).
   - Update `tests/test_move_transcoded_mover.py` to import
     `find_related_files`, `move_set`, `move_set_atomic`, `safe_move_file`,
     `strip_to_stem` from `movie_metadata.moves`/`movie_metadata.suffixes` and
     retarget patches from `avior_dedup.move_transcoded.mover.*` to
     `movie_metadata.moves.*` (`os.listdir`, `os.rename`, `shutil.copy2`,
     `_size`, `safe_move_file`).
   - Update `tests/test_sibling_sets.py` to import the central
     `find_related_files`/`strip_to_stem` from `movie_metadata.moves` and keep
     its cross-module sibling checks.

3. **Switch `searchmove` MOVE to the library primitive**
   - In `src/avior_dedup/searchmove/mover.py`, import `safe_move_file` from
     `movie_metadata.moves`.
   - Keep `ActivityMode.COPY` (`shutil.copy2`) and `ActivityMode.DELETE`
     unchanged. Replace the `ActivityMode.MOVE` branch's `shutil.move(src, dst)`
     with:
     - call `moved_ok, kind = safe_move_file(src, dst, log_fn)`;
     - on success (`moved_ok` true): update `_cache_remove_file`/`_cache_add_file`,
       log `f"{src}\t{dst}\tmoved"`, return `MoveRecord(src=src, dst=dst,
       status="moved")`;
     - on `kind == "conflict"`: log
       `f"{src}\t{dst}\tDestination already exists"` and return status
       `"already exists"`;
     - on `kind == "error"`: preserve the existing distinction: if the source
       does not exist, log `f"{src}\t{dst}\tsource not found"` and return
       `"error: source not found"`; if the destination parent directory is
       missing, log `f"{src}\t{dst}\terror: destination directory missing"` and
       return `"error: destination directory missing"`; otherwise log
       `f"{src}\t{dst}\t{kind}"` and return `f"error: {kind}"`.
   - Preserve the existing lexists pre-check before the action so overwrite
     protection and existing tests remain intact; the central routine remains
     the authoritative second check against races.
   - Keep `find_related_files` in this module; it is not a move primitive.

4. **Switch `dedup` file moves to the library primitive**
   - In `src/avior_dedup/dedup/planner.py`, replace the `shutil.move`
     call in `execute_move_plan` with `safe_move_file` imported from
     `movie_metadata.moves`; remove the now-unused `shutil` import if no other
     reference remains.
   - Before any permission copying or destination access, establish
     `src_to_move = file_path` and complete the existing case-insensitive
     source resolution. The resolved path must be used for
     `copy_dir_permissions`, the existence check, size adjustment, and the
     actual move. This fixes the current ordering bug in which `src_to_move`
     is read before initialization and can retain a previous iteration's path.
   - Keep the existing destination-directory creation
     (`os.makedirs`, `ensure_output_permissions`, `copy_dir_permissions`) and
     case-insensitive source resolution before the move.
   - Map the central result to existing dedup behavior:
     - `moved_ok` true: call `ensure_output_permissions(dst, is_dir=False)`;
     - `kind == "conflict"`: log
       `f"[SKIP_EXISTS]\t{move.group_name}\t{dst}"` and increment
       `action_counter["SKIP_EXISTS"]`;
     - otherwise (`error`): log
       `f"[ERROR_MOVE]\t{move.group_name}\t{src_to_move}\t{dst}\t{kind}"`
       and increment `action_counter["ERROR_MOVE"]`.
   - Do not replace dedup's dry-run/plan accounting or its `ensure_output_permissions`
     calls.

5. **Switch `DVBviewer_timer` to the shared routine**
   - Delete `src/avior_mediamanagement/media_moves.py`; replace its import in
     `src/avior_mediamanagement/app.py` (the import line currently near line 353)
     with `from movie_metadata.moves import list_directories, move_recordings, save_last_move, undo_last_move`.
     No other app callsites change.
   - Update `tests/test_media_moves.py` to import the four functions from
     `movie_metadata.moves` instead of `avior_mediamanagement.media_moves`. In
     `test_undo_rolls_back_files_if_a_sidecar_restore_fails`, replace the
     `media_moves.shutil.move` monkeypatch with a wrapper around
     `movie_metadata.moves.safe_move_file` that returns `(False, "error")` for
     the sidecar restore path; keep the same assertions that the complete move
     is rolled back and the manifest remains.
   - Update `DVBviewer_timer/pyproject.toml` dependency
     `"movie-metadata @ git+https://github.com/bmaeofu/movie_nfo_lib.git@v1.3.0"`.
     Do not add a local `avior_dedup` dependency for moves. Leave
     `maintenance.py::move_to_archive` and `tools/consolidate_series_dirs.py`
     unchanged.

6. **Tests for central behavior and migrations**
   - Add `movie_nfo_lib/tests/test_moves.py` covering:
     - central conflict leaves both files untouched;
     - same-filesystem move is a single rename (patch `movie_metadata.moves.shutil.copy2`
       to fail if called);
     - a non-cross-device rename error does not trigger `shutil.copy2`;
     - an unavailable source or destination size is never reported as a
       successful move;
     - rename size mismatch restores source;
     - copy fallback verifies and removes source; source-removal failure is
       reported as an error and leaves no claimed move;
     - `find_related_files` ignores symlinks and directories and includes only
       regular sibling files;
     - `move_set` moves all existing siblings and returns
       `(moved, conflicts, errors)`;
     - `move_set_atomic` rolls back on a mid-set failure;
     - missing destination directory/error leaves source intact;
     - DVBviewer-compatible `move_recordings`: root containment, genre-root
       refusal, recording plus sidecars, directory move, destination conflict
       skips, rollback of a partial recording set, source and dangling
       destination symlinks, and independent partial-success batch semantics;
     - DVBviewer-compatible undo roundtrip, refusal when a source was recreated,
       and rollback when a sidecar restore fails.
   - Keep the migrated `DVBviewer_timer/tests/test_media_moves.py` and the
     existing `tests/test_auth.py` media-move endpoint tests passing.
   - Add `tests/test_dedup_move_plan.py` (or an equivalent focused test in the
     existing dedup test file) that calls `execute_move_plan` with a
     `MoveAction(dst_root=str(dest), action="DUPLICATE", group_name="A")`:
     source file moves to `dest/.../A.mkv`; an existing destination produces
     `[SKIP_EXISTS]` and `action_counter["SKIP_EXISTS"] == 1`. Also cover a
     differently cased source and assert that `copy_dir_permissions` receives
     the resolved parent from the current iteration.
   - Extend `tests/test_searchmove_mover.py` with an explicit successful
     `ActivityMode.MOVE` case and retain the existing missing-source,
     missing-destination-directory, and no-overwrite cases.
   - Keep existing `test_move_transcoded_mover.py`, `test_move_transcoded_transfer.py`,
     `test_move_transcoded_reclassify.py`, and sibling tests passing with their
     import/patch paths updated. No behavior changes to cleanup, state archive,
     config writes, or `add_rating` filename cleanup are allowed.

7. **Release/pin the shared library**
   - Bump `movie_metadata.__version__` from `1.2.9` to `1.3.0`; tag the library
     commit `v1.3.0` after all library tests pass.
   - Update `avior-dedup` pins in `Dockerfile` (`ARG MOVIE_NFO_LIB_REF=v1.3.0`),
     `pyproject.toml` (`tag = "v1.3.0"`), `uv.lock` (`version = "1.3.0"` and
     git source tag plus the tag commit hash), and `README.md` image default.
   - Update `DVBviewer_timer/pyproject.toml` movie-metadata dependency to
     `v1.3.0`; keep its existing `avior-dedup` pin unless the move-specific
     dependency requires a separate bump.
   - Do not manually duplicate the automated consumer ref-bump PRs. After the
     library tag is pushed, `.github/workflows/release-library-ref-bumps.yml`
     opens the consumer version PRs. Implement source migrations in normal
     feature PRs, then use or supersede the generated pin PRs as appropriate.
     Commit and push each feature/release change once according to the owning
     repository's workflow.

## Critical files & anchors

- `movie_nfo_lib/movie_metadata/moves.py` — new single movie move module;
  combined low-level primitives, DVBviewer `MoveResult`/`move_recordings`,
  `save_last_move`/`undo_last_move`, and optional permissions callback boundary.
- `DVBviewer_timer/src/avior_mediamanagement/media_moves.py` — existing
  transaction/root/undo template to move into the library and delete; preserve
  its public semantics and manifest format.
- `src/avior_dedup/move_transcoded/mover.py` — existing safe low-level
  implementation to move into the library and delete; its exact log literals
  and safety behavior are the contract.
- `src/avior_dedup/move_transcoded/transfer.py` / `reclassify.py`,
  `DVBviewer_timer/src/avior_mediamanagement/app.py` — import/callsite updates.
- `src/avior_dedup/move_transcoded/cleanup.py`,
  `src/avior_dedup/add_rating/scanner.py`, DVBviewer maintenance/consolidate —
  deliberately not migrated; their injected-FS/rename contracts are the
  documented exceptions.

## Verification

Run from the repository roots on Windows:

```powershell
cd C:\repos\movie_nfo_lib
C:\repos\avior-dedup\.venv\Scripts\python.exe -m pytest -q
```

Expected: all library tests pass, including `tests/test_moves.py` and
`tests/test_suffixes.py`.

```powershell
cd C:\repos\DVBviewer_timer
$env:PYTHONPATH = "..\movie_nfo_lib;$env:PYTHONPATH"
.venv\Scripts\python.exe -m pytest tests/test_media_moves.py tests/test_auth.py -q
```

Expected: all migrated DVBviewer media-move and undo tests pass, including
root containment, recording/sidecar moves, directory moves, and undo rollback.

```powershell
cd C:\repos\avior-dedup
$env:PYTHONPATH = "..\movie_nfo_lib;$env:PYTHONPATH"
.venv\Scripts\python.exe -m pytest tests/test_move_transcoded_mover.py tests/test_move_transcoded_transfer.py tests/test_move_transcoded_reclassify.py tests/test_searchmove.py tests/test_searchmove_mover.py tests/test_sibling_sets.py tests/test_scanner_strict_options.py -q
```

Expected: all targeted tests pass. Then run the full `.venv\Scripts\python.exe
-m pytest -q` expected to remain green.

Behavioral checks required after the last edit:

- Conflict: two existing files at source/destination remain byte-identical after
  `safe_move_file`; result is `(False, "conflict")`.
- Same-device move: `safe_move_file` returns `(True, "rename")` and never calls
  `shutil.copy2`.
- Non-cross-device rename failure: `safe_move_file` returns
  `(False, "error")` without calling `shutil.copy2`.
- Searchmove MOVE: destination exists → `MoveRecord.status == "already exists"`,
  source remains; destination free → source removed and status `"moved"`.
- Dedup `execute_move_plan`: free destination moves the file; occupied destination
  logs `[SKIP_EXISTS]` and increments `SKIP_EXISTS`; a case-resolved source
  supplies its actual parent to the permission callback.
- `move_transcoded/reclassify`: sibling-set moves still roll back on a mid-set
  failure and create destination directories with the supplied permission
  callback.
- DVBviewer `move_recordings`: a recording plus `.nfo`/`.txt` sidecars moves
  together under a root-protected target; a genre root is skipped; a target
  conflict leaves the source intact; undo restores every sidecar and refuses
  when a source was recreated.
- DVBviewer `undo_last_move`: a simulated sidecar restore failure rolls back
  the restored movie and leaves the manifest in place.

Optional verification: `npm --prefix frontend run build` is unaffected because no
frontend files change, but may be run as a smoke check.

## Assumptions & contingencies

- The central library must remain independent of `avior_dedup`; therefore
  directory permission copying is passed as an optional callback rather than
  importing `avior_dedup.permissions`.
- `cleanup.py`'s injected-FS merge/collapse and `add_rating`'s in-place
  filename cleanup are explicitly outside this move-routine migration unless
  the user later requests a separate central rename/entry-move API; do not
  alter their safety/accounting contracts as a side effect.
- A copy fallback requires a confirmed cross-device rename error. Destination
  conflict checks use `lexists`, so dangling symlinks are not overwritten.
- If a caller or test imports `avior_dedup.move_transcoded.mover` after the
  migration, replace that import with `movie_metadata.moves`; do not leave a
  compatibility re-export module, because the requirement is one implementation.
