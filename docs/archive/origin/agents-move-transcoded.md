> **Superseded** — verbatim copy of the origin-repo documentation (C:/repos/move_transcoded/AGENTS.md (and the legacy mov_from_transcoded)), archived
> from avior-dedup on 2026-12-20. The integrated app in THIS repository is the live
> system; this text describes the former standalone app and may lag behind.

### Aus `C:/repos/move_transcoded/AGENTS.md`

#### Agent Instructions & Project Rules (AGENTS.md)

This is the **new, fresh** repo for migrating `mov_from_transcoded` onto a Komodo stack. It was deliberately created as a **new Git repo** (no history carried over from the old repo `C:\repos\mov_from_transcoded`, no OMP history). The old repo will be deleted later.

##### 0. CRITICAL: UNRAID — never work on an array disk directly

**NEVER** read, write, move, rename or delete anything under `/mnt/disk1`, `/mnt/disk2`, … on an UNRAID array.

- Always work through the **user shares**: `/mnt/user/...` (or the mounted share path inside a container, e.g. `/media/...`).
- Why: direct disk access bypasses the user-share layer (`shfs`) and split-level handling; it can make the array inconsistent, make files "disappear" and corrupt the share view.
- Containers MUST mount user-share paths only (`/mnt/user/media:/media`), never a single disk.
- When diagnosing resolution/case problems: diagnose via `/mnt/user/...` — do **not** "fix" it by reaching for `/mnt/disk*`.

##### 0.1 Language: English only

All **responses** (chat output) and all **documentation** (README, docs/, code comments, commit messages) MUST be written in **English**.

- Rationale: the docs-writer rule lives in `C:\Users\MM\.omp\agent\docs_agent.md`, which is an **agent definition, not auto-loaded context** — and it currently describes a different project's stack (Go/MongoDB/Redis/ffmpeg). Because it is not auto-loaded, its "all documentation MUST be in English" rule does not reach this repo on its own. That is why the rule is repeated here.
- If a docs-writing agent is used, invoke it explicitly and make sure it writes into `docs/`; treat this section as the authoritative language rule for this repo.
- Note: `docs/migration-komodo.md` and older files are still German — translate when touched.

##### 1. Origin & purpose

Python CLI that automates media-pool distribution of avior-go transcodes. The feature set is carried over **unchanged** (full web UI: FastAPI backend + Vue frontend). Only **packaging and deployment** changed:

- before: Robocopy PowerShell script in AppData + UNRAID script rebuilding the container
- now: **Komodo stack** (cloud-based); the Git repo is the source, Komodo pulls and builds

##### 2. Decisions (approved — do NOT change without consultation)

1. **New repo** `C:\repos\move_transcoded` — no branch in the old repo. GitHub remote: `bmaeofu/move_transcoded` (private), pushed.
2. **`searches.xml` is a live host mount, not in Git.** It is served from the `\\dvbms` share (`//192.168.178.103/Config`) via a **CIFS named volume**, read-only, mounted at `/dvbms/config`, and read as `/dvbms/config/searches.xml`. *(Earlier plan: a plain `/config/searches.xml` host-file mount — superseded.)*
3. **`config.yaml` lives on the host as an editable volume**, not baked into the image. Repo copy is the source; the live file is `/mnt/user/appdata/move_transcoded/config.yaml` → `/config/config.yaml`. Rule changes take effect immediately, no rebuild. *(Earlier decision "bake it into the image" — superseded.)* The live file is **validated at startup**: if it is missing or invalid, `create_app` raises and the process exits 1 (`REFUSING TO START …`) instead of running from the baked `/app/config.yaml`; the effective path is exposed as `config_path` in `GET /api/status`. Never add a silent fallback — that hides stale configurations.
4. **GitHub remote**: local repo prepared, GitHub repo created, Komodo pulls via `GIT_TOKEN`.
5. **Full web UI carried over** (FastAPI + Vue), not just the CLI.
6. **Python package renamed**: `mov_from_transcoded` → `move_transcoded` (imports, `pyproject.toml`, frontend API base).
7. **Old deploy scripts removed** (`deploy-mov-from-transcoded.ps1`, `unraid-user-script-update.sh`, `deploy.sh`). Komodo handles pull+build.
8. **Temporary analysis scripts not carried over** (`analyze_hd720.py`, `hd720_review_plan.py`).

