# add_rating-ui Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Web-UI + Docker-Service, das den `add_rating.py`-CLI als Subprozess ausführt und dessen Jobs/Logs/Ergebnisse verwaltet.

**Architecture:** Node/TypeScript-Backend spawnt `add_rating.py` (Subprozess, SSE-Live-Log), React/TypeScript-Frontend verwaltet Jobs/Config/Ergebnisse. Eng an `movie-scraper-ui` angelehnt; `add_rating` und `movie_nfo_lib` werden im Dockerfile aus privaten Git-Repos installiert.

**Tech Stack:** Node 20, TypeScript, Express, better-sqlite3, React 18, Vite, vitest; Docker (Node+Python), UNRAID-compose.

## Global Constraints

- Repo `add_rating-ui` (Docker-Service/Container-Name: `add-rating-ui`, Hyphen).
- Port `10014:3000`.
- Output-/Log-Dateien → `/data`; `.plot.txt` → `/media` (`:rw`).
- `USER 99:100` + `umask 002` im Dockerfile (Berechtigungsfix).
- `add_rating` + `movie_nfo_lib` aus privaten Git-Repos, `GIT_TOKEN` Build-Arg (nur Build-Zeit).
- Kein Kopieren von add_rating-Logik in dieses Repo.
- Referenz-Baseline: `C:/repos/movie-scraper-ui` (Server- und Client-Struktur übernehmen und anpassen).
- Arbeit auf Branch `main` von `add_rating-ui`; Basisfix (`--log-file`-Flag) in `C:/repos/add_rating` auf Branch `main`.

---

### Task 1: add_rating.py — konfigurierbares `--log-file`

**Files:**
- Modify: `C:/repos/add_rating/add_rating.py` (argparse + `search_path` log_path)
- Test: `C:/repos/add_rating/tests/test_log_flag.py`

**Interfaces:**
- Produces: CLI-Option `--log-file PATH`; `search_path` nutzt `args.log_file` statt hartcodiertem `<source_dir>/addrating_log.txt`, wenn gesetzt.

- [ ] **Step 1: Write failing test**

```python
# tests/test_log_flag.py
import io
import sys
import unittest.mock as mock


def test_log_path_flag_used():
    from add_rating import search_path

    captured = []

    def fake_main(source_dir, output_file, cfg=None):
        # Stub search_path internals; only verify log_path routing via mocks below.
        captured.append((source_dir, output_file))
        return

    # search_path writes log via open(log_path). We assert the resolved log_path
    # by monkeypatching add_rating's search_path-level open calls.
    with mock.patch("add_rating.os.makedirs", return_value=None), \
         mock.patch("builtins.open", mock.mock_open()) as m, \
         mock.patch("add_rating.os.path.exists", return_value=True), \
         mock.patch("add_rating.os.path.isdir", return_value=True):
        search_path("/media/test", "/data/rating_output.txt",
                    type("Cfg", (), {"log_file": "/data/addrating_log.txt"})())

    # The log open call must use the flag value, not <source>/addrating_log.txt.
    write_calls = [c for c in m.call_args_list if c[0] and "log" in str(c[0][0])]
    assert write_calls, "expected a log open call"
    assert str(write_calls[0][0][0]) == "/data/addrating_log.txt"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/Scripts/python.exe -m pytest tests/test_log_flag.py -q`
Expected: FAIL — `search_path` ignoriert `log_file`, verwendet weiter `<source_dir>/addrating_log.txt`.

- [ ] **Step 3: Add `--log-file` argparse option**

In `add_rating.py` neben `--max-days`:

```python
parser.add_argument('--log-file', default=None,
                    help='Path for the log file (default: <source_dir>/addrating_log.txt)')
```

- [ ] **Step 4: Route log_path via the flag in `search_path`**

Ersetze:

```python
log_path = os.path.join(source_dir, 'addrating_log.txt')
```

durch:

