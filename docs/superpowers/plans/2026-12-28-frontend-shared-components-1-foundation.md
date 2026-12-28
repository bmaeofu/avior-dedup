# Schritt 3, Paket 1: Grundlage – Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Backend-Ergänzungen, einheitliche Feldvorgaben und die gemeinsamen Lauf- und Speicher-Bausteine, erprobt an den Scraper-Läufen und den Einstellungsseiten.

**Architecture:** Der Server verknüpft Läufe (`run_id`) mit Jobs im Arbeitsspeicher (`job_id`), ohne die Jobs selbst zu ändern. Im Frontend ersetzen `RunList` und `RunDetail` kopierte Ansichten; die Scraper-Läufe sind der erste Nutzer. Eine gemeinsame Speichern-Leiste sperrt das Speichern nach Ladefehlern.

**Tech Stack:** FastAPI, SQLite, pytest; Vue 3.5, Vuetify 3.12, vue-i18n 11, vitest 5; neu: `@vue/test-utils`

**Spec:** `docs/superpowers/specs/2026-12-28-frontend-shared-components-design.md`

## Global Constraints

- Keine Änderung am Datenbankschema und keine an Scan-, Verschiebe- oder Löschlogik.
- Bestehende Antwortfelder (`job_id`) bleiben unverändert.
- Neue Texte stehen in `de.ts` und `en.ts`; Lauf statt Job.
- Jedes Starten und Wiederholen geht durch `confirmStart`.
- Zeiten vom Server werden ohne Zeitzonen-Umrechnung angezeigt.
- Pakete mit dem lokalen pnpm 11 installieren, Lockfile mit `npx pnpm@10.33.0 install --frozen-lockfile` in einer Kopie prüfen.
- Browserprüfungen nur gegen eine Testkonfiguration außerhalb des Repos; schreibende Anfragen werden abgefangen.
- Branch `feat/frontend-shared-foundation`; Commits enden mit der vorgegebenen `Co-Authored-By`-Zeile.
- `PageCard` und `PathField` aus der Spec entstehen erst in Paket 2 mit ihrem ersten Nutzer.

## Review Focus

1. Verlauf löschen, während ein Lauf arbeitet: Zeile und Log des Laufs bleiben, sein Ergebnis wird danach gespeichert (Task 1).
2. Laden der Templates schlägt fehl: Speichern ist gesperrt, die Datei bleibt unverändert (Task 3).
3. Sehr langes Log, Nutzer liest weiter oben: neue Zeilen verschieben die Ansicht nicht (Task 4).
4. Wechsel von `/scraper/runs/4` zu `/scraper/runs/5` nach „Wiederholen“: keine Zeilen des alten Laufs (Task 6).
5. Unbekannte oder ungültige Laufnummer in der Adresse: klare Meldung statt endlosem „wird geladen“ (Task 6).

## Dateien

| Datei | Aufgabe |
|---|---|
| `src/avior_dedup/server/{history,server,searchmove_routes}.py` | Ergänzungen 1 bis 4 |
| `tests/test_server_run_links.py` (neu) | Tests dazu |
| `frontend/src/lib/modules.ts` (neu) | API- und Seitenpfade je Modul |
| `frontend/src/composables/{useFormat,useUnsavedChanges,useModuleRuns}.ts` (neu) | Formatierung, Rückfrage beim Verlassen, Lauf-Aktionen |
| `frontend/src/components/{SaveBar,RunStatus,RunLog,RunList,RunDetail}.vue` (neu) | Bausteine |
| `frontend/src/test/mount.ts` (neu) | Montiert Komponenten mit Vuetify, Router und i18n |

---

### Task 1: Backend verknüpft Läufe und Jobs

**Files:**
- Modify: `src/avior_dedup/server/history.py` (`clear_runs`), `src/avior_dedup/server/server.py` (`_start_dedup_job`, `create_job`, `clear_history`, `rerun_from_history`, Zusammenfassung in `_run_job`, neuer Endpunkt), `src/avior_dedup/server/searchmove_routes.py`
- Test: `tests/test_server_run_links.py`, `tests/test_server_history.py`

**Interfaces – Produces:**

```python
# server.py und searchmove_routes.py
def start_searchmove_job(req: SearchMoveRequest) -> tuple[str, int]   # (job_id, run_id)
def _start_dedup_job(req: JobRequest) -> tuple[str, int]
def job_id_for_run(run_id: int) -> str | None                          # searchmove_routes.py
```