##### 3. Reference for the Komodo pattern

`C:\repos\movie-scraper-ui` (movie-scraper):
- `compose.yaml` as the Komodo-standard file
- Dockerfile with a multi-stage build
- environment variables in the Komodo stack settings (no `.env`)
- media share mounted read/write
- private Git repo + `GIT_TOKEN` as a build arg
- known Komodo pitfall "Resource is busy": `docker stop <name> && docker rm <name>`, then `docker compose up -d --build --force-recreate`

##### 4. Layout (as built)

```text
move_transcoded/
├── compose.yaml                 # Komodo stack
├── Dockerfile                   # multi-stage: Vue build + Python
├── pyproject.toml               # package name: move_transcoded
├── src/move_transcoded/         # backend (renamed)
├── frontend/                    # Vue app
├── config.yaml                  # source copy (live file is the appdata volume)
├── config.windows.yaml.example  # CLI config template for Windows/UNC
├── merge_overrides.example.txt  # template for pinned merge target spellings
├── searches.xml.example         # placeholder docs (real file stays a mount)
├── .vscode/launch.json          # CLI/debug launch configs
├── .dockerignore / .gitignore
├── docs/migration-komodo.md
└── README.md                    # Komodo setup guide
```

###### compose.yaml (actual)

```yaml
services:
  move_transcoded:
    build: { context: ., dockerfile: Dockerfile }
    container_name: move_transcoded
    ports: ["10013:8080"]
    volumes:
      - /mnt/user/media:/media:rw
      - /mnt/user/appdata/move_transcoded:/config:rw
      - /mnt/user/appdata/move_transcoded/state:/state:rw
      - dvbms-config-live:/dvbms/config:ro
    restart: unless-stopped

volumes:
  dvbms-config-live:            # CIFS, read-only; credentials from the stack env
    driver: local
    driver_opts:
      type: cifs
      device: //192.168.178.103/Config
      o: "username=${DVBMS_USER},password=${DVBMS_PASS},ro,uid=99,gid=100,iocharset=utf8,vers=3.0"
```

Notes:
- **No `image:` tag** — with an `image:` field Komodo tries `docker compose pull` against a registry and fails; only `build:` makes it build from source.
- CIFS requires the **IP**, not the NetBIOS name (`DVBMS` is not DNS-resolvable in the Docker mount). `DVBMS_USER` / `DVBMS_PASS` come from the Komodo stack env.

###### Dockerfile (actual)

- Stage `frontend-build`: `node:22-alpine` builds the Vue app → `dist`
- Stage `commit-info`: `alpine` + `git`, `COPY . .` then `git rev-parse --short HEAD > /commit.txt || echo unknown` — captures the build identity in a throwaway stage so `git` never ships in the runtime image (non-fatal: missing `.git` yields `unknown`, the build never fails)
- Stage final: `python:3.12-slim` + `tzdata`, installs `move_transcoded`, copies `config.yaml` to `/app/config.yaml` (fallback), the frontend build and `/app/BUILD_COMMIT`
- `ENV MOV_FROM_TRANSCODED_CONFIG=/config/config.yaml`, `MOV_FROM_TRANSCODED_COMMIT_FILE=/app/BUILD_COMMIT`, `TZ=Europe/Berlin` (local log/API timestamps; `perf_counter` timings are unaffected)
- `EXPOSE 8080`, `USER 99:100`, `CMD uvicorn move_transcoded.web:create_app`
- `.dockerignore` must NOT exclude `.git` (the `commit-info` stage reads the hash from it)

##### 5. Core logic (invariants carried over from the old repo)

