# add_rating integration — work order

Integrate **add_rating-ui** (`C:/repos/add_rating-ui`) into avior-dedup as its own
feature module. "Integrate" means: take over the whole app — Python pipeline, job
runner and UI — **except** the shared library `movie_metadata`, which avior-dedup
imports as a pinned dependency.

Read `add_rating_ui_reference.md` first. It describes the current source repo and
is authoritative over `add_rating_description.md`, which documents the old
monolith `add_rating.py`.

Target shape: a package under `src/avior_dedup/add_rating/`, FastAPI routes, and a
Vue view area with its own menubar section (add-rating is a distinct feature from
dedup and search-and-move). A CLI entry point stays available for testing.

## Stage 1 — verify the source, not the description

The reference already lists the architecture and the invariants. Verify against
the code and answer the open decisions in its §10 before writing anything:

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
   already imports it lazily).
2. Port the pipeline package with its pydantic models intact; keep library
   imports unchanged and do not copy library logic.
3. Add the runner: spawn `python -m <package>.cli …` with the identical argument
   list, capture stdout/stderr line by line, honour the `__STATUS__` sentinel.
4. Add the API routes under a prefix that does not collide with the existing
   `/api/jobs` and `/api/ws/jobs/{id}` used by dedup and search-and-move.
5. Add persistence for jobs/logs/source directories (or extend the history table
   with a kind column — decide in Stage 1).
6. Add the Vue views and the menubar section.
7. Keep a CLI entry point for tests and manual runs.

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
