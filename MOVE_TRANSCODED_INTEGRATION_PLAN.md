# move_transcoded integration into avior-dedup

## Context

`C:/repos/move_transcoded` is a standalone app (Python package + FastAPI backend
+ Vue UI) that moves avior-go transcodes from `transcoded/` into the tv media
pool, groups loose series, and provides plan review, apply/undo, case-duplicate
merging, per-episode dir collapsing, a config editor and reports. It becomes
the fifth avior-dedup module (`dedup`, `searchmove`, `add_rating`, `scraper`,
`move_transcoded`) following the add_rating integration: one service, one
image, one history database, module UI under a nav group, CLI preserved.

Repo facts that shape the plan: the CLI already covers every job kind
(`scan`/`apply`/`undo`/`--merge-duplicates`/`--collapse-episode-dirs`), its
logger prints timestamped lines to stdout **and** appends to `cfg.log_file`
(scraper convention), and the web backend's per-kind workers are thin wrappers
around those same CLI calls. Running the CLI as a subprocess therefore
reproduces the module exactly, with the avior runner pattern (stdout →
run history → WebSocket).

All avior-dedup paths are relative to `C:/repos/avior-dedup`.

## Approach

### 0. Branch

```bash
git switch -c feat/movetranscoded-integration
```

Base is `main` (HEAD `0d525bb`): it contains the shared `run_log` table, the
add_rating/scraper routers, the module config layout and the compose stack.
Leave the untracked plan files untouched.

### 1. Module package `src/avior_dedup/move_transcoded/`

Copy verbatim from `C:/repos/move_transcoded/src/move_transcoded/`:
`classify.py`, `cleanup.py`, `config_api.py`, `plan.py`, `pool.py`,
`series.py`, `transfer.py`, `mover.py`.

Do **not** copy `permissions.py` (identical to `avior_dedup.permissions`),
`version.py` (commit/version come from avior), `jobs.py` and `web.py` (the
avior router replaces both; the CLI subprocess replaces the web workers).

`config.py` — two edits:

1. Replace the module constants

```python
REPO_ROOT: Path = Path(__file__).resolve().parents[2]
CONFIG_PATH: str = str(REPO_ROOT / "config.yaml")
```

with functions backed by the avior config dir:

```python
BUNDLED_CONFIG = Path(__file__).with_name("default_config.yaml")
CONFIG_ENV = "AVIOR_DEDUP_MOVE_TRANSCODED_CONFIG"

def module_data_dir() -> Path:
    """<config_dir>/move_transcoded, created on demand (relative-path base)."""
    from avior_dedup import config as app_config
    path = app_config.config_dir() / "move_transcoded"
    path.mkdir(parents=True, exist_ok=True)
    return path

def default_config_path() -> str:
    """Config path: env override, else <config_dir>/move_transcoded/config.yaml.

    Seeds the bundled default_config.yaml when the target does not exist yet.
    """
    env = os.getenv(CONFIG_ENV)
    if env:
        return env
    target = module_data_dir() / "config.yaml"
    if not target.exists():
        import shutil
        shutil.copy2(BUNDLED_CONFIG, target)
    return str(target)
```

2. Keep the `Config` dataclass, `load_config` and all rule defaults unchanged.

Copy `config.yaml` from the standalone repo root to
`src/avior_dedup/move_transcoded/default_config.yaml` unchanged (absolute
container paths `/media`, `/state/...`, `/dvbms/config/searches.xml`).

`main.py` → `cli.py`, with these edits:

- `from avior_dedup.permissions import apply_runtime_umask` instead of
  `.permissions` (drop the local copy). `apply_runtime_umask()` stays the first
  statement of `main()`; the umask env var is now `AVIOR_DEDUP_UMASK` instead of
  `MOV_FROM_TRANSCODED_UMASK` (same default 0o000, unused in the deployment).
- `from .config import default_config_path, load_config, module_data_dir`
  instead of `CONFIG_PATH, REPO_ROOT, load_config`.
- Parser: `--config` default becomes `default_config_path()` and its help text
  shows that value; add
  `--undo-file PATH` (`help="undo history file for --undo (default: undo_file from the config)"`).
- `main()`: `log = make_logger(str(module_data_dir() / cfg.log_file))`,
  `plan_path = str(module_data_dir() / cfg.plan_file)`,
  `undo_path = str(module_data_dir() / cfg.undo_file)` — absolute config paths
  are unaffected by `Path.__truediv__`; relative ones now resolve inside the
  module config dir instead of the repo checkout.
