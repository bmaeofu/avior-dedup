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
hat ein eigenes Ursprungs-Repo; seine Doku ist archiviert (siehe unten), seine
Agentenregeln in `AGENTS.md` → Search & Move.

Origin-Doku (superseded, aus `C:/repos/sibling_search/README.md`): `docs/archive/origin/readme-sibling-search.md`.

### Selected recordings from Avior Mediamanagement

`AVIOR_DEDUP_API_TOKEN` is optional. If unset or blank in Avior-Dedup,
anyone who can reach the API can start and inspect selection jobs. Use this
mode only on an isolated, trusted network. To require authentication, set
the same random secret in both stacks. Set `AVIOR_DEDUP_URL` in
Mediamanagement to `http://avior-dedup:8642` on a shared Docker network or
`http://<server>:10011` via the published port. Use a trusted network or
HTTPS and mount the same recordings at identical paths below `/media`.

Save the options for selected files in the Add Rating and Scraper forms.
Each new job uses the saved options, or the module defaults before the first
save. The Decision endpoints, fallback, quotas, API keys and metadata library
are those of this service. The calling application cannot override them.
Directory-only switches, extra CLI arguments and source/output paths are
not saved. Selected NFOs are rechecked even with a previous check flag.
A just-scraped NFO is rated immediately regardless of the minimum age;
standalone Add Rating observes the configured age filter.

When a token is configured, send `Authorization: Bearer <token>` with all selection requests:

- `POST /api/selection/jobs` with `{"action":"add_rating","paths":["/media/tv/Film.mkv"]}`
  updates the selected existing NFOs. Use `rescrape` to scrape and then run
  Add Rating on the new NFOs. No directory scan is requested.
- `GET /api/selection/jobs/{job_id}` returns progress, per-file results and
  errors. A failed file keeps its original NFO. Check the run before
  resubmitting if the client loses contact.

Selection jobs appear in the module's run history. Start another selection
from Mediamanagement, not from the directory run's repeat action. Selection
jobs cannot be interrupted from the UI during file publication.

An explicit `rescrape` removes the selected recording's `.scrapefail` just
before scraping. A new failure can create a fresh marker. Add Rating and
previews leave the marker alone.

#### Manual matches

`POST /api/selection/candidates` with `{"op":"search","path":"/media/tv/Film.mkv"}`
returns a session (202). Poll `GET /api/selection/candidates/{session}`. Send
the same path and session with `op` set to `more`, `assess`, `episodes`
(with an offered `series_id` and `season`), `suggest` (with an offered
`series_id`) or `titles`. `suggest` searches the series' seasons for an
episode title matching the recording's `.txt` `Info=` field or file name,
loads that season's episodes and returns `suggested_id`; when nothing
matches it returns the title list. `DELETE` the session to discard it.
The server holds up to 16 previews in memory. Idle previews expire after
30 minutes and may be evicted sooner when space is needed.

When no `.txt` or `.log` is present, the manual preview searches the file
name first. If that has no results, it also tries the parent folder name
and broader title variants, so a recording such as
`Schimanski/Schimanski Schuld und Sühne.mkv` can still offer the series
`Schimanski` for manual episode selection.

TMDb and OMDb results include TV movies and series. The production year
comes from `.txt`, or from the classic EPG section of `.log` only when
`.txt` is absent. Movies and individual episodes must fall within four
years either side, inclusive, when both years are known. A series premiere
does not restrict its episodes. The shared library score ranks results
excluding plot similarity. The shared library plot similarity is displayed
separately for every candidate without changing that score. Chat assesses
the top ten including ties at the cutoff, then further groups on request.
Its fit breaks score ties only.
Provider, plot-comparison and chat failures appear as warnings; available
matches remain selectable even without a plot similarity, fit or score.

Only `POST /api/selection/jobs` with `action: "manual"`, one path in `paths`,
the `session` and the selected `candidate_id` replaces the NFO. Choose a
movie or an episode, never a series. A changed recording requires a new
preview. The worker rechecks the IDs, writes available ratings and clears
the failure marker on success. Later Add Rating runs keep the chosen IDs.
Use an explicit rescrape to search automatically again. Selected rescrape and
manual matching create a missing NFO without marking it as OK. Only the
explicit NFO-in-order action writes `nfostatus = nfo file ok`, and it requires
an existing NFO.

