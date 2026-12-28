# Frontend Schritt 3: Gemeinsame Bausteine und zweisprachige Modulseiten

Stand: 2026-12-28. Status: freigegeben, Paket 1 umgesetzt (dazu die Läufe des Scrapers aus Paket 2;
`PageCard` und `PathField` folgen in Paket 2).
Vorgänger: `2026-12-28-frontend-fixes-and-i18n-design.md` (Schritte 1 und 2, umgesetzt).

## Ziel

Alle fünf Module sollen sich wie eine App anfühlen: gleiche Felder, gleiche
Lauflisten, gleicher Weg vom Start bis zum Ergebnis, vollständig auf Deutsch
und Englisch. Heute gibt es zwei Familien:

| | Dedup, Search & Move | Add Rating, Scraper, Move Transcoded |
|---|---|---|
| Nach dem Start | Formular weicht der Fortschrittsanzeige, Adresse bleibt | eigene Seite `/runs/12` |
| Alter Lauf | nur eine Tabellenzeile | Detailseite mit Log |
| Liste aktualisiert sich | nein | ja, solange ein Lauf aktiv ist |
| Verlauf löschen | ja | nein |
| Felder | umrandet | gefüllt |
| Laufender Job nach Neuladen | über den Browser-Tab gemerkt | über die Adresse |

Dazu kommt doppelter Code: Die Lauf-Ansichten und `useAddRating`/`useScraper`
sind bis auf Namen und Adressen gleich.

## Nicht Teil dieses Schritts

- Kürzeres Dedup-Formular, Schrittanzeige für Move Transcoded, Anzeige
  laufender Jobs in der Kopfzeile (Schritt 4)
- Dedup und Search & Move auf Subprozesse umstellen
- Log-Dateien im Browser öffnen; angezeigt wird weiterhin ihr Pfad
- Übersetzung von Log-Ausgaben, Berichten, Config-Schlüsseln, Flags, Pfaden
- Neue Such-, Filter- oder Exportfunktionen

## Geprüfte Ansätze

| Ansatz | Abwägung |
|---|---|
| **A: Nur Frontend** | Kein Risiko im Backend. Dedup und Search & Move bekämen aber nur eine Detailseite aus gespeicherten Eckdaten; laufende Jobs blieben ein Sonderfall. |
| **B: Frontend plus kleine Ergänzungen am Backend** (empfohlen) | Vier überschaubare Ergänzungen geben allen Modulen denselben Ablauf. Die Jobs selbst laufen unverändert. |
| **C: Alle Module als Subprozess** | Ein einziger Mechanismus samt Log für alle. Dafür müsste der Kern von Dedup und Search & Move umgebaut werden, also genau der Code, der Dateien verschiebt und löscht. |

## Einheitlicher Ablauf

In jedem Modul gilt: **Formular → Start → Detailseite des Laufs**. Dort stehen
Fortschritt, Ergebnis und Parameter. Die Adresse ist dauerhaft; Neuladen, ein
zweiter Tab oder ein Lesezeichen funktionieren ohne Merkzettel im Browser.

Damit entfällt auch der bekannte Fehler, dass Search & Move einen laufenden Job
vergisst, wenn der Server beim Laden der Seite kurz fehlt.

### Adressen

| Neu | Ersetzt |
|---|---|
| `/runs`, `/runs/:id` | `/history` |
| `/searchmove/runs`, `/searchmove/runs/:id` | `/searchmove/history` |

Die alten Adressen leiten weiter. Alle anderen bleiben gleich.

### Laufliste

```text
Läufe                                   [Aktualisieren]  [Verlauf löschen]
──────────────────────────────────────────────────────────────────────────
  #   Status           Gestartet          Quelle          Ergebnis
▸ 12  ● Läuft          28.12.2026 16:53   /media/tv/a     –        [⟳ ▾]
▾ 11  ✓ Abgeschlossen  28.12.2026 14:10   /media/tv/b     42 Gruppen [⟳ ▾]
      Modus: Verschieben · Ziel: /media/dups · Typ: semantic · …
```

- Eine Komponente für alle Module; jedes Modul legt Zusatzspalten und den Text
  unter „Ergebnis“ fest. Move Transcoded zeigt die Aktion statt der Quelle.
- Parameter stehen in der aufklappbaren Zeile, nicht mehr in der Tabelle.
- Ein Klick auf Nummer oder Zeile öffnet die Detailseite.
- Die Liste aktualisiert sich, solange ein Lauf aktiv ist.
- Wiederholen: Dedup und Search & Move bieten wie bisher die Auswahl des Modus,
  die anderen starten direkt. Die Rückfrage-Regel aus Schritt 1 gilt weiter.
- Unter 600 px Breite wird jede Zeile zu einer Karte ohne Querscrollen.

