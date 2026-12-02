"""Tests für die TMDb-Suchtitel-Prioritätsreihenfolge in build_title_candidates."""
import os

from avior_dedup.scraper.title_candidates import build_title_candidates


def test_year_suffix_removed_from_txt_title():
    # 'Eine Frage der Ehre 1967' -> 'Eine Frage der Ehre'
    base, _variants = build_title_candidates("Eine Frage der Ehre 1967.mkv", "Eine Frage der Ehre 1967")
    assert base[0] == "Eine Frage der Ehre"
    assert "Eine Frage der Ehre 1967" not in base


def test_info_original_title_added():
    # Burning Days: Originaltitel 'Kurak Günler' aus der Info-Zeile.
    base, _variants = build_title_candidates(
        "Burning Days", "Burning Days", info_original_title="Kurak Günler"
    )
    assert "Kurak Günler" in base
    # Originaltitel kommt nach txt-Titel/Dateiname.
    assert base.index("Kurak Günler") > base.index("Burning Days")


def test_info_pure_digit_original_ignored():
    base, _variants = build_title_candidates("Test", "Test", info_original_title="1960")
    assert all("1960" not in t for t in base)


def test_priority_order():
    base, _variants = build_title_candidates(
        "Zimmer (Originaltitel)", "Zimmer (Zweititel)", info_original_title="Dritter Titel"
    )
    # txt-Titel vor Dateiname vor Klammer-Original vor Info-Original.
    assert base[0] == "Zimmer"
    assert base.index("Zimmer") < base.index("Originaltitel") < base.index("Dritter Titel")


if __name__ == "__main__":
    for fn in (test_year_suffix_removed_from_txt_title, test_info_original_title_added,
               test_info_pure_digit_original_ignored, test_priority_order):
        fn()
        print(f"PASS {fn.__name__}")


def test_quality_tags_are_not_search_titles():
    """"(1080p)" & Co. sind Encoder-Tags, keine Originaltitel.

    Aufruf wie in der Pipeline: Dateiname OHNE Endung (``base_path``).
    """
    base, variant = build_title_candidates("Interstellar (2014) (1080p)", None)
    assert base == ["Interstellar"]
    assert variant == []

    base, _ = build_title_candidates("Film (HD, ac3)", None)
    assert base == ["Film"]

    base, _ = build_title_candidates("Film (4K) (1999)", None)
    assert base == ["Film"]


def test_quality_tag_before_real_original_title_is_skipped():
    base, _ = build_title_candidates(
        "Der Duft der grünen Papaya (1080p) (Mùi du du xanh) (1993).mkv", None
    )
    assert "Mùi du du xanh" in base
    assert "1080p" not in base