#### Automatic episode prefill

Mediamanagement submits an ordered series path list to the authenticated
`POST /api/selection/episode-prefill/jobs` endpoint:

```json
{
  "client_job_id": "uuid-from-mediamanagement",
  "series_name": "Series title",
  "timeout_seconds": 60,
  "paths": ["/media/tv/Show/Episode.mkv"],
  "hints": {"<path>": {"season": 1, "episode": 2}}
}
```

`client_job_id` is durable and idempotent: the same id and payload returns
the current status; a different payload returns `409`. The workspace is
exclusive with scraper, add-rating and manual jobs; a busy workspace returns
`409`. Poll `GET /api/selection/episode-prefill/jobs/{client_job_id}` for
`running`, `cancelled`, `total`, `done`, `ok`, `skipped`, `failed`, `current`,
`error`, `results` and `pending_afterworks`. Each result carries safe
provider warnings when one was unavailable. `DELETE` requests a durable
cancel; the worker checks it between provider requests and skips the current
episode without writing its NFO before the job stops.

The worker first searches the exact series identity in the season supplied by
the hint. If that finds no episode (for example a guide starts at season 0
while the providers start at season 1), it searches all seasons for an exact
title candidate from the recording. A supplied episode hint selects an episode
only when every configured provider lists that number and the provider details
agree. Multiple provider-confirmed seasons are ranked with the shared library
score, plot similarity and LLM assessment; ties or conflicting provider IDs
still skip the episode. Partial title matches are never used without a
confirmed episode number. Localized TMDb and OMDb titles may differ when the
season/episode number and IDs agree. For an existing NFO it preserves the
existing XML, identity fields and ratings, adding only missing identity and
provider ratings; missing NFOs are created without `nfostatus` or
`avior_manual_match`. Scraping, automatic prefill and manual matching never
write `nfo file ok`; only the explicit NFO-in-order action or Add Rating's
`--all-nfo-ok` option does. Unparseable or conflicting NFOs are skipped
with `nfo_not_preservable`. A per-episode `timeout_seconds` (15–600) bounds
provider calls, retries, waits, NFO preparation and lock wait up to the commit;
a timeout before the commit skips the write with `failed` / `search_timeout`.
The NFO commit is atomic; marker removal and index refresh are reported as
separate afterworks.

NFO writers in Avior-Dedup and Avior-Mediamanagement coordinate through
cooperative lock files in `/media/tv/.avior-nfo-locks` (override with
`AVIOR_NFO_LOCK_DIR` for tests), keyed by the SHA-256 of the canonical video
path. The lock directory must be writable and shared; if it is unavailable or
the lock cannot be acquired, no NFO is written.

### Add Rating

The Add Rating module updates `.nfo` files in a recording library: it verifies
year/country against the recorder `.txt`/`.log`, fetches TMDb/OMDb ratings,
compares plots with an LLM by default, updates score tags and can rescrape
metadata and artwork. All metadata, API, LLM and XML work comes from the pinned
`movie_metadata` library.

```bash
uv run avior-add-rating /media/films /media/films/rating_output.txt --print-score
```

`--use-plot-similarity` is on by default in both the CLI and the web forms
(--no-use-plot-similarity opts out); `ensure_llm_preflight()` requires a
functional configured LLM model before a run starts. The LLM service checks the
primary and fallback before trying local Ollama. With no working model the
run aborts with an error. The relaxed-fallback plot
threshold is configurable with
`--plot-llm-threshold` (default `0.80`, also exposed in both web forms).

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

Add Rating uses `TMDB_API_KEY`, optional `OMDB_API_KEY` and the shared
`LLM_SERVICE_URL` for plot comparisons. Keep all model credentials on the service.

Agentenregeln des Ursprungs: `AGENTS.md` → Add Rating (`C:/repos/add_rating-ui`).

Weitere Unterlagen aus dem Ursprungs-Repo: `docs/add_rating/` (Beschreibung, Pläne, Specs).

