"""Tests for pool.py — the in-memory tv pool index."""

import os
import tempfile
import unittest
from pathlib import Path

from avior_dedup.move_transcoded.pool import PoolIndex


class TestPoolIndex(unittest.TestCase):
    def test_dominant_root_by_presence(self):
        with tempfile.TemporaryDirectory() as tmp:
            tv = os.path.join(tmp, "tv")
            os.makedirs(os.path.join(tv, "DokHD", "DokHD1"))
            os.makedirs(os.path.join(tv, "SerienHD"))
            for fn in ("Die Ernährungs-Docs (63) - Endometriose.mkv",
                       "Die Ernährungs-Docs (65) - PCOS.mkv"):
                open(os.path.join(tv, "DokHD", "DokHD1", fn), "w").close()
            open(os.path.join(tv, "SerienHD", "Frühling - Der Weg zurück.mkv"), "w").close()
            idx = PoolIndex(tv, ["DokHD", "SerienHD"])
            self.assertEqual(idx.dominant_root("die ernährungs-docs"), "DokHD")
            self.assertEqual(idx.dominant_root("frühling"), "SerienHD")
            self.assertIsNone(idx.dominant_root("unbekannte serie"))

    def test_min_count_prevents_single_stray_file(self):
        # one stray file must not decide ("vornehmlich") — the Raumpatrouille case
        with tempfile.TemporaryDirectory() as tmp:
            tv = os.path.join(tmp, "tv")
            os.makedirs(os.path.join(tv, "FilmeHD", "FilmeHD_sonst"))
            os.makedirs(os.path.join(tv, "DokHD"))
            open(os.path.join(tv, "FilmeHD", "FilmeHD_sonst", "Raumpatrouille - Filmfassung.mkv"), "w").close()
            # seed everything BEFORE the first lookup (the index is memoized)
            open(os.path.join(tv, "DokHD", "Doku A.mkv"), "w").close()
            open(os.path.join(tv, "DokHD", "Doku A (2) - Folge.mkv"), "w").close()
            idx = PoolIndex(tv, ["DokHD", "FilmeHD"], root_to_key={"DokHD": "dok", "FilmeHD": "filme"})
            # with the default threshold (1) the stray file decides
            self.assertEqual(idx.dominant_root("raumpatrouille"), "filme")
            # with min_count=2 it does not
            self.assertIsNone(idx.dominant_root("raumpatrouille", min_count=2))
            # a series genuinely living in dok with 2 files passes
            self.assertEqual(idx.dominant_root("doku a", min_count=2), "dok")

    def test_single_token_name_never_matches_by_containment(self):
        # 'Velvet' (series) must not match 'Blue Velvet' / 'Velvet Revolution'
        # music files; 'Strangers' must not match 'Deep Purple Perfect
        # Strangers'. Single-token names match by prefix only.
        with tempfile.TemporaryDirectory() as tmp:
            tv = os.path.join(tmp, "tv")
            os.makedirs(os.path.join(tv, "MusikvideosHD"))
            for fn in ("Lana Del Rey - Blue Velvet.mp4",
                       "BR Clubkonzert - Velvet Revolution feat. Jelena Kuljic.mkv",
                       "Deep Purple Perfect Strangers.mkv",
                       "Deep Purple Perfect Strangers - Sydney.mkv"):
                open(os.path.join(tv, "MusikvideosHD", fn), "w").close()
            idx = PoolIndex(tv, ["MusikvideosHD"], root_to_key={"MusikvideosHD": "musik"})
            self.assertIsNone(idx.dominant_root("velvet", min_count=2))
            self.assertIsNone(idx.dominant_root("strangers", min_count=2))

    def test_multi_token_subbrand_still_matches_by_containment(self):
        # the designed sub-brand case: 'zeitreise heimat' inside 'Terra X -
        # Zeitreise Heimat' keeps working via containment (2+ tokens).
        with tempfile.TemporaryDirectory() as tmp:
            tv = os.path.join(tmp, "tv")
            os.makedirs(os.path.join(tv, "DokHD"))
            for fn in ("Terra X - Zeitreise Heimat - A.mkv",
                       "Terra X - Zeitreise Heimat - B.mkv"):
                open(os.path.join(tv, "DokHD", fn), "w").close()
            idx = PoolIndex(tv, ["DokHD"], root_to_key={"DokHD": "dok"})
            self.assertEqual(idx.dominant_root("zeitreise heimat", min_count=2), "dok")

    def test_series_occurrence_requires_marker_or_dash(self):
        # 'Das Gold der Zaren' is NOT an occurrence of series 'Das Gold' —
        # after the series name only an episode marker or '-' may follow.
        with tempfile.TemporaryDirectory() as tmp:
            tv = os.path.join(tmp, "tv")
            os.makedirs(os.path.join(tv, "DokHD"))
            for fn in ("Das Gold der Zaren (1_3) - Glanz und Blut.mkv",
                       "Das Gold der Zaren (2_3) - Schätze und Intrigen.mkv",
                       "Das Gold der Zaren (3_3) - Rausch und Elend.mkv"):
                open(os.path.join(tv, "DokHD", fn), "w").close()
            idx = PoolIndex(tv, ["DokHD"], root_to_key={"DokHD": "dok"})
            self.assertEqual(idx.root_counts("das gold"), {})
            # the real sub-series still counts
            self.assertEqual(idx.root_counts("das gold der zaren").get("DokHD"), 3)

    def test_build_is_memoized(self):
        with tempfile.TemporaryDirectory() as tmp:
            tv = os.path.join(tmp, "tv")
            os.makedirs(os.path.join(tv, "DokHD"))
            open(os.path.join(tv, "DokHD", "A.mkv"), "w").close()
            idx = PoolIndex(tv, ["DokHD"])
            self.assertEqual(idx.dominant_root("a"), "DokHD")
            # a second file added later must NOT be seen (index built once)
            open(os.path.join(tv, "DokHD", "B.mkv"), "w").close()
            self.assertIsNone(idx.dominant_root("b"))


if __name__ == "__main__":
    unittest.main()
