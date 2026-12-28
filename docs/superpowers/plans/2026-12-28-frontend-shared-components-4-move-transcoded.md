# Schritt 3, Paket 4: Move Transcoded – Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Move Transcoded nutzt dieselben Bausteine wie die übrigen Module, ist vollständig zweisprachig und führt nur aus, was die Seite zeigt.

**Architecture:** Läufe, Laufseite und Start kommen aus `RunList`, `RunDetail` und `useRunStart`; `useMoveTranscoded` behält nur die Dateien und Berichte des Moduls. Plan, Duplikate, Audit und Einstellungen bleiben eigene Seiten. Ihre Logik (Planzeilen, Freigaben, YAML) wandert in kleine Funktionen unter `src/lib`, damit sie ohne Oberfläche testbar ist.

**Tech Stack:** Vue 3.5, Vuetify 3.12, vue-router 4, vue-i18n 11, yaml, vitest 5; Backend unverändert

**Spec:** `docs/superpowers/specs/2026-12-28-frontend-shared-components-design.md`

## Global Constraints

- Keine Änderung am Backend. Adressen der Seiten bleiben gleich.
- Die Startanfragen bleiben gleich: `{ kind }`, dazu nur bei Bedarf `undo_file`, `only` (nur Merge, getrimmt), `targets`, `retry_run`.
- Jedes Starten und Wiederholen geht durch `confirmStart` mit der Art des Laufs.
- Scan, Apply, Undo, Merge, Collapse, Audit bleiben unübersetzt und bekommen eine Erklärung in der gewählten Sprache.
- Dateinamen, Config-Schlüssel, Flags, Pfade, Berichte und Logs werden nicht übersetzt; Schlüssel stehen sichtbar neben dem übersetzten Namen.
- Speichern ist gesperrt, solange der gespeicherte Inhalt nicht gelesen wurde.
- Dateien verschieben: Warnfarbe. Hauptaktion: Primärfarbe. Nebenaktion: `tonal`.
- Neue Texte in `de.ts` und `en.ts`; Lauf statt Job.
- Browserprüfungen nur gegen eine Testkonfiguration; echte Läufe nur auf einem Wegwerf-Ordner aus selbst erzeugten Dateien.
- Branch `feat/frontend-move-transcoded`; Commits enden mit der vorgegebenen `Co-Authored-By`-Zeile. Keine neuen Abhängigkeiten.

## Fehler von heute, die dieses Paket behebt

Alle am Code von Frontend und Backend nachvollzogen:

1. **Audit führt etwas anderes aus als angehakt.** „Moves ausführen“ richtet sich nach den Haken, der Server nimmt die zuletzt *gespeicherten* Freigaben. Wer Haken ändert und nicht speichert, verschiebt die alte Auswahl.
2. **Speichern verwirft die andere Datei.** Auf der Planseite lädt jedes Speichern beide Texte neu; ungespeicherte Änderungen im anderen Feld sind weg.
3. **Kategorien verdoppeln Zeilen.** Der Scan kopiert den ganzen Plan schon nach `to_be_moved`. „Kategorien übernehmen“ hängt dieselben Zeilen noch einmal an; beim Apply fehlt dann die Quelle, und der Lauf endet als fehlgeschlagen.
4. **Zwei Kategorien fehlen** in der Auswahl: `moveplan_org_dok`, `moveplan_org_unterhaltung`.
5. **Kommentare in der Konfiguration verschwinden**, sobald man im Formularmodus speichert.
6. **Audit-Fehler sind irreführend:** Jeder Ladefehler rät zu einem Audit-Lauf, auch eine ungültige Konfiguration. Fehlt der Bericht, fehlen auch Fehlerprotokolle und Undo-Dateien.

## Review Focus

1. Freigaben und Bericht passen nicht zusammen (neuer Audit, zweiter Tab): „Moves ausführen“ ist gesperrt und sagt, warum (Task 4).
2. Eine Plan- oder Konfigurationsdatei lässt sich nicht lesen: Speichern bleibt gesperrt, es wird nie eine leere Datei geschrieben (Tasks 3 und 6).
3. Eine Zeile in `to_be_moved` wurde mit `#` abgewählt: Das Hinzufügen einer Kategorie holt sie nicht zurück (Task 3).
4. Es läuft schon ein Lauf dieses Moduls: Der Server lehnt den zweiten ab (409). Die Seite zeigt den laufenden mit Link und behält alle Eingaben (Tasks 1, 2, 4, 5).
5. Konfiguration mit fehlenden oder ungewohnten Teilen (`known_series` als Liste, eine Regelgruppe fehlt): Bearbeiten stürzt nicht ab, unberührte Teile bleiben Zeichen für Zeichen gleich (Task 6).

