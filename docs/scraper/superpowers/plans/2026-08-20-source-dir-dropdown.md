# Quellverzeichnis-Dropdown mit editierbarer Liste — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Quellverzeichnis im Frontend als Dropdown aus einer in SQLite persistierten, editierbaren Liste auswählen, mit Freitext-Fallback.

**Architecture:** Neue SQLite-Tabelle `source_dirs` + CRUD-Routen (`sourceDirRoutes.ts`) im Express-Backend; Frontend-`ConfigPage` bekommt ein `<select>` aus den Einträgen plus Option „Eigener Pfad…" und ein „Liste bearbeiten"-Panel. Der `POST /api/jobs`-Kontrakt bleibt unverändert.

**Tech Stack:** Express 4, better-sqlite3, React (Vite), Vitest + supertest.

## Global Constraints

- Einträge sind reine Pfad-Strings (`path`), direkt als `source_dir` an `/api/jobs` durchreichbar.
- `path` ist eindeutig (`UNIQUE`); Duplikat → `409`.
- Route-Basispfad: `/api/source-dirs`.
- ESM-Import-Suffix `.js` im Server (Typ `module`), analog bestehender Dateien.
- Frontend hat KEINE Test-Suite; Verifikation = `npm run build` (beide Pakete) + Server-Tests (`npm test`).
- `POST /api/jobs`-Request-/Response-Kontrakt wird NICHT verändert.

---

### Task 1: Backend-Schema `source_dirs` + DB-Test

**Files:**
- Modify: `server/src/db.ts` (in `initSchema`)
- Test: `server/src/db.test.ts`

**Interfaces:**
- Produces: Tabelle `source_dirs (id INTEGER PK AUTOINCREMENT, path TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL DEFAULT (datetime('now')))`.

- [ ] **Step 1: Failing Test ergänzen** — `server/src/db.test.ts` ans Dateiende anhängen:

```ts
  it("legt source_dirs-Tabelle an und erzwingt UNIQUE auf path", () => {
    const db = createDb(":memory:");
    const a = db.prepare("INSERT INTO source_dirs (path) VALUES (?)").run("/media/filme");
    expect(Number(a.lastInsertRowid)).toBeGreaterThan(0);
    expect(() =>
      db.prepare("INSERT INTO source_dirs (path) VALUES (?)").run("/media/filme")
    ).toThrow(/UNIQUE/);
    const dirs = db.prepare("SELECT id, path FROM source_dirs ORDER BY id").all() as {
      id: number;
      path: string;
    }[];
    expect(dirs).toEqual([{ id: 1, path: "/media/filme" }]);
  });
```

- [ ] **Step 2: Test läuft und schlägt fehl**

Run: `npm test -w server -- src/db.test.ts`
Expected: FAIL — `no such table: source_dirs`.

- [ ] **Step 3: Tabelle in `initSchema` anlegen** — `server/src/db.ts`, in `db.exec(\`...\`)` vor dem schließenden Backtick nach der `job_log`-Tabelle ergänzen:

```sql
    CREATE TABLE IF NOT EXISTS source_dirs (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      path TEXT NOT NULL UNIQUE,
      created_at TEXT NOT NULL DEFAULT (datetime('now'))
    );
```

- [ ] **Step 4: Test läuft und besteht**

Run: `npm test -w server -- src/db.test.ts`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add server/src/db.ts server/src/db.test.ts
git commit -m "feat(db): source_dirs-Tabelle mit UNIQUE-path"
```

---

### Task 2: `sourceDirRoutes` (CRUD) + Wiring + Tests

**Files:**
- Create: `server/src/routes/sourceDirRoutes.ts`
- Create: `server/src/routes/sourceDirRoutes.test.ts`
- Modify: `server/src/app.ts` (import + `app.use`)

**Interfaces:**
- Consumes: `db: Database.Database` (Task 1-Tabelle).
- Produces:
  - `createSourceDirRouter(db: Database.Database): Router`
  - `GET /api/source-dirs` → `200 { dirs: SourceDirRow[] }`, sortiert nach `id`.
  - `POST /api/source-dirs` body `{ path }` → `201 { dir }`; leer → `400 { error }`; Duplikat → `409 { error }`.
  - `DELETE /api/source-dirs/:id` → `204`; fehlt → `404 { error }`.
  - `SourceDirRow = { id: number; path: string }`.

- [ ] **Step 1: Failing Tests schreiben** — `server/src/routes/sourceDirRoutes.test.ts`:

```ts
import { describe, it, expect, beforeEach } from "vitest";
import request from "supertest";
import { createDb } from "./db.js";
import { createApp } from "./app.js";
import type { ScraperRunner } from "./scraperRunner.js";

