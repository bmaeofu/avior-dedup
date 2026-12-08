# avior-dedup — agent instructions

> Modulbezogene Regeln aus den Ursprungs-Repositories, hier zusammengeführt.
> Die nutzerweiten Regeln unter `C:/Users/MM/.omp/agent/AGENTS.md` haben weiterhin Vorrang.

## General

- Ein Image, ein Service, eine geteilte Run-History (`run_history.sqlite`).
- Jedes Modul hat einen Router unter `/api/<modul>` und eine eigene Config unter `<config_dir>/<modul>/`.
- Hintergrundjobs laufen als CLI-Subprocess; stdout geht in die Run-History und per WebSocket ans UI.

## Add Rating

### Aus `C:/repos/add_rating-ui/AGENTS.md`

#### Agent Instructions & Project Rules (AGENTS.md)

##### 1. System & Tech Stack

- Context: Web-UI + Docker-Service, der den add_rating-Workflow (NFO-Validierung, Rating-Anreicherung aus TMDb/OMDb, Plot-Vergleich via lokale LLMs) als Subprozess ausführt und verwaltet. Die Verarbeitungslogik stammt aus dem monolithischen `add_rating.py` und wurde hier in ein aufgeteiltes Python-Paket `src/` überführt.
- Frontend: React 18 + TypeScript + Vite + react-router-dom 6.
- Backend: Node 20 + TypeScript + Express + better-sqlite3 (Jobs, Job-Logs).
- Python: `src/` (aufgeteilte add_rating-Pipeline) + `movie_metadata` aus der zentralen Library `C:/repos/movie_nfo_lib`.
- Verwandte Repos: `C:/repos/movie_nfo_lib` (zentrale Library, Importe bleiben dort), `C:/repos/add_rating` (Original-CLI, monolithisch, hier nicht kopieren), `C:/repos/movie-scraper-ui` (Referenz-UI, gleiches Muster).

##### 2. Directory Structure & Architecture

```
add_rating-ui/
├── AGENTS.md                # dieses Dokument
├── Dockerfile               # Node+Python, USER 99:100, umask 002
├── compose.yaml             # UNRAID-Deployment, Port 10014
├── src/                     # aufgeteilte add_rating-Pipeline (Python)
│   ├── cli.py               # argparse → AddRatingConfig → search_path
│   ├── config.py            # AddRatingConfig (Pydantic) + to_run_config()
│   ├── scanner.py           # search_path, Selftest, Deprecated-Helper
│   ├── processing.py        # addrating2xmlfile (Kernverarbeitung)
│   ├── rescrape.py          # start_rescraping
│   ├── ratings.py           # fetch_ratings, Rating-Ausgabe-Helfer
│   ├── plot.py              # Plot-Bewertung, score_movie, ID-Extraktion
│   ├── helpers.py           # kleine XML-/Status-Helfer
│   └── __init__.py          # Paketexporte
├── server/                  # Node/TS-Backend
│   └── src/                 # db.ts, runner.ts, app.ts, index.ts, routes/
└── client/                  # React/TS-Frontend
    └── src/                 # App.tsx, api.ts, pages/, components/, styles.css
```

###### 2.1 Datenfluss

```
Job-Start (ConfigPage) → POST /api/jobs {source_dir, flags}
  → jobRoutes baut Args: `python -m src.cli <source_dir> <source_dir>/rating_output.txt --log-file /data/addrating_log.txt [flags]` (cwd `/app`, damit das `src`-Paket als Modul auflösbar ist; Skript-Aufruf `python /app/src/cli.py` würde an den relativen Imports scheitern)
  → runner.start() spawnt Subprozess, stdout/stderr zeilenweise → job_log (SQLite) + SSE
  → JobDetailPage konsumiert /api/jobs/:id/stream live
```

Quellverzeichnisse verwaltet die ConfigPage über `/api/source-dirs`: `GET` listet gespeicherte Pfade für das Dropdown, `POST` speichert einen neuen Pfad (Konflikt = 409), `DELETE /:id` entfernt ihn. Neue Pfade müssen Container-Pfade sein (z. B. `/media/filme`).

###### 2.2 Output-Routing (kritisch)

- `rating_output.txt` (Output-Datei) wird **im Quellverzeichnis** in `/media` angelegt (`<source_dir>/rating_output.txt`, Name über UI wählbar). Grund: `/data` (appdata) ist über SMB nicht zugänglich, `/media` schon (`:rw`).
- `addrating_log.txt` (globales Log) → `/data` (containerintern); über die JobDetailPage per SSE live abrufbar.
- `.plot.txt`-Dateien werden vom Kernverhalten **neben jede Media-Datei in `/media`** geschrieben (Share ist `:rw` gemountet).
- `search_path()` akzeptiert `log_file`-Parameter; ohne ihn gilt `<source_dir>/addrating_log.txt`.

###### 2.2a Lauf wiederholen

- Die Job-Detailseite erlaubt das erneute Starten jedes nicht laufenden Jobs mit denselben Flags und demselben Quellverzeichnis.
- Ein Retry erzeugt immer einen neuen Job; der ursprüngliche Job und sein Log bleiben unverändert in der Historie.
- Die Output-Datei wird beim Retry nicht überschrieben. Die erste freie Datei im Quellverzeichnis wird verwendet:
  `rating_output.txt`, danach `rating_output_001.txt`, `rating_output_002.txt` usw.
- Während ein anderer Job läuft, lehnt das Backend den Retry mit HTTP 409 ab.
- Die NFO-Erzeugung für fehlende Medien gehört weiterhin zu `movie-scraper-ui`.

###### 2.3 Konfiguration (Pydantic)

- `AddRatingConfig` (src/config.py) ist die **einzige** CLI-Config-Ebene: Pydantic validiert Typen/Grenzen (z. B. `max_days >= 0`).
- `to_run_config()` mappt auf die Library-Dataclass `RunConfig` aus `movie_metadata.config`.
- Die Verarbeitungslogik arbeitet unverändert mit `RunConfig`.

###### 2.4 Betriebsmodi und Verarbeitungskette

Die UI startet den bestehenden Validierungs-, Rating- und Rescrape-Workflow der CLI. Das frühere `create_missing_nfo`-Verfahren gehört nicht mehr zu diesem Projekt; fehlende NFO-Dateien werden durch `movie-scraper-ui` erzeugt.

**Normalmodus:** `.nfo`-Dateien werden gegen die zugehörigen Recording-Metadaten geprüft, Ratings werden aus TMDb/OMDb ergänzt und optional wird ein Rescrape ausgelöst.

```text
src.cli.main()
  -> search_path()
    -> addrating2xmlfile()
      -> compare_nfo_with_external()  # .nfo gegen .txt/.log bewerten
      -> fetch_ratings()              # TMDb/OMDb ergänzen
      -> start_rescraping()           # optional bei niedrigem Score/Jahresdifferenz
```

Fehlende NFO-Dateien und die dafür nötige Episodenerkennung gehören zu `movie-scraper-ui`. `add_rating-ui` verarbeitet vorhandene `.nfo`-Dateien und darf diese Erzeugungslogik nicht wieder aufnehmen.

###### 2.5 Konfiguration und CLI-Vertrag

- `AddRatingConfig` in `src/config.py` ist die einzige validierende CLI-Konfiguration. Pydantic prüft Typen und Grenzen.
- `to_run_config()` bildet jedes Feld auf `movie_metadata.config.RunConfig` ab. Änderungen an Konfigurationsfeldern müssen in beiden Ebenen erfolgen.
- `RunConfig` wird genau einmal aus den CLI-Werten erstellt und danach durch die Verarbeitung gereicht. Keine globalen Konfigurationsvariablen.
- `year_diff_threshold` hat den Default `3`; `llm_candidate_min_score` hat den Default `3.0`.
- `low_score_threshold` hat den Default `12.0`, `plot_min_words` den Default `10`, `max_tokens_deep` den Default `100`.
- `max_days` und `max_days_plot` sind optional; `None` bedeutet, dass keine Altersgrenze angewendet wird.

Unterstützte Verhaltensoptionen:

| Option | Wirkung |
|---|---|
| `recursive` | Unterverzeichnisse mitscannen |
| `all_nfo_ok` | NFO-Status bei abweichendem Titel/Originaltitel als OK markieren |
| `nfostatus_reset` | NFO-Status zurücksetzen |
| `print_score` | Score ausgeben |
| `update_nfo` | Ratings, Plot und fehlende oder leere TMDb-/IMDb-UniqueIDs erneut aus TMDb/OMDb laden und ergänzen, unter Beachtung von `max_days` |
| `use_plot_similarity` | Plotvergleich in die Bewertung einbeziehen |
| `write_plot_comparison_data` | Vergleichsdaten als `<filename>.plot.txt` schreiben |
| `enable_rescraping` | Bei niedrigem Score oder zu großer Jahresdifferenz neu suchen |
| `yearless_fallback` | Fallback-Suchen ohne Jahresfilter erlauben |
| `multilevel_query` | Alte Suche über mehrere Jahresabstände verwenden; Standard ist die Einzelabfrage mit lokaler Jahresfilterung |
| `print_change_reason` | Bei `UPDATED` eine kurze NFO-Änderungsübersicht ausgeben |
| `print_recognized_meta_data` | Erkannte Jahre/Länder und ihre Quelle ausgeben |
| `remove_ratings` | Vorhandene Ratings entfernen |
| `remove_orphan_md` | Verwaiste Metadaten-Dateien entfernen |
| `clean_nfo_filenames` | Leerzeichen und führende/trailing `-` aus NFO-Dateinamen entfernen |
- In the config UI, the detailed `--enable-rescraping` help appears in a tooltip on hover or keyboard focus, keeping the options grid compact.

`remove_ratings`, `nfostatus_reset` und `remove_orphan_md` sind destruktiv und dürfen nie implizit oder standardmäßig aktiviert werden.

###### 2.6 Kandidatensuche und Fallbacks

- Die Standardsuche verwendet eine einzelne Suche ohne Jahresbindung und filtert Kandidaten lokal nach dem erkannten Jahr. `multilevel_query` aktiviert die frühere Suche über Jahres-Offsets. Das wirkt nur beim Rescrape; im UI ist die Option deshalb nur wählbar, wenn `enable_rescraping` gesetzt ist, und wird beim Abschalten von `enable_rescraping` zurückgesetzt.
- Bereits bewertete TMDb-IDs werden innerhalb eines Rescrape-Zyklus nicht erneut abgerufen oder bewertet.
- Wenn das normale Kandidatenfilter keine Treffer liefert, bewertet der entspannte Fallback rohe TMDb-Ergebnisse über den lokalen Plotvergleich. Nur Kandidaten mit `plot_llm_threshold = 0.75` werden vollständig geprüft.
- Nach erfolglosen Jahres-Offsets kann der Title-Contains-Fallback ohne Jahresfilter greifen. Er benötigt einen ausreichend langen TMDb-Plot und verwendet `low_score_threshold`.
- Kandidatenlogs enthalten den lesbaren Filmtitel, nicht nur die TMDb-ID.

###### 2.7 NFO- und Score-Persistenz

- NFO-Schreibvorgänge laufen über die vorhandenen XML-Helfer und `persist_nfo_and_refresh()`.
- Nach jedem `compare_nfo_with_external()` werden `nfo_score`, `nfo_score_type` und `year_diff` synchronisiert. `nfo_score_plot_comp` wird nicht mehr geschrieben und beim nächsten NFO-Lauf aus älteren Dateien entfernt.
- `nfo_score_type` ist `plot`, wenn ein frischer oder gültiger gecachter Plot-Ähnlichkeitswert in den Gesamtscore eingeflossen ist; bei fehlendem, übersprungenem oder fehlgeschlagenem Vergleich ist es `base`.
- Ein veraltetes `year_diff` wird entfernt, wenn kein Jahr aus den externen Metadaten bestimmbar ist.
- `<plot_sim_score>` ist der einzige persistierte Plot-Ähnlichkeitswert und dient als Cache; `<plot_sim_score_date>` steuert dessen Alter und `<plot_sim_score_model>` benennt das effektive Modell. Der Cache bleibt bei Wiederverwendung erhalten und wird bei Änderung des NFO-Plots samt Datum und Modell ungültig.
- Bereits vorhandene Cache-Scores ohne Modell-Tag bleiben unbekannt; das Modell wird erst beim nächsten tatsächlichen LLM-Vergleich eingetragen.
- `.plot.txt` wird nur bei aktivierter Option neben der Mediendatei geschrieben.
- `<ratings_updated>` bleibt erhalten und wird auf das heutige Datum gesetzt, sobald ein Rating-Eintrag durch einen TMDb/OMDb-Abruf geändert wurde (Wert, Stimmen oder `default`). Ohne tatsächliche Änderung bleibt der vorhandene Wert unverändert. Es steuert nichts. Ob abgerufen wird, entscheidet `rating_query` (fehlende oder schwache Ratings, zu kurzer Plot, `--update-nfo`); `max_days` steuert über `nfo_updated` nur, ob die Datei überhaupt bearbeitet wird. Die Zeile darf **nicht** entfernt werden.

