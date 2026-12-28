# Frontend-Bedienfehler und Zweisprachigkeit – Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Sieben Bedienfehler beheben und die App-Hülle zwischen Deutsch und Englisch umschaltbar machen.

**Architecture:** Eine reine Regel-Funktion entscheidet, welche Starts eine Rückfrage brauchen; ein einziger Dialog in `App.vue` stellt sie. `useJob` verbindet sich nach Abbrüchen neu und richtet sich nach der HTTP-Antwort. Texte der Hülle liegen in typisierten Sprachdateien für `vue-i18n`.

**Tech Stack:** Vue 3.5, Vuetify 3.12, vue-router 4, TypeScript 5.9, Vite 8; neu: `vue-i18n` 11, `vitest` 5, `happy-dom`

**Spec:** `docs/superpowers/specs/2026-12-28-frontend-fixes-and-i18n-design.md`

## Global Constraints

- Nur `frontend/` und Doku ändern, kein Backend.
- Adressen (`/history`, `/scraper/runs` …) bleiben gleich.
- Modulnamen bleiben in beiden Sprachen gleich.
- Unbekannte Modi fragen sicherheitshalber nach.
- Pakete nur mit `npx pnpm@10.33.0` installieren (lokal liegt pnpm 11); `pnpm-lock.yaml` mit committen, `pnpm-workspace.yaml` nicht verändern.
- Kein Test und keine Browserprüfung startet Jobs gegen echte Verzeichnisse. Browserprüfungen laufen mit eigenem `AVIOR_DEDUP_CONFIG_DIR`, `AVIOR_DEDUP_MOVE_TRANSCODED_CONFIG` und `AVIOR_DEDUP_FRONTEND_DIST` außerhalb des Repos.
- Arbeit auf Branch `feat/frontend-fixes-i18n`; Commits enden mit der vorgegebenen `Co-Authored-By`-Zeile.
- Alle Befehle laufen in `frontend/`, wenn nichts anderes dasteht.

## Review Focus

1. Doppelklick auf Start oder Bestätigen: es startet genau ein Job (Task 1).
2. Browser-Zurück bei offenem Dialog: Dialog schließt, kein Job startet (Task 1).
3. Abgekürzte Flags wie `--remove-rat`, die argparse akzeptiert: Rückfrage erscheint trotzdem (Task 1).
4. „Neuer Job“ während einer laufenden Statusabfrage: die alte Antwort überschreibt den neuen Zustand nicht (Task 3).
5. Server beim Laden der Seite kurz nicht erreichbar: der gemerkte Dedup-Job geht nicht verloren (Task 3).

## Dateien

| Datei | Aufgabe |
|---|---|
| `src/lib/confirmRules.ts` (neu) | Regel und Dialogtexte je Modul/Modus |
| `src/composables/useConfirm.ts` (neu) | Dialogzustand, Promise |
| `src/components/ConfirmDialog.vue` (neu) | Darstellung |
| `src/composables/useJob.ts` | Wiederverbindung |
| `src/App.vue`, `src/layouts/ModuleLayout.vue` | Menü, Tabs, Umschalter, Titel |
| `src/i18n.ts`, `src/locales/de.ts`, `src/locales/en.ts` (neu) | Sprache |
| `src/moduleNav.ts`, `src/router.ts` | Schlüssel statt Texte |

---

### Task 1: Rückfrage-Regel und Dialog

**Files:**
- Create: `src/lib/confirmRules.ts`, `src/composables/useConfirm.ts`, `src/components/ConfirmDialog.vue`
- Modify: `package.json`, `pnpm-lock.yaml`, `vite.config.ts`, `src/App.vue`
- Test: `src/lib/confirmRules.test.ts`, `src/composables/useConfirm.test.ts`

**Interfaces – Produces:**

