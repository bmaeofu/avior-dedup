# add_rating integration — work order

Integrate **add_rating-ui** (`C:/repos/add_rating-ui`) into avior-dedup as its own
feature module. "Integrate" means: take over the whole app — Python pipeline, job
runner and UI — **except** the shared library `movie_metadata`, which avior-dedup
imports as a pinned dependency.

Read `add_rating_ui_reference.md` first. It describes the current source repo and
is authoritative over `add_rating_description.md`, which documents the old
monolith `add_rating.py`. `deployment.md` is the concrete order for the
implementing agent (target state, steps, non-goals, acceptance, cutover).

Target shape: a package under `src/avior_dedup/add_rating/`, FastAPI routes, and
Vue views **embedded in the existing job shell** (no separate menubar section).
History goes into `runs` with `module='add_rating'` in `/config/run_history.sqlite`
plus a shared `run_log` table; the legacy `--create-missing-nfo` path is deleted.
A CLI entry point stays available for testing.

## Stage 1 — verify the source, not the description

The reference already lists the architecture and the invariants. Verify against
the code; the decisions in its §10 are settled, so Stage 1 is verification and
deviation reporting, not re-negotiation:

1. Walk `src/{cli,config,scanner,processing,ratings,plot,rescrape,helpers}.py` and
   confirm which behavior is glue and which comes from `movie_metadata`.
2. Confirm the runtime contract in the reference §3 (CLI call, `cwd`, output
   routing, retry numbering, one-job limit).
3. Confirm the flag surface in §4 against `src/cli.py` and the UI's flag list.
4. Confirm the invariants in §5 — extraction sources, rating-ID priority, score
   tags, `ratings_updated`, rescrape, candidate fallbacks, filename-only mode.
5. Record deviations as questions instead of silently adapting them.

Deliverable: a short written verification result (what matched, what differed,
decisions taken).

## Stage 2 — implement

Order that keeps behavior testable:

1. `pyproject.toml`: declare the pinned `movie-metadata` dependency (the code
   already imports it lazily; the `Dockerfile` installs it but still pins
   `v1.0.9`, so bump that too).
2. Port the pipeline package with its pydantic models intact; keep library
   imports unchanged and do not copy library logic.
3. Delete the legacy creation path: `--create-missing-nfo`,
   `--create-missing-nfo-skip-series`, their config fields and
   `create_missing_nfo_from_mkv()` with its scanner branches (§5.8 of the
   reference). Leave `RunConfig` in the library untouched.
4. Add the runner: spawn `python -m <package>.cli …` with the identical argument
   list, capture stdout/stderr line by line, honour the `__STATUS__` sentinel.
   Pass `--log-file <config_dir>/addrating_<run_id>.log`; output stays in the
   source directory and `.plot.txt` beside the media file.
5. Add the API routes under a module-specific prefix (do not reuse `/api/jobs` or
   `/api/ws/jobs/{id}`, which dedup and search-and-move already use).
6. Persist runs in `runs` with `module='add_rating'` (`source_dir`, `output_file`,
   `log_file`, flags inside `params`) and add the shared `run_log` table for the
   captured lines. Reuse `/api/history` and its rerun path.
7. Add the Vue views inside the existing job shell: config form, run list with
   live progress, job detail and results.
8. Keep a CLI entry point for tests and manual runs.

## Stage 3 — acceptance

- Behavior parity: same flags, same defaults, same destructive-flag handling
  (never on by default), same output routing, same retry numbering.
- `python -m pytest` green in avior-dedup, including ported pipeline tests.
- The extraction selftest passes 7/7 on the copied fixtures.
- Frontend build green; the new pages render without breaking the existing
  dedup and search-and-move views.
- No `movie_metadata` logic copied into avior-dedup; only imports.

## Test data

Use the fixtures from add_rating-ui: `Test/llm_test` (15 cases),
`Test/extraction of description` (selftest) and
`Test/extraction of country and year from .txt|.log files`. There is no
`test-data/add_rating` folder in avior-dedup yet; copy what the port needs.

Do not modify `movie_metadata` from this repository. If the library needs a
change, raise it in `C:/repos/movie_nfo_lib` and publish a tag, then bump the pin.
