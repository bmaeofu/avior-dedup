# add_rating-ui — reference for the avior-dedup integration

This file describes the **actual source repository** `C:/repos/add_rating-ui` as it
exists today. It replaces the legacy assumptions in `plan.md` and
`add_rating_description.md` wherever they disagree (those two describe the old
monolithic `add_rating.py` from `C:/repos/add_rating`).

Integration goal: take over **all** of add_rating-ui — pipeline, job runner and UI —
into avior-dedup, **except** the shared library `movie_metadata`, which avior-dedup
imports as a dependency and never copies.

---

## 1. What the repository is

Three layers plus deployment, not a single script:

| Layer | Tech | Responsibility |
|---|---|---|
| `src/` | Python 3.12 | The add_rating pipeline, split out of the old `add_rating.py`. Thin: every metadata/API/LLM/XML operation comes from `movie_metadata`. |
| `server/` | Node 20, TypeScript, Express, better-sqlite3 | Job runner: builds the CLI argument list, spawns the subprocess, stores stdout/stderr and job state, streams logs. |
| `client/` | React 18, TypeScript, Vite, react-router-dom 6 | Config form, job list, live job detail, results view. |
| `Dockerfile`, `compose.yaml` | — | UNRAID image: Node + Python, `USER 99:100`, `TZ=Europe/Berlin`, host port 10014 → container 3000. |

The server never re-implements pipeline logic. It only decides **which** CLI
invocation runs; all behavior lives in `src/` + `movie_metadata`.

---

## 2. Repository map

```
src/
  cli.py        argparse -> AddRatingConfig (pydantic) -> RunConfig; --selftest-*; LLM preflight
  config.py     AddRatingConfig (validation, bounds) + to_run_config()
  scanner.py    search_path(): directory walk, per-file dispatch, selftest, create_missing_nfo_from_mkv
  processing.py addrating2xmlfile(): the core update (compare -> ratings -> rescrape) + score tags
  ratings.py    fetch_ratings(), rating output helpers
  plot.py       plot scoring, score_movie(), ID extraction
  rescrape.py   start_rescraping(): replace NFO content, artwork replace + local download
  helpers.py    small XML/status helpers, library re-exports
server/src/
  index.ts      env validation, umask, DB bootstrap, HTTP listen
  app.ts        Express wiring (/api/jobs, /api/results, /api/config, /api/source-dirs)
  runner.ts     spawn + line-by-line capture, __STATUS__ sentinel, finish()
  db.ts         schema: jobs, job_log, source_dirs
  routes/       jobRoutes (create/retry/cancel/SSE), resultRoutes, configRoutes, sourceDirRoutes
client/src/
  App.tsx       routes: / (config), /jobs, /jobs/:id, /results
  pages/        ConfigPage, JobListPage, JobDetailPage, ResultsPage
  components/   Header (build info, LLM models), …
```

---

## 3. Runtime contract

**CLI call** (exactly what the server does):

```bash
python -m src.cli <source_dir> <source_dir>/rating_output.txt \
  --log-file /data/addrating_log.txt [flags…]
```

- `cwd` must be `/app` (the repo root): `src/` uses relative imports, so
  `python /app/src/cli.py` fails. `python -m src.cli` is part of the contract.
- Only one job runs at a time; a second start returns HTTP 409.

**Output routing** (deliberate, do not "tidy up"):

| Artifact | Location | Reason |
|---|---|---|
| `rating_output.txt` (name configurable) | **inside the source directory** (`/media/...`) | user reaches `/media` over SMB; `/data` is appdata only |
| `addrating_log.txt` | `/data` (container-internal), streamed to the UI | global log, not a media file |
| `<name>.plot.txt` | **beside the media file** in `/media` | part of the media set |

**Retry contract:** every retry creates a new job row and uses the first unused
name in the source directory: `rating_output.txt`, `rating_output_001.txt`,
`rating_output_002.txt`, … The original job and its log stay untouched.

**Environment variables:**

| Variable | Used by | Meaning |
|---|---|---|
| `TMDB_API_KEY` | `index.ts` | hard requirement; missing → exit 1 |
| `OMDB_API_KEY`, `OLLAMA_*` | pipeline (library) | see library docs |
| `DB_PATH` | server | default `/data/add_rating.db`; adopts a legacy `scraper.db` once |
| `MEDIA_DIR`, `DATA_DIR` | server | default `/media`, `/data` |
| `PORT` | server | default 3000 |
| `PYTHON_CMD` | runner | default `python` |
| `APP_COMMIT_FILE`, `MOVIE_NFO_LIB_REF` | server | build/version display |