```ts
// confirmRules.ts
export type HistoryModule = 'dedup' | 'searchmove' | 'add_rating' | 'scraper' | 'move_transcoded'
export function needsConfirm(module: HistoryModule, mode: string, flags?: string[]): boolean
/** true = starten; fragt nur nach, wenn needsConfirm es verlangt */
export function confirmStart(module: HistoryModule, mode: string, params?: Record<string, unknown>): Promise<boolean>

// useConfirm.ts – Zustand auf Modulebene, von allen Aufrufern geteilt
export interface ConfirmOptions {
  title: string
  text?: string
  details?: { label: string; value: string }[]
  confirmLabel: string
  danger?: boolean
}
export function useConfirm(): {
  current: Readonly<Ref<ConfirmOptions | null>>
  confirm(options: ConfirmOptions): Promise<boolean>
  settle(ok: boolean): void
}
```

- [ ] **Step 1:** Branch anlegen, `npx pnpm@10.33.0 add -D vitest happy-dom`, Skript `"test": "vitest run"`. In `vite.config.ts` `defineConfig` aus `vitest/config` importieren und `test: { environment: 'happy-dom' }` setzen.

- [ ] **Step 2: Tests schreiben**

```ts
// confirmRules.test.ts
const ASK: [HistoryModule, string][] = [
  ['dedup', 'm'], ['searchmove', 'move'], ['searchmove', 'delete'],
  ...['apply', 'undo', 'merge_apply', 'collapse_apply', 'single_movie_apply',
    'reclassify_apply', 'reclassify_retry', 'reclassify_undo']
    .map((k): [HistoryModule, string] => ['move_transcoded', k]),
  ['dedup', 'neu'], ['searchmove', 'neu'], ['move_transcoded', 'neu'],
]
const SILENT: [HistoryModule, string][] = [
  ['dedup', 'f'], ['searchmove', 'test'], ['searchmove', 'copy'],
  ...['scan', 'merge_check', 'collapse_check', 'single_movie_check', 'reclassify_audit']
    .map((k): [HistoryModule, string] => ['move_transcoded', k]),
  ['add_rating', 'run'], ['scraper', 'run'],
]
it.each(ASK)('%s/%s fragt nach', (m, mode) => expect(needsConfirm(m, mode)).toBe(true))
it.each(SILENT)('%s/%s startet sofort', (m, mode) => expect(needsConfirm(m, mode)).toBe(false))
it.each(['--remove-ratings', '--remove-orphan-md', '--remove-rat'])('add_rating %s fragt nach',
  (flag) => expect(needsConfirm('add_rating', 'run', ['--recursive', flag])).toBe(true))
it('--recursive fragt nicht', () =>
  expect(needsConfirm('add_rating', 'run', ['--recursive'])).toBe(false))
it('delete nennt Quelle, ist rot und heißt Löschen', async () => {
  const { current, settle } = useConfirm()
  const answer = confirmStart('searchmove', 'delete', { source: '/a', dest: '/b' })
  expect(current.value).toMatchObject({ danger: true, confirmLabel: 'Löschen' })
  expect(current.value!.details).toEqual([{ label: 'Quelle', value: '/a' }])
  settle(false)
  expect(await answer).toBe(false)
})

// useConfirm.test.ts
it('zweites settle bleibt wirkungslos')          // confirm → settle(true), settle(false) → Ergebnis true, current null
it('neue Rückfrage beantwortet die alte mit nein') // a = confirm(x); b = confirm(y); await a === false; settle(true); await b === true
```

- [ ] **Step 3:** `npx pnpm@10.33.0 test` → FAIL (Module fehlen).

- [ ] **Step 4: Implementieren.** Flag-Prüfung: Ein Flag zählt, wenn es mit `--` beginnt, länger als zwei Zeichen ist und Anfang von `--remove-ratings` oder `--remove-orphan-md` ist. `confirmStart` liest `source` oder `source_dir`, `target` oder `dest`, `only`, `undo_file` und `flags` aus `params`; leere Werte entfallen, bei `delete` entfällt das Ziel. Knopftexte: `Löschen` (delete), `Verschieben` (Dedup `m`, `move`), `Entfernen` (Add Rating), `Rückgängig machen` (`undo`, `reclassify_undo`), sonst `Ausführen`. `danger` bei `delete` und Add Rating.

