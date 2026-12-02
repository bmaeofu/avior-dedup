# movie-scraper-ui integration into avior-dedup

## Context

`C:/repos/movie-scraper-ui` is a standalone app: a Python NFO scraper package
(`scraper/scraper/`), an Express job runner and a React UI. The ask is to
integrate it as a fourth avior-dedup module (dedup, searchmove, add_rating,
scraper) following the add_rating integration: one service, one image, one
history database, `movie_metadata` imported and never copied.

The scraper pipeline is a thin consumer of `movie_metadata` and already creates
missing `.nfo` files for `.mkv`/`.mp4`; this is the path that was deliberately
removed from the add_rating consumer.

All paths below are relative to `C:/repos/avior-dedup` unless absolute.

## Approach

### 0. Branch

Base is the current branch `feat/add-rating-integration` (HEAD `c398c99`): it
contains the shared `run_log` table, the add_rating router pattern and the
compose stack. Create the work branch from it:

```bash
git switch -c feat/scraper-integration
```

Leave the untracked files `ADD_RATING_INTEGRATION_PLAN.md` and
`Ingest_add_rating/ADD_RATING_INTEGRATION_PLAN_draft_do not_use.md` untouched.

### 1. Pipeline package `src/avior_dedup/scraper/`

Copy these files verbatim from `C:/repos/movie-scraper-ui/scraper/scraper/`:

`cli.py`, `scan.py`, `file_processor.py`, `filters.py`, `logging_utils.py`,
`markers.py`, `models.py`, `nfo_builder.py`, `title_candidates.py`.

Add `src/avior_dedup/scraper/__init__.py` with the existing docstring adapted to
the new package and exports `FileStatus`, `ScanSummary`,
`run_create_missing_nfo_scan`, `create_missing_nfo_from_mkv`.

Add `src/avior_dedup/scraper/__main__.py` containing exactly:

```python
"""Ermöglicht den Einstieg per `python -m avior_dedup.scraper`."""
from avior_dedup.scraper.cli import main

main()
```

Two edits in the copied code:

- `cli.py`: import `from avior_dedup.permissions import apply_runtime_umask` and
  call `apply_runtime_umask()` as the first statement of `main()` (the standalone
  app relied on the Node server's `process.umask(0)`).
- `scan.py`: change `_package_version('movie-scraper-cli')` to
  `_package_version('avior-dedup')` in the run-configuration block.

Everything else stays byte-for-byte: CLI exit codes (`0` when something was
created/updated, else `1`), `--nfo-template` (accepted but unused, as in the
source), the `.scrapefail` markers, artwork modes, filename-only mode and the
library calls.

`pyproject.toml`: add `avior-scraper = "avior_dedup.scraper.cli:main"` to
`[project.scripts]`. `movie-metadata` is already declared.

### 2. Shared source-directory store — `src/avior_dedup/server/history.py`

Replace the add-rating-specific table with one module-scoped table:

```sql
CREATE TABLE IF NOT EXISTS source_dirs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    module TEXT NOT NULL,
    path TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(module, path)
);
```

Remove the `add_rating_source_dirs` block. No migration: the table only exists on
development databases created since the add_rating commit, and losing saved
suggestions is acceptable.

Change the three functions to take the module first:

- `add_source_dir(module: str, path: str) -> dict[str, Any]`
- `list_source_dirs(module: str) -> list[dict[str, Any]]`
- `delete_source_dir(module: str, dir_id: int) -> bool`

Update every callsite with the module string `"add_rating"`:

- `src/avior_dedup/server/addrating_routes.py`: `history.list_source_dirs("add_rating")`,
  `history.add_source_dir("add_rating", path)`,
  `history.delete_source_dir("add_rating", dir_id)`.
- `tests/test_add_rating_history.py`: all three calls.
- `tests/test_add_rating_routes.py`: fixture cleanup does not call them, but the
  `test_source_directories` test does.

### 3. Shared retry naming — new `src/avior_dedup/server/run_utils.py`

Move `next_free_output_file` from `addrating_routes.py` into this module
unchanged. Update imports in:

- `src/avior_dedup/server/addrating_routes.py`
- `src/avior_dedup/server/server.py`
- `tests/test_add_rating_output_naming.py`
- new `src/avior_dedup/server/scraper_routes.py`

### 4. Schemas — `src/avior_dedup/server/schemas.py`

Add next to the Add Rating block:

```python
class ScraperRequest(BaseModel):
    source_dir: str
    output_file: str = "scraper_output.txt"
    flags: list[str] = Field(default_factory=list)


class GenresUpdate(BaseModel):
    genres: list[str]


class IgnoredDirsUpdate(BaseModel):
    dirs: list[str]
```

`SourceDirCreate` stays shared.

### 5. API router — new `src/avior_dedup/server/scraper_routes.py`

Router `APIRouter(prefix="/api/scraper", tags=["scraper"])`.

Do **not** import the scraper package or `movie_metadata` at module import time;
the router only starts a subprocess and reads/writes YAML. Lazy-import
`DEFAULT_MOVIE_GENRES` inside the genres GET handler.

Module state and dataclass mirror add_rating:

```python
_executor = ThreadPoolExecutor(max_workers=1)
_runs: dict[int, _ScraperRun] = {}
_active_run_id: int | None = None
_start_lock = threading.Lock()
```

`_ScraperRun`: `run_id: int`, `state: str`, `loop: asyncio.AbstractEventLoop`,
`process: subprocess.Popen | None = None`, `error: str | None = None`,
`cancelled: bool = False`, `queues: list[asyncio.Queue] = field(default_factory=list)`.

Constants:

```python
RESULT_PATTERNS = ["CREATE NFO:", "CREATE NFO FAIL:", "SKIP NON-MOVIE:", "SUMMARY:"]
IGNORED_DIRS_FILE = "scraper_ignored_dirs.yaml"
```

`_media_dir() -> str` returns `os.getenv("MEDIA_DIR", "/media")`.

`_run(run_id, source_dir, output_file, flags)` (thread):

```python
args = [sys.executable, "-m", "avior_dedup.scraper", source_dir]
if output_file:
    args.append(output_file)
args.extend(flags)
env = {**os.environ, "PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8",
       "APP_COMMIT": os.getenv("GIT_HASH", "")}
```

If `run.cancelled` is already set before `Popen`, skip spawning and finish as
`"cancelled"`. Otherwise start the process (stdout pipe, stderr `STDOUT`, text,
UTF-8, `errors="replace"`, `bufsize=1`), store it on the run, and read lines:

- strip trailing newline; skip empty lines and lines starting with `__STATUS__`;
- append to `history.append_run_log`; broadcast `{"type": "log", "line": line}`;
- track `saw_summary = saw_summary or line.startswith("SUMMARY:")` and
  `api_limit = api_limit or line.startswith("API limit reached")`.

Status after the loop:

```python
if run.cancelled:
    state = "cancelled"
elif proc.returncode == 0 or (saw_summary and not api_limit):
    state = "completed"
else:
    state = "failed"
    run.error = f"exit code {proc.returncode}"
```

`history.finish_run(run_id, state, {"output_file": output_file})`, broadcast
`{"type": "status", "state": state, "error": run.error}`, clear
`_active_run_id` under `_start_lock` in `finally`. `OSError` while spawning sets
`state="failed"` and `run.error=str(exc)` before the same finish/broadcast.

`start_scraper_job(req: ScraperRequest) -> int`:

1. `source_dir = os.path.abspath(req.source_dir.strip())`; `HTTPException(400,
   "Source directory does not exist: ...")` when not a directory.
2. `HTTPException(400, "TMDB_API_KEY is not set")` when the env var is empty
   (server stays up; only this module's start is rejected).
3. `output_file = os.path.join(source_dir, os.path.basename(req.output_file or
   "scraper_output.txt"))`.
4. Under `_start_lock`: reject with `HTTPException(409, "A scraper job is
   already running")` when `_active_run_id is not None`; record
   `history.record_run("scraper", "run", {"source_dir", "output_file", "flags"})`;
   set `_active_run_id`; create the run entry; submit `_run`.
5. Return `run_id`.

Routes:

| Method/path | Behavior |
|---|---|
| `POST /jobs` | 201 `{"job_id": str(run_id)}` |
| `GET /runs/{run_id}` | 404 when missing or `module != "scraper"`; `{"run": row, "lines": history.list_run_log(run_id)}` |
| `GET /results` | `{"results": history.list_result_lines(RESULT_PATTERNS)}` |
| `DELETE /runs/{run_id}` | 404 if no live entry; 409 if not running; else `cancelled=True` and `process.kill()` guarded by `process is not None` + `ProcessLookupError`; 204 |
| `GET /info` | `{"media_dir": _media_dir(), "ollama_base_url", "ollama_model", "ollama_model_fallback", "llm_models": "ollama_instance=<model or ->, fallback_ollama_instance=<fallback or model or ->", "movie_nfo_lib": os.getenv("MOVIE_NFO_LIB_REF")}` |
| `GET /source-dirs` | `{"dirs": history.list_source_dirs("scraper")}` |
| `POST /source-dirs` | body `SourceDirCreate`; 400 blank; 409 `sqlite3.IntegrityError`; 201 `{"dir": ...}` |
| `DELETE /source-dirs/{id}` | 404 when `delete_source_dir("scraper", id)` is False; 204 |
| `GET /genres` | read `<MEDIA_DIR>/movie_genres.yaml`; accept top-level list or `movie_genres:` key; a missing file **or an empty parsed list** returns `movie_metadata.metadata.DEFAULT_MOVIE_GENRES` (source parity); an unreadable file or failed library import returns `{"genres": []}` |
| `PUT /genres` | body `GenresUpdate`; 400 when the list is empty; `os.makedirs(_media_dir(), exist_ok=True)` first (fresh deployment without the mount created yet), then write `<MEDIA_DIR>/movie_genres.yaml` as `movie_genres:` + `  - <entry>` lines; on `OSError` raise `HTTPException(500, str(exc))`; 204 on success |
| `GET /ignored-dirs` | parse `<config_dir>/scraper_ignored_dirs.yaml` (`- entry` lines, `#` comments ignored); missing **or unreadable** file → `{"dirs": []}` |
| `PUT /ignored-dirs` | body `IgnoredDirsUpdate`; write header line `# Vom Scraper ignorierte Verzeichnisse (ein Eintrag pro Zeile)` + `- entry` lines (empty list allowed); on `OSError` raise `HTTPException(500, str(exc))`; 204 on success |
| WS `/ws/runs/{run_id}` | same handshake as add_rating: 4004 when missing/foreign, send persisted lines, live stream, final status |

`IGNORED_DIRS_FILE` lives in `config.config_dir()` so the dedup config
(`ignored_dirs.yaml`) is never overwritten.

### 6. Wire into the server — `src/avior_dedup/server/server.py`

- Import `ScraperRequest`, `scraper_router` and `start_scraper_job`.
- `app.include_router(scraper_router)` after the add_rating router.
- Extend `rerun_from_history`:

```python
if run["module"] == "scraper":
    params = dict(run["params"])
    params["output_file"] = next_free_output_file(
        params["source_dir"], params.get("output_file") or "scraper_output.txt"
    )
    return {"job_id": str(_start_scraper_job(ScraperRequest(**params)))}
```

`mode` stays ignored for this module.

### 7. Frontend

`frontend/src/types.ts`:

- Rename `AddRatingSourceDir` to `SourceDir` and update its two users
  (`AddRatingForm.vue`, `useAddRating.ts`).
- Add `ScraperRequest { source_dir, output_file, flags }` and
  `ScraperInfo { media_dir, ollama_base_url, ollama_model,
  ollama_model_fallback, llm_models, movie_nfo_lib }`.

`frontend/src/router.ts`:

```ts
{ path: '/scraper', name: 'scraper', component: ScraperView },
{ path: '/scraper/runs', name: 'scraper-runs', component: ScraperRunsView },
{ path: '/scraper/runs/:id', name: 'scraper-run', component: ScraperRunDetailView },
{ path: '/scraper/results', name: 'scraper-results', component: ScraperResultsView },
{ path: '/scraper/genres', name: 'scraper-genres', component: ScraperGenresView },
{ path: '/scraper/ignored-dirs', name: 'scraper-ignored-dirs', component: ScraperIgnoredDirsView },
```

`frontend/src/App.vue`: new nav group after Add Rating — subheader `Scraper`,
items `New run` (`/scraper`, `mdi-file-document-plus`), `Runs`
(`/scraper/runs`), `Results` (`/scraper/results`), `Genres`
(`/scraper/genres`), `Ignored dirs` (`/scraper/ignored-dirs`).

`frontend/vite.config.ts`: add
`'/api/scraper/ws': { target: 'http://127.0.0.1:8642', ws: true }` before the
`/api` entry.

New files:

**`frontend/src/composables/useScraper.ts`** — `start`, `cancel`, `retry`,
`loadRun`, `loadInfo`, `loadSourceDirs`, `saveSourceDir`, `deleteSourceDir`,
`loadGenres`, `saveGenres`, `loadIgnoredDirs`, `saveIgnoredDirs`, `streamRun`
(same shapes as `useAddRating`; `readJson` duplicated in this module).

**`frontend/src/components/ScraperForm.vue`** — emits `start: [ScraperRequest]`.

- Source: `v-combobox` with `:items` from `/api/scraper/source-dirs`; the
  parent passes `mediaDir: string` (from `/api/scraper/info`) as a prop and the
  form sets the combobox to that value when the info arrives — saved paths stay
  suggestion items only, exactly like the source app; save/remove buttons next
  to it.
- Output file: `scraper_output.txt`.
- Boolean flags and defaults:
  - `--recursive` false
  - `--skip-series` **true**
  - `--scan-all` false
  - `--use-plot-similarity` false
  - `--yearless-fallback` false
  - `--delete-scrapefail-marker` false
  - `--report-artwork` false
  - `--mark-artwork-problems` false
  - `--update-missing-artwork` false
  - `--use-runtime-to-validate` false
- Numeric flags, prefilled and therefore always sent (as in the source UI):
  `--exclude-failed=60`, `--runtime-upper-pct=10`,
  `--runtime-lower-pct-short=30`, `--runtime-lower-pct-mid=20`,
  `--runtime-lower-pct-long=15`, `--low-score-threshold=12`. Only a field the
  user explicitly clears omits its flag.
- Ignored directories: `v-select multiple` fed by
  `/api/scraper/ignored-dirs`, preselected all; when non-empty append
  `--ignored-dirs=<comma-joined>`.
- Flag order: booleans as listed, then numbers, then `--ignored-dirs`.

**`frontend/src/views/ScraperView.vue`** — loads `/api/scraper/info`, renders
`Media: <media_dir> · movie_nfo_lib <ref> · LLM-Modelle: <llm_models>`, then the
form; on start navigates to `/scraper/runs/<job_id>`.

**`frontend/src/views/ScraperRunsView.vue`** — `GET /api/history?module=scraper`,
table with ID/link, source, output, status chip, created, flags; Repeat button
(non-running) calls `retry` and navigates; 5 s refresh interval.

**`frontend/src/views/ScraperRunDetailView.vue`** — same structure as
`AddRatingRunDetailView.vue`: metadata table, framed auto-scrolling log,
Cancel while running, Repeat when finished, WS stream, route param
`useRoute().params.id`.

**`frontend/src/views/ScraperResultsView.vue`** — `GET /api/scraper/results`,
table `run` + `line`, newest run first.

**`frontend/src/views/ScraperGenresView.vue`** — textarea (one keyword per
line), loads `GET /api/scraper/genres`, saves via `PUT`; shows the current
count.

**`frontend/src/views/ScraperIgnoredDirsView.vue`** — textarea (one entry per
line), loads `GET /api/scraper/ignored-dirs`, saves via `PUT`; note that the
selection per run happens on the form.

### 8. Tests

Port from `C:/repos/movie-scraper-ui/scraper/tests/` into `tests/`:

- `test_title_candidates.py` → `tests/test_scraper_title_candidates.py`
- `test_scan_summary.py` → `tests/test_scraper_scan_summary.py`
- `test_scan_flow.py` → `tests/test_scraper_scan_flow.py`
- `test_filename_only_mode.py` → `tests/test_scraper_filename_only_mode.py`
- `test_artwork_update.py` → `tests/test_scraper_artwork_update.py`

Per file: delete the `sys.path.insert(...)` lines and the now-unused `sys`
import; change `from scraper ...` to `from avior_dedup.scraper ...`. The tests
monkeypatch module objects and need no network.

New `tests/test_scraper_routes.py` — same fixture shape as
`tests/test_add_rating_routes.py` (fresh FastAPI app, temp config dir, TMDB key,
blocking `_run` stub; teardown releases the stub, waits for
`_active_run_id is None`, clears `scraper_routes._runs`). Assert:

- first `POST /api/scraper/jobs` → 201, second → 409;
- `GET /runs/<id>` returns `lines: []` and `run.module == "scraper"`;
- unknown id and a dedup run id → 404;
- missing source and missing TMDB key → 400;
- `DELETE /runs/<id>` → 204, then history state `cancelled`; second delete → 409;
- source-dirs: 201 / 409 duplicate / GET list / DELETE 204 / DELETE 404;
- genres: with `MEDIA_DIR` monkeypatched to `tmp_path`, `GET` returns the
  library default list, `PUT` writes `movie_genres.yaml`, `GET` returns the
  saved list, empty `PUT` → 400;
- ignored dirs: `GET` empty, `PUT` writes `scraper_ignored_dirs.yaml`, `GET`
  returns entries; the dedup `ignored_dirs.yaml` in the same config dir is not
  touched;
- rerun naming through the generic history endpoint: after the first run
  finishes, create `<source>/scraper_output.txt`, then
  `POST /api/history/{run_id}/rerun` with `{}`; the new run's
  `params.output_file` must end with `scraper_output_001.txt` (this is the only
  test covering the `module == "scraper"` branch of `rerun_from_history`).

Update existing tests for the shared source-dir store:

- `tests/test_add_rating_history.py` — `add_source_dir("add_rating", ...)`,
  `list_source_dirs("add_rating")`, `delete_source_dir("add_rating", id)`.
- `tests/test_add_rating_routes.py` — the source-dir endpoint test still calls
  HTTP routes only, no signature change.
- `tests/test_add_rating_output_naming.py` — import from
  `avior_dedup.server.run_utils`.

### 9. Image, compose, docs

- `Dockerfile`: add `ENV MEDIA_DIR=/media` next to the other environment
  defaults.
- `compose.yaml`: add `MEDIA_DIR: ${MEDIA_DIR:-/media}` to the service
  environment. Everything else the scraper reads is already in that block from
  the add_rating integration (`TMDB_API_KEY`, `OMDB_API_KEY`,
  `OLLAMA_BASE_URL`, `OLLAMA_BASE_URL_FALLBACK`, `OLLAMA_MODEL`,
  `OLLAMA_MODEL_FALLBACK`, `OLLAMA_NUM_CTX`, `OLLAMA_REASONING_EFFORT`) — one
  Komodo stack environment serves all modules; no additional entries needed.
  Unlike add_rating (which pre-checks `--use-plot-similarity`), the scraper form
  defaults it to **off**, so Ollama is only required when the user enables the
  LLM plot comparison for a scrape run.
- `README.md`:
  - module list sentence gets Scraper;
  - new `### Scraper` section: what it does, `avior-scraper` CLI, form flags,
    `.scrapefail`, artwork modes, filename-only mode;
  - env table row `MEDIA_DIR` default `/media`;
  - note `movie_genres.yaml` is written to `<MEDIA_DIR>` and only affects scans
    of that directory (subdirectories need their own file — library lookup);
  - project layout adds `scraper/` and `scraper_routes.py`.

## Critical files & anchors

| File | Anchor | Why |
|---|---|---|
| `src/avior_dedup/server/addrating_routes.py` | whole file | Pattern for runner, WS, source dirs; callsites change |
| `src/avior_dedup/server/history.py` | `_SCHEMA`, source-dir helpers | Table rename and new signatures |
| `src/avior_dedup/server/server.py` | `rerun_from_history`, router includes | Wiring and retry branch |
| `C:/repos/movie-scraper-ui/scraper/scraper/cli.py` | `_build_parser`, `main` | Exact flag surface and RunConfig mapping |
| `C:/repos/movie-scraper-ui/scraper/scraper/scan.py` | `run_create_missing_nfo_scan` | Scan loop, SUMMARY line, exit behavior |

## Verification

From `C:/repos/avior-dedup`:

```bash
.venv/Scripts/python.exe -m pytest -q
```

All tests green, including the five ported scraper suites and the route tests.

```bash
.venv/Scripts/python.exe -m avior_dedup.scraper --help
```

Exit 0; usage lists `--recursive`, `--skip-series`, `--scan-all`,
`--use-plot-similarity`, `--yearless-fallback`, `--update-missing-artwork`,
`--ignored-dirs`.

End-to-end runner proof without network: create a temp source dir containing
`Film.mkv` (empty file) and a sibling `Film.nfo`; start a job through
`TestClient` with `TMDB_API_KEY=dummy` and `AVIOR_DEDUP_CONFIG_DIR` pointing at
a temp dir. Expect:

- history status `completed`;
- `run_log` contains a line starting with `SUMMARY:` and one with
  `scanned=1`/`exists=1`;
- `<source>/scraper_output.txt` exists and contains the same SUMMARY line.

(Without the SUMMARY exception an all-existing run exits 1; with the mapping in
step 5 it is reported as completed.)

```bash
cd frontend && npm run build
```

`vue-tsc -b && vite build` succeeds.

Manual API check with the server running:

```bash
curl -s -o /dev/null -w "%{http_code}" -X POST localhost:8642/api/scraper/jobs \
  -H 'Content-Type: application/json' \
  -d '{"source_dir":"/nonexistent","output_file":"scraper_output.txt","flags":[]}'
```

Expect `400`. With a valid dir and no `TMDB_API_KEY`, expect `400` with
`TMDB_API_KEY is not set`.

Manual UI proof: `/scraper` shows media dir and flags; `/scraper/genres` saves a
keyword list into `<MEDIA_DIR>/movie_genres.yaml`; `/scraper/ignored-dirs`
saves into `<config_dir>/scraper_ignored_dirs.yaml`; a run appears under
`/scraper/runs` with live log, and Repeat creates a new run with
`scraper_output_001.txt`.

Docker: cannot be built locally (no daemon); verify in Komodo.

## Assumptions & contingencies

- Prerequisite: the add_rating branch is the base. If it is merged before this
  work starts, branch from the updated `main` instead — the shared `run_log`
  table and router patterns are already there.
- Scraper job status: exit code 0 or a completed `SUMMARY:` line (without an
  `API limit reached` line) counts as `completed`; anything else is `failed`.
  This differs from the standalone runner, which mapped every nonzero exit to
  failed, and avoids labelling an all-existing scan as failed. The CLI exit
  codes themselves are unchanged.
- Retry uses the next free `scraper_output[_NNN].txt` (integration contract,
  same as add_rating). The standalone app reused the same output file, which the
  CLI truncates.
- `MEDIA_DIR` defaults to `/media`; genres are written there because the library
  looks for `movie_genres.yaml` in the scanned directory and in the process cwd.
  Scanning a subdirectory without its own `movie_genres.yaml` falls back to the
  library defaults — same as the standalone app.
- `TMDB_API_KEY` is checked at job start, not at server start, so dedup,
  searchmove and add_rating keep working without it.
- The old `add_rating_source_dirs` table is not migrated; only development
  databases can contain it.
- `--ignored-dirs` is a single comma-joined argument, so entries containing
  commas would split on the CLI side; identical to the source app and accepted.