`index.ts` calls `process.umask(0)`: created files are `666`/`777`, otherwise the
Windows-side writer cannot overwrite them on the media share.

---

## 4. CLI surface

Positionals: `source_dir` (default `.`), `output_file` (default `rating_output.txt`).
`--log-file` defaults to `<source_dir>/addrating_log.txt` when the CLI is called directly.

| Flag | Default | Effect |
|---|---|---|
| `--max-days N` | none | only process NFOs touched within N days |
| `--max-days-plot N` | none | only reuse a stored plot score younger than N days |
| `--low-score-threshold F` | `12.0` | below → mark / rescrape / extra validation |
| `--year-diff-threshold N` | `3` | above → rescrape decision |
| `--plot-min-words N` | `10` | minimum meaningful plot length |
| `--llm-candidate-min-score F` | `3.0` | lower bound for sending a TMDb candidate to the LLM |
| `--max-tokens-deep N` | `100` | starting token budget for deep LLM calls |
| `--recursive` | off | descend into subdirectories |
| `--update-nfo` | off | re-fetch ratings and plot from TMDb/OMDb (`max_days` still applies) |
| `--use-plot-similarity` | off | LLM plot comparison contributes to the score |
| `--write-plot-comparison-data` | off | write `<name>.plot.txt` |
| `--enable-rescraping` | off | on low score / large year diff, search again and replace the NFO |
| `--yearless-fallback` | off | allow searches without a year filter |
| `--multilevel-query` | off | old per-year-offset search; only meaningful with `--enable-rescraping` |
| `--all-nfo-ok` | off | mark NFOs OK when title/original title differ |
| `--print-score`, `--print-change-reason`, `--print-recognized-meta-data` | off | extra output |
| `--clean-nfo-filenames` | off | trim spaces and leading/trailing `-` in NFO filenames |
| `--remove-ratings` | off | **destructive**: remove rating nodes |
| `--nfostatus-reset` | off | **destructive**: reset `nfostatus` |
| `--remove-orphan-md` | off | **destructive**: delete orphaned metadata files |
| `--create-missing-nfo`, `--create-missing-nfo-skip-series` | off | legacy exclusive mode; **CLI-only, not in the UI** (see §5.8) |
| `--selftest-log-extraction`, `--selftest-dir` | `Test/extraction of description` | extraction self-test, exits after running |

The UI exposes the boolean flags above except `--create-missing-nfo*`,
`--clean-nfo-filenames` and the selftest flags, and the numeric flags except
`--max-tokens-deep`. `--multilevel-query` is disabled in the UI unless
`--enable-rescraping` is on and is cleared when rescraping is switched off.
`remove_ratings`, `nfostatus_reset` and `remove_orphan_md` must never default on.

---

## 5. Behavior contracts that must survive the port

These are the invariants the pipeline is judged by. They come from the library
(`movie_metadata`) plus the thin `src/` glue; none of them may be "simplified".

### 5.1 Recorder metadata sources
Only the recording sidecars count: `<Name>.txt` (primary) and `<Name>.log`
(fallback **only** when no `.txt` exists). `.nfo` is the target being verified,
never the source for year/country. Country/year come from the `Info=` line, the
`Description` segment before the first `|`, and — only if `Info=` has nothing —
the trailing `|`-separated segment. Narrative text such as `England 1554.` is a
plot setting, not metadata; a wrong year produces a wrong `year_diff` and wrong
rescrape decisions.

### 5.2 Ratings: stable IDs first
`<uniqueid type="tmdb">` → direct TMDb detail call; `<uniqueid type="imdb">` →
direct OMDb/IMDb rating call. Title/year/runtime comparisons are plausibility
checks only. Title fallback runs **only** when the ID is missing. Conflicting ID
data must warn and keep the record, never silently pick another film.

### 5.3 Score tags
After every `compare_nfo_with_external()` the pipeline syncs `nfo_score`,
`nfo_score_type` (`plot` only when a fresh or valid cached plot score entered the
score, else `base`) and `year_diff`. Tags whose value disappears are **removed**
(stale `year_diff`, stale `nfo_score_plot_comp`). `<plot_sim_score>` is the only
persisted similarity value, with `<plot_sim_score_date>` and
`<plot_sim_score_model>`; the cache is invalidated when the NFO plot changes.