###### 2.8 Scan-Ausschlüsse

- `ignored_dirs.yaml` kann Verzeichnisnamen oder relative Verzeichnispfade vom rekursiven Scan ausschließen.
- Die Datei wird zuerst im Quellverzeichnis, danach neben dem Python-Modul und zuletzt im aktuellen Arbeitsverzeichnis gesucht.
- Fehlende Konfiguration bedeutet: keine zusätzlichen Ausschlüsse. Fehler beim Lesen werden als Warnung ausgegeben.

###### 2.9 Metadaten-Extraktion: Land & Jahr aus Recording-Metadaten

Die Film-Metadaten (insb. **Land** und **Jahr**) stammen aus den Dateien des Recording-Service. Nur die beiden Sidecar-Dateien sind dafür relevant — die Video-/Media-Datei selbst nicht:

- `<Name>.txt` (z. B. `Bergfried.txt` zu `Bergfried.mkv`)
- `<Name>.log` (z. B. `Bergfried.log`)

**Land & Jahr kommen nur an wenigen Stellen vor:**

1. **Info-Zeile**:
   ```
   Info=(The Insider) - Spielfilm USA 1999
   ```
2. **Anfang der Description vor dem ersten `|`** (Metadaten-Segment, das die eigentliche Beschreibung abtrennt):
   ```
   Description=Historienfilm, Tschechien 2017|Martin Luther schlägt vor 500 Jahren …
   ```
   → Land `Tschechien`, Jahr `2017`.
3. **Segment nach der eigentlichen Beschreibung**, beginnend mit `|`:
   ```
   …|Großbritannien, 1998
   ```
   → **Nur verwenden, wenn die Info-Zeile nichts dazu enthält.**

**Keine Quelle für Land/Jahr:** historische Jahresangaben im Fließtext der eigentlichen Beschreibung, die **nicht** durch `|` abgetrennt sind — sie gehören zur Handlung, nicht zum Veröffentlichungsjahr. Beispiel:

```
Description=England 1554. Unter der Herrschaft der katholischen Königin Mary …
```

→ `1554` ist Handlungszeit, kein Erscheinungsjahr (auch wenn `England` darin vorkommt).

**Implementierung:** `movie_metadata.metadata.extract_txt_meta_year_and_countries` in der zentralen Library `movie_nfo_lib` (Importe bleiben dort, kein Kopieren). Änderungen an der Extraktion müssen obige Regeln beachten.

**Relevanz für die Pipeline:** Eine falsche Jahr-Extraktion (z. B. Handlungsjahr statt Erscheinungsjahr) erzeugt ein falsches `year_diff` und damit falsche Rescrape-Entscheidungen (`year_diff > year_diff_threshold`) sowie einen falschen `<year_diff>`-Wert in der `.nfo`.

###### 2.10 Rating-Updates: stabile IDs zuerst

Bei vorhandenen NFOs haben stabile IDs immer Vorrang vor einer erneuten
Titelsuche:

1. `<uniqueid type="tmdb">` direkt für den TMDb-Detailabruf verwenden.
2. `<uniqueid type="imdb">` direkt für den OMDb-/IMDb-Ratingabruf verwenden.
3. Titel-, Originaltitel-, Jahr- und Runtime-Vergleiche nur als
   Plausibilitätsprüfung bzw. Diagnose verwenden.
4. Einen Titel-/Jahr-Fallback nur ausführen, wenn die jeweilige ID fehlt.
5. Bei widersprüchlichen ID-Ergebnissen niemals automatisch einen anderen
   Film per Titelsuche auswählen; stattdessen warnen und den bestehenden
   Datensatz erhalten.

Eine NFO mit `tmdb=378413` und `imdb=tt0443755` muss genau diese beiden
Einträge für fehlende Ratings verwenden, unabhängig davon, ob Titel,
Originaltitel, Premiere-Jahr und Produktionsjahr voneinander abweichen.

##### 3. Coding Guidelines

###### 3.1 Python (src/)

- Typannotationen für Parameter und Rückgaben; `str | None` statt `Optional[str]`.
- Verarbeitungslogik NICHT duplizieren: `movie_metadata` aus `movie_nfo_lib` importieren (kein Kopieren von Library-Code).
- Neue Pydantic-Felder in `AddRatingConfig` + `to_run_config()` zusammen ergänzen.

###### 3.2 TypeScript (server/, client/)

- `Map`/`Set` nur bei dynamischen oder nicht-String-Keys (z. B. `sseClients: Map<number, fn>`); statische Lookups als `Record`.
- Keine Inline-Casts für Member-Zugriff; Typ-Guards oder benannte Typ-Konstanten verwenden.
- Keine Echtzeit-Timer in Tests; auf Signale/Events warten (`Promise.withResolvers`).

###### 3.3 Logging

- Der Runner persistiert stdout/stderr zeilenweise in `job_log`; `__STATUS__<status>`-Zeilen sind Steuersignale und dürfen nicht als Log-Text gerendert werden.
- `UPDATED: <nfo> - <Teile>` nennt zuerst Rating-Änderungen (`ADDED`/`UPDATED <name>`). Ändert sich nur die NFO-Struktur, folgt stattdessen `geänderte Tags: <...>` mit den betroffenen Elementnamen (`nfo_updated` allein wird als `nur nfo_updated` gemeldet). `--print-change-reason` gibt zusätzlich den Unified-Diff aus.
- Ein tatsächlich ausgeführter LLM-Plotvergleich schreibt `LLM plot comparison time: <seconds>` in `rating_output.txt` und `addrating_log.txt`; `.plot.txt` enthält `Time deepcompare: <seconds>`. Ein Rescrape-Refresh desselben Laufs übernimmt diese Laufzeit in den aktualisierten Bericht.

##### 4. Deployment

- `compose.yaml`: Service `add-rating-ui`, Port `10014:3000`, Volumes `/mnt/user/appdata/add-rating-ui:/data` + `/mnt/user/media:/media:rw`, Env: `TMDB_API_KEY`, `OMDB_API_KEY`, `OLLAMA_BASE_URL`, `OLLAMA_MODEL`, `OLLAMA_BASE_URL_FALLBACK`, `OLLAMA_MODEL_FALLBACK`, `OLLAMA_REASONING_EFFORT`, `OLLAMA_NUM_CTX`.
- **LLM-Modelle sind instanzabhängig:** `OLLAMA_MODEL` gilt für `ollama_instance`, `OLLAMA_MODEL_FALLBACK` optional für `fallback_ollama_instance` (ohne eigenen Wert gilt dort `OLLAMA_MODEL`). Die Auswahl macht die Library (`movie_metadata.llm.model_for_client()`). Sichtbar wird sie in der CLI (`LLM preflight OK: instance=… model=…`, `LLM-Modelle: …`) und im UI-Header (`LLM-Modelle: ollama_instance=…, fallback_ollama_instance=…` aus `GET /api/config`, Feld `llm_models`).
  Set the fallback `OLLAMA_MODEL_FALLBACK` in Komodo to the canonical tag `llama3.1:8b-instruct-q3_K_L`; the old `meta-llama-3.1-8b-instruct-q3kl:latest` tag has been removed from the fallback Ollama instance.
- **Fallback behavior:** `ensure_llm_preflight()` checks the preferred and fallback instances once at job start; the selected instance and its own configured model remain the run default. Do not probe the preferred instance before every plot comparison. A failed request may still trigger the existing request-level alternate-instance fallback.
- **`OLLAMA_NUM_CTX` (optional):** Set in the add-rating-ui Komodo environment (for example, `2048`) to apply that context length to every LLM request, including request-level fallback. The library uses Ollama's native `/api/chat` endpoint with `options.num_ctx`; without this variable, it keeps the OpenAI-compatible `/v1/chat/completions` path. Do not forward it to movie-scraper-ui unless that app should also use this setting.
- Eigene Datenbankdatei: `DB_PATH=/data/add_rating.db` (Host: `/mnt/user/appdata/add-rating-ui/add_rating.db`), also **nicht** `scraper.db` wie bei `movie-scraper-ui`. Beim Start übernimmt `index.ts` eine noch vorhandene alte `scraper.db` automatisch (samt `-wal`/`-shm`), sofern die neue Datei fehlt. Existiert die neue Datei bereits, findet keine Übernahme statt; dann den Altbestand manuell umbenennen.
- `Dockerfile`: `USER 99:100` (Media-Eigentümer, UNRAID-Standard); `index.ts` ruft `process.umask(0)` (erzeugte Dateien 666, world-writable, identisch zu movie-scraper-ui), das den `umask 002`-Wrapper aus der CMD überschreibt. Grund: Root-erzeugte Dateien im Media-Share sind für den Windows-Prozess nicht überschreibbar.
- Die Library wird aus `C:\repos\movie_nfo_lib` beziehungsweise dem privaten Git-Repository installiert. Ein Library-Tag in `movie_nfo_lib` löst den Workflow `release-library-ref-bumps.yml` aus; dieser öffnet hier einen PR, der `ARG MOVIE_NFO_LIB_REF` im `Dockerfile` auf den neuen Tag setzt (Details: `movie_nfo_lib/docs/release-bumper.md`). Manuell nachziehen nur, wenn der PR fehlt.
- Plot prompts live as editable plain-text files in `C:\repos\movie_nfo_lib\movie_metadata\prompts\*.txt`; `movie_metadata/llm_prompts.json` maps models to prompt files. Edit or paste prompt text directly in Notepad++ without JSON escaping. To deploy changes, publish a library release, update `MOVIE_NFO_LIB_REF`, and rebuild the container.
- `src/` wird per COPY in den Container gebracht (kein pip-Install).
- Versionsanzeige: Der Build-Stage erzeugt `/app/BUILD_COMMIT` (`git rev-parse --short HEAD`), das final `APP_COMMIT_FILE=/app/BUILD_COMMIT` gesetzt wird; `MOVIE_NFO_LIB_REF` wird als Env in den Container gereicht. Beide Werte liefert `GET /api/config` (`app_commit`, `movie_nfo_lib`) und der Header zeigt sie als `Version: <commit> · movie_nfo_lib <ref>`. Deshalb darf `.dockerignore` `.git` nicht ausschließen und der Build-Stage braucht `git`.
- Kein Docker-Build lokal möglich (Windows ohne Docker da); Deployment erfolgt in Komodo/UNRAID.

##### 5. Anti-Patterns

- NO Copy von add_rating/movie_nfo_lib-Logik in dieses Repo (außer der bewussten `src/`-Aufteilung von add_rating.py).
- NO globale Log-Dateien in `/media` schreiben (nur `.plot.txt` und `rating_output.txt` im Quellverzeichnis); das Log `addrating_log.txt` gehört nach `/data`.
- NO `USER root` im Container; immer `USER 99:100` + `umask 002`.
- NO Änderung an `movie_nfo_lib` über dieses Repo hinaus ohne Absprache (zentrale Library, geteilt mit add_rating/scraper).

##### 6. Interaction Model for AI Assistants

###### 6.1 Start-Pfade

- OMP für dieses Projekt starten mit: `omp` im Verzeichnis `C:/repos/add_rating-ui`.
- Python-Paket lokal testen: `python -m src.cli --help` — venv derzeit `C:/repos/add_rating/.venv` (enthält `movie_metadata`-Library). Nach Löschen von `add_rating`: eigenes venv in `add_rating-ui` anlegen und `movie-metadata` daraus installieren.
- Server-Tests: `cd server && npx vitest run`.
- Client-Build: `cd client && npm run build`.

###### 6.2 Verifikation

