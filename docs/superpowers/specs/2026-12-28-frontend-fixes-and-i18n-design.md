# Frontend: Bedienfehler beheben und Zweisprachigkeit (DE/EN)

Stand: 2026-12-28. Status: freigegeben und umgesetzt (Schritte 1 und 2).

## Ziel

Die App ist aus mehreren Einzel-Apps entstanden. Sie soll sich einheitlich
bedienen lassen und auf Deutsch und Englisch verfügbar sein. Dieses Dokument
beschreibt die ersten zwei von vier Schritten:

1. Sieben Bedienfehler beheben
2. Sprachumschaltung einbauen, zuerst für Menü, Tabs und Kopfzeile
3. *(später)* Gemeinsame Bausteine, dabei Modul für Modul übersetzen
4. *(später)* Abläufe verbessern (Dedup-Formular, Schrittanzeige, Job-Anzeige)

## Nicht Teil dieser Schritte

- Übersetzung der Formulare, Tabellen und Berichte (Schritt 3)
- Einheitliche Feldoptik, Zusammenlegen der Laufansichten (Schritt 3)
- Änderungen am Backend, auch keine Fehlercodes für Servermeldungen
- Übersetzung von Log-Ausgaben, Config-Schlüsseln, Flags und Pfaden

Nach Schritt 2 sind Menü und Rahmen umschaltbar, die Modulinhalte noch
gemischt. Das ist ein beabsichtigter Zwischenstand.

## Schritt 1: Bedienfehler

### 1.1 Rückfragen

Regel: **Was Dateien verschiebt, löscht oder Metadaten entfernt, fragt nach.
Was nur liest oder prüft, startet sofort.** Die Regel gilt für den ersten Start
und für jedes Wiederholen aus Laufliste, History oder Laufdetail.

| Modul | Mit Rückfrage | Ohne Rückfrage |
|---|---|---|
| Dedup | `m` (Move) | `f` (Find only) |
| Search & Move | `move`, `delete` | `test`, `copy` |
| Move Transcoded | `apply`, `undo`, `merge_apply`, `collapse_apply`, `single_movie_apply`, `reclassify_apply`, `reclassify_retry`, `reclassify_undo` | `scan`, `merge_check`, `collapse_check`, `single_movie_check`, `reclassify_audit` |
| Add Rating | mit `--remove-ratings`, `--remove-orphan-md`, `--enable-rescraping` oder `--clean-nfo-filenames` | sonst |
| Scraper | – | immer |

- Unbekannte Modi fragen sicherheitshalber nach.
- Bei Add Rating zählen auch Flags aus dem Feld „Weitere Flags“.
- Der Dialog nennt Aktion, Quelle und Ziel, soweit vorhanden. Der Knopf trägt
  den Namen der Aktion („Löschen“, „Verschieben“) statt „OK“. Bei `delete` ist
  er rot, und der Dialog nennt ausdrücklich das Löschen.
- Der Fokus liegt anfangs auf „Abbrechen“; Esc bricht ab.

```text
┌──────────────────────────────────────────┐
│ Dateien löschen?                         │
│                                          │
│ Alle Treffer werden gelöscht.            │
│ Quelle:  /media/tv/filme                 │
│                                          │
│                  [Abbrechen]  [Löschen]  │
└──────────────────────────────────────────┘
```

Nachtrag aus der Prüfung: Die Texte für Löschen und Verschieben nennen die
zugehörigen Dateien (Video, NFO, Bilder, Untertitel), weil Search & Move sie
mitnimmt. Der Gruppenfilter erscheint nur bei Merge; Collapse verarbeitet immer
alle Gruppen.

Umsetzung: ein Dialog in `App.vue`, aufgerufen über `useConfirm()`, das ein
Promise mit ja/nein liefert. Die Regel liegt als reine Funktion an einer Stelle.
Alle sechs `window.confirm`-Aufrufe werden ersetzt; die Rückfragen zu
ungespeicherten Änderungen nutzen denselben Dialog.

### 1.2 Dedup-Verbindung

Heute setzt `useJob.ts` den Job bei einem WebSocket-Fehler auf „failed“; bei
einem Abbruch ohne Fehler bleibt die Anzeige stehen. Neu:

- Bricht die Verbindung ab, bleibt der Job „laufend“. Die Anzeige meldet
  „Verbindung unterbrochen, wird wiederhergestellt …“.
- Etwa jede Sekunde wird `GET /api/jobs/{id}` abgefragt und neu verbunden. Ein
  inzwischen beendeter Job zeigt sein echtes Ergebnis.
- Antwortet der Server mit 404 (z. B. nach einem Neustart), steht dort, dass der
  Job nicht mehr bekannt ist, mit Verweis auf die History.
- Maßgeblich ist die HTTP-Antwort. Der Server lehnt unbekannte Jobs vor dem
  WebSocket-Handshake ab, deshalb kommt der Code 4004 im Browser nicht an.
- Beim Verlassen der Seite enden Timer und Verbindung.

### 1.3 Mobiles Menü

Auf schmalen Bildschirmen öffnet und schließt der Menüknopf das Menü, mit
Modulnamen. Es ist anfangs geschlossen und schließt nach der Auswahl. Am
Desktop schaltet der Knopf wie bisher zwischen schmal und breit um.

### 1.4 Aktiver Tab

Genau ein Tab ist aktiv, mit Farbe und Unterstrich am selben Tab, auch nach
direktem Aufruf der Adresse. Auf `/scraper/runs/12` ist „Runs“ aktiv. Ursache
ist die Präfix-Erkennung der Router-Links in `ModuleLayout.vue`. Tabs bleiben
echte Links (Mittelklick öffnet einen neuen Browser-Tab).

