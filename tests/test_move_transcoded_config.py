"""Tests for configuration paths and platform-native joining."""

import os
import tempfile
import unittest
from pathlib import Path

# The module config path resolves (and seeds) inside the avior config dir:
# keep it in a throwaway directory so the checkout is never written.
os.environ["AVIOR_DEDUP_CONFIG_DIR"] = tempfile.mkdtemp(prefix="avior-movetc-")

import yaml

from avior_dedup.move_transcoded.config import (
    BUNDLED_CONFIG,
    Config,
    default_config_path,
    load_config,
    module_data_dir,
)


class TestFixedPaths(unittest.TestCase):
    def test_module_data_dir_and_config_path(self):
        self.assertTrue(str(module_data_dir()).endswith("move_transcoded"))
        config = default_config_path()
        self.assertTrue(config.endswith(str(Path("move_transcoded") / "config.yaml")))
        self.assertTrue(os.path.isfile(config))

    def test_log_and_plan_file_keys_load(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "c.yaml")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write('log_file: "custom.log"\nplan_file: "plan.txt"\n')
            cfg = load_config(path)
        self.assertEqual(cfg.log_file, "custom.log")
        self.assertEqual(cfg.plan_file, "plan.txt")

    def test_container_config_uses_linux_runtime_paths(self):
        cfg = load_config(default_config_path())
        self.assertEqual(cfg.media_root, "/media")
        self.assertEqual(cfg.plan_file, "/state/moveplan.txt")
        self.assertEqual(cfg.log_file, "/state/transfer.log")
        self.assertEqual(cfg.undo_file, "/state/undo.txt")
        self.assertEqual(cfg.genres["filme"], "FilmeHD/FilmeHD7")
        self.assertEqual(cfg.genres["dok"], "DokHD")
        configured_paths = [
            cfg.media_root,
            cfg.plan_file,
            cfg.log_file,
            cfg.undo_file,
            *cfg.source_dirs.values(),
            *cfg.genres.values(),
        ]
        self.assertTrue(all("\\" not in value for value in configured_paths))
        self.assertEqual(cfg.tv_dir, os.path.join("/media", "tv"))

    def test_known_series_mapping_and_list_forms(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "c.yaml")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("known_series:\n  'Tatort': krimi\n  'Serie ohne Genre':\n")
            cfg = load_config(path)
        self.assertEqual(
            cfg.known_series, {"Tatort": "krimi", "Serie ohne Genre": ""}
        )

        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "c.yaml")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("known_series: [Tatort, Terra X]\n")
            cfg = load_config(path)
        self.assertEqual(cfg.known_series, {"Tatort": "", "Terra X": ""})

    def test_organize_dirs_must_be_directory_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "c.yaml")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write('organize_dirs: ["KrimiHD", "unterhaltung"]\n')
            with self.assertRaises(ValueError) as caught:
                load_config(path)
            self.assertIn("not genre keys", str(caught.exception))

            # a full genre path is fine: its top-level dir is the organize root
            with open(path, "w", encoding="utf-8") as fh:
                fh.write('organize_dirs: ["FilmeHD/FilmeHD7"]\n')
            self.assertEqual(load_config(path).organize_dirs, ["FilmeHD/FilmeHD7"])

    def test_weak_genre_fallback_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "c.yaml")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("weak_genre_fallback: queue\n")
            self.assertEqual(load_config(path).weak_genre_fallback, "queue")

            with open(path, "w", encoding="utf-8") as fh:
                fh.write("weak_genre_fallback: maybe\n")
            with self.assertRaises(ValueError):
                load_config(path)

    def test_known_series_rejects_unknown_genre(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "c.yaml")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("known_series:\n  Tatort: spielshow\n")
            with self.assertRaises(ValueError):
                load_config(path)

    def test_seeded_cooking_rules_upgrade_without_rewriting_user_config(self):
        previous = {
            "series_genre_overrides": {"die 2010er - jahrzehnt der illusionen": "dok",
                                       "zora kocht's einfach": "dok"},
            "title_genre_rules": {"dok": ["zora kocht's einfach", "meine reportage"],
                                  "unterhaltung": []},
            "epg_genre_rules": {"unterhaltung": ["custom format"]},
            "filename_keyword_rules": {"unterhaltung": ["comedy", "kabarett", "show", "zirkus",
                "sketch", "quiz", "talk", "gala", "gipfeltreffen", "liveprogramm", "pratersterne",
                "zirkusfestival", "weltfestival"]},
        }
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.yaml"
            original = yaml.safe_dump(previous)
            path.write_text(original, encoding="utf-8")
            cfg = load_config(path)
            self.assertEqual(cfg.series_genre_overrides["zora kocht's einfach"], "unterhaltung")
            self.assertEqual(cfg.title_genre_rules["dok"], ["meine reportage"])
            self.assertIn("hessen à la carte", cfg.filename_keyword_rules["unterhaltung"])
            self.assertEqual(cfg.epg_genre_rules["unterhaltung"], ["custom format"])
            self.assertEqual(path.read_text(encoding="utf-8"), original)

    def test_defaults_match_the_bundled_yaml(self):
        # a fresh Config() must behave like the bundled default_config.yaml —
        # drift between the two silently changes routing for new installs
        with open(BUNDLED_CONFIG, encoding="utf-8") as fh:
            bundled = yaml.safe_load(fh)

        cfg = Config()

        self.assertEqual(cfg.genres["dok"], bundled["genres"]["dok"])
        self.assertEqual(cfg.organize_dirs, bundled["organize_dirs"])
        self.assertEqual(cfg.pool_min_occurrences, bundled["pool_min_occurrences"])
        self.assertEqual(cfg.flat_series_genres, bundled["flat_series_genres"])
        self.assertEqual(cfg.series_genre_overrides, bundled["series_genre_overrides"])
        self.assertEqual(
            set(cfg.epg_genre_rules), set(bundled["epg_genre_rules"]),
            "EPG rule key sets must match the bundled YAML (incl. serien)",
        )

    def test_windows_defaults_remain_available_for_cli(self):
        from avior_dedup.move_transcoded.config import Config

        cfg = Config()
        self.assertTrue(cfg.media_root.startswith(r"\\"))


if __name__ == "__main__":
    unittest.main()