- Nach `src/`-Änderungen: `python -m src.cli --selftest-log-extraction --selftest-dir "Test/extraction of description"` (7/7 PASS erwartet).
- Python-Tests: `python -m pytest tests -q` (test_text_utils, test_metadata, test_score_tags; Fixtures liegen in `Test/`).
- Nach Server-Änderungen: `cd server && npm run build && npx vitest run`.
- Nach Client-Änderungen: `cd client && npm run build`.

###### 6.3 Abschluss

- Nach getaner Arbeit die Änderungen committen und nach `origin/main` pushen. Nicht auf Zuruf warten.

## Scraper

### Aus `C:/repos/movie-scraper-ui/AGENTS.md`

#### Agent Instructions — movie-scraper-ui

Projektbezogene Konventionen für Agenten, die am Movie-Scraper-UI arbeiten.
Dieses Repo enthält den **gesamten** aktiven Code (das alte Standalone-Repo
`C:/repos/scraper` ist obsolet und wird nicht mehr verändert).

##### 1. System & Tech Stack

- **Kontext:** Web-Oberfläche + Scraper, der Kodi-kompatible `.nfo`-Dateien für
  `.mkv`/`.mp4` erzeugt. Die Film-Identität wird aus den `.txt`/`.log`-Metadaten
  der Aufnahme abgeleitet, über TMDb gematcht (optional mit LLM-Plot-Vergleich)
  und als NFO geschrieben.
- **Scraper:** Python 3.10+ (`str | None`-Syntax, `dataclasses`, `argparse`),
  pydantic-typisiert, unter `scraper/scraper/`.
- **Backend:** Node.js/Express unter `server/src/` — startet den Scraper als
  Subprozess (`python -m scraper`), streamt das Live-Log per SSE und persistiert
  Läufe/Logs in SQLite (`server/src/db.ts`).
- **Frontend:** React + Vite unter `client/src/` (Seiten unter `pages/`).
- **Dependency:** `movie_metadata` aus `C:/repos/movie_nfo_lib` (eigenes
  Git-Repo, git-Tags `v1.x`). Der Scraper importiert ALLE Kandidaten-/Such-/LLM-
  und NFO-XML-Logik aus diesem Paket; dieses Repo enthält **keine duplizierte
  Geschäftslogik**.
- **Externe APIs:** TMDb (primär), OMDb (IMDb-Rating/Plot-Fallback). API-Keys
  kommen ausschließlich aus Env-Variablen (`TMDB_API_KEY` Pflicht, `OMDB_API_KEY`
  optional), nie aus dem Code.
- **LLM-Backend:** lokale Ollama-Instanz via OpenAI-kompatibler Endpoint
  (`OLLAMA_BASE_URL`, `OLLAMA_MODEL`, optional `OLLAMA_BASE_URL_FALLBACK`,
  `OLLAMA_MODEL_FALLBACK` für ein anderes Modell auf der Fallback-Instanz;
  `OLLAMA_REASONING_EFFORT=none` schaltet das Modell-Denken ab), nur bei
  `--use-plot-similarity`.
- **Weitere Env:** `DB_PATH`, `MEDIA_DIR`, `PORT`, `PYTHON_CMD`.

##### 2. Directory Structure & Architecture

###### 2.1 Layout

- `scraper/scraper/cli.py` — CLI-Einstieg: parst Args, verdrahtet `RunConfig`,
  ruft `run_create_missing_nfo_scan()` auf.
- `scraper/scraper/scan.py` — Verzeichnis-Scan-Schleife
  (`run_create_missing_nfo_scan`): rekursiv/flach, ignorierte Verzeichnisse,
  Episoden-/Non-Movie-Skip, per-Datei-Fehlerisolierung, `ScanSummary`.
- `scraper/scraper/file_processor.py` — Orchestrierung pro Video:
  `create_missing_nfo_from_mkv()` (→ NFO erzeugen) und
  `update_missing_artwork_from_nfo()` (→ vorhandene NFO um Artwork ergänzen).
- `scraper/scraper/title_candidates.py` — `build_title_candidates()`:
  Suchtitel in Prioritätsreihenfolge (siehe §4).
- `scraper/scraper/nfo_builder.py` — `populate_and_persist_nfo()`: NFO-Vorlage
  aus TMDb-Bundle befüllen (Titel, uniqueids, Ratings) und persistieren.
- `scraper/scraper/filters.py` — `ignored_dirs.yaml`, Video-Endungen,
  Positive-Selection-Genre-Filter.
- `scraper/scraper/markers.py` — `.scrapefail`-Marker (Ausschluss nach Fehlschlag).
- `scraper/scraper/models.py` — `FileStatus`-Enum und `ScanSummary` (pydantic).
- `scraper/scraper/logging_utils.py` — `emit()` (3-Wege-Logging).
- `server/src/` — Express-App + Routes (`jobRoutes`, `resultRoutes`,
  `genreRoutes`, `configRoutes`, `sourceDirRoutes`), `scraperRunner.ts`,
  `db.ts`.
- `client/src/pages/ConfigPage.tsx` — Start-Formular mit allen Scraper-Optionen.
- `movie_metadata/` (in `C:/repos/movie_nfo_lib`, NICHT hier) — Bibliothek:
  `config.py`, `text_utils.py`, `metadata.py`, `apis.py`, `llm.py`, `nfo_xml.py`,
  `candidates.py`.

###### 2.2 Pipeline

```
ConfigPage → POST /api/jobs (flags) → jobRoutes → runner.start(python -m scraper)
  → run_create_missing_nfo_scan()
    → create_missing_nfo_from_mkv()
      → extract_txt_metadata(base_path)      # ein .txt/.log-Read, angereichertes Dict
      → build_title_candidates()             # Suchtitel in Priorität (§4)
      → find_matching_candidate_single_query()   # NEUE Standard-Suche (Default)
      → (fallbacks bei --multilevel-query / --yearless-fallback)
      → fetch_tmdb_bundle() / fetch_omdb_imdb_data()
      → load_and_populate_nfo_from_template()   # inkl. Poster/Fanart-URLs (§5)
      → upsert_rating() + set_default_to_highest_votes()
      → set_tag_text(nfostatus) + update_nfo_updated_date()
      → persist_nfo_and_refresh()            # NFO schreiben
```

###### 2.3 Metadata Source Priority (NEVER CHANGED)

Für eine Videodatei `Bergfried.mkv`:

1. **`.txt`** (Aufnahme-/EPG-Daten) — höchste Priorität, primäre Quelle.
2. **`.log`** — Fallback NUR wenn kein `.txt` existiert.
3. **`.nfo`** — die zu erzeugende Datei; nie eine Metadaten-Quelle.
4. **Dateiname-Stem** — Hilfsquelle nur für Suchtitel-Kandidaten.

`extract_txt_metadata(base_path)` wird **genau einmal pro Datei** aufgerufen;
das angereicherte Dict (`title`, `year`, `description`, `info_line`,
`bracketed_text_from_infoline`, `countries`, `genre`) wird weitergegeben. Nie
`.txt`/`.log` im Workflow erneut lesen.

**Abgrenzung von Handlungsinhalten:** `txt_year` und `countries` dürfen nur aus
expliziten Aufnahme-/EPG-Metazeilen stammen (`Info=` oder eindeutig erkannte
Metazeile). Ein Jahres-/Länder-Ausdruck am Beginn der `Description=` ist nicht
automatisch eine Metazeile: `Korea, 1950: ...` beschreibt beispielsweise den
Handlungszeitraum und das Handlungsland des Films, nicht Produktionsjahr oder
Produktionsland. Solche narrativen Präfixe werden nicht als `txt_year` bzw.
`txt_country` verwendet.

Die CLI-/Web-Option `--mark-artwork-problems` setzt bei NFOs mit fehlendem,
leerem oder nicht mehr erreichbarem Poster (`imgobject.com`,
`ia.media-imdb.com`, `media-imdb.com`, `d3gtl9l2a4fn1j.cloudfront.net` — alter
TMDb-CDN) den Status:

```xml
<nfostatus>check nfo file poster tag</nfostatus>
```

Damit lassen sich diese Dateien anschließend per searchmove isolieren. NFOs mit
gültigem Poster bleiben unverändert.

Die CLI-/Web-Option `--report-artwork` prüft vorhandene NFOs ausschließlich
lesend auf fehlendes oder nicht mehr erreichbares Poster/Fanart und schreibt
pro Datei eine Zeile `ARTWORK REPORT: <status>: <pfad>`. Es werden keine Dateien
verändert.

###### 2.4 Ignorierte Verzeichnisse

- **Liste (editierbar):** `ignored_dirs.yaml` im **Appdata-Verzeichnis** —
  Container `/data` (= `dirname(DB_PATH)`, Host `/mnt/user/appdata/movie-scraper`),
  ein Eintrag pro Zeile. Verwaltet über die Web-Seite „Ignorierte Verzeichnisse"
  (`GET`/`PUT /api/ignored-dirs`, `server/src/routes/ignoredDirRoutes.ts`,
  Option `AppOptions.dataDir`).
- **Pro Lauf auswählbar:** Die `ConfigPage` bietet eine Mehrfachauswahl dieser
  Liste (Vorauswahl: alle). Die Auswahl wird als `--ignored-dirs=a,b,c` an den
  Subprozess übergeben und landet in `RunConfig.ignored_dirs`.
- **Wirkung:** `scan.py` nutzt ausschließlich `cfg.ignored_dirs`;
  `is_ignored()` prüft exakten Namen, Pfad-Präfix und Teilpfad-Segmente.
  Versteckte Verzeichnisse (`.`-Präfix) werden immer übersprungen.
- **Keine impliziten Quellen:** Eine `ignored_dirs.yaml` im Media-Baum oder im
  Scraper-CWD hat keine Wirkung mehr. Die YAML-Datei ist reiner
  Vorschlagsspeicher; was gilt, entscheidet die Lauf-Auswahl.

Die CLI-/Web-Option `--delete-scrapefail-marker` löscht vor dem Scan alle
`.scrapefail`-Marker im Quellverzeichnis (bei `--recursive` einschließlich
Unterverzeichnissen). Damit können fehlgeschlagene Dateien im selben Lauf
erneut geprüft werden. Die Option ist bewusst opt-in und löscht keine NFOs,
Videos oder Metadaten.

###### 2.5 Versions- und LLM-Anzeige im GUI-Header

Der Header zeigt zwei Zeilen aus `GET /api/config` (`server/src/routes/configRoutes.ts`,
verdrahtet in `server/src/index.ts`, dargestellt in `client/src/components/Header.tsx`):

```text
Version: <App-Commit> · movie_nfo_lib <MOVIE_NFO_LIB_REF>
LLM-Modelle: ollama_instance=<OLLAMA_MODEL>, fallback_ollama_instance=<OLLAMA_MODEL_FALLBACK|->
```

- `app_commit` stammt aus `APP_COMMIT_FILE` (im Docker-Build erzeugt),
  `movie_nfo_lib` aus `MOVIE_NFO_LIB_REF` (`ENV` im Dockerfile).
- `llm_models` wird in der Route aus `OLLAMA_MODEL` / `OLLAMA_MODEL_FALLBACK`
  gebaut; ohne Fallback-Modell gilt das Rollen-Modell, ohne Modelle `-`.
  Die Instanz-Keys sind in der Library hartcodiert (`movie_metadata.llm.CLIENTS`).
- Dieselbe Anzeige führt `add_rating-ui` — bei Änderungen an der LLM-Konfiguration
  beide Routen und beide Header mitziehen.
- Der Scraper-Lauf-Header (`scan.py`) zeigt zusätzlich `LLM-Modelle:` aus
  `movie_metadata.llm.describe_llm_models()`.

##### 3. Candidate Matching & Fallbacks

- `find_matching_candidate_single_query()` — **Standard-Suche** (Default):
  EINE no-year Query + lokale ±Jahr-Filterung.
- `find_matching_candidate_with_year_fallback()` — nur bei `--multilevel-query`
  (alte per-Jahr-Strategie): Jahr-Offsets um `txt_year` (txt_year, ±1, … bis
  `max_year_offset`), mit `evaluated_candidates`-ID-Cache gegen doppelte
  Detail-Fetches.
- `find_matching_candidate_by_title_contains_plot_fallback()` — nur bei
  `--multilevel-query` + `txt_year`; ohne Jahr redundant.
