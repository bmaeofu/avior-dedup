from __future__ import annotations

import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from avior_dedup.move_transcoded import reclassify
from avior_dedup.move_transcoded.config import Config


class ApplyApprovalTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.state = self.root / "state"
        self.state.mkdir()
        self.cfg = replace(
            Config(),
            media_root=str(self.root),
            organize_dirs=["KrimiHD", "SerienHD", "DokHD"],
        )
        self.source_dir = self.root / "tv" / "KrimiHD" / "Der Fall"
        self.source_dir.mkdir(parents=True)
        (self.source_dir / "film.mkv").write_text("video", encoding="utf-8")
        (self.source_dir / "film.txt").write_text("Title=Film", encoding="utf-8")
        (self.root / "tv" / "SerienHD").mkdir()
        self.row = {
            "id": "abc123",
            "directory": "KrimiHD/Der Fall",
            "current_root": "KrimiHD",
            "proposed_target": "SerienHD",
            "llm_genre": "serien",
            "reason": "Ermittlerserie laut EPG",
            "evidence": "Info=Krimiserie",
            "category": "correction",
            "scope": "directory",
            "source_path": str(self.source_dir),
        }
        self.report = {
            "generated": "2026-12-19T12:00:00",
            "roots": ["KrimiHD", "SerienHD", "DokHD"],
            "model": "test",
            "counts": {"corrections": 1},
            "rows": [self.row],
        }
        with open(self.state / reclassify.REPORT_FILE, "w", encoding="utf-8") as fh:
            json.dump(self.report, fh)
        self.lines: list[str] = []
        self.log = self.lines.append

    def approve(self, row: dict | None = None) -> None:
        reclassify.save_approval(self.state, {"rows": [{"id": (row or self.row)["id"]}]})

    def test_unknown_approval_id_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            reclassify.save_approval(self.state, {"rows": [{"id": "unknown"}]})

    def test_dry_run_does_not_move(self) -> None:
        self.approve()
        plan = reclassify.build_approved_plan(self.cfg, self.state, self.log)
        summary = reclassify.apply_approved_plan(self.cfg, self.state, self.log, apply=False)
        self.assertEqual(summary["planned"], 1)
        self.assertTrue(self.source_dir.exists())
        self.assertTrue(any(line.startswith("WOULD RECLASSIFY:") for line in self.lines))
        self.assertTrue(Path(plan).exists())

    def test_apply_moves_directory_with_siblings_and_undo_restores_it(self) -> None:
        self.approve()
        reclassify.build_approved_plan(self.cfg, self.state, self.log)
        summary = reclassify.apply_approved_plan(self.cfg, self.state, self.log, apply=True)
        target = self.root / "tv" / "SerienHD" / "Der Fall"
        self.assertEqual(summary["moved"], 1)
        self.assertFalse(self.source_dir.exists())
        self.assertTrue((target / "film.mkv").exists())
        self.assertTrue((target / "film.txt").exists())
        self.assertTrue(any("RECLASSIFY MOVED DIR" in line for line in self.lines))

        self.lines.clear()
        restored = reclassify.undo_approved_plan(self.state, self.log)
        self.assertEqual(restored["restored"], 1)
        self.assertTrue(self.source_dir.exists())
        self.assertTrue((self.source_dir / "film.txt").exists())
        self.assertFalse(target.exists())

    def test_existing_target_directory_merges_different_episodes(self) -> None:
        target = self.root / "tv" / "SerienHD" / "Der Fall"
        target.mkdir()
        (target / "other.mkv").write_text("other", encoding="utf-8")
        (target / "other.txt").write_text("Title=Other", encoding="utf-8")
        (self.source_dir / "ep2.mkv").write_text("video2", encoding="utf-8")
        (self.source_dir / "ep2.txt").write_text("Title=Ep2", encoding="utf-8")
        self.approve()
        reclassify.build_approved_plan(self.cfg, self.state, self.log)
        summary = reclassify.apply_approved_plan(
            self.cfg, self.state, self.log, apply=True)
        self.assertEqual(summary["sets_ok"], 1)
        self.assertEqual(summary["conflicts"], 0)
        for name in ("other.mkv", "film.mkv", "film.txt", "ep2.mkv", "ep2.txt"):
            self.assertTrue((target / name).exists(), name)
        self.assertTrue(any("RECLASSIFY MERGED DIR" in line for line in self.lines))

        self.lines.clear()
        restored = reclassify.undo_approved_plan(self.state, self.log)
        self.assertEqual(restored["restored"], 2)
        for name in ("film.mkv", "film.txt", "ep2.mkv", "ep2.txt"):
            self.assertTrue((self.source_dir / name).exists(), name)
        self.assertTrue((target / "other.mkv").exists())
        self.assertFalse((target / "film.mkv").exists())
        self.assertFalse((target / "ep2.mkv").exists())

    def test_conflicting_episode_in_existing_target_rolls_back_whole_directory(self) -> None:
        target = self.root / "tv" / "SerienHD" / "Der Fall"
        target.mkdir()
        (target / "other.mkv").write_text("other", encoding="utf-8")
        (target / "film.mkv").write_text("existing", encoding="utf-8")
        (self.source_dir / "ep2.mkv").write_text("video2", encoding="utf-8")
        (self.source_dir / "ep2.txt").write_text("Title=Ep2", encoding="utf-8")
        self.approve()
        reclassify.build_approved_plan(self.cfg, self.state, self.log)
        summary = reclassify.apply_approved_plan(
            self.cfg, self.state, self.log, apply=True)
        self.assertEqual(summary["sets_failed"], 1)
        self.assertEqual(summary["files_moved"], 0)
        self.assertTrue((self.source_dir / "film.mkv").exists())
        self.assertTrue((self.source_dir / "ep2.mkv").exists())
        self.assertFalse((target / "ep2.mkv").exists())
        self.assertEqual((target / "film.mkv").read_text(encoding="utf-8"), "existing")
        self.assertTrue(any("RECLASSIFY SET ROLLBACK" in line for line in self.lines))

    def test_conflict_leaves_source_untouched(self) -> None:
        target = self.root / "tv" / "SerienHD" / "Der Fall"
        target.mkdir()
        (target / "film.mkv").write_text("other", encoding="utf-8")
        self.approve()
        reclassify.build_approved_plan(self.cfg, self.state, self.log)
        summary = reclassify.apply_approved_plan(self.cfg, self.state, self.log, apply=True)
        self.assertEqual(summary["conflicts"], 1)
        self.assertEqual(summary["moved"], 0)
        self.assertTrue(self.source_dir.exists())

    def test_source_outside_media_root_is_never_planned(self) -> None:
        outside = self.tmp.name + "_outside"
        Path(outside).mkdir()
        row = dict(self.row, id="outside", source_path=outside)
        with open(self.state / reclassify.REPORT_FILE, "w", encoding="utf-8") as fh:
            json.dump(dict(self.report, rows=[row]), fh)
        self.approve(row)
        reclassify.build_approved_plan(self.cfg, self.state, self.log)
        summary = reclassify.apply_approved_plan(self.cfg, self.state, self.log, apply=True)
        self.assertEqual(summary["planned"], 0)
        self.assertTrue(Path(outside).exists())
        self.assertTrue(any("outside media root" in line for line in self.lines))

    def _file_row(self) -> dict:
        return dict(
            self.row,
            id="file123",
            scope="file",
            directory="KrimiHD/Der Fall/film",
            source_path=str(self.source_dir / "film.mkv"),
        )

    def test_file_set_moves_all_siblings_and_writes_run_error_log(self) -> None:
        row = self._file_row()
        with open(self.state / reclassify.REPORT_FILE, "w", encoding="utf-8") as fh:
            json.dump(dict(self.report, rows=[row]), fh)
        self.approve(row)
        reclassify.build_approved_plan(self.cfg, self.state, self.log)
        summary = reclassify.apply_approved_plan(
            self.cfg, self.state, self.log, apply=True, run_id="4711")
        target = self.root / "tv" / "SerienHD" / "Der Fall"
        self.assertEqual(summary["moved"], 1)
        self.assertEqual(summary["files_moved"], 2)
        self.assertTrue((target / "film.mkv").exists())
        self.assertTrue((target / "film.txt").exists())
        log_path = Path(summary["error_log"])
        self.assertTrue(log_path.exists())
        log_text = log_path.read_text(encoding="utf-8")
        self.assertIn("run_id=4711", log_text)
        self.assertIn("datetime=", log_text)
        self.assertIn("files_moved=2", log_text)

        self.lines.clear()
        restored = reclassify.undo_approved_plan(self.state, self.log)
        self.assertEqual(restored["restored"], 1)
        self.assertTrue((self.source_dir / "film.mkv").exists())
        self.assertTrue((self.source_dir / "film.txt").exists())

    def test_conflicting_sibling_is_logged_with_retry_line_and_nothing_moves(self) -> None:
        target = self.root / "tv" / "SerienHD" / "Der Fall"
        target.mkdir()
        (target / "film.txt").write_text("occupied", encoding="utf-8")
        row = self._file_row()
        with open(self.state / reclassify.REPORT_FILE, "w", encoding="utf-8") as fh:
            json.dump(dict(self.report, rows=[row]), fh)
        self.approve(row)
        reclassify.build_approved_plan(self.cfg, self.state, self.log)
        summary = reclassify.apply_approved_plan(
            self.cfg, self.state, self.log, apply=True, run_id="4712")
        self.assertEqual(summary["moved"], 0)
        self.assertEqual(summary["sets_failed"], 1)
        self.assertEqual(summary["conflicts"], 1)
        self.assertTrue((self.source_dir / "film.mkv").exists())
        text = Path(summary["error_log"]).read_text(encoding="utf-8")
        self.assertIn("run_id=4712", text)
        self.assertIn(f"retry={self.source_dir / 'film.mkv'}|{target}", text)

        (target / "film.txt").unlink()
        self.lines.clear()
        retry = reclassify.apply_retry_plan(
            self.cfg, self.state, self.log, run_id="4712", apply=True)
        self.assertEqual(retry["moved"], 1)
        self.assertTrue((target / "film.mkv").exists())
        self.assertTrue((target / "film.txt").exists())

    def test_stale_approval_is_rejected(self) -> None:
        self.approve()
        with open(self.state / reclassify.REPORT_FILE, "w", encoding="utf-8") as fh:
            json.dump(dict(self.report, generated="2026-12-19T13:00:00"), fh)
        with self.assertRaises(ValueError):
            reclassify.build_approved_plan(self.cfg, self.state, self.log)


if __name__ == "__main__":
    unittest.main()