function fakeRunner(): ScraperRunner {
  let running = false;
  return {
    sseClients: new Map(),
    start() {
      running = true;
      setTimeout(() => (running = false), 50);
    },
    isRunning() {
      return running;
    },
  };
}

describe("source-dirs API", () => {
  let db: ReturnType<typeof createDb>;
  let app: ReturnType<typeof createApp>;

  beforeEach(() => {
    db = createDb(":memory:");
    app = createApp(db, fakeRunner());
  });

  it("GET listet Einträge in Eingabereihenfolge", async () => {
    await request(app).post("/api/source-dirs").send({ path: "/media/a" });
    await request(app).post("/api/source-dirs").send({ path: "/media/b" });
    const res = await request(app).get("/api/source-dirs");
    expect(res.status).toBe(200);
    expect(res.body.dirs.map((d: { path: string }) => d.path)).toEqual(["/media/a", "/media/b"]);
  });

  it("POST legt Eintrag an und trimmt", async () => {
    const res = await request(app).post("/api/source-dirs").send({ path: "  /media/c  " });
    expect(res.status).toBe(201);
    expect(res.body.dir.path).toBe("/media/c");
  });

  it("POST leerer path → 400", async () => {
    const res = await request(app).post("/api/source-dirs").send({ path: "   " });
    expect(res.status).toBe(400);
  });

  it("POST Duplikat → 409", async () => {
    await request(app).post("/api/source-dirs").send({ path: "/media/a" });
    const res = await request(app).post("/api/source-dirs").send({ path: "/media/a" });
    expect(res.status).toBe(409);
  });

  it("DELETE entfernt Eintrag → 204; fehlender → 404", async () => {
    const created = await request(app).post("/api/source-dirs").send({ path: "/media/a" });
    const id = created.body.dir.id;
    const del = await request(app).delete(`/api/source-dirs/${id}`);
    expect(del.status).toBe(204);
    const missing = await request(app).delete(`/api/source-dirs/${id}`);
    expect(missing.status).toBe(404);
  });
});
```

- [ ] **Step 2: Tests laufen lassen (erwartet FAIL)**

Run: `npm test -w server -- src/routes/sourceDirRoutes.test.ts`
Expected: FAIL — `404` für alle Endpunkte (Route nicht gemountet).

- [ ] **Step 3: Route erstellen** — `server/src/routes/sourceDirRoutes.ts`:

```ts
import { Router } from "express";
import type Database from "better-sqlite3";

export interface SourceDirRow {
  id: number;
  path: string;
}

export function createSourceDirRouter(db: Database.Database): Router {
  const router = Router();

  router.get("/", (_req, res) => {
    const dirs = db
      .prepare("SELECT id, path FROM source_dirs ORDER BY id")
      .all() as SourceDirRow[];
    res.json({ dirs });
  });

  router.post("/", (req, res) => {
    const dirPath = typeof req.body?.path === "string" ? req.body.path.trim() : "";
    if (!dirPath) {
      res.status(400).json({ error: "path fehlt" });
      return;
    }
    try {
      const info = db.prepare("INSERT INTO source_dirs (path) VALUES (?)").run(dirPath);
      const dir = db
        .prepare("SELECT id, path FROM source_dirs WHERE id = ?")
        .get(info.lastInsertRowid) as SourceDirRow;
      res.status(201).json({ dir });
    } catch (err) {
      if (
        err instanceof Error &&
        "code" in err &&
        (err as { code?: string }).code === "SQLITE_CONSTRAINT_UNIQUE"
      ) {
        res.status(409).json({ error: "Pfad existiert bereits" });
        return;
      }
      throw err;
    }
  });

  router.delete("/:id", (req, res) => {
    const id = Number(req.params.id);
    const info = db.prepare("DELETE FROM source_dirs WHERE id = ?").run(id);
    if (info.changes === 0) {
      res.status(404).json({ error: "Eintrag nicht gefunden" });
      return;
    }
    res.status(204).end();
  });

  return router;
}
```

- [ ] **Step 4: Route mounten** — `server/src/app.ts`:

Import nach `createConfigRouter` ergänzen:
```ts
import { createSourceDirRouter } from "./routes/sourceDirRoutes.js";
```
Nach `app.use("/api/config", createConfigRouter(options));` ergänzen:
```ts
  app.use("/api/source-dirs", createSourceDirRouter(db));
```

- [ ] **Step 5: Tests laufen lassen (erwartet PASS)**

Run: `npm test -w server -- src/routes/sourceDirRoutes.test.ts`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add server/src/routes/sourceDirRoutes.ts server/src/routes/sourceDirRoutes.test.ts server/src/app.ts
git commit -m "feat(server): CRUD-Routen für Quellverzeichnis-Liste"
```