```python
log_path = cfg.log_file if getattr(cfg, 'log_file', None) else os.path.join(source_dir, 'addrating_log.txt')
```

Und stelle sicher, dass `cfg.log_file` in `main()` gesetzt wird (in den `RunConfig(...)`-Aufruf als `log_file=args.log_file`).

- [ ] **Step 5: Run test to verify it passes**

Run: `.venv/Scripts/python.exe -m pytest tests/test_log_flag.py -q`
Expected: PASS

- [ ] **Step 6: Run full suite**

Run: `.venv/Scripts/python.exe -m pytest tests/test_metadata.py tests/test_text_utils.py tests/test_land_und_jahr_check.py tests/test_log_flag.py -q`
Expected: all PASS

- [ ] **Step 7: Commit (in add_rating)**

```bash
git add add_rating.py tests/test_log_flag.py
git commit -m "feat: add --log-file flag to route log output (container support)"
```

---

### Task 2: Repo-Scaffold

**Files:**
- Create: `C:/repos/add_rating-ui/package.json`, `.gitignore`, `.dockerignore`
- Copy baseline: `server/package.json`, `server/tsconfig.json`, `server/vitest.config.ts`, `client/package.json`, `client/tsconfig.json`, `client/index.html`, `client/vite.config.ts` aus `movie-scraper-ui` (unverändert übernehmen).

**Interfaces:**
- Produces: npm-workspace, Server/Client-Pakete, vitest-Konfiguration.

- [ ] **Step 1: Init repo & root package.json**

```bash
cd C:/repos/add_rating-ui && git init
```

`package.json` (identisch zur movie-scraper-ui-Wurzel):

```json
{
  "name": "add-rating-ui",
  "private": true,
  "workspaces": ["server", "client"],
  "scripts": {
    "dev": "concurrently -n server,client -c blue,green \"npm run dev -w server\" \"npm run dev -w client\"",
    "build": "npm run build -w client && npm run build -w server",
    "test": "npm run test -w server"
  },
  "devDependencies": {
    "concurrently": "^9.1.0"
  },
  "allowScripts": {
    "better-sqlite3@11.10.0": true,
    "esbuild@0.28.2": true,
    "esbuild@0.25.12": true,
    "esbuild@0.21.5": true
  }
}
```

- [ ] **Step 2: Copy server/client scaffolding from movie-scraper-ui**

```bash
cp -r C:/repos/movie-scraper-ui/server/package.json C:/repos/add_rating-ui/server/
cp -r C:/repos/movie-scraper-ui/server/tsconfig.json C:/repos/add_rating-ui/server/
cp -r C:/repos/movie-scraper-ui/server/vitest.config.ts C:/repos/add_rating-ui/server/
cp -r C:/repos/movie-scraper-ui/client/package.json C:/repos/add_rating-ui/client/
cp -r C:/repos/movie-scraper-ui/client/tsconfig.json C:/repos/add_rating-ui/client/
cp -r C:/repos/movie-scraper-ui/client/index.html C:/repos/add_rating-ui/client/
cp -r C:/repos/movie-scraper-ui/client/vite.config.ts C:/repos/add_rating-ui/client/
```

- [ ] **Step 3: .gitignore & .dockerignore**

```gitignore
# .gitignore
node_modules/
dist/
*.log
__pycache__/
```

```gitignore
# .dockerignore
node_modules
dist
.git
```

- [ ] **Step 4: Install & verify build baseline**

```bash
npm ci && npm run build -w client && npm run build -w server
```
Expected: beide Builds erfolgreich (kein add_rating-spezifischer Code nötig).

- [ ] **Step 5: Commit**

```bash
git add .
git commit -m "chore: scaffold add_rating-ui workspaces from movie-scraper-ui"
```

---

### Task 3: Server — db.ts

**Files:**
- Create: `server/src/db.ts`
- Test: `server/src/db.test.ts`