1. **Sibling-set contract**: `MD_CANDIDATES`, `VIDEO_SUFFIXES`, `RELATED_SUFFIXES`, `STRIP_EXTENSIONS` are VERBATIM from `avior-dedup/models.py`, with **one deliberate addition**: the subtitle sidecars `.srt`, `.ttml`, `.ass` were appended to `MD_CANDIDATES` so a moved recording takes its subtitles along. `.batch.log` is NOT part of the set. Adding anything else changes what moves with a video and what `strip_to_stem` strips — decide consciously.
2. **`classify_transfer` order is a fixed contract**: skip (scratch marker) → existing series dir → searches.xml → EPG title rules (prefix) → episode-marker series → **excluded-genre signal** → `description_genre_rules` → EPG genre rules → filename keywords → queue. (The EPG `Series=` field is deliberately NOT evaluated — see the Arcadia case: the misgrouping there was bad EPG data, not an algorithm defect.)
3. **Genre root for searches-known series**: override → EPG krimi/thriller → `krimi_series_keywords` → `dok_series_keywords` → `musik_series_keywords` → pool presence (`PoolIndex`, dominant, min `pool_min_occurrences`=2) → series default. **Majority rule**: a pool majority overrides an existing dir/searches — except SerienHD (an existing SerienHD dir is never overridden). `flat_series_genres`: `dok` removed (DokHD is organized now), `musik` stays flat.
4. **No review queue**: unclassified files stay in the source dir (`TRANSFER QUEUE`). An episode marker always means "series".
5. **File names are never changed** on move.
6. **Episode markers** (classify.py): `(S\d+_E\d+)`, `(\d+_\d+)`, `(\d+ - \d+)`, `(\d{1,4})` (19xx/20xx = year, not a marker), `Folgen N-M`, ` - N. `.
7. **Genre vocabulary** in `config.yaml` harvested from the legacy script.
8. **Excluded genres are never moved**: `["filme", "unterhaltung"]`.
9. **Organize** (`run_organize`): groups loose series under `KrimiHD`, `SerienHD`, **`DokHD`** into series subdirs. Rules: existing dir → marker → searches.xml → repeated EPG title (`Title=` = series, `Info=` = episode) → repeated filename prefix before ` - ` → otherwise leave it. `.batch.log` is fully ignored.
10. **Series-dir casing is canonicalized** (`pick_canonical_spelling` + `canonicalize_plan_lines`): case/whitespace variants of the same name map to ONE directory. Existing dir/searches spelling wins, otherwise clean whitespace, then mixed case, then fewest capitals, then lexicographic. Applies to transfer and organize.
11. **`--merge-duplicates`** (`cleanup.py`) consolidates historic case-variant dirs under every `organize_dirs` root: never renames files, never overwrites (conflicts go to `<tv>/.merge_conflicts/<root>/<src-dir>/<file>`), removes siblings only when empty, dry-run by default, writes `<state>/merge_undo.txt`, `<state>/merge_report.txt`, `<state>/merge_summary.txt`. It **ABORTS** (exit 1, nothing touched) when the path resolves case-insensitively (two spellings share one `st_dev`/`st_ino` — SMB from Windows or case-insensitive `shfs`). Quarantine lives ABOVE the genre roots and is hidden because `PoolIndex` walks roots recursively and `discover_series_dirs` only skips dot-prefixed names. `only=[...]` (CLI `--merge-only`, UI field in the Duplikate tab) restricts a run to the named group(s) case-insensitively and is applied **before** the abort pre-scan, so one group can be validated in isolation.
12. **Version identity** (`version.py`): the commit hash is baked at image build time into `/app/BUILD_COMMIT` (see the `commit-info` Dockerfile stage), read via `MOV_FROM_TRANSCODED_COMMIT_FILE`, exposed as `version`/`commit` in `GET /api/status` and shown in the UI app bar as `<version> · <commit>`. The same identity heads every merge report and the CLI's first log line. Never hardcode a hash.
13. **DATA SAFETY — no move may ever lose or overwrite data** (hard requirement):
    - The move primitive is `mover.safe_move_file()` (used by `move_set`, hence by transfer, organize, apply and undo): an existing destination is **never** overwritten (`os.rename` would do so silently on Linux) — it is reported as `CONFLICT` and skipped; the destination size is verified against the source; the copy fallback writes to a `*.partial-<rand>` temp, verifies the size, re-checks the destination, and deletes the source **only after** a verified copy; on any failure the source is left untouched.
    - The merge applies the same rules: `lexists` no-clobber check before each move, size verification after, **no copy/delete fallback** (a failed rename leaves the source in place), quarantine paths are made unique (`name__N`) so a re-run cannot clobber a previously parked duplicate.
    - The merge asserts **accounting**: `entries_seen == moved + conflicts + skipped_existing + errors`, else it logs `MERGE VERIFY ERROR`, sets `verified=false` and fails the job. A size mismatch sets `verified=false` too.
    - Never "fix" a blocked move by deleting or overwriting something — investigate instead.
