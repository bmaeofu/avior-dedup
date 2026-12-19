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

Weitere Unterlagen aus dem Ursprungs-Repo: `docs/add_rating/` (Beschreibung, Pläne, Specs).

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

Weitere Unterlagen aus dem Ursprungs-Repo: `docs/scraper/superpowers/` (Pläne, Specs).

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
uv run avior-move-transcoded --reclassify-audit        # read-only genre audit
uv run avior-move-transcoded --reclassify-apply        # dry run from saved approvals
uv run avior-move-transcoded --reclassify-apply --apply
uv run avior-move-transcoded --reclassify-undo
uv run avior-move-transcoded --reclassify-retry 138   # retry failed sets from one run
```

Other flags: `--merge-only NAMES` (restrict a merge run to specific groups),
`--undo-file PATH` (undo from an archived `undo_NNN.txt`), `--genres all|serien,krimi,dok`,
`--merge-overrides PATH`, `--collapse-skips PATH`, `--config PATH`,
`--reclassify-only NAMES` (limit the audit to comma-separated directory labels,
e.g. `KrimiHD/SOKO,SerienHD/Babylon`).

A reclassify apply moves a video and all of its existing siblings as one set:
if any source is missing, any destination is occupied or a move fails, nothing
is moved and already moved siblings are rolled back. Each apply run writes
`/state/reclassify_errors_run_<id>_<datetime>.log` with a run-id/datetime header
and a `retry=<source>|<target>` line per failed set. The Audit page lists these
logs and can start a `reclassify_retry` job; CLI equivalent is
`--reclassify-retry <run-id> [--apply]`.

`--reclassify-audit` checks existing directories in KrimiHD, SerienHD and
DokHD against file names, EPG data and the configured `LLM_CHAT_*` model. It
never moves anything: it writes `reclassify_report.md` and
`reclassify_report.csv` to `/state`, with confident mismatches and uncertain
cases in separate sections. LLM verdicts go into a separate
`llm_genre_audit_cache.json`, so the production genre cache is untouched. The
configured free model always runs first; on a quota stop the cheapest OpenCode
Go model answers the remaining items into a separate
`llm_genre_audit_cache_paid.json`. The Go catalog is re-ranked at every LLM run
start (`LLM PAID SELECTION:` in the log), so a stale env model or base URL is
ignored. A re-run continues from both caches. A
finished report with failed or rejected chunks is a successful job with
`RECLASSIFY AUDIT: completed with warnings` in the log; a quota abort still
fails so the next start resumes. The report also has a structured
`reclassify_report.json` with stable row IDs. The
design is in `docs/move_transcoded/superpowers/specs/2026-12-19-reclassify-audit-design.md`.

Review and execution happen in the web UI under **Move Transcoded → Audit**:
three separate tables (unambiguous directories, mixed directories with one row
per movie, review list). Each table has its own "Alle freigeben",
"Sichtbare markieren" and "Freigaben speichern" controls, alongside per-row
approval, header sorting, text search and "Aktuell"/"Ziel" filters. The saved
approval file is shared across the three tables. Buttons start the audit or
apply approved moves. Approvals
are saved as `reclassify_approved.json` in `/state`; the apply job builds
`reclassify_moveplan.txt` and moves only approved rows using the container's
safe mover, recording `reclassify_undo.txt`. When a target directory already
exists, individual sibling sets are merged into it; a real filename conflict
rolls back all sets of that directory. A changed report invalidates saved
approvals. Design:
`docs/move_transcoded/superpowers/specs/2026-12-19-reclassify-approval-design.md`.

In the web UI, **Move Transcoded → New run** starts Scan/Apply/Undo (Undo takes
an optional archive file), **Runs** lists every run with live output, **Plan**
edits `moveplan.txt` and `to_be_moved.txt`, **Duplicates** runs and reports
merge/collapse, **Audit** reviews and applies reclassification results, and
**Config** edits the YAML file structurally or as raw YAML.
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

##### Merging single-movie directories (Duplikate tab)

`--single-movie-dirs` finds directories that contain recordings of a single
episode plus their sidecar files (no subdirectories; multiple recordings only
when their stems differ solely by copy/part markers such as `(2_3)`) and groups them under a
proposed common target directory. The proposal is shortened compared with the
episode directory name and is derived from an existing sibling series directory,
the sidecar `Title=` line, or the common name shared by several single-movie
directories (for example `Darauf baut die Welt - Keramik` /
`Darauf baut die Welt - Metall` → `Darauf baut die Welt`, or
`Ein Hauch von Amerika-Folge 3_ …` → the existing `Ein Hauch von Amerika`).
Following the organization rules, a repeated EPG `Title=` prefix before `:`
(at least two directories) wins over a shorter existing/dash prefix: e.g.
`Title=Über Österreich - Die vierte Erkundung: Der Süden` proposes the target
directory `Über Österreich - Die vierte Erkundung`.
Groups of at least two directories — or one directory with an existing shorter
target — are reported; multi-episode and nested directories are left alone.
Proposals consisting only of function words (`Mit dem`, `Von der`, …) are
rejected so unrelated titles such as `Mit dem Rad auf Irland` and
`Mit dem Zug von Berlin nach Peking` are not grouped under a generic prefix.

```bash
python -m move_transcoded --single-movie-dirs            # dry-run report with proposals
python -m move_transcoded --single-movie-dirs --apply    # apply every proposed target
python -m move_transcoded --single-movie-dirs --single-movie-llm  # + LLM review (LLM_CHAT_*)
```

With `--single-movie-llm` (or the UI button “Vorschläge durch LLM prüfen” /
`GET /api/movetranscoded/single-movie-dirs?llm=1`) the algorithmic proposals
are additionally reviewed by the configured `LLM_CHAT_MODEL`: the model sees
the group directories, films, EPG titles, target options and a sample of
existing movies in candidate target directories, and may keep, change or drop
a group. Changes are accepted only when the new target contains a substantive
word and is grounded in the group's options/directories/films or an existing
directory; plan failures or a missing model keep the algorithmic proposals.

The target can be changed per group with `--single-movie-targets`: pass a JSON
object or a file with `<group-id> = <target>` lines; groups missing from the
mapping are left untouched. Group ids look like `DokHD|Darauf baut die Welt`.
Files are moved with their siblings, never overwritten, size-verified, and
emptied source directories are removed; reports and the undo log land in
`<state>/single_movie_report.txt`, `<state>/single_movie_summary.txt` and
`<state>/single_movie_undo.txt`. In the UI (**Duplikate** tab, section
“Einzel-Film-Ordner zusammenfassen”) the preview groups can be selected and the
common target directory chosen per group before applying.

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

Weitere Unterlagen aus dem Ursprungs-Repo: `docs/move_transcoded/` (Migration, Keyword-Vorschlag, Beispiel-Configs).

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
| `LLM_CHAT_PAID_API_KEY` | – | Key of an OpenCode Go subscription; **without it no paid fallback is used** |
| `LLM_CHAT_PAID_BASE_URL` | `auto` | Ignored: taken from the live Go catalog (`/inference/go/openai/v1`) |
| `LLM_CHAT_PAID_MODEL` | `auto` | Ignored: the cheapest Go chat model by monthly allowance / token price is chosen at every run start |
| Go client headers | automatic | Requests send `User-Agent: avior-dedup/0.1` and a stable `x-opencode-session`; Go rejects generic HTTP-library agents |
| `LLM_CHAT_PAID_API`, `LLM_CHAT_PAID_NUM_CTX`, `LLM_CHAT_PAID_REASONING_EFFORT`, `LLM_CHAT_PAID_RESULT_CHARS` | `openai`, – | API style and per-request overrides for the paid host |
| `LLM_CHAT_PAID_RPM`, `LLM_CHAT_PAID_CHUNK_SIZE`, `LLM_CHAT_PAID_TIMEOUT_SECONDS`, `LLM_CHAT_PAID_SLOW_TIMEOUT_SECONDS` | `15`, `20`, `15`, `45` | Pacing/timeout for the paid host; empty values keep those defaults |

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

## Externe Systeme

### avior-mediamanagement (Ursprungs-Repo `DVBviewer_timer`)

Verwaltet die Aufnahme-Timer und stellt die OpenAI-kompatible Chat-Schnittstelle
bereit, die der LLM-Fallback von Move Transcoded verwendet. Die Regeln für
Agenten stehen in `AGENTS.md` → Timer-Verwaltung.

#### Aus dem Ursprungs-Repo `C:/repos/DVBviewer_timer/README.md`

##### Avior Mediamanagement

FastAPI and Vue/Vuetify service for automated TV recording and media library management. It reads the complete EPG of an explicit channel whitelist, applies configured film rules, plans timers on a DVBViewer Media Server or Tvheadend instance, scans recordings on disk, compares duplicate copies by resolution, length, and log, cleans the recording drive, answers questions in a chat interface, and manages access through local accounts or OpenID Connect single sign-on.

Timer creation and reconciliation run automatically. The GUI handles configuration and monitoring; manual timers and legacy saved-search timers can suppress duplicate additions, and this service never edits or deletes them.

###### Deploy with Komodo on UNRAID

1. Clone this repository into the Komodo stack and create the persistent directories on the user share.

   If you are migrating from the earlier `dvbviewer_timer` directory name, move the existing state directory first because timers, accounts, and run history live there:

   ```sh
   mv /mnt/user/appdata/dvbviewer_timer /mnt/user/appdata/avior_mediamanagement
   ```

   Create the config and state directories, copy the example config, and set ownership:

   ```sh
   mkdir -p /mnt/user/appdata/avior_mediamanagement/config /mnt/user/appdata/avior_mediamanagement/state
   cp config.example.yaml /mnt/user/appdata/avior_mediamanagement/config/config.yaml
   chown -R 99:100 /mnt/user/appdata/avior_mediamanagement
   ```

   The container runs as UID/GID `99:100` by default. Set `PUID` and `PGID` in the stack if the appdata share uses different ownership. Never access or mount `/mnt/disk*`.

2. Set `GIT_TOKEN` in the Komodo stack environment. Compose passes it as a build argument to fetch the private `movie_nfo_lib` package (`movie-metadata` tag `v1.0.77`); without it, variable interpolation fails immediately. Set `DVBMS_USER` and `DVBMS_PASS` if the Media Server requires authentication, and `LLM_API_KEY` only if the optional classifier is enabled. Keep DVBMS and LLM credentials in the runtime environment. Set `DVBVIEWER_TIMER_PORT` to change the host port (default `10015`).

3. Edit `/mnt/user/appdata/avior_mediamanagement/config/config.yaml` or configure the service in the GUI after the first start. Set `server.base_url` to a DVBMS URL accessible from inside the container. Set `avior_go.mongo_url` to `mongodb://192.168.178.75:27017`, keep `database: "Avior"`, and verify the container can connect to port `27017`. On every reconciliation, the service reads the `name_exclude` and `sub_exclude` collections directly (field `Name`). Add exact DVBMS channel IDs to `channels`, populate `film_rules`, confirm `/media/tv` and `/media/transcoded`, and review the quality, timer-cap, padding, recording, timezone, and reconciliation settings. Empty channel or rule lists, or an unset Mongo URL, disable automatic scheduling.