**Interfaces:**
- Produces: `initSchema(db)`, `createDb(dbPath)`; Tabelle `jobs` mit `source_dir`, `output_file`, `log_file`, `status`, `flags`, Zeitstempeln.

- [ ] **Step 1: Write failing test**

```typescript
// server/src/db.test.ts
import { describe, it, expect } from "vitest";
import { createDb } from "./db.js";

describe("createDb", () => {
  it("creates jobs and job_log tables and resets stale running jobs", () => {
    const db = createDb(":memory:");
    db.prepare("INSERT INTO jobs (source_dir, status, flags) VALUES ('/media/x','running','[]')").run();
    const db2 = createDb(":memory:");
    // :memory: ist pro Verbindung isoliert, daher nur Schema-Check:
    const t = db2.prepare("SELECT name FROM sqlite_master WHERE type='table'").all();
    expect(t.map((r) => (r as { name: string }).name)).toEqual(
      expect.arrayContaining(["jobs", "job_log"])
    );
    db.close();
    db2.close();
  });
});
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd server && npx vitest run src/db.test.ts`
Expected: FAIL — `./db.js` existiert nicht.

- [ ] **Step 3: Implement db.ts** (aus movie-scraper-ui kopieren + `log_file`-Spalte ergänzen)

```typescript
import Database from "better-sqlite3";
import fs from "node:fs";
import path from "node:path";

export function initSchema(db: Database.Database): void {
  db.exec(`
    CREATE TABLE IF NOT EXISTS jobs (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      source_dir TEXT NOT NULL,
      output_file TEXT,
      log_file TEXT,
      status TEXT NOT NULL DEFAULT 'running'
        CHECK (status IN ('running','done','failed','cancelled')),
      flags TEXT NOT NULL DEFAULT '[]',
      created_at TEXT NOT NULL DEFAULT (datetime('now')),
      finished_at TEXT
    );
    CREATE TABLE IF NOT EXISTS job_log (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
      line TEXT NOT NULL,
      created_at TEXT NOT NULL DEFAULT (datetime('now'))
    );
    CREATE TABLE IF NOT EXISTS source_dirs (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      path TEXT NOT NULL UNIQUE,
      created_at TEXT NOT NULL DEFAULT (datetime('now'))
    );
  `);
}

export function createDb(dbPath: string): Database.Database {
  if (dbPath !== ":memory:") {
    fs.mkdirSync(path.dirname(dbPath), { recursive: true });
  }
  const db = new Database(dbPath);
  db.pragma("journal_mode = WAL");
  db.pragma("foreign_keys = ON");
  initSchema(db);
  db.prepare(
    "UPDATE jobs SET status = 'failed', finished_at = datetime('now') WHERE status = 'running'"
  ).run();
  return db;
}
```

- [ ] **Step 4: Run test to verify it passes**

Run: `cd server && npx vitest run src/db.test.ts`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add server/src/db.ts server/src/db.test.ts
git commit -m "feat(server): db schema with log_file column"
```

---

### Task 4: Server — runner.ts (spawnt add_rating.py)

**Files:**
- Create: `server/src/runner.ts`
- Test: `server/src/runner.test.ts`

**Interfaces:**
- Consumes: JobRow (source_dir, output_file, log_file, flags), DB
- Produces: `createAddRatingRunner(db, opts)` mit `start(jobId, args, cwd, env)`, `isRunning()`, `cancel()`, `sseClients`.

- [ ] **Step 1: Write failing test** (Stub-CLI)

```typescript
// server/src/runner.test.ts
import { describe, it, expect } from "vitest";
import Database from "better-sqlite3";
import { createAddRatingRunner } from "./runner.js";

