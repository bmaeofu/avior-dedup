# add_rating-ui: Web-UI + Docker-Service für add_rating

## Kontext

`add_rating.py` ist ein CLI-Tool, das `.nfo`-Dateien validiert und Ratings/Plot aus TMDb/OMDb anreichert. Es soll als eigenständige, deploybare Web-Service/UI in einem **neuen Repo** (`add_rating-ui`) bereitgestellt werden — analog zu `movie-scraper-ui`, das den `scraper`-CLI containerisiert.

Das neue Repo folgt der bestehenden Konvention: `movie_nfo_lib` (zentrale Library) + `add_rating` (CLI) werden aus privaten Git-Repos installiert.

## Architektur

Node/TypeScript-Backend spawnt `add_rating.py` als Subprozess; React/TypeScript-Frontend verwaltet Jobs, Konfiguration und Ergebnisse. Eng an `movie-scraper-ui` angelehnt.

```
add_rating-ui/
├── compose.yaml                    # UNRAID-Deployment
├── Dockerfile                      # Node+Python, USER 99:100, umask 002
├── server/
│   ├── src/
│   │   ├── index.ts                # Entry: Env-Check, DB, Runner, Listen
│   │   ├── app.ts                  # Express/App-Setup
│   │   ├── db.ts                   # better-sqlite3: jobs, job_log
│   │   ├── runner.ts               # spawnt add_rating.py, SSE-Log
│   │   └── routes/                 # Jobs, Config, Results, SSE
│   ├── package.json, tsconfig.json
│   └── vitest.config.ts
├── client/
│   ├── src/App.tsx, main.tsx, styles.css
│   ├── src/pages/                  # JobList, Config, Results, JobDetail
│   ├── src/components/
│   ├── index.html, package.json, tsconfig.json
└── docs/superpowers/specs/
```

## Komponenten & Datenfluss

1. **ConfigPage:** Formular, das die add_rating-CLI-Flags erfasst (siehe unten). Gespeichert als Job mit `source_dir`, `flags`, `status`.
2. **JobListPage:** startet Jobs; Liste mit Status.
3. **Backend (`runner.ts`):** spawnt `add_rating.py <source_dir> <flags>`, fängt stdout/stderr zeilenweise, schreibt sie in `job_log` (SQLite) und sendet via SSE an die offene JobDetailPage.
4. **JobDetailPage:** zeigt Live-Log (SSE) und bei Abschluss die Ergebnis-Zusammenfassung.

## Kritische Designentscheidungen

### Output-Routing (gelernt aus Root-Ownership-Fehlern in dieser Session)

- **`/data`** (`/mnt/user/appdata/add_rating-ui`): globale Output-/Log-Dateien.
  - `--output-file /data/rating_output.txt`
  - `--log-file /data/addrating_log.txt`
- **`/media`** (`/mnt/user/media`, **`:rw`**): Quellverzeichnisse; `add_rating.py` schreibt `.plot.txt` **neben jede Media-Datei** in den Share (Kernverhalten).
- Media-Share wird Lese+Schreib gemountet, weil `.plot.txt` dorthin muss.

### Berechtigungen (zentral)

Weil der Container in den Media-Share schreibt, muss er als Media-Eigentümer laufen, sonst entstehen Root-Ownership-Dateien, die der Windows-Prozess nicht überschreiben kann.

- `USER 99:100` (`nobody:users`, UNRAID-Standard) im Dockerfile.
- `umask 002` → erzeugte Dateien werden `664` (gruppenbeschreibbar).

Dies übernimmt den Fix, der für `movie-scraper-ui` ausgearbeitet wurde.

### Installation im Dockerfile (GIT_TOKEN Build-Arg)

- `movie-metadata` (movie_nfo_lib) aus privatem Git-Repo installieren.
- `add_rating` aus privatem Git-Repo installieren (per pip bzw. als Paket).
- Nur zur Build-Zeit; Token landet nicht im finalen Image.

### Env-Variablen (via compose)

`TMDB_API_KEY`, `OMDB_API_KEY`, `OLLAMA_BASE_URL`, `OLLAMA_MODEL`, `DB_PATH`, `MEDIA_DIR`, `PORT`.

## CLI-Flags in der Config-UI

Formular (alle häufig genutzten add_rating-Flags):

- `--max-days`
- `--max-days-plot`
- `--nfostatus-reset`
- `--print-score`
- `--print-recognized-meta-data`
- `--use-plot-similarity`
- `--write-plot-comparison-data`
- `--enable-rescraping`
- `--low-score-threshold`
- `--year-diff-threshold`
- `--plot-min-words`
- `--no-fallback-without-year` / `--yearless-fallback` (opt-in, je nach aktuellem Stand)
- weitere Flags als Freitext-Eingabe für Erweiterbarkeit

## Deployment

`compose.yaml`:

```yaml
services:
  add-rating-ui:
    build:
      context: .
      args:
        GIT_TOKEN: ${GIT_TOKEN}
    container_name: add-rating-ui
    ports:
      - "10014:3000"
    environment:
      - TMDB_API_KEY=${TMDB_API_KEY}
      - OMDB_API_KEY=${OMDB_API_KEY}
      - OLLAMA_BASE_URL=${OLLAMA_BASE_URL}
      - OLLAMA_MODEL=${OLLAMA_MODEL}
    volumes:
      - /mnt/user/appdata/add-rating-ui:/data
      - /mnt/user/media:/media:rw
    restart: unless-stopped
```

Port **10014** (nach `move_transcoded` auf 10013).

## Fehlerbehandlung

- `add_rating.py` kann `APILimitReachedException` werfen → `sys.exit(1)`; Runner markiert Job als `failed` und liefert die Exit-Zusammenfassung.
- Pro-File-Fehler werden vom CLI geloggt, brechen den Job nicht ab.
- Fehlende Env-Keys → Backend bricht beim Start ab (wie `movie-scraper-ui`).

## Tests

- `runner.test.ts`: spawnt einen Stub-CLI, prüft Job-Status/Log-Zeilen.
- `db.test.ts`: Job-/Log-Schema.
- `app.test.ts`: Routen (Jobs anlegen/abrufen, SSE).

## Nicht-Ziele

- Kein Kopieren von add_rating-Logik in das neue Repo (importiert aus `movie_nfo_lib`/`add_rating`).
- Keine Änderung am bestehenden `add_rating`-CLI außer ggf. nötigen Flag-Anpassungen für Output-Pfade.