## Dateien

| Datei | Aufgabe |
|---|---|
| `src/composables/useTranscodedFields.ts` (neu) | Name jeder Laufart, Spalten und Parameter für Liste und Laufseite |
| `src/lib/planLines.ts` (neu) | Zeilen hinzufügen ohne Doppelte, markierte Zeilen, zählen |
| `src/lib/approvals.ts` (neu) | Freigaben: was ist geändert, was wird gespeichert |
| `src/lib/configYaml.ts` (neu) | Änderungen ins vorhandene YAML übernehmen |
| `src/components/LinesField.vue` (neu) | Textfeld „ein Eintrag je Zeile“ |
| `src/components/ReportPanel.vue` (neu) | Zusammenfassung und Bericht eines Laufs |
| `src/components/AuditSection.vue` (neu) | eine Tabelle des Audits mit Auswahl und Sortierung |
| `src/components/SingleMovieGroups.vue` (neu) | Vorschläge für Einzel-Film-Ordner |
| `src/views/MoveTranscoded*.vue` | Zusammensetzung |

---

### Task 1: Läufe und Laufseite

**Files:**
- Create: `src/composables/useTranscodedFields.ts`
- Modify: `src/views/{MoveTranscodedRunsView,MoveTranscodedRunDetailView}.vue`, `src/components/ActiveRunNotice.vue`, `src/composables/{useRunDetailStream,useMoveTranscoded}.ts`, `src/lib/confirmRules.ts`, `src/locales/{de,en}.ts`
- Test: `src/views/transcodedRuns.test.ts`, `src/components/RunDetail.test.ts`

**Interfaces – Produces:**

```ts
export function useTranscodedFields(): {
  kindName: (kind: string) => string          // alle 13 Arten aus KINDS; unbekannte bleiben wie sie sind
  columns: ComputedRef<{ key: string; title: string; value: (run: RunHistoryEntry) => string }[]>   // Aktion
  details: (run: RunHistoryEntry) => { label: string; value: string }[]
  // Aktion, Nur Gruppen, Undo-Datei, Fehler von Lauf, Ziele („A → B“ je Gruppe), Flags; leere Werte entfallen
}
// ActiveRunNotice: props { module: HistoryModule }; bei move_transcoded lautet der Hinweis
// „Ein weiterer Lauf dieses Moduls startet erst, wenn dieser beendet ist.“
```

Die Namen der Laufarten ziehen von `confirm.kind` nach `transcoded.kind` um; `confirmRules` nutzt dieselben.

- [ ] **Step 1: Tests**

```ts
it('lists runs with their action instead of a source')      // scan → „Scan“, merge_apply → „Merge anwenden“
it('has a name for every kind of run')                      // Liste aller 13 Arten im Test
it('shows groups, undo file, targets and flags of a run')
it('repeats a scan right away and asks before an apply')    // verneint → kein POST
it('clears the history of this module')                     // DELETE /api/history?module=move_transcoded
it('shows output, cancel and repeat on the page of a run')
it('says that only one run of this module works at a time')
// RunDetail.test.ts, für alle CLI-Module:
it('keeps trying when the first request fails')             // 502 → nach 1 s erneut, Meldung verschwindet
it('does not repeat a first request the server rejected')   // 403 → eine Anfrage
```

- [ ] **Step 2:** `npm --prefix frontend run test` → FAIL.
- [ ] **Step 3: Implementieren.** `useMoveTranscoded` verliert `start`, `cancel`, `retry`, `loadRun`, `streamRun`, sobald Tasks 2, 4 und 5 umgestellt sind; in diesem Task entfallen die drei, die nur die Laufseiten nutzen. Der feste Text „Ungültige Lauf-ID.“ in `useRunDetailStream` entfällt, `notFound` genügt.
- [ ] **Step 4:** PASS, Build OK. Commit `feat(transcoded): show runs in the shared list and page`

---

### Task 2: Neuer Lauf

**Files:**
- Modify: `src/views/MoveTranscodedView.vue`, `src/locales/{de,en}.ts`
- Test: `src/views/transcodedForms.test.ts`

- [ ] **Step 1: Ist-Zustand am alten Formular festhalten** (vor dem Umbau grün):

```ts
it('scan, apply and undo send only their kind')             // { kind: 'scan' } …
it('undo sends the chosen file')                            // { kind: 'undo', undo_file: '/state/undo_002.txt' }
```

