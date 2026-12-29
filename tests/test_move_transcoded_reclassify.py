from __future__ import annotations

import csv
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from avior_dedup.move_transcoded import llm_genre, reclassify
from avior_dedup.move_transcoded.config import Config
from movie_metadata import llm_chat
from movie_metadata.llm_chat import Settings
from avior_dedup.move_transcoded.llm_genre import Verdict
from avior_dedup.move_transcoded.series import normalize_name


def make_config(root: Path) -> Config:
    cfg = Config()
    return replace(
        cfg,
        media_root=str(root),
        organize_dirs=["KrimiHD", "SerienHD", "DokHD"],
        log_file=str(root / "state" / "transfer.log"),
        plan_file=str(root / "state" / "moveplan.txt"),
        undo_file=str(root / "state" / "undo.txt"),
        source_dirs={"hd720": "transcoded/HD720"},
        active_sources=["hd720"],
    )


def write_recording(directory: Path, name: str, epg: str = "") -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    base = directory / name
    base.with_suffix(".mkv").write_text("video", encoding="utf-8")
    if epg:
        base.with_suffix(".txt").write_text(epg, encoding="utf-8")
    return base


def suggester_for(mapping: dict[str, str]):
    def suggest(items, cfg, allowed, log, settings, stats):
        return {
            normalize_name(stem): Verdict(mapping.get(normalize_name(stem), "dok"), "Testgrund")
            for stem, _, _ in items
        }
    return suggest


class ReclassifyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.cfg = make_config(self.root)
        self.lines: list[str] = []
        self.log = self.lines.append
        self.state = self.root / "state"
        self.state.mkdir()

    def audit(self, mapping: dict[str, str], stats: dict[str, int] | None = None,
              only: list[str] | None = None):
        def suggest(items, cfg, allowed, log, settings, counters):
            if stats:
                counters.update(stats)
            return suggester_for(mapping)(items, cfg, allowed, log, settings, counters)

        return reclassify.run_audit(
            self.cfg, self.log,
            settings=Settings(api="openai", base_url="https://example.test/v1", model="m"),
            suggester=suggest, media_root=str(self.root), report_dir=self.state,
            only=only,
        )

    def test_scans_genre_roots_below_media_root_tv(self) -> None:
        write_recording(self.root / "tv" / "KrimiHD" / "SOKO", "Folge 1",
                        "Info=Krimiserie 2020")
        summary = self.audit({normalize_name("KrimiHD/SOKO/Folge 1"): "dok"})
        self.assertEqual(summary["scanned"], 1)
        with open(self.state / "reclassify_report.json", encoding="utf-8") as fh:
            report = json.load(fh)
        self.assertEqual(report["rows"][0]["directory"], "KrimiHD/SOKO")

    def test_strict_krimi_in_serien_root_is_a_correction(self) -> None:
        base = write_recording(
            self.root / "tv" / "SerienHD" / "SOKO", "SOKO - Folge 1",
            "Title=SOKO Leipzig\nInfo=Krimiserie Deutschland 2020\n"
            "Description=Die Ermittler klären einen Mord.",
        )
        summary = self.audit({normalize_name("SerienHD/SOKO/SOKO - Folge 1"): "krimi"})
        with open(self.state / "reclassify_report.csv", encoding="utf-8") as fh:
            rows = list(csv.DictReader(fh))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["llm_genre"], "krimi")
        self.assertEqual(rows[0]["proposed_target"], "KrimiHD")
        self.assertEqual(rows[0]["category"], "correction")
        self.assertEqual(summary["corrections"], 1)
        self.assertTrue(base.with_suffix(".mkv").exists())

    def test_llm_only_verdict_stays_in_review_until_a_second_signal_agrees(self) -> None:
        write_recording(self.root / "tv" / "KrimiHD" / "Rätsel", "Folge 1",
                        "Title=Unklar\nInfo=Unbekannt 2020\nDescription=Etwas passiert.")
        self.audit({normalize_name("KrimiHD/Rätsel/Folge 1"): "dok"})
        with open(self.state / "reclassify_report.csv", encoding="utf-8") as fh:
            rows = list(csv.DictReader(fh))
        self.assertEqual(rows[0]["category"], "review")

        write_recording(self.root / "tv" / "KrimiHD" / "Wald", "Folge 1",
                        "Title=Wald\nInfo=Dokumentation Deutschland 2020\n"
                        "Description=Eine Dokumentation über den Wald.")
        self.audit({normalize_name("KrimiHD/Wald/Folge 1"): "dok"})
        with open(self.state / "reclassify_report.csv", encoding="utf-8") as fh:
            rows = list(csv.DictReader(fh))
        by_dir = {row["directory"]: row for row in rows}
        self.assertEqual(by_dir["KrimiHD/Wald"]["category"], "correction")
        self.assertEqual(by_dir["KrimiHD/Rätsel"]["category"], "review")

    def test_conflicting_samples_are_marked_mixed(self) -> None:
        write_recording(self.root / "tv" / "DokHD" / "Gemischt", "Teil 1",
                        "Title=A\nInfo=Dokumentation 2020")
        write_recording(self.root / "tv" / "DokHD" / "Gemischt", "Teil 2",
                        "Title=B\nInfo=Spielfilm 2020")
        self.audit({
            normalize_name("DokHD/Gemischt/Teil 1"): "dok",
            normalize_name("DokHD/Gemischt/Teil 2"): "filme",
        })
        with open(self.state / "reclassify_report.csv", encoding="utf-8") as fh:
            rows = list(csv.DictReader(fh))
        self.assertEqual(len(rows), 2)
        self.assertEqual({row["category"] for row in rows}, {"mixed"})
        self.assertEqual({row["scope"] for row in rows}, {"file"})
        self.assertEqual({row["llm_genre"] for row in rows}, {"dok", "filme"})
        self.assertTrue(all(row["source_path"].endswith(".mkv") for row in rows))
        self.assertEqual(len({row["id"] for row in rows}), 2)
        with open(self.state / "reclassify_report.json", encoding="utf-8") as fh:
            report = json.load(fh)
        self.assertEqual(report["counts"]["mixed"], 2)
        self.assertEqual(len(report["rows"]), 2)

    def test_unknown_verdict_is_reported_for_review(self) -> None:
        write_recording(self.root / "tv" / "SerienHD" / "Unklar", "Folge 1",
                        "Info=Unbekannt 2020")
        summary = self.audit({normalize_name("SerienHD/Unklar/Folge 1"): "unknown"})
        with open(self.state / "reclassify_report.csv", encoding="utf-8") as fh:
            rows = list(csv.DictReader(fh))
        self.assertEqual(rows[0]["category"], "review")
        self.assertEqual(rows[0]["llm_genre"], "unknown")
        self.assertEqual(summary["review"], 1)

    def test_feature_film_gets_the_source_directory_as_target(self) -> None:
        write_recording(self.root / "tv" / "DokHD" / "Film", "Der Film",
                        "Title=Der Film\nInfo=Spielfilm Frankreich 2005\n"
                        "Description=Ein Spielfilm aus Frankreich.")
        self.audit({normalize_name("DokHD/Film/Der Film"): "filme"})
        with open(self.state / "reclassify_report.csv", encoding="utf-8") as fh:
            rows = list(csv.DictReader(fh))
        self.assertEqual(rows[0]["proposed_target"], "transcoded/HD720 (zum Scrapen)")
        self.assertEqual(rows[0]["category"], "correction")

    def test_report_markdown_and_summary_are_written(self) -> None:
        write_recording(self.root / "tv" / "SerienHD" / "SOKO", "Folge 1",
                        "Info=Krimiserie 2020")
        summary = self.audit({normalize_name("SerienHD/SOKO/Folge 1"): "krimi"})
        report = (self.state / "reclassify_report.md").read_text(encoding="utf-8")
        self.assertIn("## Corrections", report)
        self.assertIn("| `SerienHD/SOKO` |", report)
        self.assertIn("## Counts by current root and target", report)
        self.assertEqual(summary["scanned"], 1)
        self.assertIn("RECLASSIFY AUDIT SUMMARY", " ".join(self.lines))

    def test_only_filters_directories_for_calibration(self) -> None:
        write_recording(self.root / "tv" / "SerienHD" / "SOKO", "Folge 1",
                        "Info=Krimiserie 2020")
        write_recording(self.root / "tv" / "SerienHD" / "Babylon", "Folge 1",
                        "Info=Dokumentation 2020")
        mapping = {
            normalize_name("SerienHD/SOKO/Folge 1"): "krimi",
            normalize_name("SerienHD/Babylon/Folge 1"): "dok",
        }
        summary = self.audit(mapping, only=["serienhd/babylon"])
        self.assertEqual(summary["scanned"], 1)
        with open(self.state / "reclassify_report.csv", encoding="utf-8") as fh:
            rows = list(csv.DictReader(fh))
        self.assertEqual([row["directory"] for row in rows], ["SerienHD/Babylon"])

    def test_aborted_run_is_reported_as_failed(self) -> None:
        write_recording(self.root / "tv" / "SerienHD" / "SOKO", "Folge 1",
                        "Info=Krimiserie 2020")
        summary = self.audit(
            {normalize_name("SerienHD/SOKO/Folge 1"): "krimi"},
            stats={"aborted": 1, "failed_chunks": 2},
        )
        self.assertEqual(summary["aborted"], 1)
        self.assertEqual(summary["failed_chunks"], 2)

    def test_audit_uses_a_separate_llm_cache(self) -> None:
        with patch.object(llm_genre, "module_data_dir", return_value=self.root):
            settings = Settings(api="openai", base_url="https://example.test/v1", model="m")
            llm_genre._store_cache(settings.model, {"x": Verdict("dok", "r")},
                                   reclassify.AUDIT_CACHE_NAME)
            answer = json.dumps({"assignments": [{"index": 1, "genre": "dok", "grund": "Test"}]})
            body = json.dumps({"choices": [{"message": {"content": answer}}]})
            with patch.object(llm_chat, "_http_post", return_value=(200, body)):
                verdicts = llm_genre.suggest_genres(
                    [("Film A", "info=x", "plot")], self.cfg, set(self.cfg.genres),
                    self.log, settings=settings, cache_name=reclassify.AUDIT_CACHE_NAME,
                )
        self.assertEqual(verdicts["film a"].genre, "dok")
        self.assertTrue((self.root / reclassify.AUDIT_CACHE_NAME).exists())
        self.assertFalse((self.root / llm_genre.CACHE_NAME).exists())