### 5.4 `ratings_updated`
Written only when a rating entry actually changed (value, votes or `default`),
set to today. Never removed unconditionally. It is documentation only: it gates
nothing. `rating_query` decides whether to fetch; `max_days` uses `nfo_updated`.

### 5.5 Rescrape
On low score or excessive year difference the search runs again with candidates
from `.txt`/`.log`. A fresh comparison is cached per cycle; already evaluated
TMDb IDs are not re-fetched. Rescrape **replaces** metadata and artwork and
downloads `-poster.jpg`/`-fanart.jpg` locally — `update_missing_artwork_in_nfo()`
from the library only fills gaps and is therefore not used there.

### 5.6 Candidate search
Default: one search without a year filter, candidates filtered locally by the
recognized year (`--multilevel-query` switches to the old per-offset search).
Order of fallbacks: relaxed LLM plot comparison of raw TMDb results (threshold
`0.75`) → title-contains-without-year (needs a long enough TMDb plot,
`low_score_threshold`). Candidate logs name the readable title, not just the ID.

### 5.7 No recorder metadata
If no usable `.txt`/`.log` fields exist, scoring is skipped and the closest TMDb
hit wins (`filename_only` mode, year window ± `max_year_offset`, title similarity
as tie-break). `low_score_threshold` does not apply there.

### 5.8 NFO creation
`--create-missing-nfo` still exists in `src/cli.py` and `src/scanner.py`, but it is
**not exposed in the UI** and per repo rule NFO creation belongs to
`movie-scraper-ui`. Keep the code path or drop it explicitly during the port —
do not surface it in the new UI by accident.

### 5.9 Logging
The runner persists stdout/stderr line by line. `__STATUS__<status>` lines are
control signals and must never be rendered as log text. `UPDATED: <nfo> - …`
names rating changes first (`ADDED`/`UPDATED <name>`); if only structure changed
it lists `geänderte Tags: …`. A real LLM comparison writes
`LLM plot comparison time: <seconds>`; the `.plot.txt` carries
`Time deepcompare: <seconds>`.

---

## 6. Shared library boundary

`src/` imports from `movie_metadata` only:

| Module | What is used |
|---|---|
| `config` | `RunConfig`, `DEEPMODEL`, `LLM_TIMEOUT`, token defaults |
| `metadata` | `.txt`/`.log` extraction, country canonicalisation, episode detection |
| `text_utils` | `read_text`, similarity, quality-tag stripping, runtime parsing |
| `apis` | TMDb/OMDb wrappers, `APILimitReachedException` |
| `llm` | `ensure_llm_preflight`, `smart_compare_cached`, `compare_nfo_with_external`, `model_for_client`, `describe_llm_models` |
| `nfo_xml` | template, `persist_nfo_and_refresh`, `upsert_rating`, `set_tag_text` |
| `candidates` | candidate search and fallbacks |

Rules:
- **Import, never copy.** Regexes (e.g. `QUALITY_TAG_RE`), extraction rules and
  scoring tables live in the library.
- The library is pinned by tag (`MOVIE_NFO_LIB_REF`, currently `v1.0.80`) and
  installed via `pip install "movie-metadata @ git+…@<tag>"`.
- avior-dedup already imports `movie_metadata.metadata.extract_txt_metadata` at
  runtime (`dedup/scanner.py`), but **does not declare the dependency** in
  `pyproject.toml`. The port must add the pinned dependency, otherwise the
  integration only works where the library happens to be installed.

---

## 7. Server contract (what the new backend must reproduce)

| Endpoint | Behavior |
|---|---|
| `GET /api/jobs` | jobs newest first |
| `POST /api/jobs` | body `{source_dir, flags[], output_file?}`; 400 without `source_dir`, 409 while a job runs; output path is `posix.join(source_dir, name)` |
| `POST /api/jobs/:id/retry` | new job, same flags/source, next free output name; 404 unknown, 409 running, 422 invalid stored flags |
| `GET /api/jobs/:id` | single job |
| `GET /api/jobs/:id/stream` | SSE lines + `__STATUS__` handling |
| `POST /api/jobs/:id/cancel` | terminate subprocess, mark cancelled |
| `GET /api/results` | result-bearing log lines across jobs (`UPDATED:`, `ADDED`, `CHANGED DEFAULT:`, `REMOVED: <rating`, `NO RATING FOUND:`, `LOW SCORE:`, `RESCRAPE`, `OK:\t`, `RATINGS:`) |
| `GET /api/source-dirs` | saved source directories |
| `POST /api/source-dirs` | add; 409 on duplicate |
| `DELETE /api/source-dirs/:id` | remove |
| `GET /api/config` | `media_dir`, `ollama_*`, `app_commit`, `movie_nfo_lib`, `llm_models` |

