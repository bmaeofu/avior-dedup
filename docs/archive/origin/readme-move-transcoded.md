> **Superseded** — verbatim copy of the origin-repo documentation (C:/repos/move_transcoded/README.md), archived
> from avior-dedup on 2026-12-20. The integrated app in THIS repository is the live
> system; this text describes the former standalone app and may lag behind.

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
