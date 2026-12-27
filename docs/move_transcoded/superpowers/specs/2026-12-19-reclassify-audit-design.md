# Reclassification audit for existing media-pool directories

> **Update 2026-12-27:** The OpenCode Go auto-catalog fallback was removed because the app cannot call OpenCode Go directly without a proxy. The paid chat fallback now requires explicitly configured `LLM_CHAT_PAID_BASE_URL`, `LLM_CHAT_PAID_MODEL` and `LLM_CHAT_PAID_API_KEY`; all other parts of this design remain unchanged.

## Context

`move_transcoded` sorts avior-go transcodes into `KrimiHD`, `SerienHD`, `DokHD`,
`MusikvideosHD` and `Unterhaltung`. Since the `LLM_CHAT_*` fallback was added,
new recordings are classified far more reliably. Existing directories were
mostly created before that fallback and were assigned with keyword rules only.

The current trees contain roughly 4,200 directories and 175,000 files
(`KrimiHD` 469 dirs / 44,962 files, `SerienHD` 1,210 / 44,735, `DokHD` 2,545 /
85,543). The production LLM cache holds 727 verdicts, so a full review needs
new requests. This is a read-only audit: the deliverable is a list of proposed
corrections for operator approval, never an automatic move.

## Goals

- Find existing entries in `KrimiHD`, `SerienHD` and `DokHD` whose content does
  not match their genre root.
- Base the judgement on file name and EPG metadata/plot (and the LLM), not on
  the current directory.
- Separate confident corrections from cases that need human review.
- Produce a reusable, resumable report that can later become a move plan.

## Non-goals

- No moves, renames, NFO edits or changes to the media pool.
- No new web route, UI page or job kind.
- No replacement of the deterministic classification rules in `classify.py`.
- No change to the production LLM cache format or its existing verdicts.

## Approved decisions

1. **Correctness basis**: content decides. Only clear mismatches go into the
   correction list; uncertain ones go into a separate review list.
2. **Krimi boundary**: strict. Genuine investigator/crime series (Tatort, SOKO,
   Polizeiruf, murder investigations) belong in `KrimiHD`; a clear case sitting
   in `SerienHD` is reported as a mismatch. Comedy or drama with incidental
   crime content is not automatically "krimi".
3. **Audit unit**: hybrid. One to three representative recordings per
   directory; if their signals disagree, the directory is marked "mixed" and
   its samples go to the review list, not the correction list.
4. **Execution**: the container owns the `LLM_CHAT_*` credentials. The operator
   starts one `docker exec` run; the resulting report is read from the shared
   appdata directory. This machine has neither a container connection nor the
   API key. The free model always runs first; after a quota stop or failed
   chunk, the explicitly configured `LLM_CHAT_PAID_*` fallback answers the
   remaining items. (Originally this selected the cheapest OpenCode Go
   subscription model; that auto-catalog path was removed on 2026-12-27.)
   The same fallback applies to normal genre classification and the
   single-movie LLM review.
5. **Targets**: all categories are proposed. `dok -> DokHD`,
   `krimi -> KrimiHD`, `serien -> SerienHD`, `musik -> MusikvideosHD`,
   `unterhaltung -> Unterhaltung, Kabarret & Comedy`, and `filme ->` back to
   the configured source directory (e.g. `HD720`) for scraping, never directly
   into `FilmeHD`.
6. **Approach**: a new read-only CLI mode, not a standalone script and not a UI
   job.

## Architecture

- `src/avior_dedup/move_transcoded/reclassify.py` (new, pure logic):
  directory scan, sample selection, EPG extraction, verdict aggregation,
  confidence classification and report writing.
- `src/avior_dedup/move_transcoded/cli.py`: add `--reclassify-audit`. The flag
  is an exclusive alternative to `--apply`, `--dry-run` and `--undo`; it loads
  the config, runs the audit and returns 0 on a completed report (also when
  some items were unresolved), 1 on a fatal setup error or a quota abort after
  a partial report has been written. `--reclassify-only NAMES` restricts a run
  to comma-separated directory labels for the real-data calibration.
