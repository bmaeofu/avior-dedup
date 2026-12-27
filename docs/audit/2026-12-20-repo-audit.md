# Repo audit — findings and fix status (2026-12-20)

A three-agent read-only audit of `avior-dedup` found one blocker, a set of
major backend bugs, frontend state bugs, and documentation/config drift. This
report records every confirmed finding and its fix status after the
remediation pass. Verification: full Python suite
(`.venv/Scripts/python.exe -m pytest -q`, 649 tests green), frontend build
(`npm --prefix frontend run build`, vue-tsc + vite), `docker compose config`,
 and browser inspection of the affected UI flows.

**Update 2026-12-27:** The OpenCode Go auto-catalog fallback and its bundled
defaults were removed because the app cannot call OpenCode Go directly without
a proxy. The paid Move Transcoded chat fallback now requires explicit
`LLM_CHAT_PAID_BASE_URL`, `LLM_CHAT_PAID_MODEL` and `LLM_CHAT_PAID_API_KEY`;
the `auto` sentinel no longer exists.

## Backend

| # | Finding | Status | Fix / verification |
|---|---|---|---|
| B1 | **Blocker** — `safe_move_file` could leave a moved file unverified with the source gone: after a committed `os.rename`, a size mismatch only logged `VERIFY ERROR`. | Fixed | A mismatch now renames the file back to the source; if the restore fails, a `CRITICAL` log marks the file as left at the destination and the move counts as failed. Same-filesystem moves stay a single `os.rename` (regression test patches `shutil.copy2` to raise). `tests/test_move_transcoded_mover.py` |
| B2 | `cleanup.py` accounting: skipped/conflicted entries were counted as `errors`, and the final check subtracted `errors` a second time — false `VERIFY ERROR` lines, and genuine per-entry failures indistinguishable from skips. | Fixed | Separate counters (`skipped_existing`, `conflicts`, `rename_errors`); accounting uses only the per-entry counters. Skips no longer fail the CLI (exit code now also considers `rename_errors`). Undo lines are appended the moment a rename commits, so a later size mismatch cannot lose the undo record. `tests/test_move_transcoded_cleanup.py` |
| B3 | `apply_plan` wrote the plan reset before the undo log (a crash between the two lost the undo record while the plan was already consumed), and both writes were non-atomic. | Fixed | Undo is written (and the previous log archived) before the plan reset; both go through a temp file + `os.replace`. `tests/test_move_transcoded_transfer.py::TestApplyPlanAtomicity` |
| B4 | `add_rating` scanner: `clean_nfo_filenames` adopted the cleaned NFO name even when the rename failed (processing a nonexistent file), left sets half-renamed; `remove_orphan_md` probed video existence case-sensitively and deleted the very `.nfo` being processed. | Fixed | Renames are pre-checked and rolled back on failure — the cleaned name is adopted only after the whole set moved; the orphan probe uses one case-insensitive directory listing and never touches the current `.nfo`. `.mp2` is audio (like `.ac3`), not a recording/video container. `tests/test_add_rating_scanner.py` |
| B5 | `scraper/cli.py` exited 1 whenever a completed scan created/updated zero NFOs; the server compensated with a `SUMMARY:`-line heuristic. | Fixed | Exit 0 on every completed scan; only exceptions/API-limit aborts exit non-zero. `scraper_routes` trusts the exit code. `tests/test_scraper_cli.py` |
| B6 | `searchmove`: `execute_file_action` could overwrite an existing destination when the directory cache was stale (POSIX `rename` clobbers silently); the internal `_Cancelled` exception reached the server's generic handler and was recorded as `failed`; the results-file handle leaked on cancellation. | Fixed | One authoritative `os.path.lexists` conflict check before every copy/move; the runner raises the public `SearchMoveCancelled`, which the route maps to `JobCancelled` (recorded as `cancelled`); the results file closes in a `finally` on every exit path. `tests/test_searchmove_mover.py`, `tests/test_searchmove.py` |
| B7 | `server/history.py` re-ran the schema DDL on every connection (every log append) and had no lock-wait budget; a failed log append could mark a healthy subprocess run as failed. | Fixed | Schema runs once (startup or first use); `PRAGMA busy_timeout=5000` and persistent WAL; log appends in all three route modules can no longer fail a run. `tests/test_server_history.py` (concurrent appends, WAL) |
| B8 | `server.py`/`scraper_routes.py` wrote YAML configs non-atomically with no validation; the SPA fallback served `index.html` for unmatched `/api/` paths and did not contain path traversal. | Fixed | Shared atomic write helper (`server/atomic.py`), `put_config` rejects non-mapping/list content (422), genre/ignored-dir/source-dir writes atomic; the SPA fallback resolves and contains paths inside the frontend dist and returns a real 404 for `/api/*`. `tests/test_server_config_safety.py` |
| B9 | `state_archive.py` archived EVERY loose file in the state dir (an operator's file would be swept away), pruned ANY directory beyond the ten newest (foreign dirs deleted), and archive collisions were only timestamp-unique. | Fixed | Only known state filenames (plus their numbered variants and reclassify error logs) are archived; retention prunes only `YYYY-MM-DD` directories; destinations are collision-free (`name-HHMMSS`, then `__N`). `tests/test_move_transcoded_state_archive.py` |
| B10 | `move_transcoded/config.py` dataclass defaults contradicted `default_config.yaml` (`genres.dok` still `DokHD\DokHD5`, `organize_dirs` without `DokHD`, `pool_min_occurrences` 2, `dok` still flat, no `serien` EPG rule key, empty series overrides). | Fixed | Defaults now mirror the bundled YAML; a parity test loads the YAML and compares the fields, including the EPG rule key set. Tests pinning the old defaults were updated to the new routing. `tests/test_move_transcoded_config.py` |
| B11 | `compose.yaml` did not forward the documented `AVIOR_DEDUP_CONFIG_DIR`, `AVIOR_DEDUP_MOVE_TRANSCODED_CONFIG` and `AVIOR_DEDUP_PORT`. | Fixed | Forwarded with safe defaults; parity tests also assert every compose env var is documented in the README Docker table. `tests/test_compose_env.py` |
| B12 | `llm_genre.py` sent the compose default sentinel `auto` as the model id when the Go catalog was unreachable. | Fixed, then superseded 2026-12-27 | The intermediate fix treated `auto`/empty values as unset and used bundled Go defaults. The Go auto-catalog branch and defaults were subsequently removed; paid fallback now requires explicit `LLM_CHAT_PAID_BASE_URL`, `LLM_CHAT_PAID_MODEL` and `LLM_CHAT_PAID_API_KEY`. `tests/test_move_transcoded_llm_genre.py` |
| B13 | `reclassify.py` moved directories with a raw `os.rename` (TOCTOU against the lexists pre-check; POSIX rename silently replaces an empty destination dir). | Fixed | New `safe_move_dir` (same contract as `safe_move_file`, single atomic rename, verify + restore) used by the apply and undo paths. `tests/test_move_transcoded_reclassify.py::DirectoryMoveTests` |
| B14 | Sibling-suffix tables existed in three divergent copies (scanner's lacked the subtitle sidecars), plus a fourth YAML copy for dedup. | Fixed | The single canonical definition now lives in the shared library: `movie_metadata.suffixes` (`ALL_SUFFIXES`, `VIDEO_SUFFIXES`, `STRIP_EXTENSIONS`, `match_suffix`, `strip_to_stem`). All consumers import it; the old `avior_dedup/sibling_sets.py`, `dedup/suffix.py` and `config/suffixes.yaml` were removed. `tests/test_sibling_sets.py`, `movie_nfo_lib/tests/test_suffixes.py` |
| B15 | Three copies of the subprocess runner/WebSocket stream in the route modules. | Fixed | Shared `SubprocessRunManager` + `stream_run_websocket` (`server/subprocess_manager.py`), parameterized by argv/env/cwd/summary; endpoint behavior unchanged. `tests/test_subprocess_manager.py` + the three route suites |

## Frontend

| # | Finding | Status | Fix |
|---|---|---|---|
| F1 | Three copies of `readJson`/`errorMessage`/`streamRun` in the CLI composables. | Fixed | Shared `frontend/src/lib/api.ts`; `useAddRating`/`useScraper`/`useMoveTranscoded` consume it. |
| F2 | `useSearchMoveJob` never caught `start()` errors, polled every 250 ms unconditionally, leaked the WebSocket and never cleared the stored job id on terminal states. | Fixed | `start()` failures set `state='failed'`; WebSocket is primary with a reconnect+poll fallback; `onUnmounted` closes socket and timers; terminal states clear the sessionStorage id. |
| F3 | `useJob.ts` stayed `running` forever on a WebSocket error; a completed job without a result rendered nothing. | Fixed | `ws.onerror` transitions to `failed` while running; `JobView` renders a fallback card for completed-without-result. |
| F4 | Dependent checkboxes kept their value when the prerequisite was unchecked (`discard_groups_with_distinct_episodes`, `preserve_dirs`) and were submitted disabled-but-checked. | Fixed | Watchers reset the dependent option when the prerequisite is unchecked. |
| F5 | `MoveTranscodedConfigEditor` never resynced when the parent reloaded `props.data`, had no cancel, and a mode switch silently discarded unsaved edits. | Fixed | Form resyncs on `props.data` change, a serialized dirty check drives `Verwerfen` and a parent-side confirm before switching Structured/YAML with unsaved edits. |
| F6 | `MoveTranscodedPlanView` reloads silently discarded textarea edits; save/copy actions could overlap; `copySelectedPlanLines` dropped the final selected line (`slice(start, end)`). | Fixed | Dirty tracking + confirm before both reload paths; a shared busy state guards all mutating actions; `slice(startLine, endLine + 1)` includes the last line. |
| F7 | `AddRatingForm`/`ScraperForm` flashed `submitting` around a synchronous emit (never reflecting the async start) and swallowed `savePath` errors. | Fixed | The parent views hold a `starting` state passed as prop — the button stays busy until the async start resolves; save failures surface (duplicates as info, real errors as errors). |
| F8 | `SearchMoveProgress` percent could misbehave (no clamp, zero denominator after a resume). | Fixed | Percent computed from files scanned with a zero-denominator fallback and clamped to 0–100 in every phase. Note: the audit's premise that `files_scanned / dirs_total` compares against directories does not hold — the searchmove searching phase reports the FILE total in `dirs_total` (legacy field name, verified in `runner.py` and the CLI's own progress printer); the clamp and fallback were still added. |
| F9 | Run lists polled every 5 s forever, allowed overlapping loads and showed no loading state on manual refresh. | Fixed | Shared `useRunHistoryList` composable: polls only while a run is active, guards overlapping loads, manual refresh sets `loading`. |
| F10 | `MoveTranscodedAuditView` section saves submitted ALL selected rows (one section's save could clobber other sections' approvals); sort headers were not real buttons; no per-section clear. | Fixed | Section saves preserve other sections' stored approvals and apply only the section's current selection; sortable headers are real `<button>`s with `aria-sort`; "Auswahl aufheben" per section. |
| F11 | `MoveTranscodedDuplicatesView` applied the `only` filter only to merge actions, and reloads kept stale group targets. | Fixed | The filter narrows merge AND collapse runs; reloads drop vanished groups and adopt the fresh proposals. |
| F12 | App shell: no 404 route, `lang="en"` in `index.html`, module tabs were `@click`-push instead of links, an invalid stored theme mode was applied unchecked, icon-only buttons had no accessible name. | Fixed | 404 catch-all route (`NotFoundView`), `lang="de"`, tabs are real router links (longest-prefix active logic kept), stored theme validated against the known modes, aria-labels on every icon-only button (nav, theme, list remove/add/edit, priority up/down, expression remove). |
| F13 | Config editors turned numbers/booleans into strings on edit; the Save button showed the LOAD spinner; ListEditor edits could create duplicates and the edit gesture (double-click) was undiscoverable. | Fixed | Scalar edits round-trip in their original type; `useConfig` exposes a separate `saving` state used by ConfigEditor and TemplateEditor; commit edits never create duplicates; a pencil button makes editing visible. |

## Config and documentation

| # | Finding | Status | Fix |
|---|---|---|---|
| D1 | `README.md` and `AGENTS.md` carried the origin repos' documentation verbatim (setup instructions, ports and deploy flows of the former standalone apps). | Fixed | The origin sections moved to `docs/archive/origin/` (10 files, each with a superseded banner); the main docs keep one-line pointers; `AGENTS.md` now describes only the integrated app. |
| D2 | Stale runtime-tolerance label (`Minus-Toleranz 15–60 min`) and a contradicting excluded-genres comment in `llm_genre.py`. | Fixed | Label now reads `Aufnahme > 15 bis 60 min` (in the archived scraper rules, where the text lives after D1); the `GENRE_MEANINGS` comment matches the code (excluded genres ARE offered so the log shows the true content; they are never moved). |
| D3 | `docs/integration-gaps.md` predated the remediation. | Fixed | Update section added referencing this report. |
| D4 | Parity tests missing: bundled YAML vs `Config()`, compose env vs README, form defaults vs CLI defaults. | Fixed | `tests/test_move_transcoded_config.py`, `tests/test_compose_env.py`, `tests/test_scraper_cli.py`. |

## Deliberate extras in the touched code paths

- `remove_orphan_md` probes only real video containers (`.mkv`, `.ts`, `.mpg`,
  `.mp4`); `.mp2` is audio like `.ac3` and is not treated as a recording.
- A missing organize root (e.g. `DokHD` after the new default) is visible as a
  run error instead of silently skipping — tests create all roots.
- `useRunHistoryList` replaces the three copy-pasted run-list scripts.
- Found during the UI smoke: an unset `AVIOR_DEDUP_FRONTEND_DIST` resolved to
  `Path("")` (the process CWD), so the SPA was served from the wrong directory
  with a 500 on every page — an empty env value now falls back to the repo's
  built `frontend/dist` (`server.py`).
