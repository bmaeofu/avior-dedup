"""Tests for the case-variant duplicate merge (cleanup.py).

Uses an in-memory FS because Windows cannot hold 'ROTE ROSEN' and 'Rote
Rosen' as two directories — the very reason the bug only shows on Linux.
"""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from movie_metadata import llm_chat, llm_client

from avior_dedup.move_transcoded import cleanup as cleanup_module
from avior_dedup.move_transcoded.cleanup import (CONFLICT_DIR, collapse_episode_dirs,
                                     consolidate_single_movie_dirs, duplicate_groups,
                                     merge_duplicates, single_movie_dir_groups)
from avior_dedup.move_transcoded.config import Config


class MemFs:
    """Minimal in-memory filesystem with '/' separators."""

    def __init__(self):
        self.dirs: set[str] = set()
        self.files: set[str] = set()
        self.sizes: dict[str, int] = {}
        self.texts: dict[str, str] = {}

    def join(self, *parts):
        return "/".join(p.strip("/") for p in parts if p)

    def dirname(self, path):
        i = path.rfind("/")
        return path[:i] if i > 0 else ""

    def basename(self, path):
        return path.rsplit("/", 1)[-1]

    def listdir(self, path):
        if path not in self.dirs:
            raise OSError(f"no such dir: {path}")
        prefix = path + "/"
        names = []
        for entry in list(self.dirs) + list(self.files):
            if entry.startswith(prefix) and "/" not in entry[len(prefix):]:
                names.append(entry[len(prefix):])
        return names

    def isdir(self, path):
        return path in self.dirs

    def lexists(self, path):
        return path in self.dirs or path in self.files

    def size(self, path):
        return self.sizes.get(path, 0) if path in self.files else None

    def read_text(self, path):
        return self.texts.get(path, "")

    def scandir(self, path):
        if path not in self.dirs:
            raise OSError(f"no such dir: {path}")
        return [(n, self.join(path, n) in self.dirs) for n in self.listdir(path)]

    # tests may force a shared inode (case-insensitive FS simulation)
    same_inode = False

    def identity(self, path):
        if self.same_inode and path in self.dirs:
            return ("dev", 1)
        return ("dev", path)

    def makedirs(self, path):
        parts = path.split("/")
        for i in range(1, len(parts) + 1):
            self.dirs.add("/".join(parts[:i]))

    def rename(self, src, dst):
        if src in self.files:
            # POSIX semantics: rename overwrites an existing destination —
            # the merge must prevent ever reaching that case.
            self.files.discard(src)
            self.files.add(dst)
            self.sizes[dst] = self.sizes.pop(src, 0)
            return
        raise OSError(f"not a file: {src}")

    def rmdir(self, path):
        if self.listdir(path):
            raise OSError(f"dir not empty: {path}")
        self.dirs.discard(path)


def make_cfg(fs: MemFs, roots=("KrimiHD", "SerienHD", "DokHD")) -> Config:
    cfg = Config(media_root="media")
    cfg.organize_dirs = list(roots)
    return cfg


def add_series_dir(fs: MemFs, root: str, name: str, files):
    d = fs.join(root, name)
    fs.makedirs(d)
    for f in files:
        p = fs.join(d, f)
        fs.files.add(p)
        fs.sizes[p] = len(f)


class DuplicateGroupTests(unittest.TestCase):
    def test_groups_every_root_with_case_variants(self):
        fs = MemFs()
        cfg = make_cfg(fs)
        for root_name in cfg.organize_dirs:
            root = fs.join(cfg.tv_dir, root_name)
            fs.makedirs(root)
            add_series_dir(fs, root, "DAS BAYERISCHE JAHRTAUSEND", ["a.mkv"])
            add_series_dir(fs, root, "Das bayerische Jahrtausend", ["b.mkv"])
            add_series_dir(fs, root, "SOKO", ["c.mkv"])  # unique -> no group
        groups = duplicate_groups([fs.join(cfg.tv_dir, d) for d in cfg.organize_dirs], fs=fs)
        self.assertEqual(len(groups), 3, groups)
        for _root, names in groups:
            self.assertEqual(sorted(names), ["DAS BAYERISCHE JAHRTAUSEND", "Das bayerische Jahrtausend"])

    def test_scaffolding_dirs_are_ignored(self):
        fs = MemFs()
        cfg = make_cfg(fs, roots=("SerienHD",))
        root = fs.join(cfg.tv_dir, "SerienHD")
        fs.makedirs(root)
        add_series_dir(fs, root, "DAS BAYERISCHE JAHRTAUSEND", ["a.mkv"])
        add_series_dir(fs, root, "_merge_conflicts", ["x.mkv"])
        add_series_dir(fs, root, ".hidden", ["y.mkv"])
        groups = duplicate_groups([root], fs=fs)
        self.assertEqual(groups, [])