describe("createAddRatingRunner", () => {
  it("marks job done on zero exit", async () => {
    const db = new Database(":memory:");
    db.exec("CREATE TABLE jobs (id INTEGER PRIMARY KEY, source_dir TEXT, output_file TEXT, log_file TEXT, status TEXT, flags TEXT, created_at TEXT, finished_at TEXT)");
    const runner = createAddRatingRunner(db as never, { pythonCmd: "node" });
    // Stub-CLI: node -e "process.exit(0)"
    runner.start(1, ["-e", "process.exit(0)"], process.cwd(), {});
    await new Promise((r) => setTimeout(r, 300));
    const row = db.prepare("SELECT status FROM jobs WHERE id=1").get() as { status: string };
    expect(row.status).toBe("done");
    db.close();
  });
});
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd server && npx vitest run src/runner.test.ts`
Expected: FAIL — `./runner.js` existiert nicht.

- [ ] **Step 3: Implement runner.ts** (aus `movie-scraper-ui/scraperRunner.ts` übernehmen; nur Namen/Logik identisch)

```typescript
import { spawn, type ChildProcess } from "node:child_process";
import type Database from "better-sqlite3";

export interface JobRow {
  id: number;
  source_dir: string;
  output_file: string | null;
  log_file: string | null;
  status: string;
  flags: string;
  created_at: string;
  finished_at: string | null;
}

export interface AddRatingRunner {
  start(jobId: number, args: string[], cwd: string, env: NodeJS.ProcessEnv): void;
  isRunning(): boolean;
  cancel(): boolean;
  sseClients: Map<number, (line: string) => void>;
}

interface Options { pythonCmd?: string; sseClients?: Map<number, (line: string) => void>; }

export function createAddRatingRunner(db: Database.Database, opts: Options = {}): AddRatingRunner {
  const pythonCmd = opts.pythonCmd ?? "python";
  const sseClients = opts.sseClients ?? new Map();
  let child: ChildProcess | null = null;
  let running = false;
  let cancelled = false;

  function finish(jobId: number, status: string): void {
    running = false;
    child = null;
    db.prepare("UPDATE jobs SET status=?, finished_at=datetime('now') WHERE id=?").run(status, jobId);
    sseClients.get(jobId)?.(`__STATUS__${status}`);
  }

  return {
    sseClients,
    start(jobId, args, cwd, env) {
      if (running) throw new Error("Es läuft bereits ein Scrape");
      running = true;
      cancelled = false;
      child = spawn(pythonCmd, args, { cwd, env });
      child.stdout?.on("data", (c: Buffer) => {
        for (const line of c.toString().split("\n")) {
          if (!line.trim()) continue;
          db.prepare("INSERT INTO job_log (job_id, line) VALUES (?,?)").run(jobId, line);
          sseClients.get(jobId)?.(line);
        }
      });
      child.stderr?.on("data", (c: Buffer) => {
        for (const line of c.toString().split("\n")) {
          if (!line.trim()) continue;
          db.prepare("INSERT INTO job_log (job_id, line) VALUES (?,?)").run(jobId, "ERR " + line);
          sseClients.get(jobId)?.(`ERR ${line}`);
        }
      });
      child.on("error", (err) => finish(jobId, "failed"));
      child.on("close", (code) => {
        if (cancelled) finish(jobId, "cancelled");
        else if (code === 0) finish(jobId, "done");
        else finish(jobId, "failed");
      });
    },
    isRunning() { return running; },
    cancel() {
      if (!running || !child) return false;
      cancelled = true;
      try { child.kill("SIGKILL"); } catch { /* ok */ }
      return true;
    },
  };
}
```

- [ ] **Step 4: Run test to verify it passes**

Run: `cd server && npx vitest run src/runner.test.ts`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add server/src/runner.ts server/src/runner.test.ts
git commit -m "feat(server): add_rating runner spawning subprocess"
```

---

### Task 5: Server — jobRoutes.ts (add_rating-Argumente, Output nach /data)

**Files:**
- Create: `server/src/routes/jobRoutes.ts`
- Test: `server/src/routes/jobRoutes.test.ts`

