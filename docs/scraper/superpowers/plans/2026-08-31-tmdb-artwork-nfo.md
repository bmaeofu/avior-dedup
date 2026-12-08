# TMDb Artwork in neuen NFOs Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Neue NFO-Dateien sollen Poster- und Fanart-TMDb-URLs enthalten, damit Kodi sie beim Local-Info-Only-Scan lokal erzeugen kann.

**Architecture:** Die TMDb-Detaildaten werden im bestehenden Template-Populationspfad verarbeitet. `load_and_populate_nfo_from_template` befüllt nur den neu erzeugten XML-Baum; der bestehende Skip-Pfad für bereits vorhandene NFOs bleibt unverändert.

**Tech Stack:** Python, `xml.etree.ElementTree`, pytest, TMDb API-Daten, Kodi-NFO XML.

## Global Constraints

- Bestehende NFO-Dateien werden nicht aktualisiert.
- `poster_path` wird als Poster-`thumb` mit `w500`-Preview und `/original`-Inhalt geschrieben.
- `backdrop_path` wird als Fanart-`thumb` mit `w780`-Preview und `/original`-Inhalt geschrieben.
- Fehlende Bildpfade erzeugen keine leeren oder ungültigen URLs.
- Die bestehende Template-Reihenfolge bleibt erhalten.

---

### Task 1: Add artwork nodes to the template

**Files:**
- Modify: `C:/repos/movie_nfo_lib/movie_metadata/nfo_template.nfo`

**Interfaces:**
- Produces template placeholders `<thumb />` and `<fanart><thumb /></fanart>` in Kodi order.

- [ ] Add `<fanart><thumb /></fanart>` immediately after the existing movie `<thumb />` placeholder, preserving the rest of the template order.
- [ ] Keep the template placeholders empty; runtime data is inserted by the population function.

### Task 2: Populate TMDb poster and fanart URLs

**Files:**
- Modify: `C:/repos/movie_nfo_lib/movie_metadata/nfo_xml.py:512-665`
- Test: `C:/repos/movie_nfo_lib/tests/`

**Interfaces:**
- Consumes `tmdb_detail["poster_path"]` and `tmdb_detail["backdrop_path"]`.
- Produces new XML nodes:
  - `<thumb aspect="poster" preview="https://image.tmdb.org/t/p/w500{poster_path}">https://image.tmdb.org/t/p/original{poster_path}</thumb>`
  - `<fanart><thumb preview="https://image.tmdb.org/t/p/w780{backdrop_path}">https://image.tmdb.org/t/p/original{backdrop_path}</thumb></fanart>`

- [ ] Add a test that loads a temporary template and detail dictionary containing both paths; assert exact XML attributes and text.
- [ ] Add a test that omits each path independently; assert no empty artwork URL is emitted.
- [ ] Populate the existing template movie-thumb node only when `poster_path` is non-empty; clear any placeholder attributes/text when absent.
- [ ] Populate the existing fanart thumb only when `backdrop_path` is non-empty; clear placeholder content when absent.
- [ ] If the template lacks either node, create it in template order using the existing insertion helpers.
- [ ] Keep actor `<thumb>` handling unchanged.

### Task 3: Verify new-NFO behavior end to end

**Files:**
- Inspect: existing scraper creation path and tests; modify only if a focused regression test is needed.

- [ ] Run the focused artwork tests.
- [ ] Run the complete library test suite.
- [ ] Run a scraper smoke scenario that creates a new NFO from TMDb-like detail data and verifies `<thumb>` and `<fanart>`.
- [ ] Verify the existing-NFO skip path remains unchanged.
- [ ] Commit library changes and update the UI Docker dependency reference only if the library is consumed through a versioned Git tag, following the repository's existing release pattern.
