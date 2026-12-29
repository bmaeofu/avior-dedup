"""Unit tests for classify.py — markers, transfer pipeline order, organize branches."""

import os
import tempfile
import unittest
from pathlib import Path

from avior_dedup.move_transcoded.classify import (
    classify_organize,
    classify_transfer,
    epg_fields,
    epg_text,
    has_episode_marker,
    marker_series_name,
)
from avior_dedup.move_transcoded.config import BUNDLED_CONFIG, Config, load_config
from avior_dedup.move_transcoded.series import known_series_index


def make_cfg(media_root: str, **kwargs) -> Config:
    defaults = dict(
        media_root=media_root,
        organize_dirs=["KrimiHD", "SerienHD"],
    )
    defaults.update(kwargs)
    return Config(**defaults)


class TestMarkers(unittest.TestCase):
    def test_marker_series_name_all_patterns(self):
        cases = {
            "Tierärztin Dr. Mertens (S05_E08) - Die Realistin": "Tierärztin Dr. Mertens",
            "37 Sekunden (1_6) - Fest": "37 Sekunden",
            "Die Heiland - Wir sind Anwalt (16) - Dreiste Diebe": "Die Heiland - Wir sind Anwalt",
            "2012 - Das Jahr Null Folgen 1-4": "2012 - Das Jahr Null",
            "Der Palast - 1. Aufbruch ins Ungewisse": "Der Palast",
            "Kommissar Wisting (1_10) - Norwegen 2019 (Wisting)": "Kommissar Wisting",
            "Babylon Berlin (1 - 3)": "Babylon Berlin",
            "Twin (4) - Stürmische Zeiten": "Twin",
            "Stieg Larsson Verdammnis_(1-2)": "Stieg Larsson Verdammnis",  # separator trimmed
            "Westwall - Kapitel I": "Westwall",          # Kapitel as marker
            "Westwall - Kapitel VI": "Westwall",
        }
        for stem, expected in cases.items():
            with self.subTest(stem=stem):
                self.assertEqual(marker_series_name(stem), expected)

    def test_year_is_not_marker(self):
        self.assertIsNone(marker_series_name("Benedetta (2021)"))
        self.assertFalse(has_episode_marker("Benedetta (2021)"))

    def test_no_marker(self):
        self.assertIsNone(marker_series_name("Tatort  Borowski und der Engel"))
        self.assertIsNone(marker_series_name("Der Alte - Das perfekte Opfer"))
        self.assertFalse(has_episode_marker("Tatort  Borowski und der Engel"))

    def test_has_marker_true(self):
        self.assertTrue(has_episode_marker("Sturm der Liebe (1268)"))
        self.assertTrue(has_episode_marker("In aller Freundschaft (1076) - Lauter kleine Wunder"))
        self.assertTrue(has_episode_marker("Der Palast - 1. Aufbruch ins Ungewisse"))

    def test_epg_text_falls_back_to_nfo(self):
        # Legacy files carry genre words only in their .nfo (script rule 2).
        with tempfile.TemporaryDirectory() as tmp:
            stem = os.path.join(tmp, "Doku Film")
            with open(stem + ".nfo", "w", encoding="utf-8") as fh:
                fh.write('<movie><genre>Dokumentarfilm</genre></movie>')
            self.assertIn("dokumentarfilm", epg_text(stem))

    def test_epg_text_prefers_txt_over_nfo(self):
        with tempfile.TemporaryDirectory() as tmp:
            stem = os.path.join(tmp, "Film")
            with open(stem + ".txt", "w", encoding="utf-8") as fh:
                fh.write("Info=Spielfilm Deutschland 2019")
            with open(stem + ".nfo", "w", encoding="utf-8") as fh:
                fh.write("dokumentarfilm")
            self.assertIn("spielfilm", epg_text(stem))
            self.assertNotIn("dokumentarfilm", epg_text(stem))

    def test_epg_fields_extracts_title(self):
        with tempfile.TemporaryDirectory() as tmp:
            stem = os.path.join(tmp, "15 Liebesbeweise")
            with open(stem + ".txt", "w", encoding="utf-8") as fh:
                fh.write("[0]\nTitle=15 Liebesbeweise\nInfo=Spielfilm Frankreich 2025\n")
            title, info, text = epg_fields(stem)
        self.assertEqual(title, "15 liebesbeweise")
        self.assertEqual(info, "spielfilm frankreich 2025")
        self.assertIn("spielfilm", text)

    def test_episode_counter_vs_year(self):
        # 4-digit counters are episodes; 19xx/20xx parens are years.
        self.assertEqual(marker_series_name("Sturm der Liebe (1268)"), "Sturm der Liebe")
        self.assertIsNone(marker_series_name("Benedetta (2021)"))


