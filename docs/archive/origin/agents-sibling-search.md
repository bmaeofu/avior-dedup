> **Superseded** — verbatim copy of the origin-repo documentation (C:/repos/sibling_search/AGENTS.md), archived
> from avior-dedup on 2026-12-20. The integrated app in THIS repository is the live
> system; this text describes the former standalone app and may lag behind.

### Aus `C:/repos/sibling_search/AGENTS.md (begleitendes Read-only-Tool)`

#### Agent Instructions — sibling_search

##### 0. UNRAID — never work on an array disk directly
NEVER read/write/move/rename/delete under `/mnt/disk1`, `/mnt/disk2`, ...
Always use user shares (`/mnt/user/...`, `/media` in the container). This app
mounts `/mnt/user/media` READ-ONLY at `/media`.

##### 1. Language
All responses, documentation, comments and commit messages in English.

##### 2. Verbatim sibling tables
`MD_CANDIDATES`, `VIDEO_SUFFIXES`, `RELATED_SUFFIXES`, `STRIP_EXTENSIONS` in
`src/sibling_search/models.py` are verbatim from
`avior-dedup/src/avior_dedup/searchmove/models.py`. Never edit them; stem
equality must be byte-identical with the tool that produced the logs.

##### 3. Read-only contract
This tool NEVER writes to the pool. Only `/state` (results, uploads) and
nothing else. No move/copy/delete features — phase 2 needs explicit approval.

##### 4. Tests
`python -m unittest discover -s tests -v` — must pass before every commit.
