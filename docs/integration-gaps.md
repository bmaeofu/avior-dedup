# Integration gaps versus the original repositories

Status of `feat/movetranscoded-integration`, checked 2026-12-07. The five modules are
integrated and the full test suite is green. This file records what was **not** carried over
from the original repositories, so deletion decisions are made with facts.

## Carried over in this pass

- `add_rating-ui/tests/test_metadata.py` → `tests/test_add_rating_metadata.py`
- `add_rating-ui/tests/test_text_utils.py` → `tests/test_add_rating_text_utils.py`
- 20 example sidecars unique to `add_rating-ui/Test/1` → `test-data/add_rating/add-rating-ui-examples/`,
  covered by `tests/test_add_rating_ui_fixtures.py`
- 66 small video/sibling examples from `movie-scraper-ui/Test/tobescraped` →
  `test-data/scraper/tobescraped/`, covered by `tests/test_scraper_ui_fixtures.py`

## Not carried over

| Original test | Reason |
|---|---|
| `add_rating-ui/tests/test_land_und_jahr_check.py` | A standalone script whose `Test/Land und Jahr` directory does not exist in the original repo; it writes a results JSON into `tests/` when run. Its real extraction cases are covered by `test_add_rating_metadata.py` and the new fixture test. |
| `move_transcoded/tests/test_jobs.py` | Tests `move_transcoded.jobs.JobManager`, which was not integrated. The integrated module runs through the CLI and `server/movetranscoded_routes.py`; there is no `jobs.py` in `src/avior_dedup/move_transcoded`. |
| `move_transcoded/tests/test_version.py` | Tests `move_transcoded.version`/`BUILD_COMMIT`; no such module exists in the integrated tree. |
| `move_transcoded/tests/test_web.py` | Tests a standalone SPA-serving `move_transcoded.web.create_app`; the integrated app uses the common FastAPI server. |
| `move_transcoded/tests/test_web_jobs.py` | Same standalone web/worker path; not applicable after integration into the common server. |

Porting those four tests would mean porting `jobs.py`, `version.py` and `web.py` as new
functionality, not copying tests. That is out of scope for an integration parity check.

## Example data not duplicated

`movie-scraper-ui/Test/tobescraped` is a 909 KB copy of the same 66 file names that exist in
`C:/repos/scraper/Test/tobescraped` (11 GB, used by
`movie_nfo_lib/tools/compare_llm_instances.py`). Both copies now exist in `avior-dedup` as
the small one; no unique fixture name is lost.

The design spec and implementation plan for moving extraction into the shared library were
written in the wrong repository and reverted there; they now live in
`docs/superpowers/specs/` and `docs/superpowers/plans/` of this repository. They are a design,
not executed code.

## Update 2026-12-20 (audit remediation)

The audit remediation pass (findings and fix status:
`docs/audit/2026-12-20-repo-audit.md`) did not change the carry-over status
above — the five tests under "Not carried over" remain out of scope for the
same reasons. What did change around them:

- The verbatim origin-repo sections of `README.md` and `AGENTS.md` moved to
  `docs/archive/origin/` (superseded banners included); the main docs keep
  one-line pointers.
- The integrated modules gained their own regression coverage (mover verify
  and rollback, cleanup accounting, apply-plan atomicity, scanner orphan
  handling, scraper exit codes, searchmove overwrite protection and
  cancellation, server history/config safety, state archiving, config
  defaults parity, sibling-set agreement across modules, and the shared
  subprocess run manager).