4. Deploy the stack. The container is named `avior-mediamanagement`; inspect it with `docker logs avior-mediamanagement` and `docker exec -it avior-mediamanagement sh`, then open `http://<unraid-host>:10015`. On restart, the service waits one `timer.reconciliation_interval_seconds` if `state/last-run.json` records a prior run, or reconciles immediately if that file is absent. Only the Overview buttons or a `POST` to `/api/reconcile` or `/api/replan` trigger an immediate cycle; config saves, exclusions, and inclusions are stored and applied on the next scheduled cycle. See *Driving the service from the command line* for the HTTP endpoints and request bodies. Check Overview for connection, scanned-root, API, and timer-operation status.

Compose mounts the user share `/mnt/user/media` at `/media` read-only, configuration at `/config`, and SQLite state at `/state`. Existing movies, logs, and sidecars are never modified. The application scans configured roots recursively and considers only `.mkv` files for planning.

###### Accounts and roles

The service defines three roles. The server enforces permissions on every endpoint, and the GUI omits tabs the active role cannot open.

| Role | May open |
|---|---|
| `admin` | all tabs, and is the only role that manages accounts |
| `user_ti` | Overview, Chat, Timer planning, Timers, Filmdatenbank |
| `user_ro` | Overview, Chat |

####### Film database tab

Filmdatenbank embeds the film database (`vendor/movie-db`) as a second container in this stack. The `movie-db` container listens on `http://movie-db:3000` inside the compose network; this service proxies it under `/movie-db/` and forwards the signed-in user via `x-user-id`, `x-user-name`, `x-user-email`, and `x-user-groups`. Because the film database relies on these headers, it does not maintain its own login or session and refuses requests without them.

The proxy client initializes lazily on the first `/movie-db` request to avoid loading the TLS certificate store at startup (which adds roughly 250 ms on Windows).

Clicking Abspielen in the film dialog launches the client's media player (`dvbplay://` on desktop, an SMB intent on Android). Because the dialog runs inside an iframe, the click navigates the top-level window so browsers allow launching an external protocol. The standalone film database navigates its own window.

The film database stores paths relative to Kodi's mount root (`/media/FilmeHD/...`), while this container mounts the share one level deeper (`/media/tv/FilmeHD/...`). The container checks the stored path directly first and then prepends `MEDIA_PATH_PREFIX` (default `/media/tv`), stripping any leading `/media` before joining so paths never double up as `/media/tv/media/FilmeHD/...`. When a movie row lacks a `poster_url`, the container locates `<Name>-poster.jpg` beside the recording and writes the path back on first view, scanning disk once per film. Abspielen sends the resolved share path (`dvbplay://192.168.178.75/media/tv/FilmeHD/...`) to the client.

The `movie-db` container requires `TMDB_API_KEY` (and optionally `OMDB_API_KEY`). Create its data directory once before the first deploy:

```sh
mkdir -p /mnt/user/appdata/avior_mediamanagement/movie-db
cp -a /mnt/user/appdata/movie-db/filmdatenbank.db* /mnt/user/appdata/avior_mediamanagement/movie-db/
chown -R 99:100 /mnt/user/appdata/avior_mediamanagement/movie-db
```

Personal marks (seen, wanted, rating, watch status, and notes) live in a single database, `state/media-marks.sqlite`. Each row stores one account's data for one work. The key is never the DVBViewer recording name: `tmdb:<id>` wins when the NFO or the film database provides it; otherwise the only reliable identity is the sidecar's Series field plus its Info (episode name), from `.txt` with `.log` as fallback. The shared `movie_metadata.episode_identity` removes episode numbers from that pair using avior-dedup's rule; the `episode_keywords.yaml` keep lists preserve the number where episode names repeat, so different episodes do not collapse. Configured series prefixes, banners and duplicate strip patterns are removed as well. A filename key - with the DVBViewer date/time/channel stamp removed - and the old stamped spelling are kept only as aliases, so a file rename, a deduplication move, an episode-marker change or an older mark row still resolves to the same work. Stamped rows from earlier versions are merged once at startup, field by field, newest non-null value winning: a note in one row survives beside a rating in the other. Both the Media Library and the film database read and write the same rows. Every library row provides Seen and Wanted checkboxes plus a MARKS dialog for rating, watch status, and notes, and the tables display rating and status as sortable columns. The status carries its decision date (`status_at`, a calendar day in `timer.timezone`): every choice of Seen, To watch or No interest stamps the current day, even when the same status is written again; the MARKS dialog shows the day in an editable date field (a manual value wins on save), and the status pill's tooltip names it. Clearing the status clears the date. Rows marked before the column existed are backfilled once from `updated_at` (converted to the local day): that timestamp records the row's last change of any field, so the imported date is an approximation, not a second record of the decision. A row without a status stays without a date. On first start, any legacy `library-marks.sqlite` and `movie-user-data.sqlite` files are imported once and left untouched as backups.

`tools/import_movie_db_userdata.py` migrates older user rows from `filmdatenbank.db`. It matches each legacy username to an account by name or email local part, prints `NICHT ZUGEORDNET` for unmatched names, and drops the old tables only after every name is mapped:

```sh
python tools/import_movie_db_userdata.py   --films /mnt/user/appdata/avior_mediamanagement/movie-db/filmdatenbank.db   --users /mnt/user/appdata/avior_mediamanagement/state/users.sqlite   --target /mnt/user/appdata/avior_mediamanagement/state/media-marks.sqlite   --apply
```

Pass `--map ALT=KONTO` to assign a name manually. Pass `--drop` to remove the old tables once nothing remains unassigned; `--drop` refuses to run unless a `filmdatenbank.db.pre-import` backup exists beside the database.

####### Single sign-on

OpenID Connect sign-in is configured through environment variables: `OIDC_ISSUER`, `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET`, `OIDC_REDIRECT_URL`, `OIDC_SCOPE`, `OIDC_ADMIN_GROUP`, `OIDC_USER_GROUP`, and `OIDC_LOCAL_LOGIN`. The identity provider assigns `admin` or `user`; the finer split between `user_ti` and `user_ro` stays in this service and is edited under Accounts. Setting `OIDC_LOCAL_LOGIN=true` keeps local password sign-in available when the provider is unreachable.

Setting `ADMIN_TOKEN` enables an optional administrator token that signs in without OIDC or local password login. The browser login card shows an admin-token field (`POST /api/auth/token-login`) that sets a normal `HttpOnly` session cookie, and API callers can send `Authorization: Bearer <token>`. Leave `ADMIN_TOKEN` empty to disable token authentication. Rotating or clearing `ADMIN_TOKEN` invalidates every session issued under the old token on restart.

See `docs/authentik.md` for the Authentik setup: the `rc-timercontrol-admins` and `rc-timercontrol-users` groups, the `groups` scope mapping, the provider, and the redirect URI.

On first start with an empty state directory, the service creates an `admin` account with password `admin` so you can sign in immediately. Set `ADMIN_PASSWORD` in the Komodo stack environment to override that initial password:

```
[auth] Erstes Konto 'admin' angelegt (Standard), Startpasswort: admin
```

The header and login card label both markers, e.g. `Commit 71259b2 · Bibliothek v1.2.0`. The commit is the tree the image was built from: `git rev-parse HEAD` at build time, written to `/app/.deploy-sha`. The chip shows the same seven characters GitHub uses and links straight to `…/commit/<full sha>`; hovering shows the full SHA. A package hash (no checkout at build) is shown without a link. `GET /api/health` reports `deploy`, `deploy_full`, `deploy_source` and `deploy_mismatch` without a session, so a deploy can be compared against the pushed commit. The second value is the **Shared Library version**: the `movie_nfo_lib` release the image was built with, read from the `pyproject.toml` pin at build time (`/app/.deploy-lib`, e.g. `v1.2.0`). The library's own `__version__` is only a fallback - its tag `v1.0.81` still said `1.0.79` while its `pyproject` declared `1.0.0`, so neither identifies a release. Without a pin, the index's content hash answers, then its scan time. The media library's heading carries the scan time itself (`Letzter Scan: …`). If a browser displays an older value, it is running a cached page or an older container.

Failed logins trigger a growing delay after three wrong passwords and block the client IP for five minutes after ten failures. Because the counter lives in memory, restarting the container resets it.

Every local account, including the initial `admin` account, must change its initial password on first sign-in before accessing anything else. The default `admin` password is exempt from the eight-character minimum for this reason. Administrators create, reset, and delete accounts under Accounts; the service refuses to delete the last administrator or the currently signed-in account. Resetting or changing a password invalidates all existing sessions for that account, while the browser that performed a self-service change receives a fresh session cookie.

####### Forgot the password of the first account

If the `admin` account has never signed in (`must_change_password` is still set), `ADMIN_PASSWORD` resets it on the next restart:

1. Set `ADMIN_PASSWORD` in the Komodo stack environment (any value works for the first sign-in, including `admin`).
2. Restart the container. The log prints `[auth] Startpasswort von 'admin' aus ADMIN_PASSWORD gesetzt`.
3. Sign in with that password and set a permanent one.

Once the account has been used, `ADMIN_PASSWORD` is ignored. To reset all accounts completely, stop the container, delete `/mnt/user/appdata/avior_mediamanagement/state/users.sqlite`, and start the container again; a fresh database recreates `admin` with password `admin`.

Accounts and sessions are stored in `/state/users.sqlite`. Passwords use PBKDF2-SHA256 with a per-user salt, and sessions store the SHA-256 hash of a random token. Session cookies set `HttpOnly` and `SameSite=Lax`, omitting `Secure` because the service runs over plain HTTP inside the LAN.

###### Configuration notes

