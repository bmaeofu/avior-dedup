# Schritt 3, Paket 2: Add Rating und Scraper – Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Alle Seiten von Add Rating und Scraper nutzen die gemeinsamen Bausteine und sind zweisprachig; die offenen Punkte aus Paket 1 sind behoben.

**Architecture:** Beide Startformulare werden zu einer Komponente `CliRunForm`, die nur noch Optionslisten bekommt. Listen-Einstellungen laufen über `useStored`, auf dem auch `useConfig` aufbaut. Tests halten die an den Server gesendeten Daten vor dem Umbau fest.

**Tech Stack:** Vue 3.5, Vuetify 3.12, vue-i18n 11, vitest 5, `@vue/test-utils`; FastAPI, pytest

**Spec:** `docs/superpowers/specs/2026-12-28-frontend-shared-components-design.md`

## Global Constraints

- Die gesendeten Daten der Startformulare bleiben Zeichen für Zeichen gleich: Add Rating sendet Zahlen als zwei Einträge (`--max-days`, `0`), der Scraper als einen (`--exclude-failed=60`).
- Voreinstellungen beider Formulare bleiben unverändert.
- Jedes Starten und Wiederholen geht durch `confirmStart`.
- Neue Texte stehen in `de.ts` und `en.ts`; Lauf statt Job; Flags werden nicht übersetzt.
- Servermeldungen erscheinen im Original hinter einer übersetzten Einleitung.
- Browserprüfungen nur gegen eine Testkonfiguration außerhalb des Repos; schreibende Anfragen werden abgefangen.
- Branch `feat/frontend-addrating-scraper`; Commits enden mit der vorgegebenen `Co-Authored-By`-Zeile.
- Keine neuen Abhängigkeiten.

## Review Focus

1. Mehrere Zeilen in das Hinzufügen-Feld einfügen (bisher im Textfeld möglich): jede Zeile wird ein Eintrag, Leerzeilen und Doppelte entfallen (Task 1).
2. Die Genre-Datei ist vorhanden, aber nicht lesbar: Fehlermeldung und gesperrtes Speichern statt Standardliste, die beim Speichern die Datei ersetzt (Task 2).
3. Gespeicherter Pfad wird entfernt, während im Feld ein anderer steht oder die Liste in einem zweiten Tab geändert wurde: nie den falschen Eintrag entfernen (Task 3).
4. Zahlenfeld geleert: Das Flag entfällt, statt leer gesendet zu werden (Task 4).
5. Start schlägt fehl, z. B. „TMDB_API_KEY is not set“ oder 409: Meldung sichtbar, alle Eingaben bleiben (Task 4).

## Dateien

| Datei | Aufgabe |
|---|---|
| `src/composables/useStored.ts` (neu) | Laden, Bearbeiten, Speichern, Verwerfen eines gespeicherten Inhalts |
| `src/composables/useSourceDirs.ts` (neu) | gespeicherte Quellpfade je Modul |
| `src/components/{PageCard,PathField,SavedPathField,CliRunForm,StoredList}.vue` (neu) | Bausteine |
| `src/components/{ListEditor,DirectoryPicker,SaveBar,RunDetail}.vue` | Ergänzungen, Übersetzung |
| `src/views/AddRating*.vue`, `src/views/Scraper*.vue` | nur noch Zusammensetzung |
| entfällt | `AddRatingForm.vue`, `ScraperForm.vue`, `useAddRating.ts`, `useScraper.ts` |

---

### Task 1: Offene Punkte aus Paket 1

**Files:**
- Modify: `src/components/{ListEditor,ConfigEditor,TemplateEditor,RunDetail}.vue`, `src/composables/{useUnsavedChanges,useRunDetailStream}.ts`, `src/lib/api.ts`, `src/locales/{de,en}.ts`
- Test: `src/components/ListEditor.test.ts`, `src/composables/useUnsavedChanges.test.ts`, `src/components/RunDetail.test.ts`

**Interfaces – Produces:** `ListEditor` meldet `update:pending: [boolean]`, solange ein Feld nicht übernommenen Text enthält. `ConfigEditor` und `TemplateEditor` zählen das zu `dirty`.