### 1.5 Hilfetexte

Felder mit `hint` verwenden `hide-details="auto"` statt `hide-details`.
Betroffen sind `JobForm.vue`, `AddRatingForm.vue` und `ScraperForm.vue`.

### 1.6 Move-Transcoded-Config neu laden

„Neu laden“ fragt nach, wenn das Formular oder der YAML-Text ungespeicherte
Änderungen enthält. Das automatische Laden nach dem Speichern fragt nicht.

### 1.7 Add-Rating-Platzhalter

`--dry-run --verbose` entfällt ersatzlos; das Tool kennt beide Flags nicht.

## Schritt 2: Sprachumschaltung

### Verhalten

- Umschalter **DE | EN** in der Kopfzeile neben dem Theme-Knopf. Er wirkt sofort,
  ohne Neuladen; Formulareingaben bleiben erhalten.
- Beim ersten Besuch entscheidet die Browsersprache: `de*` ergibt Deutsch, alles
  andere Englisch.
- Die Auswahl liegt unter `locale` in `localStorage`. Ungültige Werte werden
  ignoriert, wie heute schon beim Theme.
- `<html lang>` und der Seitentitel folgen der Sprache, z. B.
  „Scraper › Läufe – Avior-tools“.

### Umfang

Menü, Modul-Untertitel, Tabs, Breadcrumb, Kopfzeile samt `aria-label`,
404-Seite, der Bestätigungsdialog mit allen Texten aus Schritt 1 und die
Verbindungsmeldung aus 1.2. Vuetify-eigene Texte schalten mit um.

### Begriffe

Modulnamen bleiben in beiden Sprachen gleich.

| Heute | Deutsch | Englisch |
|---|---|---|
| Scan / Search / New run | Neuer Lauf | New run |
| History / Runs | Läufe | Runs |
| Run detail | Laufdetails | Run details |
| Settings / Config | Einstellungen | Settings |
| Results | Ergebnisse | Results |
| Genres | Genres | Genres |
| Ignored dirs | Ignorierte Verzeichnisse | Ignored directories |
| Plan | Plan | Plan |
| Duplicates | Duplikate | Duplicates |
| Audit | Audit | Audit |

Die Adressen (`/history`, `/scraper/runs`) ändern sich nicht. Texte, die auf
Tabs verweisen, etwa „Liste unter ‚Ignored dirs‘ pflegen“, werden angepasst.

### Technik

- `vue-i18n` 11 im Composition-Modus, an Vuetify angebunden über
  `createVueI18nAdapter` (in Vuetify 3.12 enthalten).
- Sprachdateien `frontend/src/locales/de.ts` und `en.ts`. Deutsch gibt die
  Struktur vor, Englisch ist darauf typisiert: Fehlt ein Schlüssel, schlägt
  `vue-tsc` und damit der Build fehl.
- `moduleNav.ts` und die Routen halten Schlüssel statt fertiger Texte.
- Datum und Zahlen laufen ab Schritt 3 über gemeinsame, sprachabhängige Helfer.
- Das Docker-Image baut mit `pnpm install --frozen-lockfile`; `pnpm-lock.yaml`
  muss daher mit aktualisiert werden (pnpm 10.33.0 wie im Dockerfile).
- Für Schritt 3: `@`, `|`, `{` und `}` sind in `vue-i18n` Sonderzeichen. Die
  Suchausdruck-Hilfe von Search & Move muss sie maskieren.

## Geprüfte Ansätze

| Ansatz | Bewertung |
|---|---|
| **`vue-i18n`** (gewählt) | Eine Abhängigkeit mehr; Platzhalter, Mehrzahl und Vuetify-Anbindung sind vorhanden. |
| Eigene Übersetzungsfunktion | Keine Abhängigkeit, aber alles Genannte müssten wir selbst bauen und pflegen. |
| Alles sofort übersetzen | Kein Zwischenstand, aber die heute doppelten Ansichten würden zweimal bearbeitet. |

## Prüfung

Das Frontend hat bisher keine Tests. Neu kommt `vitest` als
Entwicklungsabhängigkeit hinzu, für die Logik, bei der Fehler Dateien betreffen
oder falsche Ergebnisse zeigen:

- Rückfrage-Regel: jede Zeile der Tabelle und ein unbekannter Modus
- Dedup-Verbindung: Abbruch, Wiederverbindung, inzwischen beendeter Job, 404
- Sprachwahl: Browsersprache, gespeicherter und ungültiger Wert

Dazu im Browser gegen eine Testkonfiguration, am Desktop und bei 390 px Breite:

- Abbrechen im Dialog startet nachweislich keinen Job
- Das mobile Menü erreicht alle fünf Module
- Auf jeder Seite ist genau ein Tab aktiv
- Hilfetexte sind sichtbar
- Der Sprachwechsel behält Formulareingaben

Abschließend laufen Frontend-Build und die vorhandene Python-Testsuite.

## Eigene Festlegungen zur Kontrolle

Diese Punkte waren nicht besprochen und sind Vorschläge:

1. `copy` startet ohne Rückfrage, weil die Originale bleiben.
2. Add Rating fragt bei `--remove-ratings` und `--remove-orphan-md` nach
   (später ergänzt: `--enable-rescraping`, `--clean-nfo-filenames`).
3. „Scan“ und „Search“ heißen künftig „Neuer Lauf“, „History“ heißt „Läufe“.
4. Andere Browsersprachen als Deutsch erhalten Englisch.
5. `vitest` kommt als Entwicklungsabhängigkeit hinzu.
