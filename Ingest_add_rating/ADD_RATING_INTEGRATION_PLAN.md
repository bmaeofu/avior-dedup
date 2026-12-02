# add_rating integration into avior-dedup

## Context

`C:/repos/add_rating-ui` is a standalone app: Python pipeline in `src/`, Express job
runner, React UI, separate container on port 10014. The ask is to integrate it into
avior-dedup as a third feature module (dedup, searchmove, add_rating) on a new
branch, keeping one service, one image, one history database. The authoritative
source description is `Ingest_add_rating/add_rating_ui_reference.md`; the work order
and target state are `Ingest_add_rating/deployment.md`. `movie_metadata` stays an
external pinned dependency and must never be copied.

All paths below are relative to `C:/repos/avior-dedup` unless absolute.

## Approach

### 0. Branch

Create the working branch before any edit:

```bash
git switch -c feat/add-rating-integration
```

Leave the uncommitted modification in `tests/test_scanner_strict_options.py`
untouched; it is not part of this change.

### 1. Dependencies and image

`pyproject.toml`:

- Add `"movie-metadata"` to `[project].dependencies` (no version specifier: the
  installed distribution reports version `1.0.0` while the release is tagged
  `v1.0.80`, so a version range cannot match).
- Add the tag pin once for uv:

  ```toml
  [tool.uv.sources]
  movie-metadata = { git = "https://github.com/bmaeofu/movie_nfo_lib", tag = "v1.0.80" }
  ```

  pip ignores `tool.uv.sources`; in the image the token install already satisfies
  the unversioned requirement, so `pip install .` performs no network fetch.
- Add `avior-add-rating = "avior_dedup.add_rating.cli:main"` to `[project.scripts]`.
- If `uv` is installed, run `uv lock`; the workspace currently has no `uv` binary,
  so leaving `uv.lock` untouched is acceptable (the next `uv sync` re-locks).

`Dockerfile`:

- Change `ARG MOVIE_NFO_LIB_REF=v1.0.9` to `v1.0.80`.
- After the token install add `ENV MOVIE_NFO_LIB_REF=${MOVIE_NFO_LIB_REF}` so the
  UI can display the library ref.

No new port, volume, service or compose file.

### 2. Pipeline package `src/avior_dedup/add_rating/`

Copy these files verbatim from `C:/repos/add_rating-ui/src/` into
`src/avior_dedup/add_rating/`:

`cli.py`, `config.py`, `scanner.py`, `processing.py`, `ratings.py`, `plot.py`,
`rescrape.py`, `helpers.py`.

Their relative imports (`from .config import ...`, `from .processing import ...`)
already match the new package. Add `src/avior_dedup/add_rating/__init__.py` with a
one-line docstring (`"""add_rating pipeline: NFO ratings/plot/scrape updates."""`).
Do not refactor imports or logic.

Then delete the legacy NFO-creation path exactly as follows:

- `config.py`: remove fields `create_missing_nfo`, `create_missing_nfo_skip_series`
  and their two `RunConfig(...)` arguments from `to_run_config()`. Every other
  field and mapping stays.