class MergeTests(unittest.TestCase):
    def setUp(self):
        self.fs = MemFs()
        self.cfg = make_cfg(self.fs)
        self.root_serien = self.fs.join(self.cfg.tv_dir, "SerienHD")
        self.root_dok = self.fs.join(self.cfg.tv_dir, "DokHD")
        self.fs.makedirs(self.root_serien)
        self.fs.makedirs(self.root_dok)
        # SerienHD: three case variants, one file each
        add_series_dir(self.fs, self.root_serien, "DAS BAYERISCHE JAHRTAUSEND", ["alt-1.mkv"])
        add_series_dir(self.fs, self.root_serien, "Das Bayerische Jahrtausend", ["alt-2.mkv"])
        add_series_dir(self.fs, self.root_serien, "Das bayerische Jahrtausend", ["alt-3.mkv"])
        # DokHD: another duplicate group (proves all roots are covered)
        add_series_dir(self.fs, self.root_dok, "TERRA X", ["t1.mkv"])
        add_series_dir(self.fs, self.root_dok, "Terra X", ["t2.mkv"])
        self.lines = []

    def test_dry_run_changes_nothing(self):
        before = (set(self.fs.dirs), set(self.fs.files))
        summary = merge_duplicates(self.cfg, self.lines.append, apply=False, fs=self.fs)
        self.assertEqual(summary["groups"], 2)
        self.assertEqual(summary["moved"], 3)  # 2 in SerienHD + 1 in DokHD
        self.assertEqual((set(self.fs.dirs), set(self.fs.files)), before)

    def test_apply_merges_all_roots_into_one_dir(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            undo = os.path.join(tmp, "merge_undo.txt")
            summary = merge_duplicates(self.cfg, self.lines.append, apply=True,
                                       fs=self.fs, undo_path=undo)
            content = Path(undo).read_text(encoding="utf-8")
        self.assertEqual(summary["groups"], 2)
        self.assertEqual(summary["removed_dirs"], 3)
        # SerienHD: exactly one dir left, holding all three files
        serien = [d for d in self.fs.dirs if d.startswith(self.root_serien + "/")]
        self.assertEqual(serien, [self.fs.join(self.root_serien, "Das bayerische Jahrtausend")])
        self.assertEqual(sorted(self.fs.listdir(serien[0])), ["alt-1.mkv", "alt-2.mkv", "alt-3.mkv"])
        # DokHD: exactly one dir left
        dok = [d for d in self.fs.dirs if d.startswith(self.root_dok + "/")]
        self.assertEqual(len(dok), 1)
        self.assertEqual(sorted(self.fs.listdir(dok[0])), ["t1.mkv", "t2.mkv"])
        # undo log pairs every moved entry: <new-path>|<original-dir>
        moves = [ln for ln in content.splitlines() if "|" in ln and not ln.startswith("#")]
        self.assertEqual(len(moves), 3)
        self.assertTrue(all(ln.split("|", 1)[1] for ln in moves))

    def test_conflicting_name_is_quarantined_not_overwritten(self):
        # target already holds a same-named file -> conflict, no overwrite
        add_series_dir(self.fs, self.root_serien, "Das bayerische Jahrtausend", ["alt-1.mkv"])
        summary = merge_duplicates(self.cfg, self.lines.append, apply=True, fs=self.fs)
        self.assertEqual(summary["conflicts"], 1)
        quarantined = [f for f in self.fs.files if CONFLICT_DIR in f]
        self.assertEqual(len(quarantined), 1, quarantined)
        self.assertTrue(quarantined[0].endswith("alt-1.mkv"))
        # quarantine sits above the genre roots (hidden under tv), never inside
        # a root — else PoolIndex/discover_series_dirs would index it
        self.assertNotIn(self.root_serien + "/", quarantined[0])
        self.assertTrue(quarantined[0].startswith(self.fs.join(self.cfg.tv_dir, CONFLICT_DIR)))
        self.assertTrue(CONFLICT_DIR.startswith("."))
        # both originals survive
        self.assertIn(self.fs.join(self.root_serien, "Das bayerische Jahrtausend", "alt-1.mkv"),
                      self.fs.files)

class KnownSeriesTests(unittest.TestCase):
    def setUp(self):
        self.fs = MemFs()
        known = Config(media_root="media")
        self.cfg = make_cfg(self.fs, roots=("SerienHD",))
        self.root_serien = self.fs.join(self.cfg.tv_dir, "SerienHD")
        self.fs.makedirs(self.root_serien)
        self.lines = []

    def test_known_series_spelling_wins(self):
        # the config knows the series as 'SOKO Wien'
        add_series_dir(self.fs, self.root_serien, "soko wien", ["s1.mkv"])
        add_series_dir(self.fs, self.root_serien, "SOKO WIEN", ["s2.mkv"])
        merge_duplicates(
            self.cfg, self.lines.append, apply=True, fs=self.fs,
            known_series={"soko wien": "SOKO Wien"},
        )
        self.assertTrue(self.fs.isdir(self.fs.join(self.root_serien, "SOKO Wien")))
        self.assertFalse(self.fs.isdir(self.fs.join(self.root_serien, "soko wien")))


class OverrideTests(unittest.TestCase):
    def setUp(self):
        self.fs = MemFs()
        self.cfg = make_cfg(self.fs, roots=("DokHD",))
        self.root = self.fs.join(self.cfg.tv_dir, "DokHD")
        self.fs.makedirs(self.root)
        add_series_dir(self.fs, self.root, "DAS BAYERISCHE JAHRTAUSEND", ["a.mkv"])
        add_series_dir(self.fs, self.root, "Das Bayerische Jahrtausend", ["b.mkv"])
        add_series_dir(self.fs, self.root, "Das bayerische Jahrtausend", ["c.mkv"])
        self.lines = []

    def _overrides(self, text: str) -> str:
        import tempfile
        p = os.path.join(tempfile.mkdtemp(), "merge_overrides.txt")
        Path(p).write_text(text, encoding="utf-8")
        return p

    def test_override_pins_target_spelling(self):
        path = self._overrides("# pin it\nDas bayerische Jahrtausend = Das Bayerische Jahrtausend\n")
        summary = merge_duplicates(self.cfg, self.lines.append, apply=True,
                                   fs=self.fs, overrides_path=path)
        self.assertEqual(summary["groups"], 1)
        self.assertTrue(self.fs.isdir(self.fs.join(self.root, "Das Bayerische Jahrtausend")))
        self.assertFalse(self.fs.isdir(self.fs.join(self.root, "Das bayerische Jahrtausend")))
        # all three files are in the pinned dir
        self.assertEqual(sorted(self.fs.listdir(self.fs.join(self.root, "Das Bayerische Jahrtausend"))),
                         ["a.mkv", "b.mkv", "c.mkv"])

    def test_override_may_introduce_a_new_name(self):
        path = self._overrides("Das bayerische Jahrtausend = DER BAYERISCHE JAHRTAUSEND\n")
        merge_duplicates(self.cfg, self.lines.append, apply=True, fs=self.fs,
                         overrides_path=path)
        self.assertTrue(self.fs.isdir(self.fs.join(self.root, "DER BAYERISCHE JAHRTAUSEND")))

    def test_unused_override_is_reported(self):
        path = self._overrides("gibt es nicht = Foo\n")
        merge_duplicates(self.cfg, self.lines.append, apply=False, fs=self.fs,
                         overrides_path=path)
        self.assertTrue(any("MERGE OVERRIDE unused" in ln for ln in self.lines), self.lines)


class IndistinctInodeTests(unittest.TestCase):
    def test_shared_inode_aborts_without_touching_anything(self):
        fs = MemFs()
        cfg = make_cfg(fs, roots=("DokHD",))
        root = fs.join(cfg.tv_dir, "DokHD")
        fs.makedirs(root)
        add_series_dir(fs, root, "Totally Phenomenal", ["a.mkv"])
        add_series_dir(fs, root, "totally phenomenal", ["b.mkv"])
        fs.same_inode = True          # SMB/shfs resolves both to one directory
        lines = []
        summary = merge_duplicates(cfg, lines.append, apply=True, fs=fs)
        self.assertEqual(summary["groups"], 0)
        self.assertEqual(summary["indistinct_groups"], 1)
        self.assertGreater(summary["errors"], 0)
        self.assertEqual(summary["moved"], 0)
        self.assertEqual(summary["removed_dirs"], 0)
        # nothing was touched
        self.assertTrue(fs.isdir(fs.join(root, "Totally Phenomenal")))
        self.assertTrue(fs.isdir(fs.join(root, "totally phenomenal")))
        self.assertEqual(sorted(fs.listdir(fs.join(root, "Totally Phenomenal"))), ["a.mkv"])
        self.assertEqual(sorted(fs.listdir(fs.join(root, "totally phenomenal"))), ["b.mkv"])
        self.assertTrue(any("MERGE ABORT" in ln for ln in lines), lines)

    def test_distinct_inodes_still_merge(self):
        fs = MemFs()
        cfg = make_cfg(fs, roots=("DokHD",))
        root = fs.join(cfg.tv_dir, "DokHD")
        fs.makedirs(root)
        add_series_dir(fs, root, "Das Bayerische Jahrtausend", ["a.mkv"])
        add_series_dir(fs, root, "Das bayerische Jahrtausend", ["b.mkv"])
        lines = []
        summary = merge_duplicates(cfg, lines.append, apply=True, fs=fs)
        self.assertEqual(summary["indistinct_groups"], 0)
        self.assertEqual(summary["groups"], 1)
        self.assertEqual(summary["moved"], 1)
        self.assertEqual(len([d for d in fs.dirs if d.startswith(root + "/")]), 1)


class ReportTests(unittest.TestCase):
    def setUp(self):
        self.fs = MemFs()
        self.cfg = make_cfg(self.fs, roots=("DokHD",))
        self.root = self.fs.join(self.cfg.tv_dir, "DokHD")
        self.fs.makedirs(self.root)
        add_series_dir(self.fs, self.root, "DAS BAYERISCHE JAHRTAUSEND", ["a.mkv"])
        add_series_dir(self.fs, self.root, "Das bayerische Jahrtausend", ["b.mkv"])

    def test_reports_written(self):
        with tempfile.TemporaryDirectory() as tmp:
            report = os.path.join(tmp, "merge_report.txt")
            summary = os.path.join(tmp, "merge_summary.txt")
            merge_duplicates(self.cfg, [].append, apply=False, fs=self.fs,
                             report_path=report, summary_path=summary)
            report_text = Path(report).read_text(encoding="utf-8")
            summary_text = Path(summary).read_text(encoding="utf-8")
        # detailed report: self-contained, includes every logged line
        self.assertIn("mode      : dry run", report_text)
        self.assertIn("MERGE GROUP", report_text)
        self.assertIn("MERGE MOVE", report_text)
        self.assertIn("MERGE SUMMARY", report_text)
        # summary table: one row per group + variant list
        self.assertIn("TOTAL", summary_text)
        self.assertIn("Das bayerische Jahrtausend", summary_text)
        self.assertIn("DAS BAYERISCHE JAHRTAUSEND", summary_text)
        self.assertIn("Variants per group", summary_text)

    def test_report_paths_live_next_to_the_undo_log(self):
        from avior_dedup.move_transcoded.cleanup import report_paths
        report, summary = report_paths("/state/merge_undo.txt")
        self.assertEqual(report, "/state/merge_report.txt")
        self.assertEqual(summary, "/state/merge_summary.txt")

    def test_abort_also_writes_a_report(self):
        self.fs.same_inode = True
        with tempfile.TemporaryDirectory() as tmp:
            report = os.path.join(tmp, "merge_report.txt")
            merge_duplicates(self.cfg, [].append, apply=True, fs=self.fs,
                             report_path=report)
            text = Path(report).read_text(encoding="utf-8")
        self.assertIn("MERGE ABORT", text)


class DataLossGuardTests(unittest.TestCase):
    """The merge must never overwrite, never delete on failure, and must
    account for every entry it saw."""

    def setUp(self):
        self.fs = MemFs()
        self.cfg = make_cfg(self.fs, roots=("DokHD",))
        self.root = self.fs.join(self.cfg.tv_dir, "DokHD")
        self.fs.makedirs(self.root)

    def test_quarantine_never_clobbers_a_previous_run(self):
        # target already holds 'a.mkv' -> sibling's copy is a conflict; the
        # quarantine slot is already taken by an earlier run
        add_series_dir(self.fs, self.root, "Das Bayerische Jahrtausend", ["a.mkv"])
        add_series_dir(self.fs, self.root, "Das bayerische Jahrtausend", ["a.mkv"])
        quarantine_dir = self.fs.join(self.cfg.tv_dir, ".merge_conflicts", "DokHD",
                                      "Das Bayerische Jahrtausend")
        self.fs.makedirs(quarantine_dir)
        parked = self.fs.join(quarantine_dir, "a.mkv")
        self.fs.files.add(parked)
        self.fs.sizes[parked] = 999
        summary = merge_duplicates(self.cfg, [].append, apply=True, fs=self.fs)
        # the previously parked file is untouched, the new one got a free slot
        self.assertIn(parked, self.fs.files)
        self.assertEqual(self.fs.sizes[parked], 999)
        self.assertIn(self.fs.join(quarantine_dir, "a__1.mkv"), self.fs.files)
        self.assertEqual(summary["conflicts"], 1)
        self.assertTrue(summary["verified"])
        self.assertEqual(summary["skipped_existing"], 0)

    def test_existing_destination_is_skipped_never_overwritten(self):
        add_series_dir(self.fs, self.root, "Das Bayerische Jahrtausend", ["a.mkv"])
        add_series_dir(self.fs, self.root, "Das bayerische Jahrtausend", ["b.mkv"])
        # the file that will be MOVED into the canonical dir
        target_file = self.fs.join(self.root, "Das bayerische Jahrtausend", "a.mkv")
        original_lexists = self.fs.lexists
        # simulate the destination appearing after the plan was built
        self.fs.lexists = lambda p: True if p == target_file else original_lexists(p)
        lines = []
        summary = merge_duplicates(self.cfg, lines.append, apply=True, fs=self.fs)
        self.fs.lexists = original_lexists
        self.assertEqual(summary["skipped_existing"], 1)
        self.assertEqual(summary["moved"], 0)
        # a skip is not an operational error — the run is unclean
        # (verified=False) but not failed
        self.assertEqual(summary["errors"], 0)
        self.assertEqual(summary["rename_errors"], 0)
        self.assertFalse(summary["verified"])
        self.assertTrue(any("MERGE SKIP" in ln for ln in lines), lines)
        # the source file is still there (nothing was moved or lost)
        self.assertIn(self.fs.join(self.root, "Das Bayerische Jahrtausend", "a.mkv"), self.fs.files)

    def test_every_entry_is_accounted_for(self):
        # canonical spelling is 'Das bayerische Jahrtausend'; only the sibling's
        # entries are candidates to relocate and must all be accounted for
        add_series_dir(self.fs, self.root, "DAS BAYERISCHE JAHRTAUSEND", ["a.mkv", "a.txt"])
        add_series_dir(self.fs, self.root, "Das bayerische Jahrtausend", ["b.mkv", "b.txt", "b.log"])
        lines = []
        summary = merge_duplicates(self.cfg, lines.append, apply=True, fs=self.fs)
        self.assertTrue(summary["verified"])
        self.assertEqual(summary["entries_seen"], 2)
        self.assertEqual(summary["moved"], 2)
        self.assertEqual(summary["moved"] + summary["conflicts"]
                         + summary["skipped_existing"]
                         + summary["rename_errors"], 2)
        self.assertTrue(any("MERGE VERIFY:" in ln for ln in lines), lines)
        # the target's own files are untouched
        for name in ("b.mkv", "b.txt", "b.log"):
            self.assertIn(self.fs.join(self.root, "Das bayerische Jahrtausend", name), self.fs.files)

    def test_failed_move_leaves_the_source_in_place(self):
        add_series_dir(self.fs, self.root, "Das Bayerische Jahrtausend", ["a.mkv"])
        add_series_dir(self.fs, self.root, "Das bayerische Jahrtausend", ["b.mkv"])
        src = self.fs.join(self.root, "Das Bayerische Jahrtausend", "a.mkv")
        original_rename = self.fs.rename

        def failing_rename(s, d):
            if s == src:
                raise OSError("simulated I/O failure")
            return original_rename(s, d)

        self.fs.rename = failing_rename
        lines = []
        summary = merge_duplicates(self.cfg, lines.append, apply=True, fs=self.fs)
        self.fs.rename = original_rename
        self.assertGreater(summary["rename_errors"], 0)
        self.assertIn(src, self.fs.files)          # source untouched
        self.assertTrue(any("left untouched" in ln for ln in lines), lines)

    def test_size_mismatch_is_reported(self):
        add_series_dir(self.fs, self.root, "Das Bayerische Jahrtausend", ["a.mkv"])
        add_series_dir(self.fs, self.root, "Das bayerische Jahrtausend", ["bb.mkv"])
        lines = []
        original_rename = self.fs.rename

        def sneaky_rename(s, d):
            original_rename(s, d)
            self.fs.sizes[d] = 4242      # wrong size at the destination

        self.fs.rename = sneaky_rename
        summary = merge_duplicates(self.cfg, lines.append, apply=True, fs=self.fs)
        self.fs.rename = original_rename
        self.assertGreater(summary["rename_errors"], 0)
        self.assertEqual(summary["errors"], 0)
        self.assertTrue(any("MERGE VERIFY ERROR" in ln for ln in lines), lines)
        self.assertFalse(summary["verified"])

    def test_skips_and_conflicts_are_not_errors_and_accounting_stays_clean(self):
        # a conflict (quarantined) and a moved entry must be accounted for
        # without inflating the error counters
        add_series_dir(self.fs, self.root, "Das bayerische Jahrtausend", ["same.mkv", "t.mkv"])
        add_series_dir(self.fs, self.root, "DAS BAYERISCHE JAHRTAUSEND", ["same.mkv", "b.mkv"])
        lines = []
        with tempfile.TemporaryDirectory() as tmp:
            undo = os.path.join(tmp, "merge_undo.txt")
            summary = merge_duplicates(self.cfg, lines.append, apply=True,
                                      fs=self.fs, undo_path=undo)
            undo_text = Path(undo).read_text(encoding="utf-8")
        self.assertEqual(summary["entries_seen"], 2)
        self.assertEqual(summary["conflicts"], 1)
        self.assertEqual(summary["moved"], 1)
        self.assertEqual(summary["skipped_existing"], 0)
        self.assertEqual(summary["errors"], 0)
        self.assertEqual(summary["rename_errors"], 0)
        # accounting must stay clean: no false VERIFY ERROR
        self.assertTrue(any(ln.startswith("MERGE VERIFY: all 2 entries")
                             for ln in lines), lines)
        # both committed renames (quarantine + move) carry an undo line
        self.assertIn(".merge_conflicts", undo_text)
        self.assertIn("b.mkv", undo_text)

    def test_size_mismatch_still_records_the_undo_line(self):
        # the undo entry must be written the moment the rename commits — a
        # later size mismatch must not leave the moved file unrestorable
        add_series_dir(self.fs, self.root, "Das Bayerische Jahrtausend", ["a.mkv"])
        add_series_dir(self.fs, self.root, "Das bayerische Jahrtausend", ["b.mkv"])
        original_rename = self.fs.rename

        def sneaky_rename(s, d):
            original_rename(s, d)
            self.fs.sizes[d] = 4242      # wrong size at the destination

        self.fs.rename = sneaky_rename
        with tempfile.TemporaryDirectory() as tmp:
            undo = os.path.join(tmp, "merge_undo.txt")
            summary = merge_duplicates(self.cfg, [].append, apply=True,
                                      fs=self.fs, undo_path=undo)
            undo_text = Path(undo).read_text(encoding="utf-8")
        self.fs.rename = original_rename
        self.assertEqual(summary["rename_errors"], 1)
        # the canonical dir is 'Das bayerische Jahrtausend' (fewest capitals),
        # so 'a.mkv' was renamed there — its undo line must exist
        self.assertIn("a.mkv", undo_text)
        self.assertIn("Das bayerische Jahrtausend", undo_text)


class OnlyFilterTests(unittest.TestCase):
    """A single group must be testable in isolation."""

    def setUp(self):
        self.fs = MemFs()
        self.cfg = make_cfg(self.fs, roots=("DokHD",))
        self.root = self.fs.join(self.cfg.tv_dir, "DokHD")
        self.fs.makedirs(self.root)
        add_series_dir(self.fs, self.root, "Das Bayerische Jahrtausend", ["a.mkv"])
        add_series_dir(self.fs, self.root, "Das bayerische Jahrtausend", ["b.mkv"])
        add_series_dir(self.fs, self.root, "TERRA X", ["t.mkv"])
        add_series_dir(self.fs, self.root, "Terra X", ["t2.mkv"])

    def test_only_restricts_to_the_named_group(self):
        lines = []
        summary = merge_duplicates(self.cfg, lines.append, apply=True,
                                   fs=self.fs, only=["Terra X"])
        self.assertEqual(summary["groups"], 1)
        self.assertEqual(summary["filtered_out"], 1)
        self.assertEqual(summary["moved"], 1)
        # the selected group was merged into exactly one dir
        terra_dirs = [d for d in self.fs.dirs if d.startswith(self.root + "/")
                      and d.rsplit("/", 1)[-1].casefold() == "terra x"]
        self.assertEqual(len(terra_dirs), 1, terra_dirs)
        # the untouched group is still split (both spellings present)
        bayerische = [d for d in self.fs.dirs if d.startswith(self.root + "/")
                      and d.rsplit("/", 1)[-1].casefold() == "das bayerische jahrtausend"]
        self.assertEqual(len(bayerische), 2, bayerische)

    def test_only_matches_any_spelling(self):
        summary = merge_duplicates(self.cfg, [].append, apply=False,
                                   fs=self.fs, only=["terra x"])
        self.assertEqual(summary["groups"], 1)
        self.assertEqual(summary["filtered_out"], 1)

    def test_unknown_only_name_does_nothing(self):
        lines = []
        summary = merge_duplicates(self.cfg, lines.append, apply=True,
                                   fs=self.fs, only=["does not exist"])
        self.assertEqual(summary["groups"], 0)
        self.assertEqual(summary["moved"], 0)
        self.assertEqual(summary["filtered_out"], 2)
        self.assertTrue(any("MERGE FILTER" in ln for ln in lines), lines)

    def test_filter_is_applied_before_the_abort_prescan(self):
        # a broken (indistinct) group must not block a single-group test
        terra = self.fs.join(self.root, "Terra X")
        upper = self.fs.join(self.root, "TERRA X")
        original_identity = self.fs.identity

        def identity(path):
            if path in (terra, upper):
                return ("dev", path)      # distinct -> usable
            return ("dev", 1)             # every other group shares one dir

        self.fs.identity = identity
        lines = []
        summary = merge_duplicates(self.cfg, lines.append, apply=True,
                                   fs=self.fs, only=["Terra X"])
        self.fs.identity = original_identity
        self.assertEqual(summary["indistinct_groups"], 0)
        self.assertEqual(summary["groups"], 1)
        self.assertEqual(summary["moved"], 1)
        self.assertFalse(any("MERGE ABORT" in ln for ln in lines), lines)


class CollapseEpisodeDirTests(unittest.TestCase):
    """Per-episode dirs ('<Series>-Folge N...', '<Series> - <episode>') must fold
    into the existing series dir - never inventing a target, never overwriting."""

    def setUp(self):
        self.fs = MemFs()
        self.cfg = make_cfg(self.fs, roots=("SerienHD",))
        self.root = self.fs.join(self.cfg.tv_dir, "SerienHD")
        self.fs.makedirs(self.root)
        add_series_dir(self.fs, self.root, "Himmelstal", ["Himmelstal (1) - a.mkv"])
        self.lines = []

    def test_folge_dir_is_collapsed_into_the_series_dir(self):
        add_series_dir(self.fs, self.root, "Himmelstal-Folge 1_ Die Besucherin", ["f1.mkv", "f1.txt"])
        s = collapse_episode_dirs(self.cfg, self.lines.append, apply=True, fs=self.fs)
        self.assertEqual(s["groups"], 1)
        self.assertEqual(s["moved"], 2)
        self.assertEqual(s["removed_dirs"], 1)
        self.assertTrue(s["verified"])
        self.assertFalse(self.fs.isdir(self.fs.join(self.root, "Himmelstal-Folge 1_ Die Besucherin")))
        self.assertEqual(sorted(self.fs.listdir(self.fs.join(self.root, "Himmelstal"))),
                         ["Himmelstal (1) - a.mkv", "f1.mkv", "f1.txt"])

    def test_dash_dir_is_collapsed_into_the_series_dir(self):
        add_series_dir(self.fs, self.root, "Madita", ["m0.mkv"])
        add_series_dir(self.fs, self.root, "Madita - Der Ausflug", ["m1.mkv"])
        s = collapse_episode_dirs(self.cfg, self.lines.append, apply=True, fs=self.fs)
        self.assertEqual(s["groups"], 1)
        self.assertFalse(self.fs.isdir(self.fs.join(self.root, "Madita - Der Ausflug")))
        self.assertIn(self.fs.join(self.root, "Madita", "m1.mkv"), self.fs.files)

    def test_no_target_means_no_action(self):
        add_series_dir(self.fs, self.root, "Ohne Serie - Der Ausflug", ["x.mkv"])
        s = collapse_episode_dirs(self.cfg, self.lines.append, apply=True, fs=self.fs)
        self.assertEqual(s["groups"], 0)
        self.assertTrue(self.fs.isdir(self.fs.join(self.root, "Ohne Serie - Der Ausflug")))

    def test_skips_file_is_respected(self):
        add_series_dir(self.fs, self.root, "Terra X", ["t.mkv"])
        add_series_dir(self.fs, self.root, "Terra X - History", ["h.mkv"])
        with tempfile.TemporaryDirectory() as tmp:
            skips = os.path.join(tmp, "collapse_skips.txt")
            Path(skips).write_text("Terra X - History\n", encoding="utf-8")
            s = collapse_episode_dirs(self.cfg, self.lines.append, apply=True,
                                      fs=self.fs, skips_path=skips)
        self.assertEqual(s["groups"], 0)
        self.assertTrue(self.fs.isdir(self.fs.join(self.root, "Terra X - History")))

    def test_nested_dir_is_left_alone(self):
        add_series_dir(self.fs, self.root, "Madita", ["m0.mkv"])
        add_series_dir(self.fs, self.root, "Madita - Der Ausflug", ["m1.mkv"])
        self.fs.makedirs(self.fs.join(self.root, "Madita - Der Ausflug", "extra"))
        s = collapse_episode_dirs(self.cfg, self.lines.append, apply=True, fs=self.fs)
        self.assertEqual(s["groups"], 0)
        self.assertTrue(self.fs.isdir(self.fs.join(self.root, "Madita - Der Ausflug")))

    def test_name_collision_is_not_overwritten(self):
        add_series_dir(self.fs, self.root, "Madita", ["same.mkv"])
        add_series_dir(self.fs, self.root, "Madita - Der Ausflug", ["same.mkv"])
        s = collapse_episode_dirs(self.cfg, self.lines.append, apply=True, fs=self.fs)
        self.assertEqual(s["skipped_existing"], 1)
        self.assertEqual(s["errors"], 0)
        self.assertEqual(s["rename_errors"], 0)
        self.assertFalse(s["verified"])
        self.assertTrue(any(ln.startswith("COLLAPSE VERIFY: all 1 entries")
                            for ln in self.lines), self.lines)

    def test_skip_is_not_an_error_and_undo_covers_every_rename(self):
        add_series_dir(self.fs, self.root, "Himmelstal",
                       ["Himmelstal (1) - a.mkv", "same.mkv"])
        add_series_dir(self.fs, self.root, "Himmelstal-Folge 1_ Die Besucherin",
                       ["same.mkv", "f1.mkv"])
        with tempfile.TemporaryDirectory() as tmp:
            undo = os.path.join(tmp, "collapse_undo.txt")
            s = collapse_episode_dirs(self.cfg, self.lines.append, apply=True,
                                      fs=self.fs, undo_path=undo)
            undo_text = Path(undo).read_text(encoding="utf-8")
        self.assertEqual(s["entries_seen"], 2)
        self.assertEqual(s["skipped_existing"], 1)
        self.assertEqual(s["moved"], 1)
        self.assertEqual(s["errors"], 0)
        self.assertEqual(s["rename_errors"], 0)
        self.assertTrue(any(ln.startswith("COLLAPSE VERIFY: all 2 entries")
                            for ln in self.lines), self.lines)
        self.assertIn("f1.mkv", undo_text)
        self.assertNotIn("same.mkv", undo_text)

    def test_size_mismatch_still_records_the_undo_line(self):
        add_series_dir(self.fs, self.root, "Himmelstal", ["same.mkv"])
        add_series_dir(self.fs, self.root, "Himmelstal-Folge 1_ Die Besucherin",
                       ["same.mkv", "f1.mkv"])
        original_rename = self.fs.rename

        def sneaky_rename(s, d):
            original_rename(s, d)
            self.fs.sizes[d] = 4242      # wrong size at the destination

        self.fs.rename = sneaky_rename
        with tempfile.TemporaryDirectory() as tmp:
            undo = os.path.join(tmp, "collapse_undo.txt")
            s = collapse_episode_dirs(self.cfg, self.lines.append, apply=True,
                                      fs=self.fs, undo_path=undo)
            undo_text = Path(undo).read_text(encoding="utf-8")
        self.fs.rename = original_rename
        self.assertEqual(s["rename_errors"], 1)
        self.assertFalse(s["verified"])
        self.assertIn("f1.mkv", undo_text)
        self.assertTrue(any(ln.startswith("COLLAPSE VERIFY: all 2 entries")
                            for ln in self.lines), self.lines)

    def test_dry_run_changes_nothing(self):
        add_series_dir(self.fs, self.root, "Himmelstal-Folge 1_ Die Besucherin", ["f1.mkv"])
        before = (set(self.fs.dirs), set(self.fs.files))
        s = collapse_episode_dirs(self.cfg, self.lines.append, apply=False, fs=self.fs)
        self.assertEqual(s["moved"], 1)
        self.assertEqual((set(self.fs.dirs), set(self.fs.files)), before)


class SingleMovieDirTests(unittest.TestCase):
    def setUp(self):
        self.fs = MemFs()
        self.cfg = make_cfg(self.fs, roots=("DokHD",))
        self.root = self.fs.join(self.cfg.tv_dir, "DokHD")
        self.fs.makedirs(self.root)
        self.lines = []

    def test_identifies_one_movie_with_siblings_and_proposes_short_name(self):
        for name in (
            "Darauf baut die Welt - Keramik",
            "Darauf baut die Welt - Metall",
            "Darauf baut die Welt - Plastik",
        ):
            add_series_dir(self.fs, self.root, name, ["film.mkv", "film.txt", "film.log"])
        groups = single_movie_dir_groups(self.cfg, fs=self.fs)
        self.assertEqual(len(groups), 1)
        group = groups[0]
        self.assertEqual(group["root"], "DokHD")
        self.assertEqual(group["proposed_target"], "Darauf baut die Welt")
        self.assertFalse(group["target_exists"])
        self.assertEqual(
            [item["name"] for item in group["directories"]],
            [
                "Darauf baut die Welt - Keramik",
                "Darauf baut die Welt - Metall",
                "Darauf baut die Welt - Plastik",
            ],
        )
        self.assertEqual(group["directories"][0]["movie"], "film.mkv")
        self.assertEqual(group["directories"][0]["siblings"], 2)

    def test_uses_existing_shorter_directory_as_target(self):
        add_series_dir(self.fs, self.root, "Ein Hauch von Amerika",
                       ["e1.mkv", "e2.mkv"])
        for number, title in ((3, "Schulter an Schulter"), (4, "Vergiss die Amis")):
            add_series_dir(
                self.fs, self.root,
                f"Ein Hauch von Amerika-Folge {number}_ {title}",
                [f"e{number}.mp4"],
            )
        groups = single_movie_dir_groups(self.cfg, fs=self.fs)
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["proposed_target"], "Ein Hauch von Amerika")
        self.assertTrue(groups[0]["target_exists"])
        self.assertIn("Ein Hauch von Amerika", groups[0]["target_options"])

    def test_proposes_common_target_for_hyphenated_and_dash_groups(self):
        for name in (
            "Der Fluch der Chippendales-Showtime",
            "Der Fluch der Chippendales-Geldregen",
            "Der Fluch der Chippendales-Manneskraft",
        ):
            add_series_dir(self.fs, self.root, name, ["film.mp4"])
        for name in (
            "Der Kontinent - Die Zukunft Europas",
            "Der Kontinent - Europa unter dem Eis",
            "Der Kontinent - Die Geburt Europas",
            "Der Kontinent - Die Zähmung Europas",
        ):
            add_series_dir(self.fs, self.root, name, ["film.mkv"])
        groups = {g["proposed_target"]: g for g in single_movie_dir_groups(self.cfg, fs=self.fs)}
        self.assertIn("Der Fluch der Chippendales", groups)
        self.assertIn("Der Kontinent", groups)

    def test_includes_multiple_recordings_of_same_episode(self):
        series = "Der Pathologe - Mörderisches Dublin"
        add_series_dir(
            self.fs, self.root, series,
            ["s01e01.mkv", "s01e02.mkv", "s01e03.mkv"],
        )
        add_series_dir(
            self.fs, self.root, f"{series} Nicht frei von Sünde",
            [f"{series} Nicht frei von Sünde (1_3).mkv"],
        )
        add_series_dir(
            self.fs, self.root, f"{series} Der silberne Schwan",
            [
                f"{series} Der silberne Schwan (2_3).mkv",
                f"{series} Der silberne Schwan (2_3).txt",
                f"{series} Der silberne Schwan (2_3).log",
                f"{series} Der silberne Schwan.mkv",
                f"{series} Der silberne Schwan.txt",
                f"{series} Der silberne Schwan.log",
            ],
        )
        add_series_dir(
            self.fs, self.root, f"{series} Eine Frau verschwindet",
            [f"{series} Eine Frau verschwindet (3_3).mkv"],
        )
        groups = single_movie_dir_groups(self.cfg, fs=self.fs)
        self.assertEqual(len(groups), 1)
        group = groups[0]
        self.assertEqual(group["proposed_target"], series)
        self.assertTrue(group["target_exists"])
        self.assertEqual(len(group["directories"]), 3)
        silver = next(
            item for item in group["directories"] if "silberne" in item["name"]
        )
        self.assertEqual(silver["movie_count"], 2)
        self.assertEqual(len(silver["movies"]), 2)
        self.assertEqual(silver["siblings"], 4)

    def test_colon_title_prefix_beats_shorter_existing_dir(self):
        series = "Über Österreich"
        expedition = "Über Österreich - Die vierte Erkundung"
        add_series_dir(self.fs, self.root, series, ["base1.mkv", "base2.mkv"])
        for direction, part in (("Der Süden", 3), ("Der Norden", 4)):
            dir_name = f"{expedition} {direction}"
            movie = f"{dir_name} ({part}_4).mkv"
            add_series_dir(self.fs, self.root, dir_name, [movie])
            txt_path = self.fs.join(self.root, dir_name, movie[:-4] + ".txt")
            self.fs.texts[txt_path] = f"Title={expedition}: {direction} ({part}/4)\n"
        for direction, part in (("Der Norden", 4), ("Der Osten", 1)):
            dir_name = f"Über Österreich - Die dritte Erkundung - {direction}"
            movie = f"{dir_name} ({part}_4).mkv"
            add_series_dir(self.fs, self.root, dir_name, [movie])
            txt_path = self.fs.join(self.root, dir_name, movie[:-4] + ".txt")
            self.fs.texts[txt_path] = f"Title={dir_name} ({part}/4)\n"
        groups = {g["proposed_target"]: g for g in single_movie_dir_groups(self.cfg, fs=self.fs)}
        self.assertIn(expedition, groups)
        self.assertFalse(groups[expedition]["target_exists"])
        self.assertEqual(len(groups[expedition]["directories"]), 2)
        self.assertIn(series, groups)
        self.assertTrue(groups[series]["target_exists"])
        self.assertEqual(len(groups[series]["directories"]), 2)
        self.assertIn(series, groups[expedition]["target_options"])

    def test_generic_function_word_prefix_is_not_a_group(self):
        add_series_dir(self.fs, self.root, "Mit dem Rad auf Irland", ["film.mkv"])
        add_series_dir(
            self.fs, self.root, "Mit dem Zug von Berlin nach Peking",
            [
                "Mit dem Zug von Berlin nach Peking (1_2).mkv",
                "Mit dem Zug von Berlin nach Peking (2_2).mkv",
            ],
        )
        self.assertEqual(single_movie_dir_groups(self.cfg, fs=self.fs), [])

    def test_llm_optimizer_changes_drops_and_rejects_ungrounded(self):
        add_series_dir(self.fs, self.root, "Mit dem Zug durch", ["a.mkv", "b.mkv"])
        add_series_dir(
            self.fs, self.root, "Mit dem Zug durch die Mongolei", ["film.mkv"]
        )
        for name in ("Darauf baut die Welt - Keramik", "Darauf baut die Welt - Metall"):
            add_series_dir(self.fs, self.root, name, ["film.mkv"])
        for name in ("Alpha - Eins", "Alpha - Zwei"):
            add_series_dir(self.fs, self.root, name, ["film.mkv"])
        groups = single_movie_dir_groups(self.cfg, fs=self.fs)
        self.assertEqual(len(groups), 3)

        def fake_ask(_settings, messages):
            content = messages[1]["content"]
            payload = json.loads(content.split("Gruppen:\n", 1)[1].split("\n\nAntworte", 1)[0])
            reviews = []
            for item in payload:
                proposal = item["vorschlag"]
                if proposal == "Mit dem Zug durch":
                    reviews.append({
                        "index": item["index"], "action": "change",
                        "target": "Mit dem Zug", "grund": "kürzerer Reihenname",
                    })
                elif proposal == "Darauf baut die Welt":
                    reviews.append({
                        "index": item["index"], "action": "drop",
                        "target": "", "grund": "keine gemeinsame Serie",
                    })
                elif proposal == "Alpha":
                    reviews.append({
                        "index": item["index"], "action": "change",
                        "target": "Erfinden", "grund": "frei erfunden",
                    })
                else:
                    reviews.append({"index": item["index"], "action": "keep", "target": "", "grund": ""})
            return json.dumps({"reviews": reviews}, ensure_ascii=False)

        settings = llm_chat.Settings(base_url="https://example.test/v1", model="test-model", rpm=0)
        with patch.object(llm_chat, "_ask", fake_ask):
            optimized = cleanup_module.optimize_single_movie_groups_with_llm(
                groups, self.cfg, self.lines.append, fs=self.fs, settings=settings
            )
        by_target = {group["proposed_target"]: group for group in optimized}
        self.assertIn("Mit dem Zug", by_target)
        self.assertEqual(by_target["Mit dem Zug"]["llm_action"], "change")
        self.assertEqual(by_target["Mit dem Zug"]["id"], "DokHD|Mit dem Zug")
        self.assertNotIn("Darauf baut die Welt", by_target)
        self.assertIn("Alpha", by_target)
        self.assertEqual(by_target["Alpha"]["llm_action"], "keep")

    def test_service_review_uses_only_messages_and_logs_model(self):
        for name in ("Alpha - Eins", "Alpha - Zwei"):
            add_series_dir(self.fs, self.root, name, ["film.mkv"])
        free = llm_client.RemoteRoute("free", "openai", "free")
        paid = llm_client.RemoteRoute("paid", "openai", "remote-review")
        catalog = llm_client.Catalog(1, False, {"chat": (free,)}, paid)
        response = {"choices": [{"message": {"content": '{"reviews":[{"index":1,"action":"drop"}]}'}}],
                    "model": "remote-review"}
        with patch.object(llm_client, "enabled", return_value=True), \
                patch.object(llm_client, "discover", return_value=catalog), \
                patch.object(llm_client, "request", side_effect=[
                    llm_client.ServiceError(429, "quota"), response]) as request, \
                patch.object(llm_chat.Settings, "from_env", side_effect=AssertionError), \
                patch.object(llm_chat, "ChatSession", side_effect=AssertionError):
            result = single_movie_dir_groups(
                self.cfg, fs=self.fs, llm_optimize=True, log=self.lines.append
            )
        self.assertEqual(result, [])
        self.assertEqual([call.args[1]["model"] for call in request.call_args_list], ["free", "paid"])
        operation, payload = request.call_args.args
        self.assertEqual(operation, "chat/completions")
        self.assertEqual(set(payload), {"model", "messages"})
        system, user = payload["messages"]
        self.assertEqual(system["role"], "system")
        self.assertEqual(user["role"], "user")
        self.assertIn("Alpha - Eins", user["content"])
        self.assertNotIn(self.root, user["content"])
        self.assertIn("SINGLE MOVIE LLM FALLBACK: quota", self.lines)
        self.assertTrue(any("model=remote-review" in line for line in self.lines))

    def test_service_review_requires_a_new_quota_failure_for_each_paid_chunk(self):
        for name in ("Alpha - Eins", "Alpha - Zwei"):
            add_series_dir(self.fs, self.root, name, ["film.mkv"])
        groups = single_movie_dir_groups(self.cfg, fs=self.fs) * 11
        free = llm_client.RemoteRoute("free", "openai", "free")
        paid = llm_client.RemoteRoute("paid", "openai", "paid")
        catalog = llm_client.Catalog(1, False, {"chat": (free,)}, paid)
        reply = {"choices": [{"message": {"content": '{"reviews":[]}'}}]}
        with patch.object(llm_client, "enabled", return_value=True), \
                patch.object(llm_client, "discover", return_value=catalog), \
                patch.object(llm_client, "request", side_effect=[
                    llm_client.ServiceError(429, "quota"), reply, reply]) as request:
            cleanup_module.optimize_single_movie_groups_with_llm(groups, self.cfg, self.lines.append, fs=self.fs)
        self.assertEqual([call.args[1]["model"] for call in request.call_args_list], ["free", "paid", "free"])

    def test_service_review_does_not_spend_paid_quota_for_invalid_or_failed_answers(self):
        for name in ("Alpha - Eins", "Alpha - Zwei"):
            add_series_dir(self.fs, self.root, name, ["film.mkv"])
        groups = single_movie_dir_groups(self.cfg, fs=self.fs)
        free = llm_client.RemoteRoute("free", "openai", "free")
        paid = llm_client.RemoteRoute("paid", "openai", "paid")
        catalog = llm_client.Catalog(1, False, {"chat": (free,)}, paid)
        for response in ({"choices": [{"message": {"content": "not JSON"}}]},
                         llm_client.ServiceError(422, "policy"), llm_client.ServiceError(503, "failed")):
            with self.subTest(response=response), \
                    patch.object(llm_client, "enabled", return_value=True), \
                    patch.object(llm_client, "discover", return_value=catalog), \
                    patch.object(llm_client, "request", side_effect=[response]) as request:
                result = single_movie_dir_groups(
                    self.cfg, fs=self.fs, llm_optimize=True, log=self.lines.append
                )
                request.assert_called_once()
                self.assertEqual(request.call_args.args[1]["model"], "free")
                self.assertEqual(result, groups)

    def test_service_failure_keeps_proposals_without_local_retry(self):
        for name in ("Alpha - Eins", "Alpha - Zwei"):
            add_series_dir(self.fs, self.root, name, ["film.mkv"])
        groups = single_movie_dir_groups(self.cfg, fs=self.fs)
        self.assertEqual(len(groups), 1)
        with patch.object(llm_client, "enabled", return_value=True), \
                patch.object(llm_client, "request", side_effect=RuntimeError("offline")) as request, \
                patch.object(llm_chat.Settings, "from_env", side_effect=AssertionError), \
                patch.object(llm_chat, "ChatSession", side_effect=AssertionError):
            result = single_movie_dir_groups(
                self.cfg, fs=self.fs, llm_optimize=True, log=self.lines.append
            )
        request.assert_called_once()
        self.assertEqual(result, groups)
        self.assertTrue(any("keeping algorithmic proposals" in line for line in self.lines))

    def test_llm_optimizer_falls_back_to_paid_after_quota(self):
        add_series_dir(self.fs, self.root, "Mit dem Zug durch", ["a.mkv", "b.mkv"])
        add_series_dir(
            self.fs, self.root, "Mit dem Zug durch die Mongolei", ["film.mkv"]
        )
        groups = single_movie_dir_groups(self.cfg, fs=self.fs)
        self.assertEqual(len(groups), 1)
        seen: list[str] = []

        def fake_ask(settings, messages):
            seen.append(settings.model)
            if settings.model == "free":
                raise llm_chat.RequestError(429, "You exceeded your current quota")
            return json.dumps({"reviews": [
                {"index": 1, "action": "keep", "target": "", "grund": ""}
            ]})

        settings = llm_chat.Settings(base_url="https://example.test/v1", model="free", rpm=0)
        paid = llm_chat.Settings(base_url="https://paid.test/v1", model="paid",
                           api_key="paid-key", rpm=0)
        with patch.object(llm_chat, "_ask", fake_ask), \
                patch.object(llm_chat, "fallback_settings", return_value=paid):
            optimized = cleanup_module.optimize_single_movie_groups_with_llm(
                groups, self.cfg, self.lines.append, fs=self.fs, settings=settings
            )
        self.assertEqual(seen, ["free", "paid"])
        self.assertEqual(len(optimized), 1)
        self.assertTrue(any("SINGLE MOVIE LLM FALLBACK" in line for line in self.lines))

    def test_ignores_dirs_with_multiple_movies_or_nested_dirs(self):
        add_series_dir(self.fs, self.root, "Ein Film", ["a.mkv"])
        add_series_dir(self.fs, self.root, "Zwei Filme", ["a.mkv", "b.mkv"])
        add_series_dir(self.fs, self.root, "Nested", ["a.mkv"])
        self.fs.makedirs(self.fs.join(self.root, "Nested", "extra"))
        groups = single_movie_dir_groups(self.cfg, fs=self.fs)
        self.assertEqual(groups, [])

    def test_title_colon_prefix_proposes_full_series_name(self):
        for name, animal, number in (
            ("Der Bauernhof - Die faszinierende Welt der Tiere Schweine", "Schafe", "1_3"),
            ("Der Bauernhof - Die faszinierende Welt der Tiere Kühe", "Kühe", "2_3"),
        ):
            add_series_dir(self.fs, self.root, name, ["film.mkv"])
        # EPG titles carry the full series before ':' and the episode after it.
        for name, animal in (
            ("Der Bauernhof - Die faszinierende Welt der Tiere Schweine", "Schweine"),
            ("Der Bauernhof - Die faszinierende Welt der Tiere Kühe", "Kühe"),
        ):
            path = self.fs.join(
                self.root, name, "film.txt"
            )
            self.fs.texts[path] = (
                f"Title=Der Bauernhof - Die faszinierende Welt der Tiere: {animal} (1/3)\n"
            )
        groups = single_movie_dir_groups(self.cfg, fs=self.fs)
        self.assertEqual(len(groups), 1)
        self.assertEqual(
            groups[0]["proposed_target"],
            "Der Bauernhof - Die faszinierende Welt der Tiere",
        )

    def test_consolidate_applies_chosen_target_and_records_undo(self):
        add_series_dir(
            self.fs, self.root, "Darauf baut die Welt - Keramik",
            ["keramik.mkv", "keramik.txt"],
        )
        add_series_dir(
            self.fs, self.root, "Darauf baut die Welt - Metall",
            ["metall.mkv", "metall.txt"],
        )
        groups = single_movie_dir_groups(self.cfg, fs=self.fs)
        group = groups[0]
        target = "Darauf baut die Welt"
        with tempfile.TemporaryDirectory() as tmp:
            undo = os.path.join(tmp, "single_undo.txt")
            summary = consolidate_single_movie_dirs(
                self.cfg, self.lines.append, apply=True, fs=self.fs,
                targets={group["id"]: target}, undo_path=undo,
            )
            undo_text = Path(undo).read_text(encoding="utf-8")
        self.assertEqual(summary["moved"], 4)
        self.assertEqual(summary["removed_dirs"], 2)
        self.assertEqual(summary["new_dirs"], 1)
        moved = sorted(self.fs.listdir(self.fs.join(self.root, target)))
        self.assertEqual(moved, ["keramik.mkv", "keramik.txt", "metall.mkv", "metall.txt"])
        self.assertIn("|", undo_text)
        self.assertIn(target, undo_text)

    def test_consolidate_skip_is_not_an_error_and_accounting_stays_clean(self):
        # a same-named entry already in the target is a skip, not an error —
        # the accounting must stay clean without a false VERIFY ERROR
        add_series_dir(self.fs, self.root, "Ein Hauch von Amerika",
                       ["same.mkv", "e1.mkv"])
        add_series_dir(self.fs, self.root,
                       "Ein Hauch von Amerika-Folge 3_ Schulter an Schulter",
                       ["same.mkv"])
        add_series_dir(self.fs, self.root,
                       "Ein Hauch von Amerika-Folge 4_ Vergiss die Amis",
                       ["e4.mkv"])
        with tempfile.TemporaryDirectory() as tmp:
            undo = os.path.join(tmp, "single_undo.txt")
            summary = consolidate_single_movie_dirs(
                self.cfg, self.lines.append, apply=True, fs=self.fs,
                undo_path=undo,
            )
            undo_text = Path(undo).read_text(encoding="utf-8")
        self.assertEqual(summary["entries_seen"], 2)
        self.assertEqual(summary["skipped_existing"], 1)
        self.assertEqual(summary["moved"], 1)
        self.assertEqual(summary["errors"], 0)
        self.assertEqual(summary["rename_errors"], 0)
        self.assertTrue(any(ln.startswith("SINGLE MOVIE VERIFY: all 2 entries")
                             for ln in self.lines), self.lines)
        self.assertIn("e4.mkv", undo_text)
        self.assertNotIn("same.mkv", undo_text)

    def test_consolidate_size_mismatch_still_records_the_undo_line(self):
        add_series_dir(self.fs, self.root, "Ein Hauch von Amerika",
                       ["e1.mkv", "e2.mkv"])
        add_series_dir(self.fs, self.root,
                       "Ein Hauch von Amerika-Folge 3_ Schulter an Schulter",
                       ["e3.mkv"])
        original_rename = self.fs.rename

        def sneaky_rename(s, d):
            original_rename(s, d)
            self.fs.sizes[d] = 4242      # wrong size at the destination

        self.fs.rename = sneaky_rename
        with tempfile.TemporaryDirectory() as tmp:
            undo = os.path.join(tmp, "single_undo.txt")
            summary = consolidate_single_movie_dirs(
                self.cfg, self.lines.append, apply=True, fs=self.fs,
                undo_path=undo,
            )
            undo_text = Path(undo).read_text(encoding="utf-8")
        self.fs.rename = original_rename
        self.assertEqual(summary["rename_errors"], 1)
        self.assertFalse(summary["verified"])
        self.assertIn("e3.mkv", undo_text)
        self.assertTrue(any(ln.startswith("SINGLE MOVIE VERIFY: all 1 entries")
                             for ln in self.lines), self.lines)

    def test_consolidate_subdirectory_is_skipped_not_moved(self):
        # a subdir appearing between scan and apply is left in place and
        # counted as a skip — in apply AND in the dry run
        add_series_dir(self.fs, self.root, "Ein Hauch von Amerika",
                       ["e1.mkv", "e2.mkv"])
        source = "Ein Hauch von Amerika-Folge 3_ Schulter an Schulter"
        add_series_dir(self.fs, self.root, source, ["e3.mkv"])
        self.fs.makedirs(self.fs.join(self.root, source, "extra"))
        crafted = [{
            "id": "DokHD|Ein Hauch von Amerika", "root": "DokHD",
            "proposed_target": "Ein Hauch von Amerika",
            "directories": [{"name": source, "movie": "e3.mkv",
                             "movie_count": 1, "movies": ["e3.mkv"],
                             "siblings": 0}],
        }]
        for apply in (False, True):
            with patch.object(cleanup_module, "single_movie_dir_groups",
                              return_value=crafted):
                summary = consolidate_single_movie_dirs(
                    self.cfg, self.lines.append, apply=apply, fs=self.fs,
                )
            self.assertEqual(summary["skipped_existing"], 1, (apply, summary))
            self.assertEqual(summary["moved"], 1, (apply, summary))
            self.assertEqual(summary["errors"], 0, (apply, summary))
            self.assertEqual(summary["rename_errors"], 0, (apply, summary))
        # the subdir still exists; e3.mkv moved into the target (apply ran last)
        self.assertTrue(self.fs.isdir(self.fs.join(self.root, source, "extra")))
        self.assertIn(self.fs.join(self.root, "Ein Hauch von Amerika", "e3.mkv"),
                      self.fs.files)
        self.assertTrue(self.fs.isdir(self.fs.join(self.root, "Ein Hauch von Amerika")))

    def test_consolidate_selection_ignores_unchosen_groups(self):
        for name in ("Alpha - Eins", "Alpha - Zwei", "Beta - Eins", "Beta - Zwei"):
            add_series_dir(self.fs, self.root, name, ["film.mkv"])
        groups = {g["proposed_target"]: g for g in single_movie_dir_groups(self.cfg, fs=self.fs)}
        summary = consolidate_single_movie_dirs(
            self.cfg, self.lines.append, apply=True, fs=self.fs,
            targets={groups["Alpha"]["id"]: "Alpha Ziel"},
        )
        self.assertEqual(summary["groups"], 1)
        self.assertTrue(self.fs.isdir(self.fs.join(self.root, "Alpha Ziel")))
        self.assertTrue(self.fs.isdir(self.fs.join(self.root, "Beta - Eins")))
        self.assertTrue(self.fs.isdir(self.fs.join(self.root, "Beta - Zwei")))


if __name__ == "__main__":
    unittest.main()