- [ ] **Step 1: Tests**

```ts
// ListEditor.test.ts
it('takes over typed text when the field is left')          // 'b' tippen, blur → ['a', 'b']
it('reports text that is not taken over yet')               // tippen → pending true; Esc → Feld leer, pending false
it('adds every pasted line once')                           // Einfügen 'b\r\n\n a \nc\nb' in ['a'] → ['a', 'b', 'c']
it('keeps a normal paste in the field')                     // eine Zeile → kein Eintrag, Standardverhalten
// configEditors.test.ts
it('saves a list entry that is still being typed')          // tippen → Speichern aktiv; blur + Klick → PUT enthält ihn
// useUnsavedChanges.test.ts
it('asks once when two parts of a page have changes')       // zwei useUnsavedChanges → eine Frage, ja → Seite verlassen
it('asks again for the next attempt')
// RunDetail.test.ts
it('names why a run failed, also after a reload')           // summary.error 'exit code 1' → „Der Lauf ist fehlgeschlagen: Exit-Code 1“
it('shows an unknown reason as it is')                      // 'boom' → „Der Lauf ist fehlgeschlagen: boom“
```

- [ ] **Step 2:** Test → FAIL.
- [ ] **Step 3: Implementieren.** Die Zustimmung zum Verlassen merkt sich das `to`-Objekt der Navigation in einem `WeakSet`; weitere Guards derselben Navigation fragen nicht erneut. `RunDetail` bevorzugt den Grund aus `run.summary.error`. Der feste Text „Lauf nicht gefunden.“ in `api.ts` wird `t('run.notFound')`. Texte in `ListEditor` übersetzen.
- [ ] **Step 4:** Test und Build → PASS. Commit `fix(frontend): count typed entries as changes and explain failed runs`

---

### Task 2: Genres und ignorierte Verzeichnisse

**Files:**
- Create: `src/composables/useStored.ts`, `src/components/StoredList.vue`, `src/components/PageCard.vue`
- Modify: `src/composables/useConfig.ts`, `src/components/SaveBar.vue`, `src/views/{ScraperGenresView,ScraperIgnoredDirsView}.vue`, `src/avior_dedup/server/scraper_routes.py`
- Test: `src/components/StoredList.test.ts`, `tests/test_scraper_routes.py`

**Interfaces – Produces:**

```ts
// useStored.ts
export function useStored<T>(io: { load: () => Promise<T>; save: (content: T) => Promise<void> }): {
  data: Ref<T | null>; loaded: Ref<boolean>; loading: Ref<boolean>; saving: Ref<boolean>; saved: Ref<boolean>
  error: Ref<string | null>; load(): Promise<void>; save(content: T): Promise<void>
}   // Verhalten wie useConfig heute; useConfig(name) wird ein Aufruf davon
// SaveBar: zusätzliche Prop blocked?: string – Grund, der Speichern sperrt, als Text daneben
// StoredList: props { title: string; subtitle: string; url: string; field: string; required?: string }
//   GET url → { [field]: string[] }, PUT url mit derselben Form; required = Grund bei leerer Liste
// PageCard: props { title: string; subtitle?: string; error?: string | null; message?: string | null }, Slots default, actions, footer
```

- [ ] **Step 1: Python-Tests:** `GET /api/scraper/genres` und `/ignored-dirs` antworten 500, wenn die Datei existiert, aber nicht lesbar ist (ungültiges UTF-8); fehlt sie, weiterhin Standardliste bzw. leere Liste.
- [ ] **Step 2: Vitest**

```ts
it('loads, edits and saves the list')                       // PUT { genres: ['a', 'b'] }, danach „Gespeichert“
it('cannot save after a failed load and offers a retry')    // „Erneut laden“ → zweites GET, danach bedienbar
it('explains why an empty genre list cannot be saved')      // „Mindestens ein Genre ist nötig.“
it('may save an empty list of ignored directories')
```