- `cfg.yearless_fallback` (CLI `--yearless-fallback`, Default OFF) aktiviert die
  Jahr-losen Fallback-Pfade (LLM-Plot-Relaxation + Title-Contains-ohne-Jahr).
  Opt-in, da Jahr-lose Suche falsch-positive Treffer liefern kann.
- TMDb-Suche ist movie-first; ohne passendes Jahr versucht
  `search_tmdb_by_title()` `/search/tv` vor dem teuren Jahr-losen Fallback.

###### 3.1 Nur-Dateiname-Modus (Dateiname als einzige Quelle) — MUSS erhalten bleiben

Wenn **keine** verwertbaren `.txt`/`.log`-Metadaten existieren
(`movie_metadata.metadata.has_recording_metadata(txt_meta)` ist `False`), greift
dieser Modus. Beispiel: `Dogma (1999).mkv` oder
`Der Duft der grünen Papaya (Mùi du du xanh) (1993).mkv`.

Als verwertbar zählen nur Felder, welche die Score-Bewertung auswertet: Jahr,
Laufzeit, Plot, Länder und die Metazeilen (`Info=` / Description-Metazeile).
`channel`, `title` und `genre` **allein** genügen nicht — ein Recorder-/Encoder-
Log (z. B. von avior-go) liefert oft nur `channel=ServusTV HD Deutschland (AC3)`;
dieser Fall MUSS in den Nur-Dateiname-Modus fallen (sonst `nfo_score=3.5 < 12`
und kein Treffer, siehe Beispiel `Dont Look Up (2021).mkv` + `.log`).

- **Suchtitel** wie in §4: Dateiname ohne Klammern/Jahr plus der Originaltitel aus
  den Klammern (`Dogma`, `Der Duft der grünen Papaya`, `Mùi du du xanh`).
- **Jahr** aus dem Dateinamen: `movie_metadata.text_utils.year_from_filename()` —
  bevorzugt das Klammerjahr (`(1993)`), sonst das letzte Jahres-Vorkommen.
- **Keine Score-Bewertung:** Ohne Vergleichsbasis (Jahr/Laufzeit/Schauspieler/Plot)
  wäre sie bedeutungslos und würde gar keinen Treffer liefern. Stattdessen gewinnt
  der **nächstliegende TMDb-Treffer** — das Jahr filtert (±`max_year_offset`), die
  Titelähnlichkeit entscheidet, bei Gleichstand die TMDb-Reihenfolge. Die Schwelle
  `low_score_threshold` gilt hier nicht.
- **`--multilevel-query` wird in diesem Modus bewusst umgangen:** Die per-Jahr-
  Strategie ist ebenso scoreabhängig und damit ohne Vergleichsdaten unbrauchbar.
- **Log:** `DATEINAME-MODUS: <pfad> - keine .txt/.log-Metadaten; …` und
  `SINGLE-QUERY: nur Dateiname … nächster TMDb-Treffer: '<Titel>' (id=…, <Jahr>) [Titelähnlichkeit x.xx]`.
- **Implementation:** Library-first — `find_matching_candidate_single_query(..., filename_only=True)`
  in `movie_nfo_lib/movie_metadata/candidates.py`; verdrahtet in
  `scraper/scraper/file_processor.py` (`create_missing_nfo_from_mkv`).

Diese Regel darf **nicht** entfernt und **nicht** in Richtung Score-Schwelle
geändert werden: Sie ist der einzige Weg, für Dateien ohne Aufnahmedaten eine NFO
zu erzeugen. Doppelt dokumentiert in `movie_nfo_lib/AGENTS.md` §5.1.
Tests: `scraper/tests/test_filename_only_mode.py`,
`movie_nfo_lib/tests/test_candidates_filename_only.py`.

##### 4. TMDb-Suchtitel-Reihenfolge (wichtig!)

Implementiert in `scraper/scraper/title_candidates.py`
(`build_title_candidates`). Feste Prioritätsreihenfolge der Basis-Suchtitel:

1. **`.txt`-Titel** (`Title=`) — Klammer-Ausdrücke und **Jahres-Suffix**
   entfernt. Beispiel: `Eine Frage der Ehre 1967` → `Eine Frage der Ehre`.
2. **Dateiname** — ebenfalls ohne Klammerausdrücke und Jahres-Suffix.
3. **Originaltitel aus Klammern** im Dateinamen oder `Title=`
   (nie ein reiner Ziffern-Ausdruck, z. B. Jahr `(1960)`).
4. **Originaltitel aus der `Info=`-Zeile** — bereits extrahiert als
   `bracketed_text_from_infoline`. Beispiel: `Info=... 2022 (Kurak Günler)` →
   Suchtitel `Kurak Günler`. Nie ein reiner Ziffern-Ausdruck.
5. **Umlaut-/Varianten** der Basis-Titel (getrennt geliefert, nur als Fallback,
   wenn die Basis-Titel keinen Treffer ergeben).

**Qualitäts-Tags:** `(1080p)`, `(HD)`, `(4K)`, `(720i)`, `(HD, ac3)` … werden vor
der Auswertung entfernt und sind **nie** ein Originaltitel — zentrale Regel in
`movie_nfo_lib/AGENTS.md` §2.3, Helfer `text_utils.strip_quality_tags()` /
`text_utils.original_title_from_brackets()`. Keine eigene Regex im Scraper.

**Begründung:** Der deutsche Sendetitel stimmt oft nicht mit dem TMDb-Eintrag
überein (Originaltitel `Burning Days` → `Kurak Günler`, Jahres-Anhang
`Eine Frage der Ehre 1967`). Die Reihenfolge prüft erst den wahrscheinlichsten
deutschen Titel und stellt den Info-Originaltitel als zusätzlichen Suchbegriff
bereit.

**Pflege-Hinweise:**
- Neue Suchtitel-Kandidaten in die bestehende Reihenfolge einordnen, nicht
  parallel daneben legen.
- Reihenfolge hier und im Docstring von `build_title_candidates` dokumentiert
  halten.
- Tests: `scraper/tests/test_title_candidates.py`.

##### 5. NFO-Inhalte (Artwork & Ratings)

###### 5.1 Artwork (Poster/Fanart)

**Neue XML-Knoten immer an der Template-Position einfügen** — niemals einfach
anhängen. Dafür `find_insert_index_by_template(root, <tag>)` verwenden; die
Reihenfolge kommt aus `nfo_template.nfo` (`get_template_tag_order()`). Für
einfache Text-Tags `set_tag_text(...)` nutzen. Details:
`C:/repos/movie_nfo_lib/AGENTS.md`.

Beim **Erzeugen einer neuen NFO** werden die TMDb-Bildpfade als Kodi-kompatible
URLs geschrieben (nur URLs, **kein** Bild-Download durch den Scraper):

- `poster_path` → `<thumb aspect="poster" preview="…/w500{poster_path}">…/original{poster_path}</thumb>`
- `backdrop_path` → `<fanart><thumb preview="…/w780{backdrop_path}">…/original{backdrop_path}</thumb></fanart>`
- Fehlende Bildpfade erzeugen keine leeren/ungültigen URLs.
- Kodi erzeugt die lokalen Artwork-Dateien beim Local-Info-Only-Scan selbst
  (Dateien wie `*-thumb.jpg` stammen von Kodi, nicht vom Scraper).