- [ ] **Step 2: Neue Tests**

```ts
it('explains scan, apply and undo next to their buttons')
it('opens the page of the new run, once')
it('asks before apply and undo and sends nothing when declined')
it('keeps the chosen undo file when the start fails')       // 409 → Meldung mit Grund
it('does not offer undo without an undo file')              // files: [] → Knopf gesperrt, Grund steht dabei
it('asks for a file when only archives exist')              // nur undo_NNN.txt → Auswahl nötig, Meldung am Feld
it('says when the undo files cannot be read and offers a retry')
it('points to a run that is still working')
```

- [ ] **Step 3: Umbauen.** Drei Abschnitte untereinander, je Titel, ein Satz Erklärung, Knopf: **Scan** (primär; „sucht neue Aufnahmen und schreibt den Plan; der bisherige Plan wird archiviert“), **Apply** (Warnfarbe; „verschiebt die Zeilen aus `to_be_moved.txt`“, Link zur Planseite), **Undo** (Warnfarbe, Dateiauswahl). Die aktuelle Undo-Datei ist der Eintrag, dessen Name nicht auf `undo_….txt` passt. Version und Config-Pfad stehen klein in der Fußzeile.
- [ ] **Step 4:** Tests aus Step 1 unverändert grün, neue grün, Build OK. Commit `feat(transcoded): explain and start scan, apply and undo`

---

### Task 3: Plan

**Files:**
- Create: `src/lib/planLines.ts`
- Modify: `src/views/MoveTranscodedPlanView.vue`, `src/locales/{de,en}.ts`
- Test: `src/lib/planLines.test.ts`, `src/views/transcodedPlan.test.ts`

**Interfaces – Produces:**

```ts
/** Hängt nur an, was fehlt. Mit # abgewählte Zeilen gelten als vorhanden. */
export function addLines(target: string, source: string): { text: string; added: number; present: number }
export function selectedLines(text: string, start: number, end: number): string   // ganze Zeilen, auch bei Teilmarkierung
export function countMoves(text: string): { active: number; disabled: number }    // Zeilen mit „|“; Kopfzeilen zählen nicht
```

- [ ] **Step 1: Tests**

```ts
// planLines
it('adds only lines that are missing')
it('does not bring back a line that was switched off with #')
it('takes whole lines for a partial selection')
it('does not take the next line when the selection ends at its start')
it('counts moves without header and comments')
// Seite
it('saves one file without touching unsaved edits in the other')      // PUT to_be_moved; moveplan-Änderung bleibt
it('cannot save a file that could not be read')
it('asks before replacing to_be_moved with the whole plan or with categories')
it('adds categories without duplicating lines and says how many were new')
it('replaces to_be_moved with the chosen categories')
it('offers every category of the server')                              // zehn Dateien, auch org_dok, org_unterhaltung
it('adds the marked lines and says when nothing is marked')
it('asks before leaving with unsaved edits')
it('keeps the text and names the reason when saving fails')
it('says that there is no plan yet')                                   // beide Dateien leer → Hinweis auf Scan
```

- [ ] **Step 2:** FAIL.
- [ ] **Step 3: Umbauen.** Zuerst `to_be_moved.txt` („Wird beim Apply verschoben“, mit Zähler) samt `SaveBar`, darunter „Zeilen übernehmen“ (Kategorien: „Hinzufügen“ und „Nur diese verwenden“; ganzer Plan), zuletzt `moveplan.txt` („Ergebnis des Scans“) mit eigener `SaveBar`. Übernehmen ändert nur den Text; gespeichert wird ausdrücklich. Jede Datei hat ihr eigenes `useStored`. Kategorien heißen lesbar, z. B. „Krimi (`moveplan_krimi`)“ und „Umsortieren: Krimi (`moveplan_org_krimi`)“.
- [ ] **Step 4:** PASS, Build OK. Commit `fix(transcoded): keep unsaved plan edits and never duplicate lines`

---

### Task 4: Audit

**Files:**
- Create: `src/lib/approvals.ts`, `src/components/AuditSection.vue`
- Modify: `src/views/MoveTranscodedAuditView.vue`, `src/locales/{de,en}.ts`
- Test: `src/lib/approvals.test.ts`, `src/views/transcodedAudit.test.ts`

**Interfaces – Produces:**

