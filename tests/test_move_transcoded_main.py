"""Tests for the simplified CLI parser."""

import io
import os
import sys
import tempfile
import unittest
from pathlib import Path

# Building the parser resolves (and seeds) the module config: keep it in a
# throwaway directory so the checkout is never written.
os.environ["AVIOR_DEDUP_CONFIG_DIR"] = tempfile.mkdtemp(prefix="avior-movetc-")

from avior_dedup.move_transcoded.cli import build_parser


class TestParser(unittest.TestCase):
    def test_default_is_dry_run(self):
        args = build_parser().parse_args([])
        self.assertFalse(args.apply)

    def test_apply_flag(self):
        args = build_parser().parse_args(["--apply"])
        self.assertTrue(args.apply)

    def test_undo_flag(self):
        args = build_parser().parse_args(["--undo"])
        self.assertTrue(args.undo)

    def test_reclassify_audit_flag(self):
        self.assertFalse(build_parser().parse_args([]).reclassify_audit)
        args = build_parser().parse_args(["--reclassify-audit"])
        self.assertTrue(args.reclassify_audit)
        self.assertFalse(args.apply)

    def test_reclassify_audit_is_exclusive_with_apply(self):
        with self.assertRaises(SystemExit):
            build_parser().parse_args(["--reclassify-audit", "--apply"])

    def test_reclassify_retry_flag(self):
        args = build_parser().parse_args(["--reclassify-retry", "77", "--apply"])
        self.assertEqual(args.reclassify_retry, "77")
        self.assertTrue(args.apply)
        self.assertEqual(args.reclassify_apply, False)

    def test_reclassify_apply_and_undo_flags(self):
        apply = build_parser().parse_args(["--reclassify-apply", "--apply"])
        self.assertTrue(apply.reclassify_apply)
        self.assertTrue(apply.apply)
        undo = build_parser().parse_args(["--reclassify-undo"])
        self.assertTrue(undo.reclassify_undo)

    def test_reclassify_only(self):
        self.assertIsNone(build_parser().parse_args([]).reclassify_only)
        args = build_parser().parse_args(
            ["--reclassify-audit", "--reclassify-only", "KrimiHD/SOKO,SerienHD/Babylon"]
        )
        self.assertEqual(args.reclassify_only, "KrimiHD/SOKO,SerienHD/Babylon")

    def test_apply_and_undo_are_exclusive(self):
        with self.assertRaises(SystemExit):
            build_parser().parse_args(["--apply", "--undo"])

    def test_subcommand_rejected(self):
        with self.assertRaises(SystemExit):
            build_parser().parse_args(["transfer"])

    def test_genres_default_all(self):
        args = build_parser().parse_args([])
        self.assertEqual(args.genres, "all")

    def test_genres_single_choice(self):
        args = build_parser().parse_args(["--genres", "dok"])
        self.assertEqual(args.genres, "dok")

    def test_genres_comma_list(self):
        args = build_parser().parse_args(["--genres", "serien,krimi"])
        self.assertEqual(args.genres, "serien,krimi")
        args = build_parser().parse_args(["--genres", "dok,serien"])
        self.assertEqual(args.genres, "dok,serien")

    def test_genres_dedup_and_spaces(self):
        args = build_parser().parse_args(["--genres", " serien , serien "])
        self.assertEqual(args.genres, "serien")

    def test_genres_all_accepted(self):
        args = build_parser().parse_args(["--genres", "all"])
        self.assertEqual(args.genres, "all")

    def test_genres_invalid_rejected(self):
        with self.assertRaises(SystemExit):
            build_parser().parse_args(["--genres", "filme"])
        with self.assertRaises(SystemExit):
            build_parser().parse_args(["--genres", "serien,filme"])

    def test_config_default_is_module_config(self):
        from avior_dedup.move_transcoded.config import default_config_path
        args = build_parser().parse_args([])
        self.assertEqual(args.config, default_config_path())
        self.assertTrue(args.config.endswith(str(Path("move_transcoded") / "config.yaml")))

    def test_undo_file_flag(self):
        self.assertIsNone(build_parser().parse_args([]).undo_file)
        args = build_parser().parse_args(["--undo", "--undo-file", "/state/undo_001.txt"])
        self.assertEqual(args.undo_file, "/state/undo_001.txt")

    def test_config_override(self):
        args = build_parser().parse_args(["--config", "config.windows.yaml"])
        self.assertEqual(args.config, "config.windows.yaml")

    def test_merge_duplicates_flag(self):
        self.assertFalse(build_parser().parse_args([]).merge_duplicates)
        args = build_parser().parse_args(["--merge-duplicates"])
        self.assertTrue(args.merge_duplicates)
        self.assertFalse(args.apply)

    def test_merge_duplicates_with_apply(self):
        args = build_parser().parse_args(["--merge-duplicates", "--apply"])
        self.assertTrue(args.merge_duplicates)
        self.assertTrue(args.apply)

    def test_dry_run_flag_accepted_and_is_default(self):
        args = build_parser().parse_args([])
        self.assertFalse(args.apply)
        self.assertFalse(args.dry_run)  # default behaviour, flag only documents it
        explicit = build_parser().parse_args(["--dry-run"])
        self.assertTrue(explicit.dry_run)
        self.assertFalse(explicit.apply)

    def test_dry_run_and_apply_are_exclusive(self):
        with self.assertRaises(SystemExit):
            build_parser().parse_args(["--dry-run", "--apply"])

    def test_audit_with_failed_chunk_and_report_is_success_with_warning(self):
        import contextlib
        from unittest.mock import patch

        from avior_dedup.move_transcoded import reclassify
        from avior_dedup.move_transcoded.cli import main

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state = root / "state"
            state.mkdir()
            config = root / "c.yaml"
            config.write_text(
                f"media_root: '{root.as_posix()}'\n"
                f"log_file: '{state.as_posix()}/transfer.log'\n",
                encoding="utf-8",
            )
            (state / reclassify.REPORT_FILE).write_text('{"rows": []}', encoding="utf-8")
            summary = {"scanned": 1, "failed_chunks": 1, "aborted": 0, "unresolved": 1}
            with patch.object(reclassify, "run_audit", return_value=summary), \
                    patch("avior_dedup.move_transcoded.cli.module_data_dir",
                          return_value=root):
                with contextlib.redirect_stdout(io.StringIO()), \
                        contextlib.redirect_stderr(io.StringIO()):
                    code = main(["--config", str(config), "--reclassify-audit"])
            log_text = (state / "transfer.log").read_text(encoding="utf-8")

        self.assertEqual(code, 0)
        self.assertIn("RECLASSIFY AUDIT: completed with warnings", log_text)

    def test_audit_quota_abort_still_fails(self):
        import contextlib
        from unittest.mock import patch

        from avior_dedup.move_transcoded import reclassify
        from avior_dedup.move_transcoded.cli import main

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state = root / "state"
            state.mkdir()
            config = root / "c.yaml"
            config.write_text(
                f"media_root: '{root.as_posix()}'\n"
                f"log_file: '{state.as_posix()}/transfer.log'\n",
                encoding="utf-8",
            )
            (state / reclassify.REPORT_FILE).write_text('{"rows": []}', encoding="utf-8")
            summary = {"scanned": 1, "failed_chunks": 0, "aborted": 1}
            with patch.object(reclassify, "run_audit", return_value=summary), \
                    patch("avior_dedup.move_transcoded.cli.module_data_dir",
                          return_value=root):
                with contextlib.redirect_stdout(io.StringIO()), \
                        contextlib.redirect_stderr(io.StringIO()):
                    code = main(["--config", str(config), "--reclassify-audit"])

        self.assertEqual(code, 1)

    def test_unwritable_log_path_fails_with_a_message(self):
        # a state dir that cannot be created (here: a FILE in the way) must not
        # end in a traceback on the first log line
        import contextlib
        from avior_dedup.move_transcoded.cli import main

        with tempfile.TemporaryDirectory() as tmp:
            blocker = Path(tmp) / "state"
            blocker.write_text("not a directory", encoding="utf-8")
            config = Path(tmp) / "c.yaml"
            config.write_text(
                f"media_root: '{Path(tmp).as_posix()}'\n"
                f"log_file: '{Path(tmp).as_posix()}/state/transfer.log'\n",
                encoding="utf-8",
            )
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr), contextlib.redirect_stdout(io.StringIO()):
                code = main(["--config", str(config)])

        self.assertEqual(code, 1)
        self.assertIn("cannot write log file", stderr.getvalue())

    def test_module_exit_code_propagates(self):
        # `python -m avior_dedup.move_transcoded` must return main()'s code (broken once:
        # __main__.py discarded it, so failures exited 0).
        import subprocess
        p = subprocess.run(
            [sys.executable, "-m", "avior_dedup.move_transcoded", "--config", "does-not-exist.yaml"],
            capture_output=True, text=True,
        )
        self.assertEqual(p.returncode, 1, p.stderr)


if __name__ == "__main__":
    unittest.main()