- `src/avior_dedup/move_transcoded/llm_genre.py`: add optional `cache_name`
  and `stats` parameters to `suggest_genres` (and `cache_name` to `_load_cache`
  / `_store_cache`). The default cache stays `llm_genre_cache.json`; the audit
   uses `llm_genre_audit_cache.json` in `module_data_dir()` so generic recording
   names cannot pollute the production cache. Paid fallback verdicts are kept
   in a separate `_paid.json` cache. The explicit `LLM_CHAT_PAID_BASE_URL` /
   `LLM_CHAT_PAID_MODEL` pair is logged at run start as `LLM PAID SELECTION:`;
   the Go catalog auto-selection described in the original design was removed
   on 2026-12-27. `stats` receives `failed_chunks` and
  `aborted`; a successful fallback clears those flags. When a report was
  written, failed chunks are a warning and the job exits 0 ("completed with
  warnings"); a quota abort still exits 1 because a re-run is required.
- Reuse `movie_metadata.text_utils.read_text_raw` and
  `movie_metadata.metadata.epg_description` for sidecar parsing. No new parser.
- Reuse `Config.organize_dirs`, `Config.genres` and `Config.source_dirs` for
  roots and target names.

## Data flow

1. Walk every directory below each configured organize root, including files
   directly in a root. Ignore hidden directories and marker files.
2. For each directory, pick up to three representative video files. Prefer
   files with a `.txt` sidecar, then `.log`, then any video file. Read each
   sidecar once; build `(unique_stem, epg_metadata, plot)` where `unique_stem`
   contains the directory name so cache keys stay unique.
3. Call `llm_genre.suggest_genres(..., cache_name="llm_genre_audit_cache.json")`
   with `Settings.from_env()`. Existing pacing (`LLM_CHAT_RPM`), chunking,
   timeout and quota-abort behaviour apply. A stopped run writes the verdicts
   collected so far; a re-run continues from the cache.
4. For each directory, combine the LLM verdict with deterministic evidence
   from `classify.py` rules: explicit EPG genre words, `Info=`/`Title=` text,
   file-name keywords and known series names. The current root is recorded as
   context only and never counted as evidence for correctness.
5. Apply the confidence rules, write the Markdown and CSV reports to the
   state directory (`Path(cfg.log_file).parent`, i.e. `/state` in the
   container). Do not touch any media file.

## Confidence rules

- **Correction (confident)**: the LLM chooses a configured genre that differs
  from the current root and at least one independent signal agrees with it
  (explicit EPG genre wording or a matching rule from `classify.py`), with no
  contradicting signal. For `filme`, no second signal is required when the
  plot/EPG clearly describes a feature film and the LLM says `filme`.
- **Review (uncertain)**: only one signal, conflicting signals, `unknown`, no
  usable sidecar, or a directory whose samples disagree (mixed). `krimi`
  versus `serien` without a clear investigator clue always stays in review.
- A directory with no verdict at all is not listed as an error; it is counted
  in the report summary under `unresolved`.

## Report format

Markdown file `reclassify_report.md`:

- Header: generation time, app version/commit, roots, model, counts
  (`corrections`, `review`, `mixed`, `unresolved`, `failed_chunks`).
- Section "Corrections": current path, proposed target, LLM genre, short
  reason, evidence snippet, confidence.
- Section "Review": same columns plus the reason it is not confident.
- Summary table: counts per current root and proposed target.

CSV file `reclassify_report.csv`: same rows with columns
`directory,current_root,proposed_target,llm_genre,reason,evidence,category`.
Both files are rewritten on each run; no other report is overwritten.

## Execution and verification

1. **Unit tests** (`tests/test_move_transcoded_reclassify.py`): temporary
   trees with fake sidecars and injected LLM verdicts cover EPG extraction,
   sample selection, strict Krimi rule, confidence tiers, mixed directories,
   film target mapping and both report files. No network and no real media.
2. **Real-data calibration**: select roughly 15-20 strategic directories from
   the live pool (a mix of clear cases and suspicious ones across the three
   roots), run the real LLM on them, inspect verdicts and reasons, and adjust
   the prompt or confidence rules if the results are wrong.
3. **Full run** by the operator in the container:
   `docker exec -i avior-dedup python -m avior_dedup.move_transcoded --reclassify-audit`
4. **Local checks**: `.venv/Scripts/python.exe -m pytest -q`,
   `.venv/Scripts/python.exe -m avior_dedup.move_transcoded --help` (flag is
   listed), and a spot-check of report rows against their EPG files.
5. After the run, present the correction list to the operator. A move plan is
   created only after approval, in a separate step.

## Risks and mitigations

- **Quota exhaustion**: the cache is stored per chunk; a re-run resumes. The
  report explicitly names unresolved directories instead of hiding them.
- **Cache collisions**: audit cache keys include the directory name; generic
  names such as `Folge 1` cannot collapse different series into one verdict.
- **False confidence from keywords**: a keyword alone never promotes a case
  to "correction"; an independent EPG signal or a clear LLM reason is required.
- **Large trees**: only up to three sidecars per directory are read, and only
  unresolved items are sent to the LLM; the 175,000 files are not sent at once.