---

### Task 3: Frontend — API-Client

**Files:**
- Modify: `client/src/api.ts`

**Interfaces:**
- Consumes: Endpunkte aus Task 2.
- Produces:
  - `SourceDir = { id: number; path: string }`
  - `getSourceDirs(): Promise<{ dirs: SourceDir[] }>`
  - `addSourceDir(path: string): Promise<{ dir: SourceDir }>`
  - `deleteSourceDir(id: number): Promise<void>`

- [ ] **Step 1: Typ + Methoden ergänzen** — `client/src/api.ts`, direkt nach `ConfigInfo`:

```ts
export interface SourceDir {
  id: number;
  path: string;
}
```

Im `api`-Objekt (z. B. nach `saveGenres`) ergänzen:

```ts
  getSourceDirs: () => request<{ dirs: SourceDir[] }>("/api/source-dirs"),
  addSourceDir: (path: string) =>
    request<{ dir: SourceDir }>("/api/source-dirs", {
      method: "POST",
      body: JSON.stringify({ path }),
    }),
  deleteSourceDir: (id: number) =>
    request<void>(`/api/source-dirs/${id}`, { method: "DELETE" }),
```

- [ ] **Step 2: Build verifiziert Typen**

Run: `npm run build -w client`
Expected: kein TypeScript-Fehler.

- [ ] **Step 3: Commit**

```bash
git add client/src/api.ts
git commit -m "feat(client): API-Methoden für Quellverzeichnis-Liste"
```

---

### Task 4: Frontend — Dropdown + „Liste bearbeiten"-Panel

**Files:**
- Modify: `client/src/pages/ConfigPage.tsx`

**Interfaces:**
- Consumes: `api.getSourceDirs/addSourceDir/deleteSourceDir` (Task 3), `api.startJob` (unverändert).
- Produces: Dropdown-Auswahl, Freitext-Fallback, editierbares Panel. `POST /api/jobs` bekommt weiterhin `source_dir` als String.

- [ ] **Step 1: Komponente umbauen** — `client/src/pages/ConfigPage.tsx` vollständig ersetzen:

```tsx
import { useState, useEffect } from "react";
import { useNavigate } from "react-router-dom";
import { api, type SourceDir } from "../api.js";

const CUSTOM = "__custom__";

export default function ConfigPage() {
  const [dirs, setDirs] = useState<SourceDir[]>([]);
  const [selection, setSelection] = useState<string>(CUSTOM);
  const [customDir, setCustomDir] = useState("/media");
  const [outputFile, setOutputFile] = useState("scraper_output.txt");
  const [recursive, setRecursive] = useState(false);
  const [skipSeries, setSkipSeries] = useState(true);
  const [scanAll, setScanAll] = useState(false);
  const [usePlot, setUsePlot] = useState(false);
  const [lowScore, setLowScore] = useState("12");
  const [config, setConfig] = useState<{ media_dir: string } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [showManage, setShowManage] = useState(false);
  const [newDir, setNewDir] = useState("");
  const navigate = useNavigate();

  useEffect(() => {
    api
      .getConfig()
      .then((c) => {
        setConfig(c);
        setCustomDir(c.media_dir);
      })
      .catch(() => undefined);
    loadDirs();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function loadDirs() {
    try {
      const { dirs } = await api.getSourceDirs();
      setDirs(dirs);
      setSelection((prev) =>
        prev === CUSTOM || dirs.some((d) => d.path === prev) ? prev : (dirs[0]?.path ?? CUSTOM)
      );
    } catch {
      /* Liste nicht ladbar → Freitext bleibt */
    }
  }

  const sourceDir = selection === CUSTOM ? customDir : selection;

  async function start() {
    setError(null);
    const flags: string[] = [];
    if (recursive) flags.push("--recursive");
    if (skipSeries) flags.push("--skip-series");
    if (scanAll) flags.push("--scan-all");
    if (usePlot) flags.push("--use-plot-similarity");
    flags.push(`--low-score-threshold=${lowScore}`);
    try {
      const { job } = await api.startJob({
        source_dir: sourceDir,
        output_file: outputFile || undefined,
        flags,
      });
      navigate(`/jobs/${job.id}`);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }

  async function addDir() {
    const p = newDir.trim();
    if (!p) return;
    setError(null);
    try {
      await api.addSourceDir(p);
      setNewDir("");
      await loadDirs();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }

  async function removeDir(id: number) {
    setError(null);
    try {
      await api.deleteSourceDir(id);
      await loadDirs();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }

  return (
    <div>
      <h2>Scraper starten</h2>
      {config && <p>Media-Verzeichnis: {config.media_dir}</p>}
      <form
        onSubmit={(e) => {
          e.preventDefault();
          void start();
        }}
      >
        <label>
          Quellverzeichnis
          <select value={selection} onChange={(e) => setSelection(e.target.value)}>
            {dirs.length === 0 && <option value={CUSTOM}>— (keine Einträge) —</option>}
            {dirs.map((d) => (
              <option key={d.id} value={d.path}>
                {d.path}
              </option>
            ))}
            <option value={CUSTOM}>Eigener Pfad…</option>
          </select>
          <button type="button" onClick={() => setShowManage((s) => !s)}>
            Liste bearbeiten
          </button>
        </label>
        {selection === CUSTOM && (
          <label>
            Eigener Pfad
            <input type="text" value={customDir} onChange={(e) => setCustomDir(e.target.value)} />
          </label>
        )}
        {showManage && (
          <div>
            <div>
              <input
                type="text"
                value={newDir}
                placeholder="Pfad hinzufügen"
                onChange={(e) => setNewDir(e.target.value)}
              />
              <button type="button" onClick={() => void addDir()}>
                Hinzufügen
              </button>
            </div>
            {dirs.length === 0 && <p>Keine Einträge — bitte einen Pfad anlegen.</p>}
            <ul>
              {dirs.map((d) => (
                <li key={d.id}>
                  {d.path}
                  <button type="button" onClick={() => void removeDir(d.id)}>
                    Entfernen
                  </button>
                </li>
              ))}
            </ul>
          </div>
        )}
        <label>
          Output-Datei
          <input type="text" value={outputFile} onChange={(e) => setOutputFile(e.target.value)} />
        </label>
        <label>
          <input type="checkbox" checked={recursive} onChange={(e) => setRecursive(e.target.checked)} /> rekursiv
        </label>
        <label>
          <input type="checkbox" checked={skipSeries} onChange={(e) => setSkipSeries(e.target.checked)} /> Serien überspringen
        </label>
        <label>
          <input type="checkbox" checked={scanAll} onChange={(e) => setScanAll(e.target.checked)} /> scan-all (ohne Genre-Filter)
        </label>
        <label>
          <input type="checkbox" checked={usePlot} onChange={(e) => setUsePlot(e.target.checked)} /> LLM-Plot-Vergleich
        </label>
        <label>
          Low-Score-Schwelle
          <input type="text" value={lowScore} onChange={(e) => setLowScore(e.target.value)} />
        </label>
        {error && <p style={{ color: "red" }}>{error}</p>}
        <button type="submit">Start</button>
      </form>
    </div>
  );
}
```

