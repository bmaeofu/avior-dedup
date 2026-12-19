# GUI approval and safe execution of reclassification results

## Context

`--reclassify-audit` writes `reclassify_report.md` / `.csv` with proposed
corrections, uncertain cases and mixed directories. The operator must review
those results before anything moves. The approved design for the audit itself
explicitly excluded a UI and any move path; this spec adds the review, approval
and execution path. All execution must stay inside the container so moves run
directly on shfs, not over SMB from Windows.

## Goals

- Show audit results in the GUI, separated by confidence and scope.
- Let the operator approve rows individually; allow bulk approval only for
  unambiguous directories.
- Execute only approved moves, using the existing safe mover and undo.
- Provide live log and run history for both audit and apply jobs.

## Non-goals

- No automatic approval and no move triggered by the audit itself.
- No changes to the media pool from the Windows/SMB side.
- No new generic job framework; reuse the existing module runner.
- No changes to the deterministic classification rules.

## Approved decisions

1. Mixed directories produce one row per representative movie (with its
   sibling set) so single files can be approved.
2. Three GUI areas: unambiguous directories, mixed files, review list. Each
   area has its own "Alle freigeben", "Sichtbare markieren" and "Freigaben
   speichern" controls; the saved approval file remains shared.
3. Three job kinds: `reclassify_audit`, `reclassify_apply` and
   `reclassify_retry`.
4. `reclassify_apply` builds its own plan and moves each sibling set atomically
   with a separate undo file.
5. CLI apply is a dry run unless `--apply` is passed; the GUI button passes it
   after a confirmation dialog.

## Data model

`reclassify.py` gains:

- `Row.id`: stable SHA-256 prefix of `directory + source_path + target`.
- `Row.scope`: `directory` for unambiguous directory rows, `file` for sample
  rows of mixed directories.
- `Row.source_path`: directory path for `directory` rows, video path for
  `file` rows.
- `reclassify_report.json`: structured rows with all fields above plus the
  summary counters and generation time. Markdown and CSV stay, with the two
  new columns added to CSV.

Approval file `/state/reclassify_approved.json`:

```json
{
  "generated": "2026-12-19T…",
  "report_generated": "2026-12-19T…",
  "rows": [
    {"id": "…", "source_path": "/media/tv/KrimiHD/Foo",
     "target": "/media/tv/SerienHD", "genre": "serien",
     "scope": "directory", "reason": "…"}
  ]
}
```

It is written atomically by the server, and it records the report timestamp so
the GUI can warn when the report has changed since approval.

## Backend

- `src/avior_dedup/server/movetranscoded_routes.py`:
  - `GET /api/movetranscoded/reclassify-report` → structured JSON report plus
    approval state and timestamps.
  - `PUT /api/movetranscoded/reclassify-approval` → validate and atomically
    store the approved rows; unknown ids are rejected. Only rows present in
    the current report may be approved.
  - `GET /api/movetranscoded/reclassify-undo` → list undo archives of
    `reclassify_undo.txt`, using the existing undo-history helper.
  - `KINDS` gains `reclassify_audit` and `reclassify_apply`.
  - `_job_flags`: `reclassify_audit` → `--reclassify-audit`;
    `reclassify_apply` → `--reclassify-apply`, `--apply`.
- `src/avior_dedup/move_transcoded/cli.py`: add `--reclassify-apply` as a new
  action, mutually exclusive with scan/undo/audit/merge/collapse/single-movie
  actions but combinable with the existing `--apply` modifier. Without
  `--apply` it writes and logs the plan as a dry run; with `--apply` it
  executes.
- `src/avior_dedup/move_transcoded/reclassify.py`: add
  `build_approved_plan(cfg, approval_path, plan_path, log)` → validate each
  approved row, resolve target directories from `Config`, and emit
  `<source_path>|<target_dir>` lines. Missing sources and paths outside
  `media_root` are logged and skipped, never guessed.