| Endpunkt | Antwort |
|---|---|
| `GET /api/history/{run_id}` | `{"run": {…}, "job_id": str \| null}`, unbekannt → 404 |
| `POST /api/jobs`, `POST /api/searchmove/jobs`, `POST /api/history/{id}/rerun` | `{"job_id": str, "run_id": str}` |
| `DELETE /api/history[?module=]` | `{"deleted": int}`, ohne Läufe mit Status `running` |

Bei Add Rating, Scraper und Move Transcoded ist `run_id` gleich `job_id`; `GET /api/history/{id}` liefert dort `job_id: null`.

- [ ] **Step 1: Tests schreiben.** Fixture wie `spa_server` in `tests/test_server_config_safety.py`; der `_executor` beider Module wird durch eine Attrappe ersetzt, deren `submit` nichts ausführt, damit kein Lauf startet.

```python
def test_start_returns_run_id_and_history_links_the_job(client):
    started = client.post("/api/jobs", json={"mode": "f", "source": "/s", "target": "/t"}).json()
    linked = client.get(f"/api/history/{started['run_id']}").json()
    assert linked["job_id"] == started["job_id"]
    assert linked["run"]["module"] == "dedup"

def test_searchmove_start_is_linked(client): ...      # gleich, POST /api/searchmove/jobs, mode "test"
def test_rerun_returns_run_id(client): ...            # neue run_id != alte, history verknüpft den neuen Job
def test_unknown_run_is_404(client): ...
def test_run_without_job_in_memory_has_no_job_id(client): ...   # history.record_run direkt → job_id is None
def test_dedup_summary_keeps_action_sizes(...): ...   # _run_job mit leerem Quellordner in tmp_path, mode "f" → "action_sizes" in summary
```

In `test_server_history.py`: `test_clear_runs_by_module` beendet seine Läufe vorher mit `finish_run`; neu:

```python
@pytest.mark.parametrize("module", ["scraper", None])
def test_clear_keeps_running_runs_and_their_log(history, module):
    done = history.record_run("scraper", "run", {})
    history.finish_run(done, "completed")
    active = history.record_run("scraper", "run", {})
    history.append_run_log(active, "zeile")
    assert history.clear_runs(module) == 1
    assert history.list_run_log(active) == ["zeile"]
    history.finish_run(active, "completed", {"n": 1})
    assert history.get_run(active)["summary"] == {"n": 1}
```

Ebenso `test_clear_runs_removes_log_lines_for_module` in `tests/test_add_rating_history.py` anpassen, falls der Lauf dort noch läuft.

- [ ] **Step 2:** `.venv/Scripts/python.exe -m pytest tests/test_server_run_links.py tests/test_server_history.py -q` → FAIL.
- [ ] **Step 3: Implementieren.** `clear_runs` löscht Log-Zeilen und Läufe in derselben Transaktion mit derselben Bedingung `status != 'running'`. Der neue GET-Endpunkt steht vor dem SPA-Fallback.
- [ ] **Step 4:** Ganze Suite → PASS.
- [ ] **Step 5:** Commit `feat(server): link history runs to jobs and keep active runs when clearing`

---

### Task 2: Feldvorgaben, Formatierung, Testhilfe

**Files:**
- Create: `src/composables/useFormat.ts`, `src/test/mount.ts`, `src/vuetify.ts`
- Modify: `package.json`, `pnpm-lock.yaml`, `src/main.ts`, alle `.vue`-Dateien mit jetzt überflüssigen Angaben
- Test: `src/composables/useFormat.test.ts`

**Interfaces – Produces:**

```ts
// vuetify.ts: export const vuetify = createVuetify({ … })   – aus main.ts herausgelöst
// useFormat.ts
export function useFormat(): {
  dateTime(value: string | null | undefined): string   // leer → '–', unlesbar → unverändert
  number(value: number): string
  fileSize(bytes: number): string
}
// test/mount.ts
export function mountApp(component: Component, options?: { props?: object; slots?: object; path?: string }):
  Promise<VueWrapper>
```

- [ ] **Step 1:** `pnpm add -D @vue/test-utils`; Lockfile prüfen wie in den Constraints.
- [ ] **Step 2: Tests**