### Scraper

The Scraper module creates missing `.nfo` files for media-library video files
(shared `VIDEO_SUFFIXES`: `.mkv` and external `.mp4`). It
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
`--update-missing-artwork`, `--report-artwork`, `--mark-artwork-problems`,
`--delete-scrapefail-marker` and `--plot-llm-threshold` (default `0.80`).
`--nfo-template` is accepted but unused, matching
the original. Files that fail permanently get a `.scrapefail` marker and are
skipped on directory runs for `--exclude-failed` days (default 60). When no `.txt`/`.log` exists,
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

Scraper uses `TMDB_API_KEY`, optional `OMDB_API_KEY` for posters, and
`LLM_SERVICE_URL`. Plot similarity is on by default and requires a working
model unless the job passes `--no-use-plot-similarity`.

Origin-Doku (superseded, aus `C:/repos/movie-scraper-ui/README.md`): `docs/archive/origin/readme-movie-scraper-ui.md`.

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
DokHD against file names, EPG data and the configured genre model (Decisions
API first, `LLM_CHAT_*` as fallback). It
never moves anything: it writes `reclassify_report.md` and
`reclassify_report.csv` to `/state`, with confident mismatches and uncertain
cases in separate sections. LLM verdicts go into a separate
`llm_genre_audit_cache.json`, so the transfer cache is untouched. The service
tries configured decision models before chat. An eligible paid model can recover
failed chat requests. Its results go to `llm_genre_audit_cache_paid.json`.
A re-run continues from both caches. A
finished report with failed or rejected chunks is a successful job with
`RECLASSIFY AUDIT: completed with warnings` in the log; a quota abort still
fails so the next start resumes. The report also has a structured
`reclassify_report.json` with stable row IDs. The
design is in `docs/move_transcoded/superpowers/specs/2026-12-19-reclassify-audit-design.md`.

Use **Clear audit cache** on the Audit page to discard both audit caches while
Move Transcoded is idle. The current report, approvals, undo history and transfer
cache remain intact. Start a new audit to request fresh classifications.
Review and execution happen in the web UI under **Move Transcoded → Audit**:
three separate tables (unambiguous directories, mixed directories with one row
per movie, review list). Each table has its own "Select visible",
"Clear selection" and "Save section" controls, alongside per-row
approval, header sorting, text search and "Current"/"Target" filters. The saved
approval file is shared across the three tables. Buttons start the audit or
apply approved moves; moves stay locked until the current selection is saved. Approvals
are saved as `reclassify_approved.json` in `/state`; the apply job builds
`reclassify_moveplan.txt` and moves only approved rows using the container's
safe mover, recording `reclassify_undo.txt`. When a target directory already
exists, individual sibling sets are merged into it; a real filename conflict
rolls back all sets of that directory. A changed report invalidates saved
approvals. Design:
`docs/move_transcoded/superpowers/specs/2026-12-19-reclassify-approval-design.md`.

In the web UI, **Move Transcoded → New run** starts Scan/Apply/Undo (Undo takes
an optional archive file), **Runs** lists every run with live output, **Plan**
edits `to_be_moved.txt` (what Apply moves, filled by category without duplicate
lines) and `moveplan.txt`, **Duplicates** runs and reports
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

Origin-Doku (superseded, aus `C:/repos/move_transcoded/README.md`): `docs/archive/origin/readme-move-transcoded.md`.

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
| `LLM_SERVICE_URL` | `http://llm-service:8643` | Internal address of the shared LLM service. No provider keys are needed in this container. When the Decision quota is empty, Add Rating, Scraper and Move Transcoded wait up to 2 minutes (`LLM QUOTA:` in the run log) before the next model answers. |
| `AVIOR_DEDUP_API_TOKEN` | – | Optional shared secret for remote selection jobs, unrelated to the LLM service. |
| `TRAKT_KEY` | – | Optional, passed through by the library |
| `AVIOR_DEDUP_MOVE_TRANSCODED_CONFIG` | `/config/move_transcoded/config.yaml` | Optional override of the Move Transcoded config path; leave unset in the stack so the bundled default is seeded |

#### Shared LLM service