- Because `apply_plan()` operates on a video's sibling set, `reclassify.py`
  implements its own apply for this plan. Directory rows move the whole
  directory with a no-overwrite `os.rename` when the target is absent. If the
  target directory already exists, each sibling set is merged into it with
  `move_set_atomic()`; a real filename conflict rolls back **all** sets of
  that directory, so it is never left half-moved. File rows use
  `move_set_atomic()` directly. A set counts as moved only when all its files
  arrived. Both write `<data_dir>/reclassify_undo.txt` with scope-tagged undo
  lines (merged directories get one file-scope line per episode); undo also
  uses `move_set_atomic()` and is reversed with `--reclassify-undo`.

## Safety rules

- A row is executable only if it was explicitly approved and its id still
  matches the current report.
- Target must be one of `cfg.organize_dirs`, or the configured source
  directory for `filme`. `..` segments and paths outside `media_root` are
  rejected.
- Bulk approval is available per section; mixed and review rows can also be
  selected individually or in bulk. All selections are saved together in the
  shared approval file.
- `safe_move_file()` guarantees no overwrite; every successful set is recorded
  in `reclassify_undo.txt`. Failed sets are never recorded there.
- Every apply run has a unique id (server history id via
  `AVIOR_DEDUP_RUN_ID`, otherwise timestamp + PID). Errors go into
  `/state/reclassify_errors_run_<id>_<datetime>.log` with a datetime and run-id
  header, a reason per failed set, and a `# retry=<source>|<target>` line.
  `--reclassify-retry <id>` re-runs exactly those lines; the GUI lists the logs
  and offers "Erneut ausführen" as a `reclassify_retry` job.
- One active module job at a time (existing 409 lock).

## Frontend

- New view `MoveTranscodedAuditView.vue`, route `/movetranscoded/audit`,
  nav item "Audit" in `frontend/src/moduleNav.ts`.
- Three data tables: "Eindeutige Ordner", "Gemischte Verzeichnisse",
  "Prüfliste". Columns: current path/root, proposed target, genre, reason,
  evidence/scope, checkbox. One shared text search and two dropdown filters
  ("Aktuell", "Ziel") apply to all three tables.
- Every data column is sortable by clicking its header; the active column and
  direction are visible in the header, and each table keeps its own sort
  state. Missing values sort last; text compares case-insensitively.
- Buttons: "Audit starten", "Freigaben speichern" and
  "Freigegebene Moves ausführen" (confirmation dialog). Each of the three
  tables additionally has "Alle freigeben", "Sichtbare markieren" (respecting
  the active filters) and "Freigaben speichern".
- Error-log list with run id, datetime and retry count; "Anzeigen" shows the
  log, "Erneut ausführen" starts a retry job for that run.
- Starting a job navigates to `/movetranscoded/runs/:id` for the existing live
  log; after apply, the audit page shows the run result and undo location.
- `useMoveTranscoded.ts` gains report/approval/undo calls; `types.ts` gains
  the report row and approval types plus the two new job kinds.

## Verification

- `tests/test_move_transcoded_reclassify.py`: JSON report with stable ids,
  scope and mixed sample rows, CSV columns.
- New `tests/test_move_transcoded_apply_approval.py`: approval validation,
  path guards, plan generation and `apply_plan()` execution with a temporary
  file tree (no real media).
- `tests/test_movetranscoded_routes.py`: new endpoints, job flags, rejection
  of unknown approval ids, 409 while another job runs.
- `pytest -q` and `npm run build` must pass. Spot-check an apply dry run in the
  container before the first live move.

## Risks and mitigations

- **Stale approvals**: report timestamp is stored with the approval; the GUI
  warns and requires re-approval when the report changed.
- **Mixed data**: no bulk approval for file rows; one wrong checkbox moves at
  most one sibling set.
- **Overwrites/conflicts**: the existing safe mover reports conflicts and
  leaves sources untouched; errors are counted in the run summary.
- **Long apply**: runs as a module job with live log and undo; cancellation
  follows the existing runner path.