**Interfaces:**
- Consumes: `AddRatingRunner.start(jobId, args, cwd, env)`
- Produces: POST `/api/jobs` erzeugt Job und ruft `add_rating.py <source_dir> --output-file /data/rating_output.txt --log-file /data/addrating_log.txt [flags]`; GET `/:id/stream` (SSE); POST `/:id/cancel`.

- [ ] **Step 1: Write failing test** (Argumente korrekt zusammengesetzt)

```typescript
// server/src/routes/jobRoutes.test.ts
import { describe, it, expect, vi } from "vitest";
import request from "supertest";
import express from "express";
import Database from "better-sqlite3";
import { createJobRouter } from "./jobRoutes.js";

function setup() {
  const db = new Database(":memory:");
  db.exec(`CREATE TABLE jobs (id INTEGER PRIMARY KEY AUTOINCREMENT, source_dir TEXT, output_file TEXT, log_file TEXT, status TEXT, flags TEXT, created_at TEXT DEFAULT (datetime('now')), finished_at TEXT);
           CREATE TABLE job_log (id INTEGER PRIMARY KEY AUTOINCREMENT, job_id INTEGER, line TEXT, created_at TEXT DEFAULT (datetime('now')));`);
  const started: { args: string[] }[] = [];
  const runner = {
    start: (_id: number, args: string[]) => { started.push({ args }); },
    isRunning: () => false,
    sseClients: new Map(),
  };
  const app = express();
  app.use(express.json());
  app.use("/api/jobs", createJobRouter(db, runner as never, { mediaDir: "/media", dataDir: "/data" }));
  return { app, db, started };
}

describe("jobRoutes", () => {
  it("builds add_rating args with output and log under /data", async () => {
    const { app, started } = setup();
    const res = await request(app).post("/api/jobs").send({ source_dir: "/media/tv/x", flags: ["--max-days", "0"] });
    expect(res.status).toBe(201);
    expect(started[0].args).toContain("/media/tv/x");
    expect(started[0].args).toContain("--output-file");
    expect(started[0].args).toContain("/data/rating_output.txt");
    expect(started[0].args).toContain("--log-file");
    expect(started[0].args).toContain("/data/addrating_log.txt");
    expect(started[0].args).toContain("--max-days");
  });
});
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd server && npx vitest run src/routes/jobRoutes.test.ts`
Expected: FAIL — Modul existiert nicht.

- [ ] **Step 3: Implement jobRoutes.ts**

```typescript
import { Router } from "express";
import path from "node:path";
import type Database from "better-sqlite3";
import type { AddRatingRunner, JobRow } from "../runner.js";

export function createJobRouter(
  db: Database.Database,
  runner: AddRatingRunner,
  opts: { mediaDir: string; dataDir: string }
): Router {
  const router = Router();

  router.get("/", (_req, res) => {
    res.json({ jobs: db.prepare("SELECT * FROM jobs ORDER BY id DESC").all() as JobRow[] });
  });

  router.post("/", (req, res) => {
    const source_dir = typeof req.body?.source_dir === "string" ? req.body.source_dir.trim() : "";
    if (!source_dir) { res.status(400).json({ error: "source_dir fehlt" }); return; }
    if (runner.isRunning()) { res.status(409).json({ error: "Es läuft bereits ein Job" }); return; }
    const flags = Array.isArray(req.body?.flags)
      ? req.body.flags.filter((f: unknown): f is string => typeof f === "string")
      : [];
    const output_file = path.posix.join(opts.dataDir, "rating_output.txt");
    const log_file = path.posix.join(opts.dataDir, "addrating_log.txt");
    const info = db
      .prepare("INSERT INTO jobs (source_dir, output_file, log_file, status, flags) VALUES (?,?,?,'running',?)")
      .run(source_dir, output_file, log_file, JSON.stringify(flags));
    const jobId = Number(info.lastInsertRowid);
    const args = [path.join("/app", "add_rating.py"), source_dir, "--output-file", output_file, "--log-file", log_file, ...flags];
    try {
      runner.start(jobId, args, opts.mediaDir, { ...process.env });
    } catch (err) {
      db.prepare("UPDATE jobs SET status='failed', finished_at=datetime('now') WHERE id=?").run(jobId);
      res.status(500).json({ error: String(err) });
      return;
    }
    res.status(201).json({ job: db.prepare("SELECT * FROM jobs WHERE id=?").get(jobId) });
  });

  router.get("/:id", (req, res) => {
    const job = db.prepare("SELECT * FROM jobs WHERE id=?").get(Number(req.params.id));
    if (!job) { res.status(404).json({ error: "nicht gefunden" }); return; }
    res.json({ job });
  });

  router.get("/:id/stream", (req, res) => {
    const id = Number(req.params.id);
    res.set({ "Content-Type": "text/event-stream", "Cache-Control": "no-cache" });
    res.flushHeaders();
    const send = (line: string) => res.write(`data: ${JSON.stringify({ line })}\n\n`);
    runner.sseClients.set(id, send);
    const rows = db.prepare("SELECT line FROM job_log WHERE job_id=? ORDER BY id").all(id) as { line: string }[];
    for (const r of rows) send(r.line);
    req.on("close", () => runner.sseClients.delete(id));
  });

  router.post("/:id/cancel", (_req, res) => {
    res.json({ ok: runner.cancel() });
  });

  return router;
}
```