- `undo` branch: `undo_path = args.undo_file or undo_path` before `apply_plan`.
- Version line: replace `describe_version()` with
  `f"avior-dedup {importlib.metadata.version('avior-dedup')} (commit {os.getenv('GIT_HASH', 'unknown')})"`;
  drop the `.version` import. Add `import importlib.metadata`.
- Merge and collapse branches: after
  `summary = merge_duplicates(...)` / `summary = collapse_episode_dirs(...)` add
  the guard the web worker used:

```python
if summary.get("indistinct_groups"):
    print(
        f"ERROR: merge aborted: {summary['indistinct_groups']} group(s) resolve "
        "to one directory (case-insensitive view) — nothing was changed",
        file=sys.stderr,
    )
    return 1
```

(For the collapse branch keep the same message text; it is the existing web
behavior.)

`__init__.py`:

```python
"""move_transcoded — transfer and series grouping for the tv media pool.

Ported from the standalone move_transcoded app; CLI unchanged, web layer
replaced by the avior router.
"""
```

`__main__.py`:

```python
"""Ermöglicht den Einstieg per `python -m avior_dedup.move_transcoded`."""
from avior_dedup.move_transcoded.cli import main

raise SystemExit(main())
```

`pyproject.toml`: add `avior-move-transcoded = "avior_dedup.move_transcoded.cli:main"`
to `[project.scripts]`. No new runtime dependencies (PyYAML/FastAPI/pydantic
already present).

### 2. API router — new `src/avior_dedup/server/movetranscoded_routes.py`

`router = APIRouter(prefix="/api/movetranscoded", tags=["movetranscoded"])`.
Module state identical to `add_rating`/`scraper`:

```python
_executor = ThreadPoolExecutor(max_workers=1)
_runs: dict[int, _MtRun] = {}
_active_run_id: int | None = None
_start_lock = threading.Lock()
```

`_MtRun`: `run_id: int`, `state: str`, `loop: asyncio.AbstractEventLoop`,
`process: subprocess.Popen | None = None`, `error: str | None = None`,
`cancelled: bool = False`, `queues: list[asyncio.Queue] = field(default_factory=list)`.

Constants:

```python
KINDS = ("scan", "apply", "undo", "merge_check", "merge_apply",
         "collapse_check", "collapse_apply")
```

Import the ported pipeline lazily inside handlers/job start
(`from avior_dedup.move_transcoded.config import default_config_path, load_config`)
so the router module stays importable without the pipeline.

`_config_path() -> str` returns
`os.getenv("AVIOR_DEDUP_MOVE_TRANSCODED_CONFIG") or default_config_path()`.

`_configured_path(path: str) -> str` — copy of the standalone helper:
absolute paths (POSIX or `ntpath`) pass through, otherwise
`str(module_data_dir() / path)`.

Every endpoint that reads the config (`/plan`, `/plan-files/*`, `/undo-history`,
`/merge-report`, `/collapse-report`) maps `OSError`/`ValueError` from
`load_config` to `HTTPException(422, f"Configuration invalid: {exc}")`.

`_job_flags(kind: str, only: str | None, undo_file: str | None) -> list[str]`:

| kind | flags |
|---|---|
| `scan` | `[]` |
| `apply` | `["--apply"]` |
| `undo` | `["--undo"]` + `["--undo-file", undo_file]` when set |
| `merge_check` | `["--merge-duplicates"]` + `["--merge-only", only]` when set |
| `merge_apply` | `["--merge-duplicates", "--apply"]` + `["--merge-only", only]` when set |
| `collapse_check` | `["--collapse-episode-dirs"]` |
| `collapse_apply` | `["--collapse-episode-dirs", "--apply"]` |

`_run(run_id: int, config_path: str, kind: str, flags: list[str])` (thread):

```python
argv = [sys.executable, "-m", "avior_dedup.move_transcoded",
        "--config", config_path, *flags]
env = {**os.environ, "PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8",
       "APP_COMMIT": os.getenv("GIT_HASH", "")}
```