- `server.base_url`: HTTP(S) base URL for DVBViewer Media Server.
- `epg.refresh_interval_seconds`: interval between full EPG fetches from DVBMS. Default `43200` (12 h), matching DVBMS's own EPG update cycle. Between refreshes, the service reads the stored snapshot in `/state/epg.sqlite` so container restarts do not trigger a fetch. Events that have already ended are never returned from the store.
- `avior_go.mongo_url`: MongoDB connection URL, e.g. `mongodb://192.168.178.75:27017`. On every reconciliation, the app reads `Avior.name_exclude`, `Avior.sub_exclude`, `Avior.log_include`, `Avior.log_exclude`, `Avior.duplicate_strip_patterns`, `Avior.lower_quality_action`, and `Avior.higher_quality_action` directly from MongoDB. A read failure is reported as `error` and blocks timer mutations so the planner never acts on stale or missing exclusions.
- `avior_go.database`: Avior database name, default `Avior`.
- `avior_go.timeout_seconds`: MongoDB server-selection and connect timeout, default `10`.
- `channels`: explicit whitelist records with `channel_id`, `epg_id`, display `name`, and optional broadcast `resolution` (`576`, `720`, `1080`, `1088`, `2160`). Each record can also override per-channel timer settings: `pre_minutes`/`post_minutes`, `epg_timing` (start and stop by EPG running status, requires PDC), `recording_format` (`ts`, `mpeg`, or `audio`), and `radio: true` for audio-only channels (records format `0` and skips after-recording tasks). Unset fields inherit from the `timer` block. Because DVBMS reissues `channel_id` when rescanning a transponder, a configured channel missing from DVBMS is reported in `unavailable_channels` and skipped without aborting the cycle. The API refreshes channel names and never adds channels automatically.
- `series.episode_patterns`: ordered regexes that detect whether an EPG title includes an episode marker. They serve two purposes: the series/film split in Overview and the episode identity of a recording. Film rules cannot test episode patterns because markers are too inconsistent to drive scheduling, and an unanchored title keyword can match unrelated shows (`frühling` in "Ein Jahr auf unserer Erde: Frühling"). Anchor title patterns with `^(?:...)` for prefix matching like a plain DVBViewer search. The defaults match `S01E02`, `(2/4)`, `(74)`, `(4402)`, `Staffel 3, Folge 12`, `2x07`, and textual `Folge`/`Episode`/`Kapitel`. These differ from `movie_nfo_lib` filename patterns because filenames cannot contain `/`: Avior-Go writes `(2_4)` on disk, while EPG titles use `(2/4)` and daily soaps use five-digit counters. Invalid regexes are rejected at config load.
- `film_rules`: ordered include/exclude rules over supported EPG fields. `weekday` uses three-letter English abbreviations (`mon` to `sun`), so `regex '^(sat|sun)$'` restricts a weekly show to weekends. The GUI can add rules and conditions, and the validated YAML editor exposes all configuration fields.
- `media.genre_keywords`: extra keywords mapped to a genre (`doku: ["planet"]`). Only words listed here are active; custom filing words in external rules files stay inactive until added here. Matching uses whole words against the series portion only, and unknown genres are ignored.
- `media.genre_rules`: optional read-only path to `move_transcoded`'s `config.yaml`. The service imports `series_genre_overrides` (manual corrections) and `epg_genre_rules` (broadcaster Info-line genre words), skipping `filename_keyword_rules` because those rely on multiple signals in `move_transcoded`. Rule words match only as whole words in the series part before `" - "`, so an episode title never decides the genre and "Tatorte" does not match "Tatort". Keep curating the lists in `move_transcoded`; a missing file leaves the built-in rules active.
- `media.search_paths`: absolute paths under `/media`. An inaccessible root or incomplete scan raises an error and blocks timer mutations; it is never treated as an empty library.
- `media.series_prefixes`: series banners a broadcaster prepends to a recording filename while the EPG omits them, such as `Heiter bis tödlich` in `Heiter bis tödlich - Morden im Norden (3)`. Each entry is a case-insensitive regex matched at the start of the name, so spacing variants need separate patterns and literal metacharacters must be escaped. Matching recordings are also indexed without the prefix so the plain EPG title finds them, provided the remainder still includes an episode marker. Leave empty to disable the secondary key.
- `media.series_banners`: series titles placed before or after the episode name in a recording filename, such as `42 - Die Antwort auf fast alles - Bist Du psychopathisch` and `Bist Du psychopathisch - 42 - Die Antwort auf fast alles`. Each entry is a regex matched at either end so both filenames map to the bare episode name and count as the same episode. Two files reducing to the same banner-free name confirm that episode identity; a single file still requires an episode marker.
- `media.quality_tier_pattern`: suffix Avior-Go appends when keeping a second copy (`(720p)`, `(720p, STEREO)`, `(1080p, 5.1)`). The planner strips it from library filenames when checking whether a quality tier already exists so matching airings are not re-recorded. The default matches `sd`, `hd`, `uhd`, `4k`, and `720p`/`1080i` markers with an optional audio layout, leaving years and episode counters intact because they distinguish different works. Compiled case-insensitively; an invalid or empty pattern fails config validation.
- `media.refresh_known_recordings`: lets the quality policy evaluate airings that already exist in the library, regardless of film rules. An airing whose existing copy fails the policy (missing usable log, `log_include` hit from Avior's database, stereo copy when the airing is multichannel, or at least `quality.resolution_min_improvement_percent` more pixels) is scheduled again when the quality actions permit it. Avior-Go never replaces a better recording with a worse one: with `lower_quality_action = discard`, a worse airing is skipped before any log issue can request it; with `lower_quality_action = keep`, it is scheduled once per quality level (see the quality-action table below). An acceptable copy stays untouched and produces no plan row. Airings without a library copy are never recorded by this switch, nor are titles airing on three or more distinct days (recurring magazines). Keep this enabled so a broken copy of a title not covered by any rule can still be refreshed.
- `media.new_window_days`: number of days a work is shown as "new" after it is added to the share (default `90`; `0` disables it). The state is computed per query from the recording date in the sidecar (fallback: the file timestamp, which a re-encode moves) and expires automatically. Account marks remain stored in `media-marks.sqlite` (`To watch`, `Seen`, `No interest`); the film database's "New" button clears a verdict. Rows imported with a legacy stored "new" state are migrated to unset while preserving rating and notes.
- `media.log_quality`: reads the recording `.log` beside a matched `.mkv`. The `Timer Name:` header identifies the current log format. Error counts and audio layout come from `movie_metadata.recording_log` (shared with avior-dedup since library v1.1.0), so both services apply the same rule; video resolution is still extracted locally from `PID ... Video` lines. Explicit layouts decide (`5.1`/`5.0` surround, `stereo`/`2.0` stereo); otherwise MP2/MP3/MPEG count as stereo, while AC3 without a layout and AAC stay unknown. A log with no recognizable audio line is unknown, never assumed stereo. `resolution_pattern` and `audio_start_window_seconds` remain accepted for existing configurations.
  - `resolution_pattern`: regex with one capture group applied to `PID ... Video` lines.
  - `audio_start_window_seconds`: only the first N seconds after `Start` determine multichannel versus stereo, and the last audio-state line in that window wins (`AC3 Audio 5.1` and `AC3 3/2` count as multichannel; `AC3 Audio Stereo` counts as stereo). This is the shared `is_multichannel_from_log()` rule, identical for avior-dedup and this service.
  - The log is the sole source of audio layout; the service never probes the stream itself.
  - `log_include` and `log_exclude` are searched only in the file's own recording log. The region from `Module Results:` up to `Encoder Info:` (including the duplicate report and `LogMatchModule:` line) is never searched, because it repeats the term that decided the previous Avior-Go run and would trigger endless refreshes. `Encoder Info:` itself stays searchable because its `Parameters:` line names the encode that produced the file (`-af aformat=channel_layouts=stereo`, `-c:v av1_qsv -global_quality:v`, `hevc_nvenc`). Avior-Go runs `LogMatchModule` in `Mode: include` (in its own `config.json`): an include match wins over an exclude match, and an exclude-only match keeps the file. This service reads both lists and follows the same precedence.
- Remove the obsolete `quality.duration_tolerance_percent` key from existing configs because strict validation rejects unknown fields. Short-pool completeness uses the minute-based `maintenance.short_pools[].tolerance` bands.
- `timer.max_open_timers_per_movie`: maximum simultaneous active or future timers for one canonical movie. Candidates are spread across distinct broadcast dates before a second airing on the same date is chosen.
- `timer.all_audio_tracks`: by default, DVBMS records only the primary audio track defined for the channel (such as `(AC3,deu)` in the channel name). Set `true` to record all audio tracks. Individual film rules can override this with `all_audio_tracks: true`, which sets the `audio` parameter on the timer.
- `timer.reconciliation_interval_seconds`: automatic cycles follow the EPG refresh because the plan does not change while the EPG snapshot is unchanged. This setting sets the minimum delay between cycles and the retry delay after a failure. Only the Overview buttons or `POST /api/reconcile` run immediately; config saves, exclusions, and inclusions wait for the next scheduled cycle.
- `timer.freeze_window_minutes`: neither scheduled nor manual cycles edit, repurpose, or delete a timer whose recording starts now or within this window (default `30`; `0` disables it). Protecting imminent timers prevents late EPG shifts from disrupting an active capture; protected timers are reported as "frozen" in the cycle report, log, and status card. Ended slots remain deletable, and adding a new timer stays allowed for a slot that has not started.
  A broadcast that is already on air is never planned anew: every cycle plans ahead of the EPG, so an airing that runs now already has its timer from an earlier cycle (at most a day old) and is kept as `timer already planned; the broadcast is on air`. A running airing without a timer is an anomaly - an earlier cycle failed, or its timer was lost - and is reported as `no timer for a broadcast already on air` instead of starting a recording in the middle of the broadcast. An airing that has ended is skipped as `broadcast has already ended`.
  An already started timer is deleted only after its stored airing end time plus this window has passed (`timer.freeze_window_minutes` doubles as the margin after the end). A timer the media server marks as recording - its timer-list value is `<Recording>-1</Recording>`, not `1` - is never edited or deleted. DVBMS can report `Recording=0` and a shifted slot while still writing the file, so this guard prevents premature deletion.
  The planner also checks the airing end time in its own EPG snapshot (`decisions.json`): even if both the stored slot and DVBMS report a timer as finished, a broadcast that is still airing according to the snapshot is never deleted. Every delete path (reconciliation, finished-timer cleanup, and purge) checks this map.
- `timer.schedule_at`: daily start time for the automatic cycle in `timer.timezone` (for example `"22:30"`). When set, the daily cycle refreshes the EPG first and then reconciles timers; outside that time, only retries after a failed cycle run. Leave empty to use the EPG-driven interval schedule.
- Timer ownership is verified by identity: the timer's GUID, its ID, a retired event identity recorded during an earlier edit (stored as an alias when a timer moves to a new EPG event), or the row's own event key. A signature match is used as a last resort only when unique. Storing retired event IDs as aliases prevents timers edited by this service from being misclassified as external timers when DVBMS retains the old event ID.
- `timer.parallel_deletes`: number of obsolete timers deleted concurrently. Because DVBMS rewrites its timer database on every delete (~0.8 s each), four parallel deletes cut cleanup time to roughly a third. Every delete is verified against a refreshed timer list afterwards so an unanswered request stays pending. Set `1` for sequential deletes. Adds and edits always run sequentially because they configure PDC monitoring.
- `timer.timezone`: IANA timezone used to interpret DVBMS local EPG times (default `Europe/Berlin`).
- `llm`: disabled by default. When enabled, configure the model URL, model name, minimum confidence, and `LLM_API_KEY`. The classifier receives only EPG text and cannot call timer APIs.
- The Timers view shows open managed or external timers one list at a time, along with each timer's reason and movie cap. Every list displays the release year, and both the timer list and Media Library support year-range filtering (`Jahr von` / `Jahr bis`); timers sort in the browser while the Media Library sorts on the server. Both timer lists and EPG decisions can filter to series or standalone films. A title counts as a series when it matches `series.episode_patterns` or airs on at least three distinct days (catching unmarked recurring series like `SOKO Wismar` or `Terra X`), and the API reports which rule matched in `series_basis`. Unresolved identities remain explicit without a guessed cap, and EPG decisions distinguish deterministic rules from LLM classifications.
- Existing-film identity is based on the filename, because Avior-Go derives the filename from title and Info line. For films, the release year refines matching: when both sides specify a year and the years differ, the airing is treated as a different film and planned. Series match by name alone because their Info line contains the episode name and a production year that is separate from episode identity. `movie_metadata.metadata.extract_txt_metadata()` reads country, year, and runtime from the matching `.txt` sidecar. A file that does not match by name never suppresses a timer.

####### Chat

The Chat tab answers questions about planned recordings, the library, and service status. It calls the prepared read-only procedures and shows which procedure produced each answer so every reply is traceable.

Every turn is archived in `state/chats.sqlite`. The tab provides three controls: *New chat* opens a fresh thread while keeping the current one archived, *Continue chat* resumes a previous conversation, and *Delete chat* removes the open conversation after confirmation. The archive keeps the newest 100 threads, titled by their first question.

On each turn, the client sends the active conversation thread and the service forwards the newest `llm.history_messages` (default 30) to whichever endpoint answers, preserving context across mid-turn failovers. Model load requests use `/api/generate` with an empty prompt and no conversation history, so loading a model does not displace an active chat.

The How to ask button beside the heading opens a help panel listing what the assistant can answer (recordings, timer plan, EPG, and IMDb-ranked recommendations excluding works marked seen, wanted, or not interesting), what it does not do (general knowledge, guessing missing ratings, modifying timers without confirmation), and clickable example questions that populate the input field for editing.

Before each turn, the service queries `/api/ps` on every configured host. Hosts that already have the target model loaded answer a "ready?" probe and the fastest responder wins; hosts loaded with a different model step aside to avoid swap delays. If no host has the model loaded, the first host is asked to load it within `llm.chat.load_timeout_seconds` (default 15 s; a 3.9 GB quantisation loaded in 13 s).

Context window sizes are chosen from live VRAM measurements: `qwen3:8b` (5.6 GB) fits 16,384 tokens at 100% VRAM and drops to 78% at 32,768; `qwen3:8b-iq3_m` (3.9 GB) fits 8,192 tokens at 100% VRAM and drops to 87% at 16,384. Because the KV cache grows by roughly 80 KB per token, exceeding the VRAM ceiling pushes layers into system RAM and slows responses sharply. That is why `config.example.yaml` assigns different `num_ctx` values to primary and fallback hosts.

`llm.chat.ready_timeout_seconds` (default 5 s) limits the pre-turn readiness probe, whose winner is cached for 30 s. `llm.chat.timeout_seconds` (default 30 s) sets the first-attempt budget per host, and `llm.chat.slow_timeout_seconds` (default 90 s) sets the retry budget if every host misses the first attempt. Both assume reasoning is disabled; the heaviest query (a hundred films over seven days) ran in 68 s. Hosts with the model already in memory are tried first so an unloaded fallback does not add load latency when the primary is ready. Each reply names the host and model that answered (`served_by`).

The system prompt includes the current date and time so small models do not invent date ranges. Channel-specific questions route through `planned_recordings` with its `channel` parameter: the service filters the data and the model phrases the rows.

The prompt also enforces a pre-reply check: every title, date, and count must come from the current turn's tool output, reported totals must come from the tool's counting field (`total`, `count`, `library_count`), no row may repeat, and titles and paths must be copied verbatim. Preserving exact characters matters because the UI search bar splits on whitespace, turning a typographic en dash pasted from chat into a separate broken term (`SOKO Potsdam - Kalte` matches, while a typographic dash returns 0).

Questions about recently added recordings bypass model formatting: `library_search` with `days` returns a pre-formatted `rendered` block (count from `total`, one line per recording with file time, newest first, verbatim titles) and instructs the model to print it unchanged, matching the pattern used by `planned_recordings`. After the model replies, the service validates the output: duplicate lines are stripped and flagged, a mismatched count is corrected with an appended note, and any path absent from the turn's tool results is marked unverified.

Configure primary and fallback hosts separately when they run different models or hardware:

```yaml
llm:
  chat:
    base_url: "http://192.168.178.65:11434"
    model: "llama3.1:8b-instruct-q5_K_M"
    api: openai
    fallback:
      base_url: "http://fallback-host:11434"
      model: "llama3.1:8b-instruct-q3_K_L"
      api: ollama
      num_ctx: 8192
  result_chars: 6000
```

`api: openai` posts to `/chat/completions`, while `api: ollama` posts to the native `/api/chat`. Only the native API honors `num_ctx` per request. Verified against Ollama: a 4,224-token prompt with `num_ctx: 512` through `/v1` still evaluated all 4,224 tokens, whereas `/api` rejected it with `"exceeds the available context size (512 tokens)"`.

Environment variables (Komodo) override the YAML file, so a stack setting these needs no `chat` block in `config.yaml`:

| Variable | Default | What it does | Set it to |
|---|---|---|---|
| `LLM_CHAT_BASE_URL` | from YAML | address of the primary chat host | `http://host:11434` or `https://generativelanguage.googleapis.com/v1beta/openai` |
| `LLM_CHAT_MODEL` | from YAML | model that calls tools and writes German prose | `qwen3:8b`, `gemini-2.5-flash` |
| `LLM_CHAT_API` | `openai` | `ollama` posts to `/api/chat` (the only path honoring `num_ctx`), `openai` to `/chat/completions` | `ollama` for a local host, `openai` for Gemini |
| `LLM_CHAT_NUM_CTX` | model default | context window of the request, in tokens | `8192` (qwen3:8b VRAM: 4k 5.30 GB, 8k 5.63 GB, 16k 6.28 GB) |
| `LLM_CHAT_API_KEY` | unset | bearer token of an OpenAI-compatible primary host | the key from aistudio.google.com |
| `LLM_CHAT_REASONING_EFFORT` | model default | reasoning budget; `none` maps to `think: false` (Ollama); for an OpenAI-compatible host the value is passed as `reasoning_effort` and dropped again if the host rejects it | `none` for a local reasoning model, empty for a hosted one |
| `LLM_CHAT_THINK` | unset | alias for the reasoning switch on the primary host; `false` maps to `none` | leave empty when `..._REASONING_EFFORT` is set |
| `LLM_CHAT_TIMEOUT_SECONDS` | 30 | first-attempt budget of the primary host, in seconds | a hosted model answers in seconds; raise only for a slow host |
| `LLM_CHAT_SLOW_TIMEOUT_SECONDS` | 90 | retry budget of the primary host | raise for very long list queries |
| `LLM_CHAT_FALLBACK_BASE_URL` | unset | address of the second host | `http://host2:11434` |
| `LLM_CHAT_FALLBACK_MODEL` | unset | model of the second host | `qwen3:8b-iq3_m` |
| `LLM_CHAT_FALLBACK_API` | unset | protocol of the second host, same values as the primary | `ollama` |
| `LLM_CHAT_FALLBACK_NUM_CTX` | unset | context window of the second host | `8192` |
| `LLM_CHAT_FALLBACK_API_KEY` | unset | bearer token of the second host, when it needs one | leave empty for a local Ollama |
| `LLM_CHAT_FALLBACK_REASONING_EFFORT` | inherits the primary | reasoning budget of the second host | `none` |
| `LLM_CHAT_FALLBACK_THINK` | unset | alias for the fallback's reasoning switch | leave empty when the fallback effort is set |
| `LLM_CHAT_FALLBACK_TIMEOUT_SECONDS` | inherits the primary | first-attempt budget of the fallback host | `60` for a slower local model |
| `LLM_CHAT_FALLBACK_ALLOW_QUERIES` | inherits the chat | may the fallback host start a free-form `query`; a turn it only takes over keeps the tool if the primary already ran a query | `false` for a small local model |
| `LLM_CHAT_FALLBACK_SLOW_TIMEOUT_SECONDS` | inherits the primary | retry budget of the fallback host | `120` for a slower local model |
| `LLM_CHAT_RESULT_CHARS` | `4000` | maximum characters of one tool result sent to the model, shared by both | `4000`; requests are trimmed to `num_ctx` regardless |
| `LLM_CHAT_HISTORY_MESSAGES` | `12` | maximum conversation messages sent with the next turn, shared by both | `12` |
| `LLM_CHAT_ALLOW_QUERIES` | `true` | offer the free-form `query` procedure (allow-listed fields over library, EPG decisions and timers); off suits a small model | `false` for an 8B model, `true` for a hosted one |

Measured on the live instance, the system prompt uses ~3,000 tokens and the tool schemas use ~1,500 tokens, leaving ~3,700 tokens in an 8k window for history and one tool result. Thirty messages plus 6,000 characters needed 9,211 tokens (112%), causing Ollama to truncate silently and mispair episode numbers with titles. Twelve messages plus 4,000 characters use 6,957 tokens (85%). Every request is trimmed to the endpoint's `num_ctx` before sending, so these limits act as upper bounds.

Without a `chat` block, the classifier's endpoints answer chat requests. If one endpoint fails, the next serves the turn and is named in `served_by`.

Measured through the live chat loop (three questions, native `/api/chat`, `num_ctx 8192`):

| Modell | Größe | think | Tool-Aufruf | Antwortzeit |
|---|---|---|---|---|
| `qwen3:8b` | 5.2 GB | an | ja | 12-37 s |
| `qwen3:8b` | 5.2 GB | aus | ja | 1.2-3.4 s |
| `qwen3:8b-iq3_m` | 3.9 GB | aus | ja | 0.9-3.6 s |
| `llama3.1:8b-instruct-q3_K_L` | 4.3 GB | - | unzuverlässig im Loop | 1-6 s |
| `spark-x2.5-4b-ctx8k-temp0` | 2.6 GB | - | teils XML statt `tool_calls` | 2.5-12 s |
| `qwen2.5-coder:*` | 4.4 GB | - | kein Tool-Call | 2-7 s |

Setting `reasoning: none` cuts `qwen3:8b` latency from 12-37 s down to 1.2-3.4 s with the same answers. The shared library disables reasoning the same way for plot comparison (`OLLAMA_REASONING_EFFORT=none` maps to native `think: false` and OpenAI-compatible `reasoning_effort: none`). On the OpenAI-compatible path, if a model rejects the field with HTTP 400, the client drops it and retries.

Models that emit tool calls as plain prose or XML cannot drive the procedures (`spark-x2.5-4b-ctx8k-temp0` sometimes writes `<tool_calls><invoke name=...>` as text, and `qwen2.5-coder` prints raw JSON as text).

The model never starts a reconciliation directly: `offer_reconcile` displays a button showing the measured duration of the last cycle, and `/api/chat/reconcile` rejects requests without `confirmed=true`.

####### Prepared procedures for a chat client

`GET /api/procedures` serves the machine-readable catalogue of read-only procedures (`lookup`, `library_search`, `planned_recordings`, and `recommend_films`). Each entry includes its parameters and response schema so clients can read definitions from the running service and stay current. See `docs/procedures.md` for full examples and verdict rules (`planned`, `have_it`, `airing_not_planned`, `not_found`).

With `llm.chat.allow_queries` (env `LLM_CHAT_ALLOW_QUERIES`) the chat is also offered `query`: a JSON filter/group/sort description over allow-listed fields of `library`, `epg` and `timer`, executed in the service (`src/avior_mediamanagement/dataquery.py`). There is no SQL and no code execution; operators, fields, aggregates and the row limit (200) are fixed, and an error names the valid choices so the model can correct itself. The fixed procedures stay the first choice where they answer the question. The
flag exists per host: `llm.chat.fallback.allow_queries`
(`LLM_CHAT_FALLBACK_ALLOW_QUERIES`) keeps the tool away from a small model that
only takes over a failed turn - measured on `qwen3:8b-iq3_m`: one question
produced broken tool JSON, the correction was answered with prose instead of a
tool call.

The chat does not build a second table. A `query` answer offers **"Open in the
overview"** (library and timers) or **"Open in planning"** (EPG decisions), with
the query's conditions applied as that tab's filters, sort included where the
table supports it. Conditions the target cannot express (a title filter, log
status, resolution) are named instead of silently dropped; a grouped answer
offers no jump at all. `library` rows in the query result carry their play
links, so the fifteen rows shown under the answer are playable directly.

Series questions use the same `query` tool with `source: series`: one row per
work from the Series tab's catalogue (`name`, `episodes`, `seasons`, `genre`,
`first_year`, `last_year`, `recorded_from`, `recorded_to`). Such an answer
offers **"Open in the series area"** with the name and the episode/season
bounds applied - the catalogue now filters by those counts too. A
`series_episodes` answer offers **"Show episodes"**, which opens the episodes
view with the series name already filled in.