- [ ] **Step 4: Run test to verify it passes**

Run: `cd server && npx vitest run src/routes/jobRoutes.test.ts`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add server/src/routes/jobRoutes.ts server/src/routes/jobRoutes.test.ts
git commit -m "feat(server): add_rating job routes routing output/log to /data"
```

---

### Task 6: Server — app.ts, index.ts, weitere Routen

**Files:**
- Create: `server/src/app.ts`, `server/src/index.ts`, `server/src/routes/configRoutes.ts`, `server/src/routes/resultRoutes.ts`, `server/src/routes/sourceDirRoutes.ts`

**Interfaces:**
- Consumes: `createJobRouter`, `AddRatingRunner`, `initSchema`/`createDb`
- Produces: Express-App mit `/api/jobs`, `/api/config`, `/api/results`, `/api/source-dirs`; `index.ts` startet Server.

- [ ] **Step 1: Copy & adapt from movie-scraper-ui**

Kopiere `app.ts`, `index.ts`, `configRoutes.ts`, `resultRoutes.ts`, `sourceDirRoutes.ts` aus `movie-scraper-ui/server/src/` und `routes/`. Anpassungen:

- `AppOptions` erhält `dataDir?: string` (default `/data`).
- `createApp(db, runner, options)` übergibt `{ mediaDir, dataDir }` an `createJobRouter`.
- `index.ts`: Env-Check `TMDB_API_KEY`; `DB_PATH`/`MEDIA_DIR`/`DATA_DIR`/`PORT`; `createAddRatingRunner` statt `createScraperRunner`; `MEDIA_DIR` default `/media`, `DATA_DIR` default `/data`.

- [ ] **Step 2: Implement `index.ts`**

```typescript
import path from "node:path";
import { createApp } from "./app.js";
import { createDb } from "./db.js";
import { createAddRatingRunner } from "./runner.js";

if (!process.env.TMDB_API_KEY) {
  console.error("FEHLER: TMDB_API_KEY ist nicht gesetzt. Abbruch.");
  process.exit(1);
}