Upgrade Avior-Dedup and the separate `llm-service` stack together on the trusted
Docker network `local`. Configure providers, keys, limits, tasks and fallback
order in the gateway HTTP administration interface on LAN port 10012.
Remove the old `LLM_DECISION_*`, `LLM_CHAT_*` and `OLLAMA_*` variables from the
Avior-Dedup stack. The Compose default works when both stacks share that network.

Add Rating and Scraper run preflight and evaluate comparisons in the shared
library. A valid low score is not a failure. Independent quotas allow overlap
with the next recording while file writes remain ordered. Move Transcoded sends
questions and metadata and applies its threshold locally. Genre rules,
report files, approvals, transfer and audit caches stay in Avior-Dedup. No media
mount is needed on the service. When the service is unreachable, the client does
not bypass it and send data directly to a provider.

Open **LLM budgets** in the top bar to see remaining requests per minute (RPM),
tokens per minute (TPM), daily requests (RPD) and cooldowns by model and key
number. The service shares a persistent SQLite ledger across workers and both
applications. Reservations count before the call; reported token usage corrects
the estimate. These are rolling 60-second and 24-hour local measurements, not
the provider's balance. Other applications bypassing the gateway are not counted.

Build the local `avior-dedup` image separately in Komodo before deploying the
stack. Compose does not build or pull it. The Dockerfile pins `MOVIE_NFO_LIB_REF`
and requires no `GIT_TOKEN`. The running version is shown in the Add Rating header.

### Frontend development

Frontend is in `frontend/`, built with Vite. A nix shell provides pnpm:

```bash
nix-shell
cd frontend
pnpm install
pnpm dev       # Dev server, proxies API to localhost:8642
pnpm test      # Unit tests (vitest)
pnpm build     # Type check and production build to frontend/dist/
```

The UI language is switchable (DE/EN). Texts live in `frontend/src/locales/`:
add new ones to `de.ts` and `en.ts`; the build fails when a translation is
missing. Navigation, header and confirmation dialogs are translated so far, the
module pages are not yet.

Runs that move, delete or strip data ask for confirmation first. The rules are
in `frontend/src/lib/confirmRules.ts`; modes not listed there ask by default.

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

Recordings that no rule classifies land in the **review queue**. When an explicit
typed decision endpoint is configured (`decisions` or `systemone`), it is the
primary genre model: one batched request sends dense factual labels per queued
recording (title, Info, country, year, runtime, original title, description
metadata, description, NFO title/year and NFO genres) and one typed `noul`
question per offered target genre. The questions name the actual target
directory and, for excluded genres such as `filme`, state explicitly that the
recording stays in the source directory. Both Decisions and chat classify short
films, including animated shorts, as `filme` regardless of runtime.
Cooking and baking shows, including competitions, belong to `unterhaltung`.
Documentaries and reports about food production or regional food culture
belong to `dok` when their focus is explaining the subject rather than cooking.
The bundled rules also recognize shows such as *Zora kocht's einfach*,
*Hessen à la carte* and *Das perfekte Dinner*.
The highest Decisions probability `>= 0.5` wins;
recordings below that threshold go to the second Decisions model, if configured.
Move Transcoded pools unresolved recordings across primary batches, including
all recordings from failed requests. It sends full batches to the second model
and flushes the remainder at the end. Only recordings unresolved by every
usable decision model go to chat. Full chat batches run as soon as they are
ready. The next batch tries Decisions again, respecting key cooldowns and
local limits. Transfer and reclassification use the same order. Model logs report
request duration, token use, remaining local budgets and reasons for waits.
These budgets come from the shared service ledger, not the provider's account balance.

A configured chat endpoint (`LLM_CHAT_BASE_URL` + `LLM_CHAT_MODEL`) is the
fallback for unresolved or failed Decisions requests; without a Decisions
endpoint it remains the primary path as before. Its second chat fallback
(`LLM_CHAT_PAID_*`) still takes over on quota failures and requires an explicit
BASE_URL+MODEL pair (e.g. AI Studio). Verdicts are
validated against the genres in the run's scope — films and shows included, so
the model can name what a recording really is instead of forcing it into a
concert — and logged as `LLM GENRE: …`, counted as `llm=N` in the summary and
cached in `<config_dir>/move_transcoded/llm_genre_cache.json` per model and
backend (typed decision cache keys start with `decisions:` or `systemone:`, the short reason included),
so a re-scan is stable and free. Delete that file to force fresh verdicts (e.g.
after changing the prompt); a model change invalidates it automatically.

