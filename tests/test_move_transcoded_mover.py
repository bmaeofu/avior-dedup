"""Unit tests for mover.py — stem stripping, sibling sets, move_set behavior."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from avior_dedup.move_transcoded import mover as _mover_module
from avior_dedup.move_transcoded.mover import (
    find_related_files, move_set, move_set_atomic, safe_move_file, strip_to_stem,
)

_real_size = _mover_module._size


class TestStripToStem(unittest.TestCase):
    def test_known_suffixes(self):
        self.assertEqual(strip_to_stem("X.mkv"), "X")
        self.assertEqual(strip_to_stem("X.mp4"), "X")
        self.assertEqual(strip_to_stem("X.mkv.INFO.log"), "X")
        self.assertEqual(strip_to_stem("X.plot.txt"), "X")
        self.assertEqual(strip_to_stem("X-fanart.jpg"), "X")
        self.assertEqual(strip_to_stem("X.nfo"), "X")

    def test_batch_log_is_stripped_with_shared_table(self):
        self.assertEqual(strip_to_stem("X.batch.log"), "X")


class TestFindRelatedFiles(unittest.TestCase):
    def test_sibling_set(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("Film A.mkv", "Film A.txt", "Film A.log", "Film A.nfo",
                         "Film A-poster.jpg", "Film A.batch.log", "Film B.mkv"):
                Path = os.path.join(tmp, name)
                open(Path, "w").close()
            related = find_related_files(os.path.join(tmp, "Film A.mkv"))
        names = {os.path.basename(p) for p in related}
        self.assertEqual(
            names,
            {"Film A.mkv", "Film A.txt", "Film A.log", "Film A.nfo",
             "Film A-poster.jpg", "Film A.batch.log"},
        )
        self.assertNotIn("Film B.mkv", names)

    def test_subtitle_sidecars_travel_with_the_video(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("Film A.mkv", "Film A.srt", "Film A.ttml", "Film A.ass",
                         "Film C.mkv", "Film C.SRT", "Film B.srt"):
                open(os.path.join(tmp, name), "w").close()
            related = find_related_files(os.path.join(tmp, "Film A.mkv"))
            upper = find_related_files(os.path.join(tmp, "Film C.mkv"))
        names = {os.path.basename(p) for p in related}
        self.assertIn("Film A.mkv", names)
        self.assertIn("Film A.srt", names)
        self.assertIn("Film A.ttml", names)
        self.assertIn("Film A.ass", names)
        self.assertNotIn("Film B.srt", names)   # different stem stays untouched
        # uppercase suffix is matched case-insensitively
        self.assertIn("Film C.SRT", {os.path.basename(p) for p in upper})

    def test_subtitles_are_stripped_to_the_video_stem(self):
        for name in ("Film A.srt", "Film A.ttml", "Film A.ass"):
            self.assertEqual(strip_to_stem(name), "Film A")

    def test_case_insensitive_query(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("Film A.mkv", "Film A.TXT"):
                open(os.path.join(tmp, name), "w").close()
            # Query with different case: the index lookup must still find siblings.
            related = find_related_files(os.path.join(tmp, "film a.mkv"))
        names = {os.path.basename(p) for p in related}
        self.assertIn("Film A.TXT", names)
        self.assertTrue(any(n.casefold() == "film a.mkv" for n in names))


    def test_find_related_files_reuses_shared_directory_index(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "Film A.mkv").touch()
            Path(tmp, "Film A.txt").touch()
            index = {}
            with patch("avior_dedup.move_transcoded.mover.os.listdir", wraps=os.listdir) as listed:
                find_related_files(os.path.join(tmp, "Film A.mkv"), index)
                find_related_files(os.path.join(tmp, "Film A.txt"), index)
            self.assertEqual(listed.call_count, 1)
class TestMoveSet(unittest.TestCase):
    def _seed(self, src_dir, names):
        for name in names:
            open(os.path.join(src_dir, name), "w").close()

    def test_dry_run_moves_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, "src")
            dst = os.path.join(tmp, "dst")
            os.makedirs(src)
            self._seed(src, ["A.mkv", "A.txt"])
            lines = []
            moved, conflicts, errors = move_set(
                os.path.join(src, "A.mkv"), dst, dry_run=True, log=lines.append
            )
            self.assertEqual((moved, conflicts, errors), (0, 0, 0))
            self.assertTrue(any("WOULD MOVE" in ln for ln in lines))
            self.assertFalse(os.path.exists(dst))

    def test_apply_moves_set_and_creates_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, "src")
            dst = os.path.join(tmp, "dst")
            os.makedirs(src)
            self._seed(src, ["A.mkv", "A.txt", "A.log", "A-poster.jpg", "A.batch.log"])
            lines = []
            moved, conflicts, errors = move_set(
                os.path.join(src, "A.mkv"), dst, dry_run=False, log=lines.append
            )
            self.assertEqual((moved, conflicts, errors), (5, 0, 0))
            self.assertEqual(sorted(os.listdir(dst)),
                             ["A-poster.jpg", "A.batch.log", "A.log", "A.mkv", "A.txt"])
            self.assertFalse(os.path.exists(os.path.join(src, "A.batch.log")))

    def test_filenames_are_never_changed_on_move(self):
        # user guarantee: the move must not rename files (exact basename preserved)
        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, "src")
            dst = os.path.join(tmp, "dst")
            os.makedirs(src)
            name = "Tierärztin Dr. Mertens (S05_E08) - Die Realistin.mkv"
            self._seed(src, [name, name[:-4] + ".txt"])
            lines = []
            move_set(os.path.join(src, name), dst, dry_run=False, log=lines.append)
            self.assertEqual(
                sorted(os.listdir(dst)),
                [name, name[:-4] + ".txt"],
                "filenames must be byte-identical after the move",
            )

    def test_conflict_skips_existing(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, "src")
            dst = os.path.join(tmp, "dst")
            os.makedirs(src)
            os.makedirs(dst)
            self._seed(src, ["A.mkv", "A.txt"])
            open(os.path.join(dst, "A.txt"), "w").close()
            lines = []
            moved, conflicts, errors = move_set(
                os.path.join(src, "A.mkv"), dst, dry_run=False, log=lines.append
            )
            self.assertEqual((moved, conflicts, errors), (1, 1, 0))
            self.assertTrue(os.path.isfile(os.path.join(dst, "A.mkv")))
            self.assertTrue(any("CONFLICT" in ln for ln in lines))


class TestSafeMoveFile(unittest.TestCase):
    """The move primitive must never overwrite and never delete on failure."""

    def _write(self, path, data=b"payload"):
        with open(path, "wb") as fh:
            fh.write(data)
        return path

    def test_refuses_to_overwrite_an_existing_destination(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = self._write(os.path.join(tmp, "a.mkv"), b"SOURCE")
            dst = self._write(os.path.join(tmp, "dest.mkv"), b"EXISTING")
            lines = []
            moved, kind = safe_move_file(src, dst, lines.append)
            self.assertFalse(moved)
            self.assertEqual(kind, "conflict")
            # both files are intact, nothing overwritten
            self.assertEqual(Path(dst).read_bytes(), b"EXISTING")
            self.assertEqual(Path(src).read_bytes(), b"SOURCE")

    def test_rename_verifies_the_destination_size(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = self._write(os.path.join(tmp, "a.mkv"), b"payload")
            dst = os.path.join(tmp, "dest.mkv")
            lines = []
            moved, kind = safe_move_file(src, dst, lines.append)
            self.assertTrue(moved)
            self.assertEqual(kind, "rename")
            self.assertEqual(Path(dst).read_bytes(), b"payload")
            self.assertFalse(os.path.exists(src))

    def test_failure_leaves_the_source_untouched(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = self._write(os.path.join(tmp, "a.mkv"), b"payload")
            dst = os.path.join(tmp, "dest.mkv")
            lines = []
            with patch("avior_dedup.move_transcoded.mover.os.rename", side_effect=OSError("nope")), \
                 patch("avior_dedup.move_transcoded.mover.shutil.copy2", side_effect=OSError("nope")):
                moved, kind = safe_move_file(src, dst, lines.append)
            self.assertFalse(moved)
            self.assertEqual(kind, "error")
            self.assertTrue(os.path.isfile(src))
            self.assertFalse(os.path.exists(dst))
            self.assertTrue(any("source left untouched" in ln for ln in lines), lines)

    def test_copy_fallback_verifies_then_deletes_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = self._write(os.path.join(tmp, "a.mkv"), b"payload")
            dst = os.path.join(tmp, "dest.mkv")
            real_rename = os.rename
            calls = {"n": 0}

            def rename_once(src_path, dst_path):
                calls["n"] += 1
                if calls["n"] == 1:
                    raise OSError("cross-device")
                return real_rename(src_path, dst_path)

            lines = []
            with patch("avior_dedup.move_transcoded.mover.os.rename", side_effect=rename_once):
                moved, kind = safe_move_file(src, dst, lines.append)
            self.assertTrue(moved, lines)
            self.assertEqual(kind, "copy")
            self.assertEqual(Path(dst).read_bytes(), b"payload")
            self.assertFalse(os.path.exists(src))
            # no leftovers of the temporary copy
            self.assertEqual([n for n in os.listdir(tmp) if n.startswith("dest.mkv.partial-")], [])

    def test_rename_verify_mismatch_restores_source(self):
        # a size mismatch after a committed rename must rename the file back:
        # never leave data unverified at the destination with the source gone
        with tempfile.TemporaryDirectory() as tmp:
            src = self._write(os.path.join(tmp, "a.mkv"), b"payload")
            dst = os.path.join(tmp, "dest.mkv")
            real_size = _real_size

            lines = []

            def fake_size(path):
                if os.path.basename(path) == "dest.mkv":
                    return 99999  # simulates a truncated/corrupt file at dest
                return real_size(path)

            with patch("avior_dedup.move_transcoded.mover._size", side_effect=fake_size):
                moved, kind = safe_move_file(src, dst, lines.append)
            self.assertFalse(moved)
            self.assertEqual(kind, "error")
            # source restored byte-identical, destination empty again
            self.assertTrue(os.path.isfile(src))
            self.assertEqual(Path(src).read_bytes(), b"payload")
            self.assertFalse(os.path.exists(dst))
            self.assertTrue(any("VERIFY ERROR" in ln and "restored" in ln
                                for ln in lines), lines)

    def test_rename_verify_mismatch_restore_failure_is_critical(self):
        # if the restore rename fails, the error must be CRITICAL and the
        # move must not be counted as a success
        with tempfile.TemporaryDirectory() as tmp:
            src = self._write(os.path.join(tmp, "a.mkv"), b"payload")
            dst = os.path.join(tmp, "dest.mkv")
            real_size = _real_size
            real_rename = os.rename
            calls = {"n": 0}

            def rename_first_commits(src_path, dst_path):
                calls["n"] += 1
                if calls["n"] == 1:
                    return real_rename(src_path, dst_path)
                raise OSError("restore failed")

            def fake_size(path):
                if os.path.basename(path) == "dest.mkv":
                    return 99999
                return real_size(path)

            lines = []
            with patch("avior_dedup.move_transcoded.mover._size", side_effect=fake_size), \
                 patch("avior_dedup.move_transcoded.mover.os.rename",
                       side_effect=rename_first_commits):
                moved, kind = safe_move_file(src, dst, lines.append)
            self.assertFalse(moved)
            self.assertEqual(kind, "error")
            self.assertTrue(os.path.isfile(dst))
            self.assertFalse(os.path.exists(src))
            self.assertTrue(any("VERIFY ERROR" in ln and "CRITICAL" in ln
                                for ln in lines), lines)

    def test_same_filesystem_move_stays_a_single_rename(self):
        # performance invariant: a same-device move must never read/write-copy
        with tempfile.TemporaryDirectory() as tmp:
            src = self._write(os.path.join(tmp, "a.mkv"), b"payload")
            dst = os.path.join(tmp, "dest.mkv")
            lines = []
            with patch("avior_dedup.move_transcoded.mover.shutil.copy2",
                       side_effect=AssertionError("copy2 called on a same-device move")):
                moved, kind = safe_move_file(src, dst, lines.append)
            self.assertTrue(moved)
            self.assertEqual(kind, "rename")
            self.assertEqual(Path(dst).read_bytes(), b"payload")
            self.assertFalse(os.path.exists(src))


class TestAtomicMoveSet(unittest.TestCase):
    def test_conflict_on_any_sibling_leaves_the_whole_set_untouched(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, "src")
            dst = os.path.join(tmp, "dst")
            os.makedirs(src)
            os.makedirs(dst)
            for name in ("A.mkv", "A.txt", "A.nfo"):
                open(os.path.join(src, name), "w").close()
            open(os.path.join(dst, "A.txt"), "w").close()
            lines: list[str] = []
            result = move_set_atomic(os.path.join(src, "A.mkv"), dst,
                                     dry_run=False, log=lines.append)
            self.assertFalse(result.ok)
            self.assertEqual(result.conflicts, 1)
            self.assertEqual(result.files_moved, 0)
            self.assertEqual(sorted(os.listdir(src)), ["A.mkv", "A.nfo", "A.txt"])
            self.assertTrue(any("SET ABORTED" in line for line in lines), lines)

    def test_mid_move_failure_rolls_back_all_siblings(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, "src")
            dst = os.path.join(tmp, "dst")
            os.makedirs(src)
            for name in ("A.mkv", "A.txt"):
                open(os.path.join(src, name), "w").close()
            real_move = safe_move_file
            lines: list[str] = []
            calls = {"n": 0}

            def fail_second(source, destination, log):
                calls["n"] += 1
                if calls["n"] == 2:
                    return False, "error"
                return real_move(source, destination, log)

            with patch("avior_dedup.move_transcoded.mover.safe_move_file",
                       side_effect=fail_second):
                result = move_set_atomic(os.path.join(src, "A.mkv"), dst,
                                         dry_run=False, log=lines.append)
            self.assertFalse(result.ok)
            self.assertEqual(result.files_rolled_back, 1)
            self.assertEqual(sorted(os.listdir(src)), ["A.mkv", "A.txt"])
            self.assertFalse(os.path.isdir(dst))
            self.assertTrue(any("ROLLBACK" in line for line in lines), lines)


if __name__ == "__main__":
    unittest.main()