Behaviour identical to `scraper_routes._run`: skip spawn when `run.cancelled`
is already set (state `cancelled`); Popen with `stdout=PIPE`,
`stderr=STDOUT`, `text=True`, `encoding="utf-8"`, `errors="replace"`,
`bufsize=1`; per line: `rstrip("\r\n")`, skip empty and `__STATUS__`-prefixed
lines, `history.append_run_log`, broadcast `{"type": "log", "line": line}`.
After `proc.wait()`: `cancelled` → `cancelled`; `returncode == 0` →
`completed`; else `failed` with `run.error = f"exit code {proc.returncode}"`.
`OSError` on spawn → `failed`, `run.error = str(exc)`. In `finally`:
`history.finish_run(run_id, state, {"kind": kind, "flags": flags})`, broadcast
status, clear `_active_run_id` under `_start_lock`.

`start_move_transcoded_job(req: MoveTranscodedRequest) -> int`:

1. `kind = req.kind`; unknown → `HTTPException(400, "unknown job kind")`.
2. `config_path = _config_path()`; `load_config(config_path)` raising
   `OSError`/`ValueError` → `HTTPException(400, f"Configuration invalid: {exc}")`
   (the standalone app refused to start; the shared server must not die for one
   module, so the check moves to job start).
3. `undo_file` must exist when given: `HTTPException(404, "undo history file not found")`.
4. Under `_start_lock`: 409 `"A move_transcoded job is already running"` when
   active; `run_id = history.record_run("move_transcoded", kind, {"kind": kind, "only": req.only, "undo_file": req.undo_file, "flags": flags})`;
   set `_active_run_id`; create `_MtRun(run_id=run_id, state="running", loop=asyncio.get_running_loop())`;
   submit `_run(run_id, config_path, kind, flags)`.

Routes:

| Method/path | Behavior |
|---|---|
| `POST /jobs` | body `MoveTranscodedRequest`; 201 `{"job_id": str(run_id)}` |
| `GET /runs/{run_id}` | 404 when missing or `module != "move_transcoded"`; `{"run": row, "lines": history.list_run_log(run_id)}` |
| `DELETE /runs/{run_id}` | 404 when no live entry; 409 when not running; else `cancelled=True` and `process.kill()` guarded by `process is not None` + `ProcessLookupError`; 204 |
| `GET /status` | `{"status": "ok", "application": "move_transcoded", "version": importlib.metadata.version("avior-dedup"), "commit": os.getenv("GIT_HASH"), "config_path": _config_path(), "last_job": runs[0] if (runs := history.list_runs("move_transcoded", limit=1)) else None}` |
| `GET /plan` | port of the web handler: `load_config(_config_path())`, `_configured_path(cfg.plan_file)`; missing file → `{"entries": [], "transfer": 0, "organize": 0}`; else `read_plan` → entry dicts + phase counts |
| `GET /plan-files/{name}` | allowed names `("moveplan", "to_be_moved", "moveplan_serie", "moveplan_dok", "moveplan_krimi", "moveplan_musikvideos", "moveplan_org_krimi", "moveplan_org_serie")`, else 404 `"unknown plan file"`; missing file → `{"name": name, "content": ""}` |
| `PUT /plan-files/{name}` | body `{"content": str}` (422 when not a string); atomic write via `path.with_name(f".{path.name}.tmp")` + `os.replace`; returns `{"status": "saved", "path": str(path), "lines": len(content.splitlines())}` |
| `PATCH /plan` | body `dict[str, bool]`; 422 non-bool values; 409 `"plan changed; rescan before editing"` when an id is unknown; `write_plan`; `{"updated": n}` |
| `GET /undo-history` | `{"files": [...]}`: `undo_*.txt` in the undo dir newest-first, current `undo.txt` first when it exists |
| `GET /merge-report` | `{"report_path", "summary_path", "report", "summary"}` from `report_paths(sibling_path(undo, "merge_undo.txt"))`; unreadable → `""` |
| `GET /collapse-report` | same with `"collapse_undo.txt"` / `report_paths(..., "collapse")` |
| `GET /config` | `{"data": dict, "yaml": raw}` via `load_config_document(config_path)`; invalid YAML/unknown keys → 422 `detail=str(exc)`, `OSError` → 500 |
| `POST /config/validate` | body `{"yaml": str}`; `validate_config_yaml` → `{"status": "valid"}` or 422 |
| `PUT /config` | body `{"yaml": str}`; `save_config_yaml` → `{"status": "saved", "media_root": cfg.media_root}` or 422 |
| `WS /ws/runs/{run_id}` | same handshake as scraper: 4004 when missing/foreign, replay persisted lines, live stream, final status |