```ts
it.each([['de', '28.12.2026, 16:53:38'], ['en', '12/28/2026, 4:53:38 PM']])('%s date', …)  // '2026-12-28 16:53:38'
it('shows a dash without a date and keeps unreadable values')      // null → '–', 'gestern' → 'gestern'
it.each([['de', '12.345'], ['en', '12,345']])('%s number', …)
it.each([['de', '1,50 GB'], ['en', '1.50 GB']])('%s size', …)      // 1.5 * 1024 ** 3
```

Leerzeichen vor `PM` normalisieren (`\u202f` → Leerzeichen); `en` nutzt `en-US`.

- [ ] **Step 3:** Test → FAIL, implementieren, → PASS.
- [ ] **Step 4: Vorgaben** in `vuetify.ts`:

```ts
defaults: {
  VTextField: FIELD, VTextarea: FIELD, VSelect: FIELD, VCombobox: FIELD,   // { variant: 'outlined', density: 'compact' }
  VCheckbox: { density: 'compact' },
  VTable: { density: 'compact' },
  VBtn: { class: 'text-none' },
}
```

  Gleichlautende Angaben an diesen Komponenten in den `.vue`-Dateien entfernen; abweichende (`variant="plain"` in `ListEditor`) bleiben.
- [ ] **Step 5: Browser:** Auf `/`, `/searchmove`, `/addrating`, `/scraper`, `/movetranscoded/config`, `/movetranscoded/plan` und `/movetranscoded/audit` sind alle Felder umrandet und kein Knopf ist in Großbuchstaben; keine abgeschnittenen Beschriftungen bei 390 px.
- [ ] **Step 6:** Test und Build → PASS. Commit `feat(frontend): unify field styles and formatting`

---

### Task 3: Speichern-Leiste und Schutz ungespeicherter Änderungen

**Files:**
- Create: `src/components/SaveBar.vue`, `src/composables/useUnsavedChanges.ts`
- Modify: `src/composables/useConfig.ts`, `src/components/{ConfigEditor,TemplateEditor}.vue`, `src/locales/{de,en}.ts`
- Test: `src/composables/useUnsavedChanges.test.ts`, `src/components/TemplateEditor.test.ts`, `src/components/ConfigEditor.test.ts`

**Interfaces – Produces:**

```ts
// SaveBar: props { dirty: boolean; loaded: boolean; saving?: boolean; saved?: boolean }, emits save, discard, Slot default (Zusatzknöpfe links)
//   Speichern aktiv nur bei loaded && dirty; Verwerfen nur bei dirty
// useUnsavedChanges(dirty: Ref<boolean>): void
//   onBeforeRouteLeave mit confirm(confirm.discard.*, textLeave), dazu beforeunload solange dirty
// useConfig(name) liefert zusätzlich loaded: Ref<boolean>; nach save() entspricht data dem Gespeicherten
```

Neue Texte: `common.save` Speichern/Save, `common.discard` Verwerfen/Discard, `common.saved` Gespeichert/Saved, `confirm.discard.textLeave` „Es gibt ungespeicherte Änderungen. Beim Verlassen der Seite gehen sie verloren.“ / “There are unsaved changes. Leaving the page discards them.”

- [ ] **Step 1: Tests**

```ts
// TemplateEditor.test.ts, ConfigEditor.test.ts (fetch gefälscht)
it('cannot save after a failed load')        // GET 500 → Speichern gesperrt, auch nach „Vorlage hinzufügen“; kein PUT
it('saves edits and is clean afterwards')    // GET ok, ändern → aktiv, Klick → ein PUT mit dem geänderten Inhalt, danach gesperrt
it('discard restores the loaded content')
// useUnsavedChanges.test.ts
it('stays on the page when leaving is declined')   // router.push, settle(false) → Adresse unverändert
it('leaves without a question when nothing changed')
```

- [ ] **Step 2:** Test → FAIL.
- [ ] **Step 3: Implementieren.** `dirty` vergleicht `JSON.stringify` von Arbeitskopie und `data`. Der Watcher in `ConfirmDialog` auf `route.fullPath` beantwortet offene Fragen erst nach einem Seitenwechsel; die Rückfrage im Guard läuft davor und wird dadurch nicht geschlossen.
- [ ] **Step 4:** Test und Build → PASS. Browser: Reiterwechsel innerhalb der Einstellungen behält Änderungen; Wechsel zu „Läufe“ fragt nach.
- [ ] **Step 5:** Commit `fix(frontend): block saving after failed loads and guard unsaved settings`