class TestClassifyTransfer(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.tv = os.path.join(self.tmp.name, "tv")
        os.makedirs(os.path.join(self.tv, "SerienHD", "Tierärztin Dr. Mertens"), exist_ok=True)
        os.makedirs(os.path.join(self.tv, "KrimiHD", "SOKO"), exist_ok=True)
        self.cfg = make_cfg(self.tmp.name)
        self.known_dirs = {
            "tierärztin dr. mertens": ("SerienHD", "Tierärztin Dr. Mertens"),
            "soko": ("KrimiHD", "SOKO"),
            "agatha christie": ("KrimiHD", "Agatha Christie"),
        }

    def tearDown(self):
        self.tmp.cleanup()

    def classify(self, stem, epg="", title="", text=""):
        return classify_transfer(
            stem, epg, self.tv, self.known_dirs, self.cfg,
            title=title, text=text,
        )

    def test_scratch_marker_skips(self):
        t = self.classify("Grantchester (S07_E01)-failed-2026-04-30 002801")
        self.assertEqual(t.kind, "skip")

    def test_known_dir_wins(self):
        t = self.classify("SOKO Wismar - Ein Wolf kommt selten allein")
        self.assertEqual(t.kind, "series")
        self.assertTrue(t.dst_dir.endswith(os.path.join("KrimiHD", "SOKO")), t.dst_dir)

    def test_known_dir_genitive_s_variant(self):
        # existing dir 'Agatha Christie' must catch the 'Agatha Christies Marple' variant
        # (analyze existing structures before keyword/queue decisions)
        t = self.classify("Agatha Christies Marple (S04_E03) - Fata Morgana")
        self.assertEqual(t.kind, "series")
        self.assertTrue(
            t.dst_dir.endswith(os.path.join("KrimiHD", "Agatha Christie")),
            t.dst_dir,
        )

    def test_krimi_keyword_routes_unmarked_episode(self):
        # no series dir and no episode marker: the krimi filename keyword puts
        # it into the (flat) krimi root instead of a series subdir.
        t = self.classify("Der Kommissar und die Alpen - Gute Gesellschaft")
        self.assertEqual(t.kind, "genre")
        self.assertEqual(t.genre, "krimi")
        self.assertTrue(t.dst_dir.endswith("KrimiHD"), t.dst_dir)

    def test_unknown_episode_routes_to_serien(self):
        # episode markers define a SERIES: not queue, not excluded — SerienHD
        t = self.classify("11er Haus (3_5) - 1976 - 1980 Cordoba")
        self.assertEqual(t.kind, "series")
        self.assertEqual(t.genre, "serien")
        self.assertTrue(t.dst_dir.endswith(os.path.join("SerienHD", "11er Haus")), t.dst_dir)

    def test_epg_rule_movie(self):
        t = self.classify("Nemophelia", epg="info=spielfilm deutschland 2019")
        self.assertEqual(t.kind, "genre")
        self.assertTrue(t.dst_dir.endswith(os.path.join("FilmeHD", "FilmeHD7")), t.dst_dir)

    def test_filename_keyword_docu(self):
        t = self.classify("Terra Xplore - Fantasiewelten Gut für die Psyche")
        self.assertEqual(t.kind, "genre")
        self.assertTrue(t.dst_dir.endswith(os.path.join("tv", "DokHD")), t.dst_dir)

    def test_no_classification_queues(self):
        t = self.classify("2 Guns")
        self.assertEqual(t.kind, "queue")
        self.assertEqual(t.reason, "no classification")

    def test_title_rule_fires_before_marker_queue(self):
        t = self.classify(
            "Mit offenen Karten (3_7) - Der Klimawandel",
            title="mit offenen karten (3_7) - der klimawandel",
        )
        self.assertEqual(t.kind, "genre")
        self.assertEqual(t.genre, "dok")
        self.assertTrue(t.dst_dir.endswith(os.path.join("tv", "DokHD")), t.dst_dir)

    def test_title_rule_not_fired_without_title(self):
        # no title rule -> the marker still defines a series; 'Mit offenen
        # Karten' is a dok_series_keyword -> DokHD series dir
        t = self.classify("Mit offenen Karten (3_7) - Der Klimawandel")
        self.assertEqual(t.kind, "series")
        self.assertEqual(t.genre, "dok")
        self.assertTrue(
            t.dst_dir.endswith(os.path.join("DokHD", "Mit offenen Karten")), t.dst_dir)

    def test_episode_series_with_krimi_word(self):
        t = self.classify("Geheimakte X (2_5) - Der Fall", epg="krimiserie deutschland 2024")
        self.assertEqual(t.kind, "series")
        self.assertEqual(t.genre, "krimi")
        self.assertTrue(t.dst_dir.endswith(os.path.join("KrimiHD", "Geheimakte X")), t.dst_dir)

    def test_episode_series_raumpatrouille_style(self):
        # a sci-fi series: not clearly krimi/dok -> SerienHD series dir
        t = self.classify("Raumpatrouille (3_7) - Hüter des Gesetzes")
        self.assertEqual(t.kind, "series")
        self.assertEqual(t.genre, "serien")
        self.assertTrue(t.dst_dir.endswith(os.path.join("SerienHD", "Raumpatrouille")), t.dst_dir)

    def test_title_rule_musik(self):
        t = self.classify("Back on Stage - Jubiläumskonzert", title="back on stage - jubiläumskonzert")
        self.assertEqual(t.kind, "genre")
        self.assertEqual(t.genre, "musik")

    def test_title_rule_krimi_prefix(self):
        # script semantics: everything whose Title starts with 'WaPo Elbe' -> krimi
        t = self.classify("WaPo Elbe (S03_E05) - Der Deichbrand", title="wapo elbe (s03_e05) - der deichbrand")
        self.assertEqual(t.kind, "genre")
        self.assertEqual(t.genre, "krimi")
        self.assertTrue(t.dst_dir.endswith("KrimiHD"), t.dst_dir)

    def test_title_rule_serien_prefix(self):
        t = self.classify("Frühling - Der Weg zurück", title="frühling - der weg zurück")
        self.assertEqual(t.kind, "genre")
        self.assertEqual(t.genre, "serien")
        self.assertTrue(t.dst_dir.endswith("SerienHD"), t.dst_dir)

    def test_description_musik_word_does_not_misroute(self):
        # regression: a plot mentioning 'musik' must NOT route to MusikvideosHD
        # (the generic word only counts in the Info/Title metadata zone).
        t = self.classify(
            "Ein Film über die Schule",
            epg="spielfilm deutschland 2024",
            text="die schüler hören musik und üben für das schulfest",
        )
        self.assertEqual(t.kind, "genre")
        self.assertEqual(t.genre, "filme")
        self.assertTrue(t.dst_dir.endswith(os.path.join("FilmeHD", "FilmeHD7")), t.dst_dir)

    def test_description_concert_phrase_routes_to_musik(self):
        # regression: a concert documentary is musik, not dok — the description
        # word 'dokumentation' must not beat the specific 'konzert' signal.
        t = self.classify(
            "ABBA - Wembley-Arena, 1979",
            epg="wembley-arena, 1979 abba",
            title="abba",
            text="die dokumentation wurde 1979 gedreht. abba in concert - das konzert im wembley-stadion.",
        )
        self.assertEqual(t.kind, "genre")
        self.assertEqual(t.genre, "musik")
        self.assertTrue(t.dst_dir.endswith("MusikvideosHD"), t.dst_dir)

    def test_good_girl_series_routes_to_krimi(self):
        # the .txt Title= is the series name; the title rule routes it to krimi
        t = self.classify(
            "A Good Girl's Guide to Murder - Gutes Mädchen, böses Blut",
            title="a good girl's guide to murder",
            text="pip betreibt einen true-crime-podcast und klärt einen mordfall auf",
        )
        self.assertEqual(t.kind, "genre")
        self.assertEqual(t.genre, "krimi")

    def test_pool_presence_routes_docu_series(self):
        # marker series without dir/keyword/override: the pool presence
        # decides — 'Die Ernährungs-Docs' predominantly lives in DokHD.
        from avior_dedup.move_transcoded.pool import PoolIndex
        os.makedirs(os.path.join(self.tv, "DokHD", "DokHD5"), exist_ok=True)
        for fn in ("Die Ernährungs-Docs (63) - Endometriose.mkv",
                   "Die Ernährungs-Docs (65) - PCOS.mkv",
                   "Die Ernährungs-Docs (67) - Schilddrüse.mkv"):
            open(os.path.join(self.tv, "DokHD", "DokHD5", fn), "w").close()
        pool = PoolIndex(self.tv, ["DokHD", "FilmeHD", "MusikvideosHD",
                                   "Unterhaltung, Kabarret & Comedy"],
                         root_to_key={"DokHD": "dok", "FilmeHD": "filme",
                                      "MusikvideosHD": "musik",
                                      "Unterhaltung, Kabarret & Comedy": "unterhaltung"})
        t = classify_transfer(
            "Die Ernährungs-Docs (63) - Endometriose, Morbus Crohn, Akne _ Schuppenflechte",
            "", self.tv, self.known_dirs, self.cfg, pool=pool,
        )
        self.assertEqual(t.kind, "series")
        self.assertTrue(
            t.dst_dir.endswith(os.path.join("DokHD", "Die Ernährungs-Docs")), t.dst_dir)

    def test_existing_dir_comes_before_pool_majority(self):
        # 'GRIPS Englisch' has a series dir in KrimiHD — the existing dir
        # always comes before the pool majority, even with more DokHD files.
        from avior_dedup.move_transcoded.pool import PoolIndex
        os.makedirs(os.path.join(self.tv, "KrimiHD", "GRIPS Englisch"), exist_ok=True)
        os.makedirs(os.path.join(self.tv, "DokHD", "DokHD2"), exist_ok=True)
        for fn in ("GRIPS Englisch (1) - A.mkv", "GRIPS Englisch (2) - B.mkv"):
            open(os.path.join(self.tv, "KrimiHD", "GRIPS Englisch", fn), "w").close()
        for fn in ("GRIPS Englisch (3) - C.mkv", "GRIPS Englisch (4) - D.mkv",
                   "GRIPS Englisch (5) - E.mkv"):
            open(os.path.join(self.tv, "DokHD", "DokHD2", fn), "w").close()
        known_dirs = {"grips englisch": ("KrimiHD", "GRIPS Englisch")}
        pool = PoolIndex(self.tv, ["KrimiHD", "DokHD"],
                         root_to_key={"KrimiHD": "krimi", "DokHD": "dok"})
        t = classify_transfer(
            "GRIPS Englisch - will-Future", "", self.tv, known_dirs,
            self.cfg, pool=pool,
        )
        self.assertEqual(t.kind, "series")
        self.assertEqual(t.genre, "krimi")
        self.assertTrue(t.dst_dir.endswith(os.path.join("KrimiHD", "GRIPS Englisch")), t.dst_dir)

    def test_existing_dir_keeps_winning_when_it_holds_majority(self):
        from avior_dedup.move_transcoded.pool import PoolIndex
        os.makedirs(os.path.join(self.tv, "KrimiHD", "GRIPS Englisch"), exist_ok=True)
        os.makedirs(os.path.join(self.tv, "DokHD", "DokHD2"), exist_ok=True)
        for fn in ("GRIPS Englisch (1) - A.mkv", "GRIPS Englisch (2) - B.mkv",
                   "GRIPS Englisch (3) - C.mkv"):
            open(os.path.join(self.tv, "KrimiHD", "GRIPS Englisch", fn), "w").close()
        open(os.path.join(self.tv, "DokHD", "DokHD2", "GRIPS Englisch (4) - D.mkv"), "w").close()
        known_dirs = {"grips englisch": ("KrimiHD", "GRIPS Englisch")}
        pool = PoolIndex(self.tv, ["KrimiHD", "DokHD"],
                         root_to_key={"KrimiHD": "krimi", "DokHD": "dok"})
        t = classify_transfer(
            "GRIPS Englisch - will-Future", "", self.tv, known_dirs,
            self.cfg, pool=pool,
        )
        self.assertEqual(t.genre, "krimi")
        self.assertTrue(t.dst_dir.endswith(os.path.join("KrimiHD", "GRIPS Englisch")), t.dst_dir)

    def test_existing_serien_dir_comes_before_pool_majority(self):
        # Existing dirs come before the majority — SerienHD included.
        from avior_dedup.move_transcoded.pool import PoolIndex
        os.makedirs(os.path.join(self.tv, "SerienHD", "Les Gammas! Les Gammas!"), exist_ok=True)
        os.makedirs(os.path.join(self.tv, "DokHD", "DokHD2"), exist_ok=True)
        for i in range(1, 5):
            open(os.path.join(self.tv, "DokHD", "DokHD2", f"Les Gammas! Les Gammas! ({i}).mkv"), "w").close()
        known_dirs = {"les gammas! les gammas!": ("SerienHD", "Les Gammas! Les Gammas!")}
        pool = PoolIndex(self.tv, ["SerienHD", "DokHD"],
                         root_to_key={"SerienHD": "serien", "DokHD": "dok"})
        t = classify_transfer(
            "Les Gammas! Les Gammas! (5) - Neue Folge", "", self.tv, known_dirs,
            self.cfg, pool=pool,
        )
        self.assertEqual(t.genre, "serien")
        self.assertTrue(t.dst_dir.endswith(os.path.join("SerienHD", "Les Gammas! Les Gammas!")), t.dst_dir)

    def test_pool_never_chooses_excluded_genre(self):
        # marker-known 'Raumpatrouille' with a single movie copy in FilmeHD:
        # the pool must NOT route it to the excluded filme root -> serien.
        from avior_dedup.move_transcoded.pool import PoolIndex
        os.makedirs(os.path.join(self.tv, "FilmeHD", "FilmeHD_sonst"), exist_ok=True)
        open(os.path.join(self.tv, "FilmeHD", "FilmeHD_sonst", "Raumpatrouille - Die Rückkehr.mkv"), "w").close()
        pool = PoolIndex(self.tv, ["FilmeHD"], root_to_key={"FilmeHD": "filme"})
        t = classify_transfer(
            "Raumpatrouille (3_7) - Die phantastischen Abenteuer des Raumschiffes Orion",
            "", self.tv, self.known_dirs,
            self.cfg, pool=pool,
        )
        self.assertEqual(t.kind, "series")
        self.assertEqual(t.genre, "serien")
        self.assertTrue(t.dst_dir.endswith(os.path.join("SerienHD", "Raumpatrouille")), t.dst_dir)

    def test_no_pool_falls_back_to_serien(self):
        t = classify_transfer(
            "Die Ernährungs-Docs (63) - Endometriose",
            "", self.tv, self.known_dirs,
            self.cfg,
        )
        self.assertEqual(t.kind, "series")
        self.assertTrue(
            t.dst_dir.endswith(os.path.join("SerienHD", "Die Ernährungs-Docs")),
            t.dst_dir,
        )

    def test_music_concert_filename_routes_flat_musik(self):
        # ' - 55. ' matches the numbered-episode marker, so it is a series
        # ('Zurich Jazz Orchestra') — still routed to flat MusikvideosHD
        t = self.classify("Zurich Jazz Orchestra - 55. Int. Jazzwoche Burghausen 2026")
        self.assertIn(t.kind, ("series", "genre"))
        self.assertEqual(t.genre, "musik")
        self.assertTrue(t.dst_dir.endswith("MusikvideosHD"), t.dst_dir)

    def test_short_series_name_does_not_catch_unrelated_wir_shows(self):
        # 'Wir in Bayern …' must NOT group into the series dir 'WIR'
        t = self.classify("Wir in Bayern - Lust auf Heimat")
        self.assertNotEqual(t.series_name, "WIR")
        # a real WIR episode still groups
        t2 = classify_transfer(
            "WIR - Abschied", "", self.tv, {"wir": ("SerienHD", "WIR")},
            self.cfg,
        )
        self.assertEqual(t2.kind, "series")
        self.assertTrue(t2.dst_dir.endswith(os.path.join("SerienHD", "WIR")), t2.dst_dir)

    def test_pool_containment_routes_sub_brand_docu(self):
        # 'Zeitreise Heimat' lives inside 'Terra X - Zeitreise Heimat' in DokHD
        from avior_dedup.move_transcoded.pool import PoolIndex
        os.makedirs(os.path.join(self.tv, "DokHD", "DokHD2"), exist_ok=True)
        for fn in ("Terra X - Zeitreise Heimat - München.mkv",
                   "Terra X - Zeitreise Heimat - Berlin.mkv",
                   "Terra X - Zeitreise Heimat - Köln.mkv"):
            open(os.path.join(self.tv, "DokHD", "DokHD2", fn), "w").close()
        pool = PoolIndex(self.tv, ["DokHD"], root_to_key={"DokHD": "dok"})
        t = classify_transfer(
            "Zeitreise Heimat (1_3) - München", "", self.tv, self.known_dirs,
            self.cfg, pool=pool,
        )
        self.assertEqual(t.kind, "series")
        self.assertEqual(t.genre, "dok")
        self.assertTrue(
            t.dst_dir.endswith(os.path.join("DokHD", "Zeitreise Heimat")), t.dst_dir)

    def test_police_keyword_routes_marker_series_to_krimi(self):
        t = classify_transfer(
            "Paris Police 1905 (S02_E04)", "", self.tv, self.known_dirs, self.cfg,
        )
        self.assertEqual(t.kind, "series")
        self.assertEqual(t.genre, "krimi")
        self.assertTrue(t.dst_dir.endswith(os.path.join("KrimiHD", "Paris Police 1905")), t.dst_dir)

    def test_title_rule_oxen_krimi(self):
        t = self.classify("Oxen - Angriff aus dem Dunkeln", title="oxen - angriff aus dem dunkeln")
        self.assertEqual(t.kind, "genre")
        self.assertEqual(t.genre, "krimi")
        self.assertTrue(t.dst_dir.endswith("KrimiHD"), t.dst_dir)

    def test_title_rule_north_shore_krimi(self):
        t = self.classify("North Shore - Tod in Sydney - Überraschung",
                          title="north shore - tod in sydney - überraschung")
        self.assertEqual(t.kind, "genre")
        self.assertEqual(t.genre, "krimi")

    def test_title_rule_neuer_wind_serien(self):
        t = self.classify("Neuer Wind im Alten Land - Miss Altes Land",
                          title="neuer wind im alten land - miss altes land")
        self.assertEqual(t.kind, "genre")
        self.assertEqual(t.genre, "serien")

    def test_polar_docu_series_route_to_dok(self):
        # 'Die Arktis - 66,5 Grad Nord' and 'Eisige Welten II' are Terra X docus
        t = self.classify("Die Arktis - 66,5 Grad Nord (1_3) - Eisige Stille")
        self.assertEqual(t.kind, "series")
        self.assertEqual(t.genre, "dok")
        self.assertTrue(
            t.dst_dir.endswith(os.path.join("DokHD", "Die Arktis - 66,5 Grad Nord")),
            t.dst_dir)
        t2 = self.classify("Eisige Welten II (3_6) - Gipfel der Welt")
        self.assertEqual(t2.kind, "series")
        self.assertEqual(t2.genre, "dok")

    def test_schaffst_du_nie_title_rule_dok(self):
        t = self.classify("Das schaffst du nie! - Bremse! Und zwar punktgenau!",
                          title="das schaffst du nie! - bremse! und zwar punktgenau!")
        self.assertEqual(t.kind, "genre")
        self.assertEqual(t.genre, "dok")
        self.assertTrue(t.dst_dir.endswith(os.path.join("tv", "DokHD")), t.dst_dir)

    def test_copstories_title_rule_krimi(self):
        t = self.classify("CopStories (1_10) - Bahöh", title="copstories (1_10) - bahöh")
        self.assertEqual(t.kind, "genre")
        self.assertEqual(t.genre, "krimi")
        self.assertTrue(t.dst_dir.endswith("KrimiHD"), t.dst_dir)

    def test_vertreibung_odsun_title_rule_dok(self):
        t = self.classify("Vertreibung - Odsun (1_2) - Das Sudetenland",
                          title="vertreibung - odsun (1/2)")
        self.assertEqual(t.kind, "genre")
        self.assertEqual(t.genre, "dok")
        self.assertTrue(t.dst_dir.endswith(os.path.join("tv", "DokHD")), t.dst_dir)

    def test_film_series_title_rule_routes_to_excluded_filme(self):
        # 'KlassiXS' (short films) is a feature-film category — the title rule
        # routes it to 'filme', which excluded_genres leaves in the source.
        t = self.classify(
            "KlassiXS - Die großen Dramen in jungen Kurzfilmen - Ewigkeit in einem Traum",
            title="klassixs - die grossen dramen in jungen kurzfilmen",  # casefold: ß -> ss
            epg="ewigkeit in einem traum",
        )
        self.assertEqual(t.kind, "genre")
        self.assertEqual(t.genre, "filme")
        self.assertTrue(t.dst_dir.endswith(os.path.join("FilmeHD", "FilmeHD7")), t.dst_dir)

    def test_custom_cooking_series_override_is_respected(self):
        cfg = make_cfg(self.tmp.name, series_genre_overrides={
            "zora kocht's einfach": "dok",
        })
        t = classify_transfer(
            "Zora kocht's einfach (2_10) - Variationen mit Ziegenfrischkäse",
            "", self.tv, self.known_dirs, cfg,
        )
        self.assertEqual(t.kind, "series")
        self.assertTrue(
            t.dst_dir.endswith(os.path.join("DokHD", "Zora kocht's einfach")), t.dst_dir)

    def test_cooking_formats_and_titles_are_entertainment(self):
        for cfg in (self.cfg, load_config(BUNDLED_CONFIG)):
            for stem in (
                "Zora kocht's einfach - Frischer Fisch mit Fenchel",
                "Zora kocht's einfach (2_10) - Käse",
                "Kochkunst mit Vincent Klink - Fondue",
                "Cocktails, Sekt und Fingerfood - Aus der Reihe hessen à la carte",
                "Weihnachtszauber mit Marcus Fahn - Kochen mit Karpfen",
                "Das perfekte Dinner - Runde 2",
                "Das große Backen (1_5) - Torten",
            ):
                with self.subTest(stem=stem):
                    result = classify_transfer(stem, "", self.tv, {}, cfg)
                    self.assertEqual(result.genre, "unterhaltung")
                    self.assertIn(cfg.genres["unterhaltung"], result.dst_dir)
            for label in ("Kochsendung", "Kochshow", "Backshow", "Kochwettbewerb", "Backwettbewerb"):
                for stem, epg in (("Finale", label), (f"Finale - {label}", "")):
                    with self.subTest(stem=stem, epg=epg):
                        result = classify_transfer(stem, epg, self.tv, {}, cfg)
                        self.assertEqual(result.genre, "unterhaltung")
            for title in ("zora kocht's einfach", "hessen à la carte", "das perfekte dinner"):
                result = classify_transfer("Aufnahme", "", self.tv, {}, cfg, title=title)
                self.assertEqual(result.genre, "unterhaltung")

    def test_culinary_documentaries_are_not_cooking_shows(self):
        for stem, epg in (("Kochen in Hessen", "Reportage über regionale Esskultur"),
                          ("Hinter den Kulissen der Kochshow", "Dokumentation über Lebensmittelproduktion")):
            self.assertEqual(self.classify(stem, epg).genre, "dok")
        self.assertEqual(self.classify("Kochen für Freunde", "Spielfilm Deutschland").genre, "filme")

    def test_title_rule_is_prefix_not_substring(self):
        # 'viens jouer avec nous' only fires when the TITLE STARTS with it
        t = self.classify("Viens jouer avec nous (2_3) - Témoignages",
                          title="viens jouer avec nous (2_3) - témoignages")
        self.assertEqual(t.kind, "genre")
        self.assertEqual(t.genre, "dok")
        t2 = self.classify("Tout le monde viens jouer avec nous (2_3) - X",
                           title="tout le monde viens jouer avec nous (2_3) - x")
        # prefix fails -> the title rule does NOT fire; the marker still makes
        # it a series, but with a different root (serien, not dok)
        self.assertEqual(t2.kind, "series")
        self.assertEqual(t2.genre, "serien")

    def test_keyword_guess_is_marked_weak(self):
        # 'konzert' is a filename keyword: a guess, not evidence
        t = self.classify("Das große Konzert der Ländermusik")
        self.assertEqual(t.genre, "musik")
        self.assertEqual(t.confidence, "weak")

    def test_curated_rule_is_marked_strong(self):
        # the EPG title rule list is curated (prefix match), not a guess
        t = self.classify("SOKO Wismar - Ein Wolf kommt selten allein", title="soko wismar")
        self.assertEqual(t.kind, "series")
        self.assertEqual(t.confidence, "strong")

        # an existing series dir is evidence as well
        self.assertEqual(self.classify("SOKO Stuttgart - Abgestürzt").confidence, "strong")

    def test_known_series_creates_series_dir(self):
        # known_series replaced the retired searches.xml identity source: a
        # one-off without marker/dir still gets its series dir.
        t = classify_transfer(
            "42 - Die Antwort auf fast alles - Ist der Mensch böse",
            "", self.tv, self.known_dirs, self.cfg,
            known_series=known_series_index({"42 - Die Antwort auf fast alles": ""}),
        )
        self.assertEqual(t.kind, "series")
        self.assertEqual(t.genre, "serien")
        self.assertTrue(
            t.dst_dir.endswith(os.path.join("SerienHD", "42 - Die Antwort auf fast alles")),
            t.dst_dir,
        )

    def test_known_series_explicit_genre_decides_the_root(self):
        t = classify_transfer(
            "Schnittgut. Alles aus dem Garten - Blumenerde anreichern", "",
            self.tv, self.known_dirs, self.cfg,
            known_series=known_series_index({"Schnittgut. Alles aus dem Garten": "dok"}),
        )
        self.assertEqual(t.kind, "series")
        self.assertEqual(t.genre, "dok")
        # dok is organized: the series gets its own subdir
        self.assertTrue(
            t.dst_dir.endswith(os.path.join("DokHD", "Schnittgut. Alles aus dem Garten")),
            t.dst_dir)

    def test_known_series_loses_to_existing_dir(self):
        cfg = make_cfg(self.tmp.name, known_series={"SOKO": "dok"})
        t = classify_transfer(
            "SOKO Wismar - Ein Wolf kommt selten allein", "",
            self.tv, self.known_dirs, cfg,
            known_series=known_series_index(cfg.known_series),
        )
        # step 2 (existing dir) still wins over the configured genre
        self.assertTrue(t.dst_dir.endswith(os.path.join("KrimiHD", "SOKO")), t.dst_dir)

    def test_series_without_dir_or_marker_falls_back_to_queue(self):
        # '42 - Die Antwort auf fast alles' used to be known only through the
        # DVBViewer searches.xml list. Without it a single recording with no
        # marker and no existing dir must queue instead of inventing a series
        # directory (the documented safe failure mode).
        t = self.classify("42 - Die Antwort auf fast alles - Ist der Mensch böse")
        self.assertEqual(t.kind, "queue")

    def test_target_genre_is_set(self):
        self.assertEqual(self.classify("SOKO Wismar - Ein Wolf kommt selten allein").genre, "krimi")
        self.assertEqual(self.classify("Tatort  Borowski und der Engel").genre, "krimi")
        self.assertEqual(self.classify("Nemophelia", epg="info=spielfilm deutschland 2019").genre, "filme")
        self.assertEqual(self.classify("Terra Xplore - Fantasiewelten").genre, "dok")
        self.assertEqual(self.classify("11er Haus (3_5) - 1976 - 1980 Cordoba").genre, "serien")


class TestEpgFields(unittest.TestCase):
    def test_cp1252_sibling_is_decoded(self):
        # DVB exports are not always UTF-8; the shared reader falls back to
        # cp1252/latin-1 instead of mangling umlauts with errors="replace".
        # (Plot extraction itself is movie_metadata.metadata.epg_description.)
        with tempfile.TemporaryDirectory() as tmp:
            base = os.path.join(tmp, "epg")
            with open(base + ".txt", "wb") as fh:
                fh.write("Title=Grüße aus den Alpen\n"
                         "Description=Über die Berge und Täler.".encode("cp1252"))
            title, _info, text = epg_fields(base)
        # casefold() turns the cp1252 'ß' into 'ss' — no replacement char
        self.assertIn("grüsse", title)
        self.assertIn("über die berge", text)
        self.assertNotIn("\ufffd", text)


class TestClassifyOrganize(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.tv = os.path.join(self.tmp.name, "tv")
        os.makedirs(os.path.join(self.tv, "SerienHD", "Der Alte"), exist_ok=True)
        self.cfg = make_cfg(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def organize(self, stem, root="SerienHD", known_dirs=None):
        return classify_organize(
            stem, root, self.tv, known_dirs or {}, self.cfg
        )

    def test_movie_stays(self):
        self.assertIsNone(self.organize("2 Guns"))

    def test_episode_groups_into_new_dir(self):
        t = self.organize("11er Haus (3_5) - 1976 - 1980 Cordoba")
        self.assertIsNotNone(t)
        self.assertEqual(t.kind, "series")
        self.assertTrue(t.dst_dir.endswith(os.path.join("SerienHD", "11er Haus")), t.dst_dir)

    def test_existing_dir_prefix_groups(self):
        t = self.organize("Der Alte - Das perfekte Opfer", known_dirs={"der alte": "Der Alte"})
        self.assertIsNotNone(t)
        self.assertTrue(t.dst_dir.endswith(os.path.join("SerienHD", "Der Alte")), t.dst_dir)

    def test_known_series_groups(self):
        t = classify_organize(
            "Tatort  Borowski und der Engel", "SerienHD", self.tv, {},
            self.cfg, known_series=known_series_index({"Tatort": "krimi"}),
        )
        self.assertIsNotNone(t)
        self.assertEqual(t.kind, "series")
        self.assertTrue(t.dst_dir.endswith(os.path.join("SerienHD", "Tatort")), t.dst_dir)

    def test_wild_bill_does_not_group_into_wilder(self):
        t = classify_organize(
            "Wild Bill - Alte und Einsame", "KrimiHD", self.tv,
            {"wilder": "wilder"}, self.cfg,
            title="wild bill", repeated_titles={"wild bill"},
        )
        self.assertIsNotNone(t)
        self.assertTrue(
            t.dst_dir.endswith(os.path.join("KrimiHD", "Wild Bill")), t.dst_dir
        )

    def test_scratch_skips(self):
        t = self.organize("Grantchester (S07_E01)-failed-2026-04-30 002801")
        self.assertIsNotNone(t)
        self.assertEqual(t.kind, "skip")


if __name__ == "__main__":
    unittest.main()