### 3. Wire into the server — `src/avior_dedup/server/server.py`

- Import `MoveTranscodedRequest`, `movetranscoded_router`,
  `start_move_transcoded_job as _start_move_transcoded_job`.
- `app.include_router(movetranscoded_router)` after the scraper router.
- Extend `rerun_from_history`:

```python
if run["module"] == "move_transcoded":
    params = dict(run["params"])
    params.pop("flags", None)  # re-derived on start, not a request field
    return {"job_id": str(_start_move_transcoded_job(MoveTranscodedRequest(**params)))}
```

### 4. Schemas — `src/avior_dedup/server/schemas.py`

Add next to the Scraper block:

```python
class MoveTranscodedRequest(BaseModel):
    kind: str
    only: str | None = None
    undo_file: str | None = None
```

### 5. Frontend

`frontend/package.json`: add `"yaml": "^2.6.0"` to `dependencies` (the ported
config editor serializes YAML client-side; run `npm install`).

`frontend/src/types.ts`:

```ts
export interface MoveTranscodedJobRequest {
  kind: 'scan' | 'apply' | 'undo' | 'merge_check' | 'merge_apply' | 'collapse_check' | 'collapse_apply'
  only?: string | null
  undo_file?: string | null
}

export interface MoveTranscodedStatus {
  status: string
  application: string
  version: string | null
  commit: string | null
  config_path: string
  last_job: RunHistoryEntry | null
}

export interface MoveTranscodedConfig { data: Record<string, unknown>; yaml: string }
export interface MoveTranscodedPlan { entries: Array<Record<string, unknown>>; transfer: number; organize: number }
export interface MoveTranscodedReport { report_path: string; summary_path: string; report: string; summary: string }
```

`frontend/src/composables/useMoveTranscoded.ts` — `start(kind, payload)`,
`cancel`, `loadRun`, `loadStatus`, `loadPlan`, `loadPlanFile(name)`,
`savePlanFile(name, content)`, `loadUndoHistory`, `loadMergeReport`,
`loadCollapseReport`, `loadConfig`, `validateConfig(yaml)`,
`saveConfig(yaml)`, `streamRun` (shapes as `useScraper`, WS path
`/api/movetranscoded/ws/runs/${runId}`).

`frontend/src/components/MoveTranscodedConfigEditor.vue` — port of the
standalone `ConfigEditor.vue` (expansion panels: paths, sources, genres/targets,
series overrides, series keywords, the four rule sets; `stringify(form)` on
save; emits `save: [string]`). Keep the panel structure and labels; labels
German as in the source.

`frontend/src/views/MoveTranscodedView.vue` (New run; scan/apply/undo only —
merge and collapse live in the Duplicates view):
- loads status + undo history; header line in a `v-card variant="tonal"`:
  `Konfiguration: <config_path> · avior-dedup <version> · Commit <commit>`
  (pattern of the ScraperView info card).
- buttons, each with `window.confirm` then `start(...)` and
  `router.push('/movetranscoded/runs/<id>')`:
  - `Scan / Plan` (`scan`, confirm label "Scan / Plan")
  - `Apply` (`apply`, confirm label "Apply")
  - `Undo` (`undo`, confirm label "Undo") with a `v-select` labeled
    "Undo-Datei" over the undo-history files (`clearable`, empty → current
    `undo.txt`), sending `undo_file`
- `v-alert type="error" variant="tonal"` for failed starts (e.g. invalid
  config), `v-alert type="success" variant="tonal"` after a started job.

`frontend/src/views/MoveTranscodedPlanView.vue`:
- chips `Transfer: n`, `Reorg: n` from `GET /plan`.
- two textareas (`moveplan`, `to_be_moved`) with "Beide neu laden",
  "moveplan speichern", "to_be_moved speichern", "Komplett nach to_be_moved",
  "Markierte Zeilen kopieren" (textarea selection lines) and a multi-select of
  `planGroups = ['moveplan_serie','moveplan_dok','moveplan_krimi','moveplan_musikvideos','moveplan_org_krimi','moveplan_org_serie']`
  whose contents are appended to `to_be_moved` and saved.

`frontend/src/views/MoveTranscodedDuplicatesView.vue`:
- `v-alert type="info" variant="tonal"` with the source hint (merge/collapse
  only make sense on the container's case-sensitive filesystem; over
  SMB/Windows the run aborts without changing anything).