- [ ] **Step 5: `ConfirmDialog.vue`** einmal in `App.vue` einbinden. `v-dialog` mit `max-width="480"`, Aufbau wie in der Spec; „Abbrechen“ erhält beim Öffnen den Fokus; Schließen über Esc oder Hintergrund ruft `settle(false)`. Ein Watcher auf `route.fullPath` ruft bei jedem Wechsel `settle(false)`.

- [ ] **Step 6:** `npx pnpm@10.33.0 test` → PASS; `npx pnpm@10.33.0 build` → ohne Fehler.

- [ ] **Step 7:** Commit `feat(frontend): add shared confirmation dialog and start rules`

---

### Task 2: Rückfragen überall anschließen

**Files – Modify:** `src/views/{JobView,SearchMoveView,HistoryView,AddRatingView,AddRatingRunsView,AddRatingRunDetailView,ScraperRunsView,ScraperRunDetailView,MoveTranscodedView,MoveTranscodedRunsView,MoveTranscodedRunDetailView,MoveTranscodedDuplicatesView,MoveTranscodedAuditView,MoveTranscodedPlanView,MoveTranscodedConfigView}.vue`

**Interfaces – Consumes:** `confirmStart`, `useConfirm` aus Task 1.

- [ ] **Step 1: Erststarts.** Vor dem Start `if (!(await confirmStart(modul, modus, params))) return`. `params` ist die Anfrage selbst. In Audit und Duplicates ersetzt das die bisherige Abfrage; die Zielprüfung bei `single_movie_apply` bleibt davor.

- [ ] **Step 2: Wiederholungen.** `repeat`/`doRetry` übergeben `run.mode` und `run.params`; `HistoryView.rerun` übergibt den **gewählten** Modus. Der Knopf „Repeat“ wird bei `run.status === 'running'` gesperrt, wie in den anderen Modulen.

- [ ] **Step 3: Ungespeicherte Änderungen.** In Plan (`confirmDiscard` wird async, Aufrufer warten darauf) und Config (`onModeChange`) `window.confirm` durch `confirm({ …, confirmLabel: 'Verwerfen' })` mit den heutigen Texten ersetzen.

- [ ] **Step 4:** `grep -rn "window.confirm" src` → keine Treffer. Test und Build → PASS.

- [ ] **Step 5: Browser**, Netzwerkanfragen beobachten: Search & Move „Delete“ und History „Repeat → Delete“ zeigen den Dialog; nach „Abbrechen“ und nach Esc wurde kein `POST` gesendet. Move Transcoded „Scan / Plan“ zeigt keinen Dialog.

- [ ] **Step 6:** Commit `fix(frontend): confirm only runs that change files, including repeats`

---

### Task 3: Dedup verbindet sich neu

**Files:**
- Modify: `src/composables/useJob.ts`, `src/views/JobView.vue`, `src/components/ProgressPanel.vue`
- Test: `src/composables/useJob.test.ts`

**Interfaces – Produces:** `useJob()` liefert zusätzlich `reconnecting: Ref<boolean>`; `ProgressPanel` erhält die Prop `reconnecting: boolean`.

- [ ] **Step 1: Tests** mit Fake-Timern, gefälschtem `fetch` und gefälschtem `WebSocket`. `useJob` läuft in einer kleinen per `createApp` montierten Komponente.