`recommend_films` answers "which films should I watch" by ranking library recordings using IMDb ratings scraped by the film database, excluding titles the signed-in account marked seen, wanted, or not interesting. Ratings come from the works list (`/api/collection/works`, stored in `state/works.sqlite`), so no `.nfo` file is read at query time. Unrated films are counted under `without_rating` and never guessed.

####### Duplicate handling mirrors Avior-Go

To avoid recording files that Avior-Go would discard, the planner evaluates existing copies using Avior-Go's own rules, read from MongoDB on every cycle.

Which file counts as the same work: Avior-Go compares filenames by dropping the extension, removing every entry of `Avior.duplicate_strip_patterns` as a case-insensitive regex, and reducing the remainder to lowercase letters and digits (`media.DuplicateKeyFor`). Under that key, "Terra X - Mars" and "Mars" map to the same work. The planner computes the same key for the filename it would generate in addition to its own name index, so recordings stored under a stripped prefix still match. Invalid regex entries are skipped so they cannot widen matches.

What happens with a duplicate: the two quality actions describe Avior-Go's behavior and determine whether the planner schedules a timer:

| Situation | Avior-Go | Timer |
|---|---|---|
| existing `.log` missing or without the `Timer Name:` header | refresh | create |
| `Errors:` sum in that log greater than zero | replace | create |
| log contains an `Avior.log_include` term | replace | create |
| new airing is better (resolution or audio, or both) | `higher_quality_action` | create for `replace` and for `keep` |
| new airing is worse, `lower_quality_action = discard` | discards the new file | none |
| new airing is worse, `lower_quality_action = keep` | keeps it beside the copy | create, once per quality level |
| quality neither better nor worse, or not comparable | drops the new file | none |