class DirectoryMoveTests(unittest.TestCase):
    """Directory moves across genre roots must be atomic and undo-recorded."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.cfg = make_config(self.root)
        self.state = self.root / "state"
        self.state.mkdir()
        self.lines: list[str] = []

    def _series_dir(self, name: str, root: str = "KrimiHD") -> Path:
        directory = self.root / "tv" / root / name
        directory.mkdir(parents=True)
        (directory / "X (1_2) - A.mkv").write_text("video", encoding="utf-8")
        (directory / "X (1_2) - A.txt").write_text("Title=X\n", encoding="utf-8")
        return directory

    def test_directory_move_across_genre_roots_is_atomic_and_recorded(self):
        source = self._series_dir("Serie X")
        target = self.root / "tv" / "DokHD"
        target.mkdir(parents=True)

        summary = reclassify._apply_entries(
            self.cfg, self.state, str(self.state / "plan.txt"),
            [(str(source), str(target))], self.lines.append, True, "test-run",
        )

        self.assertEqual(summary["moved"], 1)
        self.assertEqual(summary["sets_ok"], 1)
        self.assertEqual(summary["errors"], 0)
        moved_dir = target / "Serie X"
        self.assertTrue((moved_dir / "X (1_2) - A.mkv").exists())
        self.assertFalse(source.exists())
        # the undo file records the directory move with its original parent
        undo_text = (self.state / reclassify.UNDO_FILE).read_text(encoding="utf-8")
        self.assertIn(f"{moved_dir}|{source.parent}|directory", undo_text)
        self.assertTrue(any("RECLASSIFY MOVED DIR" in line for line in self.lines))

        # undo restores the whole directory to its original genre root
        undo_summary = reclassify.undo_approved_plan(self.state, self.lines.append)
        self.assertEqual(undo_summary["restored"], 1)
        self.assertTrue((source / "X (1_2) - A.mkv").exists())
        self.assertFalse(moved_dir.exists())

    def test_directory_move_never_overwrites_an_existing_destination(self):
        source = self._series_dir("Serie X")
        target = self.root / "tv" / "DokHD"
        target.mkdir(parents=True)
        # a FILE blocks the destination path: the directory must not be moved
        blocker = target / "Serie X"
        blocker.write_text("blocker", encoding="utf-8")

        summary = reclassify._apply_entries(
            self.cfg, self.state, str(self.state / "plan.txt"),
            [(str(source), str(target))], self.lines.append, True, "test-run",
        )

        self.assertEqual(summary["moved"], 0)
        self.assertEqual(summary["conflicts"], 1)
        self.assertEqual(summary["errors"], 0)
        # source untouched, blocker untouched
        self.assertTrue((source / "X (1_2) - A.mkv").exists())
        self.assertEqual(blocker.read_text(encoding="utf-8"), "blocker")


if __name__ == "__main__":
    unittest.main()
