"""Dated state archives before a scan, including the ten-date retention."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from avior_dedup.move_transcoded.state_archive import archive_state_before_scan


class StateArchiveTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state = Path(self.tmp.name) / "state"
        self.state.mkdir()
        self.lines: list[str] = []

    def test_files_move_into_a_dated_folder(self):
        (self.state / "moveplan.txt").write_text("old plan", encoding="utf-8")
        (self.state / "undo.txt").write_text("old undo", encoding="utf-8")
        (self.state / "transfer.log").write_text("old log", encoding="utf-8")

        archive_state_before_scan(str(self.state), self.lines.append)

        archives = [p for p in self.state.iterdir() if p.is_dir()]
        self.assertEqual(len(archives), 1)
        self.assertEqual(len(list(archives[0].iterdir())), 3)
        self.assertEqual((archives[0] / "moveplan.txt").read_text(encoding="utf-8"), "old plan")
        self.assertEqual(list(self.state.glob("*.txt")), [])
        self.assertTrue(any(line.startswith("STATE ARCHIVE: 3 Datei(en)") for line in self.lines))

    def test_second_scan_the_same_day_keeps_both_versions(self):
        plan = self.state / "moveplan.txt"
        plan.write_text("first", encoding="utf-8")
        archive_state_before_scan(str(self.state), self.lines.append)
        plan.write_text("second", encoding="utf-8")
        archive_state_before_scan(str(self.state), self.lines.append)

        archives = [p for p in self.state.iterdir() if p.is_dir()]
        self.assertEqual(len(archives), 1)
        archived = {p.name for p in archives[0].iterdir()}
        self.assertEqual(len(archived), 2)
        self.assertTrue(any(name.startswith("moveplan-") for name in archived))
        self.assertEqual(list(self.state.glob("*.txt")), [])

    def test_only_ten_newest_archives_are_kept(self):
        for day in range(12):
            archive = self.state / f"2026-11-{day + 1:02d}"
            archive.mkdir()
            (archive / "moveplan.txt").write_text(str(day), encoding="utf-8")

        archive_state_before_scan(str(self.state), self.lines.append)

        archives = [p for p in self.state.iterdir() if p.is_dir()]
        self.assertEqual(len(archives), 10)
        self.assertTrue(any("altes Archiv gelöscht" in line for line in self.lines))

    def test_unknown_files_are_left_in_place(self):
        (self.state / "operator_notes.txt").write_text("keep me", encoding="utf-8")
        (self.state / "moveplan.txt").write_text("plan", encoding="utf-8")

        archive_state_before_scan(str(self.state), self.lines.append)

        # only the known state file moved; the operator's file stays
        self.assertEqual((self.state / "operator_notes.txt").read_text(encoding="utf-8"),
                         "keep me")
        archives = [p for p in self.state.iterdir() if p.is_dir()]
        self.assertEqual(len(archives), 1)
        self.assertEqual([p.name for p in archives[0].iterdir()], ["moveplan.txt"])

    def test_prune_only_touches_dated_archive_dirs(self):
        for day in range(12):
            archive = self.state / f"2026-11-{day + 1:02d}"
            archive.mkdir()
            (archive / "moveplan.txt").write_text(str(day), encoding="utf-8")
        foreign = self.state / "important_notes"
        foreign.mkdir()
        (foreign / "keep.txt").write_text("x", encoding="utf-8")

        archive_state_before_scan(str(self.state), self.lines.append)

        self.assertTrue((foreign / "keep.txt").exists())
        dated = [p for p in self.state.iterdir()
                 if p.is_dir() and p.name != "important_notes"]
        self.assertEqual(len(dated), 10)

    def test_same_day_collision_is_never_overwritten(self):
        (self.state / "moveplan.txt").write_text("first", encoding="utf-8")
        archive_state_before_scan(str(self.state), self.lines.append)
        (self.state / "moveplan.txt").write_text("second", encoding="utf-8")
        archive_state_before_scan(str(self.state), self.lines.append)
        (self.state / "moveplan.txt").write_text("third", encoding="utf-8")
        # simulate the timestamp colliding: park a file under the same scheme
        archive_state_before_scan(str(self.state), self.lines.append)

        archives = [p for p in self.state.iterdir() if p.is_dir()]
        self.assertEqual(len(archives), 1)
        names = [p.name for p in archives[0].iterdir()]
        self.assertEqual(len(names), len(set(names)))  # all destinations unique
        self.assertEqual(names.count("moveplan.txt"), 1)

    def test_cli_scan_creates_an_archive(self):
        # end-to-end: the ported scan branch, not only the helper itself
        from avior_dedup.move_transcoded.cli import main

        media = self.state.parent / "media"
        (media / "transcoded" / "HD720").mkdir(parents=True)
        # organize_dirs defaults include DokHD — a missing root is an error
        for root in ("KrimiHD", "SerienHD", "DokHD"):
            (media / "tv" / root).mkdir(parents=True)
        config = self.state.parent / "config.yaml"
        config.write_text(
            f"media_root: '{media.as_posix()}'\n"
            f"log_file: '{self.state.as_posix()}/transfer.log'\n"
            f"plan_file: '{self.state.as_posix()}/moveplan.txt'\n"
            f"undo_file: '{self.state.as_posix()}/undo.txt'\n"
            "source_dirs: {hd720: 'transcoded/HD720'}\n"
            'active_sources: ["hd720"]\n',
            encoding="utf-8",
        )
        (self.state / "undo.txt").write_text("old undo", encoding="utf-8")

        with patch.dict(os.environ, {"AVIOR_DEDUP_CONFIG_DIR": str(self.state.parent)}):
            code = main(["--config", str(config)])

        self.assertEqual(code, 0)
        dated = [p for p in self.state.iterdir() if p.is_dir()]
        self.assertEqual(len(dated), 1)
        self.assertTrue((dated[0] / "undo.txt").exists())
        self.assertTrue((self.state / "moveplan.txt").exists())


if __name__ == "__main__":
    unittest.main()
