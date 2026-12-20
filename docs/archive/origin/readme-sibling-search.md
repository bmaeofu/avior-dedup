> **Superseded** — verbatim copy of the origin-repo documentation (C:/repos/sibling_search/README.md), archived
> from avior-dedup on 2026-12-20. The integrated app in THIS repository is the live
> system; this text describes the former standalone app and may lag behind.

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