- `cli.py`:
  - Add `from avior_dedup.permissions import apply_runtime_umask` and call
    `apply_runtime_umask()` as the first statement of `main()` (the standalone app
    relied on the Node server's `process.umask(0)`; this subprocess needs its own).
  - Remove both `--create-missing-nfo*` arguments.
  - Remove the whole `if cfg.create_missing_nfo:` banner/ignored-flag block in
    `main()`. The `RunConfig` conversion, selftest exit and LLM preflight stay.
- `scanner.py`:
  - Remove the module docstring mention of `create_missing_nfo_from_mkv`.
  - Remove the "Special mode" paragraph from `search_path`'s docstring.
  - Remove the four `create_*_count` counters, the `if cfg.create_missing_nfo:`
    deprecated-exit block inside the walk, the `if cfg.create_missing_nfo:`
    summary branch (keep the plain `Processed {processed_count} .nfo files`
    summary), and the function `create_missing_nfo_from_mkv`.
  - Keep every other branch (recursive walk, ignored dirs, rename, orphan
    removal, `addrating2xmlfile`, API-limit handling) unchanged.

Acceptance for this step: `grep -rn "create_missing_nfo" src/avior_dedup/add_rating`
returns nothing.

### 3. Schemas — `src/avior_dedup/server/schemas.py`

Add (`Field` is already imported in that module):

```python
class AddRatingRequest(BaseModel):
    source_dir: str
    output_file: str = "rating_output.txt"
    flags: list[str] = Field(default_factory=list)


class SourceDirCreate(BaseModel):
    path: str
```

No `AddRatingJobStatus` model: the WS sends plain dicts
(`{"type": "log", ...}` / `{"type": "status", ...}`) and `GET /runs/{run_id}`
returns the history row, so a status model would be dead code.

### 4. History and run log — `src/avior_dedup/server/history.py`

Extend `_SCHEMA` with:

```sql
CREATE TABLE IF NOT EXISTS run_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL,
    line TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_run_log_run ON run_log (run_id, id);

CREATE TABLE IF NOT EXISTS add_rating_source_dirs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    path TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL
);
```

Add functions (same connection/style as existing ones, use `_now()`):

- `update_params(run_id: int, params: dict[str, Any]) -> None` — rewrite the
  `params` JSON column.
- `append_run_log(run_id: int, line: str) -> None`.
- `list_run_log(run_id: int) -> list[str]` — `ORDER BY id`.
- `list_result_lines(patterns: list[str]) -> list[dict[str, Any]]` — rows
  `{"run_id": int, "line": str}` where `line LIKE '%<pattern>%'` for any pattern,
  `ORDER BY run_id DESC, id`.
- `add_source_dir(path: str) -> dict[str, Any]` — insert, return `{"id","path"}`;
  duplicate raises `sqlite3.IntegrityError` (caller maps it to HTTP 409).
- `list_source_dirs() -> list[dict[str, Any]]` — `ORDER BY id`.
- `delete_source_dir(dir_id: int) -> bool`.

Do not change existing table columns. Extend the two existing deleters so no
orphan `run_log` rows survive (they would keep appearing in
`GET /results` pointing at deleted runs):

- `delete_run(run_id)` additionally executes `DELETE FROM run_log WHERE run_id = ?`.
- `clear_runs(module)` additionally deletes the `run_log` rows of the runs it
  removes (for `module='add_rating'` or the unfiltered "all" case).


### 5. API router — new `src/avior_dedup/server/addrating_routes.py`

Router `APIRouter(prefix="/api/addrating", tags=["addrating"])`.

**Important:** do not import the pipeline package at module import time. The route
module must only import `os`, `sys`, `subprocess`, `threading`, `asyncio`,
`concurrent.futures.ThreadPoolExecutor`, FastAPI, `avior_dedup.config`,
`avior_dedup.server.history`, the schemas above. The CLI runs as a subprocess.

Module state:

```python
_executor = ThreadPoolExecutor(max_workers=1)
_runs: dict[int, _ArRun] = {}
_active_run_id: int | None = None
_start_lock = threading.Lock()
```

`_ArRun` (dataclass; `run_id`, `state`, `loop` are required, the rest defaults,
so `start_add_rating_job` can construct it before the process exists):
`run_id: int`, `state: str`, `loop: asyncio.AbstractEventLoop`,
`process: subprocess.Popen | None = None`, `error: str | None = None`,
`cancelled: bool = False`, `queues: list[asyncio.Queue] = field(default_factory=list)`
(`dataclasses.field`).

Helpers:

- `next_free_output_file(source_dir: str, name: str) -> str` — return
  `os.path.join(source_dir, name)` if it does not exist; otherwise try
  `<stem>_001<ext>`, `<stem>_002<ext>`, … (format `{i:03d}`). Strip any directory
  part from `name` with `os.path.basename` first.
- `_broadcast(run, message: dict) -> None` — iterate queues and
  `loop.call_soon_threadsafe(q.put_nowait, message)`.
- `_run(run_id, source_dir, output_file, log_path, flags) -> None` (thread):

  ```python
  args = [sys.executable, "-m", "avior_dedup.add_rating.cli",
          source_dir, output_file, "--log-file", log_path, *flags]
  env = {**os.environ, "PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8"}
  ```

  First: if `run.cancelled` is already set (cancel arrived before the worker
  spawned the process), skip `Popen` entirely and finish the run as
  `"cancelled"` — otherwise a cancelled run would still execute to completion
  and only be relabelled afterwards.

  Otherwise:

  ```python
  proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          text=True, encoding="utf-8", errors="replace", bufsize=1, env=env)
  run.process = proc
  ```

  Read `proc.stdout` line by line; strip trailing newline; skip empty lines and
  any line starting with `__STATUS__`; append to `history.append_run_log`, send
  `{"type": "log", "line": line}`. After the loop:
  - `state = "cancelled"` when `run.cancelled`, else `"completed"` when
    `returncode == 0`, else `"failed"` with `run.error = f"exit code {proc.returncode}"`.
  - `history.finish_run(run_id, state, {"output_file": output_file, "log_path": log_path})`.
  - set `run.state`, `run.process = None`; broadcast
    `{"type": "status", "state": state, "error": run.error}`.
  - in `finally`: under `_start_lock`, set `_active_run_id = None`
    (declare `global _active_run_id`).
  - `OSError` while spawning → `state="failed"`, `error=str(exc)`,
    `history.finish_run(run_id, "failed", {"error": str(exc)})`, broadcast status.

- `start_add_rating_job(req: AddRatingRequest) -> int` (called from the async
  route and from the history rerun handler):
  1. `source_dir = os.path.abspath(req.source_dir.strip())`; raise
     `HTTPException(400, "Source directory does not exist: ...")` if not a dir.
  2. Raise `HTTPException(400, "TMDB_API_KEY is not set")` when the env var is
     empty/absent (the standalone app exited the whole process; this server keeps
     dedup/searchmove alive and only rejects the add-rating start).
  3. `output_file = os.path.join(source_dir, os.path.basename(req.output_file or "rating_output.txt"))`.
  4. `with _start_lock:` — raise
     `HTTPException(409, "An add-rating job is already running")` when
     `_active_run_id is not None`; then, still inside the lock:
     - `params = {"source_dir": source_dir, "output_file": output_file, "flags": list(req.flags)}`
     - `run_id = history.record_run("add_rating", "run", params)`
     - `log_path = str(config.config_dir() / f"addrating_{run_id}.log")`
     - `params["log_file"] = log_path`; `history.update_params(run_id, params)`
     - `_active_run_id = run_id`
     - `_runs[run_id] = _ArRun(run_id=run_id, state="running",
       loop=asyncio.get_running_loop())`
     - `_executor.submit(_run, run_id, source_dir, output_file, log_path, params["flags"])`
  5. Return `run_id`.

  `_run` clears `_active_run_id` under `_start_lock` in its `finally`.

Routes:

| Method/path | Behavior |
|---|---|
| `POST /jobs` | `start_add_rating_job`, return `{"job_id": str(run_id)}`, 201 |
| `GET /runs/{run_id}` | 404 when no history row **or the row's module is not `add_rating`** (a dedup/searchmove run id must not be served here); `{"run": <history row>, "lines": history.list_run_log(run_id)}` |
| `GET /results` | `{"results": history.list_result_lines(RESULT_PATTERNS)}` |
| `DELETE /runs/{run_id}` | 404 if no live entry; 409 if `entry.state != "running"`; else set `cancelled=True` and, when `entry.process is not None`, `process.kill()` inside `try/except ProcessLookupError`; 204 either way (`process is None` means the worker has not spawned yet — the pre-spawn check in `_run` then finishes as cancelled) |
| `GET /info` | `{"movie_nfo_lib": os.getenv("MOVIE_NFO_LIB_REF"), "ollama_base_url": ..., "ollama_model": ..., "ollama_model_fallback": ..., "llm_models": "ollama_instance=<model or ->, fallback_ollama_instance=<fallback or model or ->"}` |
| `GET /source-dirs` | `{"dirs": history.list_source_dirs()}` |
| `POST /source-dirs` | body = `SourceDirCreate`; 400 if blank; 409 on `sqlite3.IntegrityError`; 201 `{"dir": ...}` |
| `DELETE /source-dirs/{id}` | 404 if `delete_source_dir` returns False; 204 |
| WS `/ws/runs/{run_id}` | see below |

`RESULT_PATTERNS = ["UPDATED:", "ADDED", "CHANGED DEFAULT:", "REMOVED: <rating", "NO RATING FOUND:", "LOW SCORE:", "RESCRAPE", "OK:\t", "RATINGS:"]`.

WebSocket `/ws/runs/{run_id}`:

1. Look up the history row; when missing, `await websocket.close(code=4004)`
  (searchmove pattern) and return.
2. `await websocket.accept()`.
3. If the run is not live or its state is not `running`: send
   `{"type": "status", "state": <history row status>, "error": null}` and close.
4. Otherwise — subscribe **first**, then replay: register an
   `asyncio.Queue` on `_ArRun.queues`, then send every persisted line as
   `{"type": "log", "line": ...}` from `history.list_run_log`. A line written
   between replay and subscription cannot be lost this way; a duplicate line
   is possible and accepted (client just appends).
5. Forward queue messages, remove the queue in `finally`, stop on
   `WebSocketDisconnect`, and close after sending a `status` message whose
   state is not `running`.

### 6. Wire into the server — `src/avior_dedup/server/server.py`

- Import `AddRatingRequest`, the router and `start_add_rating_job`.
- `app.include_router(addrating_router)` next to the searchmove router.
- Extend `rerun_from_history`:

```python
if run["module"] == "add_rating":
    params = dict(run["params"])
    params.pop("log_file", None)
    params["output_file"] = next_free_output_file(
        params["source_dir"], params.get("output_file") or "rating_output.txt"
    )
    return {"job_id": str(_start_add_rating_job(AddRatingRequest(**params)))}
```

The `mode` override stays ignored for this module. `AddRatingRequest(**params)`
rejects unknown keys; `params` therefore holds exactly `source_dir`,
`output_file`, `flags`.

### 7. Frontend

`frontend/src/types.ts` — add:

```ts
export interface AddRatingRequest { source_dir: string; output_file: string; flags: string[] }
export interface AddRatingInfo {
  movie_nfo_lib: string | null
  ollama_base_url: string | null
  ollama_model: string | null
  ollama_model_fallback: string | null
  llm_models: string
}
```

Runs reuse the existing `RunHistoryEntry` type; do not add an empty
`extends` alias or a `AddRatingRunLogLine` wrapper (WS log messages are
`{ type: 'log', line: string }` inline types).

`frontend/src/router.ts` — add (no `props: true`; the detail view reads
`useRoute().params.id`):

```ts
{ path: '/addrating', name: 'addrating', component: AddRatingView },
{ path: '/addrating/runs', name: 'addrating-runs', component: AddRatingRunsView },
{ path: '/addrating/runs/:id', name: 'addrating-run', component: AddRatingRunDetailView },
```

`frontend/src/App.vue` — add a third nav group after Search & Move:
subheader `Add Rating`, items `New run` (`to="/addrating"`, icon
`mdi-star-plus`), `Runs` (`to="/addrating/runs"`, icon `mdi-format-list-bulleted`).
No separate menu tree or brand.

`frontend/vite.config.ts` — before the `/api` HTTP entry add
`'/api/addrating/ws': { target: 'http://127.0.0.1:8642', ws: true }`.

New files:

**`frontend/src/components/AddRatingForm.vue`**
- Props none; emits `start: [AddRatingRequest]`.
- Source field is a `v-combobox` bound to `/api/addrating/source-dirs`
  (`{dirs: [{id, path}]}`), with buttons "Save path" (POST; ignore 409) and
  "Remove" (DELETE selected stored id).
- Output file `v-text-field`, default `rating_output.txt`.
- Boolean flags exactly this list (all default `false`, incl. destructive ones):
  `--all-nfo-ok`, `--nfostatus-reset`, `--print-score`,
  `--print-recognized-meta-data`, `--print-change-reason`,
  `--use-plot-similarity`, `--write-plot-comparison-data`,
  `--enable-rescraping`, `--update-nfo`, `--recursive`, `--remove-ratings`,
  `--remove-orphan-md`, `--yearless-fallback`, `--multilevel-query`.
  Pre-check only `--use-plot-similarity`, `--write-plot-comparison-data`,
  `--print-score` (source UI defaults).
  `--multilevel-query` is disabled while `--enable-rescraping` is off and is
  cleared when rescraping is switched off.
- Numeric flags: `--max-days` (`0`), `--max-days-plot` (`60`),
  `--low-score-threshold` (`12`), `--year-diff-threshold` (`2`),
  `--plot-min-words` (`10`), `--llm-candidate-min-score` (`3`). Empty field = flag
  omitted.
- Free-text "Additional flags" field, split on whitespace.
- On submit build `flags` in the form's declaration order, then numeric flags as
  `[flag, value]`, then extra tokens; emit with trimmed `source_dir` and
  `output_file`.

**`frontend/src/composables/useAddRating.ts`**
- `start(req)`: `POST /api/addrating/jobs`; on non-OK throw with `detail`;
  return the string `job_id`.
- `cancel(runId)`: `DELETE /api/addrating/runs/{id}`.
- `retry(runId)`: `POST /api/history/{id}/rerun` with `{}`; return the new
  `job_id`.
- `loadRun(runId)`: `GET /api/addrating/runs/{id}`.
- `streamRun(runId, onLine, onStatus)`: open
  `ws(s)://<host>/api/addrating/ws/runs/{runId}`, parse JSON, dispatch
  `type === 'log'` → `onLine(message.line)`, `type === 'status'` → `onStatus`
  and close.

**`frontend/src/views/AddRatingView.vue`**
- Shows `AddRatingInfo` block (fetches `/api/addrating/info`): `movie_nfo_lib`
  and `llm_models`.
- Contains `AddRatingForm`; on `start` → `useAddRating.start`, then
  `router.push('/addrating/runs/' + job_id)`. Errors in a `v-alert`.

**`frontend/src/views/AddRatingRunsView.vue`**
- Loads `GET /api/history?module=add_rating`.
- Table: ID (link to detail), source, output file, status chip
  (`completed`=success, `failed`=error, `cancelled`=warning, else info), created,
  flags (`params.flags.join(' ')`).
- "Repeat" button per row (not for `running`) → `useAddRating.retry`, navigate to
  the new run detail.
- Refresh button; empty state.

**`frontend/src/views/AddRatingRunDetailView.vue`**
- Loads run + lines via `loadRun`. If state is `running`, open `streamRun` and
  append lines; update state on status.
- Displays status chip, source dir, output file, flags, created/finished.
- Framed log: `<v-sheet>` + `<pre class="addrating-log">` with the lines,
  auto-scroll to bottom on append, message "Waiting for output…" when empty.
- Buttons: Cancel while running (`DELETE`), Repeat when not running
  (`POST /api/history/{id}/rerun`, navigate to new run).
- Scoped style: `.addrating-log { max-height: 60vh; overflow: auto;
  white-space: pre-wrap; word-break: break-word; font-size: .8rem;
  margin: 0; padding: 12px; }`.

No separate results page: the per-run log contains the result lines, and
`GET /api/addrating/results` exists for parity but is not linked in the UI.

### 8. Tests

Port, with import paths changed to `avior_dedup.add_rating.processing`:

- `C:/repos/add_rating-ui/tests/test_changed_tags.py` → `tests/test_add_rating_changed_tags.py`
- `C:/repos/add_rating-ui/tests/test_score_tags.py` → `tests/test_add_rating_score_tags.py`

Do not port `test_metadata.py` / `test_text_utils.py` (they test the external
library) or `rescrape_3films_check.py` (script, needs network).

New tests:

- `tests/test_add_rating_selftest.py` — call
  `run_log_description_selftest("test-data/add_rating/extraction of description")`
  and assert `True`.
- `tests/test_add_rating_config.py` — `AddRatingConfig().to_run_config()` maps
  fields; `remove_ratings`, `nfostatus_reset`, `remove_orphan_md` default `False`;
  parser rejects `--create-missing-nfo` and `--create-missing-nfo-skip-series`
  (`pytest.raises(SystemExit)`).
- `tests/test_add_rating_history.py` — reuse the fixture style of
  `tests/test_server_history.py`: append/list run log order, `update_params`,
  result-line filtering, source-dir add/duplicate/list/delete.
- `tests/test_add_rating_routes.py` — deterministic one-job/cancel proof
  without spawning the real CLI: build a fresh `FastAPI()` app, include the
  router, and use `fastapi.testclient.TestClient` with
  `AVIOR_DEDUP_CONFIG_DIR` monkeypatched to `tmp_path` and `TMDB_API_KEY`
  monkeypatched. Monkeypatch `addrating_routes._run` with a stub that blocks
  on a `threading.Event` until the test releases it. Assert:
  - first `POST /api/addrating/jobs` (source_dir = `tmp_path`) → 201;
  - second `POST` → 409;
  - `GET /runs/<id>` returns the run with `lines: []`;
  - `GET /runs/<id>` for a dedup history row → 404;
  - `DELETE /runs/<id>` → 204, then releasing the stub finishes the run as
    `cancelled` in history;
  - `POST /source-dirs` twice with the same path → 201 then 409.
  Reset `addrating_routes._active_run_id = None` and clear `_runs` in the
  test teardown so other tests are unaffected.

Fixtures are already present under `test-data/add_rating/`; do not copy anything
from `C:/repos/add_rating-ui/Test`.

### 9. Documentation

- `README.md`: add an "Add Rating" module paragraph (what it does, CLI entry
  `avior-add-rating`), the new env vars (`TMDB_API_KEY` required for add-rating
  jobs; `OMDB_API_KEY`, `OLLAMA_BASE_URL`, `OLLAMA_MODEL`,
  `OLLAMA_MODEL_FALLBACK`, `OLLAMA_REASONING_EFFORT`, `OLLAMA_NUM_CTX` passed to
  the library), history module name `add_rating` in
  `/config/run_history.sqlite`, log location
  `<config_dir>/addrating_<run_id>.log`, and that `rating_output*.txt` /
  `*.plot.txt` stay in the media tree.
- `Ingest_add_rating/README.md`: replace "Everything an agent needs to move…"
  with a one-line note that the merge is implemented, followed by the existing
  reference links.

- `Ingest_add_rating/ADD_RATING_INTEGRATION_PLAN.md` (this plan, saved into the
  repo by the owner) stays in place and is committed together with the module.

## Critical files & anchors

| File | Anchor | Why |
|---|---|---|
| `src/avior_dedup/server/server.py` | `rerun_from_history`, `include_router(searchmove_router)` | Module wiring and generic rerun branch |
| `src/avior_dedup/server/history.py` | `_SCHEMA`, `record_run` | New `run_log` / source-dir tables and helpers |
| `src/avior_dedup/server/searchmove_routes.py` | whole file | Pattern for router-local job storage + WS |
| `C:/repos/add_rating-ui/src/cli.py` | `build_parser`, `main` | Flag surface and the block to delete |
| `C:/repos/add_rating-ui/src/scanner.py` | `search_path`, `create_missing_nfo_from_mkv` | Removed legacy branches |

## Verification

Run from `C:/repos/avior-dedup` (Windows, `.venv` interpreter):

```bash
.venv/Scripts/python.exe -m pytest -q
```

Expect all tests green, including the ported and new add-rating tests.

```bash
.venv/Scripts/python.exe -m avior_dedup.add_rating.cli \
  --selftest-log-extraction \
  --selftest-dir "test-data/add_rating/extraction of description"
```

Expect `SELFTEST SUMMARY: total=7, passed=7, failed=0` and exit code 0.

```bash
cd frontend && npm run build
```

Expect a successful `vue-tsc -b && vite build`.

Manual API check (server running via `avior-dedup-server`):

```bash
curl -s -o /dev/null -w "%{http_code}" -X POST localhost:8642/api/addrating/jobs \
  -H 'Content-Type: application/json' \
  -d '{"source_dir":"/nonexistent","output_file":"rating_output.txt","flags":[]}'
```

Expect `400`. With a valid source dir and no `TMDB_API_KEY`, expect `400` with
`TMDB_API_KEY is not set`. The 409 one-job limit and the cancel path are proven
deterministically by `tests/test_add_rating_routes.py` — do not try to hit 409
via curl against a real pipeline run (a real run may finish before the second
POST).

Manual UI proof: open `/addrating`, start a run against
`test-data/add_rating/extraction of description`, confirm navigation to
`/addrating/runs/<id>`, live log lines, final status, then `Runs` lists it and
`Repeat` creates a new run writing `rating_output_001.txt` in the source
directory (a run against the fixture directory mutates it, so copy the fixture
directory to a temp path first).

Docker: cannot be built locally (no daemon); verify in Komodo that
`MOVIE_NFO_LIB_REF=v1.0.80` resolves and `/config/addrating_*.log` is writable.

## Assumptions & contingencies

- The installed `movie-metadata` distribution reports `1.0.0`; therefore the
  pyproject requirement is unversioned and the release tag lives in
  `[tool.uv.sources]` and the Dockerfile `ARG`. If `uv lock` is available, run
  it; otherwise leave `uv.lock` stale (the next `uv sync` re-locks).
- The server must not exit when `TMDB_API_KEY` is missing (unlike the standalone
  app), because it also hosts dedup/searchmove. The job start is rejected with
  HTTP 400 instead; if the owner prefers a startup failure, change that single
  check in `start_add_rating_job`.
- `run_id` doubles as the UI job id (`job_id` string). If a future requirement
  needs multiple concurrent add-rating jobs, the one-at-a-time guard and this
  mapping must be revisited together.
- The pipeline is launched with `sys.executable`, not `python`, so the server's
  virtualenv is used. If a deployment image lacks the package on that
  interpreter, the run fails with the captured `No module named …` line.
- The WS handshake subscribes before replaying the persisted log, so a line can
  appear twice on connect; missed lines are impossible, duplicates are accepted
  (the standalone SSE had the same property).
- Extra free-text flags are appended after `--log-file`, and argparse takes the
  last occurrence, so a user-entered `--log-file` in "Additional flags" would
  redirect the global log. Same ordering as the standalone app; accepted.
