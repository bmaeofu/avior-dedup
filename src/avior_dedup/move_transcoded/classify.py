"""Classification pipelines: transfer (transcoded -> tv) and organize (loose -> series dir).

The precedence in ``classify_transfer`` is a fixed contract (see AGENTS.md):
skip -> known series dir -> configured known series -> episode-marker queue
-> EPG genre rules -> filename keyword rules -> review queue. Series identity
comes from existing directories, the ``known_series`` config list and episode
markers; there is no external series list.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass

from movie_metadata.text_utils import read_text_raw

from .config import Config
from .series import longest_prefix_match, normalize_name

# --- Episode markers ----------------------------------------------------------
# `(2016)` is a year and deliberately NOT a marker. Episode counters may have
# 4 digits ("Sturm der Liebe (1268)", "In aller Freundschaft (1076)"), so the
# generic digit pattern allows 1-4 digits and year-like parens (19xx/20xx) are
# filtered out in _first_marker_match.
EPISODE_MARKER_RES: list[re.Pattern[str]] = [
    re.compile(r"\s*\(s\d+_e\d+\)", re.IGNORECASE),   # (S05_E08) (S03_E02)
    re.compile(r"\s*\(\d+_\d+\)"),                     # (1_6) (5_16) (8_8)
    re.compile(r"\s*\(\d+\s*-\s*\d+\)"),               # (1 - 3) batch
    re.compile(r"\s*\(\d{1,4}\)"),                     # (16) (1268) — years filtered below
    re.compile(r"\s+folgen\s+\d+\s*-\s*\d+$", re.IGNORECASE),  # "Folgen 1-4"
    re.compile(r"\s+-\s+\d+\.\s"),                       # "Der Palast - 1. Aufbruch..."
    re.compile(r"\s+-\s+kapitel\s+[ivxlcdm0-9]+\b", re.IGNORECASE),  # "Westwall - Kapitel I"
]

_YEAR_PARENS_RE = re.compile(r"\(\s*(?:19|20)\d{2}\s*\)")

# avior-go failure/obsolete markers in stems.
SCRATCH_MARKERS = ("-failed-", " logmatchmodule ", " errorreplacemodule ")

_EPG_READ_CHARS = 3000


def _first_marker_match(stem: str) -> re.Match[str] | None:
    best: re.Match[str] | None = None
    for pat in EPISODE_MARKER_RES:
        for m in pat.finditer(stem):
            # A 4-digit year in parens (2016, 1987) is not an episode marker.
            if _YEAR_PARENS_RE.search(m.group(0)):
                continue
            if best is None or m.start() < best.start():
                best = m
    return best


def has_episode_marker(stem: str) -> bool:
    return _first_marker_match(stem) is not None


def marker_series_name(stem: str) -> str | None:
    """Series name = stem up to the leftmost episode marker, stripped.

    ``37 Sekunden (1_6) - Fest`` -> ``37 Sekunden``; ``Stieg Larsson
    Verdammnis_(1-2)`` -> ``Stieg Larsson Verdammnis`` (the separator
    underscore/whitespace before the marker is trimmed — grouping dir names
    must not carry leading/trailing whitespace or separators). No marker ->
    None.
    """
    m = _first_marker_match(stem)
    if m is None:
        return None
    name = stem[: m.start()].strip().rstrip(" _-.,;:")
    return name or None


_TITLE_LINE_RE = re.compile(r"^Title=(.*)$", re.MULTILINE | re.IGNORECASE)
_INFO_LINE_RE = re.compile(r"^Info=(.*)$", re.MULTILINE | re.IGNORECASE)

_DESCRIPTION_LINE_RE = re.compile(r"^Description=(.*)$", re.MULTILINE | re.IGNORECASE)


def _extract_title(text: str) -> str:
    """Value of the first 'Title=' line in a DVBviewer .txt (EPG event title)."""
    m = _TITLE_LINE_RE.search(text)
    return m.group(1).strip() if m else ""


def _extract_info(text: str) -> str:
    """Value of the first 'Info=' line in a DVBviewer .txt (EPG genre metadata:
    e.g. 'Spielfilm Deutschland 1997', 'Krimiserie ...', 'Wembley-Arena, 1979')."""
    m = _INFO_LINE_RE.search(text)
    return m.group(1).strip() if m else ""


def epg_description(text: str) -> str:
    """Plot text from a DVBviewer .txt: everything after ``Description=``.

    Deliberately not ``movie_metadata.text_utils.extract_description``: that
    helper parses ONE line (and drops everything after ``[``), while real
    DVBViewer exports continue the plot on the following lines - 599 characters
    on the line plus 240 more in the sample file. Falls back to the whole read
    when no ``Description=`` line exists (a ``.log``/``.nfo`` fallback carries
    no EPG fields, but the recorder log is still a useful genre hint).
    """
    match = _DESCRIPTION_LINE_RE.search(text)
    if match is None:
        return text.strip()
    # The value follows '=' on the same line; longer plots continue on the
    # following lines and belong to the description as well.
    value = match.group(1).strip()
    tail = text[match.end():].strip()
    return f"{value}\n{tail}".strip() if tail else value


def epg_fields(base_path: str) -> tuple[str, str, str]:
    """Return ``(title, info, text)`` from the EPG siblings: `.txt` preferred,
    else `.log`, else `.nfo`. ``title``/``info`` are the .txt ``Title=``/
    ``Info=`` values (casefolded, "" when absent or for .log/.nfo fallbacks);
    ``text`` is the whole read (first 3000 chars, casefolded). Read errors ->
    ("", "", "")."""
    for ext in (".txt", ".log", ".nfo"):
        path = base_path + ext
        try:
            # Shared reader: utf-8, then cp1252/latin-1 (DVB exports are not
            # always UTF-8); errors="replace" used to mangle those umlauts.
            text = read_text_raw(path)[:_EPG_READ_CHARS]
        except (OSError, UnicodeDecodeError):
            continue
        if ext == ".txt":
            return _extract_title(text).casefold(), _extract_info(text).casefold(), text.casefold()
        return "", "", text.casefold()
    return "", "", ""


def epg_text(base_path: str) -> str:
    """Read the EPG sibling text: `.txt` preferred, else `.log`, else `.nfo`.

    First 3000 chars, casefolded. Read errors -> "".
    """
    return epg_fields(base_path)[2]


@dataclass
class Target:
    kind: str  # "series" | "genre" | "queue" | "skip"
    dst_dir: str | None = None
    series_name: str | None = None
    reason: str = ""
    genre: str | None = None  # genre-root key ("krimi"/"serien"/"filme"...); None for queue/skip
    # "weak" = the genre came from a keyword heuristic (substring match), so it
    # is only a guess: run_transfer hands those to the LLM for a second opinion.
    # Existing dirs, known_series with an explicit genre, curated title/EPG/
    # description rules and pool evidence are "strong".
    confidence: str = "strong"


def _is_scratch(stem_norm: str) -> bool:
    return any(marker in stem_norm for marker in SCRATCH_MARKERS)


def _genre_root_for_series(
    series_name: str, stem_norm: str, epg: str, cfg: Config, pool=None,
) -> tuple[str, str]:
    """(genre root, confidence) for a series name without an explicit genre.

    Keyword hits are substring guesses and therefore "weak" — the caller marks
    the target so the LLM can confirm or override it. Everything else (explicit
    override, EPG genre, pool presence, the serien default) is "strong".
    """
    name_norm = normalize_name(series_name)
    override = cfg.series_genre_overrides.get(name_norm)
    if override:
        return override, "strong"
    if "krimi" in epg or "thriller" in epg:
        return "krimi", "strong"
    if any(kw in stem_norm for kw in cfg.krimi_series_keywords):
        return "krimi", "weak"
    if any(kw in name_norm for kw in cfg.dok_series_keywords):
        return "dok", "weak"
    if any(kw in name_norm for kw in cfg.musik_series_keywords):
        return "musik", "weak"
    # Pool presence decides before the serien default: where does the series
    # predominantly live today (in-memory index of all tv video files)? An
    # excluded genre (filme/unterhaltung) can never be chosen here — movies
    # are not moved by this tool, so their presence is no series signal.
    if pool is not None:
        root = pool.dominant_root(name_norm, min_count=cfg.pool_min_occurrences)
        if root and root not in cfg.excluded_genres:
            return root, "strong"
    return "serien", "strong"


def _match_rule(rules: dict[str, list[str]], text: str) -> str | None:
    """First rule key whose token is a case-insensitive substring."""
    text_norm = text.casefold()
    for key, tokens in rules.items():
        for token in tokens:
            if token.casefold() in text_norm:
                return key
    return None


def _match_title_rule(rules: dict[str, list[str]], title_norm: str) -> str | None:
    """First rule key whose term is a PREFIX of the (casefolded) EPG title —
    the legacy script's 'Title=X' semantics ("everything whose Title starts
    with SOKO goes to KrimiHD/SOKO")."""
    if not title_norm:
        return None
    for key, terms in rules.items():
        for term in terms:
            if title_norm.startswith(term):
                return key
    return None


def _series_target(
    tv_dir: str, cfg: Config, root: str, name: str, reason: str,
    confidence: str = "strong",
) -> Target:
    if root in cfg.flat_series_genres:
        dst = os.path.join(tv_dir, cfg.genres[root])
    else:
        dst = os.path.join(tv_dir, cfg.genres[root], name)
    return Target("series", dst, series_name=name, reason=reason, genre=root,
                  confidence=confidence)


def classify_transfer(
    stem: str,
    epg: str,
    tv_dir: str,
    known_dirs: dict[str, tuple[str, str]],
    cfg: Config,
    known_series: dict[str, tuple[str, str]] | None = None,
    title: str = "",
    text: str = "",
    pool=None,
    repeated_titles: set[str] | None = None,
    repeated_prefixes: set[str] | None = None,
) -> Target:
    """Decide where a transcoded file (by its stem) belongs. Fixed order:
    skip -> known dir -> known series (from config) -> EPG-title rules ->
    episode-marker series (routed to
    dok/krimi/serien root — never queue, never excluded) -> EPG text rules
    (Info+Title metadata) -> description rules (specific event phrases only)
    -> filename keywords -> review queue (non-marker files without
    classification only)."""
    stem_norm = normalize_name(stem)

    # 1. scratch markers -> skip
    if _is_scratch(stem_norm):
        return Target("skip", reason="scratch marker (-failed- / module name)")

    # 2. existing series dir (longest, boundary-aware) -> its dir. Existing
    #    dirs ALWAYS come before the pool majority — deliberate storage wins.
    hit = longest_prefix_match(stem_norm, known_dirs)
    if hit is not None:
        cand, (genre_root, original) = hit
        dst = os.path.join(tv_dir, genre_root, original)
        genre = {"KrimiHD": "krimi", "SerienHD": "serien"}.get(genre_root)
        return Target("series", dst, series_name=original, reason=f"existing dir '{original}'", genre=genre)

    # 3. configured known series -> series dir in its genre root; without an
    #    explicit genre the fixed rules decide (override/EPG/keyword/pool).
    if known_series:
        hit = longest_prefix_match(stem_norm, known_series)
        if hit is not None:
            cand, (original, genre) = hit
            if genre:
                return _series_target(tv_dir, cfg, genre, original,
                                      f"known series '{original}'")
            root, confidence = _genre_root_for_series(
                original, stem_norm, epg, cfg, pool=pool
            )
            return _series_target(tv_dir, cfg, root, original,
                                  f"known series '{original}'", confidence)

    # 4. EPG-title genre rule (curated 'Title=' rules from the legacy script,
    #    PREFIX match on the .txt Title line) — fires even for episodes, like
    #    the script's Title= pass (flat roots).
    key = _match_title_rule(cfg.title_genre_rules, title)
    if key is not None:
        dst = os.path.join(tv_dir, cfg.genres[key])
        return Target("genre", dst, reason=f"EPG title rule '{key}'", genre=key)

    # 5. Episode marker -> a SERIES by definition (movies carry no SxxExx /
    #    (N_N) markers). Route to its genre root: clearly dok/krimi (keyword,
    #    EPG or pool) else SerienHD — never queue, never excluded as filme.
    if has_episode_marker(stem):
        name = marker_series_name(stem) or stem
        description_key = _match_rule(cfg.description_genre_rules, text)
        if description_key in cfg.flat_series_genres:
            dst = os.path.join(tv_dir, cfg.genres[description_key])
            return Target("series", dst, series_name=name, genre=description_key,
                          reason=f"episode series '{name}' -> {description_key} (description)")
        root, confidence = _genre_root_for_series(name, stem_norm, epg, cfg, pool=pool)
        if root in cfg.flat_series_genres:
            dst = os.path.join(tv_dir, cfg.genres[root])
        else:
            dst = os.path.join(tv_dir, cfg.genres[root], name)
        return Target("series", dst, series_name=name, genre=root,
                      reason=f"episode series '{name}' -> {root}",
                      confidence=confidence)

    # An explicit excluded-genre signal in the EPG metadata ('Spielfilm …')
    # beats every INFERRED series rule below (5b/5c/5d) — 'Heinz Erhardt:
    # Der letzte Fußgänger' is a feature film, not a series. Only the
    # episode-marker step above keeps its precedence (markers define series).
    excluded_key = _match_rule(cfg.epg_genre_rules, epg)
    if excluded_key in cfg.excluded_genres:
        dst = os.path.join(tv_dir, cfg.genres[excluded_key])
        return Target("genre", dst, reason=f"EPG rule '{excluded_key}'", genre=excluded_key)
    # Explicit excluded metadata and configured description classifications
    # beat inferred series rules. A plot saying 'Dokureihe' is strong enough
    # to classify an otherwise unmarked recording as documentary; concert
    # phrases remain musik because they are matched first in the rule order.
    excluded_key = _match_rule(cfg.epg_genre_rules, epg)
    if excluded_key in cfg.excluded_genres:
        dst = os.path.join(tv_dir, cfg.genres[excluded_key])
        return Target("genre", dst, reason=f"EPG rule '{excluded_key}'", genre=excluded_key)
    description_key = _match_rule(cfg.description_genre_rules, text)
    if description_key is not None:
        dst = os.path.join(tv_dir, cfg.genres[description_key])
        return Target("genre", dst, reason=f"description rule '{description_key}'", genre=description_key)

    # 5b. repeated EPG title: >=2 recordings share the same .txt Title= and
    #     differ only in Info= (episode title) — that IS a series without
    #     numeric markers (e.g. 'Wolfssommer - Blutige Spuren'). Series name
    #     = EPG title, original casing recovered from the stem.
    if repeated_titles and title and title in repeated_titles and stem_norm.startswith(title):
        name = stem[:len(title)].strip().rstrip(" _-.,;:") or stem
        root, confidence = _genre_root_for_series(name, stem_norm, epg, cfg, pool=pool)
        return _series_target(tv_dir, cfg, root, name,
                              f"repeated EPG title '{name}' -> {root}", confidence)

    # 5c. repeated EPG title PREFIX before ':': >=2 recordings like
    #     'Arne Dahl: Bußestunde' / 'Arne Dahl: Rosenrot' share one series
    #     prefix — one dir per series, never one per episode.
    if repeated_prefixes and title and ":" in title:
        prefix = title.split(":", 1)[0].strip()
        if prefix in repeated_prefixes and stem_norm.startswith(prefix):
            name = stem[:len(prefix)].strip().rstrip(" _-.,;:") or stem
            root, confidence = _genre_root_for_series(
                name, stem_norm, epg, cfg, pool=pool
            )
            return _series_target(tv_dir, cfg, root, name,
                                  f"repeated EPG title prefix '{name}' -> {root}",
                                  confidence)

    # 5d. lone recording whose EPG Title= names a series that already lives
    #     in the pool (e.g. '37°' — 12 files in DokHD). The comparison uses
    #     the title core before ':' (EPG '…: 2003' vs stem '… 2003') and the
    #     next stem token must be '-', a marker parens or a bare year/number.
    title_core = title.split(":", 1)[0].strip() if ":" in title else title
    if pool is not None and title_core:
        # candidates: full title core, plus the part before ' - ' when the
        # EPG title carries the episode in it ('Countdown to Murder - Der
        # Fall Natalie Jarvis' -> series 'Countdown to Murder')
        candidates = [title_core]
        if " - " in title_core:
            candidates.append(title_core.split(" - ", 1)[0].strip())
        for cand in candidates:
            if not cand or not stem_norm.startswith(cand):
                continue
            rest = stem_norm.split()[len(cand.split()):]
            if (not rest or rest[0] == "-" or rest[0].isdigit()
                    or (rest[0].startswith("(") and rest[0].endswith(")"))):
                root = pool.dominant_root(cand, min_count=cfg.pool_min_occurrences)
                if root and root not in cfg.excluded_genres:
                    name = stem[:len(cand)].strip().rstrip(" _-.,;:") or stem
                    return _series_target(tv_dir, cfg, root, name,
                                          f"EPG title '{name}' pool-known -> {root}")

    # 6. EPG genre word -> genre dir (flat). Matched against the Info+Title
    #    metadata only (NOT the plot description — generic words like 'musik'
    #    or 'dokumentation' inside a plot caused false positives).
    key = _match_rule(cfg.epg_genre_rules, epg)
    if key is not None:
        dst = os.path.join(tv_dir, cfg.genres[key])
        return Target("genre", dst, reason=f"EPG rule '{key}'", genre=key,
                      confidence="weak")

    # 6b. Description rules: ONLY specific event/performance phrases are allowed
    #     to classify from the plot text (e.g. 'in concert' -> musik).
    key = _match_rule(cfg.description_genre_rules, text)
    if key is not None:
        dst = os.path.join(tv_dir, cfg.genres[key])
        return Target("genre", dst, reason=f"description rule '{key}'", genre=key)

    # 7. filename keyword -> genre dir (flat)
    #    musik performance rule first: 'spielt' only counts together with a
    #    composer name ('András Schiff spielt Bach …') — the bare word
    #    appears in unrelated titles.
    if " spielt " in f" {stem_norm} " and any(c in stem_norm for c in cfg.musik_composers):
        dst = os.path.join(tv_dir, cfg.genres["musik"])
        return Target("genre", dst, reason="performance rule 'spielt + composer'", genre="musik")
    key = _match_rule(cfg.filename_keyword_rules, stem_norm)
    if key is not None:
        dst = os.path.join(tv_dir, cfg.genres[key])
        return Target("genre", dst, reason=f"filename keyword '{key}'", genre=key,
                      confidence="weak")

    # 8. review queue
    return Target("queue", reason="no classification")


def classify_organize(
    stem: str,
    genre_root: str,
    tv_dir: str,
    known_dirs_this_root: dict[str, str],
    cfg: Config,
    known_series: dict[str, tuple[str, str]] | None = None,
    pool=None,
    title: str = "",
    repeated_prefixes: set[str] | None = None,
    repeated_titles: set[str] | None = None,
    repeated_dash_prefixes: set[str] | None = None,
) -> Target | None:
    """Decide whether a loose top-level video should be grouped."""
    stem_norm = normalize_name(stem)

    if _is_scratch(stem_norm):
        return Target("skip", reason="scratch marker (-failed- / module name)")

    # genre key of the root being organized (KrimiHD -> krimi, SerienHD -> serien)
    genre = {v: k for k, v in cfg.genres.items()}.get(genre_root)

    # 2. existing series dir in THIS root — existing dirs ALWAYS come before
    #    the pool majority (deliberate storage wins).
    hit = longest_prefix_match(stem_norm, known_dirs_this_root)
    if hit is not None:
        cand, original = hit
        dst = os.path.join(tv_dir, genre_root, original)
        return Target("series", dst, series_name=original, genre=genre, reason=f"existing dir '{original}'")

    # 3. episode marker -> group under new series dir in this root
    name = marker_series_name(stem)
    if name is not None and name != stem:
        dst = os.path.join(tv_dir, genre_root, name)
        return Target("series", dst, series_name=name, genre=genre, reason=f"episode marker -> '{name}'")

    # 4. configured known series -> its dir in this root
    if known_series:
        hit = longest_prefix_match(stem_norm, known_series)
        if hit is not None:
            cand, (original, _genre) = hit
            dst = os.path.join(tv_dir, genre_root, original)
            return Target("series", dst, series_name=original, genre=genre,
                          reason=f"known series '{original}'")

    # 5. repeated EPG title prefix before ':' — group loose episodes under
    # EPG Title is the series name when Info= carries the episode title
    # ('Was wir fürchten' / 'Narren'). This is stronger than filename
    # heuristics and applies only when at least two real videos share Title=.
    if repeated_titles and title and title in repeated_titles and stem_norm.startswith(title):
        name = stem[:len(title)].strip().rstrip(" _-.,;:") or stem
        dst = os.path.join(tv_dir, genre_root, name)
        return Target("series", dst, series_name=name, genre=genre,
                      reason=f"repeated EPG title '{name}'")
    if repeated_dash_prefixes:
        for prefix in repeated_dash_prefixes:
            if stem_norm.startswith(prefix) and stem_norm[len(prefix):].startswith(" - "):
                name = stem[:len(prefix)].strip()
                dst = os.path.join(tv_dir, genre_root, name)
                return Target("series", dst, series_name=name, genre=genre,
                              reason=f"repeated filename prefix '{name}'")
    #    Rosenrot' -> 'KrimiHD/Arne Dahl', never one dir per episode).
    if repeated_prefixes and title and ":" in title:
        prefix = title.split(":", 1)[0].strip()
        if prefix in repeated_prefixes and stem_norm.startswith(prefix):
            name = stem[:len(prefix)].strip().rstrip(" _-.,;:") or stem
            dst = os.path.join(tv_dir, genre_root, name)
            return Target("series", dst, series_name=name, genre=genre,
                          reason=f"repeated EPG title prefix '{name}'")

    return None
