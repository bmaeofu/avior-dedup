"""Bau der TMDb-Suchtitel-Kandidaten aus Dateiname und Metadaten.

Übernommen aus dem bisherigen `bmaeofu/scraper`. Baut die Suchtitel in
Prioritätsreihenfolge (`.txt`-Titel, Dateiname, Originaltitel, Info-Originaltitel)
und hängt die Umlautvarianten ans Ende. Die Varianten-Erweiterung (Umlaute,
Doppelpunkt-Rest) kommt aus der Bibliothek `add_title_candidate_variants`.

Die Reihenfolge ist dokumentiert in `AGENTS.md` (Abschnitt „TMDb-Suchtitel-Reihenfolge“).
"""

from __future__ import annotations

import re

from movie_metadata.text_utils import (
    add_title_candidate,
    add_title_candidate_variants,
    original_title_from_brackets,
    strip_quality_tags,
)


def build_title_candidates(
    filename: str,  # Dateiname OHNE Endung (base_path)
    txt_title: str | None,
    info_original_title: str | None = None,
) -> tuple[list[str], list[str]]:
    """Baut die Suchtitel-Kandidaten für einen Film.

    Gibt ein Tupel ``(basis_titel, variant_titel)`` zurück:

    * ``basis_titel`` (Priorität 1–5):
      1. `.txt`-Titel (``Title=``), Klammer-Ausdruck und Jahres-Suffix entfernt.
      2. Dateiname, ebenfalls ohne Klammerausdrücke und Jahres-Suffix.
      3. Originaltitel — aus Klammern im Dateinamen ODER im `.txt`-Titel,
         aber NIEMALS ein reiner Ziffern-Ausdruck (z. B. Jahr "(1960)").
      4. Originaltitel aus der ``Info``-Zeile (z. B. ``(Kurak Günler)``),
         falls vorhanden und kein reiner Ziffern-Ausdruck.
      5. Umlaut-/Varianten der Basis-Titel (getrennt, als Fallback-Stufe).
    * ``variant_titel``: Umlaut-/Varianten der Basis-Titel (Priorität 5).

    Die Varianten werden getrennt geliefert, damit sie **nur dann abgefragt**
    werden, wenn die Basis-Titel keinen Treffer ergeben.

    Args:
        filename: Dateiname des Videos (ohne Verzeichnis, ohne Endung).
        txt_title: Titel aus der ``.txt``-Metadaten.
        info_original_title: Originaltitel aus der ``Info=``-Zeile der Metadaten
            (bereits via ``bracketed_text_from_infoline`` extrahiert).

    Returns:
        ``(basis_titel, variant_titel)`` — jeweils dedupliziert, in Prioritätsreihenfolge.
    """
    # Qualitäts-Tags ("(1080p)", "(HD, ac3)") sind keine Titelbestandteile und
    # dürfen weder Suchtitel noch Originaltitel werden.
    filename = strip_quality_tags(filename)
    txt_title = strip_quality_tags(txt_title)

    base_titles: list[str] = []

    def _add_base(value: str | None) -> None:
        add_title_candidate(base_titles, value)

    def _strip_brackets_and_year(text: str | None) -> str:
        """Entfernt Klammer-Ausdrücke und ein Jahres-Suffix (z. B. '(1960)' oder '1967')."""
        t = re.sub(r"\s*\([^)]*\)", "", (text or "")).strip()
        t = re.sub(r"\s*(?:19|20)\d{2}\s*$", "", t).strip()
        return t

    def _original_in_brackets(text: str | None) -> str | None:
        """Erster Klammer-Ausdruck als Originaltitel (Library-Regel).

        Jahr (`(1999)`) und Qualitäts-Tags (`(HD)`, `(1080p)`, `(4K, hdr)`) sind
        keine Originaltitel — das entscheidet zentral
        `movie_metadata.text_utils.original_title_from_brackets()`.
        """
        return original_title_from_brackets(text)

    # 1) .txt-Titel, Klammern und Jahres-Suffix entfernt.
    if txt_title:
        _add_base(_strip_brackets_and_year(txt_title))

    # 2) Dateiname ohne Klammerausdrücke und Jahres-Suffix.
    _add_base(_strip_brackets_and_year(filename))

    # 3) Originaltitel aus Klammern (Dateiname oder Title), nie nur eine 4-stellige Zahl.
    original = _original_in_brackets(filename) or _original_in_brackets(txt_title)
    if original:
        _add_base(original)

    # 4) Originaltitel aus der Info-Zeile (z. B. 'Kurak Günler'), nie nur eine Zahl.
    # Der Wert kommt bereits extrahiert aus bracketed_text_from_infoline.
    info_original = (info_original_title or "").strip()
    if info_original and info_original.isdigit():
        info_original = ""
    if info_original:
        _add_base(info_original)

    # 5) Umlaut-/Varianten der Basis-Titel (getrennt, als Fallback-Stufe).
    variant_titles: list[str] = []
    for base in list(base_titles):
        expanded: list[str] = []
        add_title_candidate_variants(expanded, base)
        for variant in expanded:
            if variant != base:
                add_title_candidate(variant_titles, variant)

    return base_titles, variant_titles


def recovery_titles(titles: list[str]) -> list[str]:
    """Broader queries only; never use a shortened title as identity evidence."""
    seen = {title.casefold() for title in titles}
    terms: list[str] = []

    def add(value: str) -> None:
        value = value.strip(' .,:;?!–-')
        if len(value) >= 5 and value.casefold() not in seen and not value.isdecimal():
            seen.add(value.casefold())
            terms.append(value)

    for title in titles:
        add(re.sub(r'\bzuviel\b', 'zu viel', title, flags=re.I))
        add(re.sub(r'\s+(?:op Platt|auf (?:Plattdeutsch|Deutsch)|Originalfassung|OmU)$', '', title, flags=re.I))
        add(re.sub(r'^(?:der|die|das|ein|eine|the|a|an)\s+', '', title, flags=re.I))
        parts = re.split(r'[,:?!]|\s[–-]\s', title, maxsplit=1)
        if len(parts) == 2:
            add(parts[0])
            add(re.sub(r'^(?:der|die|das)\s+', '', parts[1].strip(), flags=re.I))
        words = title.split()
        if len(words) >= 2:
            add(' '.join(words[:-1]))
        # A long, distinctive word can survive a completely different broadcast title.
        keywords = re.findall(r'\b[^\W\d_]{6,}\b', title)
        if keywords:
            add(max(keywords, key=len))
    return terms[:6]