`lower_quality_action` accepts `discard` and `keep`; `higher_quality_action` accepts `keep` and `replace`. Avior-Go never replaces a better recording with a worse one (it either discards the worse file or keeps it as a second copy), and never discards a better recording. When a collection is empty, Avior-Go defaults to `lower=discard` and `higher=replace`. Unknown values are rejected at load time.

Audio is compared before resolution by layout class (multichannel 5.0/5.1 versus stereo, never raw channel counts), so a clear audio difference decides the comparison immediately. Resolution counts as better only when it increases pixel count by at least `quality.resolution_min_improvement_percent`; any decrease counts as worse.

Only information available before recording is compared: the airing's EPG resolution and audio tags against the existing recording's log. Avior-Go's own post-recording modules inspect the finished file (audio, length, errors), so this service only decides whether to feed a recording into Avior-Go's queue.

Each better airing is evaluated individually, so a 720p airing is never scheduled merely because another channel broadcasts in 1080p. The reason names Avior-Go's action (`replaces the existing copy` or `kept beside the existing copy`) and cites both sides (`existing copy is stereo at 1280x720; the airing offers 5.1 at 1920x1080`). An erroring copy reports its error count and quality (`existing copy has 2 error(s) (stereo at 1280x720)`). Only verified facts from the log, file metadata, and EPG are shown, so an airing without audio tags reports resolution alone. Existing timers display the same quality reason; when no library copy exists, the row says `new matching movie`.

Worse airings follow `lower_quality_action`. With `discard`, the planner skips the airing because Avior-Go would discard the resulting file. With `keep`, the planner schedules it once per quality tier: Avior-Go keeps the second file under a tier suffix that includes the audio layout (`Alles gelogen (720p, STEREO).mkv`), and that copy satisfies subsequent 720p stereo airings. `max_open_timers_per_movie` still caps the total open timers.

With `lower_quality_action = discard`, the best library copy settles the decision, so a log error on a lower-tier copy does not trigger a recording that Avior-Go would discard. With `keep`, all copies are compared so a broken tier copy can still be replaced.

The comparison inspects every copy of the film, including tier-suffixed filenames (`FilmeHD1/Little Big Man (720p).mkv` alongside `FilmeHD3/1080/Little Big Man.mkv`). Because Avior-Go appends tier and audio suffixes like `(720p, STEREO)`, `(720p, 5.1)`, and `(1080p, 2.0)` to avoid collisions, the planner strips `(sd)`, `(hd)`, `(uhd)`, `(4k)`, and `(720p)`/`(1080i)` markers while preserving parenthesized years that distinguish different films. The suffix remains in Avior-Go's own duplicate key to keep distinct quality copies separate on disk.

Post-recording encoding, replacement, and moving old files to `.obsolete` remain Avior-Go's responsibility.

Operator decisions outrank film rules and are stored in the state database so they survive restarts:

- Excluded series: set from the Excluded view or any timer row. The series key strips the episode marker so every episode is excluded. An exclusion blocks a broadcast even when a rule or manual inclusion matches it.
- Included broadcasts: picked in the Timer plan view, filterable by channel, title, and date range. An included broadcast is scheduled unless its series is excluded. Including an episode includes the whole series, while including a broadcast without an episode marker covers only that film identity.

The identity gate runs first: an airing whose EPG Info line lacks a release year, or whose `.txt` sidecar does not corroborate title, year, and runtime, stays `unresolved` and produces no timer.

####### Consolidate a series that lives in two genre folders

`tools/consolidate_series_dirs.py` consolidates a series whose recordings are split across multiple genre folders into the folder with the most episodes. It uses `os.rename` within the share without copying or deleting files. Sidecars (`<Name>.nfo`, `.txt`, `.log`, `-poster.jpg`, `-fanart.jpg`) move alongside their recording, while unclaimed files stay in place.

```sh
python tools/consolidate_series_dirs.py                 # dry run: writes the plan only
python tools/consolidate_series_dirs.py --apply         # performs the renames
python tools/consolidate_series_dirs.py --undo <*.undo.json>
```

Safeguards:

- An existing target filename is reported as a conflict and left untouched.
- Every planned rename is written to the undo file before execution; `--undo` moves files back and verifies each one.
- Every rename is verified afterwards (target present, source removed, file size equal).
- The batch folders `1080`, `failed`, and `Re` are never treated as series directories.
- The report (`series-consolidate-*.md`), full plan (`*.plan.json`), and undo file (`*.undo.json`) are written to `state/consolidate/` (override with `--reports`).

####### Replace saved-search timers with the rules

`tools/external_timer_audit.py` snapshots external timers, deletes them, and audits what the configured rules schedule in their place. Run the three commands in order:

```sh
python tools/external_timer_audit.py snapshot --out external.json
python tools/external_timer_audit.py delete --from external.json --confirm
# wait for a reconciliation, then
python tools/external_timer_audit.py audit --from external.json --csv audit.csv
```

`snapshot` is read-only. It records each external timer alongside its EPG event and the service's rule decision so the file stays evaluable after the timers are removed, marking airings that are no longer in the EPG snapshot.

`delete` removes only the IDs listed in the snapshot and writes the outcome to `external.json.deleted.json`. Because this service never deletes external timers itself, the tool talks to DVBMS directly using `DVBMS_USER`, `DVBMS_PASS`, and the server URL from `/api/config`. Without `--confirm`, it only prints the count.

Because the tool ships inside the container at `/app/tools`, you can run the deletion inside the container using the stack's existing credentials:

```sh
docker exec avior-mediamanagement python tools/external_timer_audit.py \
    --service http://127.0.0.1:8080 \
    delete --from /state/external-timers.json --confirm
```

`audit` compares the snapshot with the post-reconciliation state. For each airing it reports whether a timer now exists (`add`/`keep`) or why it was skipped (`skip` for an existing library copy, `exclude` for a rule, `unresolved` for no matching rule). The summary groups by movie and reports movies with uncovered airings, movies exceeding the cap of two timers, and movies with multiple timers on a single day.

###### Driving the service from the command line

Every action in the GUI maps to an HTTP endpoint, so any workflow can be scripted. The base URL is `http://<unraid-host>:10015`, with interactive OpenAPI docs at `GET /docs` and the schema at `GET /openapi.json`.

Keep the port restricted to the LAN alongside DVBMS and the media share; do not expose it to the public internet.

####### Cycles

All cycle endpoints return the status document rendered by Overview: `status`, `last_run_at`, `phase_timings`, `reconciliation_sections`, `timers_added`, `timers_edited`, `timers_deleted`, `timers_skipped`, `timers_reclaimed`, and `reconciliation_conflicts`.

| Endpoint | Runs | Reads | Writes |
| --- | --- | --- | --- |
| `POST /api/reconcile` | full cycle | channel list, EPG if snapshot is stale, library scan | timers, journal, run history |
| `POST /api/replan` | classify, plan, and commit | stored EPG snapshot, cached library index, timer list | timers, journal, run history |
| `POST /api/replan?dry_run=true` | classify and plan only | same | none; returns the computed plan |
| `POST /api/chat/reconcile?confirmed=true` | full cycle for chat clients | same as `/api/reconcile` | same |

Calling `POST /api/chat/reconcile` without `confirmed=true` returns HTTP `409` along with the measured cycle duration and EPG freshness so the caller can confirm with the operator first.

Two query parameters extend `/api/replan`: `refresh_epg=true` fetches the EPG before classifying, and `scan_library=true` rescans the media roots. Neither is required after a rule change because rules evaluate against the stored snapshot.

```powershell
# Windows, PowerShell
Invoke-RestMethod -Method Post "http://192.168.178.75:10015/api/replan?dry_run=true"
```

```bash
# Unraid shell: counters only
curl -s -X POST "http://192.168.178.75:10015/api/replan" |
  jq '{timers_added, timers_edited, timers_deleted, timers_skipped}'
```