### Verlauf löschen

Gibt es künftig in allen Modulen, mit dem gemeinsamen Bestätigungsdialog.

- Laufende Läufe bleiben erhalten. Heute löscht der Server auch ihre Zeile,
  obwohl der Dialog das Gegenteil sagt.
- Beim Scraper weist der Dialog darauf hin, dass auch die Seite „Ergebnisse“
  geleert wird, weil sie aus den gespeicherten Logs stammt.
- Mediendateien, Log-Dateien und Undo-Dateien bleiben unberührt; das steht im
  Dialog.

### Detailseite

Ein gemeinsamer Rahmen: Titel, Status, Start, Ende, Parameter, Knopf „Abbrechen“
oder „Wiederholen“, Link zurück zur Liste. Der Inhalt darunter hängt vom Modul ab:

| Modul | Während des Laufs | Danach |
|---|---|---|
| Dedup | Fortschrittsbalken und Zähler | Tabelle der Aktionen, Log-Pfad |
| Search & Move | Fortschrittsbalken und Zähler | Aktionen, Trefferliste, Log-Pfad |
| übrige | Log live | Log |

- Die Trefferliste von Search & Move liegt nur im Arbeitsspeicher. Nach einem
  Neustart des Servers zeigt die Seite Zähler und Log-Pfad und sagt, dass die
  Einzeltreffer nur noch im Log stehen.
- Bei älteren Dedup-Läufen fehlt die Größe; die Spalte entfällt dann.
- Das Log folgt neuen Zeilen nur, wenn man am Ende steht. Wer hochscrollt, wird
  nicht mehr zurückgeworfen; ein Knopf „Zum Ende“ springt wieder nach unten.
- Verbindungsabbrüche verhalten sich überall wie seit Schritt 1 bei Dedup.
- Hat der Server neu gestartet, stehen unterbrochene Läufe wie bisher auf
  „Fehlgeschlagen“.

## Ergänzungen am Backend

1. `GET /api/history/{run_id}` liefert `{ run, job_id }`. `job_id` ist die
   Kennung des Jobs im Arbeitsspeicher (Dedup, Search & Move), sonst `null`.
   Unbekannte Läufe ergeben 404.
2. `POST /api/jobs`, `POST /api/searchmove/jobs` und
   `POST /api/history/{run_id}/rerun` geben zusätzlich `run_id` zurück. `job_id`
   bleibt unverändert.
3. `DELETE /api/history` lässt Läufe mit Status `running` stehen, für alle
   Module und auch ohne Modulangabe.
4. Dedup speichert in der Zusammenfassung zusätzlich `action_sizes`.

Es gibt keine Änderung am Datenbankschema und keine an Scan-, Verschiebe- oder
Löschlogik. Alle vier Punkte bekommen Python-Tests.

## Gemeinsame Bausteine

| Baustein | Aufgabe |
|---|---|
| Vuetify-Vorgaben in `main.ts` | Felder umrandet und kompakt, Knöpfe ohne Großschreibung; Einzelangaben in den Dateien entfallen |
| `PageCard` | Titel, Untertitel, Meldungen, Inhalt, Fußzeile |
| `RunList`, `RunStatus` | Laufliste und Statusanzeige |
| `RunDetail`, `RunLog` | Rahmen der Detailseite, Log |
| `PathField` | Pfadfeld mit Vorschlägen und Ordnerauswahl; „Pfad speichern/entfernen“ optional |
| `SaveBar` | Speichern, Verwerfen, Hinweis „Gespeichert“ |
| `useModuleRuns(modul)` | Start, Abbruch, Wiederholen, Laden; ersetzt die Kopien |
| `useUnsavedChanges` | Rückfrage beim Verlassen mit ungespeicherten Änderungen |
| `useFormat` | Datum, Zahlen und Dateigrößen je Sprache |

### Knöpfe

| Zweck | Aussehen |
|---|---|
| Hauptaktion (Start, Speichern) | gefüllt, Primärfarbe, unten rechts |
| Nebenaktion | dezent (`tonal`) |
| Verschiebt Dateien | Warnfarbe |
| Löscht oder entfernt | Rot |

Farbe steht nie allein; Text oder Symbol sagen dasselbe.

### Pfadfelder

Quell- **und** Zielfelder bekommen die Ordnerauswahl. Dedup und Search & Move
verwalten ihre Vorschläge weiter in den Einstellungen, Add Rating und Scraper
direkt am Feld. „Entfernen“ heißt dort „Aus Vorschlägen entfernen“, damit es
nicht nach Löschen des Ordners klingt.

### Einstellungsseiten

