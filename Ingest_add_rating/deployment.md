# Integration order — code merge into avior-dedup

Hand this file to the implementing agent together with
`add_rating_ui_reference.md`. It replaces the earlier container-level plan
(two apps behind an nginx subpath). **There is one service, one image, one
history database.**

## 0. Target state

| Item | Value |
|---|---|
| Service | `avior-dedup` (existing), image rebuilt |
| Port | container `8642` → host `10011` (unchanged) |
| Volumes | `/mnt/user/media:/media`, `/mnt/user/recording_pool:/mnt/user/recording_pool`, `/mnt/user/appdata/avior-dedup:/config` |
| Network | external `local` (unchanged) |
| User | `USER 99:100` from the Dockerfile; `process.umask(0)` equivalent kept |
| Timezone | `TZ=Europe/Berlin` |
| UI | Vue views inside the existing shell, no separate base path |
| History | `runs` (`module='add_rating'`) + `run_log` in `/config/run_history.sqlite` |

Required environment: `TMDB_API_KEY`, `OMDB_API_KEY`, `OLLAMA_BASE_URL`,
`OLLAMA_MODEL`, optional `OLLAMA_MODEL_FALLBACK`, `OLLAMA_REASONING_EFFORT`,
`OLLAMA_NUM_CTX`. Build args: `GIT_TOKEN`, `MOVIE_NFO_LIB_REF`.

## 1. Hard constraints

- `movie_metadata` stays an external, pinned dependency (`v1.0.80`). Import it;
  never copy extraction, scoring, API, LLM or XML logic into avior-dedup.
- Behavior parity: identical flags, defaults, destructive-flag handling, output
  routing and retry numbering. The reference §5 lists the invariants.
- Settled decisions: history in `runs`/`run_log`; UI embedded; legacy
  `--create-missing-nfo` deleted; media/output routing unchanged; global log to
  `<config_dir>/addrating_<run_id>.log`.

## 2. Steps

1. **Dependencies.** Declare `movie-metadata` in `pyproject.toml` with the same
   pinned tag the Dockerfile uses, and bump the Dockerfile's stale `v1.0.9` pin.
   One pin, one place to change.
2. **Pipeline package.** Port `src/{cli,config,scanner,processing,ratings,plot,rescrape,helpers}.py`
   to `src/avior_dedup/add_rating/`. Keep the pydantic `AddRatingConfig` and its
   `to_run_config()` boundary; keep library imports unchanged.
3. **Delete the creation path.** Remove `--create-missing-nfo`,
   `--create-missing-nfo-skip-series`, their config fields and
   `create_missing_nfo_from_mkv()` with its scanner branches. Leave the
   library's `RunConfig` fields alone.
4. **Runner.** Spawn the CLI with the identical argument list, `cwd` = the
   package root so `python -m …` resolves; capture stdout/stderr line by line;
   never render `__STATUS__<status>` lines as log text; enforce one add-rating
   job at a time; write `--log-file <config_dir>/addrating_<run_id>.log`.
5. **History.** Insert a `runs` row with `module='add_rating'` and
   `params={source_dir, output_file, log_file, flags}`; add a shared
   `run_log(run_id, line, created_at)` table; finish the run with status and
   summary. Reuse `/api/history` and its rerun path. Retry creates a new run and
   uses the next free `rating_output[_NNN].txt` in the source directory.
6. **API.** Add module-specific routes (do not reuse `/api/jobs` or
   `/api/ws/jobs/{id}`): start run, list, detail, cancel, stream progress over
   the existing WebSocket pattern, results lines, source-directory suggestions,
   and the LLM/build info for the header.
7. **UI.** Embed the views in the existing job shell: config form with the flag
   set from the reference §4, run list, job detail (status, source dir, output
   file, parameters, start/end, framed results), retry button for non-running
   runs. No `/rating/` base path, no separate navigation tree.
8. **Image.** Keep the two-stage build (frontend + Python). Ensure `src/` is
   installed, the library pin is applied, and no new port or volume appears.
9. **Docs.** Update `README.md` of avior-dedup (module description, env vars,
   history) and note in `Ingest_add_rating/` that the merge is implemented.

## 3. Explicit non-goals

- No second container, no second SQLite database, no nginx `/rating/` subpath.
- No changes to the reverse proxy or port mapping.
- No NFO creation, no `movie-scraper-ui` code.
- No edits to `movie_nfo_lib` from this repository.
- No cutover: the standalone `add_rating-ui` container stays untouched. Stopping
  it, keeping or deleting its `/data` volume and retiring the repository is the
  owner's call once the module runs cleanly in avior-dedup.

## 4. Acceptance

- `python -m pytest` green, including the ported pipeline tests.
- Extraction selftest passes 7/7 on the copied fixtures.
- Frontend builds; dedup and search-and-move views unchanged.
- Flag parity checked against the reference §4; destructive flags never default on.
- One running add-rating job at a time; second start is rejected.
- `rating_output.txt` appears in the source directory, `.plot.txt` beside the
  media file, the log in `<config_dir>`.
- The run shows up in the history with `module='add_rating'` and can be rerun.
- No `movie_metadata` logic copied; only imports.
- Docker build cannot be verified locally (no daemon) — verify in Komodo.

## 5. Pitfalls

- `python -m <pkg>.cli` needs the package root as `cwd`; a script call breaks relative imports.
- Without `umask(0)`/`USER 99:100` the Windows side cannot overwrite created files.
- Timestamps must stay `Europe/Berlin`; naive `datetime('now')` shifts the history.
- LLM preflight failures are configuration errors, never a zero score.
- `OLLAMA_NUM_CTX` switches to the native `/api/chat` path; without it the
  OpenAI-compatible path is used. Neither sends `keep_alive`.
