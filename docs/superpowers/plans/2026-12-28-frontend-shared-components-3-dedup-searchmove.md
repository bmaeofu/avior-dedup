# Schritt 3, Paket 3: Dedup und Search & Move – Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Dedup und Search & Move folgen demselben Ablauf wie die übrigen Module (Formular → Start → Seite des Laufs) und sind vollständig zweisprachig.

**Architecture:** Der Rahmen von `RunDetail` wird als `RunFrame` herausgelöst; `JobRunDetail` füllt ihn für die beiden Module, deren Jobs im Serverprozess laufen. Der neue Composable `useJobRun` ersetzt `useJob` und `useSearchMoveJob`: Die Lauf-Nummer in der Adresse ist die einzige Kennung, der Server nennt den passenden Job.

**Tech Stack:** Vue 3.5, Vuetify 3.12, vue-router 4, vue-i18n 11, vitest 5; Backend unverändert

**Spec:** `docs/superpowers/specs/2026-12-28-frontend-shared-components-design.md`

## Global Constraints

- Keine Änderung am Backend. `GET /api/history/{id}` liefert `{ run, job_id }`, die Startadressen liefern `job_id` und `run_id` (aus Paket 1).
- Die gesendeten Daten beider Formulare bleiben Feld für Feld gleich; Voreinstellungen ebenso.
- Jedes Starten und Wiederholen geht durch `confirmStart`, mit dem gewählten Modus.
- Adressen: `/runs`, `/runs/:id`, `/searchmove/runs`, `/searchmove/runs/:id`; `/history` und `/searchmove/history` leiten weiter.
- Modusnamen: Nur suchen / Find only, Test, Verschieben / Move, Kopieren / Copy, Löschen / Delete.
- Startknopf: Verschieben in Warnfarbe, Löschen in Rot, sonst Primärfarbe; der Text nennt die Aktion.
- Neue Texte stehen in `de.ts` und `en.ts`; Lauf statt Job; Suchausdrücke, Config-Schlüssel und Pfade werden nicht übersetzt.
- Browserprüfungen nur gegen eine Testkonfiguration; echte Läufe nur auf einem Wegwerf-Ordner aus selbst erzeugten Dateien.
- Branch `feat/frontend-dedup-searchmove`; Commits enden mit der vorgegebenen `Co-Authored-By`-Zeile. Keine neuen Abhängigkeiten.

## Review Focus

1. Die Liste ignorierter Verzeichnisse lädt nicht oder noch nicht: Das Formular wartet bzw. warnt sichtbar, statt unbemerkt in allen Ordnern zu suchen und zu verschieben (Tasks 4 und 5).
2. Ein Lauf endet, der Verlauf in der Datenbank hinkt kurz hinterher: Die Seite fällt nie von „Abgeschlossen“ auf „Läuft“ zurück (Task 1).
3. Serverneustart während eines Laufs: Der Job ist weg, der Lauf steht auf „Fehlgeschlagen“; die Seite zeigt das statt endloser Verbindungsversuche (Task 1).
4. Während ein Lauf arbeitet, öffnet jemand das Formular erneut: Hinweis auf den laufenden Lauf mit Link (Task 4 und 5). Bisher verdeckte die Fortschrittsanzeige das Formular.
5. Geleertes Zahlenfeld oder Pfadfeld: verständliche Meldung am Feld, kein Absturz und keine nackte Meldung „HTTP 422“ (Task 4).

## Dateien

| Datei | Aufgabe |
|---|---|
| `src/composables/useJobRun.ts` (neu) | Lauf laden, Fortschritt verfolgen, Verbindung wiederherstellen |
| `src/components/RunFrame.vue` (neu) | Titel, Status, Knöpfe, Parameter, Fehlergrund, Rücklink |
| `src/components/JobRunDetail.vue` (neu) | Seite eines Laufs von Dedup und Search & Move |
| `src/components/{RunProgress,ActionTable}.vue` (neu) | Fortschritt; Aktionen mit Anzahl, Anteil, Größe |
| `src/components/ActiveRunNotice.vue` (neu) | „Lauf 12 arbeitet noch“ über dem Formular |
| `src/lib/runFields.ts` (neu) | Parameter und Ergebnis beider Module in lesbarer Form |
| `src/composables/useIgnoredDirs.ts` (neu) | Liste samt Ladezustand für Scraper, Dedup, Search & Move |
| `src/views/{DedupRunsView,DedupRunDetailView,SearchMoveRunsView,SearchMoveRunDetailView}.vue` (neu) | Zusammensetzung |
| entfällt | `HistoryView`, `ProgressPanel`, `ResultsPanel`, `SearchMoveProgress`, `SearchMoveResults`, `useJob`, `useSearchMoveJob` |

