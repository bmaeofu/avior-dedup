> **Superseded** — verbatim copy of the origin-repo documentation (C:/repos/add_rating-ui/AGENTS.md), archived
> from avior-dedup on 2026-12-20. The integrated app in THIS repository is the live
> system; this text describes the former standalone app and may lag behind.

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
