"""In-memory index of all video files under tv — lightning-fast pool lookups.

Built lazily ONCE per run (first fallback decision that needs it); the walk
over SMB takes ~90s for the full pool, every ``dominant_root`` lookup after
that is an in-memory token-prefix count.
"""

from __future__ import annotations

import os
import re
import time
from collections import Counter, defaultdict
from typing import Callable

from .series import normalize_name, tokens_contain, tokens_prefix_match

VIDEO_ENDS = (".mkv", ".mp4")

# A pool file only counts as an occurrence of series X when the tokens AFTER
# the series name are an episode marker ('(s02_e01)', '(63)', '(1_3)') or the
# series name was followed by a '-' separator. 'Das Gold der Zaren' is NOT an
# occurrence of 'Das Gold' ('der' is neither) — 'Das Gold (S02_E01)' is.
_MARKER_TOKEN_RE = re.compile(
    r"^\((?:s\d+_e\d+|\d+(?:_\d+)?(?:\s*-\s*\d+)?)\)$", re.IGNORECASE)


def _boundary_ok(following_token: str) -> bool:
    # '-', episode marker '(63)'/'(s02_e01)'/'(1_3)', or a bare number
    # (year/episode: 'Berlin - Schicksalsjahre einer Stadt 2003')
    return (following_token == "-" or following_token.isdigit()
            or bool(_MARKER_TOKEN_RE.match(following_token)))


def _count_occurrences(names: list[str], name_norm: str, allow_contain: bool) -> int:
    cand_tok = name_norm.split()
    total = 0
    for name in names:
        ntok = name.split()
        if tokens_prefix_match(name, name_norm):
            rest = ntok[len(cand_tok):]
            if not rest or _boundary_ok(rest[0]):
                total += 1
            continue
        if allow_contain:
            # find the consecutive run, then apply the same boundary rule
            for i in range(len(ntok) - len(cand_tok) + 1):
                if ntok[i:i + len(cand_tok)] == cand_tok:
                    rest = ntok[i + len(cand_tok):]
                    if not rest or _boundary_ok(rest[0]):
                        total += 1
                    break
    return total


class PoolIndex:
    """Index of normalized video stems per genre root.

    ``dominant_root(series_name)`` returns the root with the most files whose
    normalized name has the series name as a token-prefix — the genre where
    the series "vornehmlich" lives today. Ties break to the alphabetically
    first root; no occurrence -> None (caller falls back to the default).
    """

    def __init__(
        self,
        tv_dir: str,
        roots: list[str],
        log: Callable[[str], None] | None = None,
        root_to_key: dict[str, str] | None = None,
    ) -> None:
        self._tv_dir = tv_dir
        self._roots = roots
        self._log = log
        self._root_to_key = root_to_key or {}
        # maps top-level dir name ("DokHD") to the genre key ("dok")
        self._names_by_root: dict[str, list[str]] | None = None
        self._names_by_token: dict[str, dict[str, list[str]]] = {}
        # memoized per-series counts — episodes of one series repeat the same
        # lookup hundreds of times per run
        self._counts_cache: dict[str, Counter[str]] = {}

    def _ensure_built(self) -> None:
        if self._names_by_root is not None:
            return
        started = time.perf_counter()
        names: dict[str, list[str]] = defaultdict(list)
        token_names: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
        for root in self._roots:
            base = os.path.join(self._tv_dir, root)
            if not os.path.isdir(base):
                continue
            for _dirpath, _dirnames, filenames in os.walk(base):
                for fn in filenames:
                    if fn.casefold().endswith(VIDEO_ENDS):
                        normalized = normalize_name(os.path.splitext(fn)[0])
                        names[root].append(normalized)
                        for token in set(normalized.split()):
                            token_names[root][token].append(normalized)
        self._names_by_root = dict(names)
        self._names_by_token = {root: dict(tokens) for root, tokens in token_names.items()}
        if self._log:
            total = sum(len(v) for v in self._names_by_root.values())
            elapsed = time.perf_counter() - started
            self._log(f"POOL INDEX: {total} video files indexed under {len(self._names_by_root)} roots")
            self._log(f"POOL TIMING: build={elapsed:.3f}s files={total} roots={len(self._names_by_root)}")

    def root_counts(self, series_name: str) -> Counter[str]:
        """Occurrences of ``series_name`` per indexed root (prefix match;
        token-run containment only for multi-token names)."""
        self._ensure_built()
        assert self._names_by_root is not None
        name_norm = normalize_name(series_name)
        cached = self._counts_cache.get(name_norm)
        if cached is not None:
            return cached
        counts: Counter[str] = Counter()
        cand_tokens = name_norm.split()
        allow_contain = len(cand_tokens) > 1
        for root in self._names_by_root:
            if not cand_tokens:
                continue
            buckets = self._names_by_token.get(root, {})
            if allow_contain:
                candidates = {name for token in cand_tokens for name in buckets.get(token, ())}
            else:
                candidates = buckets.get(cand_tokens[0], ())
            n = _count_occurrences(list(candidates), name_norm, allow_contain)
            if n:
                counts[root] = n
        self._counts_cache[name_norm] = counts
        return counts

    def key_for_root(self, root: str) -> str:
        """Genre key for an indexed root (falls back to the root name)."""
        return self._root_to_key.get(root, root)

    def dominant_root(self, series_name: str, min_count: int = 1) -> str | None:
        """Genre key (or top-level dir name when no mapping was given) where
        ``series_name`` predominantly occurs, or None.

        A root only wins with at least ``min_count`` matching files — one
        stray file must not decide ("vornehmlich")."""
        counts = self.root_counts(series_name)
        if not counts:
            return None
        best: str | None = None
        for root in sorted(counts):
            if best is None or counts[root] > counts[best]:
                best = root
        if counts[best] < min_count:
            return None
        return self._root_to_key.get(best, best)