---

### Task 1: Lauf mit Job verfolgen

**Files:**
- Create: `src/composables/useJobRun.ts`
- Test: `src/composables/useJobRun.test.ts` (übernimmt die Fälle aus `useJob.test.ts`)

**Interfaces – Produces:**

```ts
export function useJobRun<R>(module: 'dedup' | 'searchmove', runId: Readonly<Ref<number>>): {
  run: Ref<RunHistoryEntry | null>
  progress: Ref<ProgressSnapshot | null>
  result: Ref<R | null>            // vollständiges Ergebnis des Jobs; null, wenn der Server ihn nicht mehr kennt
  error: Ref<string | null>        // Laden fehlgeschlagen
  notFound: Ref<boolean>           // unbekannt, ungültig oder Lauf eines anderen Moduls
  reconnecting: Ref<boolean>
  cancel: () => Promise<void>      // wirft bei Fehler; ohne Job wird vorher neu geladen
}
```

- [ ] **Step 1: Tests**

```ts
it('follows a running run and takes over result and end time')
it('loads the result of a finished run from its job')
it('shows a finished run whose job is gone')            // job_id null → result null, run mit summary
it('never falls back to running when the history lags')
// Socket meldet completed, GET /api/history/4 antwortet noch 'running' → Status bleibt completed,
// weitere Abfragen (höchstens 5, Abstand 1 s) holen finished_at nach
it('reconnects and keeps the last progress')
it('shows the failure after a server restart')          // Abbruch der Verbindung, danach run.status 'failed', job_id null
it('keeps trying while the server is unreachable')      // Status bleibt running, reconnecting true
it('starts clean when the run id changes')              // alter Socket geschlossen, späte Antworten verworfen
it('does not show the run of another module')           // /runs/7, aber Modul scraper → notFound
it('does not ask the server for an invalid id')
it('cancels the job of the run')                        // DELETE /api/jobs/{job_id} bzw. /api/searchmove/jobs/{job_id}
```

- [ ] **Step 2:** `npm --prefix frontend run test` → FAIL.
- [ ] **Step 3: Implementieren.** Bei jeder Unterbrechung ist `GET /api/history/{id}` maßgeblich, nicht der Schließcode des Sockets. Adressen des Jobs: `${MODULE_PATHS[module].api}/jobs/{job_id}`, `${api}/ws/jobs/{job_id}`. Eine Nachricht mit `state` ist der Endstand, eine mit `phase` Fortschritt.
- [ ] **Step 4:** PASS, Build OK. Commit `feat(frontend): follow dedup and search & move runs by their run id`

---

### Task 2: Seite des Laufs

**Files:**
- Create: `src/components/{RunFrame,JobRunDetail,RunProgress,ActionTable}.vue`, `src/lib/runFields.ts`, `src/views/{DedupRunDetailView,SearchMoveRunDetailView}.vue`
- Modify: `src/components/RunDetail.vue` (nutzt `RunFrame`), `src/locales/{de,en}.ts`
- Test: `src/components/JobRunDetail.test.ts`, `src/lib/runFields.test.ts`; `RunDetail.test.ts` bleibt unverändert grün

**Interfaces – Produces:**

```ts
// RunFrame: props { module: HistoryModule; runId: number; run: RunHistoryEntry | null; error: string | null; notFound: boolean;
//   reconnecting: boolean; details: Detail[]; cancel: () => Promise<void>; repeatModes?: { title: string; value: string }[] }, Slot default
// runFields.ts
export function repeatModes(module: 'dedup' | 'searchmove'): { title: string; value: string }[]
export function modeName(module: 'dedup' | 'searchmove', mode: string): string
export function parameterDetails(run: RunHistoryEntry): { label: string; value: string }[]  // leere Werte entfallen, Unbekanntes mit Schlüsselname
export function resultText(run: RunHistoryEntry): string   // „42 Gruppen in 1.234 Dateien“, „7 Treffer in …“, sonst Fehlergrund
// ActionTable: props { counts: Record<string, number>; sizes?: Record<string, number> }
// RunProgress: props { module: 'dedup' | 'searchmove'; progress: ProgressSnapshot | null }
```

- [ ] **Step 1: Tests**