14. **`searches.xml` is a last-resort identity source, not the backbone** (measured 2026-09-24 against the live pool, 353 source videos):
    - With the real pool it currently decides **nothing**: real vs. empty `searches.xml` produced an identical plan (142 planned, 0 destination differences), because every series it knows already has a directory and step 2 (existing dir) wins first.
    - With an **empty pool** and the full rule vocabulary it rescues **2 of 353** files. Its only function is series *identity* (filename prefix → series name) for files that match no existing dir, carry no episode marker and match no rule. Genre routing does NOT depend on it: `_genre_root_for_series` (overrides → EPG krimi/thriller → krimi/dok/musik keyword lists → pool presence → default) also serves marker-derived series.
    - Backbone instead: `discover_series_dirs` (existing dirs), `PoolIndex` (pool majority), the rule vocabulary and the episode markers. With no series source at all, 178/353 are still planned.
    - **The EPG `Series=` field is NOT a usable replacement** (full audit 2026-09-24, 353 source records): present in **139**, but only ~40 % are plausible —
      * 58 (42 %) are **unrelated** to the recording (`Alles Klara (S01/E09)` → `Heiter bis tödlich - Akte Ex`; `Die Borger - Elowie` → `In Wahrheit`; `Insidious: Chapter 3` → `Insidious: Chapter 2`; `Erlebnis Erde: Magisches Frankreich` → `Erlebnis Erde: Das Ei`). Often it carries a **sibling series of the same strand**, i.e. the previous event in that slot.
      * 25 (18 %) merely **repeat `Title=`** and carry no series information at all.
      * 50 (36 %) are a prefix of the filename, 6 (4 %) appear inside it — only these are usable.
    - Consequence: do **not** use `Series=` as a series-identity source; it would file material into the wrong directory, which is worse than the queue. If ever used, it needs a validation rule (e.g. accept only when it also matches an existing dir/searches entry).
    - If searches disappears: expect more `TRANSFER QUEUE` entries (the safe failure mode) and watch for whole-title directory names on brand-new series (the case-variant origin).
    - **Never ship empty rule maps in a config** — `epg_genre_rules: {krimi: []}` *overrides* the built-in vocabulary with nothing. `config.windows.yaml.example` therefore omits those keys and inherits the defaults.

##### 6. Performance

- Pool lookup was the bottleneck → **token buckets** (`_names_by_token`) cut `classification` from ~76 s to ~19 s (66k pool files).
- Timing logs in the transfer log: `TRANSFER TIMING: source_scan/classification`, `POOL TIMING: build`, `ORGANIZE TIMING`, `APPLY TIMING`.
- `directory_file_index` in `find_related_files`/`move_set` caches `os.listdir` per directory (mainly helps `--apply`).
- `cleanup.py` uses `os.scandir` (cached dir attributes), not `listdir` + per-entry `stat`: over SMB with 26k entries this turned >60 s into ~10 s.