```ts
/** Freigaben, die ein Abschnitt speichert: seine Auswahl plus die gespeicherten aller anderen. */
export function sectionApproval(rows: ReclassifyRow[], section: ReclassifyRow[], selected: Set<string>, saved: Set<string>): string[]
export function isChanged(rows: ReclassifyRow[], selected: Set<string>, saved: Set<string>): boolean
// AuditSection: props { title; rows; selected: Set<string>; busy }, emits select(ids: string[], on: boolean), save()
```

- [ ] **Step 1: Ist-Zustand festhalten** (vor dem Umbau grün):

```ts
it('saves all approvals as rows with ids')                  // PUT { rows: [{ id: 'a' }, …] }
it('saves one section and keeps the approvals of the others')
it('starts audit, apply, undo and retry with their kind')   // retry: { kind: 'reclassify_retry', retry_run: '12' }
```

- [ ] **Step 2: Neue Tests**

```ts
it('cannot move while the selection differs from the saved approvals')   // Knopf gesperrt, Grund sichtbar
it('cannot move after a newer report until the approvals are saved again')   // stale: true
it('names the number of saved approvals on the move button')
it('selects the filtered rows of a section with one button')             // „Sichtbare auswählen (n)“, spec „Audit“
it('keeps selected rows that the filter hides and says so')
it('sorts by every column with the keyboard')                            // aria-sort bleibt
it('says to run an audit only when there is no report')                  // 404; 422 zeigt den Grund
it('shows error logs and undo files without a report')
it('does not offer undo without an undo file')
it('asks before leaving with unsaved approvals')
it('keeps the selection when saving fails')
```

- [ ] **Step 3: Umbauen.** Der Weg steht oben als drei Schritte: Audit starten → Freigaben speichern → Moves ausführen. Bericht, Fehlerprotokolle und Undo-Dateien laden unabhängig. Unter 600 px wird jede Zeile zur Karte. Alle gefilterten Zeilen stehen weiter auf einer Seite, damit „Sichtbare“ stimmt. Mit 2.000 erzeugten Zeilen messen; braucht das Anzeigen über 1 s, `v-data-table-virtual` verwenden und das Ergebnis im Ledger festhalten.
- [ ] **Step 4:** Tests aus Step 1 unverändert grün, neue grün, Build OK. Commit `fix(transcoded): move only what is approved and saved`

---

### Task 5: Duplikate

**Files:**
- Create: `src/components/{ReportPanel,SingleMovieGroups}.vue`
- Modify: `src/views/MoveTranscodedDuplicatesView.vue`, `src/lib/confirmRules.ts`, `src/locales/{de,en}.ts`
- Test: `src/views/transcodedForms.test.ts`, `src/lib/confirmRules.test.ts`

- [ ] **Step 1: Ist-Zustand festhalten** (vor dem Umbau grün):

```ts
it('merge sends the trimmed group filter')                  // ' Tatort ' → only: 'Tatort'; geleert → kein only
it('collapse never sends the group filter')
it('sends the chosen groups with their targets')            // { kind: 'single_movie_apply', targets: { id: 'Ziel' } }
```

- [ ] **Step 2: Neue Tests**

```ts
it('checks before it changes: apply stands next to its dry run')
it('shows the chosen groups and targets in the question')        // höchstens 10, danach „und 3 weitere“
it('names the group whose target is empty')                      // Meldung am Feld, kein POST
it('names the number of chosen groups on the button')            // 0 → gesperrt
it('keeps chosen groups when the suggestions are loaded again')  // eigenes Ziel bleibt, wenn es von Hand geändert wurde
it('says when a report cannot be read instead of claiming there is none')
it('says that the language model may take a while and stays usable')
it('points to a run that is still working')
```

- [ ] **Step 3: Umbauen** in drei Abschnitte: Merge (Gruppenfilter, Prüfen, Anwenden, letzter Bericht), Collapse (Prüfen, Anwenden, letzter Bericht), Einzel-Film-Ordner. Der Filter steht damit nur noch dort, wo er wirkt. Berichte sind einklappbar. `useMoveTranscoded.start` entfällt.
- [ ] **Step 4:** Tests aus Step 1 unverändert grün, neue grün, Build OK. Commit `feat(transcoded): group merge, collapse and single movie folders`

---

### Task 6: Einstellungen

**Files:**
- Create: `src/lib/configYaml.ts`, `src/components/LinesField.vue`
- Modify: `src/views/MoveTranscodedConfigView.vue`, `src/components/MoveTranscodedConfigEditor.vue`, `src/locales/{de,en}.ts`
- Test: `src/lib/configYaml.test.ts`, `src/components/configEditors.test.ts`

**Interfaces – Produces:**