The run log documents every step, so the quality can be judged without the UI:

```
LLM GENRE REQUEST: items=3 chunks=1 chunk_size=20 model=gemini-decision-2 api=decisions genres=[krimi, serien, filme, dok, musik, unterhaltung]
LLM GENRE: Wilde Wälder -> dok — Decision p=0.91 (gemini-decision-2)
LLM GENRE UNKNOWN: Sommerfest 2024 — Decision max p=0.34 (stays in the queue)
LLM GENRE RESPONSE: chunk=1/1 0.84s answers=3 unknown=1 rejected=0 model=gemini-decision-2
LLM GENRE SUMMARY: chunks=1 failed_chunks=0 verdicts=2 unknown=1 rejected=0
LLM GENRE REQUEST: items=1 chunks=1 chunk_size=20 rpm=10 model=gemini-3.5-flash-lite api=openai genres=[krimi, serien, filme, dok, musik, unterhaltung]
LLM GENRE: Sommerfest 2024 -> dok — Dokumentation über das Dorffest (gemini-3.5-flash-lite)
LLM GENRE RESPONSE: chunk=1/1 1.20s answers=1 unknown=0 rejected=0 model=gemini-3.5-flash-lite
LLM GENRE SUMMARY: chunks=1 failed_chunks=0 verdicts=1 unknown=0 rejected=0
TRANSFER PLAN: … -> /media/tv/DokHD (LLM genre 'dok' — Decision p=0.91)
```

A verdict in an excluded genre (`filme`, `unterhaltung`) is never moved: the
run logs `TRANSFER QUEUE: … (LLM: 'filme' — handled manually after scraping)`,
which is also the case for a weak keyword guess that the model calls a film.
Requests are paced to `LLM_CHAT_RPM` (default 10 = one chunk every 6 s; the
Gemini free tier allows 15 RPM, the lower default leaves headroom) because a
burst is answered with `429`. Quota answers ("exceeded your current quota") stop
the run at once — `LLM GENRE ABORT` names the skipped chunks and the cached
verdicts — while a plain rate limit is retried once after a full interval, so a
later scan simply continues where the cache left off.

`LLM GENRE PREFLIGHT:` lists the configured models in order, not a network
health check. `LLM GENRE ROUTE:` explains why a model was considered or skipped.
A cache hit requires no API call. Invalid primary or fallback settings disable
only that endpoint. The log names the skipped role and the usable models.
A second project key can recover from authentication and temporary provider
errors before the request goes to the next model. Only if no typed decision
endpoint is usable does the entire batch go directly to chat.
A paid chat endpoint with the same model name is not a second attempt.
For Add Rating and Scraper, `LLM PREFLIGHT` reports the actual plot-comparison
checks, reasons for failures and the first working model selected for the run.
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
 - `episode_keywords.yaml` -- keywords that prevent episode number stripping in semantic mode; these safeguards remain active with distinct-episode filtering
 - `path_suggestions.yaml` -- directory suggestions for the web UI dropdowns

Video extensions and all sibling/candidate suffixes are **code**, not a YAML
config: the shared library's `movie_metadata.suffixes.ALL_SUFFIXES` table is the
single definition used by Dedup, Search & Move, Move Transcoded, Add Rating and
Scraper. Media-library videos are `.mkv` (Avior-go) and external `.mp4`; their
sidecars are matched by the same table. Recording-drive-only formats
(`.ts`, `.mpg`) and audio (`.mp2`) are not media-library suffixes. The
deterministic longest-first order is required for greedy matching (e.g.
`.mkv.INFO.log` before `.log`, `.plot.txt` before `.txt`).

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

Origin-Doku (superseded, aus `C:/repos/DVBviewer_timer/README.md`): `docs/archive/origin/readme-dvbviewer-timer.md`.