Measured on the live installation, a full cycle takes 4 to 8 minutes, a replan takes about 2 minutes (classify ~26 s, plan ~40 s, commit ~50 s for ~600 writes), and a dry run takes about 1 minute. Commit time dominates because DVBMS rewrites its timer database per mutation. A lock serializes cycles so concurrent requests wait in turn. Every cycle, including dry runs, records a row in run history.

####### Configuration and lists

| Endpoint | Body | Effect |
| --- | --- | --- |
| `PUT /api/config` | `{"yaml": "<the whole file>", "revision": "<fingerprint from GET>"}` | saves and validates immediately without starting a cycle; rejects a stale `revision` with `409` |
| `POST /api/exclusions` | `{"timer_id": "400358"}` | excludes that timer's series and removes the timer |
| `POST /api/exclusions/name` | `{"label": "NaturNah"}` | excludes a series by name without an existing timer |
| `DELETE /api/exclusions/{key}` | - | removes an exclusion |
| `POST /api/includes` | `{"items": [{"key": "...", "label": "..."}]}` | adds manual broadcasts for the next cycle |
| `DELETE /api/includes/{key}` | - | removes an inclusion |

####### Timer cleanup

These endpoints delete timers for specific cleanup cases and are only invoked explicitly:

| Endpoint | Body | Removes |
| --- | --- | --- |
| `POST /api/timers/purge-unreported` | - | managed timers missing a journal reason, then reconciles to recreate wanted timers |
| `POST /api/timers/delete-duplicates` | - | managed timers duplicating an airing already covered by another managed timer |
| `POST /api/timers/delete-redundant-external` | - | external timers duplicating a managed timer |
| `POST /api/timers/delete-external` | `{"timer_ids": ["..."]}` | listed external timers after operator confirmation |

Call `GET /api/timers/redundant-external` first to inspect the count and list before running `delete-redundant-external`.

####### Rules, chat and reads

| Endpoint | Body | Answers |
| --- | --- | --- |
| `POST /api/rules/preview` | `{"rules": [...]}` | airing match counts per rule using the live engine |
| `POST /api/rules/regex-suggest` | `{"description": "...", "pattern": "", "examples": []}` | draft regex compiled and tested against the examples |
| `POST /api/chat` | `{"messages": [...], "chat_id": "<optional>"}` | one chat turn over the read-only procedures; omitting `chat_id` starts a new archived thread and returns its `chat_id` |
| `GET /api/chats` | - | archived conversations, newest first |
| `GET /api/chats/{id}` | - | one archived thread with its messages |
| `DELETE /api/chats/{id}` | - | deletes one archived conversation |

`GET /api/llm-context` serves the glossary for chat clients: what *Media-Library* means (all recordings under `media.search_paths`), what a *managed* timer is, what each `reason` text means, and which file or service stores each metric. The source file lives at `src/avior_mediamanagement/llm_context.md`, and the test suite fails if any tool is missing from it.

Read endpoints (`status`, `channels`, `decisions`, `timers`, `library`, `lookup`, `planned`, `exclusions`, `includes`, `history`, `runs`, `runs/{id}`, and `procedures`) are `GET` only and never mutate state, so chat clients can call them without confirmation.

###### Suggestions for empty queries

Because searches match exact terms, a misspelled name would return zero rows. When a query finds no matches, each of these tools returns `suggestions` and a `hint` ranked on the same normalized keys used for searching, so every suggestion works when retried:

| Tool | Source of suggestions |
|---|---|
| `library_search` | recordings in the library index |
| `lookup` | EPG titles, timers, and recordings combined |
| `planned_recordings` | open timers |
| `series_episodes` | series names in the library, EPG, and timers |
| `include_broadcast` | titles in the EPG snapshot |

```
"in aller freundchaft"  -> 0 hits, suggestions: ["In aller Freundschaft"]
```

An empty `suggestions` list confirms the broadcast is absent.

###### Truncating large tool results for the model

When a tool result fits within the character budget, the model receives the full JSON payload. When it exceeds the budget, the service trims the row list cleanly to valid JSON and adds `rows_of`, `rows_shown`, and `truncated_for_model: true` alongside the full counts. Measured on a 106,060-character response (327 rows), the model received 30 rows in 5,720 characters of valid JSON.

###### Text files beside a recording

Each recording can have four sibling files: `<name>.txt` (DVBMS metadata), `<name>.log` (recording log), `<name>.nfo`, and `<name>.plot.txt` (scraper output). Clicking RECINFO in the Media Library opens the available files and fetches each tab on demand. A fifth tab, Description, shows the plot extracted from `Description=` in the `.txt` file (with `|` converted to line breaks), falling back to the header paragraph of older `.log` files when no `.txt` exists.

`GET /api/library/sidecar?path=...&kind=txt|log|nfo|plot|description` returns the file contents capped at 500 kB. The `path` must match a recording from the last library scan; any other path returns `404` so the endpoint cannot read arbitrary files.

###### Language

The GUI supports English and German via the `EN` / `DE` switch in the top bar. The browser persists the selection across visits; on a first visit, `navigator.language` selects German for `de-*` locales and English otherwise.

Translations live in static maps (`frontend/src/i18n.ts` and `frontend/src/i18n.de.ts`). Any string without a German entry falls back to English so labels never render empty, and a unit test verifies that placeholders match across both languages (`{count}` in English matches `{count}` in German).

Server-generated strings (reasons, timer actions, and log states) are translated on the client through `tServer`, while rule IDs, channel names, and filenames remain untranslated.

###### Buttons and status

Every list uses the same control styles so actions are visually distinct from status values:

| Control | Shape | Meaning |
|---|---|---|
| Play | filled (tonal), primary, with a play icon | starts the recording |
| DESC | outlined, with a text icon | shows the plot from the `.txt`, the `.log` header, or the EPG |
| RECINFO | outlined, with a document icon | shows the text files beside the recording, with the filename and full path at the top |
| Files | outlined, with a document icon | shows the text files of the existing library copy compared by the planner (Timer plan only) |
| Move | outlined, with a folder icon | moves the recording or series folder to a first-level genre folder under `/media/tv` (`FilmeHD`, `KrimiHD`, etc.); in the Series catalog, one click moves the series directory with all episodes |
| Exclude | outlined, red | removes the timer and excludes its series (Timers only) |
| Clear filters | icon only, with a tooltip | resets every field in its filter bar |
| `Scheduled` · `Recording` · `Completed` | pill-shaped chip | status indicator |

On Overview search, Media Library, Timer planning, Timers, and Clean Recording Drive, row action buttons sit in each table header with a "Click on row to select" hint. All actions for that table stay visible in the header and render disabled (greyed out) until you click a row to select it; actions that do not apply to the selected row stay disabled (for example Play without a playback target, DESC without a plot, RECINFO or Files without a library copy, or Remove on a config-managed exclusion). Clicking the selected row again clears the selection. On Timer planning and Clean Recording Drive, clicking a row activates the single-item header buttons while the checkboxes continue to control multi-row batch actions. Other lists render a row button only when its target exists.

A row already on a list displays its state in place of the action button: an included broadcast shows "In der Liste" where *Aufnehmen* would sit, and an excluded title shows the same state where *Ausschließen* would sit. The opposite action remains available so you can move the row to the other list.

Plots stay behind the DESC button across every list, including candidate decisions, keeping table rows compact and scannable.

Each timer row displays the filename Avior-Go will write and, once a matching recording exists in the library, prints the full library path directly beneath it.

The timer overview shows the stored timer start in its Timer start column and an audio layout in Audio (`5.1`, `5.0`, or `2.0`). The cell tooltip names the source of each value: the airing's EPG tags when present (3.8% of the snapshot; Das Erste 15%, arte 0%), otherwise an existing library copy of the work, otherwise other episodes of the same series, and otherwise stereo labeled as assumed. The State column is displayed only in search results, which also list completed timers; the main timer list shows open timers only and marks an active capture with an "Aufnahme" chip next to its title. The Reason column shows the current plan's verdict for that airing, falling back to the creation journal text only after the airing leaves the EPG snapshot. Every data column sorts ascending on the first click and descending on the second, with missing values sorted last in ascending order.

###### Cleaning the recording drive

The Clean Recording drive tab groups housekeeping tasks that operate on `/recording_pool` and never touch `/media`. The first task, *Duplicate recordings in the pool*, compares DVBViewer's failed-recording pool against the library index and moves files that already exist in the library.

Each task is a card titled with its pool folder, with the pool and recycle-bin paths displayed as chips at the right end of the header.

```yaml
maintenance:
  recording_pools:
    - source: "/recording_pool/TooManyErrors"
      archive: "/recording_pool/.Recycle.Bin/TooManyErrors"   # default: <source>/_archive
      move_target: "/recording_pool/Manual"                   # default; second button
    - source: "/recording_pool/rec_too_short"
      archive: "/recording_pool/.Recycle.Bin/rec_too_short"
      move_target: "/recording_pool/re_encode"                # default for short pools
```

Selected rows have two destinations: the configured `archive` (recycle bin) and `move_target`. The duplicates list also lets you select recordings absent from the library ("unique") for manual triage.

Each configured entry becomes its own task card with its own archive and scans independently of the others.

Compose mounts the share as `/recording_pool:rw`, the only writable media mount besides `/config` and `/state`; `/media` stays read-only.

Pool quality compares picture resolution and audio layout, separate from recording runtime. The short-pool length check runs independently: it compares actual recorded duration against the planned EPG slot and flags a file as too short only when the shortfall exceeds the configured tolerance (defaults: 2 minutes for slots up to 10 minutes, 3 up to 60, 4 up to 90, 5 up to 120, and 6 for longer slots).

Name matches place pool recordings under "Film in the library" regardless of quality, while "Not in the library" lists only recordings without a match. The name the pool recording would receive from Avior-Go (Title + Info, cleaned by the live `name_exclude`/`sub_exclude` lists) is compared with the library name; see `docs/avior-naming.md` for the exact rules. Every pool scan reads those lists from Avior's database, so a term added there takes effect without waiting for a cycle. "Existing verdict" evaluates the matched library copy without changing group membership.

The verdict compares the two files directly: "better" means the library copy is better, "worse" means the pool recording is better, and "equal" means neither wins. Audio layout class decides first (multichannel versus stereo, never channel count), followed by resolution (20% more pixels is better; any drop is worse). Log error counts describe the pool file separately from the quality verdict, and `lower_quality_action` / `higher_quality_action` govern Avior-Go's disposition without altering the verdict.

Moving a recording transfers all companion files together (`.ts`, `.log`, `.ts.INFO.log`, `.txt`) so no partial recording is left behind. Files are never deleted or overwritten; an existing file at the destination blocks the move. Before moving, the backend re-scans the pool so a stale browser selection cannot move a recording that became unique.

Both maintenance views read from the last cycle's library index; run a cycle after library changes to refresh them. `GET /api/maintenance/pools` returns scan results for every configured pool, and `POST /api/maintenance/pools/move` accepts `source` and `stems` to move selected items into that pool's archive.

