"""Unit tests for series.py — normalization, dir discovery, prefix match."""

import os
import tempfile
import unittest
from pathlib import Path

from avior_dedup.move_transcoded.series import (
    discover_series_dirs,
    longest_prefix_match,
    normalize_name,
    tokens_contain,
    tokens_prefix_match,
)

class TestNormalize(unittest.TestCase):
    def test_casefold_and_collapse(self):
        self.assertEqual(normalize_name("  Der   Alte "), "der alte")

    def test_umlaut_casefold(self):
        self.assertEqual(normalize_name("Österreich"), "österreich")


class TestDiscoverDirs(unittest.TestCase):
    def test_excludes_hidden_and_numeric(self):
        with tempfile.TemporaryDirectory() as tmp:
            tv = os.path.join(tmp, "tv")
            for sub in ("SOKO", "Der Alte"):
                os.makedirs(os.path.join(tv, "KrimiHD", sub), exist_ok=True)
            os.makedirs(os.path.join(tv, "SerienHD", "Babylon Berlin"), exist_ok=True)
            os.makedirs(os.path.join(tv, "KrimiHD", ".actors"), exist_ok=True)
            os.makedirs(os.path.join(tv, "SerienHD", "1080"), exist_ok=True)
            result = discover_series_dirs(tv, ["KrimiHD", "SerienHD"])
        self.assertEqual(result["soko"], ("KrimiHD", "SOKO"))
        self.assertEqual(result["der alte"], ("KrimiHD", "Der Alte"))
        self.assertEqual(result["babylon berlin"], ("SerienHD", "Babylon Berlin"))
        self.assertNotIn("1080", result)
        self.assertNotIn(".actors", result)


class TestLongestPrefixMatch(unittest.TestCase):
    def test_boundary_no_match(self):
        self.assertIsNone(longest_prefix_match("der altenheim", {"der alte": 1}))

    def test_genitive_s_matches_existing_dir(self):
        self.assertEqual(
            longest_prefix_match(
                "agatha christies marple (s04_e03) - fata morgana",
                {"agatha christie": 1},
            ),
            ("agatha christie", 1),
        )

    def test_derivational_suffix_does_not_match(self):
        # 'wild'/'wilde' are different words from the series 'Wilder': the old
        # <=2-char suffix tolerance grouped Wild Bill & Co. into KrimiHD/wilder.
        self.assertFalse(tokens_prefix_match("wild bill - alte und einsame", "wilder"))
        self.assertFalse(tokens_prefix_match("wilde wasser - unterwegs in der reißeckgruppe", "wilder"))
        self.assertIsNone(longest_prefix_match("wild bill - alte und einsame", {"wilder": 1}))
        self.assertTrue(tokens_prefix_match("wilder (1_6) - knochen", "wilder"))

    def test_boundary_match(self):
        self.assertEqual(
            longest_prefix_match("der alte - das perfekte opfer", {"der alte": 1}),
            ("der alte", 1),
        )

    def test_exact_match(self):
        self.assertEqual(longest_prefix_match("der alte", {"der alte": 1}), ("der alte", 1))

    def test_soko_groups_wismar(self):
        self.assertEqual(
            longest_prefix_match("soko wismar - ein wolf kommt selten allein", {"soko": 1}),
            ("soko", 1),
        )

    def test_longest_wins(self):
        cands = {"soko": "A", "soko wismar": "B"}
        self.assertEqual(
            longest_prefix_match("soko wismar - ein wolf", cands), ("soko wismar", "B")
        )

    def test_paren_and_dash_boundaries(self):
        self.assertEqual(
            longest_prefix_match("303 - die serie (1_6) - der beginn einer reise",
                                 {"303 - die serie": 1}),
            ("303 - die serie", 1),
        )
        self.assertEqual(
            longest_prefix_match("42 - die antwort auf fast alles - ist der mensch böse",
                                 {"42 - die antwort auf fast alles": 1}),
            ("42 - die antwort auf fast alles", 1),
        )

    def test_short_name_requires_dash_separator(self):
        # the series dir 'WIR' must not catch 'Wir in Bayern …' (different show)
        self.assertTrue(tokens_prefix_match("wir - abschied", "wir"))
        self.assertTrue(tokens_prefix_match("wir", "wir"))
        self.assertFalse(tokens_prefix_match("wir in bayern - lust auf heimat", "wir"))
        self.assertFalse(tokens_prefix_match("wir sind das neue indien", "wir"))
        # longer names keep the plain prefix semantics
        self.assertTrue(tokens_prefix_match("soko wismar - ein wolf", "soko"))

    def test_tokens_contain_sub_brand(self):
        # 'Terra X - Zeitreise Heimat' contains the candidate as a token run
        self.assertTrue(tokens_contain("terra x - zeitreise heimat - münchen", "zeitreise heimat"))
        self.assertFalse(tokens_contain("terra x - zeitreise heimat - münchen", "heimat berlin"))
        self.assertTrue(tokens_contain("zeitreise heimat (1_3) - münchen", "zeitreise heimat"))


if __name__ == "__main__":
    unittest.main()