- [ ] **Step 2: Build verifiziert**

Run: `npm run build -w client`
Expected: kein TypeScript-Fehler.

- [ ] **Step 3: Commit**

```bash
git add client/src/pages/ConfigPage.tsx
git commit -m "feat(client): Quellverzeichnis-Dropdown mit editierbarer Liste"
```

---

### Task 5: Gesamt-Verifikation

**Files:** keine Änderungen.

- [ ] **Step 1: Server-Tests**

Run: `npm test`
Expected: alle Vitest-Suites PASS (inkl. neuer `sourceDirRoutes.test.ts` und `db.test.ts`).

- [ ] **Step 2: Builds beider Pakete**

Run: `npm run build`
Expected: Server-`tsc` + Client-`tsc` ohne Fehler.

- [ ] **Step 3: Browser-Smoke-Test (manuell)**

Backend mit Key starten (`TMDB_API_KEY=<key> npm run dev -w server`), Client (`npm run dev -w client`), in der ConfigPage:
1. Liste laden → Dropdown zeigt Einträge.
2. „Liste bearbeiten" → Pfad hinzufügen → erscheint im Dropdown.
3. Eintrag entfernen → verschwindet aus Dropdown.
4. „Eigener Pfad…" → Textfeld erscheint, Eingabe übernimmt.
5. Neustart des Backends → Einträge weiterhin vorhanden (Persistenz).

## Self-Review

- **Spec coverage:** Schema (T1), CRUD-Routen (T2), API-Client (T3), Dropdown+Panel (T4), Verifikation (T5). Edge-Cases (leer/duplikat/Entfernen-Auswahl) in T2/T4 abgedeckt. Kein Dateisystem-Scan (Nicht-Ziel) — nicht implementiert.
- **Placeholder:** keine „TBD"/„appropriate handling". Alle Schritte enthalten konkreten Code.
- **Type consistency:** `SourceDirRow` (Server, T2) und `SourceDir` (Client, T3) haben identische Felder `id: number; path: string`. `createSourceDirRouter` konsistent in T2 def. und in T2 gemountet. `deleteSourceDir` Rückgabe `void` via 204 (T3) entspricht 204 in T2.
