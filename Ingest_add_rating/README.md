# Ingest_add_rating — integration package

The merge into avior-dedup is implemented: the pipeline lives in
`src/avior_dedup/add_rating/`, the API under `/api/addrating`, and the Vue views
under `/addrating`. The documents below remain as the reference for the port.

## Reading order

1. **`add_rating_ui_reference.md`** — authoritative description of the source repo
   (`C:/repos/add_rating-ui`): layers, runtime contract, flags, behavior
   invariants, library boundary, server/client contract, porting map.
   Read this first; it supersedes the other two documents where they disagree.
2. **`plan.md`** — the work order: stages, scope, acceptance criteria.
3. **`deployment.md`** — the concrete integration order handed to the
   implementing agent: target state, steps, non-goals, acceptance.
4. **`add_rating_description.md`** — legacy description of the original
   `add_rating.py` monolith. Useful for scoring details and file-extension
   semantics, but it is **not** the current architecture. Keep the behavior
   claims, correct the paths (`movie-scraper-ui`, not `C:/repos/scraper`).

## Hard rules

- **The shared library is a dependency, not code to copy.** All metadata
  extraction, API calls, LLM comparison and NFO/XML persistence come from
  `movie_metadata` (`C:/repos/movie_nfo_lib`, pinned by tag). avior-dedup may
  import it — and already does for `year_match` — but must declare the pin in
  `pyproject.toml`.
- **Behavior over structure.** The port may change the framework (Express →
  FastAPI, React → Vue, SQLite runner → Python subprocess), but must not change
  extraction rules, scoring, rating-ID priority, score tags, rescrape semantics
  or output routing. Those are documented in the reference, §5.
- **NFO creation stays with `movie-scraper-ui`.** The legacy
  `--create-missing-nfo` path is **deleted** during the port (flags, config
  fields, `create_missing_nfo_from_mkv()` and its scanner branches); the library's
  `RunConfig` fields remain for the scraper.
- **One add-rating job at a time**, output file inside the source directory,
  retry numbering `rating_output.txt` → `_001` → `_002`.

## Source repositories

| Repo | Role |
|---|---|
| `C:/repos/add_rating-ui` | The app being ported (pipeline + Express runner + React UI). |
| `C:/repos/movie_nfo_lib` | Shared library `movie_metadata`; import only, pinned by tag. |
| `C:/repos/movie-scraper-ui` | Owns creation of missing `.nfo` files; not part of this port. |
| `C:/repos/add_rating` | Historical monolithic CLI; behavior reference only, never copy code from it. |

`etmplates.json` in this folder is the old VS Code launch configuration (filename
typo included). It documents real CLI invocations; treat it as a usage sample,
not as configuration for the port.

## Settled decisions

1. **History:** `runs` table in `/config/run_history.sqlite` with
   `module='add_rating'` + a shared `run_log` table for captured lines.
2. **UI:** embedded in the existing job shell, no separate menubar section.
3. **`--create-missing-nfo`:** deleted.
4. **Routing:** output in the source directory and `.plot.txt` beside the media
   file — unchanged, the media share is the same one. Only the global log moves
   to `<config_dir>/addrating_<run_id>.log` (`/data` does not exist in avior-dedup).

## Test data

The reference names the fixtures inside add_rating-ui:
`Test/llm_test` (15 NFO/TXT/LOG cases), `Test/extraction of description`
(selftest, 7 cases) and `Test/extraction of country and year from .txt|.log files`.
`plan.md` mentions a `test-data/add_rating` folder — it does not exist in
avior-dedup; copy the fixtures you need from add_rating-ui during the port.