```ts
it('shows progress and cancel while a dedup run works')
it('shows actions with share and size after a dedup run')
it('leaves out the size column when a run has no sizes')         // action_sizes fehlt → keine Spalte, nicht „0 B“
it('shows matches of a search run while the server has them')
it('says that matches are only in the log after a restart')      // files_matched > 0, result null
it('says when nothing was found')
it('repeats a run in the chosen mode and asks before moving')    // Rumpf { mode: 'm' }, Rückfrage; verneint → kein POST
it('keeps the page of a cancelled run without a result')
it('names an action it does not know')                           // 'NEW_KIND' → „New kind“
it('names parameters in the selected language and keeps unknown ones')
```

- [ ] **Step 2:** FAIL.
- [ ] **Step 3: Implementieren.** Prozentrechnung aus `ProgressPanel` und `SearchMoveProgress` unverändert übernehmen; ohne Fortschritt läuft der Balken unbestimmt. Der Startwert `pending` erscheint nicht. Trefferliste: `v-data-table` mit 25 Zeilen, auf dem Handy als Karten. Aktionsnamen aus `ResultsPanel` in die Sprachdateien. Der Log-Pfad steht als Text mit Erklärung „Log-Datei auf dem Server“.
- [ ] **Step 4:** PASS, Build OK. Commit `feat(frontend): add run page for dedup and search & move`

---

### Task 3: Lauflisten und Adressen

**Files:**
- Create: `src/views/{DedupRunsView,SearchMoveRunsView}.vue`
- Modify: `src/router.ts`, `src/moduleNav.ts`
- Delete: `src/views/HistoryView.vue`
- Test: `src/views/jobRuns.test.ts`, bestehende Router-Tests

- [ ] **Step 1: Tests**

```ts
it.each([['/history', '/runs'], ['/searchmove/history', '/searchmove/runs']])('%s leads to %s')
it('lists dedup runs with source and result')
it('shows mode, target and all other parameters when a row is opened')
it('offers the modes when repeating and asks before moving')
it('opens the page of the new run after repeating')
it('marks the runs tab on the page of a run')
```

- [ ] **Step 2:** FAIL → Listen aus `RunList` mit `runFields` zusammensetzen, Adressen und Navigation umstellen → PASS.
- [ ] **Step 3:** `grep -rn "'/history'\|searchmove/history" src` → nur die Weiterleitungen. Commit `feat(frontend): show dedup and search & move runs in the shared list`

---

### Task 4: Dedup-Formular

**Files:**
- Create: `src/composables/useIgnoredDirs.ts`, `src/components/ActiveRunNotice.vue`
- Modify: `src/components/JobForm.vue`, `src/views/{JobView,ScraperView}.vue`, `src/composables/useModuleRuns.ts`, `src/lib/api.ts`, `src/locales/{de,en}.ts`
- Delete: `src/composables/useJob.ts` samt Test, `src/components/{ProgressPanel,ResultsPanel}.vue`
- Test: `src/views/jobForms.test.ts`, `src/lib/api.test.ts`

**Interfaces – Produces:**

```ts
// useModuleRuns: start(request: object, mode = 'run'): Promise<number | null>   – nutzt run_id, sonst job_id
// useIgnoredDirs(load: () => Promise<string[]>): { available, selected, loading, error, load }
// ActiveRunNotice: props { module: 'dedup' | 'searchmove' } – zeigt laufende Läufe mit Link, aktualisiert sich
// errorMessage(data, status): auch die Liste von FastAPI (422) → „max_errors_when_mc: Input should be a valid integer“
```

- [ ] **Step 1: Ist-Zustand am alten Formular festhalten;** diese Tests müssen vor dem Umbau grün sein:

```ts
it('dedup sends its defaults')             // vollständiger Rumpf mit allen 22 Feldern
it('dedup sends every changed field')      // jeder Schalter, jedes Feld, Reihenfolge der Prioritäten geändert
it('dedup drops distinct episodes when episode numbers are kept')
it('dedup sends null for cleared error and no-video targets')
```

- [ ] **Step 2: Neue Tests**

```ts
it('opens the page of the new run')
it('asks before moving and sends nothing when declined')
it('keeps all entries and names the reason when the start fails')
it('names the field that is empty')                      // Quelle, Ziel, Zahlenfeld → Meldung am Feld, kein POST
it('waits for the ignored directories and says when they cannot be read')
it('points to a run that is still working')
it('offers the folder picker for source, target, error target and no-video target')
it('names the action on the start button')               // „Suche starten“ / „Verschieben starten“ in Warnfarbe
```

