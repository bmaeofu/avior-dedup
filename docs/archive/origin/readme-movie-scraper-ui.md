> **Superseded** — verbatim copy of the origin-repo documentation (C:/repos/movie-scraper-ui/README.md), archived
> from avior-dedup on 2026-12-20. The integrated app in THIS repository is the live
> system; this text describes the former standalone app and may lag behind.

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