**Bestehende NFO-Dateien** werden beim normalen Scrape nicht aktualisiert. Die
Option **`--update-missing-artwork`** (Web-Checkbox „Fehlende Bildinformationen
ergänzen") ergänzt in vorhandenen NFOs Poster/Fanart: TMDb-ID aus
`<uniqueid type="tmdb">` lesen → TMDb-Details laden → fehlende Knoten setzen,
nicht erreichbare URLs ersetzen. Vorhandene **gültige** Artwork-URLs werden nie
überschrieben; ohne TMDb-ID wird übersprungen. Implementiert in
`scraper/scraper/file_processor.py` (`update_missing_artwork_from_nfo`) +
`movie_metadata/nfo_xml.py` (`update_missing_artwork_in_nfo`,
`validate_movie_artwork_root`).

**Eine Regelquelle für „Artwork in Ordnung":**
`movie_metadata.nfo_xml.movie_artwork_issues(root)` liefert die Problemliste
(`poster_missing`, `poster_dead`, `fanart_missing`, `fanart_dead`,
`legacy_artwork`; leere Liste = Poster und Fanart vorhanden **und erreichbar**).
Der Skip in `--update-missing-artwork` sowie `--report-artwork` /
`--mark-artwork-problems` nutzen ausschließlich diese Funktion — Präsenz eines
Knotens allein gilt **nicht** als gültig. Veraltete Hosts stehen in
`nfo_xml.LEGACY_ARTWORK_HOSTS`; für sie wird kein HTTP-Check ausgeführt.

**Jede Artwork-URL wird vor dem Schreiben geprüft.** `_checked_artwork_url()` macht
dafür eine HTTP-Anfrage — **auch für `image.tmdb.org`** — und verwirft alles, was
kein Bild liefert (`2xx` + `content-type: image/*`). Wirksam in
`load_and_populate_nfo_from_template` (Poster und Fanart), in
`update_missing_artwork_in_nfo` und in `validate_movie_artwork_root` (Poster- und
Fanart-Ersatz). Geprüft wird die Original-URL (`…/original/…`, landet in
`<thumb>`); die Vorschau-URL (`…/w500|w780/…`) wird aus demselben Pfad abgeleitet
und nicht separat angefragt. Kosten: 1 Anfrage pro Bild (~0,3 s), also ~0,6 s pro
neu erzeugter NFO.

**Bestandsprüfung** (Skip-Entscheidung, `--report-artwork`,
`--mark-artwork-problems`) nutzt weiterhin `_artwork_url_is_valid()`: dort gelten
`image.tmdb.org`-URLs als verlässlich (kein HTTP), weil sie beim Schreiben geprüft
wurden — sonst würde ein Report über zehntausende NFOs Stunden dauern.

**Prüfreihenfolge bei totem/fehlendem Poster:** TMDb-Poster → OMDb-Poster
(Fallback, ebenfalls geprüft) → Eintrag entfernen, wenn keine lebende Quelle
existiert.

###### 5.2 Ratings & Persistenz

- Alle NFO-Writes über `persist_nfo_and_refresh()`. NIE via
  `ET.tostring()` + `open().write()`.
- Ratings via `upsert_rating()` + `set_default_to_highest_votes()` (höchste
  Stimmenzahl gewinnt); `name="themoviedb"` und `name="imdb"`, `max="10"`.
- `<uniqueid type="tmdb" default="true">` trägt die TMDb-ID; `type="imdb"` die
  IMDb-ID.

###### 5.3 Runtime-Plausibilitäts-Check (opt-in)

Der Runtime-Check ist **opt-in** über `--use-runtime-to-validate` (Web-Checkbox
„Runtime-Plausibilitäts-Check"). Grenzen sind konfigurierbar (CLI/UI, Defaults):
- `runtime_upper_pct = 10` — Kandidat max. X% länger als Recording.
- `runtime_lower_pct_short = 30` — Minus-Toleranz ≤ 15 min.
- `runtime_lower_pct_mid = 20` — Minus-Toleranz 15–60 min.
- `runtime_lower_pct_long = 15` — Minus-Toleranz > 60 min.

##### 6. Configuration Architecture (CRITICAL)

- `RunConfig` (in `movie_metadata/config.py`) ist das einzige
  Konfigurationsobjekt, das durch die Pipeline gereicht wird.
- CLI-Args in `cli.py` mappen genau einmal auf `RunConfig`-Felder. Globale
  Konfigurationsvariablen sind VERBOTEN.
- **Neue Flags** MÜSSEN als `RunConfig`-Felder mit sinnvollem Default angelegt,
  in `cli.py` verdrahtet, in der Web-`ConfigPage` angeboten und hier
  dokumentiert werden.
- Die Web-UI sendet Optionen als `flags`-Array an `POST /api/jobs`; `jobRoutes`
  hängt sie an den Subprozess-`args`.

##### 7. Coding Guidelines

###### 7.1 Wo der Code hinkommt

- **Library-first-Prinzip (wichtig):** Ist eine Änderung sinnvoll in der
  gemeinsamen Bibliothek umsetzbar, gehört sie **dorthin** — damit **alle**
  Konsumenten profitieren. Konsumenten sind `movie-scraper-ui` UND
  `add_rating-ui` (beide importieren `movie_metadata`). Konsumenten-spezifische
  Logik (z. B. Orchestrierung, Web-UI) liegt im jeweiligen Konsumenten; geteilte
  Geschäftslogik (API-Aufrufe, NFO-XML, Matching, Rating-Fallbacks) immer in die
  Bibliothek. Beispiel: Der `imdb_id`-Fallback wurde als
  `fetch_omdb_imdb_data_with_fallback` in die Bibliothek gelegt, damit ihn beide
  UIs nutzen.
- Neue Kernlogik gehört in `movie_metadata/` (`C:/repos/movie_nfo_lib`), NICHT
  in `scraper/scraper/`. Der Scraper ist ein dünner Konsument (CLI +
  Orchestrierung).
- `movie_nfo_lib` ist ein separates Git-Repo mit Tags. Nach Library-Änderung:
  Tag bumpen, `MOVIE_NFO_LIB_REF=v1.x` in den Dockerfiles **aller betroffenen
  Konsumenten** (`movie-scraper-ui` UND `add_rating-ui`) aktualisieren, Images
  neu bauen. Die Dependency ist gepinnt — Library-Änderungen propagieren nicht
  automatisch.

###### 7.2 Logging & Output Pattern

Jede strukturierte Log-Zeile nutzt das 3-Wege-Muster (wo die File-Handles im
Scope sind), gekapselt in `logging_utils.emit()`:

```python
emit(msg, outfile, log_file)
```

Bestehende Präfixe beibehalten: `CREATE NFO:`, `CREATE NFO FAIL:`,
`CREATE NFO WARN:`, `SKIP CREATE NFO:`, `SKIP EPISODE:`, `SKIP NON-MOVIE:`,
`SKIP FAILED-EXCLUDED:`, `UPDATE ARTWORK:`, `SKIP ARTWORK:`, `ERROR`, `SUMMARY:`.

Die Summary-Zeile wird als `SUMMARY: <Zähler>` ausgegeben (`ScanSummary.formatted()`):
erst die Kern-Zähler des Laufs (`created`, `exists`, `failed`, `skipped`,
`skipped_series`, `skipped_nonmovie`, `skipped_excluded`, `scanned`), danach die
Artwork-Zähler — **nur wenn** in diesem Lauf Artwork bearbeitet wurde. `scanned`
ist die Anzahl geprüfter `.mkv`/`.mp4`; `scanned=0` erklärt einen Lauf ohne
Wirkung (z. B. Verzeichnis mit NFOs, aber ohne Videodateien). Die Ergebnisseite
der Web-UI filtert auf das Präfix `SUMMARY:`, die Zeile muss also so beginnen.
Eine vorhandene NFO ohne Artwork-Modus erzeugt `SKIP CREATE NFO: already exists:`
und zählt als `exists`.

###### 7.2.1 Artwork-Arbeit ist modusgebunden

Artwork wird **nur** bearbeitet, wenn es der Lauf verlangt — der Header weist es
pro Lauf aus (`Artwork-Validator`, `Artwork vorhandener NFOs`,
`OMDb-Poster-Fallback`, siehe `_artwork_mode_label` /
`_omdb_poster_fallback_label` in `scan.py`):

| Lauf | Neue URLs | Vorhandene NFOs | OMDb-Poster |
|---|---|---|---|
| nur Erstellen | Prüfung vor dem Schreiben | unberührt | nur bei fehlendem TMDb-Poster |
| `--report-artwork` | — | nur lesend prüfen | inaktiv |
| `--mark-artwork-problems` | — | `nfostatus` setzen | inaktiv |
| `--update-missing-artwork` | Prüfung vor dem Schreiben | prüfen/reparieren/entfernen | nur bei fehlendem TMDb-Poster |

Ohne Artwork-Option wird **keine** Artwork-Funktion aufgerufen (`movie_artwork_issues`,
`check_nfo_artwork`, `mark_artwork_problem`, `update_missing_artwork_from_nfo`);
geprüft wird dann ausschließlich beim Schreiben einer neuen URL
(`_checked_artwork_url` in der Library).


###### 7.3 Error Handling

- `APILimitReachedException` auf Scan-Schleifen-Ebene → Summary drucken und
  `sys.exit(1)`.
- Per-Datei-Exceptions werden gefangen, geloggt und als `failed` gezählt; nie
  den ganzen Lauf crashen lassen. Nie `except:` ohne Exception-Typ.

###### 7.4 File Path Construction

- Immer `base_path = os.path.splitext(path)[0]`, dann Suffixe anhängen. NIE
  `path.replace('.nfo', '.txt')` — bricht bei zusammengesetzten Endungen wie
  `.mkv.log`.
- Server-seitig: Output-Datei relativ zum Quellverzeichnis mit
  `path.posix.join(source_dir, output_file)` (Linux/Posix im Docker).

###### 7.5 Type Safety

- Alle Parameter und Rückgaben annotieren; `str | None` über `Optional[str]`;
  bare `Any` vermeiden.

##### 8. Anti-Patterns & Prohibited Paths

- **NO Duplicated Logic:** nie eine Funktion aus `movie_metadata/` in
  `scraper/scraper/` kopieren — die Bibliothek stattdessen erweitern.
- **NO Bypassing RunConfig:** nie Globals aus CLI-Args setzen; durch `RunConfig`.
- **NO Skipping Preflight:** `ensure_llm_preflight(DEEPMODEL, …)` MUSS laufen,
  bevor Dateien verarbeitet werden, wenn `--use-plot-similarity` gesetzt ist.
- The preflight-selected instance and its model stay pinned for the CLI process/run; do not re-probe `PREFERRED` on each LLM request. An actual failed request may still use the existing alternate-instance fallback.
- **NO Metadata Source Priority Violation:** `.txt` primär → `.log` Fallback →
  Dateiname nur für Suchtitel.
- **NO Duplicate Metadata Reads:** `extract_txt_metadata()` genau einmal pro
  Datei; das angereicherte Dict weitergeben.
- **NO Duplicate TMDb Searches:** `evaluated_candidates`-ID-Cache im
  Jahr-Fallback-Matcher respektieren.
- **NO Hardcoded Paths:** `source_dir`/`output_file` kommen aus CLI/API;
  `.vscode/launch.json`-Debug-Config ist die einzige Ausnahme.
- **NO Artwork-Overwrite:** vorhandene Poster/Fanart-URLs in NFOs nie
  überschreiben; nur fehlende ergänzen.

##### 9. Interaction Model for AI Assistants

- **Analysis first:** vor dem Editieren die ganze Funktion und die Aufrufer
  lesen. Bei Library-Änderungen Aufrufer in `C:/repos/movie-scraper-ui` UND
  `C:/repos/add_rating-ui` prüfen, da beide `movie_metadata` konsumieren.
- **Library-first:** bevor du Logik in einen Konsumenten duplizierst, prüfe, ob
  sie verallgemeinerbar in die Bibliothek gehört (alle Konsumenten profitieren,
  kein Duplikat).
- **Minimal invasive:** lieber einen Parameter mit sinnvollem Default ergänzen
  als Signaturen umschreiben. Neue konfigurierbare Funktionen:
  ```python
  def new_function(..., cfg: RunConfig | None = None):
      cfg = cfg or RunConfig()
  ```
- **Test after edit:** Python: `python -m py_compile scraper/scraper/*.py` und
  die Tests in `scraper/tests/`; Client: `npm run build -w client`. Nach
  `.txt`/`.log`-Extraktions-Änderungen gegen `Test/tobescraped/` prüfen.
- **Frontend/Server:** neue Scraper-Optionen in `ConfigPage.tsx` und
  `cli.py`/`RunConfig` konsistent ergänzen.
- **Library-Release:** Änderungen an `movie_metadata` im Library-Repo committen,
  Tag `v1.x` setzen, `MOVIE_NFO_LIB_REF` im `Dockerfile` anheben.

### Aus `C:/repos/scraper/AGENTS.md (historischer Vorgänger)`

#### Agent Instructions & Project Rules (AGENTS.md)

##### 1. System & Tech Stack

- **Context:** Standalone CLI that creates missing Kodi-compatible `.nfo` files for `.mkv`/`.mp4` video files without a sibling `.nfo`. It derives the movie identity from the recording service's `.txt`/`.log` metadata, finds the matching TMDb entry (with optional LLM plot-similarity scoring), and writes the NFO from the shared template.
- **Language:** Python 3.10+ (`str | None` union syntax, `dataclasses`, `argparse`).
- **Package Manager:** pip with a local `.venv` (Windows: `.venv/Scripts/python.exe`).
- **Dependency:** `movie-metadata @ git+file:///C:/repos/movie_nfo_lib@v1.0.0` (pinned to the git tag `v1.0.0`). The scraper imports ALL logic from this package; it contains no duplicated business logic.
- **External APIs:** TMDb (primary metadata source), OMDb (IMDb rating/plot fallback). API keys are hardcoded in `movie_metadata/config.py`.
- **LLM Backend:** Two local Ollama instances via OpenAI-compatible endpoints (preferred `"mmdg"`, fallback `"unraid"`, model `DEEPMODEL`). Only used when `--use-plot-similarity` is set.

##### 2. Directory Structure & Architecture

###### 2.1 Layout

- `src/scraper/main.py` — CLI entry point. Parses args, builds `RunConfig`, calls `run_create_missing_nfo_scan()`.
- `src/scraper/workflow.py` — the entire workflow:
  - `create_missing_nfo_from_mkv(mkv_path, outfile, log_file, cfg)` — one video file → one NFO. Returns `'created' | 'exists' | 'skipped' | 'failed'`.
  - `run_create_missing_nfo_scan(source_dir, output_file, cfg, outfile, log_file)` — directory scan loop with ignored-dir handling, episode skipping, per-file error isolation, and a summary dict of counters.
  - `_load_ignored_dirs()` / `_is_ignored()` — `ignored_dirs.yaml` handling.
- `src/scraper/__main__.py` — enables `python -m scraper`.
- `Test/tobescraped/` — fixture directory with `.mkv`, `.txt`, `.log`, and generated `.nfo` files, plus `nfo_target_content/` for comparison.
- `movie_metadata/` (in `C:/repos/movie_nfo_lib`, NOT in this repo) — shared library: `config.py`, `text_utils.py`, `metadata.py`, `apis.py`, `llm.py`, `nfo_xml.py`, `candidates.py`.

###### 2.2 Pipeline

```
main() → run_create_missing_nfo_scan()
  → create_missing_nfo_from_mkv()
    → extract_txt_metadata(base_path)          # single .txt/.log read, enriched dict
    → build title candidates (filename, bracketed text, txt title)
    → find_matching_candidate_single_query()        # NEUE Standard-Suche (Default): EIN no-year Query + lokale ±Jahr-Filterung
    → find_matching_candidate_with_year_fallback()   # nur bei --multilevel-query (alte per-Jahr-Strategie)
    → find_matching_candidate_by_title_contains_plot_fallback()  # nur bei --multilevel-query + txt_year; ohne Jahr redundant
    → fetch_tmdb_movie_bundle() / fetch_omdb_imdb_data()
    → load_and_populate_nfo_from_template()    # build NFO XML from template
    → upsert_rating() + set_default_to_highest_votes()  # themoviedb + imdb ratings
    → set_tag_text(root, "nfostatus", "created") + update_nfo_updated_date()
    → persist_nfo_and_refresh()                # write to disk
```

###### 2.3 Metadata Source Priority (NEVER CHANGED)

For a video file `Bergfried.mkv`:
- Recording service `.txt` file: `Bergfried.txt`
- Recording service `.log` file: `Bergfried.log`

Priority order:
1. **`.txt`** (recording service / EPG data) — highest priority, primary metadata source.
2. **`.log`** — fallback ONLY if no `.txt` exists.
3. **`.nfo`** — the file being created; never a metadata source.
4. **Filename stem** — auxiliary source for title candidates only.

`extract_txt_metadata(base_path)` is called exactly once per file and its enriched return dict (`year`, `description`, `title`, `bracketed_text_from_infoline`, `countries`, `genre`, `info_line`) is reused. Never re-read `.txt`/`.log` inside the workflow.

###### 2.4 Candidate Matching & Fallbacks

- `find_matching_candidate_with_year_fallback()` (in `movie_metadata/candidates.py`): year-offset strategy around `txt_year` (txt_year, ±1, ±2, ..., up to `max_year_offset`), with an `evaluated_candidates` ID cache to prevent duplicate detail fetches.
- TMDb search is movie-first. When movie results do not contain the requested year, `search_tmdb_by_title()` tries `/search/tv` before the expensive year-less title fallback. TV candidates are normalized through `/tv/{id}` and scored with the same NFO comparison path.
- Relaxed fallback inside that function: if title-similarity filtering removes ALL candidates, raw TMDb results are re-evaluated via LLM plot similarity (`plot_llm_threshold = 0.75`), then `compare_nfo_with_external()`.
- `find_matching_candidate_by_title_contains_plot_fallback()`: after all year offsets and the TV fallback fail, searches without a year filter and evaluates candidates whose title contains the search title (or vice versa), requiring a sufficiently long TMDb plot (`>= plot_min_words`), accepting at `low_score_threshold`.
- `cfg.yearless_fallback` (CLI `--yearless-fallback`, default OFF) enables BOTH year-less fallback paths: the relaxed LLM fallback and the title-contains-without-year search. This is the intended opt-in, since the year-less search can produce false positives.

###### 2.4a Positive-Selection Genre Filter (central library)

- The positive-selection keywords live in `movie_metadata/metadata.py` (`DEFAULT_MOVIE_GENRES`), the single source of truth shared by the Scraper and add_missing_md. A keyword MUST appear in the metadata line (`Info=` of `.txt`, or the log meta line) for a file to be processed.
- `load_movie_genres(source_dir)` returns the defaults, or a `movie_genres.yaml` override from `<source_dir>/` then `./` when present.
- A file whose metadata line exists but contains none of these keywords is skipped with `SKIP NON-MOVIE:` and counted under `skipped_nonmovie`.
- A keyword also matches its genre root (minus a trailing `-film`/`film`), so `Abenteuerfilm` matches a line reading `Abenteuer`.
- When no metadata line is available, the file is processed (positive selection cannot apply).
- When an override YAML exists but fails to parse, the filter is disabled (returns None).

###### 2.5 Configuration Architecture (CRITICAL)

- `RunConfig` (in `movie_metadata/config.py`) is the single configuration object threaded through the pipeline.
- CLI args in `main.py` map into `RunConfig` fields exactly once. Global configuration variables are FORBIDDEN.
- New flags MUST be added as `RunConfig` fields with sensible defaults, wired in `main.py`, and documented here.

##### 3. Coding Guidelines

###### 3.1 Where Code Goes

- New logic belongs in `movie_metadata/` (`C:/repos/movie_nfo_lib`), NOT in `src/scraper/`. The scraper is a thin consumer: `main.py` (CLI) + `workflow.py` (orchestration).
- `movie_nfo_lib` is a separate git repo with tags (currently `v1.0.0`). After changing the library, reinstall it in this venv, e.g. `C:/repos/scraper/.venv/Scripts/pip.exe install "movie-metadata @ git+file:///C:/repos/movie_nfo_lib@v1.0.0"` (or bump the tag). The scraper's dependency is pinned, so library changes do NOT propagate automatically.

###### 3.2 Logging & Output Pattern

Every structured output line uses the 3-way pattern (where file handles are in scope):

```python
print(msg)
outfile.write(msg + "\n")
log_file.write(msg + "\n")
```

###### 3.3 Error Handling

- `APILimitReachedException` at the scan-loop top level → print summary of counters and `sys.exit(1)`.
- Per-file exceptions are caught, logged, and counted as `failed`; never crash the whole run.
- Never use bare `except:`.

###### 3.4 XML Persistence (NFO Files)

- All NFO writes go through `persist_nfo_and_refresh()`. NEVER write via `ET.tostring()` + `open().write()`.
- Use `upsert_rating()` for rating nodes and `set_default_to_highest_votes()` for the default-rating choice (highest vote count wins).
- Ratings are inserted as `name="themoviedb"` and `name="imdb"` (Kodi conventions); `max="10"`.
- `<uniqueid type="tmdb" default="true">` carries the TMDb id; `type="imdb"` carries the IMDb id when known.
- `nfostatus` is set to `"created"` and `nfo_updated` to today's date.

###### 3.5 File Path Construction

- Always `base_path = os.path.splitext(path)[0]` then append suffixes. NEVER `path.replace('.nfo', '.txt')` — breaks with compound extensions like `.mkv.log`.

###### 3.6 Type Safety

- Annotate all parameters and return types; `str | None` over `Optional[str]`; avoid bare `Any`.

##### 4. Anti-Patterns & Prohibited Paths

- **NO Duplicated Logic:** never copy a function from `movie_metadata/` into `src/scraper/`. Fix or extend the library instead.
- **NO Bypassing RunConfig:** never set globals from CLI args; route through `RunConfig`.
- **NO Skipping the Preflight:** `ensure_llm_preflight(DEEPMODEL, timeout=LLM_TIMEOUT)` MUST run before any file processing when `--use-plot-similarity` is set.
- **NO Metadata Source Priority Violation:** `.txt` primary → `.log` fallback → filename for title candidates only.
- **NO Duplicate Metadata Reads:** `extract_txt_metadata()` is called once per file; its enriched dict is passed on.
- **NO Duplicate TMDb Searches:** respect the `evaluated_candidates` ID cache in the year-fallback matcher.
- **NO Hardcoded Paths:** `source_dir`/`output_file` come from CLI args. The `.vscode/launch.json` debug config is the only exception.
- **NO Modifying `add_rating_main`:** `C:/repos/add_rating_main/` is a frozen legacy snapshot used only for comparison/verification of extraction behavior. It is NOT a live codebase.

##### 5. Interaction Model for AI Assistants

- **Analysis first:** read the full body of a function and check callers before editing. For library changes, check callers in BOTH `C:/repos/scraper` and `C:/repos/add_rating` since both consume `movie_metadata`.
- **Minimal invasive:** prefer adding a parameter with a sensible default over rewriting signatures. New configurable functions use the pattern:
  ```python
  def new_function(..., cfg: RunConfig | None = None):
      cfg = cfg or RunConfig()
  ```
- **Test after edit:** run `C:/repos/scraper/.venv/Scripts/python.exe -c "import ast; ast.parse(open('src/scraper/workflow.py', encoding='utf-8').read())"` (or the full module import) to catch syntax errors immediately. After touching `.txt`/`.log` extraction logic in `movie_metadata`, verify against the sample files in `Test/tobescraped/`.
- **Log consistency:** match the existing message prefixes (`CREATE NFO:`, `CREATE NFO FAIL:`, `CREATE NFO WARN:`, `SKIP CREATE NFO:`, `SKIP EPISODE:`, `SKIP NON-MOVIE:`, `ERROR`, `SUMMARY:`), always 3-way output.
- **API limits:** any new API call that can hit a rate limit must raise `APILimitReachedException`; the scan loop handles it with a summary + exit.
- **Debug config:** the primary launch config targets `\\UMS\media\tv\tobescraped` with `--skip-series --use-plot-similarity --low-score-threshold=12`. That network share is only reachable on the user's machine; in other environments use `Test/tobescraped/` as the source dir.

## Move Transcoded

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

## Search & Move

### Aus `C:/repos/sibling_search/AGENTS.md (begleitendes Read-only-Tool)`

#### Agent Instructions — sibling_search

##### 0. UNRAID — never work on an array disk directly
NEVER read/write/move/rename/delete under `/mnt/disk1`, `/mnt/disk2`, ...
Always use user shares (`/mnt/user/...`, `/media` in the container). This app
mounts `/mnt/user/media` READ-ONLY at `/media`.

##### 1. Language
All responses, documentation, comments and commit messages in English.

##### 2. Verbatim sibling tables
`MD_CANDIDATES`, `VIDEO_SUFFIXES`, `RELATED_SUFFIXES`, `STRIP_EXTENSIONS` in
`src/sibling_search/models.py` are verbatim from
`avior-dedup/src/avior_dedup/searchmove/models.py`. Never edit them; stem
equality must be byte-identical with the tool that produced the logs.

##### 3. Read-only contract
This tool NEVER writes to the pool. Only `/state` (results, uploads) and
nothing else. No move/copy/delete features — phase 2 needs explicit approval.

##### 4. Tests
`python -m unittest discover -s tests -v` — must pass before every commit.

## Shared library (movie_nfo_lib)

### Aus `C:/repos/movie_nfo_lib/AGENTS.md`

#### Agent Instructions & Project Rules (movie_nfo_lib)

##### 1. Rolle

- Zentrale Python-Library (`movie_metadata`), geteilt zwischen den Konsumenten `add_rating-ui`, `add_rating`, `movie-scraper-ui` und weiteren.
- Install in applications via `pip install movie-metadata @ git+https://…@<tag>` (privates Git-Repo, Build-Arg `GIT_TOKEN`).
- Releases: Ein Tag `vX.Y.Z` löst `.github/workflows/release-library-ref-bumps.yml` aus, das in den Consumer-Repos `ARG MOVIE_NFO_LIB_REF` per PR aktualisiert. Ablauf, Credentials und das Hinzufügen weiterer Consumer stehen in `docs/release-bumper.md`.
- Importe aus dieser Library bleiben hier; Konsumenten kopieren keinen Library-Code. Verhaltens-Änderungen wirken auf ALLE Konsumenten und müssen mit dem Besitzer abgestimmt werden.
- Module: `config.py` (RunConfig), `text_utils.py`, `metadata.py`, `apis.py`, `llm.py`, `nfo_xml.py`, `candidates.py`. `nfo_template.nfo` als Paket-Daten für die NFO-Erstellung.

##### 2. Metadaten-Extraktion: Land & Jahr

###### 2.1 Quellen-Priorität (KRITISCH — NIE ÄNDERN)

Der Recording-Service erzeugt `.txt` und `.log`; **nur diese beiden** liefern Land-/Jahr-Metadaten. Zu `Bergfried.mkv` gehören `Bergfried.txt` und `Bergfried.log`.

Priorität (country, year):
1. **`.txt`** (Recording-Service / EPG) – höchste Priorität.
2. **`.log`** – Fallback NUR wenn kein `.txt` existiert.
3. **`.nfo`** – das zu prüfende Ziel, KEINE primäre Metadatenquelle.
4. **Dateiname (Stem)** – nur als Zusatz für Titel-Kandidaten.

Extrahiert in `movie_metadata/metadata.py`: `extract_txt_meta_year_and_countries(...)` (.txt), `_extract_log_metadata(...)` (.log). Code, der Land/Jahr aus `.nfo` oder Dateiname zieht, obwohl `.txt` existiert und parsebar ist, ist ein Bug.

###### 2.2 Extraktion aus `.txt` (KRITISCH — HARTE REGELN)

Land & Jahr stehen nur an wenigen Stellen:

**Regel 1 – Info-Zeile (höchste Priorität):**
```
Info=(The Insider) - Spielfilm USA 1999
```
→ country `USA`, year `1999`.

**Regel 2 – Description-Anfang vor dem ersten `|` (sekundär):**
```
Description=Historienfilm, Tschechien 2017|Martin Luther schlägt vor 500 Jahren …
```
→ aus dem Segment VOR dem ersten `|`: country `Tschechien`, year `2017`.

**Regel 3 – Trailing-Metadaten nach dem Plot, `|`-getrennt (tertiär, NUR wenn Info-Zeile nichts enthält):**
```
…|Großbritannien, 1998
```
→ Nur wenn `Info=` kein Land/Jahr enthält.

**Regel 4 – „England 1554." am Description-Anfang ist KEINE Quelle:**
Historisches Setting, das wie Land+Jahr aussieht, aber NICHT per `|` vom Plot getrennt ist, gehört zur Handlung, nicht zu den Metadaten:
```
Description=England 1554. Unter der Herrschaft der katholischen Königin Mary …
```
→ `England 1554.` ist narrativer Kontext, nicht extrahierbar. Das `|` ist das kritische Trenn-Signal zwischen Metadaten und Plot.

**Zusammenfassung der `|`-Regeln für `Description`:**
- Text vor dem ersten `|` → Metadaten-Zone (Genre, Land, Jahr).
- Text zwischen `|` → Plot.
- Text nach dem letzten Plot-`|` → kann Trailing-Metadaten (Land, Jahr) enthalten – nur tertiär.
- Text am Anfang OHNE `|` vor narrativem Inhalt → Plot, keine Metadaten.

###### 2.3 Qualitäts-Tags im Dateinamen (ZENTRAL — gilt für alle Konsumenten)

Record-/Encoder-Klammern wie `(SD)`, `(HD)`, `(UHD)`, `(4K)`, `(1080p)`, `(720i)`
und Varianten mit Zusatz (`(HD, ac3)`, `(1080p, deu)`, `(720p, 5.1)`) sind **keine**
Titelbestandteile. Sie dürfen weder Suchtitel noch „Originaltitel" werden.

- Regex (nur zentral hier ändern; Änderungen wirken auf alle Konsumenten und
  brauchen deren Extraktionstests):
  `QUALITY_TAG_RE = re.compile(r"\s*\((?:sd|hd|uhd|4k|\d{3,4}[pi])(?:\s*,\s*[a-z0-9. ]+)?\)\s*$", re.IGNORECASE)`
- Helfer in `text_utils.py`: `strip_quality_tags(name)` (entfernt abschließende
  Tags, auch mehrere hintereinander), `is_quality_tag(value)` (prüft einen
  Klammerinhalt), `original_title_from_brackets(text)` (erster Klammerausdruck,
  der **kein** Jahr und **kein** Qualitäts-Tag ist).
- Anzuwenden vor jeder Titelerkennung: `build_title_candidates()` im Scraper,
  `bracketed_text` in `llm.py`, `rescrape.py` in `add_rating-ui`.
- Tests: `tests/test_quality_tags.py`.

NIE in einem Konsumenten eine eigene Kopie dieser Regex anlegen — die Regel gilt
generell und gehört ausschließlich hierher.

##### 3. LLM-Client-Architektur (movie_metadata/llm.py)

- `CLIENTS`-Dict mappt Instanz-Keys auf `{"base_url", "api_key", "client", "model"}`; beide Keys sind
  OpenAI-kompatible Clients auf Ollama (`api_key` wörtlich `"ollama"`):
  `"ollama_instance"` (`OLLAMA_BASE_URL`) und `"fallback_ollama_instance"` (`OLLAMA_BASE_URL_FALLBACK`).
- `PREFERRED = "ollama_instance"`, `FALLBACK = "fallback_ollama_instance"`. Diese Keys sind hartcodiert — NIE umbenennen.
- **Instanzabhängige Modelle:** jede Instanz kann ein eigenes Modell hosten —
  `"model"` = `OLLAMA_MODEL` bzw. `OLLAMA_MODEL_FALLBACK`. `model_for_client(client_key, requested)`
  liefert das Instanzmodell, sonst das angeforderte Rollen-Modell (bisheriges Verhalten).
  Auflösung passiert an **allen** Entscheidungsstellen: `is_instance_available()` (Probe prüft
  das Instanzmodell), `run_llm()` (create-Call und Rückgabe), `_llm_call_with_client_fallback()`
  (Alternativ-Instanz bekommt ihr eigenes Modell) und `_smart_compare_cache_key()`
  (Antwort kann je Instanz abweichen). `describe_llm_models()` liefert `Instanz=Modell` für Logs.
- Modelle: `DEEPMODEL` (env `OLLAMA_MODEL`) ist das angeforderte Rollen-Modell; `FASTMODEL` ist `None`
  (kein Fast-LLM-Call — der „FAST CHECK" in `smart_compare` ist nur eine Textlängenprüfung).
- `get_client_for_call()` lazily selects the process's run client once; it does not re-probe or switch back to `PREFERRED` before each LLM request. `ensure_llm_preflight()` selects once before processing and is idempotent for that run/model. A failed LLM request may still trigger the existing one-call alternate-instance fallback.
- **Model-specific plot prompts:** `movie_metadata/llm_prompts.json` owns `default_prompt`, model-to-prompt assignments, and prompt-file references (`prompt_files`). Prompt text lives in UTF-8 plain-text files under `movie_metadata/prompts/*.txt`; edit or paste it directly in a text editor without JSON escaping. The Q5 and Q3 model mappings use `llama3_q5` and `llama31_q3`.
  `default_prompt` may be absent or empty; in that case every effective model on both instances must match an exact or prefix mapping. An unmapped model raises `PromptConfigurationError` during preflight (or before comparison for direct callers); never substitute another model's prompt or convert this configuration error to a zero score.
  `smart_compare()` resolves the prompt from the model passed to each actual request, including request-level fallback. `pyproject.toml` packages the JSON and text files, and `_smart_compare_cache_key()` hashes the configured prompt contents. Regression tests live in `tests/test_llm_instance_models.py`.
- `ensure_llm_preflight()` validates prompt mappings for both possible instance models before processing, and must run before processing when plot comparison is enabled. Never bypass it.
- `LLM_TIMEOUT` (env `ADD_RATING_LLM_TIMEOUT`, Default `2.0`), `DEBUG_LLM_SELECTION` (env `ADD_RATING_DEBUG_LLM=1`).
- `LLM_REASONING_EFFORT` (env `OLLAMA_REASONING_EFFORT`): steuert das Modell-Denken über die
  OpenAI-kompatible Schnittstelle. `none` schaltet Reasoning ab — bei Thinking-Modellen
  (gemma4-it-qat) wirkt es wie Ollamas natives `think: false` (messbar 506 → 7 Completion-Tokens,
  13,9 s → 0,3 s), Nicht-Thinking-Modelle (llama3:8b-instruct) akzeptieren `none` ebenfalls.
  Werte `minimal|low|medium|high` lehnen Nicht-Thinking-Modelle mit HTTP 400 ab; deshalb wird nur
  dieser Satz zugelassen (unbekannte Werte werden mit `WARN … ignoriert`) und beim Fehler
  „does not support thinking" der Parameter automatisch global abgeschaltet und der Aufruf einmal
  ohne ihn wiederholt (`_REASONING_EFFORT_SUPPORTED`). Achtung: Reasoning **abschalten senkt die
  Treffsicherheit** bei Thinking-Modellen (gemma4:e4b: 0,9 → 0,5 auf einem passenden Paar) — für den
  Plot-Vergleich ist ein Instruct-Modell ohne Thinking die bessere Wahl.
- Optional `OLLAMA_NUM_CTX` must be a positive integer. When set, `run_llm()` calls Ollama's native `/api/chat` endpoint and sets `options.num_ctx` on preferred and request-level fallback calls; when unset, the existing OpenAI-compatible `/v1/chat/completions` path remains. In native mode, `OLLAMA_REASONING_EFFORT` maps to Ollama's `think` field (`none` → `false`, otherwise the configured effort string).
- `.plot.txt`-Berichte kennzeichnen gecachte NFO-Scores ohne Modellprovenienz als `Using plot similarity score stored in .nfo file from previous comparison`; vorhandenes `<plot_sim_score_model>` erscheint als `Used Model` im Header.
- Ein Rescrape-Refresh mit Provenienz aus einem früheren Vergleich desselben Laufs meldet `Reusing plot similarity score from an earlier comparison in this run` samt Modell und `Time deepcompare`; LLM-Zeiten erscheinen als `LLM plot comparison time: <seconds>` in `rating_output`/Log und als `Time deepcompare: <seconds>` in `.plot.txt`. Bei geändertem Plot muss der NFO-Cache verworfen werden. `print_score=False` unterdrückt nur Statusmeldungen, nicht den Bericht.
- Every LLM request log and `LLM instance used:` line includes the configured Ollama base URL for the selected instance; `.plot.txt` headers include `Used URL`. URL credentials, query strings, and fragments are omitted from logs.
- Globale mutable Caches (`UNAVAILABLE_MODELS_BY_CLIENT`, `VERIFIED_MODELS_BY_CLIENT`, `SMART_COMPARE_CACHE`, `active_client_key`) sind per `threading.RLock` geschützt. NIE neuen globalen mutable State ohne Lock anlegen.

###### 3.1 Automatische Token-Erhöhung (NIE entfernen)

`run_llm_with_retries()` ist der Pflicht-Wrapper um `run_llm()`: bei abgeschnittener
Antwort (`finish_reason == "length"`) wird das Budget **schrittweise** um `step`
(Default 100) erhöht und erneut versucht, bis die Antwort vollständig ist oder die
Eskalationsgrenze `max_tokens_cap` erreicht **und einmal verwendet** wurde. Der
Wrapper schreibt das gewachsene Budget nach `cfg.max_tokens_deep` zurück, damit
folgende Aufrufe davon profitieren.

- Regeln: das Wachstum darf **nicht** auf `tokens_used` basieren — das ist
  `usage.total_tokens` und enthält die Prompt-Tokens; bei langen Prompts (NFO + TXT)
  sprang die alte 2/3-Heuristik sofort auf den Cap, und der Retry entfiel komplett
  (Ergebnis: ein einziger Call, abgeschnittene Antwort).
- Die Grenze muss **über** dem Startbudget liegen: `smart_compare()` setzt
  `max_tokens_cap = max(1000, 2 * max_tokens_deep)`. Bei `cap <= start` gibt es
  keinen Retry (`smart_compare` historisch: Start 1500, Cap 1000 → ein Call, kein Retry).
- Tests: `tests/test_llm_retries.py` (schrittweises Wachstum, Cap wird genau einmal
  genutzt, langer Prompt springt nicht mehr auf den Cap, Rückwirkung auf
  `cfg.max_tokens_deep`, `cap > start` für Start 100 und 1500).

##### 4. Caching (NICHT UMGEHEN)

- `SMART_COMPARE_CACHE`: dedupliziert identische `smart_compare()`-Aufrufe (strikter Identitäts-Key). Aufrufer MÜSSEN `smart_compare_cached()` nutzen, nie roh `smart_compare()`.
- `evaluated_candidates` (in der Kandidaten-Suche): cached bereits bewertete TMDb-IDs über Jahr-Fallback-Iterationen. NIE eine bereits bewertete Kandidaten-ID neu abrufen/bewerten.

##### 5. Relaxed-Fallback-Pfad (candidates.py)

Wenn das primäre Filter alle Kandidaten entfernt (oft durch geringe mehrsprachige Titel-Ähnlichkeit):
1. Rohe TMDb-Ergebnisse ohne Titel-Ähnlichkeits-Filter neu bewerten.
2. TMDb-Plot je Kandidat gegen die lokale `.txt`-Description via `smart_compare_cached()`.
3. `plot_llm_threshold = 0.75`; nur Kandidaten darüber gehen in die volle Bewertung via `compare_nfo_with_external()`.
4. Log-Zeilen mit lesbarem Titel (nicht nur numerischer TMDb-ID).
5. Titel-Enthält-Fallback nach erfolglosen Jahres-Offsets; Akzeptanzschwelle `low_score_threshold`.

###### 5.1 Nur-Dateiname-Modus (keine `.txt`/`.log`-Metadaten) — MUSS erhalten bleiben

Liegen keine verwertbaren Aufnahme-Metadaten vor, wird die Score-Bewertung
übersprungen; es gewinnt der nächstliegende TMDb-Treffer. Ohne Vergleichsdaten
(Jahr, Laufzeit, Schauspieler, Plot) wäre der Score bedeutungslos und lieferte
gar keinen Treffer.

- **Erkennung:** `metadata.has_recording_metadata(txt_meta)` → `False` (kein
  `.txt`/`.log` oder keine verwertbaren Felder). Jahr aus dem Dateinamen:
  `text_utils.year_from_filename()` (Klammerjahr zuerst, sonst letztes
  Jahres-Vorkommen im Rumpf).
  Als Vergleichsbasis zählen **nur** die Felder, die
  `compare_nfo_with_external()` auswertet: `year`, `duration`, `description`,
  `countries`/`country`, `info_line`, `description_meta_line`.
  **Nicht** gezählt werden `channel` (in Recorder-/Encoder-Logs fast immer
  gesetzt, trägt nichts zur Bewertung bei — Praxisbeispiel `Dont Look Up (2021)`
  mit avior-go-Log: nur `channel=ServusTV HD Deutschland (AC3)`, daher früher
  fälschlich Score-Pfad → `nfo_score=3.5 < 12` → kein Treffer), `title`
  (Titelähnlichkeit allein erreicht die Schwelle nie) und `genre` (wird von
  keinem Aufrufer ausgewertet — nur vom Extraktor geschrieben; der Non-Movie-
  Filter nutzt `info_line`/`description_meta_line`).
- **Ablauf** in `find_matching_candidate_single_query(..., filename_only=True)`:
  1. EIN no-year Query über alle Suchtitel (unverändert).
  2. Das Jahr filtert: Kandidaten in `Jahr ± cfg.max_year_offset`. Liegt keiner
     im Fenster, werden alle Treffer betrachtet (Hinweis im Log).
  3. Kriterium ist die Titelähnlichkeit (`similarity` über `title` **und**
     `original_title`, gegen alle Suchtitel); bei Gleichstand gewinnt die
     TMDb-Reihenfolge.
  4. `fetch_tmdb_bundle()`/`compare_nfo_with_external()` werden **nicht**
     aufgerufen — es gibt nichts zu bewerten.
- **Log:** `SINGLE-QUERY: nur Dateiname (keine .txt/.log-Metadaten) -> Score
  übersprungen; nächster TMDb-Treffer: '<Titel>' (id=…, <Jahr>)
  [Titelähnlichkeit x.xx]`.
  Welche Kandidaten zur Auswahl standen, steht in der Zeile davor:
  `-> N Kandidaten innerhalb txt_year±<offset>: '<Titel>' (<Jahr>, id=…), …`
  (max. 10, danach `… (+N weitere)`) bzw. `-> Auswahl aus N Kandidaten: …` im
  Nur-Dateiname-Modus. Die Auflistung gehört dazu — ohne sie ist nur die Anzahl
  sichtbar, nicht die Auswahl (`_describe()` in `candidates.py`).
- `low_score_threshold` gilt in diesem Modus **nicht**.
- **Tests:** `tests/test_candidates_filename_only.py` (Jahresfenster,
  Originaltitel in Klammern, Fallback außerhalb des Fensters, Gleichstand,
  Score-Pfad bleibt ohne `filename_only` unverändert).

NIE über die Score-Schwelle „reparieren", keine harte Titelähnlichkeits-Schwelle
nachrüsten und den Zweig nicht entfernen: Der Modus ist der einzige Weg, aus
einem reinen Dateinamen eine NFO zu erzeugen.

##### 6. XML-Persistenz (movie_metadata/nfo_xml.py)

- Alle `.nfo`-Schreibvorgänge über `persist_nfo_and_refresh()`. NIE `ET.tostring()` + `open().write()` direkt.
- `upsert_rating()` für Rating-Knoten (eingebaute Dedup).
- `set_tag_text()` für einfache Text-Tags mit korrekter Positionierung; Reihenfolge aus `nfo_template.nfo` via `get_template_tag_order()`/`find_insert_index_by_template()`.
- `<plot_sim_score_model>` gehört direkt hinter `<plot_sim_score_date>` in `nfo_template.nfo` und `STATUS_TAGS_AT_END`; der Konsument speichert dort das Modell, das den gecachten Plot-Score erzeugt hat.
- `update_missing_artwork_in_nfo()` ergänzt NUR fehlendes Poster/Fanart (überschreibt vorhandene Werte nicht).

##### 7. Coding Guidelines

- Volle Typannotationen; `str | None` statt `Optional[str]`; `dict[str, Any]` statt nacktem `Any`.
- Regex-Patterns auf Modulebene kompilieren (nicht in Funktionen).
- `APILimitReachedException` als „stop everything"-Signal; pro-Datei-Fehler fangen und loggen, nicht den Lauf crashen. Kein nacktes `except:`.
- `read_text()` ist der kanonische Datei-Leser (Encoding-Fallback). NIE nacktes `open().read()` für Textdateien.
- Pfade: `base_path = os.path.splitext(path)[0]`, dann Suffixe anhängen. NIE `path.replace('.nfo', '.txt')` (bricht bei `.mkv.log`).
- Wo outfile/log_file im Scope sind: 3-Wege-Ausgabe `print` + `outfile.write` + `log_file.write`.
- Deutsch für Inline-Erklärungen und Nutzer-Logs; Englisch bevorzugt für Docstrings und neue Code-Logik-Kommentare.

##### 8. Anti-Patterns (NIE)

- Quellen-Priorität verletzen (Land/Jahr aus `.nfo`/Dateiname, wenn `.txt` parsebar existiert).
- `|`-Trennung ignorieren (siehe Abschnitt 2.2).
- Doppelte LLM-Aufrufe: nie roh `smart_compare()` statt `smart_compare_cached()`.
- Doppelte TMDb-Abrufe innerhalb eines Rescrape-Zyklus (siehe 4).
- Neuer globaler mutable State ohne `threading.RLock`.
- Nacktes `except:`.
- `ensure_llm_preflight()` bei Plot-Vergleich umgehen.

##### 9. Bekannte Stolpersteine

- `"England 1554."` am Description-Anfang sieht nach Land+Jahr aus, ist es aber nicht (kein `|` vor narrativem Inhalt).
- Instanz-Keys `"mmdg"`/`"unraid"` und `PREFERRED`/`FALLBACK` nicht umbenennen.
- Vertrags- und Verhaltensänderungen an dieser Library wirken auf alle Konsumenten. Sie gehören in dieses AGENTS.md und in den Docstring der betroffenen Funktion und müssen mit dem Besitzer abgestimmt werden.

##### 10. Konfigurations- und Änderungsregeln

- `RunConfig` in `config.py` ist die zentrale Konfiguration der Verarbeitung. Neue Laufzeitoptionen gehören in diese Dataclass und werden über `cfg` weitergereicht.
- Keine globalen Konfigurationsvariablen und keine direkten Seiteneffekte aus neu eingeführten CLI-Argumenten.
- `FASTMODEL = None` bedeutet, dass die zweistufige Fast-/Deep-LLM-Verarbeitung derzeit deaktiviert ist. Neue LLM-Pfade müssen die bestehende Auswahl- und Fallback-Logik verwenden.
- Neue API-Aufrufe, die ein Rate-Limit erreichen können, müssen `APILimitReachedException` verwenden. Der aufrufende Verarbeitungslauf beendet sich kontrolliert und schreibt eine Zusammenfassung.
- Neue Pfade dürfen keine direkten `compare_text*()`-Aufrufe hinzufügen. Für semantische Vergleiche gelten `smart_compare_cached()` und die vorhandenen LLM-Einstiegspunkte.
- Neue gemeinsame Logik gehört in `movie_metadata/`, nicht in einen Konsumenten. Vorhandene Fallback-Logik, Architektur-Kommentare und Fehlerbehandlung nicht ohne nachgewiesenen Fehler löschen.

##### 11. Prüfung vor Änderungen

- Vor einer Änderung an einer Funktion den vollständigen Funktionskörper und alle Aufrufer prüfen. Änderungen an öffentlichen Symbolen müssen auch Re-Exports und Konsumenten berücksichtigen.
- Nach Änderungen an `.txt`-/`.log`-Extraktion die positiven und negativen Beispiele aus dem Extraktionsvertrag prüfen, insbesondere `England 1554.`.
- Änderungen an Episodenmustern müssen positive Fälle wie `(7)`, `2x07`, `S01E02` und `Folge 5` sowie negative Fälle wie `(2011)` und normale Filmtitel prüfen.
- Dokumente und Docstrings beschreiben den aktuellen Vertrag, nicht die Änderungsgeschichte. Präzise Beispiele sind besser als allgemeine Absichtserklärungen.

##### 12. Tests

- Extrakttions-Tests leben in den Konsumenten-Repos (z. B. `add_rating-ui/tests/test_metadata.py`, u. a. `test_england_1554_not_metadata`).
- Vor einem neuen Tag die extraktionsrelevanten Test-Suites der Konsumenten laufen lassen.
- Nach einer Änderung an XML-Persistenz die Tests für Tag-Reihenfolge, Deduplication und Entfernung veralteter Werte ausführen.
- Nach einer Änderung an LLM-Auswahl oder Fallbacks Preferred-, Fallback-, Model-Not-Found- und Timeout-Fälle prüfen.
- Nach einer Änderung an Kandidatensuche Cache-Wiederverwendung und Titel-Enthält-Fallback prüfen.

## Timer-Verwaltung (avior-mediamanagement / DVBviewer_timer)

Externes System, nicht Teil dieses Images. Es verwaltet die Timer (der frühere
`searches.xml` von DVBViewer ist damit obsolet) und definiert das `LLM_CHAT_*`-
Umgebungsschema, das der Move-Transcoded-LLM-Fallback nutzt.

### Aus `C:/repos/DVBviewer_timer/AGENTS.md`

#### Project Rules

##### Working agreement

- Implement exactly what was asked. Do not add own ideas, adjacent improvements, or
  refactors "while here": propose the idea first, wait for approval, then build.
- Read the documentation that covers the area (README sections, this file, and
  docs/) before implementing. Where the request contradicts the documentation,
  stop and report the contradiction. Do not silently choose one side.
- Document every behaviour change in the same commit: the READMEs describe what
  the code does, so a change without its documentation is incomplete.
- Check the real data (files, logs, database rows) before claiming a cause. A
  measured number beats a plausible explanation.

##### Tests: only what this change needs

Every test run costs the operator time and money. Run the smallest check that
exercises the changed behaviour, and nothing else. This rule overrides any habit
of "running the suite" after a change.

- Changed one payload field, endpoint answer, label, or column? Run the single
  test asserting it:
  `.venv/Scripts/python.exe -m pytest -q tests/<file>.py -k "<test name>"`.
  Not the whole file, not the suite.
- Changed shared logic (planner, reconcile, matching keys, config validation,
  auth)? Run the files that cover that logic. The full suite only when the blast
  radius is genuinely unclear, and then ask first.
- Frontend change? `npx vue-tsc --noEmit` and one `npm run build`. Open the
  affected page once for the visual proof; no second instance, no repeated
  screenshots of the same state.
- Never re-run a check whose output you already have; never run anything "for
  safety"; never reproduce a failure the user already reported - the report is
  the repro.
- A failing check is the answer: report it instead of broadening the run.

The full suite (including `@pytest.mark.slow`) is for a release or a broad
refactor that touches many areas, not for a normal change.

##### Avior-Go log matches and the quality actions

Avior-Go searches `log_include` and `log_exclude` only in the file's own
recording log. It skips the region from `Module Results:` up to `Encoder Info:`,
since that block is Avior-Go's verdict about the file and repeats the term that
decided the previous run; matching there would refresh every processed file
forever. `Encoder Info:` stays searchable: its `Parameters:` line names the
encode that produced the file. Avior-Go runs LogMatchModule in `Mode: include`
(its own config.json): an include match wins over an exclude match, and an
exclude-only match keeps the file. ErrorReplace, Resolution, and Audio decide
independently of the exclude list.

The `lower_quality_action` and `higher_quality_action` settings decide what
happens to an airing whose quality differs from the library copy, never a fixed
rule:

| Airing vs library copy | Setting | Result |
| --- | --- | --- |
| Worse | `lower_quality_action = discard` | No timer (Avior-Go would discard the file) |
| Worse | `lower_quality_action = keep` | Timer, recorded once per quality level |
| Better | `higher_quality_action = replace` or `keep` | Timer; the reason names replace or keep |

A sentence that refuses a worse airing "in general" is wrong documentation: the
setting decides.

##### Film database in this repository

vendor/movie-db is a plain copy and the only source of the film database: make
changes in this repository and nowhere else. The external repository
bmaeofu/movie-db is retired, so nothing is pushed to it or read from it. Its
data sits in /mnt/user/appdata/avior_mediamanagement/movie-db/, which compose
mounts; the shared media library is the one external resource, and reusing what
its files and logs already say beats writing new code for it.

##### UI: every table column is sortable

Every data table in the GUI must sort by any column on a click of its header, in
both directions, with the current direction visible on the header.

- No exceptions for "small" or "derived" columns: error counts, tolerances, and
  lengths sort the same way as names and years.
- Columns without data to sort on are not data columns: the selection checkbox,
  the row-action cell, and a header that only spans an empty cell keep no
  sorting.
- Add each new column together with its sort accessor; a column without one is
  an incomplete change.
- Each table keeps its own sort state, so sorting one list never reorders
  another.
- Numbers sort numerically, text case-insensitively, and missing values sort
  last in ascending order.
