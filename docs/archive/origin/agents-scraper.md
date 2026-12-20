> **Superseded** — verbatim copy of the origin-repo documentation (C:/repos/movie-scraper-ui/AGENTS.md (and the legacy C:/repos/scraper)), archived
> from avior-dedup on 2026-12-20. The integrated app in THIS repository is the live
> system; this text describes the former standalone app and may lag behind.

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
- `runtime_lower_pct_short = 30` — Minus-Toleranz für Aufnahme ≤ 15 min.
- `runtime_lower_pct_mid = 20` — Minus-Toleranz für Aufnahme > 15 bis 60 min.
- `runtime_lower_pct_long = 15` — Minus-Toleranz für Aufnahme > 60 min.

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