---

### Task 4: Status und Log

**Files:**
- Create: `src/components/RunStatus.vue`, `src/components/RunLog.vue`
- Modify: `src/locales/{de,en}.ts`
- Test: `src/components/RunLog.test.ts`, `src/components/RunStatus.test.ts`

**Interfaces – Produces:** `RunStatus` props `{ status: string }`; `RunLog` props `{ lines: string[]; running: boolean }`.

| Status | Text de / en | Farbe | Symbol |
|---|---|---|---|
| `running` | Läuft / Running | info | `mdi-progress-clock` |
| `completed` | Abgeschlossen / Completed | success | `mdi-check` |
| `failed` | Fehlgeschlagen / Failed | error | `mdi-alert-circle` |
| `cancelled` | Abgebrochen / Cancelled | warning | `mdi-cancel` |
| anderer | unverändert | grau | `mdi-help-circle` |

- [ ] **Step 1: Tests**

```ts
it.each(…)('%s is named in both languages')           // Tabelle oben, unbekannter Wert bleibt lesbar
it('follows new lines while at the end')              // scrollTop = scrollHeight - clientHeight → nach neuer Zeile am Ende
it('stays put when the user scrolled up')             // scrollTop 0 → bleibt 0, Knopf „Zum Ende“ sichtbar
it('jumps back to the end')                           // Klick → am Ende, Knopf weg
it('says whether output is still expected')           // leer: running → „Noch keine Ausgabe.“, sonst „Keine Ausgabe.“
```

  Maße im Test über `Object.defineProperty` an `scrollHeight`/`clientHeight` setzen. „Am Ende“ heißt höchstens 24 px Abstand.
- [ ] **Step 2:** FAIL → implementieren → PASS.
- [ ] **Step 3:** Commit `feat(frontend): add shared run status and log`

---

### Task 5: Laufliste, zuerst beim Scraper

**Files:**
- Create: `src/lib/modules.ts`, `src/composables/useModuleRuns.ts`, `src/components/RunList.vue`
- Modify: `src/composables/useRunHistoryList.ts` (`clear`), `src/views/ScraperRunsView.vue`, `src/locales/{de,en}.ts`
- Test: `src/components/RunList.test.ts`

**Interfaces:**
- Consumes: `confirmStart`, `useConfirm`, `useFormat`, `RunStatus`, `run_id` aus Task 1.
- Produces:

```ts
// lib/modules.ts
export const MODULE_PATHS: Record<HistoryModule, { api: string; page: string }>
//   dedup: '/api', ''  · searchmove: '/api/searchmove', '/searchmove' · add_rating: '/api/addrating', '/addrating'
//   scraper: '/api/scraper', '/scraper' · move_transcoded: '/api/movetranscoded', '/movetranscoded'
// useModuleRuns.ts
export function useModuleRuns(module: HistoryModule): {
  repeat(run: RunHistoryEntry, mode?: string): Promise<number | null>   // null = Rückfrage verneint
  cancel(runId: number): Promise<void>                                  // DELETE {api}/runs/{id}
}
// RunList.vue
props: {
  module: HistoryModule
  columns: { key: string; title: string; value: (run: RunHistoryEntry) => string }[]
  details: (run: RunHistoryEntry) => { label: string; value: string }[]
  repeatModes?: { title: string; value: string }[]     // vorhanden → Menü statt direktem Start
  clearHint?: string                                   // Zusatzsatz im Löschdialog
}
```

- [ ] **Step 1: Tests**

```ts
it('shows a run with status, time and module columns')
it('expands the parameters of one run')
it('repeats a run and opens the new one')              // POST /api/history/4/rerun → Adresse /scraper/runs/9
it('asks before repeating a run that changes files')   // module 'dedup', Modus 'm': verneint → kein POST
it('sends the mode chosen in the menu')                // repeatModes → body { mode: 'f' }
it('cannot repeat a running run')
it('clears the history after a question')              // verneint → kein DELETE; bejaht → DELETE ?module=scraper, Liste neu geladen
it('polls only while a run is active')                 // 5000 ms
it('shows an error and keeps the list when a refresh fails')
```