const dbPath = process.env.DB_PATH ?? path.join(process.cwd(), "data", "scraper.db");
const db = createDb(dbPath);
const runner = createAddRatingRunner(db, { pythonCmd: process.env.PYTHON_CMD ?? "python" });
const app = createApp(db, runner, {
  clientDistDir: path.join(process.cwd(), "..", "client", "dist"),
  mediaDir: process.env.MEDIA_DIR ?? "/media",
  dataDir: process.env.DATA_DIR ?? "/data",
});
const port = Number(process.env.PORT ?? 3000);
app.listen(port, () => console.log(`add_rating-ui läuft auf http://localhost:${port}`));
```

- [ ] **Step 3: Build & run tests**

Run: `cd server && npm run build && npx vitest run`
Expected: build OK, alle Tests grün.

- [ ] **Step 4: Commit**

```bash
git add server/src
git commit -m "feat(server): app, index and supporting routes for add_rating-ui"
```

---

### Task 7: Client — ConfigPage mit add_rating-Flags

**Files:**
- Create/Copy: `client/src/App.tsx`, `client/src/main.tsx`, `client/src/pages/*`, `client/src/components/*` (aus movie-scraper-ui kopieren)
- Modify: `client/src/pages/ConfigPage.tsx` — Formular für add_rating-Flags.

**Interfaces:**
- Produces: UI-Formular, das `flags: string[]` an POST `/api/jobs` sendet.

- [ ] **Step 1: Copy client pages from movie-scraper-ui**

```bash
cp -r C:/repos/movie-scraper-ui/client/src/* C:/repos/add_rating-ui/client/src/
```

- [ ] **Step 2: Rewrite `ConfigPage.tsx`** — Formular für add_rating-Flags

Formularfelder (Checkboxen + Zahlenfelder), die `flags` aufbauen:

- Checkboxen: `--nfostatus-reset`, `--print-score`, `--print-recognized-meta-data`, `--use-plot-similarity`, `--write-plot-comparison-data`, `--enable-rescraping`
- Zahlen: `--max-days`, `--max-days-plot`, `--low-score-threshold`, `--year-diff-threshold`, `--plot-min-words`
- Freitext: zusätzliche Flags (String, leerzeichen-getrennt).

`submit()` sendet `{ source_dir, flags }` an POST `/api/jobs`. `source_dir` aus einem Dropdown, das GET `/api/source-dirs` befüllt.

- [ ] **Step 3: Build client**

Run: `cd client && npm run build`
Expected: build OK.

- [ ] **Step 4: Commit**

```bash
git add client/src
git commit -m "feat(client): config form for add_rating flags"
```

---

### Task 8: Dockerfile + compose.yaml

**Files:**
- Create: `Dockerfile`, `compose.yaml`

**Interfaces:**
- Produces: Image mit Node+Python, `USER 99:100`, `umask 002`; compose auf Port 10014, Volumes `/data` + `/media:rw`.

- [ ] **Step 1: Dockerfile** (aus movie-scraper-ui + add_rating-Installation + Berechtigungsfix)

```dockerfile
FROM node:20-slim AS build
WORKDIR /app
COPY package.json package-lock.json ./
COPY server/package.json server/package.json
COPY client/package.json client/package.json
RUN npm ci
COPY . .
RUN npm run build

FROM nikolaik/python-nodejs:python3.12-nodejs20-slim
WORKDIR /app
ENV NODE_ENV=production
ENV PYTHONUNBUFFERED=1
RUN apt-get update && apt-get install -y --no-install-recommends git && rm -rf /var/lib/apt/lists/*

ARG MOVIE_NFO_LIB_REF=v1.0.4
ARG ADD_RATING_REF=main
ARG GIT_TOKEN
RUN if [ -z "$GIT_TOKEN" ]; then echo "FEHLER: GIT_TOKEN leer"; exit 1; fi \
 && TOKEN_URLENC=$(printf '%s' "$GIT_TOKEN" | sed 's/@/%40/g; s/:/%3A/g; s/\//%2F/g') \
 && pip install --no-cache-dir --progress-bar off "movie-metadata @ git+https://x-access-token:${TOKEN_URLENC}@github.com/bmaeofu/movie_nfo_lib@${MOVIE_NFO_LIB_REF}" \
 && pip install --no-cache-dir --no-deps --progress-bar off "add-rating @ git+https://x-access-token:${TOKEN_URLENC}@github.com/bmaeofu/add_rating@${ADD_RATING_REF}" \
 && unset TOKEN_URLENC

COPY package.json package-lock.json ./
COPY server/package.json server/package.json
COPY client/package.json client/package.json
RUN npm ci --omit=dev
COPY --from=build /app/server/dist server/dist
COPY --from=build /app/client/dist client/dist

ENV DB_PATH=/data/scraper.db
ENV PORT=3000
ENV MEDIA_DIR=/media
ENV DATA_DIR=/data
VOLUME /data
EXPOSE 3000
USER 99:100
WORKDIR /app/server
CMD ["sh", "-c", "umask 002 && exec node dist/index.js"]
```

> Hinweis: Falls `add_rating` kein installierbares Paket ist (nur `add_rating.py`), stattdessen `COPY add_rating.py` oder ein kleiner Entrypoint, der `add_rating.py` als Pfad auflöst. Task 5 nutzt `path.join("/app","add_rating.py")` — entsprechend anpassen, sobald die Installationsform steht.

- [ ] **Step 2: compose.yaml**

```yaml
services:
  add-rating-ui:
    build:
      context: .
      args:
        GIT_TOKEN: ${GIT_TOKEN}
    container_name: add-rating-ui
    ports:
      - "10014:3000"
    environment:
      - TMDB_API_KEY=${TMDB_API_KEY}
      - OMDB_API_KEY=${OMDB_API_KEY}
      - OLLAMA_BASE_URL=${OLLAMA_BASE_URL}
      - OLLAMA_MODEL=${OLLAMA_MODEL}
    volumes:
      - /mnt/user/appdata/add-rating-ui:/data
      - /mnt/user/media:/media:rw
    restart: unless-stopped
```

- [ ] **Step 3: Validate YAML**

Run: `python -c "import yaml; yaml.safe_load(open('compose.yaml')); print('OK')"`
Expected: OK

- [ ] **Step 4: Commit**

```bash
git add Dockerfile compose.yaml
git commit -m "feat: Dockerfile and compose for add_rating-ui (USER 99:100, port 10014)"
```

---

## Self-Review

**Spec coverage:**
- Repo `add_rating-ui`, volle UI → Tasks 2, 6, 7
- Git-Install von `movie_nfo_lib` + `add_rating` → Task 8
- Output/Log nach `/data`, `.plot.txt` in `/media` → Tasks 1, 5
- `USER 99:100` + `umask 002` → Task 8
- Port 10014 → Task 8
- Config-Formular für Flags → Task 7

**Placeholder scan:** Task 8 enthält einen Hinweis zur Installationsform von `add_rating` (pip-Paket vs. Datei-Kopie) — bewusst markiert, da die `pyproject.toml` von `add_rating` noch keine `add-rating`-Paketdefinition garantiert. Vor Task 8 zu klären; übrige Tasks sind konkret.

**Type consistency:** `AddRatingRunner` (runner.ts) → `createJobRouter(db, runner, {mediaDir, dataDir})` (jobRoutes.ts) → `createApp(db, runner, options)` (app.ts) → `createAddRatingRunner` (index.ts). `log_file`-Spalte konsistent in db.ts und jobRoutes.ts. `--log-file`/`--output-file` konsistent zwischen Task 1 (add_rating.py) und Task 5 (jobRoutes).

## Execution Handoff

Plan gespeichert in `docs/superpowers/plans/2026-08-21-add_rating-ui.md`.

**Zwei Ausführungsoptionen:**

**1. Subagent-Driven (empfohlen)** — frischer Subagent pro Task, Review zwischen Tasks, schnelle Iteration

**2. Inline-Ausführung** — Tasks in dieser Session per executing-plans, Batch-Ausführung mit Checkpoints

Welchen Ansatz möchtest du?