```ts
it('Abbruch lässt den Job laufen und verbindet neu')
// onerror + onclose → state 'scanning', reconnecting true; nach 1000 ms GET /api/jobs/1,
// zweiter WebSocket offen; nach dessen onopen reconnecting false
it('inzwischen beendeter Job zeigt sein Ergebnis')
// GET → { state: 'completed', result } → state 'completed', result gesetzt, kein zweiter WebSocket
it('404 meldet unbekannten Job')
// state 'failed', error 'Der Job ist auf dem Server nicht mehr bekannt. Das Ergebnis steht ggf. in der History.',
// sessionStorage leer
it('Netzwerkfehler und 5xx versuchen es weiter')
// fetch schlägt zweimal fehl, dann 'running' → drei Abfragen im Abstand von 1000 ms, state bleibt laufend
it('reset während einer Abfrage verwirft die alte Antwort')
// GET offen, reset(), GET liefert 'completed' → state 'idle'
it('Wiederaufnahme behält den Job, wenn der Server kurz fehlt')
// sessionStorage '1', erstes GET schlägt fehl → Schlüssel bleibt, neuer Versuch nach 1000 ms
it('Unmount stoppt Timer und Verbindung')
// danach keine weiteren fetch-Aufrufe
```

- [ ] **Step 2:** Test → FAIL.
- [ ] **Step 3: Implementieren** nach dem Muster von `useSearchMoveJob.ts` (Handler vor dem Schließen lösen, `WS_RECONNECT_DELAY_MS = 1000`). Erst abfragen, dann nur bei laufendem Job neu verbinden. Ein Generationszähler verwirft veraltete Antworten. Nur 404 gilt als „unbekannt“.
- [ ] **Step 4:** `ProgressPanel` zeigt bei `reconnecting` einen `v-alert` (warning, tonal): `Verbindung unterbrochen, wird wiederhergestellt …`
- [ ] **Step 5:** Test und Build → PASS.
- [ ] **Step 6:** Commit `fix(dedup): reconnect to running jobs instead of reporting failure`

---

### Task 4: Mobiles Menü und aktiver Tab

**Files – Modify:** `src/App.vue`, `src/layouts/ModuleLayout.vue`

- [ ] **Step 1: Menü.** Mit `useDisplay().mobile`: mobil schaltet der Knopf `drawer`, und `rail` ist aus; am Desktop schaltet er `rail`. Mobil startet das Menü geschlossen, beim Wechsel zum Desktop ist es offen.
- [ ] **Step 2: Tabs.** `exact` an `v-tab` verhindert die Präfix-Erkennung; `activeTab` bleibt maßgeblich. Der Tab mit `item.to === activeTab` erhält die Primärfarbe auch dann, wenn sein Link nicht exakt passt (Laufdetail).
- [ ] **Step 3: Browser**, jeweils per Direktaufruf und per Klick: Auf `/`, `/history`, `/searchmove/config`, `/addrating/runs`, `/scraper/genres`, `/movetranscoded/audit` und `/scraper/runs/<id>` hat genau ein Tab Farbe und Unterstrich, und zwar derselbe. Bei 390 × 844 öffnet der Knopf das Menü mit Namen, alle fünf Module sind erreichbar, nach der Auswahl schließt es.
- [ ] **Step 4:** Build → PASS. Commit `fix(frontend): make mobile navigation reachable and mark one active tab`

---

### Task 5: Hilfetexte, Neu laden, Platzhalter

**Files – Modify:** `src/components/{JobForm,AddRatingForm,ScraperForm}.vue`, `src/views/MoveTranscodedConfigView.vue`

- [ ] **Step 1:** Bei jedem Feld mit `hint` in den drei Formularen `hide-details` durch `hide-details="auto"` ersetzen, fehlendes `persistent-hint` ergänzen (Semantic prefixes in `JobForm`).
- [ ] **Step 2:** Der Knopf „Neu laden“ ruft neu `reload()` auf: Ist `structuredDirty || yamlDirty`, erst `confirm` mit `confirmLabel: 'Verwerfen'`, dann `refresh()`. `persist` ruft weiter direkt `refresh()`.
- [ ] **Step 3:** In `AddRatingForm.vue` das Attribut `placeholder="--dry-run --verbose"` entfernen.
- [ ] **Step 4: Browser:** „Requires “Remove episode numbers”“ ist auf `/` sichtbar, „Wird im Quellverzeichnis abgelegt.“ auf `/scraper` und `/addrating`. In der Config nach einer Änderung im Formular und im YAML je einmal „Neu laden“ → Dialog; „Abbrechen“ behält die Änderung.
- [ ] **Step 5:** Test und Build → PASS. Commit `fix(frontend): show field hints and guard config reload`