- [ ] **Step 3:** FAIL → implementieren → PASS. „Erneut laden“ zeigen auch `ConfigEditor` und `TemplateEditor` nach einem Ladefehler. Im Backend führt nur `FileNotFoundError` zur Standardliste; `UnicodeDecodeError` und andere `OSError` ergeben 500 mit Dateiname.
- [ ] **Step 4:** Beide Suiten und Build → PASS. Commit `feat(scraper): edit genres and ignored directories in the shared list`

---

### Task 3: Pfadfelder

**Files:**
- Create: `src/composables/useSourceDirs.ts`, `src/components/{PathField,SavedPathField}.vue`
- Modify: `src/components/DirectoryPicker.vue`, `src/locales/{de,en}.ts`
- Test: `src/components/SavedPathField.test.ts`

**Interfaces – Produces:**

```ts
// PathField: v-model string; props { label: string; suggestions: string[]; icon?: string; error?: string }  – Feld plus Ordnerauswahl
// SavedPathField: v-model string; props { module: 'add_rating' | 'scraper'; label: string; error?: string }
//   lädt Vorschläge, wählt den ersten, wenn das Feld leer ist; Knöpfe „Pfad merken“ und „Aus Vorschlägen entfernen“
// useSourceDirs(module): { dirs: Ref<SourceDir[]>; load(): Promise<void>; add(path: string): Promise<void>; remove(path: string): Promise<void> }
```

- [ ] **Step 1: Tests**

```ts
it('offers saved paths and starts with the first')
it('keeps a path that was typed before the suggestions arrived')
it('remembers a new path')                                  // POST { path }, danach Knopf gesperrt
it('is content when the path was saved elsewhere')          // 409 → Hinweis „Der Pfad ist bereits gemerkt.“, kein Fehler
it('removes exactly the shown path')
// vor dem DELETE wird die Liste neu geladen und die id über den Pfad bestimmt (ids sind Positionen);
// ist der Pfad dort nicht mehr vorhanden, kein DELETE
it('keeps the field usable when suggestions cannot be loaded')
it('takes over a folder from the picker')
```

- [ ] **Step 2:** FAIL → implementieren → PASS. Der Untertitel der Ordnerauswahl lautet „Zur Auswahl stehen Ordner unter `/media`.“ / “Folders below `/media` can be selected.”, weil sie später auch Zielfelder füllt.
- [ ] **Step 3:** Build → PASS. Commit `feat(frontend): add shared path fields`

---

### Task 4: Startformulare

**Files:**
- Create: `src/components/CliRunForm.vue`, `src/lib/flags.ts`
- Modify: `src/composables/useModuleRuns.ts`, `src/views/{AddRatingView,ScraperView}.vue`, `src/locales/{de,en}.ts`
- Delete: `src/components/{AddRatingForm,ScraperForm}.vue`
- Test: `src/views/startForms.test.ts`, `src/lib/flags.test.ts`

**Interfaces – Produces:**

```ts
// lib/flags.ts
export interface NumberFlag { flag: string; label: string; initial: string }
export interface SwitchFlag { flag: string; label: string; initial?: boolean; requires?: string; hint?: string }
export function buildFlags(input: {
  switches: Record<string, boolean>; numbers: Record<string, string>
  order: { switches: string[]; numbers: string[] }
  style: 'separate' | 'equals'; extra: string; more?: string[]     // more steht vor extra
}): string[]
// useModuleRuns: start(request: object): Promise<number | null>   – null = Rückfrage verneint
// CliRunForm: props { module; title; subtitle; switches: SwitchFlag[]; numbers: NumberFlag[]; style; defaultOutput: string; more?: string[] }, Slot default für Zusatzfelder
```

- [ ] **Step 1: Ist-Zustand festhalten.** `startForms.test.ts` montiert zuerst die **alten** Views mit gefälschtem `fetch` und prüft den Rumpf von `POST …/jobs`. Diese Tests müssen vor dem Umbau grün sein:

```ts
it('add_rating sends its defaults')
// { source_dir: '/media/a', output_file: 'rating_output.txt', flags: ['--print-score', '--use-plot-similarity',
//   '--write-plot-comparison-data', '--max-days', '0', '--max-days-plot', '60', '--low-score-threshold', '12',
//   '--year-diff-threshold', '2', '--plot-min-words', '10', '--plot-llm-threshold', '0.8', '--llm-candidate-min-score', '3'] }
it('scraper sends its defaults')
// { source_dir: '/media/a', output_file: 'scraper_output.txt', flags: ['--skip-series', '--use-plot-similarity',
//   '--exclude-failed=60', '--runtime-upper-pct=10', '--runtime-lower-pct-short=30', '--runtime-lower-pct-mid=20',
//   '--runtime-lower-pct-long=15', '--low-score-threshold=12', '--plot-llm-threshold=0.8', '--ignored-dirs=x,y'] }
it('sends every option, extra flags and the output name')   // alle Schalter an, Extra '  --a   b ', Output ' o.txt '
it('leaves out emptied numbers')
it('drops the multi-year search when rescraping is switched off')
it('does not start without a source')
```

- [ ] **Step 2: Neue Tests**

```ts
it('asks before a run that removes ratings and sends nothing when declined')
it('keeps all entries and names the reason when the start fails')   // 400 → „Der Lauf konnte nicht gestartet werden: …“
it('starts once on a double click')
it('opens the new run')
```

- [ ] **Step 3: Umbauen,** bis alle Tests aus Step 1 unverändert und die neuen grün sind. Abschnitte wie bisher: Quelle, Optionen, Zahlenwerte, (Scraper: Ignorierte Verzeichnisse), Ausgabe. Startknopf gefüllt, unten rechts, „Lauf starten“ / “Start run”. Die Angaben zu Bibliothek und LLM-Modellen stehen als kleine Zeile unter dem Titel.
- [ ] **Step 4:** Build → PASS. Commit `refactor(frontend): use one start form for add rating and scraper`

---

### Task 5: Restliche Seiten, alte Kopien entfernen

**Files:**
- Modify: `src/views/{AddRatingRunsView,AddRatingRunDetailView,ScraperResultsView}.vue`, `src/locales/{de,en}.ts`, `src/locales/hardcoded.test.ts`
- Delete: `src/composables/{useAddRating,useScraper}.ts`
- Test: `src/views/cliViews.test.ts`

- [ ] **Step 1: Tests**

```ts
it('lists add_rating runs with source, output and flags')
it('asks before repeating an add_rating run that removes ratings')   // Flag --remove-ratings, verneint → kein POST
it('shows an add_rating run')
it('links every scraper result to its run')
it('says when there are no results yet, and when loading failed')
```

- [ ] **Step 2:** FAIL → Add-Rating-Läufe auf `RunList`/`RunDetail` umstellen, wie beim Scraper; gemeinsame Spalten in `src/lib/cliRunColumns.ts`. `ScraperResultsView` nutzt `PageCard`.
- [ ] **Step 3:** `grep -rn "useAddRating\|useScraper" src` → keine Treffer. Alle Dateien dieses Pakets in die Liste von `hardcoded.test.ts` aufnehmen; der Test prüft zusätzlich feste Texte zwischen Tags.
- [ ] **Step 4:** Test und Build → PASS. Commit `feat(add-rating): show runs in the shared list and detail page`

---

### Task 6: Gesamtprüfung

- [ ] **Step 1: Browser**, beide Sprachen, hell und dunkel, Desktop und 390 px: alle Seiten beider Module ohne Konsolenfehler und Querscrollen; keine deutschen Texte in der englischen Ansicht und umgekehrt, außer Logs, Flags und Pfaden.
- [ ] **Step 2: Echter Ablauf** auf einem Wegwerf-Ordner: Der Server läuft mit einer Attrappe statt der Scraper-CLI, die 30 Sekunden lang Zeilen ausgibt. Starten, Live-Ausgabe, Neuladen, Abbrechen, Wiederholen, Serverneustart während des Laufs. Keine TMDB- oder LLM-Anfragen.
- [ ] **Step 3:** Python-Suite, Vitest, Build → PASS. Spec-Status auf „Paket 1 und 2 umgesetzt“. Commit `docs: record add rating and scraper package`