- [ ] **Step 3: Umbauen** auf `PageCard`, `PathField` und die gemeinsamen Texte; Reihenfolge der Abschnitte bleibt. Hilfetexte stehen als Hinweis unter dem Feld statt nur im Tooltip, damit sie auf dem Handy lesbar sind. `ScraperView` nutzt `useIgnoredDirs`. `sessionStorage` wird nicht mehr verwendet.
- [ ] **Step 4:** Tests aus Step 1 unverändert grün, neue grün, Build OK. Commit `feat(dedup): start runs from the shared form and open their page`

---

### Task 5: Search-&-Move-Formular

**Files:**
- Modify: `src/components/SearchMoveForm.vue`, `src/views/SearchMoveView.vue`, `src/locales/{de,en}.ts`
- Delete: `src/composables/useSearchMoveJob.ts` samt Test, `src/components/{SearchMoveProgress,SearchMoveResults}.vue`
- Test: `src/views/jobForms.test.ts`

- [ ] **Step 1: Ist-Zustand am alten Formular festhalten:**

```ts
it('search sends its defaults')                          // mode 'test', extensions ['.nfo'], logname 'searchmove_log.txt'
it('search sends every changed field')
it('search sends the lines of the raw mode')
it('search sends a chosen template')
it('search drops the folder structure without recursion')
```

- [ ] **Step 2: Neue Tests**

```ts
it('asks before deleting and sends nothing when declined')
it('names the action on the start button')               // Löschen in Rot, Verschieben in Warnfarbe
it('keeps the expressions when switching between list and raw')   // bisher gingen sie verloren
it('explains what is missing before a start')            // Quelle, Ziel, Ausdruck
it('waits for the ignored directories and says when they cannot be read')
it('starts once on a double click')
it('points to a run that is still working')
```

- [ ] **Step 3:** Umbauen; auch das Zielfeld bekommt die Ordnerauswahl. Beim Löschen erklärt ein Hinweis am Zielfeld, dass dort nur Log und Trefferliste landen.
- [ ] **Step 4:** PASS, Build OK; `grep -rn "sessionStorage\|useJob\b\|useSearchMoveJob" src` → keine Treffer. Nicht mehr benutzte Schlüssel der Gruppe `job` entfernen. Commit `feat(searchmove): start runs from the shared form and open their page`

---

### Task 6: Einstellungen

**Files:**
- Modify: `src/views/{ConfigView,SearchMoveConfigView}.vue`, `src/components/{ConfigEditor,TemplateEditor,ListEditor}.vue`, `src/locales/{de,en}.ts`, `src/locales/hardcoded.test.ts`
- Test: `src/components/configEditors.test.ts`

- [ ] **Step 1: Tests**

```ts
it('names tabs and lists in the selected language')
it('keeps the config key visible next to the name')
it('names a new template in the selected language')
it('asks before removing a template that has content')
```

- [ ] **Step 2:** FAIL → übersetzen, Reiter auf dem Handy wischbar → PASS.
- [ ] **Step 3:** Alle Dateien dieses Pakets in die Liste von `hardcoded.test.ts` aufnehmen; Test und Build → PASS. Commit `feat(frontend): translate dedup and search & move settings`

---

### Task 7: Gesamtprüfung

- [ ] **Step 1: Browser**, beide Sprachen, hell und dunkel, Desktop und 390 px: alle Seiten beider Module ohne Konsolenfehler, Querscrollen und Texte der anderen Sprache.
- [ ] **Step 2: Echte Läufe** auf einem Wegwerf-Ordner aus erzeugten Testdateien, eigener Server, eigene Konfiguration:
  Dedup „Nur suchen“, dann „Verschieben“ aus der Liste wiederholt; Search & Move mit Test, Kopieren, Verschieben und Löschen. Nach jedem Lauf Dateien auf der Platte mit der Anzeige vergleichen.
- [ ] **Step 3: Störungen:** Neuladen während des Laufs, zweiter Tab, Abbruch, Serverneustart während des Laufs, Start mit fehlendem Quellordner. Damit der Lauf lange genug dauert, bremst der Testserver die Dateisuche künstlich.
- [ ] **Step 4:** Python-Suite, Vitest, Build → PASS. README-Stellen zu Verlauf und Adressen anpassen, Spec-Status auf „Paket 1 bis 3 umgesetzt“. Commit `docs: record dedup and search & move package`