The verdict evaluates the library copy from its own `.log` file and probes the video stream only when no readable log exists. Because an AV1/Opus re-encode of an `AC3 Audio Stereo` broadcast can report 5.1 channels in its container stream, reading the recording log prevents re-encoded stream metadata from skewing the comparison.

The Clean Recording Drive table header shows `Play new`, `Play ex.`, `RECINFO`, and `RECINFO EX.`; selecting a row enables the play buttons whenever a playback target maps that row's path. Because `/recording_pool` sits outside `/media`, add its prefix to `path_map`:

```yaml
playback:
  targets:
    - name: desktop
      template: "dvbplay://{{path}}"
      path_map:
        "/media": '192.168.178.75/media'
        "/recording_pool": '192.168.178.75/recording_pool'
```

###### Recordings that ran too short

A second task in the same tab compares actual recorded duration against the planned duration in `.txt`:

```
planned   = Duration=... in the .txt        (from the EPG)
recorded  = last elapsed value in the .log  (what DVBViewer actually wrote)
shortfall = planned - recorded
```

The allowed shortfall scales with the planned slot length so a five-minute loss flags a 45-minute episode while passing a two-hour film:

```yaml
maintenance:
  short_pools:
    - source: "/recording_pool/NewFileTooShort"
      archive: "/recording_pool/.Recycle.Bin/NewFileTooShort"
      tolerance:
        - { below_minutes: 10, minutes: 2 }    # up to 10 min  -> 2 min
        - { below_minutes: 60, minutes: 3 }    # up to 60 min  -> 3 min
        - { below_minutes: 90, minutes: 4 }    # up to 90 min  -> 4 min
        - { below_minutes: 120, minutes: 5 }   # up to 120 min -> 5 min
        - { minutes: 6 }                       # longer       -> 6 min
```

Bands are inclusive. A recording is flagged when `shortfall > tolerance`; files within tolerance stay, and files with unreadable `.txt` or `.log` sidecars are listed under "could not be measured".

Shortfall and library presence are independent: a too-short recording with a library match stays under "Film in the library" along with its quality verdict.

A recording within tolerance that beats at least one matching library copy is protected from moving, based strictly on the quality verdict above.

Live first run on `/recording_pool/NewFileTooShort`: 52 recordings, 13 flagged, 39 kept.

The folder name reflects Avior-Go's `DuplicateLengthCheckModule` log line ("new file too short for replacement"), which compares a recording against its own planned slot using the same tolerance bands without comparing against another copy. The module is disabled on the live installation, so new reports omit that line while the card still displays it for older reports.

Library presence is evaluated separately ("Film in the library" versus "Not in the library"). A recording moved to the folder under an older percentage rule can pass the minute-based length check and remain listed as unique if no library copy exists.

The summary chips filter the table. Short-recording tasks open filtered to `Shorter than planned`; duplicate tasks open filtered to `Film in the library` when matches exist.

###### What the library indexes

The scanner indexes `.mkv` and `.mp4` files under the configured roots. Both formats are searchable, listed, and playable, while only `.mkv` counts as an existing acceptable copy during timer planning because Avior-Go outputs `.mkv`. An `.mp4` therefore shows up in the Media Library without suppressing a new recording.

The Overview global search and the Media Library's All view filter by three ratings, named after their source. `IMDb ab`/`bis` (0-10) uses the film database's works copy, read once per request - an unrated recording never matches a range. `Eigene Bewertung ab`/`bis` (1-5 stars) uses the account's marks, the same number the BEWERTUNG column shows. `TMDB ab`/`bis` (0-10) filters the TheMovieDB rating from the `.nfo` (`tmdb_rating` in the metadata index); a recording without that value never matches a range. The metadata index parses both NFO ratings (IMDb and TheMovieDB, with votes) and re-reads the existing cache once to fill them. The rating sort itself stays client-side over the loaded rows, as the hint above the table says. The chat answers "which" questions with the rows themselves (up to 30, `limit: 30`) instead of pointing at a tab that has the filter; the jump button under the answer opens the Overview with the same range set.

The Overview global search also lists `.ts` files from `media.pending_paths` under Recording drive. These stay separate from the indexed library; when a pending recording's Avior name matches an indexed `.mkv`, its row displays Same Avior name in library with the existing path. This indicates a name match only and does not trigger any keep, replace, or discard action; quality policy runs separately.

Personal ratings, watch status, and notes apply only to persistent Media Library entries, never to temporary recording-drive files.

Recording Drive rows display the audio layout from the recording log (`5.1` or `2.0`), showing a dash when unavailable or undecidable.

For pending recordings, general `.txt`/`.log` metadata must come from `movie_nfo_lib`'s `movie_metadata.metadata.extract_txt_metadata(base_path)`, where `base_path` is the shared stem without a sidecar suffix. Do not duplicate its field parsing locally. The pending scanner requires `.txt` for Avior's Info line, and the shared extractor fills in a missing year from `.log`. Cache freshness tracks the `.ts`, `.txt`, and `.log` mtimes. App-local log parsing is limited to fields the shared extractor omits, such as audio and video quality. RECINFO displays the raw `.txt` and `.log` files.

Recorded date and time use `.txt` `Date=` plus `Time=` when both exist, falling back to `.txt` `Created=` (with time) if `Date=` is absent, or the date-only header in older `.log` files. If neither sidecar provides a date, the field stays unset.

The Overview Added from/to filters also apply to recording-drive rows using their sidecar recorded date.

Every visible Year column sorts ascending on the first click and descending on the second. Search results sort by year before pagination so the order covers all matching rows.

###### Search field

The Media Library, Overview cross-search, timer list, timer plan, and chat search tools use the documented Everything-compatible syntax. The Series name field selects one series using substring suggestions.

Each filter bar stays on a single row when viewport width permits, sizing fields to their content (four digits for years, date widths for `Von`/`Bis`, remaining space for titles) and using an icon for reset. Bars wrap cleanly without truncating labels only when controls exceed the available width. The timer and decision lists filter in the browser and support terms, `|`, `!`, quotes, and whole-name `*`/`?` wildcards; because `path:`, `ext:`, and `dm:` require file metadata, those terms are ignored on timer and decision lists.

Overview cross-search and Media Library filter, count, and sort matches across the complete scanned library before pagination. Names and file times come from the scan snapshot, while recorded date/time, genre, sidecar release year and Info line, duration, resolution, audio layout, log state, and error counts come from the persistent metadata index. A background worker populates that index in bounded batches after a full reconciliation with a library scan (`scan_library=true`) or an explicit Media Library rescan. On startup, matching SQLite rows are restored without opening sidecars, leaving missing rows pending until an allowed scan runs. Both views distinguish active progress from pending work. Metadata-filtered totals remain approximate and metadata-based sorts provisional until enrichment finishes. Because metadata rows are keyed by path and video-file mtime, editing only a `.txt` or `.log` sidecar does not invalidate a row.

| Input | Meaning |
|---|---|
| `wilsberg jahre` | every whitespace-separated term must match |
| `wilsberg\|tatort` | either term (`\|` is a plain `|`); spaces around it are allowed |
| `!trailer` | excludes this term |
| `"in aller freund"` | exact phrase with spaces |
| `Z*` · `*Z*` · `*Z` | wildcard pattern matching the whole name (starts with Z, contains Z, or ends with Z) |
| `ext:mkv` · `ext:mp4\|mkv` · `ext:jpg;png` | file ends with one of these extensions |
| `*.mp4` | Everything shorthand for `ext:mp4` |
| `path:FilmeHD3` | matches anywhere in the full path |
| `path:/media/**/Z*` | `**` matches across path separators |
| `dm:7d` · `dm:today` · `dm:2026` · `dm:2026-10` · `dm:2026-10-31` | modified within that time window |

Plain words match anywhere in the name, case-insensitively. `dm:` checks the modification time recorded by the scan (the same timestamp used by the "Added" filter); recordings without a timestamp never match `dm:`. See `docs/search.md` for the full reference, or click the question mark icon beside any search bar in the GUI.

Unimplemented Everything operators (`regex:`, `content:`, `size:`, `date:`, `dm:` aliases such as `datemodified:`, and `folder:`/`file:`) are omitted. File size is indexed internally and omitted from search result rows.

####### What each field searches

| Field | Searches | Understands |
|---|---|---|
| Media Library · Title or series | filename, or full path with `path:` | all supported operators |
| Media Library · Genre / Root / Log status / Added | separate structured filters | none |
| Series · Series name | exact series selector with typed-fragment suggestions | not a query field |
| Timers · Title, subtitle or series | title and subtitle of every timer | terms, `|`, `!`, quotes, `*`, `?`, `**` |
| Timer plan · Title or subtitle | title and subtitle of every airing | terms, `|`, `!`, quotes, `*`, `?`, `**` |

Browser-filtered lists search only the text they display; `path:`, `ext:`, and `dm:` work only in the Media Library and chat tools.

The Timer plan title/subtitle field suggests up to 50 matching titles and subtitles as you type and stays closed when clicked without typing so you can edit an existing filter without covering the table. An empty field shows no suggestions.

####### Examples

Media Library:

| Query | Finds |
|---|---|
| `wilsberg jahre` | every Wilsberg whose name also includes "jahre" |
| `wilsberg\|tatort` | every Wilsberg and every Tatort |
| `!wilsberg dm:7d` | recordings added in the last week, excluding Wilsberg |
| `path:FilmeHD3` | every recording stored under that folder |
| `"in aller freund" dm:2026-10` | the series, limited to October additions |

Series:

| Query | Finds |
|---|---|
| `in aller` | *In aller Freundschaft* (both terms in the name) |
| `wilsberg\|tatort` | either series name |
| `!wilsberg in aller` | series containing both words and excluding "wilsberg" |

Timers and timer plan:

| Query | Finds |
|---|---|
| `tatort` | every timer or airing containing the word |
| `polizeiruf\|tatort` | either term |
| `tatort !wiederholung` | Tatort rows excluding "wiederholung" |
| `"die sendung mit der maus"` | exact phrase |

Chat:

| Question | Call the model makes |
|---|---|
| "welche Spielfilme kamen diese Woche" | `library_search(kind="spielfilm", days=7)` |
| "gibt es Wilsberg-Folgen von letzter Woche" | `library_search(q="wilsberg", days=7)` |
| "läuft heute Tatort" | `lookup(q="tatort")` |

###### Media Library tab

This tab browses the recording index built by the last scan. Its filter bar uses the Overview's order: title fragment, recorded from/to, genre, duration from/to, release year from/to, own rating, IMDb, TMDB, log status, mark status, and page size. The root and the old length dropdown are gone - duration is entered as two numeric bounds like in the Overview; log status remains a Media Library-only filter.

It contains three subviews: All shows the recording index, Series shows the series catalog, and Series Episodes shows the per-series view of library episodes, planned recordings, and upcoming airings.

A series folder overrides the sidecar when its name starts the filename: `KrimiHD/Der Bozen-Krimi/Der Bozen-Krimi Zuendstoff.mkv` belongs to the series "Der Bozen-Krimi" even though each sidecar `Title=` names only the individual film. A folder whose name does not start the filename (`FilmeHD3` beside `American Beauty.mkv`) remains a batch folder.