- `v-text-field` "Nur diese Gruppe(n) — kommagetrennt (optional)" bound to the
  `only` payload for both merge buttons.
- buttons with `window.confirm` (labels "Merge prüfen (Dry-Run)",
  "Merge anwenden", "Collapse prüfen (Dry-Run)", "Collapse anwenden"), each
  navigating to the run detail.
- two report blocks (merge, collapse): summary line as text, report body in a
  `v-sheet border` with a `<pre>` block (pattern of the run-detail log),
  refreshed on mount and after a finished run.

`frontend/src/views/MoveTranscodedConfigView.vue`:
- toggle `Structured` / `YAML`.
- Structured: `MoveTranscodedConfigEditor` with `data`; save sends
  `stringify(form)` via `saveConfig`.
- YAML: textarea bound to `yaml`; "Prüfen" → `POST /config/validate`,
  "Speichern" → `PUT /config`; show validation errors.

`frontend/src/views/MoveTranscodedRunsView.vue`: copy of
`ScraperRunsView.vue` with `module=move_transcoded`; columns ID/Kind
(`run.mode`)/Status (`v-chip` colored success/error/warning/info)/Erstellt/
Flags (`params.flags`); Repeat button (`variant="tonal"`, `mdi-repeat`) calls
the generic rerun endpoint and navigates; 5 s refresh interval; title
"Move-Transcoded-Läufe".

`frontend/src/views/MoveTranscodedRunDetailView.vue`: copy of
`ScraperRunDetailView.vue`; metadata table rows: Status (chip), Kind
(`run.mode`), Nur Gruppen (`params.only`), Undo-Datei (`params.undo_file`),
Aufrufparameter (`params.flags`), Gestartet, Beendet; framed log `<pre>` with
class `movetranscoded-log` (same scoped style as `scraper-log`); Cancel while
running, "Mit gleichen Parametern erneut starten" when finished; back link to
`/movetranscoded/runs`.

**Design integration (applies to every new view/component):** match the
existing avior-dedup look, not the standalone app: each view is a `v-card`
with `v-card-item` (`v-card-title class="text-none"` + German
`v-card-subtitle`), `v-divider`, then `v-card-text`; buttons are
`variant="tonal"` (destructive ones `color="warning"`/`color="error"`,
primary actions `color="primary"`); messages are `v-alert variant="tonal"`
instead of inline `<p>`; inputs are `density="compact"`, tables
`v-table density="compact"`; no `v-tabs` (the standalone's tabs become the
nav group entries); keep the German labels of the source app.

`frontend/src/router.ts`: add

```ts
{ path: '/movetranscoded', name: 'movetranscoded', component: MoveTranscodedView },
{ path: '/movetranscoded/runs', name: 'movetranscoded-runs', component: MoveTranscodedRunsView },
{ path: '/movetranscoded/runs/:id', name: 'movetranscoded-run', component: MoveTranscodedRunDetailView },
{ path: '/movetranscoded/plan', name: 'movetranscoded-plan', component: MoveTranscodedPlanView },
{ path: '/movetranscoded/duplicates', name: 'movetranscoded-duplicates', component: MoveTranscodedDuplicatesView },
{ path: '/movetranscoded/config', name: 'movetranscoded-config', component: MoveTranscodedConfigView },
```

`frontend/src/App.vue`: nav group after Scraper — subheader `Move Transcoded`,
items `New run` (`/movetranscoded`, `mdi-swap-horizontal`), `Runs`
(`/movetranscoded/runs`), `Plan` (`/movetranscoded/plan`, `mdi-file-tree`),
`Duplicates` (`/movetranscoded/duplicates`, `mdi-folder-multiple`), `Config`
(`/movetranscoded/config`).

`frontend/vite.config.ts`: add
`'/api/movetranscoded/ws': { target: 'http://127.0.0.1:8642', ws: true }`
before the `/api` entry.

### 6. Compose and docs

`compose.yaml`:
- environment: add `DVBMS_USER: ${DVBMS_USER:-}` and
  `DVBMS_PASS: ${DVBMS_PASS:-}`. Do **not** set
  `AVIOR_DEDUP_MOVE_TRANSCODED_CONFIG` in the stack: the code default already
  resolves to `/config/move_transcoded/config.yaml`, and an env override
  would skip the bundled-config seeding on a fresh deployment. The env var
  remains supported for one-off overrides (CLI and router both honor it).
