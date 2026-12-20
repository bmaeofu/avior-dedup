
"""End-to-end test: transfer + organize plan, then apply the plan."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from avior_dedup.move_transcoded import transfer as transfer_module
from avior_dedup.move_transcoded.config import Config
from avior_dedup.move_transcoded.transfer import (
    PLAN_HEADER,
    apply_plan,
    run_organize,
    run_transfer,
    write_split_plans,
)

class TestTransferOrganizeEndToEnd(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.media = os.path.join(self.tmp.name, "media")
        self.hd = os.path.join(self.media, "transcoded", "HD720")
        os.makedirs(self.hd)
        self.tv = os.path.join(self.media, "tv")
        os.makedirs(os.path.join(self.tv, "SerienHD", "Tierärztin Dr. Mertens"), exist_ok=True)
        os.makedirs(os.path.join(self.tv, "KrimiHD", "SOKO"), exist_ok=True)
        self.cfg = Config(media_root=self.media)
        self.lines: list[str] = []

    def test_entertainment_show_moves_into_its_own_root_and_plan_file(self):
        # 'unterhaltung' is no longer excluded: a quiz-show EPG genre decides it
        # and the line lands in its own split plan for review.
        # no episode marker: the EPG genre word decides (marker-less show)
        self._write(r"transcoded\HD720\Wer weiss denn sowas.mkv")
        self._write(r"transcoded\HD720\Wer weiss denn sowas.txt",
                    "Title=Wer weiss denn sowas\nInfo=Quizshow\n")
        plan_path = os.path.join(self.media, "moveplan.txt")
        summary = run_transfer(self.cfg, self.lines.append, plan_path, set(self.cfg.genres))
        self.assertEqual(summary["excluded"], 0)
        self.assertEqual(summary["planned"], 1)
        write_split_plans(self.cfg, plan_path, self.lines.append)
        split = os.path.join(self.media, "moveplan_unterhaltung.txt")
        self.assertTrue(os.path.isfile(split))
        with open(split, encoding="utf-8") as fh:
            lines = [ln.strip() for ln in fh if "|" in ln and not ln.startswith("#")]
        self.assertEqual(len(lines), 1)
        self.assertIn("Unterhaltung, Kabarret & Comedy", lines[0])

    def test_film_verdict_stays_excluded(self):
        self._write(r"transcoded\HD720\Nemophelia.mkv")
        self._write(r"transcoded\HD720\Nemophelia.txt", "Info=spielfilm deutschland 2019\n")
        plan_path = os.path.join(self.media, "moveplan.txt")
        summary = run_transfer(self.cfg, self.lines.append, plan_path, set(self.cfg.genres))
        self.assertEqual(summary["excluded"], 1)
        self.assertEqual(summary["planned"], 0)

    def test_known_series_creates_dir_for_one_off(self):
        # a single recording of a series that only the config knows about
        self.cfg.known_series = {"42 - Die Antwort auf fast alles": "serien"}
        self._write(r"transcoded\HD720\42 - Die Antwort auf fast alles - Ist der Mensch böse.mkv")
        plan_path = os.path.join(self.media, "moveplan.txt")
        summary = run_transfer(self.cfg, self.lines.append, plan_path, set(self.cfg.genres))
        self.assertEqual(summary["planned"], 1)
        lines = [ln.strip() for ln in open(plan_path, encoding="utf-8")
                 if "|" in ln and not ln.startswith("#")]
        self.assertEqual(len(lines), 1)
        self.assertTrue(
            lines[0].endswith(os.path.join("SerienHD", "42 - Die Antwort auf fast alles")),
            lines[0],
        )

    def test_organize_groups_common_dash_prefix(self):
        for episode in ("Altlasten", "Arbeit am Limit", "Baby an Bord"):
            self._write(rf"tv\SerienHD\Die Drei von der Müllabfuhr - {episode}.mkv")
        plan_path = os.path.join(self.media, "moveplan.txt")
        summary = run_organize(self.cfg, self.lines.append, plan_path, {"serien"})
        self.assertEqual(summary["planned"], 3)
        lines = [ln.strip() for ln in open(plan_path, encoding="utf-8") if "|" in ln]
        self.assertTrue(all(ln.endswith(os.path.join("SerienHD", "Die Drei von der Müllabfuhr")) for ln in lines))

    def tearDown(self):
        self.tmp.cleanup()

    def _write(self, rel: str, content: str = "") -> None:
        path = os.path.join(self.media, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(content)

    def _exists(self, rel: str) -> bool:
        return os.path.isfile(os.path.join(self.media, rel))

    def test_repeated_epg_title_groups_series_without_markers(self):
        # 'Wolfssommer - Blutige Spuren': 6 recordings share the same .txt
        # Title= and differ only in Info= — a series without numeric markers.
        for ep in ("Alte Wunden", "Der Hinterhalt", "Die Spur der Wölfe"):
            self._write(rf"transcoded\HD720\Wolfssommer - Blutige Spuren - {ep}.mkv")
            self._write(rf"transcoded\HD720\Wolfssommer - Blutige Spuren - {ep}.txt",
                        f"Title=Wolfssommer - Blutige Spuren\nInfo={ep}\n")
        plan_path = os.path.join(self.media, "moveplan.txt")
        summary = run_transfer(self.cfg, self.lines.append, plan_path, set(self.cfg.genres))
        self.assertEqual(summary["queued"], 0)
        lines = [ln.strip() for ln in open(plan_path, encoding="utf-8")
                 if "|" in ln and not ln.startswith("#")]
        self.assertEqual(len(lines), 3)
        self.assertTrue(all(ln.endswith(os.path.join("SerienHD", "Wolfssommer - Blutige Spuren"))
                            for ln in lines), lines)
        self.assertTrue(any("repeated EPG title" in ln for ln in self.lines))

    def test_new_series_dir_case_is_consistent_across_episodes(self):
        # Same series, differing filename casing, no existing dir -> all
        # episodes must land in ONE dir. Linux
        # filesystems are case-sensitive, so 'ROTE ROSEN' / 'Rote Rosen' /
        # 'rote rosen' would otherwise become three directories (duplicates).
        for fn in ("Rote Rosen (3901).mkv", "ROTE ROSEN (3902).mkv", "rote rosen (3903).mkv"):
            self._write(rf"transcoded\HD720\{fn}")
        plan_path = os.path.join(self.media, "moveplan.txt")
        summary = run_transfer(self.cfg, self.lines.append, plan_path, set(self.cfg.genres))
        self.assertEqual(summary["planned"], 3)
        lines = [ln.strip() for ln in open(plan_path, encoding="utf-8")
                 if "|" in ln and not ln.startswith("#")]
        dirs = {ln.split("|", 1)[1].strip() for ln in lines}
        self.assertEqual(len(dirs), 1, dirs)

    def test_all_caps_filename_series_unifies_with_mixed_case(self):
        # 'DAS BAYERISCHE JAHRTAUSEND' is a shouty filename artifact; among the
        # variants the mixed-case spelling wins so all land in ONE dir.
        self._write(r"transcoded\HD720\DAS BAYERISCHE JAHRTAUSEND (1_6).mkv")
        self._write(r"transcoded\HD720\Das Bayerische Jahrtausend (2_6).mkv")
        self._write(r"transcoded\HD720\Das bayerische Jahrtausend (3_6).mkv")
        plan_path = os.path.join(self.media, "moveplan.txt")
        run_transfer(self.cfg, self.lines.append, plan_path, set(self.cfg.genres))
        lines = [ln.strip() for ln in open(plan_path, encoding="utf-8")
                 if "|" in ln and not ln.startswith("#")]
        dirs = {ln.split("|", 1)[1].strip() for ln in lines}
        self.assertEqual(len(dirs), 1, dirs)
        self.assertTrue(next(iter(dirs)).endswith("Das bayerische Jahrtausend"), dirs)

    def test_existing_dir_casing_wins_over_filename_variants(self):
        # An existing dir's spelling is authoritative: new episodes must be
        # grouped there, never into a differently-cased sibling.
        self._write(r"tv\SerienHD\Les Gammas! Les Gammas!\.keep")
        self._write(r"transcoded\HD720\les gammas! les gammas! (1_2) - Das fliegende Fass.mkv")
        self._write(r"transcoded\HD720\LES GAMMAS! LES GAMMAS! (2_2) - Der Schatz.mkv")
        plan_path = os.path.join(self.media, "moveplan.txt")
        run_transfer(self.cfg, self.lines.append, plan_path, set(self.cfg.genres))
        lines = [ln.strip() for ln in open(plan_path, encoding="utf-8")
                 if "|" in ln and not ln.startswith("#")]
        dirs = {ln.split("|", 1)[1].strip() for ln in lines}
        self.assertEqual(len(dirs), 1, dirs)
        self.assertTrue(next(iter(dirs)).endswith("Les Gammas! Les Gammas!"), dirs)

    def test_single_epg_title_alone_is_not_a_series(self):
        # one-off recording with the same title must NOT become a series
        self._write(r"transcoded\HD720\Einzigartig - Folge eins.mkv")
        self._write(r"transcoded\HD720\Einzigartig - Folge eins.txt",
                    "Title=Einzigartig\nInfo=Folge eins\n")
        plan_path = os.path.join(self.media, "moveplan.txt")
        summary = run_transfer(self.cfg, self.lines.append, plan_path, set(self.cfg.genres))
        self.assertEqual(summary["queued"], 1)

    def test_colon_prefix_groups_episodes_into_one_series_dir(self):
        # 'Arne Dahl: Bußestunde' + 'Arne Dahl: Rosenrot' (Info: Krimireihe)
        # -> one series dir 'Arne Dahl' in KrimiHD, never one dir per episode.
        for ep in ("Bußestunde", "Rosenrot", "Totenmesse"):
            self._write(rf"transcoded\HD720\Arne Dahl {ep}.mkv")
            self._write(rf"transcoded\HD720\Arne Dahl {ep}.txt",
                        f"Title=Arne Dahl: {ep}\nInfo=Krimireihe S/D 2011\n")
        plan_path = os.path.join(self.media, "moveplan.txt")
        summary = run_transfer(self.cfg, self.lines.append, plan_path, set(self.cfg.genres))
        self.assertEqual(summary["queued"], 0)
        lines = [ln.strip() for ln in open(plan_path, encoding="utf-8")
                 if "|" in ln and not ln.startswith("#")]
        self.assertEqual(len(lines), 3)
        self.assertTrue(all(ln.endswith(os.path.join("KrimiHD", "Arne Dahl"))
                            for ln in lines), lines)

    def test_organize_groups_colon_prefix_episodes_in_same_root(self):
        # loose 'Arne Dahl *' files in KrimiHD with ':'-titles -> KrimiHD/Arne Dahl
        for ep in ("Bußestunde", "Rosenrot"):
            self._write(rf"tv\KrimiHD\Arne Dahl {ep}.mkv")
            self._write(rf"tv\KrimiHD\Arne Dahl {ep}.txt",
                        f"Title=Arne Dahl: {ep}\nInfo=Krimireihe\n")
        plan_path = os.path.join(self.media, "moveplan.txt")
        run_organize(self.cfg, self.lines.append, plan_path, set(self.cfg.genres))
        lines = [ln.strip() for ln in open(plan_path, encoding="utf-8")
                 if "|" in ln and not ln.startswith("#")]
        self.assertEqual(len(lines), 2)
        self.assertTrue(all(ln.endswith(os.path.join("KrimiHD", "Arne Dahl"))
                            for ln in lines), lines)

    def test_lone_recording_follows_pool_known_epg_title(self):
        # '37°' — a single recording, but pool_min_occurrences (3) files in
        # DokHD name the same EPG title (with '-' boundary) -> DokHD series dir.
        self._write(r"tv\DokHD\DokHD2\37° - Episode A.mkv")
        self._write(r"tv\DokHD\DokHD2\37° - Episode B.mkv")
        self._write(r"tv\DokHD\DokHD2\37° - Episode C.mkv")
        self._write(r"transcoded\HD720\37° - Im Licht der Stille - Wenn blind taub liebt.mkv")
        self._write(r"transcoded\HD720\37° - Im Licht der Stille - Wenn blind taub liebt.txt",
                    "Title=37°\nInfo=Im Licht der Stille\n")
        plan_path = os.path.join(self.media, "moveplan.txt")
        summary = run_transfer(self.cfg, self.lines.append, plan_path, set(self.cfg.genres))
        self.assertEqual(summary["queued"], 0)
        lines = [ln.strip() for ln in open(plan_path, encoding="utf-8")
                 if "|" in ln and not ln.startswith("#")]
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0].endswith(os.path.join("DokHD", "37°")), lines)
        self.assertTrue(any("pool-known" in ln for ln in self.lines))

    def test_colon_title_with_year_follows_pool(self):
        # 'Berlin - Schicksalsjahre einer Stadt: 2003' (EPG) vs stem
        # 'Berlin - Schicksalsjahre einer Stadt 2003' (no colon, bare year):
        # the pool-known title rule must still fire.
        self._write(r"tv\DokHD\DokHD2\Berlin - Schicksalsjahre einer Stadt 1945.mkv")
        self._write(r"tv\DokHD\DokHD2\Berlin - Schicksalsjahre einer Stadt 1961.mkv")
        self._write(r"tv\DokHD\DokHD2\Berlin - Schicksalsjahre einer Stadt 1989.mkv")
        self._write(r"transcoded\HD720\Berlin - Schicksalsjahre einer Stadt 2003.mkv")
        self._write(r"transcoded\HD720\Berlin - Schicksalsjahre einer Stadt 2003.txt",
                    "Title=Berlin - Schicksalsjahre einer Stadt: 2003\nInfo=Deutschland 2020\n")
        plan_path = os.path.join(self.media, "moveplan.txt")
        summary = run_transfer(self.cfg, self.lines.append, plan_path, set(self.cfg.genres))
        self.assertEqual(summary["queued"], 0)
        lines = [ln.strip() for ln in open(plan_path, encoding="utf-8")
                 if "|" in ln and not ln.startswith("#")]
        self.assertEqual(len(lines), 1)
        self.assertTrue(
            lines[0].endswith(os.path.join("DokHD", "Berlin - Schicksalsjahre einer Stadt")),
            lines)

    def test_dash_episode_title_follows_pool_series_prefix(self):
        # 'Countdown to Murder - Der Fall Natalie Jarvis': the EPG title holds
        # the whole episode title; the series prefix before ' - ' is
        # pool-known in DokHD -> flat dok.
        self._write(r"tv\DokHD\DokHD2\Countdown to Murder - Der Fall A.mkv")
        self._write(r"tv\DokHD\DokHD2\Countdown to Murder - Der Fall B.mkv")
        self._write(r"tv\DokHD\DokHD2\Countdown to Murder - Der Fall C.mkv")
        self._write(r"transcoded\HD720\Countdown to Murder - Der Fall Natalie Jarvis.mkv")
        self._write(r"transcoded\HD720\Countdown to Murder - Der Fall Natalie Jarvis.txt",
                    "Title=Countdown to Murder - Der Fall Natalie Jarvis\nInfo=\n")
        plan_path = os.path.join(self.media, "moveplan.txt")
        summary = run_transfer(self.cfg, self.lines.append, plan_path, set(self.cfg.genres))
        self.assertEqual(summary["queued"], 0)
        lines = [ln.strip() for ln in open(plan_path, encoding="utf-8")
                 if "|" in ln and not ln.startswith("#")]
        self.assertEqual(len(lines), 1)
        self.assertTrue(
            lines[0].endswith(os.path.join("DokHD", "Countdown to Murder")), lines)

    def test_spielfilm_signal_beats_colon_prefix_series(self):
        # 'Heinz Erhardt: …' × 3 with Info=Spielfilm — feature films, NOT a
        # series; the colon-prefix rule must not group them, they are EXCLUDED.
        for ep in ("Der letzte Fußgänger", "Drei Mann in einem Boot", "Natürlich die Autofahrer"):
            self._write(rf"transcoded\HD720\Heinz Erhardt {ep}.mkv")
            self._write(rf"transcoded\HD720\Heinz Erhardt {ep}.txt",
                        f"Title=Heinz Erhardt: {ep}\nInfo=Spielfilm Deutschland 1960\n")
        plan_path = os.path.join(self.media, "moveplan.txt")
        summary = run_transfer(self.cfg, self.lines.append, plan_path, set(self.cfg.genres))
        self.assertEqual(summary["planned"], 0)
        self.assertEqual(summary["excluded"], 3)
        self.assertFalse(any("Heinz Erhardt" in ln and "|" in ln and not ln.startswith("#")
                             for ln in open(plan_path, encoding="utf-8")))

    def test_organize_never_relocates_existing_series_dirs(self):
        # 'GRIPS Englisch' dir sits in KrimiHD (2 files), the pool majority
        # lives in DokHD — existing dirs are deliberate storage: no relocation.
        self._write(r"tv\KrimiHD\GRIPS Englisch\GRIPS Englisch (1) - Präpositionen.mkv")
        self._write(r"tv\KrimiHD\GRIPS Englisch\GRIPS Englisch (2) - Simple past.mkv")
        for i in range(3, 6):
            self._write(rf"tv\DokHD\DokHD2\GRIPS Englisch ({i}) - Thema {i}.mkv")
        plan_path = os.path.join(self.media, "moveplan.txt")
        run_organize(self.cfg, self.lines.append, plan_path, set(self.cfg.genres))
        lines = [ln.strip() for ln in open(plan_path, encoding="utf-8")
                 if "|" in ln and not ln.startswith("#")]
        self.assertFalse(any("GRIPS Englisch" in ln for ln in lines), lines)
        self.assertFalse(any("ORGANIZE RELOCATE" in ln for ln in self.lines))

    def test_dry_run_writes_plan_and_apply_moves(self):
        self._write(r"transcoded\HD720\Tierärztin Dr. Mertens (S05_E08) - Die Realistin.mkv")
        self._write(r"transcoded\HD720\Tierärztin Dr. Mertens (S05_E08) - Die Realistin.txt")
        self._write(r"transcoded\HD720\11er Haus (3_5) - 1976 - 1980 Cordoba.mkv")
        self._write(r"transcoded\HD720\Nemophelia.mkv")
        self._write(r"transcoded\HD720\Nemophelia.txt", "Info=Spielfilm Deutschland 2019\n")
        self._write(r"transcoded\HD720\Terra Xplore - Fantasiewelten Gut für die Psyche.mkv")

        plan_path = os.path.join(self.media, "moveplan.txt")
        summary = run_transfer(self.cfg, self.lines.append, plan_path, set(self.cfg.genres))
        self.assertEqual(summary["scanned"], 4)
        self.assertEqual(summary["planned"], 3)  # known series + episode series + docu keyword
        self.assertEqual(summary["queued"], 0)
        self.assertEqual(summary["excluded"], 1)  # movie (filme) — manual step after scraping
        self.assertEqual(summary["errors"], 0)

        lines = [ln for ln in open(plan_path, encoding="utf-8") if "|" in ln and not ln.startswith("#")]
        self.assertEqual(len(lines), 3)  # only planned moves; excluded stays in source
        self.assertTrue(any("Tierärztin Dr. Mertens" in ln for ln in lines))
        self.assertTrue(any("11er Haus" in ln and "SerienHD" in ln for ln in lines))
        self.assertFalse(any("Nemophelia" in ln for ln in lines))
        self.assertTrue(any("Terra Xplore" in ln for ln in lines))
        self.assertTrue(any("TRANSFER EXCLUDED" in ln and "Nemophelia" in ln for ln in self.lines))
        # dry run moved nothing (4 mkv + 2 txt sidecars)
        self.assertEqual(len(os.listdir(self.hd)), 6)

        # disqualify the 11er Haus line, then apply
        with open(plan_path, encoding="utf-8") as fh:
            raw = fh.read()
        serie_line = next(ln for ln in raw.splitlines() if "11er Haus" in ln)
        with open(plan_path, "w", encoding="utf-8") as fh:
            fh.write(raw.replace(serie_line, "# " + serie_line))

        apply_summary = apply_plan(self.cfg, self.lines.append, plan_path, set(self.cfg.genres))
        self.assertEqual(apply_summary["disqualified"], 1)
        self.assertEqual(apply_summary["errors"], 0)
        self.assertTrue(self._exists(r"tv\SerienHD\Tierärztin Dr. Mertens\Tierärztin Dr. Mertens (S05_E08) - Die Realistin.mkv"))
        self.assertTrue(self._exists(r"tv\DokHD\Terra Xplore - Fantasiewelten Gut für die Psyche.mkv"))
        # disqualified set AND the excluded movie stayed in HD720
        self.assertTrue(self._exists(r"transcoded\HD720\11er Haus (3_5) - 1976 - 1980 Cordoba.mkv"))
        self.assertTrue(self._exists(r"transcoded\HD720\Nemophelia.mkv"))
        self.assertFalse(self._exists(r"tv\FilmeHD\FilmeHD7\Nemophelia.mkv"))
        # plan file consumed (only header lines remain)
        with open(plan_path, encoding="utf-8") as fh:
            remaining = [ln for ln in fh if ln.strip() and not ln.startswith("#")]
        self.assertEqual(remaining, [])
        self.assertTrue(any("APPLY DISQUALIFIED" in ln for ln in self.lines))

    def test_combined_plan_includes_reorg_for_new_transfer(self):
        self._write(r"transcoded\HD720\CopStories (1_10) - Bahöh.mkv")
        self._write(r"transcoded\HD720\CopStories (1_10) - Bahöh.txt",
                    "Title=CopStories (1/10) - Bahöh\n")
        plan_path = os.path.join(self.media, "moveplan.txt")
        run_transfer(self.cfg, self.lines.append, plan_path, set(self.cfg.genres))
        run_organize(self.cfg, self.lines.append, plan_path, set(self.cfg.genres))
        lines = [ln.strip() for ln in open(plan_path, encoding="utf-8")
                 if "|" in ln and not ln.startswith("#")]
        self.assertTrue(any(r"transcoded\HD720\CopStories" in ln and
                            r"tv\KrimiHD" in ln for ln in lines))
        self.assertTrue(any(r"tv\KrimiHD\CopStories (1_10) - Bahöh.mkv" in ln and
                            r"tv\KrimiHD\CopStories" in ln for ln in lines))
    def test_apply_records_undo_and_undo_restores(self):
        self._write(r"transcoded\HD720\Tierärztin Dr. Mertens (S05_E08) - Die Realistin.mkv")
        self._write(r"transcoded\HD720\Tierärztin Dr. Mertens (S05_E08) - Die Realistin.txt")
        plan_path = os.path.join(self.media, "moveplan.txt")
        undo_path = os.path.join(self.media, "undo.txt")
        run_transfer(self.cfg, self.lines.append, plan_path, set(self.cfg.genres))
        apply_summary = apply_plan(self.cfg, self.lines.append, plan_path,
                                   set(self.cfg.genres), undo_path=undo_path)
        self.assertEqual(apply_summary["moved"], 2)
        # undo.txt records the applied set: <current-video>|<original-dir>
        undo_lines = [ln for ln in open(undo_path, encoding="utf-8") if "|" in ln and not ln.startswith("#")]
        self.assertEqual(len(undo_lines), 1)
        self.assertIn("Tierärztin Dr. Mertens", undo_lines[0])
        self.assertIn(r"transcoded\HD720", undo_lines[0])

        # --undo: apply_plan on the undo file restores the files
        undo_summary = apply_plan(self.cfg, self.lines.append, undo_path, set(self.cfg.genres))
        self.assertEqual(undo_summary["moved"], 2)
        self.assertTrue(self._exists(r"transcoded\HD720\Tierärztin Dr. Mertens (S05_E08) - Die Realistin.mkv"))
        self.assertFalse(self._exists(r"tv\SerienHD\Tierärztin Dr. Mertens\Tierärztin Dr. Mertens (S05_E08) - Die Realistin.mkv"))

    def test_split_plans_after_dry_run(self):
        # fixture moveplan.txt with one line per bucket, then split
        lines = [
            rf"{self.hd}\Terra Xplore - X.mkv|{self.media}\tv\DokHD\DokHD5",
            rf"{self.hd}\Mertens (1_1) - X.mkv|{self.media}\tv\SerienHD\Tierärztin Dr. Mertens",
            rf"{self.hd}\SOKO X - Fall.mkv|{self.media}\tv\KrimiHD\SOKO",
            rf"{self.hd}\ABBA - Live.mkv|{self.media}\tv\MusikvideosHD",
            rf"{self.media}\tv\SerienHD\11er Haus (3_5) - X.mkv|{self.media}\tv\SerienHD\11er Haus",
            rf"{self.media}\tv\KrimiHD\Der Alte - X.mkv|{self.media}\tv\KrimiHD\Der Alte",
        ]
        plan_path = os.path.join(self.media, "moveplan.txt")
        with open(plan_path, "w", encoding="utf-8") as fh:
            fh.write("# header\n")
            fh.writelines(l + "\n" for l in lines)

        from avior_dedup.move_transcoded.transfer import write_split_plans
        write_split_plans(self.cfg, plan_path, self.lines.append)

        def bucket_lines(name):
            p = os.path.join(self.media, name)
            self.assertTrue(os.path.isfile(p), name)
            return [ln for ln in open(p, encoding="utf-8") if "|" in ln and not ln.startswith("#")]

        self.assertEqual(len(bucket_lines("moveplan_dok.txt")), 1)
        self.assertIn("Terra Xplore", bucket_lines("moveplan_dok.txt")[0])
        self.assertEqual(len(bucket_lines("moveplan_serie.txt")), 1)
        self.assertIn("Mertens", bucket_lines("moveplan_serie.txt")[0])
        self.assertEqual(len(bucket_lines("moveplan_krimi.txt")), 1)
        self.assertIn("SOKO X", bucket_lines("moveplan_krimi.txt")[0])
        self.assertEqual(len(bucket_lines("moveplan_musikvideos.txt")), 1)
        self.assertIn("ABBA", bucket_lines("moveplan_musikvideos.txt")[0])
        self.assertEqual(len(bucket_lines("moveplan_org_serie.txt")), 1)
        self.assertIn("11er Haus (3_5)", bucket_lines("moveplan_org_serie.txt")[0])
        self.assertEqual(len(bucket_lines("moveplan_org_krimi.txt")), 1)
        self.assertIn("Der Alte", bucket_lines("moveplan_org_krimi.txt")[0])
        self.assertTrue(any("PLAN SPLIT" in ln for ln in self.lines))

    def test_excluded_marker_file_logs_warning(self):
        # KlassiXS (title rule -> filme) is an explicit exclusion; the marker
        # in the filename must surface a WARNING that only an explicit rule
        # may exclude an episode file.
        self._write(r"transcoded\HD720\KlassiXS - Die großen Dramen in jungen Kurzfilmen (1_5) - Ewigkeit in einem Traum.mkv")
        self._write(r"transcoded\HD720\KlassiXS - Die großen Dramen in jungen Kurzfilmen (1_5) - Ewigkeit in einem Traum.txt",
                    "Title=KlassiXS - Die großen Dramen in jungen Kurzfilmen\n")
        plan_path = os.path.join(self.media, "moveplan.txt")
        summary = run_transfer(self.cfg, self.lines.append, plan_path, set(self.cfg.genres))
        self.assertEqual(summary["excluded"], 1)
        self.assertTrue(any("WARNING: episode marker present" in ln for ln in self.lines))

    def test_apply_without_plan_errors(self):
        plan_path = os.path.join(self.media, "moveplan.txt")
        if os.path.exists(plan_path):
            os.remove(plan_path)
        summary = apply_plan(self.cfg, self.lines.append, plan_path, set(self.cfg.genres))
        self.assertEqual(summary["errors"], 1)

    def test_multiple_sources_continue_on_error(self):
        # dead source FIRST: exercises continue-past-failure; unknown-key guard
        self._write(r"transcoded\HD720\Terra Xplore - Fantasiewelten Gut für die Psyche.mkv")
        self.cfg.active_sources = ["does_not_exist", "hd720"]
        plan_path = os.path.join(self.media, "moveplan.txt")
        summary = run_transfer(self.cfg, self.lines.append, plan_path, set(self.cfg.genres))
        self.assertEqual(summary["errors"], 1)
        self.assertEqual(summary["planned"], 1)
        with open(plan_path, encoding="utf-8") as fh:
            lines = [ln for ln in fh if "|" in ln and not ln.startswith("#")]
        self.assertEqual(len(lines), 1)
        self.assertIn("Terra Xplore", lines[0])
        self.assertTrue(any("TRANSFER ERROR" in ln for ln in self.lines))
    def test_pool_presence_routes_docu_series_to_dok(self):
        # marker series 'Die Ernährungs-Docs' has no dir and no docu keyword;
        # the pool index finds it predominantly in DokHD -> flat DokHD batch.
        self._write(r"tv\DokHD\DokHD5\Die Ernährungs-Docs (63) - Endometriose.mkv")
        self._write(r"tv\DokHD\DokHD5\Die Ernährungs-Docs (65) - PCOS.mkv")
        self._write(r"tv\DokHD\DokHD5\Die Ernährungs-Docs (67) - Schilddrüse.mkv")
        self._write(r"transcoded\HD720\Die Ernährungs-Docs (63) - Endometriose, Morbus Crohn, Akne _ Schuppenflechte.mkv")
        plan_path = os.path.join(self.media, "moveplan.txt")
        summary = run_transfer(self.cfg, self.lines.append, plan_path, set(self.cfg.genres))
        self.assertEqual(summary["planned"], 1)
        lines = [ln for ln in open(plan_path, encoding="utf-8") if "|" in ln and not ln.startswith("#")]
        self.assertEqual(len(lines), 1)
        self.assertIn("DokHD", lines[0])
        self.assertTrue(any("POOL INDEX" in ln for ln in self.lines))

    def test_organize_plans_and_apply_groups(self):
        self._write(r"tv\SerienHD\11er Haus (4_5) - 1991 - 1995 Funkschatten.mkv")
        self._write(r"tv\SerienHD\11er Haus (4_5) - 1991 - 1995 Funkschatten.txt")
        self._write(r"tv\SerienHD\2 Guns.mkv")
        self._write(r"tv\SerienHD\2 Guns.txt")
        plan_path = os.path.join(self.media, "moveplan.txt")
        summary = run_organize(self.cfg, self.lines.append, plan_path, set(self.cfg.genres))
        self.assertEqual(summary["planned"], 1)
        self.assertEqual(summary["left"], 1)
        self.assertEqual(summary["by_genre"], {"serien": 1})
        apply_summary = apply_plan(self.cfg, self.lines.append, plan_path, set(self.cfg.genres))
        self.assertEqual(apply_summary["moved"], 2)  # mkv + txt
        self.assertTrue(self._exists(r"tv\SerienHD\11er Haus\11er Haus (4_5) - 1991 - 1995 Funkschatten.mkv"))
        self.assertTrue(self._exists(r"tv\SerienHD\2 Guns.mkv"))

    def test_transfer_scope_serien_leaves_other_genres(self):
        self._write(r"transcoded\HD720\Tierärztin Dr. Mertens (S05_E08) - Die Realistin.mkv")
        self._write(r"transcoded\HD720\Tierärztin Dr. Mertens (S05_E08) - Die Realistin.txt")
        self._write(r"transcoded\HD720\Terra Xplore - Fantasiewelten Gut für die Psyche.mkv")
        plan_path = os.path.join(self.media, "moveplan.txt")
        summary = run_transfer(self.cfg, self.lines.append, plan_path, {"serien"})
        self.assertEqual(summary["out_of_scope"], 1)  # Terra Xplore (dok)
        lines = [ln for ln in open(plan_path, encoding="utf-8") if "|" in ln and not ln.startswith("#")]
        self.assertEqual(len(lines), 1)
        self.assertIn("Tierärztin Dr. Mertens", lines[0])

    def test_transfer_scope_dok_plans_only_docus(self):
        self._write(r"transcoded\HD720\Nemophelia.mkv")
        self._write(r"transcoded\HD720\Nemophelia.txt", "Info=Spielfilm Deutschland 2019\n")
        self._write(r"transcoded\HD720\Terra Xplore - Fantasiewelten Gut für die Psyche.mkv")
        plan_path = os.path.join(self.media, "moveplan.txt")
        summary = run_transfer(self.cfg, self.lines.append, plan_path, {"dok"})
        self.assertEqual(summary["excluded"], 1)  # Nemophelia (filme) — never moved
        self.assertEqual(summary["out_of_scope"], 0)
        lines = [ln for ln in open(plan_path, encoding="utf-8") if "|" in ln and not ln.startswith("#")]
        self.assertEqual(len(lines), 1)
        self.assertIn("Terra Xplore", lines[0])
        self.assertTrue(self._exists(r"transcoded\HD720\Nemophelia.mkv"))

    def test_title_rule_routes_docu_episode_flat(self):
        self._write(r"transcoded\HD720\Mit offenen Karten (3_7) - Der Klimawandel.mkv")
        self._write(r"transcoded\HD720\Mit offenen Karten (3_7) - Der Klimawandel.txt",
                    "Title=Mit offenen Karten (3_7) - Der Klimawandel\n")
        plan_path = os.path.join(self.media, "moveplan.txt")
        summary = run_transfer(self.cfg, self.lines.append, plan_path, set(self.cfg.genres))
        self.assertEqual(summary["planned"], 1)
        lines = [ln for ln in open(plan_path, encoding="utf-8") if "|" in ln and not ln.startswith("#")]
        self.assertEqual(len(lines), 1)
        self.assertIn("DokHD", lines[0])

    def test_apply_scope_filters_by_destination(self):
        self._write(r"transcoded\HD720\Tierärztin Dr. Mertens (S05_E08) - Die Realistin.mkv")
        self._write(r"transcoded\HD720\Tierärztin Dr. Mertens (S05_E08) - Die Realistin.txt")
        self._write(r"transcoded\HD720\Terra Xplore - Fantasiewelten Gut für die Psyche.mkv")
        plan_path = os.path.join(self.media, "moveplan.txt")
        # transfer plans both genres; apply then filters by destination root
        run_transfer(self.cfg, self.lines.append, plan_path, set(self.cfg.genres))
        summary = apply_plan(self.cfg, self.lines.append, plan_path, {"serien"})
        self.assertEqual(summary["moved"], 2)  # Mertens mkv+txt
        self.assertEqual(summary["out_of_scope"], 1)  # Terra Xplore line (one plan line per set)
        self.assertTrue(self._exists(r"tv\SerienHD\Tierärztin Dr. Mertens\Tierärztin Dr. Mertens (S05_E08) - Die Realistin.mkv"))
        self.assertTrue(self._exists(r"transcoded\HD720\Terra Xplore - Fantasiewelten Gut für die Psyche.mkv"))

    def test_apply_scope_keeps_out_of_scope_plan_lines_for_later(self):
        self._write(r"transcoded\HD720\Tierärztin Dr. Mertens (S05_E08) - Die Realistin.mkv")
        self._write(r"transcoded\HD720\Tierärztin Dr. Mertens (S05_E08) - Die Realistin.txt")
        self._write(r"transcoded\HD720\Terra Xplore - Fantasiewelten Gut für die Psyche.mkv")
        plan_path = os.path.join(self.media, "moveplan.txt")
        run_transfer(self.cfg, self.lines.append, plan_path, set(self.cfg.genres))

        # scoped apply: serien only — Mertens moves, the dok line (Terra Xplore)
        # stays in the rewritten plan instead of being consumed.
        summary = apply_plan(self.cfg, self.lines.append, plan_path, {"serien"})
        self.assertEqual(summary["moved"], 2)  # Mertens mkv+txt
        self.assertEqual(summary["out_of_scope"], 1)
        self.assertTrue(self._exists(r"tv\SerienHD\Tierärztin Dr. Mertens\Tierärztin Dr. Mertens (S05_E08) - Die Realistin.mkv"))
        self.assertTrue(self._exists(r"transcoded\HD720\Terra Xplore - Fantasiewelten Gut für die Psyche.mkv"))
        with open(plan_path, encoding="utf-8") as fh:
            remaining = [ln for ln in fh if "|" in ln and not ln.startswith("#")]
        self.assertEqual(len(remaining), 1)
        self.assertIn("Terra Xplore", remaining[0])

        # follow-up full-scope apply consumes the surviving line
        summary2 = apply_plan(self.cfg, self.lines.append, plan_path, set(self.cfg.genres))
        self.assertEqual(summary2["moved"], 1)  # Terra Xplore mkv
        self.assertTrue(self._exists(r"tv\DokHD\Terra Xplore - Fantasiewelten Gut für die Psyche.mkv"))
        with open(plan_path, encoding="utf-8") as fh:
            remaining = [ln for ln in fh if "|" in ln and not ln.startswith("#")]
        self.assertEqual(remaining, [])

        # header-only plan -> INFO, not an error
        summary3 = apply_plan(self.cfg, self.lines.append, plan_path, set(self.cfg.genres))
        self.assertEqual(summary3["errors"], 0)
        self.assertTrue(any("APPLY INFO: no pending moves in plan" in ln for ln in self.lines))


class TestApplyPlanAtomicity(unittest.TestCase):
    """apply_plan must record undo before consuming the plan, atomically."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.media = os.path.join(self.tmp.name, "media")
        self.hd = os.path.join(self.media, "transcoded", "HD720")
        os.makedirs(self.hd)
        self.tv = os.path.join(self.media, "tv")
        os.makedirs(os.path.join(self.tv, "SerienHD"))
        self.cfg = Config(media_root=self.media)
        self.lines: list[str] = []
        self.plan_path = os.path.join(self.media, "moveplan.txt")
        self.undo_path = os.path.join(self.media, "undo.txt")

    def _write_plan(self, *videos: str) -> str:
        dst = os.path.join(self.tv, "SerienHD", "Serie")
        lines = [f"{os.path.join(self.hd, v)}|{dst}" for v in videos]
        with open(self.plan_path, "w", encoding="utf-8") as fh:
            fh.write(PLAN_HEADER)
            fh.writelines(line + "\n" for line in lines)
        for video in videos:
            open(os.path.join(self.hd, video), "w").close()
        with open(self.plan_path, encoding="utf-8") as fh:
            return fh.read()

    def _leftover_temp_files(self) -> list[str]:
        return [n for n in os.listdir(self.media) if n.startswith(".tmp-")]

    def test_undo_is_written_and_archived_before_the_plan_reset(self):
        plan_text = self._write_plan("A.mkv", "B.mkv")
        Path(self.undo_path).write_text("# old undo log\nold.mkv|olddir\n",
                                        encoding="utf-8")
        summary = apply_plan(self.cfg, self.lines.append, self.plan_path,
                             set(self.cfg.genres), undo_path=self.undo_path)
        self.assertEqual(summary["moved"], 2)
        self.assertEqual(summary["errors"], 0)
        # the previous undo log was archived
        self.assertTrue(os.path.isfile(os.path.join(self.media, "undo_001.txt")))
        # the new undo log records both applied sets (latest first)
        undo_lines = [ln for ln in open(self.undo_path, encoding="utf-8")
                      if "|" in ln and not ln.startswith("#")]
        self.assertEqual(len(undo_lines), 2)
        self.assertIn("B.mkv", undo_lines[0])
        self.assertIn("A.mkv", undo_lines[1])
        # the plan is consumed afterwards
        with open(self.plan_path, encoding="utf-8") as fh:
            remaining = [ln for ln in fh if "|" in ln and not ln.startswith("#")]
        self.assertEqual(remaining, [])
        self.assertEqual(self._leftover_temp_files(), [])

    def test_crash_after_some_moves_leaves_plan_and_undo_consistent(self):
        plan_text = self._write_plan("A.mkv", "B.mkv")
        Path(self.undo_path).write_text("# old undo log\nold.mkv|olddir\n",
                                        encoding="utf-8")
        real_move_set = transfer_module.move_set
        calls = {"n": 0}

        def crash_on_second_set(video_path, dst_dir, dry_run, log, **kwargs):
            calls["n"] += 1
            if calls["n"] == 2:
                raise RuntimeError("simulated crash mid-run")
            return real_move_set(video_path, dst_dir, dry_run, log, **kwargs)

        with patch("avior_dedup.move_transcoded.transfer.move_set",
                   side_effect=crash_on_second_set):
            with self.assertRaises(RuntimeError):
                apply_plan(self.cfg, self.lines.append, self.plan_path,
                           set(self.cfg.genres), undo_path=self.undo_path)
        # the first set moved; the plan was NOT consumed and the old undo
        # log was neither overwritten nor archived — a retry sees the plan
        # intact and the old undo record still valid
        self.assertTrue(os.path.isfile(os.path.join(self.tv, "SerienHD", "Serie", "A.mkv")))
        with open(self.plan_path, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), plan_text)
        self.assertEqual(
            Path(self.undo_path).read_text(encoding="utf-8"),
            "# old undo log\nold.mkv|olddir\n",
        )
        self.assertFalse(os.path.exists(os.path.join(self.media, "undo_001.txt")))
        self.assertEqual(self._leftover_temp_files(), [])

    def test_plan_reset_failure_leaves_the_original_plan_intact(self):
        self._write_plan("A.mkv", "B.mkv")
        real_replace = os.replace

        def replace_fails_for_plan(src, dst):
            if os.path.basename(dst) == "moveplan.txt":
                raise OSError("simulated replace failure")
            return real_replace(src, dst)

        with patch("avior_dedup.move_transcoded.transfer.os.replace",
                   side_effect=replace_fails_for_plan):
            summary = apply_plan(self.cfg, self.lines.append, self.plan_path,
                                 set(self.cfg.genres), undo_path=self.undo_path)
        # the undo log was written first, so the moves are restorable
        undo_lines = [ln for ln in open(self.undo_path, encoding="utf-8")
                      if "|" in ln and not ln.startswith("#")]
        self.assertEqual(len(undo_lines), 2)
        # the failed plan reset is reported and the plan file stays valid
        self.assertGreaterEqual(summary["errors"], 1)
        self.assertTrue(any("APPLY ERROR: cannot reset plan file" in ln
                            for ln in self.lines), self.lines)
        with open(self.plan_path, encoding="utf-8") as fh:
            kept = [ln for ln in fh if "|" in ln and not ln.startswith("#")]
        self.assertEqual(len(kept), 2)
        self.assertEqual(self._leftover_temp_files(), [])


if __name__ == "__main__":
    unittest.main()