Schema: `jobs(id, source_dir, output_file, log_file, status, flags, created_at,
finished_at)`, `job_log(id, job_id, line, created_at)`, `source_dirs(id, path,
created_at)`. Timestamps use `datetime('now','localtime')`; stale `running` rows
become `failed` at startup.

`GET /api/config` is what the header renders: `Version: <commit> · movie_nfo_lib <ref>`.

---

## 8. Client contract

Routes `/`, `/jobs`, `/jobs/:id`, `/results`. The detail page shows status,
source directory, output file, invocation parameters, start/end (local format
without `Z`), and the results in a framed window. Retry is offered for every job
that is not running.

These are the screens to recreate in Vue; they are a distinct feature area and
need their own menubar section (same as search-and-move).

---

## 9. Verification

```bash
# Python pipeline
python -m pytest tests -q
python -m src.cli --selftest-log-extraction --selftest-dir "Test/extraction of description"   # 7/7
# server
cd server && npm run build && npx vitest run
# client
cd client && npm run build
```

Fixtures: `Test/llm_test` (15 cases), `Test/extraction of description`,
`Test/extraction of country and year from .txt|.log files`.
No Docker build on the Windows workstation (no Docker daemon).

---

## 10. Porting map into avior-dedup (proposal)

| add_rating-ui | avior-dedup target |
|---|---|
| `src/{cli,config,scanner,processing,ratings,plot,rescrape,helpers}.py` | `src/avior_dedup/add_rating/` — same split, pydantic models kept, library imports unchanged |
| `src/cli.py` entry point | keep a CLI (`avior-dedup-add-rating` or a subcommand) for tests and manual runs |
| FastAPI instead of Express | new router module; mount under a distinct prefix (do **not** reuse `/api/jobs`, which dedup and search-move already use) |
| SSE `GET /api/jobs/:id/stream` | reuse the existing WebSocket progress pattern `/api/ws/jobs/{job_id}` |
| `jobs`/`job_log`/`source_dirs` tables | either own tables or the existing run-history table — decide before implementing; the history view must not mix dedup and add-rating runs without a kind column |
| React pages | Vue views (`AddRatingView`, `AddRatingJobView`, results component) + menubar entry |
| `better-sqlite3` runner | Python `subprocess.Popen` in a thread, same line-by-line capture and `__STATUS__` sentinel |
| `Dockerfile`/compose | no separate image; one service |

Keep while porting:
- The CLI argument list stays the contract between UI and pipeline.
- Output routing (§3) and the retry numbering (§3).
- One running add-rating job at a time.
- `movie_metadata` stays an external, pinned dependency (§6).

Open decisions to settle with the owner before coding:
1. Does the module keep its own job tables, or share the dedup history table with a `kind` column?
2. Is the add-rating UI a full page area or embedded in the existing job shell?
3. Should `--create-missing-nfo` survive as a hidden CLI path or be deleted?
4. Where do `rating_output.txt` and `.plot.txt` go when the source tree is not a `/media` mount?

---

## 11. Pitfalls

- `python -m src.cli` requires `cwd` = repo/package root; a plain script call breaks relative imports.
- Writing `rating_output.txt` into `/data` makes it unreachable for the user.
- Without `umask(0)` (or `USER 99:100` ownership) the Windows side cannot overwrite created files.
- Timestamps must stay in `Europe/Berlin`; naive `datetime('now')` shifts the history.
- `remove_ratings`, `nfostatus_reset`, `remove_orphan_md` are destructive — never default them on.
- LLM plot comparison is only valid after a successful preflight; missing prompt mappings are configuration errors, not a zero score.
- The library sends no `keep_alive`; Ollama's server default (5 min, or `OLLAMA_KEEP_ALIVE`) applies. `OLLAMA_NUM_CTX` switches to the native `/api/chat` path.