---

### Task 6: Sprachgrundlage und Umschalter

**Files:**
- Create: `src/i18n.ts`, `src/locales/de.ts`, `src/locales/en.ts`
- Modify: `package.json`, `pnpm-lock.yaml`, `src/main.ts`, `src/App.vue`
- Test: `src/i18n.test.ts`

**Interfaces – Produces:**

```ts
// i18n.ts
export type Locale = 'de' | 'en'
export function detectLocale(stored: string | null, browserLanguage: string): Locale
export function setLocale(locale: Locale): void   // Sprache, localStorage 'locale', <html lang>
export const i18n                                  // createI18n({ legacy: false, fallbackLocale: 'de', … })
// locales/de.ts:  export type Messages = typeof de
// locales/en.ts:  const en: Messages = { … }
```

- [ ] **Step 1:** `npx pnpm@10.33.0 add vue-i18n@^11`
- [ ] **Step 2: Tests**

```ts
it.each([
  [null, 'de-DE', 'de'], [null, 'de', 'de'], [null, 'en-US', 'en'], [null, 'fr-FR', 'en'],
  ['en', 'de-DE', 'en'], ['de', 'en-US', 'de'], ['xx', 'de-AT', 'de'],
] as const)('stored=%s browser=%s → %s', (s, b, want) => expect(detectLocale(s, b)).toBe(want))
it('setLocale speichert und setzt html lang', () => {
  setLocale('en')
  expect(localStorage.getItem('locale')).toBe('en')
  expect(document.documentElement.lang).toBe('en')
  expect(i18n.global.locale.value).toBe('en')
})
```

- [ ] **Step 3:** Test → FAIL.
- [ ] **Step 4: Implementieren.** Die Vuetify-Texte `de` und `en` aus `vuetify/locale` liegen unter dem Schlüssel `$vuetify`. In `main.ts` `locale: { adapter: createVueI18nAdapter({ i18n, useI18n }) }` und `app.use(i18n)`. Die Erkennung beim Start setzt `lang`, schreibt aber nichts in `localStorage`; das tut erst die Auswahl.
- [ ] **Step 5: Umschalter** in `App.vue` vor dem Theme-Knopf: `v-btn-toggle` mit „DE“ und „EN“, `mandatory`, `density="compact"`, `aria-label` „Sprache“ / „Language“.
- [ ] **Step 6:** Test und Build → PASS. Gegenprobe: Einen Schlüssel in `en.ts` entfernen → Build schlägt fehl; wiederherstellen.
- [ ] **Step 7:** Commit `feat(frontend): add German/English locale switch`

---

### Task 7: Hülle und Dialoge übersetzen

**Files:**
- Modify: `src/locales/{de,en}.ts`, `src/moduleNav.ts`, `src/router.ts`, `src/App.vue`, `src/layouts/ModuleLayout.vue`, `src/views/{NotFoundView,HistoryView,MoveTranscodedView,MoveTranscodedPlanView,MoveTranscodedConfigView}.vue`, `src/components/{ConfirmDialog,ProgressPanel,ScraperForm}.vue`, `src/lib/confirmRules.ts`, `src/composables/useJob.ts`
- Test: `src/locales/locales.test.ts`, vorhandene Tests

**Interfaces – Produces:** `ModuleItem.titleKey` statt `title`, `ModuleInfo.subtitleKey` statt `subtitle` (`label` bleibt Text), `RouteMeta.pageKey` statt `page`. Schlüsselgruppen: `nav`, `subtitle`, `shell`, `confirm`, `job`, `notFound`.

- [ ] **Step 1: Texte der Tabs** exakt so:

| Schlüssel | de | en | Verwendung |
|---|---|---|---|
| `nav.newRun` | Neuer Lauf | New run | Scan, Search, New run |
| `nav.runs` | Läufe | Runs | History, Runs |
| `nav.runDetail` | Laufdetails | Run details | Breadcrumb |
| `nav.settings` | Einstellungen | Settings | Settings, Config |
| `nav.results` | Ergebnisse | Results | Scraper |
| `nav.genres` | Genres | Genres | Scraper |
| `nav.ignoredDirs` | Ignorierte Verzeichnisse | Ignored directories | Scraper |
| `nav.plan` | Plan | Plan | Move Transcoded |
| `nav.duplicates` | Duplikate | Duplicates | Move Transcoded |
| `nav.audit` | Audit | Audit | Move Transcoded |
| `nav.notFound` | Nicht gefunden | Not found | Breadcrumb |

- [ ] **Step 2: Test schreiben**

```ts
it('alle Navigationsschlüssel existieren in beiden Sprachen')
// jedes titleKey/subtitleKey aus MODULES und jedes meta.pageKey aus router.getRoutes(): i18n.global.te(key, 'de') und te(key, 'en')
it('Dialogtext folgt der Sprache')
// setLocale('en'); confirmStart('searchmove', 'delete', { source: '/a' }) → confirmLabel 'Delete', details[0].label 'Source'
```

  In den vorhandenen Tests mit deutschen Texten `beforeEach(() => setLocale('de'))` ergänzen.

- [ ] **Step 3:** Test → FAIL.
- [ ] **Step 4: Umstellen.** Komponenten nutzen `useI18n()`, `confirmRules.ts` und `useJob.ts` `i18n.global.t`. Alle in Task 1 bis 5 eingeführten Texte und die `aria-label` der Kopfzeile wandern in die Sprachdateien. Der Hinweis in `useJob` lautet nun „… steht ggf. unter „Läufe“.“ / “… may be listed under “Runs”.”
- [ ] **Step 5: Titel.** `document.title` folgt Route und Sprache: `<Modul> › <Seite> – Avior-tools`, ohne Breadcrumb nur `Avior-tools`.
- [ ] **Step 6: Verweise.** „Ignored dirs“ in `ScraperForm.vue` und „Duplicates“ in `MoveTranscodedView.vue` durch `t('nav.…')` ersetzen. In `HistoryView` lautet der Kartentitel `<Modulname> › nav.runs`; der Löschdialog verwendet denselben Titel.
- [ ] **Step 7:** Test und Build → PASS.
- [ ] **Step 8:** Commit `feat(frontend): translate navigation, shell and dialogs`

---

### Task 8: Gesamtprüfung und Doku

**Files – Modify:** `README.md` (Abschnitt Frontend)

- [ ] **Step 1: Browser**, Desktop und 390 px, hell und dunkel, beide Sprachen: Alle Seiten aus Task 4 erneut prüfen; die Kopfzeile passt bei 390 px in eine Zeile, notfalls die Versionsangabe mobil ausblenden. Eingaben im Dedup-Formular bleiben beim Sprachwechsel erhalten. Die Sprache übersteht ein Neuladen. Die Konsole zeigt keine fehlenden Schlüssel.
- [ ] **Step 2: Lockfile:** In einer Kopie von `frontend/` ohne `node_modules` `npx pnpm@10.33.0 install --frozen-lockfile` und `npx pnpm@10.33.0 build` → erfolgreich, mit den gleichen Dateien, die das Dockerfile kopiert.
- [ ] **Step 3:** Im Repo-Wurzelverzeichnis `.venv/Scripts/python.exe -m pytest -q` → keine neuen Fehler gegenüber `main`.
- [ ] **Step 4:** README ergänzen: `pnpm test`, Sprachdateien und die Regel, dass neue Texte in `de.ts` und `en.ts` gehören.
- [ ] **Step 5:** Commit `docs: describe frontend tests and translations`
