# Avior Tools

Finds and cleans up duplicate media files in DVR recording libraries. If you record TV, you end up with multiple copies of the same thing -- different encodings, leftover metadata, multichannel and stereo versions with different error counts. This tool sorts through that mess.

## How it works

You point it at a source directory and it groups files into duplicate sets. Three matching modes:

- **Case-insensitive** -- same name, different capitalization
- **Exact** -- identical filenames in different subdirectories
- **Semantic** -- strips configurable prefixes (e.g. "Terra X -"), drops episode numbers, collapses punctuation, then compares what's left

Once it finds duplicates, it picks which copy to keep based on the configured
selection priorities. The default order is:

- `multichannel` -- prefers multichannel audio when the recording-start log window supports it
- `resolution` -- prefers the higher normalized video resolution from the recording block
- `fewer_errors` -- prefers the copy with the lowest summed log error count
- `log_include` -- prefers a copy not marked for replacement by avior-go
- `year_match` -- prefers copies where both the `.nfo` and EPG `.txt` years are present and equal
- `series_marker_completeness` -- prefers the filename with the strongest configured episode marker
- `closest_duration` -- prefers the closest duration within the configured tolerance buckets
- `recording_date` -- prefers newer recordings as the final tie-breaker

Selection behavior notes:

- Default priority order: `multichannel`, `resolution`, `fewer_errors`, `log_include`, `year_match`, `series_marker_completeness`, `closest_duration`, `recording_date`. See [docs/selection-priorities.md](docs/selection-priorities.md) for what each criterion does, how the order works, and how to change it.
- `multichannel` detection uses the recording-start window of `.log` files: the last AC3 audio state within the first 25 seconds after `Start`/`Start Recording` decides (whole log as fallback when no start marker exists).
- `resolution` detection uses the whole recording block (`Start`…`Stop`) of `.log` files: the last video resolution decides (e.g. `1920x1080` and `1920x1088` are treated as `1080`).
- `fewer_errors` sums every `Errors: <n>` occurrence in the `.log` (legacy `MB) Errors:` too); a copy without a readable log counts as having very many errors.
- `log_include` prefers the copy whose `.log` does **not** match an avior-go `log_include` term, i.e. the copy avior-go did not mark for replacement. The terms come from avior-go's own MongoDB instance (`Avior.log_include`, default `mongodb://192.168.178.75:27017`, override with `AVIOR_GO_MONGO_URL`). Matching ignores the avior-go trailer.
- `year_match` prefers the copy whose `.nfo` `<year>` equals the year extracted from the EPG `.txt` (via the shared `movie_metadata` library). A missing year on either side counts as a mismatch.
- `series_marker_completeness` prefers the filename with the highest configured episode-marker score; matching scores are not added together.
- `closest_duration` compares duration differences in tolerance buckets based on recording length: 2 minutes below 10 minutes, 3 below 60, 4 below 90, 5 below 120, and 6 minutes otherwise. Differences within one bucket are equal; the configured longer/shorter thresholds remain the hard pre-filter.
- `recording_date` prefers newer recordings when present; if a recording has no `rec_date`, the filesystem `mod_date` is used as a fallback only when `recording_date` is part of the active priority list. It is the last default criterion on purpose: a re-recording always has a different date, so this fires in almost every group and would shadow everything below it.
- Trailing `avior-go` metadata is excluded from all log-based analysis.

Everything that isn't the best copy gets moved out: normal duplicates to one directory, error-laden copies to another, orphaned metadata to a third. You can also run in dry-run mode to just see what it would do before committing.

## Installation

