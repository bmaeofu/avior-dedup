# Rating Job Retry Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Allow add_rating-ui users to rerun a completed, failed, or cancelled job with identical parameters while selecting the first unused numbered output file.

**Architecture:** Store the original job unchanged. Add a retry endpoint that reads the saved source directory and flags, computes the first available output filename (`rating_output.txt`, then `rating_output_001.txt`, etc.), inserts a new job, and starts the existing runner. Add a matching action to the job detail page.

**Tech Stack:** Node 20, TypeScript, Express, better-sqlite3, React 18, Vite, Vitest.

## Global Constraints

- Retry is unavailable while another job is running.
- Retry preserves source directory and flags.
- Retry never overwrites an existing output file.
- Original jobs remain unchanged in the job history.
- Output files live in the job source directory on `/media`.
- Do not reintroduce `create_missing_nfo`; that workflow belongs to `movie-scraper-ui`.

---

### Task 1: Numbered output filename selection

**Files:**
- Modify: `server/src/routes/jobRoutes.ts`
- Test: `server/src/routes/jobRoutes.test.ts`

**Interfaces:**
- Add a local helper that receives a source directory and returns a relative output filename. It checks the filesystem through `fs.existsSync` and returns the first unused name from `rating_output.txt`, `rating_output_001.txt`, continuing with three-digit numbering.

- [ ] **Step 1: Write tests for base and numbered output selection**

Cover an empty directory, an existing base file, gaps in numbering, and several consecutive numbered files. Use a temporary directory and clean it after each test.

- [ ] **Step 2: Run the focused route tests and confirm the new cases fail**

Run: `cd server && npx vitest run src/routes/jobRoutes.test.ts`

Expected: new helper tests fail because the selector does not yet exist.

- [ ] **Step 3: Implement the selector**

Use `path.posix.join` for stored media paths and `fs.existsSync` against the configured source directory. Never overwrite an existing file.

- [ ] **Step 4: Run the focused tests and confirm they pass**

Run: `cd server && npx vitest run src/routes/jobRoutes.test.ts`

Expected: PASS.

### Task 2: Retry job API

**Files:**
- Modify: `server/src/routes/jobRoutes.ts`
- Modify: `server/src/routes/jobRoutes.test.ts`

**Interfaces:**
- Add `POST /api/jobs/:id/retry`.
- Success response: HTTP 201 with `{ job }` for a newly inserted job.
- Reject missing jobs with 404.
- Reject retries while `runner.isRunning()` is true with 409.
- Reuse the original `source_dir` and parsed `flags`; compute a fresh numbered output path and the normal `/data/addrating_log.txt` path.

- [ ] **Step 1: Add failing endpoint tests**

Test that retry creates a second job with identical source and flags, selects `rating_output_001.txt` when the base output exists, and starts the runner with the new job ID. Also test 404 and 409 responses.

- [ ] **Step 2: Run the focused tests and confirm failure**

Run: `cd server && npx vitest run src/routes/jobRoutes.test.ts`

Expected: retry endpoint tests fail with 404.

- [ ] **Step 3: Implement the endpoint**

Read the original row, parse its JSON flags defensively, calculate the next output name, insert the new row, build the same `python -m src.cli` arguments as the normal start route, and invoke `runner.start` with `/app` and the existing environment.

- [ ] **Step 4: Run the focused tests**

Run: `cd server && npx vitest run src/routes/jobRoutes.test.ts`

Expected: PASS.

### Task 3: Frontend retry action

**Files:**
- Modify: `client/src/api.ts`
- Modify: `client/src/pages/JobDetailPage.tsx`

**Interfaces:**
- Add `api.retryJob(id: number): Promise<{ job: Job }>` calling `POST /api/jobs/:id/retry`.
- Show the action only when the loaded job status is not `running`.
- On success, navigate to the new job detail page.
- Display request errors and prevent duplicate clicks while submitting.

- [ ] **Step 1: Implement the typed API method**

Use the existing `request` helper and `Job` type.

- [ ] **Step 2: Add the detail-page action**

Add a button labeled `Mit gleichen Parametern erneut starten`. Keep the existing cancel action for running jobs. Disable the retry button while the request is pending.

- [ ] **Step 3: Build the client**

Run: `cd client && npm run build`

Expected: PASS.

### Task 4: Documentation

**Files:**
- Modify: `AGENTS.md`

- [ ] **Step 1: Document the retry contract**

Record that reruns create a new job with identical source directory and flags, preserve the old job, and select the first available output name in the sequence `rating_output.txt`, `rating_output_001.txt`, `rating_output_002.txt`, etc. State that missing-NFO creation remains owned by `movie-scraper-ui`.

### Task 5: Verification

**Files:**
- No source changes.

- [ ] **Step 1: Run server build and tests**

Run: `cd server && npm run build && npx vitest run`

Expected: build succeeds and all tests pass.

- [ ] **Step 2: Run client build**

Run: `cd client && npm run build`

Expected: build succeeds.