##### 7. Current config highlights (config.yaml)

```yaml
media_root: /media
active_sources: [hd720]
searches_xml: /dvbms/config/searches.xml
genres:
  dok: "DokHD"          # no longer DokHD/DokHD5 (DokHD5 obsolete)
  filme: "FilmeHD/FilmeHD7"
organize_dirs: ["KrimiHD", "SerienHD", "DokHD"]
flat_series_genres: ["musik"]          # dok removed
excluded_genres: ["filme", "unterhaltung"]
```

##### 8. CLI

```bash
python -m move_transcoded                                   # dry run (default)
python -m move_transcoded --dry-run                          # same, explicit
python -m move_transcoded --apply                            # really move files
python -m move_transcoded --undo                             # restore last apply
python -m move_transcoded --genres serien,krimi              # narrow genre scope
python -m move_transcoded --config config.windows.yaml       # alternate config
python -m move_transcoded --merge-duplicates [--dry-run|--apply]
python -m move_transcoded --merge-duplicates --merge-overrides <PATH>
```

- `--config` defaults to the repo `config.yaml`; Windows/UNC CLI use needs `config.windows.yaml` (template: `config.windows.yaml.example`, gitignored).
- `merge_overrides.txt` (next to the config, or `--merge-overrides`) pins target spellings: `<match> = <Target Name>`; right side is the resulting folder, left side matches case-insensitively against any variant.
- Exit codes propagate (`raise SystemExit(main())` in `__main__.py`).
- `.vscode/launch.json` ships four configs (container/Windows dry-run, merge dry-run, merge apply).

##### 9. Tests

```bash
python -m unittest discover -s tests -v
```

Current state: **164 tests OK** (old repo before renaming: 143).

##### 10. Status

Done: copy + package rename, Dockerfile/compose.yaml, old deploy scripts removed, README, tests, frontend build, `git init` + initial commit, GitHub repo + push, Komodo stack configured (port `10013`), config as editable volume, live CIFS `searches.xml`, local timestamps (TZ), structured config form editor in the web UI, series-dir casing canonicalization, `--merge-duplicates` with override file and case-insensitive abort guard, CLI exit codes fixed, **web-UI merge jobs** (`merge_check` / `merge_apply` in the dashboard, run inside the container).

Open:
- **Share/Samba resolution:** inside the container the case-variant dirs are **distinct** (`stat` shows three different inodes under `/media/tv/DokHD/*henomenal*`), so **Samba is the layer that resolves case-insensitively** — the CLI merge must therefore never be run from Windows/SMB (it aborts), but the in-container path works. `shfs` is NOT masking.
- Merge on the real data: the earlier SMB `--apply` produced 282 errors (self-moves) and left `merge_undo.txt` from the masked view — do **not** replay it blindly; review state before/after the next in-container run.
- Backup via FreeFileSync fails while case-variant dirs exist (case-insensitive NTFS target): clean the source first, then mirror.

### Aus `C:/repos/mov_from_transcoded/AGENTS.md (Vorgänger)`

#### Agent Instructions & Project Rules (AGENTS.md)

##### 1. Project

Python 3.10+ CLI that automates the media-pool distribution of avior-go transcodes:

- The CLI runs the whole pipeline (transfer from all `active_sources`, then loose-series grouping) in one pass; a dry run writes a reviewable move plan and `--apply` executes it.
- Scraper/.nfo integration is explicitly OUT of scope — the scraper (`C:\repos\scraper`) runs separately.

##### 2. Run

```
.venv\Scripts\python.exe -m mov_from_transcoded                          # dry run: writes moveplan.txt (transfer + organize)
.venv\Scripts\python.exe -m mov_from_transcoded --apply                  # applies moveplan.txt; disqualified (#-prefixed) lines are skipped and logged; records undo.txt
.venv\Scripts\python.exe -m mov_from_transcoded --undo                   # restores the moves recorded in undo.txt
.venv\Scripts\python.exe -m mov_from_transcoded --genres dok             # only Dokumentationen -> DokHD batch (dry run and apply); also serien, krimi, any comma combination; default: all
```