- volumes: add `"/mnt/user/appdata/avior-dedup/move_transcoded/state:/state"`
  and `"dvbms-config-live:/dvbms/config:ro"`.
- top-level `volumes:` block:

```yaml
volumes:
  dvbms-config-live:
    driver: local
    driver_opts:
      type: cifs
      device: //192.168.178.103/Config
      o: "username=${DVBMS_USER:-},password=${DVBMS_PASS:-},ro,uid=99,gid=100,iocharset=utf8,vers=3.0"
```

- header comment: mention the new stack variables and that the live config and
  state are migrated once from `/mnt/user/appdata/move_transcoded/`
  (`config.yaml` → `/mnt/user/appdata/avior-dedup/move_transcoded/config.yaml`,
  `state/*` → `.../move_transcoded/state/`).

`README.md`:
- module list sentence gets Move Transcoded.
- new `### Move Transcoded` section: what it does, `avior-move-transcoded`
  CLI (`--apply`, `--undo`, `--merge-duplicates`, `--collapse-episode-dirs`,
  `--merge-only`, `--undo-file`, `--genres`), config location
  `<config_dir>/move_transcoded/config.yaml` (seeded from the bundled default),
  `/state` volume for plans/undo/logs, `/dvbms/config/searches.xml` CIFS mount,
  validation at job start instead of server start.
- env table rows `DVBMS_USER`, `DVBMS_PASS` (required for the CIFS mount)
  and an optional `AVIOR_DEDUP_MOVE_TRANSCODED_CONFIG` override note.
- config-layout tree gains `move_transcoded/config.yaml` and the `/state` note.
- project layout adds `move_transcoded/` and `movetranscoded_routes.py`.

### 7. Tests

Port (copy, drop the `sys.path.insert` block and now-unused `sys` import,
rewrite `move_transcoded` → `avior_dedup.move_transcoded`):

- `test_classify.py` → `tests/test_move_transcoded_classify.py`
- `test_cleanup.py` → `tests/test_move_transcoded_cleanup.py`
- `test_mover.py` → `tests/test_move_transcoded_mover.py`
- `test_pool.py` → `tests/test_move_transcoded_pool.py`
- `test_series.py` → `tests/test_move_transcoded_series.py`
- `test_transfer.py` → `tests/test_move_transcoded_transfer.py`
- `test_main.py` → `tests/test_move_transcoded_main.py`; replace the
  `CONFIG_PATH` default assertion with `default_config_path()` ending in
  `move_transcoded/config.yaml`; add a `--undo-file` parse test. Because
  `default_config_path()` seeds the bundled config, set
  `AVIOR_DEDUP_CONFIG_DIR` to `tmp_path` (monkeypatch) in the tests that call
  it, so the checkout is never written.
- `test_config.py` → `tests/test_move_transcoded_config.py`; replace the
  repo-root test with: `module_data_dir()` ends in `move_transcoded` and
  `default_config_path()` creates the seeded `config.yaml` whose
  `media_root == "/media"` (same `tmp_path` env); keep the remaining
  assertions.

Do not port `test_jobs.py`, `test_version.py`, `test_web.py`,
`test_web_jobs.py` — the modules they test are not carried over.

New `tests/test_movetranscoded_routes.py` (fixture shape of
`tests/test_scraper_routes.py`: temp config dir, blocking `_run` stub,
teardown clears `_runs`/`_active_run_id`). Set
`AVIOR_DEDUP_MOVE_TRANSCODED_CONFIG` to a temp YAML written in the fixture
(minimal valid config with `media_root`/state paths under tmp) and assert:

- first `POST /api/movetranscoded/jobs` `{"kind":"scan"}` → 201, second → 409;
  unknown kind → 400;
- job start with a missing/invalid config → 400 containing
  `Configuration invalid`;
- `GET /runs/<id>` → `lines: []`, `run.module == "move_transcoded"`,
  `run.mode == "scan"`; foreign/unknown id → 404;
- `DELETE /runs/<id>` → 204, history `cancelled`; second → 409;
- `GET /status` → `application == "move_transcoded"`, `config_path` set;
- `GET /plan` → zeros when the plan file is missing;
- `GET/PUT /api/movetranscoded/plan-files/{name}` roundtrip incl. unknown name
  404 and 422 for non-string content; `PATCH /plan` 409 for unknown ids;
- `GET /config` returns both `data` and `yaml`; `POST /config/validate` 422 on
  `yaml: "not a mapping"`; `PUT /config` saves and returns `media_root`;