The Series catalog displays one row per recorded series with at least two distinct episodes; single-recording works are films and stay out of this catalog (multiple quality tiers of the same episode collapse into one). The `.txt` `Title=` field is the primary series name, including full titles containing ` - `. When `Title=` is empty, `.txt` `Series=` serves as fallback; a conflicting `Series=` value never overrides `Title=`. Without either field, a configured episode marker establishes the series, or an unmarked main title is recognized once it occurs in at least three indexed recordings. A dash alone never promotes a one-off title, and a later segment with an episode marker stays the series identity for a spin-off.

Series Episodes matches names using the same rules as the planner and displays the resolved series name: querying `"1937 - Das Ende der Unschuld (1/2)"` resolves to `"1937 - Das Ende der Unschuld (2 episodes)"` because `(1/2)` marks the part. Suggestions prefer the sidecar's series name over the filename prefix so a two-part film is listed under its full name.

Cached metadata lacking a series-name source marker is re-read in the background whenever the video file's modification time still matches, replacing older `Series=` values with `Title=` where available. New or changed files stay pending until the next library scan. Episode totals count distinct normalized episode titles, collapsing multiple copies of the same episode. For a recognized series, a trailing four-digit year after the episode title is ignored during episode matching, so `Morden im Norden - Am Abgrund` and `Morden im Norden - Am Abgrund (2024)` count as one episode. A `.txt` description can corroborate a match, while runtime identity uses the recognized series key plus the yearless normalized episode title. Sidecars provide metadata and never count as separate episodes.

Genre, inclusive release-year, account-specific Mark Status, and inclusive Recorded-date filters combine with AND per recording. A series is included in the filtered catalog when at least one of its recordings matches every active filter; recordings missing a year or recorded date do not match an active range filter. Displayed season and episode counts still reflect every indexed episode of that series. Seasons are counted from the episode marker when it names one (`S01E02`, `Staffel 3, Folge 12`), otherwise from a folder named `Staffel N`, `Season N` or `S01`; without either, the column shows a dash. Metadata-backed filtered totals remain approximate until background indexing finishes.

The Series name field filters the catalog by case-insensitive substring (debounced 600 ms after the last keystroke), so `"bozen"` finds `"Der Bozen-Krimi"`. The chip beside the subviews shows the catalog count, displaying `"12 of 623 series"` when a filter is active.

The Series catalog sorts Series, Seasons, Episodes, and Directory across all matching series before pagination. Names and paths sort case-insensitively, counts sort numerically, and missing values sort last in ascending order. The Directory column lists the series folder, joining multiple paths with ` · ` when a series spans genre folders (`KrimiHD` and `DokHD`), and sorting by the first folder. Clicking a series row selects it and activates `Show episodes` and `Move` in the table header, and the catalog maintains its own sort state.

In All, every data column is sortable: click a header to sort ascending, click again for descending, or pick the field and direction in the toolbar. Title and release year sort on the server and determine which rows fill each page; genre, recorded date, resolution, length, log state, and error count come from per-row file metadata and sort the loaded rows. A status line below the filters states which sort scope is active. `total` is always the full count of matching recordings, while `returned` counts the rows on the current page.

Each row displays the recording title; select a row and click Desc in the table header to inspect its description and sidecar text tabs (with the full file path at the top), or use Play, Marks, and Move from the same header.

The release year comes from the filename (`(2025)`) or, failing that, the sidecar parsed by `movie_nfo_lib` (`extract_txt_metadata`), which reads Recording-Service `.txt` files and falls back to older `.log` files when no `.txt` exists. When the extracted production line (`description_meta_line`, e.g. `Deutschland 2018`) contains a year, it wins over a year inside the episode title (`Höllenfahrt - April bis August 1939` is a 2018 production). Because the year is indexed for every recording, year-range filters apply across the entire result set. Recordings without a year are excluded when either year bound is set and sort after dated rows.

Because the primary index stores filenames only, per-row file columns (resolution, recorded length, log state, and error count) are populated from each visible row's recording log (read once per file version and cached). A missing log displays a dash, and nonzero error counts render in red.

| Log state | Meaning |
|---|---|
| `current` | log contains the named header (`Device:`, `EventID:`, `Timer Name:`, `Timer Start:`, `Timer Duration:`) |
| `outdated` | older format without that header |
| `missing` | no `.log` beside the recording |

`Total Size:` marks the end of the recording section in `.log`; Avior-Go appends its encoding notes after that line.

###### Log tab

Operational problems are written simultaneously to two targets in one call so they stay in sync: `state/application.log` (plain text for grep, tail, or log shipping) and `state/application-log.sqlite` (indexed storage backing the Log tab).

Every entry records a severity class, timestamp, area, and message:

| Class | Meaning | Example |
|---|---|---|
| `ERROR` | the service failed to complete an operation | a library root was unreadable, a cycle failed |
| `WARNING` | something requires an operator decision | a title sits on both the include and exclude lists |
| `INFO` | informational status, no action required | a rescan covered only a subset of roots |

In the SQLite store, repeated occurrences of the same `(class, area, subject)` key update a single row's "last seen" timestamp and counter, while `state/application.log` appends every line.

The tab filters by class and date range (`Von`/`Bis`), paginates results, and displays per-class counters above the table. Entries tied to a UI row include a Zum Eintrag link (`/?goto=decision&channel=...`) that switches to the relevant tab, scrolls to the row, and highlights it.

Current log areas:

- `lists`: a title listed on both include and exclude lists (where exclusion wins).
- `library`: a scan error, or an index built from fewer roots than configured.
- `cycle`: a failed reconciliation and its error message.

###### Series tab

Enter a series name to display three views built from the same series key used by the planner:

| List | Source |
|---|---|
| In the library | recording index, duplicates collapsed with a `copies` count |
| Planned or running | open DVBMS timers |
| Airing ahead | latest EPG snapshot with rule decisions and timer plans |

A recording named `Serie - Folge` and an airing named `Serie (716)` group into the same series view, and each library row includes playback links for the configured targets.

###### Play a recording on the client

Browsers cannot launch local executables directly, so the UI links to a custom URL scheme registered on the client OS:

```yaml
playback:
  targets:
    - name: desktop
      template: "dvbplay://{{path}}"
      path_map: {"/media": "192.168.178.75/media"}
    - name: android
      template: "intent://{{path}}#Intent;scheme=smb;package=org.videolan.vlc;end"
      path_map: {"/media": "192.168.178.75/media"}
```

The desktop URL format is `dvbplay://<host>/<path>` with forward slashes, matching the format emitted by `movie-db` so one handler serves both apps. The handler strips the scheme, URL-decodes the path, converts `host/path` into `\\host\path`, and opens the file using `%LOCALAPPDATA%\dvbplay\dvbplay.ps1` (installed via `GET /api/play-helper.cmd`).

The backend generates playback links directly from known file paths (`existing` on plan rows, `path` on library rows); the LLM never constructs playback URLs. Running `GET /api/play-helper.cmd` on Windows registers `dvbplay://` under `HKCU\Software\Classes` without administrator privileges so clicks open whatever application Windows associates with `.mkv`. Android opens the file through an `intent://` URL when a player such as VLC registers the scheme.

###### Local development and verification

Local runs require Python 3.12+, Node 24+, npm, and ffprobe. Because the pinned shared library is private, local installation requires GitHub credentials configured for its clone URL. Docker/Compose passes `GIT_TOKEN` only as a build argument scoped to the install step. The audit of the ported modules, their external dependencies, shared-library boundaries and carried-over original tests and fixtures is in `docs/module-conformance.md`.

From the repository root:

```sh
python -m pip install -e ".[test]"
python -m pytest -v
cd frontend
npm ci
npm test
npm run build
```

`tests/conftest.py` sets `AVIOR_PASSWORD_ITERATIONS=1000` to keep the test suite fast while creating test accounts; production deployments leave the variable unset and use 200,000 PBKDF2 iterations.

`npm run build` compiles the production UI into `src/avior_mediamanagement/static/` (ignored by Git). The Docker build compiles the UI and bundles it into the Python package automatically.

Build the deployment image with `GIT_TOKEN` set for the private shared library:

```sh
GIT_TOKEN=<github-pat> docker compose build
# or, without Compose:
docker build --build-arg GIT_TOKEN=<github-pat> -t avior-mediamanagement .
```

The token exists only during the `pip install` layer, and the git credential helper entry is removed before the layer commits. Because build arguments remain visible in `docker history` for that layer, use a dedicated `repo`-scoped PAT.

The container includes `ffprobe` from the `ffmpeg` package and listens on port `8080` internally (mapped to host port `10015` by default in Compose).

###### Safety and troubleshooting

- A `configuration-required` status means allowed HD channels, film rules, or `avior_go.mongo_url` are missing.
- A failed DVBMS request, MongoDB read error, unavailable movie root, ffprobe error, or incomplete scan is surfaced in the GUI and prevents that reconciliation from mutating timers.
- The History view lists one row per cycle: start time, duration, trigger (`schedule` or `manual`), timers added/edited/deleted, and airings skipped. Opening a run displays phase timings, conflicts, failure tracebacks, and associated timer operations. Below it, the durable timer-operation journal lists recent mutations across all runs without exposing raw payloads.
- `GET /api/runs?limit=50` and `GET /api/runs/{run_id}` serve the same data. `state/runs.sqlite` retains the newest 200 cycles, marking any cycle left `running` by a restart as `interrupted` on the next startup.
- Timer IDs are refreshed from DVBMS before mutations; only registry-confirmed managed timers can be modified or deleted.
- `state/` persists across restarts: `decisions.json`, `epg.sqlite`, `timer-registry.sqlite`, `runs.sqlite`, `last-run.json`, `library-index.json`, and `library-dirs.json`. Caching `library-index.json` (66,471 recordings, 27 MB, rebuilt in 1.3 s) lets the GUI and chat answer immediately after a restart. `library-dirs.json` caches directory listings for 4,490 directories keyed by mtime so unchanged directories skip `readdir` on the shfs mount (~8 ms per call).
- Back up `/mnt/user/appdata/avior_mediamanagement/config` and `/mnt/user/appdata/avior_mediamanagement/state` together. Never back up or modify media through an array-disk path.
- Verify connectivity from the container to `server.base_url`; if the channel list is unavailable, check container DNS/networking and DVBMS HTTP access settings.
- Verify connectivity from the container to `avior_go.mongo_url` and confirm `Avior.name_exclude` and `Avior.sub_exclude` exist. A Mongo read failure reports `error` and blocks timer mutations.
- Because identification uses the filename, a series whose Info line lacks an episode name collapses to its bare title: `Catastrophe (4)` with Info line `Serie Großbritannien 2016` becomes `Catastrophe (4)` when `Serie` sits in `Avior.sub_exclude` and truncates the remainder, making later seasons with the same episode number collide. Removing the genre word from `Avior.sub_exclude` restores the full filename in Avior-Go and separates the seasons again.