- `--apply` writes `undo.txt` (repo root, config key `undo_file`): one `<current-video>|<original-dir>` line per applied set, appended across applies. `--undo` applies that file and moves everything back (both flags are mutually exclusive).

- Dry run (default) classifies and writes `moveplan.txt` (repo root, config key `plan_file`), one `<source-video>|<destination-dir>` per line. Disqualify a move by deleting its line or prefixing it with `#`.
- `--apply` consumes that plan (no re-scan) — every move and every disqualification is logged to `log_file` (config, repo root). Exit code 1 on any ERROR (e.g. missing source).
- `--genres serien,krimi,dok` (comma-separated, default `all`) filters by genre root in both phases; `all` = full pipeline, `serien,krimi` = the two series roots. Unclassified files (`TRANSFER QUEUE`) stay in the source dir — after fixing the keyword rules in `config.yaml`, a re-run reclassifies them (no review queue).
- Config: `config.yaml` in the repo root (fixed path, CWD-independent). Tests: `python -m unittest discover -s tests -v`. Editable install: `.venv\Scripts\python.exe -m pip install -e .`.

##### 3. Architecture

`src/mov_from_transcoded/`:

- `config.py` — `Config` dataclass + `load_config()` (YAML → dataclass, unknown keys rejected).
- `series.py` — `normalize_name`, `load_searches_series` (DVBviewer `searches.xml`), `discover_series_dirs` (existing dirs under `KrimiHD`/`SerienHD`), `longest_prefix_match`.
- `classify.py` — `classify_transfer` / `classify_organize`, episode-marker regexes, `Target` dataclass.
- `mover.py` — sibling-set resolution + `move_set` (case-insensitive, same-share rename).
- `transfer.py` — `run_transfer` / `run_organize` orchestration, `apply_plan` (moves from the plan file), 2-way logging (print + log file).
- `main.py` — argparse CLI.

##### 4. Invariants (NEVER change without explicit user sign-off)

1. **Sibling set contract**: `MD_CANDIDATES`, `VIDEO_SUFFIXES`, `RELATED_SUFFIXES`, `STRIP_EXTENSIONS` in `mover.py` are VERBATIM copies from `C:\repos\avior-dedup\src\avior_dedup\searchmove\models.py`:

   ```python
   MD_CANDIDATES = [".txt", ".log", ".mp2", ".mp4", ".mkv", ".ts", ".nfo",
                    ".mp2.log", ".mpg.log", ".mkv.log", ".plot.txt",
                    "-fanart.jpg", "-poster.jpg", "-landscape.jpg", "-thumb.jpg",
                    ".mp4.INFO.log", ".mp2.INFO.log", ".ts.INFO.log", ".mkv.INFO.log"]
   ```

   `.batch.log` is NOT a sibling and stays behind — intentional.