```ts
/** Ersetzt im Originaltext nur geänderte Schlüssel der obersten Ebene; entfernt, was in `after` fehlt. */
export function applyConfigChanges(yaml: string, before: Record<string, unknown>, after: Record<string, unknown>): string
// LinesField: v-model string[]; props { label; hint? }. Der getippte Text bleibt während der Eingabe stehen.
```

- [ ] **Step 1: Tests**

```ts
// configYaml, mit src/avior_dedup/move_transcoded/default_config.yaml als Vorlage
it('changes nothing when nothing was edited')               // Text Zeichen für Zeichen gleich
it('keeps comments when one value changes')
it('reads back exactly the edited values')                  // parse(result) entspricht after, für jeden Schlüssel einmal geändert
it('removes a key the server no longer knows')              // searches_xml
// Editor
it('keeps known_series as a list when it was one')
it('lets me type a new line and an = sign')                 // Eingabe „Tatort =“ bleibt stehen
it('can edit a rule group that is missing in the file')     // heute Absturz
it('does not save an empty number')                         // pool_min_occurrences leer → Meldung am Feld
it('names every setting and keeps its key visible')
it('cannot save after a failed load')
it('asks before switching between form and YAML with unsaved edits')
it('asks before leaving with unsaved edits')
it('checks and saves YAML and shows the reason of the server')
```

- [ ] **Step 2:** FAIL → implementieren mit `parseDocument` aus `yaml` → PASS. Pfadfelder bleiben Textfelder, weil sie Pfade im Container oder relativ zu `media_root` enthalten.
- [ ] **Step 3:** Build OK. Commit `fix(transcoded): keep comments and unsaved edits in the settings`

---

### Task 7: Reste aus Paket 3

**Files:** `src/composables/useJobRun.ts`, `src/components/{JobRunDetail,JobForm,SearchMoveForm}.vue`, `src/locales/{de,en}.ts` samt Tests

- [ ] **Step 1: Tests**

```ts
it('does not claim that matches are gone while they are loading')
it('repeats the warning about ignored directories next to the start button')   // Dedup, Search & Move
it('says that recordings with a wrong duration also go to the error target')
```

- [ ] **Step 2:** FAIL → umsetzen → PASS. Commit `fix(frontend): clear up remaining hints of dedup and search & move`

---

### Task 8: Gesamtprüfung

- [ ] **Step 1: Übersetzung vollständig:** `hardcoded.test.ts` prüft statt einer Liste alle `.vue`-Dateien unter `src`; keine Ausnahme außer Suchbeispielen in `<code>`. Nicht mehr benutzte Schlüssel entfernen.
- [ ] **Step 2: Browser**, beide Sprachen, hell und dunkel, Desktop und 390 px: alle Seiten aller Module ohne Konsolenfehler, Querscrollen und Texte der anderen Sprache.
- [ ] **Step 3: Echte Läufe** auf einem Wegwerf-Ordner aus erzeugten Dateien, eigener Server, eigene Konfiguration, ohne Sprachmodell: Scan → Kategorie wählen → Apply → Undo; Audit-Freigabe mit erzeugtem Bericht → Moves → Undo; Einzel-Film-Ordner. Nach jedem Lauf Dateien auf der Platte mit der Anzeige vergleichen. Merge und Collapse brauchen ein Dateisystem mit Groß-/Kleinschreibung: in einem Container prüfen; ist keiner verfügbar, nur den Abbruch unter Windows prüfen und das im Bericht nennen.
- [ ] **Step 4: Störungen:** Neuladen, zweiter Tab, Abbruch, Serverneustart während eines Laufs, zweiter Start während eines Laufs, ungültige Konfiguration.
- [ ] **Step 5:** Python-Suite, Vitest, Build → PASS. README anpassen, Spec-Status auf „umgesetzt“. Commit `docs: record move transcoded package`

## Eigene Festlegungen zur Kontrolle

1. „Moves ausführen“ im Audit ist gesperrt, solange die Auswahl nicht gespeichert ist. Es speichert nicht automatisch.
2. Auf der Planseite steht `to_be_moved.txt` oben, weil Apply nur diese Datei nimmt. Übernehmen speichert nicht mehr sofort.
3. Neu ist „Nur diese verwenden“: ersetzt `to_be_moved` durch die gewählten Kategorien. Ohne das wäre „Hinzufügen“ direkt nach einem Scan immer wirkungslos.
4. Die drei offenen Kleinigkeiten aus Paket 3 und der Wiederholversuch auf den übrigen Laufseiten sind enthalten.
