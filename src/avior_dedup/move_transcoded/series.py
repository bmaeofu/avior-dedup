"""Known-series index: existing series dirs, prefix matching."""

from __future__ import annotations

import os
import re
from typing import TypeVar

T = TypeVar("T")

# Stray dirs that are never series: hidden (.actors) and pure-numeric (1080).
_NON_SERIES_DIR_RE = re.compile(r"^\d+$")


def normalize_name(name: str) -> str:
    """casefold + collapse all whitespace runs to single spaces."""
    return " ".join(name.casefold().split())


def known_series_index(entries: dict[str, str]) -> dict[str, tuple[str, str]]:
    """Map ``known_series`` config entries -> normalized name -> (spelling, genre).

    The config keeps the user's spelling as the key (``"Tatort": krimi``) so the
    created directory and the log stay readable; the lookup index is normalized
    like the existing-dir index. An empty genre means "derive the root".
    """
    index: dict[str, tuple[str, str]] = {}
    for name, genre in entries.items():
        spelling = name.strip()
        key = normalize_name(spelling)
        if key and key not in index:
            index[key] = (spelling, (genre or "").strip())
    return index


def discover_series_dirs(
    tv_dir: str, genre_dirs: list[str]
) -> dict[str, tuple[str, str]]:
    """Map normalized series-dir name -> (genre root, original dir name).

    Scans top level of each genre dir (KrimiHD/SerienHD). Excludes hidden
    dirs (.actors) and pure-numeric dirs (1080).
    """
    result: dict[str, tuple[str, str]] = {}
    for genre in genre_dirs:
        root = os.path.join(tv_dir, genre)
        try:
            entries = os.listdir(root)
        except OSError:
            continue
        for entry in entries:
            if entry.startswith("."):
                continue
            if _NON_SERIES_DIR_RE.match(entry):
                continue
            if not os.path.isdir(os.path.join(root, entry)):
                continue
            key = normalize_name(entry)
            if key and key not in result:
                result[key] = (genre, entry)
    return result


def _token_compat(stem_tok: str, cand_tok: str) -> bool:
    """One stem token matches one candidate token, tolerating only a trailing
    genitive/plural ``s``/``es`` on either side: 'christies' -> 'christie',
    'cops' -> 'cop'. Derivational suffixes are different words and must not
    match: 'wild'/'wilde' must never prefix-match the series dir 'wilder'
    (that grouped Wild Bill, Wild Christmas & friends into KrimiHD/wilder).
    Tokens shorter than 4 chars must match exactly (noise guard)."""
    if stem_tok == cand_tok:
        return True
    shorter, longer = (stem_tok, cand_tok) if len(stem_tok) <= len(cand_tok) else (cand_tok, stem_tok)
    return (
        len(shorter) >= 4
        and longer.startswith(shorter)
        and longer[len(shorter):] in ("s", "es")
    )


def tokens_prefix_match(stem_norm: str, cand_norm: str) -> bool:
    """True when the candidate's whitespace-tokens are a token-prefix of the
    stem's tokens (same genitive/plural tolerance as ``longest_prefix_match``).
    ``'die ernährungs-docs (63) - …'`` matches candidate
    ``'die ernährungs-docs'``.

    Short candidates (<= 3 chars, e.g. the series ``WIR``) additionally need
    an episode-style separator: ``'wir - abschied'`` matches, but
    ``'wir in bayern - …'`` does NOT (that is a different show)."""
    cand_tokens = cand_norm.split()
    stem_tokens = stem_norm.split()
    if len(cand_tokens) > len(stem_tokens):
        return False
    if not all(_token_compat(s, c) for s, c in zip(stem_tokens, cand_tokens)):
        return False
    if len(cand_norm) <= 3 and len(stem_norm) > len(cand_norm):
        return stem_norm[len(cand_norm):].lstrip().startswith("-")
    return True


def tokens_contain(stem_norm: str, cand_norm: str) -> bool:
    """True when the candidate's tokens appear as a CONSECUTIVE run anywhere
    in the stem's tokens — sub-brands like ``Terra X - Zeitreise Heimat``
    match the candidate ``zeitreise heimat``."""
    cand_tokens = cand_norm.split()
    stem_tokens = stem_norm.split()
    if not cand_tokens or len(cand_tokens) > len(stem_tokens):
        return False
    if len(cand_tokens) == len(stem_tokens):
        return all(_token_compat(s, c) for s, c in zip(stem_tokens, cand_tokens))
    for i in range(len(stem_tokens) - len(cand_tokens) + 1):
        if all(
            _token_compat(s, c)
            for s, c in zip(stem_tokens[i: i + len(cand_tokens)], cand_tokens)
        ):
            return True
    return False


def pick_canonical_spelling(variants, existing: dict[str, str] | None = None) -> str:
    """Choose ONE spelling among case-variants of the same directory name.

    Linux filesystems are case-sensitive, so 'ROTE ROSEN' / 'Rote Rosen' /
    'rote rosen' are three real directories — a source of duplicates when new
    series dirs are derived verbatim from filenames. Rules, best first:

    1. an existing dir's spelling (``existing``: casefolded name -> original)
       always wins — deliberate storage is authoritative;
    2. otherwise a variant with clean whitespace beats doubled/edge spaces;
    3. a mixed-case variant beats all-upper / all-lower (a shouty filename
       artifact must not become the directory name);
    4. fewest uppercase letters, then lexicographic for determinism.

    Never rewrites the characters themselves (acronyms like 'SOKO' survive
    when they are the variant that exists or has the fewest capitals).
    """
    variants = list(dict.fromkeys(variants))
    if not variants:
        raise ValueError("no variants")
    if existing:
        for v in variants:
            original = existing.get(normalize_name(v))
            if original is not None:
                return original
    return min(variants, key=_spelling_rank)


def _spelling_rank(name: str) -> tuple[int, int, int, str]:
    whitespace_clean = 0 if name == " ".join(name.split()) else 1
    has_upper = any(ch.isupper() for ch in name)
    has_lower = any(ch.islower() for ch in name)
    mixed = has_upper and has_lower
    return (
        whitespace_clean,                       # no doubled/edge whitespace
        0 if mixed else 1,                      # mixed case over all-caps/-lower
        sum(1 for ch in name if ch.isupper()),  # fewest capitals
        name,
    )


def longest_prefix_match(
    stem_norm: str, candidates: dict[str, T]
) -> tuple[str, T] | None:
    """Longest candidate whose whitespace-tokens are a prefix of the stem's
    tokens, per token tolerating a trailing genitive/plural suffix.

    Existing-structure analysis thus catches name variants the strict
    character-boundary rule missed: 'agatha christies marple (s04_e03) - …'
    matches the existing dir 'Agatha Christie' (not 'der altenheim' ->
    'der alte', which differs by 5 chars). Candidates are iterated
    longest-first; first hit wins.
    """
    stem_tokens = stem_norm.split()
    for cand in sorted(candidates, key=len, reverse=True):
        if tokens_prefix_match(stem_norm, cand):
            return cand, candidates[cand]
    return None