Python 3.10+ and [uv](https://docs.astral.sh/uv/).

```bash
uv sync
```

## Usage

### CLI

```bash
# Dry run -- find duplicates, don't move anything
uv run avior-dedup f /path/to/source /path/to/target log.txt --duptype case

# Move duplicates, keep the ones with fewer errors
uv run avior-dedup m /path/to/source /path/to/target log.txt \
  --duptype semantic \
  --prefer-errors \
  --max-errors-when-mc 3 \
  --max-duration-diff-longer 600 \
  --max-duration-diff-shorter 600

# Semantic matching with episode safety checks
uv run avior-dedup f /path/to/source /path/to/target log.txt \
  --duptype semantic \
  --remove-episode-nos \
  --discard-groups-with-distinct-episodes
```

With `--discard-groups-with-distinct-episodes`, configured safeguards from
`episode_keywords.yaml` remain active. Candidate groups are discarded only when
known `.txt` episode IDs differ. Missing or unparseable episode metadata remains
eligible for semantic grouping.

```bash
# Semantic matching with custom prefix stripping
uv run avior-dedup f /path/to/docs /path/to/target log.txt \
  --duptype semantic \
  --semantic-prefixes "terra\s*x\s*-\s*" "^erlebnis\s+erde\s*-?\s*" \
  --remove-episode-nos
```

### Web UI

There's also a web interface (FastAPI + Vue 3 + Vuetify 3).

```bash
uv run avior-dedup-server   # API + frontend on port 8642
```

You get a job form with all the CLI options as proper controls, live progress over WebSocket, results with action stats, and a config editor for the YAML files. Supports light and dark mode.

The UI hosts five modules: duplicate cleanup (**Dedup**), content-based file
operations (**Search & Move**), NFO ratings/plot updates (**Add Rating**), NFO
creation for missing metadata (**Scraper**) and transcode transfers into the TV
pool (**Move Transcoded**).

What was carried over from the original repositories, and the remaining test
gaps, are recorded in `docs/integration-gaps.md`.

### Search & Move

Inhaltsbasierte Dateioperationen. Das begleitende Read-only-Tool `sibling_search`
hat ein eigenes Ursprungs-Repo; seine Doku steht hier, seine Agentenregeln in
`AGENTS.md` → Search & Move.

#### Aus dem Ursprungs-Repo `C:/repos/sibling_search/README.md`

#### Sibling Search

Read-only web tool that answers: *for every movie listed in a searchmove job log, do configured siblings (e.g. `.txt`, `.nfo`, `-poster.jpg`) exist anywhere inside one or more selected pool directories?*

It reads a searchmove job log (like `searchmove_log_006.txt` produced by avior-dedup searchmove), extracts the movie list (one movie per stem; the video line is the identity), recursively indexes the selected pool directories once per job, then evaluates searchmove-style sibling expressions — e.g. `sibling:.txt:exists` — per movie. Results are written in the searchmove results format and shown in the web UI.

> **UNRAID rule:** never work on an array disk (`/mnt/disk*`). Always use the user shares (`/mnt/user/...`, `/media` in the container). This app mounts `/mnt/user/media` **read-only** — it never writes to the pool.

##### Semantics

- **Recursive anywhere:** a sibling counts as found wherever it sits inside the selected search roots — not only next to the movie file (that is the deliberate difference to searchmove's same-directory check).
- **Stem equality is byte-identical with searchmove:** the suffix tables (`MD_CANDIDATES`, `VIDEO_SUFFIXES`, `RELATED_SUFFIXES`, `STRIP_EXTENSIONS`) are verbatim copies of `avior-dedup/searchmove/models.py`, so `Laurel & Hardy - Im Strudel der Gosse.mkv` and `….txt` share the stem exactly like the tool that produced the log.
- **Movie identity:** the video line (`.mkv`/`.ts`/`.mpg`/`.mp4`) of a stem group; duplicate stems in the log collapse to one movie.
- **Multiple runs in one log:** the last run wins.
- **Expression syntax** (like searchmove): `sibling:<suffix>:exists` or `sibling:<suffix>:!exists`; `<suffix>` without leading dot is accepted (`sibling:mkv.log:!exists`). `&` = AND (binds within a group), `|` = OR (splits first): `a&b|c` ≡ `(a AND b) OR (c)`. Anything else (`fileext:`, `errors:`, content terms) is rejected with a clear error in v1.

##### Results

| File | Content |
|---|---|
| `/state/results/results_NNN.txt` | one TSV line per **matched** movie: `video_path<TAB>expression<TAB>found_values<TAB>detail_json`, plus header block and `--- STATS ---` |
| `/state/results/results_NNN.missing.txt` | same line shape for movies that matched **no** expression (detail JSON shows which terms were unsatisfied) |

The GUI shows the full table (matched + unmatched) and offers both files as downloads.

##### Setup (unRAID with Komodo)

1. Create the private GitHub repo `bmaeofu/sibling_search` and push this repo.
2. In Komodo create a **compose stack** pointing at `compose.yaml` (no `image:` tag — Komodo builds from source; a pull against a registry would fail).
3. Copy `config.yaml` from the repo to `/mnt/user/appdata/sibling_search/config.yaml` (editable volume — changes apply on container restart, no rebuild).
4. Start the stack. The app is reachable at `http://<unraid-ip>:10016`.

No stack environment variables are needed (no CIFS mount here — unlike move_transcoded).

###### Volumes

| Host | Container | Mode |
|---|---|---|
| `/mnt/user/media` | `/media` | **ro** |
| `/mnt/user/appdata/sibling_search` | `/config` | rw (live `config.yaml`) |
| `/mnt/user/appdata/sibling_search/state` | `/state` | rw (results, uploads) |

###### Config keys (`/config/config.yaml`)

```yaml
media_root: /media            # media base
browse_root: /media           # sandbox for the GUI browser (paths outside are rejected)
search_dir_presets: [...]     # pre-filled search dirs in the GUI
quick_pick_roots:             # GUI quick pick: child dirs of each root become chips
  - /media/tv
  - /media/tv/FilmeHD
ignored_dirs: [".actors"]     # exact names, case-insensitive, skipped at any depth
results_dir: /state/results
uploads_dir: /state/uploads
log_level: INFO
```

**Config editor:** the second tab in the UI edits this file live (raw YAML).
A save is validated first — invalid YAML or invalid values are rejected with the
reason and the file stays unchanged. Valid saves take effect immediately
(presets, quick picks, ignored dirs, state dirs); no container restart needed.

**Browse dialogs:** both the log source and the search directories can be picked
with a built-in browser (log: files `*.txt`/`*.log`; search dirs: multi-select
folders). The browser is sandboxed to `browse_root` — paths outside it are
refused (`400`), including `..` traversal.

Startup validates the live config: missing/invalid → the container exits 1 (`REFUSING TO START ...`). There is no silent fallback — same principle as move_transcoded.

###### Deployment

`git push` → Komodo **Pull & Deploy**. The version line in the app bar (`0.1.0 · <commit>`) comes from `git rev-parse --short HEAD` baked at build time — `.dockerignore` deliberately does **not** exclude `.git`.

Known "Resource is busy" pitfall on rebuild:

```bash
docker stop sibling_search && docker rm sibling_search
docker compose up -d --build --force-recreate
```

##### Log input

Two ways, both in the GUI:

1. **Path** on the share (e.g. `/media/tv/tobescraped/searchmove_log_006.txt`) — parsed where it lies.
2. **Upload** from the PC — stored under `/state/uploads/`.

Logs must contain at least one video line; a log without movies is rejected with a clear error (HTTP 400).

##### Performance

One recursive index build per job over all selected roots (`os.scandir` walk), then pure in-memory lookups. Expect roughly the move_transcoded PoolIndex cost (~90 s for 66k files over the share) for the indexing phase; the per-movie evaluation of 750 movies afterwards is milliseconds. The GUI shows live progress (`Index: n files`, `Filme: x/y`).

##### Data safety

- The tool **never writes to the pool**: the media mount is read-only, and no code path in `index.py`/`searcher.py` performs anything but reads (covered by tests).
- Results are written atomically (temp file + rename) into `/state/results/`.
- No move/copy/delete features exist — that is a potential phase 2 and needs the full guard set first.

##### Local development

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -e .
python -m unittest discover -s tests -v
```

Frontend:

```bash
cd frontend
npm install
npm run dev      # Vite dev server, proxies /api to localhost:8080
npm run build    # production build into dist/ (served by FastAPI)
```

Run the backend locally (uses the repo `config.yaml`):

```bash
python -m uvicorn sibling_search.web:create_app --port 8080
```

CLI identity check: `python -m sibling_search --version`.

##### API overview

| Endpoint | Purpose |
|---|---|
| `GET /api/status` | version, commit, config path, uptime |
| `GET /api/config` | read live config |
| `GET /api/config/yaml` | raw config text + path |
| `PUT /api/config/yaml` | validate and save raw config text (400 on invalid) |
| `GET /api/browse` | sandboxed directory listing (`files=true&ext=txt,log` to include files) |
| `POST /api/log/parse` | `{path}` → parsed preview (movies, counts) |
| `POST /api/log/parse-upload` | multipart `file` → parsed preview |
| `GET /api/roots` | quick-pick groups: child dirs of every `quick_pick_roots` entry |
| `POST /api/jobs` | start job (JSON or multipart with `log_file`) |
| `GET /api/jobs`, `GET /api/jobs/{id}` | history, progress |
| `GET /api/jobs/{id}/results` | full result table JSON |
| `GET /api/jobs/{id}/results-file?which=matched\|missing` | text download |

### Add Rating

The Add Rating module updates `.nfo` files in a recording library: it verifies
year/country against the recorder `.txt`/`.log`, fetches TMDb/OMDb ratings,
optionally compares plots with an LLM, updates score tags and can rescrape
metadata and artwork. All metadata, API, LLM and XML work comes from the pinned
`movie_metadata` library.

```bash
uv run avior-add-rating /media/films /media/films/rating_output.txt \
  --print-score --use-plot-similarity
```

The CLI accepts the same flags as the original add_rating app. In the web UI,
open **Add Rating → New run**, choose a source directory and the flags; the run
appears under **Add Rating → Runs** with live output and can be repeated with
the same parameters.

Output stays in the media tree: `rating_output.txt` in the source directory —
recreated (truncated) on every run, so retries reuse the same name — and
`<name>.plot.txt` beside the media file. The global log goes to
`<config_dir>/addrating_<run_id>.log`. History is stored in the shared
`run_history.sqlite` with `module='add_rating'`; only one add-rating job runs at
a time.

Required environment for add-rating jobs: `TMDB_API_KEY`. The optional
`OMDB_API_KEY` and `OLLAMA_*` variables are passed through to the library.

Agentenregeln des Ursprungs: `AGENTS.md` → Add Rating (`C:/repos/add_rating-ui`).

### Scraper

The Scraper module creates missing `.nfo` files for `.mkv`/`.mp4` files. It
searches TMDb, matches by year, plot and duration, writes the NFO through the
pinned `movie_metadata` library and can additionally report or repair artwork.
This is the NFO-creation path that Add Rating intentionally does not run.

```bash
uv run avior-scraper /media/films /media/films/scraper_output.txt \
  --skip-series --recursive
```

The CLI accepts the same flags as the original movie-scraper app, including
`--scan-all`, `--yearless-fallback`, `--multilevel-query`,
`--use-runtime-to-validate` with the runtime percentage bounds,
`--update-missing-artwork`, `--report-artwork`, `--mark-artwork-problems` and
`--delete-scrapefail-marker`. `--nfo-template` is accepted but unused, matching
the original. Files that fail permanently get a `.scrapefail` marker and are
skipped for `--exclude-failed` days (default 60). When no `.txt`/`.log` exists,
the filename-only mode picks the closest TMDb hit filtered by the year in the
filename.

In the web UI, open **Scraper → New run**; the run appears under **Scraper →
Runs** with live output, and results across runs are listed under **Scraper →
Results**. A run is reported as `completed` when the CLI exits 0 or reaches a
`SUMMARY:` line without hitting the API limit — an all-existing scan therefore
counts as completed while the CLI still exits 1. Output stays in the media
tree: `scraper_output.txt` in the source directory, recreated on every run and
reused by retries. Only one scraper job runs at
a time.

**Scraper → Genres** edits `<config_dir>/scraper/movie_genres.yaml`. Scraper
runs start in that module directory, so the library finds the file for every
scan; a `movie_genres.yaml` inside the scanned directory still takes precedence.
Nothing is written into the media tree. **Scraper → Ignored dirs** edits
`<config_dir>/scraper/scraper_ignored_dirs.yaml` (separate from Dedup's
`ignored_dirs.yaml`); the selection per run happens in the form.

Environment for scraper jobs: `TMDB_API_KEY` (required at job start),
`OMDB_API_KEY` (poster fallback) and the `OLLAMA_*` variables when
`--use-plot-similarity` is enabled (the form leaves it off by default, so Ollama
is optional for scraper runs).

#### Aus dem Ursprungs-Repo `C:/repos/movie-scraper-ui/README.md`

#### Movie-Scraper Web-UI

Web-Oberfläche für den Python-NFO-Scraper (`repos/scraper`). Eigenständiger Docker-Container im Heimnetz: erzeugt fehlende Kodi-kompatible `.nfo`-Dateien für `.mkv`/`.mp4` (basierend auf `.txt`/`.log`-Recording-Metadaten + TMDb-Suche, optional mit LLM-Plot-Vergleich über Ollama).

Das Backend (Node/Express) startet den Python-Scraper als Subprozess, streamt das Live-Log per SSE ans Frontend und persistiert Läufe/Ergebnisse in SQLite.

##### Voraussetzungen

- Docker + Docker Compose auf dem Server (unRAID)
- TMDB-API-Key (Pflicht): <https://www.themoviedb.org/settings/api>
- optional: OMDb-Key, lokale Ollama-Instanz für `--use-plot-similarity`

##### Setup (unRAID mit Komodo, empfohlen)

1. Dieses Repo auf den unRAID-Server übertragen oder dort klonen.
2. In Komodo einen neuen **Compose-Stack** anlegen, der auf die `compose.yaml` zeigt (Komodos Standard-Dateiname).
3. Unter den Stack-Einstellungen die Env-Variablen setzen (kein `.env` nötig):
   - `TMDB_API_KEY` (Pflicht)
   - `OMDB_API_KEY` (optional)
   - `OLLAMA_BASE_URL` (optional, z. B. `http://192.168.178.65:11434/v1`)
   - `OLLAMA_MODEL` (optional, z. B. `llama3:8b-instruct-q5_K_M`)
4. Den Media-Share als **read/write** mounten (in `compose.yaml` als `/mnt/user/media:/media:rw` vorkonfiguriert — dort werden die `.nfo`-Dateien erzeugt).
5. Stack starten (Komodo baut das Image und startet den Container).

Die App ist danach unter `http://<unraid-ip>:11002` erreichbar (Host-Port 11002 → Container 3000).

##### Python-Scraper & Bibliothek

Der **Scraper-CLI-Code liegt direkt im Repo** (`scraper/` — übernommen aus `bmaeofu/scraper`, in pydantic-typierte Untermodule aufgeteilt) und wird im Image lokal installiert (`pip install /app/scraper`). Nur die zentrale **Bibliothek** kommt weiterhin aus ihrem privaten Git-Repo:

```dockerfile
ARG MOVIE_NFO_LIB_REF=v1.0.69
RUN pip install ... "movie-metadata @ git+https://github.com/bmaeofu/movie_nfo_lib@${MOVIE_NFO_LIB_REF}"
```

Nach einer Änderung an `movie_nfo_lib`:
1. Tag im `Dockerfile` aktualisieren (neuen Tag im Library-Repo setzen).
2. Docker-Image auf UNRAID neu bauen (`docker compose up -d --build --force-recreate`).

Nach einer Änderung am **lokalen Scraper-Code** (`scraper/`) genügt das Rebuild — kein Git-Repo/kein Tag nötig.

Für **lokale Entwicklung** den Scraper-CLI einmalig als Paket verfügbar machen:
```bash
pip install -e C:/repos/movie-scraper-ui/scraper
```
(dann löst `python -m scraper` auf das lokale Paket auf).

##### Funktionen

- **Start:** Scraper-Optionen (Quellverzeichnis, Output-Datei, `--recursive`, `--skip-series`, `--scan-all`, `--use-plot-similarity`, `--low-score-threshold`) im Browser setzen und starten.
- **Live-Log:** Fortschritt des laufenden Scrapes (CREATE NFO / FAIL / SKIP NON-MOVIE), Abbruch-Knopf.
- **Ergebnisse:** Übersicht der erzeugten/fehlgeschlagenen/übersprungenen Einträge nach Lauf.
- **Genres:** Positiv-Auswahl-Keywords bearbeiten — wird als `movie_genres.yaml` im Media-Verzeichnis gespeichert (Override der zentralen `DEFAULT_MOVIE_GENRES`).

##### Entwicklung

```bash
npm install
# Terminal 1 — Backend (braucht TMDB_API_KEY):
TMDB_API_KEY=<key> npm run dev -w server
# Terminal 2 — Frontend:
npm run dev -w client
# Client: http://localhost:5173 (Proxy /api → :3000)
```

Test + Build:

```bash
npm test       # Vitest + supertest (Server)
npm run build  # Client + Server TypeScript-Build
```

##### Daten & Backup

- SQLite-Datenbank: `/mnt/user/appdata/movie-scraper/scraper.db` (Bind-Mount auf `/data` im Container). Backup: Datei kopieren.
- Genre-Override: `movie_genres.yaml` im gemounteten Media-Verzeichnis (`<media>/movie_genres.yaml`).
- Für eine frische DB: Container stoppen, `appdata/movie-scraper/scraper.db*` löschen, neu starten.

##### Komodo-Hinweise

- Env-Variablen in den Stack-Einstellungen setzen, nicht in `.env`.
- Nach `git push` → Pull & Deploy.
- Bekannte Falle „Resource is busy" beim Rebuild: `docker stop movie-scraper && docker rm movie-scraper`, dann `docker compose up -d --build --force-recreate`.

##### Konfiguration (Env-Variablen)

| Variable | Pflicht | Standard | Beschreibung |
|---|---|---|---|
| `TMDB_API_KEY` | ja | — | TMDb-API-Key |
| `OMDB_API_KEY` | nein | — | OMDb-API-Key (IMDb-Werte) |
| `OLLAMA_BASE_URL` | nein | `http://192.168.178.65:11434/v1` | Ollama-Base-URL für Plot-Vergleich |
| `OLLAMA_MODEL` | nein | `llama3:8b-instruct-q5_K_M` | Ollama-Modellname |
| `DB_PATH` | nein | `/data/scraper.db` | SQLite-Datei |
| `MEDIA_DIR` | nein | `/media` | gemountetes Media-Verzeichnis |
| `PORT` | nein | `3000` | Container-Port |
| `PYTHON_CMD` | nein | `python` | Python-Befehl für den Subprozess |

**Hinweis:** Die API-Keys und Ollama-Endpunkte sind **nicht mehr hartkodiert** in der Bibliothek. Sie kommen ausschließlich aus den Env-Variablen. Fehlt `TMDB_API_KEY`, startet der Server nicht (Pflicht-Check). Die Ollama-URLs haben Defaults (siehe Tabelle); ein zweiter Fallback-Endpunkt kann optional über `OLLAMA_BASE_URL_FALLBACK` gesetzt werden.

Agentenregeln des Ursprungs: `AGENTS.md` → Scraper (`C:/repos/movie-scraper-ui`, Vorgänger `scraper`).

### Move Transcoded

The Move Transcoded module moves avior-go transcodes from `transcoded/` into
the TV media pool, groups loose series and cleans up per-episode directories
and case-variant duplicate series folders. It is the former standalone
`move_transcoded` app, now the fifth module: same CLI, same plan/undo model,
same config file.

```bash
uv run avior-move-transcoded                      # dry-run: write the plan
uv run avior-move-transcoded --apply              # execute to_be_moved.txt
uv run avior-move-transcoded --undo               # roll back the last apply
uv run avior-move-transcoded --merge-duplicates   # dry-run duplicate report
uv run avior-move-transcoded --collapse-episode-dirs --apply
```

Other flags: `--merge-only NAMES` (restrict a merge run to specific groups),
`--undo-file PATH` (undo from an archived `undo_NNN.txt`), `--genres all|serien,krimi,dok`,
`--merge-overrides PATH`, `--collapse-skips PATH`, `--config PATH`.

In the web UI, **Move Transcoded → New run** starts Scan/Apply/Undo (Undo takes
an optional archive file), **Runs** lists every run with live output, **Plan**
edits `moveplan.txt` and `to_be_moved.txt`, **Duplicates** runs and reports
merge/collapse, and **Config** edits the YAML file structurally or as raw YAML.
Only one move-transcoded job runs at a time; history is stored in the shared
`run_history.sqlite` with `module='move_transcoded'`.

The configuration lives at `<config_dir>/move_transcoded/config.yaml` and is
seeded from the bundled `default_config.yaml` on first use (the shipped default
uses the container path `/media` and keeps plans, undo and log in `/state`).
An invalid configuration no longer stops the server: it is rejected at job
start and by the Config page. Plans, undo logs and archive files live in the
`/state` volume. Before each scan the previous plans, undo log and transfer
log are moved into a dated folder under `/state` (the ten newest dates are
kept), matching the standalone app's behaviour. Series identity comes from the existing series directories,
episode markers and the `known_series` list in the config (the DVBViewer
`searches.xml` is gone: its timers are managed by avior-mediamanagement).
Merge/collapse only work on the container's case-sensitive filesystem — over SMB
they abort without changing anything.

#### Aus dem Ursprungs-Repo `C:/repos/move_transcoded/README.md`

#### Move Transcodes Web-UI

Web UI for automating media-pool distribution of avior-go transcodes. The backend (FastAPI/Python) scans `transcoded/` sources, classifies files into genres (krimi/serien/dok/musik), groups loose series and moves them into the TV media pool. Full Vue web UI with dashboard, moveplan editor and configuration.

Feature set is carried over unchanged from `mov_from_transcoded`; only packaging and deployment changed (Komodo stack instead of a Robocopy PowerShell script).

> **UNRAID rule:** never work on an array disk (`/mnt/disk*`). Always use the user shares (`/mnt/user/...`, or `/media` inside the container). Direct disk access bypasses `shfs`/split-level handling and can corrupt the array. See `AGENTS.md` §0.

##### Requirements

- Docker + Docker Compose on the server (unRAID)
- private GitHub repo with this source (Komodo pulls it via `GIT_TOKEN`)
- `searches.xml` (DVBviewer export) reachable from the server via SMB

##### Setup (unRAID with Komodo, recommended)

1. Create the GitHub repo (private) and push.
2. In Komodo create a new **compose stack** pointing at `compose.yaml` (Komodo's standard filename).
3. Set the stack repository + `GIT_TOKEN` as a build arg (URL-encoded, build-time only).
4. Set the SMB credentials for the DVBMS share in the stack environment:
   - `DVBMS_USER` — SMB user
   - `DVBMS_PASS` — SMB password
5. Copy `config.yaml` from the repo to `/mnt/user/appdata/move_transcoded/config.yaml` (editable — changes apply in the running container, no rebuild).
6. Start the stack (Komodo builds the image and starts the container).

The app is then reachable at `http://<unraid-ip>:10013` (host port 10013 → container 8080).

##### Deployment

After a change:

1. `git push`
2. In Komodo trigger **Pull & Deploy** (rebuilds the image and restarts the container).

Known "Resource is busy" pitfall on rebuild:

```bash
docker stop move_transcoded && docker rm move_transcoded
docker compose up -d --build --force-recreate
```

Note: `compose.yaml` deliberately has **no `image:` tag** — with one, Komodo runs `docker compose pull` against a registry and fails. With `build:` only, it builds from source.

##### Configuration

`config.yaml` lives as an **editable host volume** at `/mnt/user/appdata/move_transcoded/config.yaml` (container `/config/config.yaml`). Changes take effect immediately — **no** push/rebuild. Copy it from the repo once during initial setup.

Key values:

| Key | Value | Meaning |
|---|---|---|
| `active_sources` | `["hd720"]` | active source dirs |
| `genres.dok` | `DokHD` | dok root (no longer `DokHD/DokHD5`) |
| `organize_dirs` | `KrimiHD`, `SerienHD`, `DokHD` | organize target roots |
| `flat_series_genres` | `["musik"]` | series genres stored flat |
| `excluded_genres` | `["filme", "unterhaltung"]` | genres never moved |

The web UI has a config editor with two modes: **YAML** (raw) and **Formular** (structured form, serialized to valid YAML).

###### Keep the repo copy aligned

Two distinct files:

| path | what it is |
|---|---|
| `/mnt/user/appdata/move_transcoded/config.yaml` → **`/config/config.yaml`** | the **live** config (volume, `rw`). Always used — `MOV_FROM_TRANSCODED_CONFIG` points there. |
| `/app/config.yaml` (built from the repo's `config.yaml`) | a **reference copy inside the image**. NOT read at runtime while the env var is set. |

So there is **no automatic fallback**: the live file is validated **at startup** and the process **refuses to start** (exit code 1, `REFUSING TO START: cannot load config '/config/config.yaml': …`, plus a `cp /app/config.yaml …` hint) when it is missing or invalid. That is deliberate — otherwise the container would look healthy and later work from a stale/baked version without anyone noticing. The effective path is also reported by `GET /api/status` (`config_path`). The baked copy is what you copy to appdata on a fresh setup, and it is what a container would use only if `MOV_FROM_TRANSCODED_CONFIG` were unset.

Consequence: when you tune rules live, mirror the change back into the repo `config.yaml` (values only, keep its comments) so the baked reference does not drift. A save from the config editor reformats the file and drops comments — prefer copying the changed values over the whole reformatted file.

##### Volumes

| Host | Container | Mode |
|---|---|---|
| `/mnt/user/media` | `/media` | rw |
| `/mnt/user/appdata/move_transcoded` | `/config` | rw |
| `/mnt/user/appdata/move_transcoded/state` | `/state` | rw |
| CIFS `//192.168.178.103/Config` (named volume) | `/dvbms/config` | ro |

`/config` holds `config.yaml` (and optionally `merge_overrides.txt`); `/state` holds `transfer.log`, `moveplan.txt`, `to_be_moved.txt`, `undo.txt`, `merge_undo.txt`, `merge_report.txt`, `merge_summary.txt` and the split plans.

`searches.xml` is mounted **live** from the SMB share (CIFS, read-only) and read as `/dvbms/config/searches.xml` — no local copy. The named volume must use the **IP**, not the NetBIOS name (`DVBMS` is not resolvable in the Docker mount).

##### Development

```bash
python -m venv .venv
.venv\Scripts\activate      # Windows
pip install -e .
python -m unittest discover -s tests -v
```

Frontend:

```bash
cd frontend
npm install
npm run dev     # Vite dev server
npm run build   # production build
```

##### CLI (local development)

The container `config.yaml` uses POSIX paths (`/media`, `/dvbms/...`) and is unsuitable for local CLI runs. Use a separate config for Windows/UNC (template `config.windows.yaml.example` → copy to `config.windows.yaml` and adjust paths):

```bash
python -m move_transcoded                                     # dry run with the repo config
python -m move_transcoded --dry-run                            # same, explicit
python -m move_transcoded --config config.windows.yaml         # dry run with the Windows config
python -m move_transcoded --config config.windows.yaml --apply # really moves files (careful)
python -m move_transcoded --config config.windows.yaml --undo  # revert the last apply
python -m move_transcoded --genres serien,krimi                # narrow the genre scope
```

Exit codes propagate (`python -m move_transcoded` returns 1 on failure).

VS Code: `.vscode/launch.json` ships four configurations (container/Windows dry run, merge dry run, merge apply) — start with F5.

##### Merging per-episode directories (Duplikate tab)

Some historic runs created **one directory per episode** instead of filing the files into the series dir. Two shapes are detected:

| shape | example | target |
|---|---|---|
| `<Series>-Folge N…` | `Himmelstal-Folge 1_ Die Besucherin` | `Himmelstal` |
| `<Series> - <episode>` | `Madita - Der Ausflug` | `Madita` |

A target is **only** used when that directory already exists — the action never invents a series dir. Files are moved without overwriting (name collisions are skipped and reported), sizes are verified, a dir is removed only when emptied, and every entry must be accounted for.

```bash
python -m move_transcoded --collapse-episode-dirs --dry-run   # plan + report
python -m move_transcoded --collapse-episode-dirs --apply     # execute
```

In the UI: **Duplikate** tab → *Episode-Ordner prüfen (Dry-Run)* / *Episode-Ordner anwenden* / *Report anzeigen*. Reports land in `<state>/collapse_report.txt` and `collapse_summary.txt`, the undo log in `<state>/collapse_undo.txt`.

**Exceptions:** the dash rule cannot tell an episode dir from a real sibling series (`Terra X` vs. `Terra X - History`). List keepers in `collapse_skips.txt` (next to the config, one directory name per line, `#` comments allowed) — or pass `--collapse-skips <PATH>`. Directories containing subdirectories are always left alone.

Measured on the live pool (2026-11-01): 212 candidate groups (34 `-Folge`, 178 dash) / 2237 files — always review the plan before applying.

##### Merging case-variant duplicates

Historic runs created directories that differ only in case (`ROTE ROSEN` / `Rote Rosen` / `rote rosen`) under the organize roots `KrimiHD` / `SerienHD` / `DokHD`. `--merge-duplicates` consolidates them.

```bash
python -m move_transcoded --merge-duplicates --dry-run    # report only, changes nothing
python -m move_transcoded --merge-duplicates --apply      # execute
```

`--merge-duplicates` alone is a dry run too (as with all actions); `--dry-run` only makes it explicit.

**Test one group first** — restrict the run to a single group (name matching is case-insensitive against any spelling):

```bash
python -m move_transcoded --merge-duplicates --dry-run --merge-only "Terra X"
python -m move_transcoded --merge-duplicates --apply   --merge-only "Terra X"
```

Other groups are reported as `filtered_out` and left untouched. In the **Duplikate** tab the same filter is a text field ("Nur diese Gruppe(n)"). The filter is applied **before** the case-insensitivity pre-scan, so a broken group elsewhere cannot block a single-group test.

**Aborts on case-insensitive resolution:** if two spellings resolve to **one** directory (identical `st_dev`/`st_ino` — SMB access from Windows, or a case-insensitive `shfs`), the merge **aborts without changing anything** and exits with code 1. It is therefore unusable over SMB/Windows by design and only runs on the Linux side (container on the user share). Never work around this via `/mnt/disk*`.

**From the web UI** (Dashboard, section "Duplikate (case-Varianten)"): **Merge prüfen (Dry-Run)** and **Merge anwenden**. Both run inside the container. `merge_overrides.txt` is expected next to the config (`/config/merge_overrides.txt`); the undo log goes to `/state/merge_undo.txt`.

**Reports:** every merge run (dry run and apply) writes two files into the state dir:

| File | Content |
|---|---|
| `/state/merge_report.txt` | self-contained run report: header (time, mode, roots, tv dir, overrides file) plus every logged line (`MERGE GROUP`, `MERGE MOVE`, `MERGE CONFLICT`, `MERGE RMDIR`, `MERGE ABORT`, `MERGE SUMMARY`) |
| `/state/merge_summary.txt` | per-group table (root, target spelling, moves, conflicts), totals and the variant list per group |

The UI shows both (button **Report anzeigen**), and they are exposed as JSON via `GET /api/merge-report`.

**Pinning target spellings:** if a target spelling in the dry run is not what you want, pin it in `merge_overrides.txt` (next to the config; template `merge_overrides.example.txt`):

```
# <match> = <Target Name>   (match is case-insensitive against every variant)
Babbel Net! = Babbel net!
```

The **right-hand side** is the resulting folder name; the left side only needs to match the group's key in any spelling. Overrides beat searches.xml and the built-in rule, and may introduce a brand-new spelling. Unused entries are reported as `MERGE OVERRIDE unused`. Alternate path: `--merge-overrides <PATH>`.

Rules: target spelling = existing directory / searches.xml, otherwise a mixed-case variant (clean whitespace wins, then mixed case, then fewest capitals, then lexicographic). Files are **never renamed** and **never overwritten** — a name that already exists in the target moves to `<media_root>/tv/.merge_conflicts/<Root>/<source-dir>/<file>` (hidden and **outside** the genre roots so the pool/series index does not read it). Emptied sibling dirs are removed only afterwards. Every move is logged to `<state>/merge_undo.txt`.

##### Version display

The app bar shows the running build as `<package version> · <commit>` (e.g. `0.1.0 · e75c4d3`), so it is always clear which build produced a given state or report.

- The hash is captured **at image build time**: the `commit-info` stage runs `git rev-parse --short HEAD` and writes `/app/BUILD_COMMIT` (the final image carries only that file — no `git` in the runtime image). If `.git` is not part of the build context it degrades to `unknown`, never failing the build.
- `MOV_FROM_TRANSCODED_COMMIT_FILE=/app/BUILD_COMMIT` points at it; `GET /api/status` returns `version` and `commit`.
- The merge report/summary headers carry the same identity (`version : 0.1.0 · <commit>`), and the CLI writes it as the first line of `transfer.log`.
- Requires `.git` in the build context: `.dockerignore` deliberately does **not** exclude it, and it must stay that way.

##### Data safety

Moving data must never lose or overwrite anything. The guards below are enforced in code and covered by tests:

- **Never overwrite:** before every move the destination is checked with `lexists`. An existing destination is reported as `CONFLICT` and skipped. (`os.rename` silently overwrites on Linux, so this check is what actually prevents data loss.) The merge additionally makes quarantine paths unique (`name__N`), so a repeated run cannot clobber a file parked earlier.
- **Verify the move:** the destination size is compared against the source size; a mismatch is logged as `MERGE VERIFY ERROR` / `VERIFY ERROR` and fails the run.
- **Never delete on failure:** if the rename fails, the source is left untouched. The copy fallback (`*.partial-<rand>`) verifies the size and the destination before swapping, and removes the source **only** after a verified copy. The merge has no copy fallback at all — a failed rename simply leaves the source in place.
- **Accounting:** the merge asserts that `entries_seen == moved + conflicts + skipped_existing + errors`; a mismatch logs `MERGE VERIFY ERROR` and sets `verified: false`. The summary carries `verified`, `entries_seen`, `skipped_existing`.
- **Remove siblings only when empty** — and only after all entries were moved.
- **Abort instead of guessing:** a case-insensitive path view aborts the whole merge before anything is touched.

If a run reports `errors > 0` or `verified: false`: do not re-run blindly — read `merge_report.txt` and inspect the affected directories first.

##### Tests

```bash
python -m unittest discover -s tests -v
```

Current state: `Ran 191 tests - OK`.

##### Data & backup

- `config.yaml` in the repo (volume source, versioned in Git)
- State (`moveplan.txt`, `to_be_moved.txt`, `undo.txt`, `transfer.log`, merge reports) under `/mnt/user/appdata/move_transcoded/state/` — copy the directory for a backup.
- Fresh state: stop the container, delete `appdata/move_transcoded/state/*`, restart.
- FreeFileSync/backup to a case-insensitive NTFS target fails while case-variant dirs exist: run the merge first, then mirror.

##### Komodo notes

- Set environment variables in the stack settings, not in `.env`.
- After `git push` → Pull & Deploy.
- **Komodo commits the stack file back into the repo** (commits like `[Komodo] … Write Stack File: update compose.yaml`). Always `git fetch` / `git pull --rebase` before pushing, otherwise the push is rejected as non-fast-forward. Treat `compose.yaml` as shared state: Komodo's last write wins for stack settings.
- The CIFS volume needs the SMB credentials in the stack env, otherwise the container fails to mount.

Agentenregeln des Ursprungs: `AGENTS.md` → Move Transcoded (`C:/repos/move_transcoded`, Vorgänger `mov_from_transcoded`).

### Docker

A combined image bundles the frontend and backend. Config files are seeded into the mounted volume on first start.

`compose.yaml` in the repository root is the deployment stack: it reads
**every** value from the stack environment (Komodo environment variables, not a
committed `.env`). Unset optional variables resolve to empty strings and simply
disable the corresponding feature.

```bash
docker compose up -d
```

| Variable | Default | Description |
|---|---|---|
| `AVIOR_DEDUP_HOST` | `0.0.0.0` | Server bind address (image default) |
| `AVIOR_DEDUP_PORT` | `8642` | Internal server port (compose maps `10011:8642`) |
| `AVIOR_DEDUP_CONFIG_DIR` | `/config` | Config directory (mounted volume, image default) |
| `TZ` | `Europe/Berlin` | Timezone for history and recording dates |
| `AVIOR_GO_MONGO_URL` | `mongodb://192.168.178.75:27017` | avior-go MongoDB instance (`log_include` terms), reachable via the `local` network |
| `TMDB_API_KEY` | – | Required to start Add Rating and Scraper jobs |
| `OMDB_API_KEY` | – | Add Rating ratings from OMDb |
| `OLLAMA_BASE_URL`, `OLLAMA_BASE_URL_FALLBACK`, `OLLAMA_MODEL`, `OLLAMA_MODEL_FALLBACK` | – | Add Rating LLM plot comparison (primary and fallback instance) |
| `OLLAMA_REASONING_EFFORT`, `OLLAMA_NUM_CTX` | – | Add Rating LLM request options |
| `TRAKT_KEY` | – | Optional, passed through by the library |
| `AVIOR_DEDUP_MOVE_TRANSCODED_CONFIG` | `/config/move_transcoded/config.yaml` | Optional override of the Move Transcoded config path; leave unset in the stack so the bundled default is seeded |
| `LLM_CHAT_BASE_URL`, `LLM_CHAT_MODEL` | – | Enable the Move Transcoded LLM genre fallback for recordings no rule classifies |
| `LLM_CHAT_API` | `openai` | `openai` posts to `/chat/completions`, `ollama` to the native `/api/chat` |
| `LLM_CHAT_API_KEY` | – | Bearer token of an OpenAI-compatible host (Gemini AI Studio); a local Ollama needs none |
| `LLM_CHAT_NUM_CTX`, `LLM_CHAT_REASONING_EFFORT` | – | Per-request context (native Ollama only) and thinking budget (`none` … `high`) |
| `LLM_CHAT_TIMEOUT_SECONDS`, `LLM_CHAT_SLOW_TIMEOUT_SECONDS`, `LLM_CHAT_RESULT_CHARS` | `15`, `45`, `4000` | First attempt, one retry for a slow model, and a length warning threshold (the answer is never cut — 40 items produce ~5-6k chars) |
| `LLM_CHAT_RPM` | `15` | Requests per minute the host allows (Gemini free tier); the scan paces the chunks accordingly. `0` disables pacing |
| `LLM_CHAT_CHUNK_SIZE` | `20` | Recordings per request; `40` halves the request count (and the daily quota use) at the cost of a larger prompt |

Build-time only, set in the Komodo build configuration rather than the stack
environment: `GIT_TOKEN` and `MOVIE_NFO_LIB_REF` (image default `v1.2.2`, shown
in the Add Rating header).

### Frontend development

Frontend is in `frontend/`, built with Vite. A nix shell provides pnpm:

```bash
nix-shell
cd frontend
pnpm install
pnpm dev       # Dev server, proxies API to localhost:8642
pnpm build     # Production build to frontend/dist/
```

## Configuration

Bundled defaults ship in `src/avior_dedup/config/`; the writable runtime copies
live in `AVIOR_DEDUP_CONFIG_DIR` (default for the image: `/config`), grouped by
module:

```
/config/
├── run_history.sqlite              # shared run history (all modules)
├── dedup/
│   ├── ignored_files.yaml
│   ├── ignored_dirs.yaml
│   ├── suffixes.yaml
│   ├── episode_keywords.yaml
│   ├── series_marker_scores.yaml
│   ├── semantic_prefixes.yaml
│   └── path_suggestions.yaml
├── searchmove/
│   ├── searchmove_paths.yaml
│   ├── searchmove_templates.yaml
│   └── searchmove_ignored_dirs.yaml
├── add_rating/
│   ├── addrating_<run_id>.log
│   └── source_dirs.yaml
├── scraper/
│   ├── movie_genres.yaml
│   ├── scraper_ignored_dirs.yaml
│   └── source_dirs.yaml
└── move_transcoded/
    ├── config.yaml               # seeded from the bundled default
    ├── merge_overrides.txt
    └── collapse_skips.txt
```

Move Transcoded keeps its runtime state (`moveplan.txt`, `to_be_moved.txt`,
`undo.txt`, reports) in the `/state` volume defined by its `config.yaml` paths.

`known_series` restores series identity for files that match no existing series
directory and carry no episode marker — the job the retired `searches.xml` did:

```yaml
known_series:            # 'Name: genre' creates '<genre root>/Name'
  "Tatort": krimi
  "Abenteuer Wildnis": dok
  "Die Ernährungs-Docs": # no genre: override/EPG/keywords/pool presence decide
```

The mapping is hand-maintained (Config page → *Bekannte Serien*, `Name = genre`
per line); a plain name list is accepted too.

Genre detection by heuristic is deliberately conservative: filename/EPG
keywords, EPG title prefixes and description phrases are substring guesses, so
those targets are marked *weak* and handed to the LLM for confirmation
(`LLM GENRE OVERRIDE:` when it disagrees). Existing series dirs, `known_series`
entries with an explicit genre and pool evidence stay *strong* and are trusted
without asking. When the model answers `unknown`, the recording is queued
regardless of the fallback setting; `weak_genre_fallback` only decides what
happens when there is no LLM answer at all (`rule` keeps the guess — set it to
`queue` for a fully automatic, no-guessing pipeline).

Recordings that no rule classifies land in the **review queue**. With a chat
endpoint configured (`LLM_CHAT_BASE_URL` + `LLM_CHAT_MODEL`) one batched request
asks a model for a genre per queued recording — not per file, and only for the
leftovers, so a scan with clean rules never calls it. Verdicts are validated
against the genres in the run's scope — films and shows included, so the model
can name what a recording really is instead of forcing it into a concert — and
logged as
`LLM GENRE: …`, counted as `llm=N` in the summary and cached in
`<config_dir>/move_transcoded/llm_genre_cache.json` (keyed by model, the short
reason included), so a re-scan is stable and free. Delete that file to force
fresh verdicts (e.g. after changing the prompt); a model change invalidates it
automatically.

The run log documents every step, so the quality can be judged without the UI:

```
LLM GENRE REQUEST: items=3 model=gemini-3.5-flash-lite api=openai genres=[krimi, serien, dok, musik]
LLM GENRE: Wilde Wälder -> dok — Dokumentation über den Böhmerwald (gemini-3.5-flash-lite)
LLM GENRE UNKNOWN: Sommerfest 2024 — Titel nennt weder Serie noch Genre (stays in the queue)
LLM GENRE OVERRIDE: Das große Konzert: keyword rule 'musik' -> dok — Blasmusik-Doku
LLM GENRE RESPONSE: 4.32s, answers=3 verdicts=2 unknown=1 model=gemini-3.5-flash-lite
LLM GENRE SUMMARY: weak=1 queue_promoted=1 overridden=1 verdicts=2
TRANSFER PLAN: … -> /media/tv/DokHD/DokHD5 (LLM genre 'dok' — Dokureihe laut EPG)
```

A verdict in an excluded genre (`filme`, `unterhaltung`) is never moved: the
run logs `TRANSFER QUEUE: … (LLM: 'filme' — handled manually after scraping)`,
which is also the case for a weak keyword guess that the model calls a film.
Requests are paced to `LLM_CHAT_RPM` (default 15 = one chunk every 4 s) because a
burst is answered with `429`. Quota answers ("exceeded your current quota") stop
the run at once — `LLM GENRE ABORT` names the skipped chunks and the cached
verdicts — while a plain rate limit is retried once after a full interval, so a
later scan simply continues where the cache left off.

`LLM GENRE CACHE:` counts verdicts answered without a request, `REJECTED` names
an answer outside the scope, `ERROR` an unusable answer (the recording stays
queued), and the transfer summary repeats the counters as
`llm=N weak=N llm_overridden=N`. Any failure — timeout, HTTP error, unusable answer —
logs `LLM GENRE ERROR` and leaves the file in the queue.

On start the directory is migrated once from the old flat layout (configs
move into their module folder) and missing bundled defaults are copied in.
You can edit the YAML files from the web UI or directly:

- `ignored_files.yaml` -- filenames to skip
- `ignored_dirs.yaml` -- directories to skip
- `suffixes.yaml` -- file suffixes and video extensions
- `episode_keywords.yaml` -- keywords that prevent episode number stripping in semantic mode; these safeguards remain active with distinct-episode filtering
- `path_suggestions.yaml` -- directory suggestions for the web UI dropdowns

The Move Transcoded `config.yaml` is the single source for its paths and
genre rules; relative paths in it (log, plan, undo) resolve inside
`<config_dir>/move_transcoded/`.

Saved source directories of the Add Rating and Scraper forms live in the
per-module `source_dirs.yaml` files, same style as `path_suggestions.yaml`.
On start, rows previously stored in `run_history.sqlite` are moved there once
and the `source_dirs` tables are dropped.

When `--require-identical-nfo-year` is enabled, recordings with known NFO years
must have the same year. Recordings without an NFO year remain eligible for
semantic grouping with other recordings that also have no NFO year; a known
year and a missing year are kept separate.

`--require-identical-txt-year` follows the same rule: equal known TXT years
may group, two missing years may group, and a known year is kept separate from
a missing year.

## Project layout

```
src/avior_dedup/
├── cli.py              # CLI entry point
├── config/             # YAML config files and loader
├── dedup/              # Core dedup logic
│   ├── scanner.py      # Directory walking, duplicate detection
│   ├── planner.py      # Move plan building and execution
│   ├── reporting.py    # Log sorting and summary
│   ├── normalize.py    # Filename normalization
│   ├── suffix.py       # Suffix matching
│   └── models.py       # FileRecord, MoveAction
├── searchmove/         # Content-based search & move module
├── add_rating/         # NFO ratings/plot/scrape module (movie_metadata)
├── scraper/            # NFO creation for missing metadata (movie_metadata)
├── move_transcoded/    # Transcode transfers, plan/undo, merge & collapse
└── server/             # Web interface
    ├── server.py       # FastAPI + WebSocket progress
    ├── addrating_routes.py  # Add Rating jobs, log stream, source dirs
    ├── scraper_routes.py    # Scraper jobs, genres, ignored dirs
    ├── movetranscoded_routes.py  # Move Transcoded jobs, plan/undo/reports/config
    ├── run_utils.py    # Shared retry output naming
    ├── schemas.py      # Pydantic models
    └── progress.py     # Thread-safe progress reporter
```