2. **`classify_transfer` order is fixed** (consumed by `run_transfer`; `run_organize` uses `classify_organize`; `apply_plan` executes the plan): skip (scratch markers `-failed-`/module names) → existing series dir → searches.xml series → **EPG-title rules** (`title_genre_rules`, PREFIX match on the .txt `Title=` line — the legacy script's `Title=X` semantics) → **episode-marker series** (an `(Sxx_Exx)`/`(N_N)`/… marker defines a SERIES — never queue, never excluded as filme; routed to its genre root: clearly dok/krimi (keyword, EPG or pool) else SerienHD) → **EPG genre rules** (matched against the `Info=`+`Title=` metadata ONLY, NOT the plot) → **description rules** (`description_genre_rules`: only specific event phrases like `in concert`/`konzert` may classify from the plot text — a concert documentary is musik, not dok) → filename keyword rules → review queue (non-marker files without classification only). Existing series dirs ALWAYS beat searches.xml (e.g. `KrimiHD\SOKO` wins over a hypothetical `SOKO Wismar`).

3. **Genre-root decision for searches-known series without a dir**: override (`series_genre_overrides`) → EPG `krimi`/`thriller` → `krimi_series_keywords` in filename → `dok_series_keywords` in series name → `musik_series_keywords` (concerts/big bands — `hr-Bigband …` → musik) → **pool presence** (`PoolIndex`, an in-memory index of all tv video files per TOP-LEVEL genre tree — `DokHD` covers `DokHD1/2/5` etc. — built lazily once per run — where the series predominantly lives today decides, e.g. `Die Ernährungs-Docs` in DokHD; single-token names match by token-PREFIX only, containment (sub-brands like `Terra X - Zeitreise Heimat` match `zeitreise heimat`) only for multi-token names; requires ≥ `pool_min_occurrences` (2) files and NEVER picks an excluded genre — a single stray movie copy must not route a series to filme; an occurrence additionally requires an episode marker or `-` right after the series name (`Das Gold der Zaren` is NOT `Das Gold`). **Majority rule**: a pool majority in another root (strictly more occurrences than the chosen root) OVERRIDES both an existing series dir and a searches.xml decision (logged as `pool majority overrides …`), so a lone misplaced dir (e.g. `KrimiHD\GRIPS Englisch` vs 119 files in DokHD) cannot hijack routing — **except SerienHD**: an existing `SerienHD` dir is a deliberate storage choice, is never overruled and never relocated → `serien` default otherwise. Roots listed in `flat_series_genres` (`dok`, `musik`) get NO series subdir — files land flat in the batch. Short series names (≤3 chars, e.g. `WIR`) only match with an episode-style `-` separator, so `Wir in Bayern …` is NOT grouped into `WIR`.

4. **No review queue**: non-marker files without classification stay in the source dir (logged `TRANSFER QUEUE` / counted as `queued`) — never flat-move, never guess Krimi vs Serien; config keyword fixes + a re-run reclassify them. Episode-marker files are ALWAYS series (see invariant 2) and are routed, never queued.

5. **Filenames are NEVER changed on move** (user guarantee): `move_set` keeps the exact basename (`shutil.move` to `dst_dir/name`); there is no renaming, no SxxExx conversion, no normalization. Series dirs stay flat.

6. Episode markers (classify.py): `(S\d+_E\d+)`, `(\d+_\d+)`, `(\d+ - \d+)`, `(\d{1,4})` (19xx/20xx parens = year, NOT a marker), `Folgen N-M`, ` - N. ` (numbered episodes).

7. The genre-rule vocabulary in `config.yaml` (`epg_genre_rules`, `filename_keyword_rules`, `title_genre_rules`) was harvested from the legacy `Script_using_old_searchmove_cli` (user's UNRAID script) — extend it there, not in code. `title_genre_rules` match the `.txt` `Title=` line as a PREFIX; generic single words are excluded from them (covered by the whole-text `epg_genre_rules` instead).

8. **Excluded genres are NEVER moved** (`excluded_genres: ["filme", "unterhaltung"]`): feature films and Unterhaltung/Kabarett & Comedy are recognized, logged as `TRANSFER EXCLUDED`, and left in the source dir — films are processed manually after successful scraping, Unterhaltung because its classification is currently unreliable. Exclusion wins over scope (`--genres`).

##### 5. Performance note

The share (`\\192.168.178.75\media`) is slow over SMB: a full transfer dry-run over 2,367 videos takes minutes (per-file `os.listdir` in `find_related_files` + EPG `.txt` reads). Don't treat a long dry-run as a hang; scope with `--genres serien,krimi` or run in the background. If this ever becomes the bottleneck, cache `os.listdir` per source dir (avior-dedup has `_get_directory_file_index` to copy).

##### 6. Subagent routing

Subagent routing and the model mapping are defined globally in
`~/.omp/agent/AGENTS.md` and `config.yml` (`modelRoles`). No project overrides; do not
restate routing rules or model names here.