Genres und ignorierte Verzeichnisse des Scrapers nutzen denselben Listeneditor
wie Dedup. Wer eine Einstellungsseite, die Planbearbeitung oder einen Reiter mit
ungespeicherten Änderungen verlässt, wird gefragt. Schlägt das Laden fehl, ist
„Speichern“ gesperrt, damit keine leere Konfiguration geschrieben wird.

## Übersetzung

- Alle sichtbaren Texte aller Module wandern in die Sprachdateien, auch
  Hilfetexte, Platzhalter, `aria-label`, Statuswerte und Modusnamen.
- Je Modul eine eigene Schlüsselgruppe; mehrfach genutzte Texte liegen unter
  `common`.
- Flags und Config-Schlüssel bleiben sichtbar, wo man sie zum Nachschlagen
  braucht, z. B. „Aktive Quellen (`active_sources`)“.
- Servermeldungen erscheinen im Original hinter einer übersetzten Einleitung,
  z. B. „Der Lauf konnte nicht gestartet werden: …“.
- Zeiten vom Server haben keine Zeitzone und werden ohne Umrechnung angezeigt.

### Begriffe

| Deutsch | Englisch |
|---|---|
| Lauf | Run |
| Quelle / Ziel | Source / Target |
| Nur suchen (Dedup), Test (Search & Move) | Find only, Test |
| Verschieben / Kopieren / Löschen | Move / Copy / Delete |
| Läuft / Abgeschlossen / Fehlgeschlagen / Abgebrochen | Running / Completed / Failed / Cancelled |
| Wiederholen / Abbrechen | Repeat / Cancel |
| Verlauf löschen | Clear history |
| Scan, Apply, Undo, Merge, Collapse, Audit | unverändert, mit deutscher bzw. englischer Erklärung |

Der Lauf wird im Text nicht mehr „Job“ genannt.

### Audit

„Alle freigeben“ und „Sichtbare markieren“ tun heute dasselbe. Es bleibt ein
Knopf „Sichtbare auswählen (n)“, denn die Filter gelten für beide.

## Reihenfolge

Vier Pakete, jedes für sich lauffähig und einzeln mergebar:

1. **Grundlage:** Backend-Ergänzungen, Vuetify-Vorgaben, gemeinsame Bausteine
2. **Add Rating und Scraper:** erste Nutzer, die Kopien entfallen
3. **Dedup und Search & Move:** neuer Ablauf mit Detailseite, Weiterleitungen
4. **Move Transcoded:** Läufe, Plan, Duplikate, Audit, Einstellungen

Jedes Modul wird im selben Paket umgestellt und übersetzt. Zwischen den Paketen
sind die noch offenen Module einsprachig, wie heute.

## Prüfung

- **Python:** die vier Ergänzungen; ein laufender Lauf übersteht das Löschen des
  Verlaufs; bestehende Suite bleibt grün.
- **Vitest:** Laufliste (Polling nur bei aktivem Lauf, Wiederholen mit Rückfrage),
  Detailseite (laufend, fertig, nach Neustart, 404, Verbindungsabbruch), Log
  (Scrollverhalten), Rückfrage bei ungespeicherten Änderungen, gesperrtes
  Speichern nach Ladefehler.
- **Übersetzung:** jeder Schlüssel in beiden Sprachen; ein Test meldet feste
  Texte in `label`, `hint`, `placeholder`, `title` und `aria-label`.
- **Anfragen bleiben gleich:** Für jedes Formular hält ein Test die an den Server
  gesendeten Daten vor dem Umbau fest und vergleicht sie danach.
- **Browser:** alle Seiten in beiden Sprachen, am Desktop und bei 390 px, hell und
  dunkel, gegen eine Testkonfiguration ohne echte Medien. Dedup und Search & Move
  zusätzlich mit echten Läufen auf einem Wegwerf-Ordner aus Testdateien: Start,
  Abbruch, Neuladen während des Laufs, Serverneustart.

## Was nicht passieren darf

- Eine Einstellung landet durch den Umbau anders oder gar nicht beim Server.
- Ein Start oder Wiederholen umgeht die Rückfrage.
- Eine Seite zeigt „Fehlgeschlagen“, obwohl der Lauf noch arbeitet, oder
  umgekehrt.

## Eigene Festlegungen zur Kontrolle

1. Ansatz B: kleine Ergänzungen am Backend statt reiner Frontend-Lösung.
2. Dedup und Search & Move öffnen nach dem Start die Detailseite, statt das
   Formular an Ort und Stelle zu ersetzen.
3. `/history` wird zu `/runs`, mit Weiterleitung.
4. „Verlauf löschen“ gibt es in allen Modulen; laufende Läufe bleiben stehen.
5. Alle Felder werden umrandet dargestellt (wie heute bei Dedup).
6. Im Audit bleibt nur einer der beiden gleichwertigen Knöpfe.
7. Auch Zielfelder bekommen die Ordnerauswahl.
