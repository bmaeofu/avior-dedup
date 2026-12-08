# Replacing `searches.xml` with config keywords — proposal & measured impact

Status: **proposal, not applied**. Date: 2026-10-20. Measured against the live pool
(353 source videos, 240 named series in `searches.xml`).

## What `searches.xml` contributes

Only **series identity** (filename prefix → series name) for files that match no
existing dir, carry no episode marker and match no rule:

- with the real pool it decides **nothing today** (real vs. empty produced an
  identical plan: 142 planned, 0 destination differences) — everything it knows
  already has a directory;
- with an empty pool it rescues **2 of 353** files.

Its second, structural effect is easy to overlook: step 3 creates a **per-series
subdirectory** (`DokHD/Abenteuer Wildnis`). Config keywords cannot do that —
they map to the **flat genre root** (`DokHD`).

## Measured effect of the keyword set below

`empty searches.xml` + proposed keywords vs. today's searches-based plan
(same 353 files):

| outcome | files |
|---|---|
| identical destination | **291** |
| different destination | **61** |
| planned → **queue** (loss) | **1** |

Breakdown of the 61:

- **~55 lose the series subdir** and land in the genre root
  (`DokHD/Abenteuer Wildnis` → `DokHD`). This is the structural trade-off, not an error.
- **~6 are genre corrections**: e.g. `Die Ernährungs-Docs (92)` currently goes to
  `SerienHD/Die Ernährungs-Docs` (searches routes it to *serien*), with keywords it goes
  to `DokHD` — arguably the correct root for a documentation series.
- 1 loss: `42 - Die Antwort auf fast alles - …` becomes queue (a `serien`-default
  single recording with no marker; the safety filter rejects the 2-character core `42`).

**Mitigation for the lost subdirs:** files placed flat in the genre root are exactly
what `run_organize` groups afterwards (existing dir → marker → repeated EPG title →
repeated filename prefix). Multi-episode series are therefore re-grouped; only genuine
one-offs stay flat.

## What config keywords CANNOT replace

The 178 series that resolve to the `serien` default need **identity**, not a genre —
for them searches is the only thing that creates a subdir without an episode marker.
If `searches.xml` disappears, single recordings of those series end up in the queue
(safe failure mode).

## Proposed additions to `config.yaml`

Add the terms to the genre keyword lists (root choice for marker/searches series) and
to `filename_keyword_rules` (routing for files without a marker). Collision-checked
against each other; single short tokens were rejected (only distinctive multi-word
cores are proposed).

```yaml
krimi_series_keywords:
  # … existing entries …
  - brokenwood
  - der kommissar und die alpen
  - detektiv rockford
  - inspector barnaby
  - kommissar wisting
  - mary higgins clark
  - miss fishers neue mysteriöse mordfälle
  - mord im mittsommer
  - mord mit aussicht
  - morden im norden
  - murder maps
  - paris police
  - tatort mittelalter

dok_series_keywords:
  # … existing entries …
  - abenteuer erde
  - abenteuer wildnis
  - das universum
  - die 2010er
  - die geschichte der fantasy
  - die natur-docs
  - die nordstory
  - die planeten
  - erlebnis erde
  - erlebnisreisen
  - expedition in die heimat
  - faszination weltall
  - frontmen
  - geo reportage
  - history 360°
  - länder-menschen-abenteuer
  - mission wildnis
  - momente der geschichte ii
  - naturparadiese
  - planet der liebe
  - planet e.
  - planet im wandel
  - planet schule
  - planet wissen
  - schnittgut. alles aus dem garten
  - schätze der welt
  - spiele der welt
  - traumhafte bahnstrecken der schweiz ii
  - traumorte
  - traumrouten der schweiz ii
  - traumseen der schweiz ii
  - traumziele südostasiens
  - unsere ozeane
  - unsere wunderbaren jahre
  - welt der tiere
  - welten-saga ii
  - wissen aktuell
  - wissen macht ah
  - wissenschaft extrem
  - wunder der wissenschaft
  - wundersame wolken
  - wunderschön
  - zora kocht's einfach

musik_series_keywords:
  # … existing entries …
  - hr-bigband mit stefanie heinzmann
  - leverkusener jazztage
  - rockpalast crossroads

# same terms again for files WITHOUT an episode marker (flat genre routing):
filename_keyword_rules:
  krimi: [ … the krimi list above … ]
  dok:   [ … the dok list above … ]
  musik: [ … the musik list above … ]
```

## Recommendation

1. **Add the keyword lists** — they are free, collision-checked and improve genre
   routing for cases searches currently sends to the wrong root
   (`Die Ernährungs-Docs` → `DokHD` instead of `SerienHD`).
2. **Do not expect them to replace the subdir behaviour.** If `searches.xml` shrinks,
   accept flat placement in the genre root and let `run_organize` re-group; single
   recordings of unknown series will queue.
3. **Do not use the EPG `Series=` field** as a substitute — 60 % of its values are
   wrong or merely repeat `Title=` (see `AGENTS.md` §5.14).
4. Optional, if you want a stable identity source without DVBViewer: keep a **static,
   versioned list** (harvested once from today's `searches.xml`: 240 names) as an
   appdata file and point `searches_xml` at it. That preserves subdir creation and
   removes the external dependency — but it must be maintained by hand.
