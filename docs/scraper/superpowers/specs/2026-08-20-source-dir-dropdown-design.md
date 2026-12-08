# Design: Quellverzeichnis-Dropdown mit editierbarer Liste

**Datum:** 2026-08-20
**Status:** Vom Nutzer genehmigt (Ansatz A)

## Problem

Im Frontend (`ConfigPage`) wird das Quellverzeichnis aktuell über ein freies
Textfeld gesetzt (Default `/media`). Gewünscht ist eine Dropdown-Auswahl aus
einer im Frontend editierbaren, persistierten Liste, zusätzlich mit Freitext-Fallback.

## Entscheidung

Gepflegte Liste in einer neuen SQLite-Tabelle `source_dirs`, CRUD-Routen
im Backend, Dropdown + „Liste bearbeiten"-Panel im Frontend. Ansatz A
(dedizierte Tabelle) statt generischer Settings-KeyValue oder JSON-Datei.

## Architektur

### Backend — Schema (`server/src/db.ts`)

Neue Tabelle in `initSchema`:

```sql
CREATE TABLE IF NOT EXISTS source_dirs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  path TEXT NOT NULL UNIQUE,
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
```

- `path` = Pfad-String, direkt als `source_dir` an `/api/jobs` durchreichbar.
- `UNIQUE` verhindert Duplikate auf DB-Ebene.

### Backend — Route (`server/src/routes/sourceDirRoutes.ts`, neu)

`createSourceDirRouter(db): Router`, eingebunden in `app.ts`:

```ts
app.use("/api/source-dirs", createSourceDirRouter(db));
```

- `GET /api/source-dirs` → `{ dirs: [{ id, path }] }`, sortiert nach `id`
  (Eingabereihenfolge).
- `POST /api/source-dirs` body `{ path }`:
  - Pfad trimmen, nicht leer → sonst `400 { error }`.
  - Duplikat (UNIQUE-Verletzung) → `409 { error }`.
  - Erfolg → `201 { dir }`.
- `DELETE /api/source-dirs/:id`:
  - Existiert nicht → `404 { error }`.
  - Erfolg → `204`.

Unabhängig von `mediaDir` — Einträge sind freie Pfade.

### Frontend — `client/src/api.ts`

Neue Methoden + Typen analog bestehenden:

```ts
getSourceDirs(): { dirs: SourceDir[] }
addSourceDir(path: string): { dir: SourceDir }   // POST
deleteSourceDir(id: number): void                // DELETE, 204
```

`SourceDir = { id: number; path: string }`.

### Frontend — `client/src/pages/ConfigPage.tsx`

- Auswahl wird ein `<select>`:
  - Optionen: geladene Einträge (`dir.path`) + letzte Option `__custom__`
    „Eigener Pfad…".
  - Standardwert: erster Eintrag; bei leerer Liste direkt Freitext.
  - Bei `__custom__` erscheint das bisherige Textfeld, `sourceDir` =
    eingegebener Pfad.
- „Liste bearbeiten"-Button toggelt ein Panel:
  - Eingabefeld + „Hinzufügen" (nicht leer; Duplikat → Meldung aus 409).
  - Pro Eintrag „Entfernen"-Knopf (`DELETE`), danach Liste neu laden.
- Beim Start unverändert `POST /api/jobs` mit `source_dir` = gewähltem Pfad.
- API-Fehler (außer Duplikat) als `error`-Text anzeigen.

## Verhalten / Edge-Cases

- Leere Liste → Dropdown zeigt nur „Eigener Pfad…" mit Textfeld; Hinweis
  „Keine Einträge, bitte Pfad anlegen".
- Nach Entfernen eines zuvor ausgewählten Eintrags → Auswahl auf ersten
  verbleibenden Eintrag bzw. Freitext zurücksetzen.
- Persistenz: Tabelle in derselben SQLite-DB, überlebt Neustarts.
- Laufende Jobs unberührt (Liste ändert nur die Auswahlquelle).

## Testing

- `db.test.ts`: Tabelle wird angelegt, UNIQUE wirkt.
- Neues `sourceDirRoutes.test.ts` (supertest): GET listet, POST validiert
  leer/Duplikat, DELETE 204/404.
- Keine Frontend-Test-Suite vorhanden → Verifikation per `npm run build` +
  Browser-Smoke-Test des Dropdowns/der Listenbearbeitung.

## Nicht-Ziele

- Kein Dateisystem-Scan der Media-Verzeichnisse.
- Keine Umbenennung/Neusortierung bestehender Einträge (nur Hinzufügen/Entfernen).
- Keine Änderung am `POST /api/jobs`-Kontrakt.