- [ ] **Step 2:** FAIL.
- [ ] **Step 3: Implementieren.** Unter 600 px (`useDisplay().xs`) Karten statt Tabelle. Zeilenklick öffnet die Detailseite, Knöpfe darin nicht; die Nummer ist ein echter Link. Löschdialog: „Verlauf löschen?“ / „Beendete Läufe werden aus der Liste entfernt. Laufende bleiben stehen. Medien-, Log- und Undo-Dateien bleiben unberührt.“, beim Scraper zusätzlich „Auch die Seite „Ergebnisse“ wird geleert.“, Knopf „Löschen“ rot.
- [ ] **Step 4:** `ScraperRunsView` besteht nur noch aus `RunList` mit Spalten Quelle und Ausgabedatei, Details Flags.
- [ ] **Step 5:** Test und Build → PASS. Browser: `/scraper/runs` in beiden Sprachen, bei 390 px ohne Querscrollen.
- [ ] **Step 6:** Commit `feat(scraper): show runs in the shared run list`

---

### Task 6: Detailseite, zuerst beim Scraper

**Files:**
- Create: `src/components/RunDetail.vue`
- Modify: `src/views/ScraperRunDetailView.vue`, `src/composables/{useModuleRuns,useScraper,useRunDetailStream}.ts`, `src/locales/{de,en}.ts`
- Test: `src/components/RunDetail.test.ts`

**Interfaces – Produces:**

```ts
// useModuleRuns zusätzlich (Module mit Log): load(runId), stream(runId, …) mit den Signaturen, die useRunDetailStream erwartet
// useRunDetailStream liefert zusätzlich reconnecting: Ref<boolean>
// RunDetail.vue
props: { module: 'add_rating' | 'scraper' | 'move_transcoded'; runId: number; details: (run: RunHistoryEntry) => { label: string; value: string }[] }
```

- [ ] **Step 1: Tests**

```ts
it('streams a running run and offers cancel')             // Zeilen erscheinen, „Abbrechen“ sichtbar, „Wiederholen“ nicht
it('shows a finished run and offers repeat')
it('switches to the final status without a reload')
it('starts clean when the run id changes')                // 4 → 5: keine Zeile von 4, WebSocket von 4 geschlossen
it('names an unknown run')                                // 404 → „Dieser Lauf ist nicht mehr vorhanden.“, Link zur Liste
it('names an invalid run id')                             // NaN → gleiche Meldung, kein fetch
it('says that it reconnects and keeps the run running')
it('reports a failed cancel')                             // „Der Abbruch hat den Server nicht erreicht. Der Lauf arbeitet möglicherweise weiter.“
```

- [ ] **Step 2:** FAIL → implementieren → PASS. Fehler vom Server erscheinen als „Der Lauf konnte nicht geladen werden: …“.
- [ ] **Step 3:** `ScraperRunDetailView` nutzt `RunDetail`. Aus `useScraper` entfallen `cancel`, `retry`, `loadRun`, `streamRun`; `grep -rn "useScraper()" src` zeigt keine Nutzer dieser Funktionen mehr.
- [ ] **Step 4:** Test und Build → PASS. Commit `feat(scraper): show run details in the shared layout`

---

### Task 7: Gesamtprüfung

- [ ] **Step 1: Fester-Text-Test** `src/locales/hardcoded.test.ts`: meldet in `RunList`, `RunDetail`, `RunLog`, `RunStatus`, `SaveBar`, `ConfirmDialog` und den zwei Scraper-Laufansichten feste Texte in `label`, `hint`, `placeholder`, `title`, `aria-label`. Die Dateiliste wächst mit jedem Paket. Gegenprobe: ein eingesetztes `title="Test"` lässt ihn fehlschlagen.
- [ ] **Step 2: Browser:** Alle Seiten beider Sprachen am Desktop und bei 390 px, hell und dunkel: keine Konsolenfehler, kein Querscrollen der Seite.
- [ ] **Step 3:** Python-Suite, Vitest, Build und Lockfile-Prüfung → PASS.
- [ ] **Step 4:** Spec-Status auf „freigegeben, Paket 1 umgesetzt“ setzen. Commit `docs: record foundation package of shared frontend components`