- `GET /undo-history` and both report endpoints return the documented keys with
  empty content when nothing exists.

End-to-end CLI proof without network: build a temp config whose
`media_root`/`source_dirs`/`searches_xml`/`log_file`/`plan_file`/`undo_file`
point into the temp dir (empty media tree, minimal `searches.xml` with
`<searches/>`), start `scan` through `TestClient` with the real `_run`, and
expect: history `completed`, `<tmp>/moveplan.txt` exists, run log contains
`NEUER VORGANG: scan`.

## Critical files & anchors

| File | Anchor | Why |
|---|---|---|
| `C:/repos/move_transcoded/src/move_transcoded/web.py` | handlers 178-360, `make_worker` | Source for router endpoints and the indistinct-groups guard |
| `C:/repos/move_transcoded/src/move_transcoded/main.py` | `build_parser`, `main` | Exact CLI flags and kind→exit-code mapping |
| `src/avior_dedup/server/scraper_routes.py` | `_run`, `start_scraper_job`, WS | Runner/WS pattern to copy |
| `src/avior_dedup/server/server.py` | `rerun_from_history`, router includes | Wiring and rerun branch |
| `src/avior_dedup/config/__init__.py` | `config_dir`, `module_dir` | Config base for `module_data_dir()` |

## Verification

From `C:/repos/avior-dedup`:

```bash
.venv/Scripts/python.exe -m pytest -q
```

All suites green, including the eight ported move_transcoded suites and the new
route tests.

```bash
.venv/Scripts/python.exe -m avior_dedup.move_transcoded --help
```

Exit 0; usage lists `--apply`, `--undo`, `--undo-file`,
`--merge-duplicates`, `--merge-only`, `--collapse-episode-dirs`, `--genres`,
`--config`.

End-to-end scan proof (as in step 7): `completed`, `moveplan.txt` created,
run log contains `NEUER VORGANG: scan`.

```bash
cd frontend && npm run build
```

`vue-tsc -b && vite build` succeeds.

```bash
docker compose config
```

Valid; `dvbms-config-live` appears in the resolved volumes.

Manual UI proof in the deployed container: `/movetranscoded` shows
config path/version; a Scan run streams its log and appears under Runs; Plan
loads and saves `moveplan`/`to_be_moved`; Duplicates shows merge/collapse
reports; Config validates and saves YAML.

Docker image: cannot be built locally (no daemon); verify in Komodo.

## Assumptions & contingencies

- Job execution uses the CLI subprocess, not the in-process `JobManager`:
  stdout streaming matches add_rating/scraper, and the CLI already covers every
  kind. Progress counters (`completed`/`total`) from the standalone UI are
  dropped; runs show log lines and status only.
- Config errors are rejected at job start and by `GET /config`/`PUT /config`
  instead of refusing to start the whole server (one module must not take down
  the other four).
- The live `/state` paths and `/dvbms/config/searches.xml` from the standalone
  `config.yaml` are preserved byte-for-byte, so compose mounts
  `<config_dir>/move_transcoded/state` at `/state` and the `dvbms-config-live`
  CIFS volume at `/dvbms/config`.
- Existing data is migrated once by the operator: copy
  `/mnt/user/appdata/move_transcoded/config.yaml` to
  `/mnt/user/appdata/avior-dedup/move_transcoded/config.yaml` and its `state/`
  files to `/mnt/user/appdata/avior-dedup/move_transcoded/state/`. Without the
  copy the bundled default config is seeded and the module starts from an empty
  state.
- `test_jobs.py`, `test_version.py`, `test_web.py`, `test_web_jobs.py` are not
  ported because `jobs.py`, `version.py` and `web.py` are replaced by the avior
  runner/router; route tests cover the replacement surface.
- `merge_overrides.txt` and `collapse_skips.txt` stay next to the config file
  (`<config_dir>/move_transcoded/`), which is the CLI's `sibling_path` default.
- The web worker resolved a relative `searches_xml` against the repo root; the
  CLI passes `cfg.searches_xml` through unchanged. No handling is added because
  the shipped default config uses the absolute `/dvbms/config/searches.xml`,
  and a relative value in a hand-edited config fails visibly at job start
  (`build_pool` reports the missing file, exit 1 → failed run).
- The standalone's live `transfer.log` browser endpoint is not ported; the run
  log in the run detail shows the same lines, and the file stays in `/state`
  for direct inspection.
