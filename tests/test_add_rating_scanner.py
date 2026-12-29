"""Behavioral tests for the add_rating scanner's destructive options.

``clean_nfo_filenames`` must rename the complete sibling set or nothing at
all; ``remove_orphan_md`` must never delete the ``.nfo`` being processed and
must probe video existence case-insensitively.
"""

from __future__ import annotations

import os
import sys
import threading
import xml.etree.ElementTree as ET
from contextlib import contextmanager
from pathlib import Path

import pytest

from avior_dedup.add_rating import cli, processing

from movie_metadata.config import RunConfig

from avior_dedup.add_rating import scanner as scanner_module
from avior_dedup.add_rating.scanner import search_path


def _run(source, tmp_path, monkeypatch, **flags) -> tuple[str, list[str]]:
    """Run search_path over ``source`` with a no-op processing core.

    Returns (output_text, nfo_paths_seen) — addrating2xmlfile is replaced by a
    recorder so no network/API access happens.
    """
    output = tmp_path / "rating_output.txt"
    log = tmp_path / "addrating_test.log"
    seen: list[str] = []

    def fake_processing(nfo_path, outfile, log_file, cfg):
        seen.append(nfo_path)

    monkeypatch.setattr(scanner_module, "addrating2xmlfile", fake_processing)

    cfg = RunConfig()
    cfg.use_plot_similarity = False
    for key, value in flags.items():
        setattr(cfg, key, value)

    search_path(str(source), str(output), cfg, log_file=str(log))
    return output.read_text(encoding="utf-8"), seen


@pytest.mark.parametrize("case", ["missing", "output", "log", "recursive", "empty"])
def test_scan_exit(tmp_path, monkeypatch, case, capsys):
    source = tmp_path / "source"
    if case != "missing":
        source.mkdir()
    out = tmp_path if case == "output" else tmp_path / "out"
    log = tmp_path if case == "log" else tmp_path / "log"
    argv = ["avior-add-rating", str(source), str(out), "--no-use-plot-similarity", "--log-file", str(log)]
    if case == "recursive":
        argv.append("--recursive")

        def walk(path, onerror=None):
            if onerror:
                onerror(PermissionError("denied"))
            return iter(())

        monkeypatch.setattr(os, "walk", walk)
    monkeypatch.setattr(sys, "argv", argv)
    if case == "empty":
        assert cli.main() is None
    else:
        with pytest.raises(SystemExit) as exc:
            cli.main()
        assert exc.value.code == 1
        if case == "recursive":
            assert "Cannot list source directory" in capsys.readouterr().out


def test_fallback_overlaps_next_comparison_but_orders_writes(tmp_path, monkeypatch):
    source = tmp_path / "source"
    source.mkdir()
    for title in ("First", "Second"):
        (source / f"{title}.nfo").write_text(
            f"<movie><title>{title}</title><plot>A longer plot</plot></movie>", encoding="utf-8"
        )
        (source / f"{title}.mkv").touch()
    monkeypatch.setattr(
        scanner_module.os, "walk",
        lambda path, onerror: iter([(path, [], ["First.nfo", "Second.nfo"])]),
    )
    runtime = processing.llm_runtime
    real_scope = runtime.plot_comparison_scope
    local = threading.local()
    second_ready = threading.Event()
    writes = []

    @contextmanager
    def scope(on_fallback, before_write):
        local.fallback = on_fallback

        def ordered_write():
            if local.key == "primary":
                second_ready.set()
            before_write()

        with real_scope(on_fallback, ordered_write):
            yield

    def compare(root, base_path, outfile, log_file, cfg):
        title = root.findtext("title")
        if title == "First":
            local.key = "secondary"
            local.fallback()
            assert second_ready.wait(3), "second primary did not reach its write barrier"
        else:
            local.key = "primary"
        for stream in (outfile, log_file):
            stream.write(f"Compared {title}\n")
        return 1, 0.1, 0, "llm", ""

    def persist(tree, path, *args):
        writes.append(Path(path).stem)
        tree.write(path, encoding="utf-8")
        return True

    monkeypatch.setattr(runtime, "independent_decisions_enabled", lambda: True)
    monkeypatch.setattr(runtime, "plot_comparison_scope", scope)
    monkeypatch.setattr(runtime, "comparison_client_key", lambda: local.key)
    monkeypatch.setattr(runtime, "model_for_client", lambda key, model=None: f"{key}-model")
    monkeypatch.setattr(processing, "compare_nfo_with_external", compare)
    monkeypatch.setattr(processing, "persist_nfo_and_refresh", persist)
    monkeypatch.setattr(processing, "fetch_ratings", lambda **kwargs: {})
    cfg = RunConfig()
    cfg.use_plot_similarity = cfg.recursive = True
    cfg.remove_orphan_md = cfg.clean_nfo_filenames = True
    cfg.enable_rescraping = cfg.update_nfo = False
    cfg.plot_min_words = 1
    cfg.low_score_threshold = 10
    output = tmp_path / "out.txt"
    log = tmp_path / "rating.log"
    assert search_path(str(source), str(output), cfg, log_file=str(log))
    assert writes == ["First", "Second"]
    for title, model in (("First", "secondary-model"), ("Second", "primary-model")):
        root = ET.parse(source / f"{title}.nfo").getroot()
        assert root.findtext("plot_sim_score_model") == model
        assert root.findtext("plot_sim_score") == "0.1000"
    for path in (output, log):
        text = path.read_text(encoding="utf-8")
        assert text.index("Compared First") < text.index("Compared Second") < text.index("Processed 2")


class TestCleanNfoFilenames:
    def test_success_renames_the_whole_sibling_set(self, tmp_path, monkeypatch):
        source = tmp_path / "films"
        source.mkdir()
        for name in ("- Film -.nfo", "- Film -.txt", "- Film -.log",
                     "- Film -.batch.log"):
            (source / name).write_text("x", encoding="utf-8")

        text, seen = _run(source, tmp_path, monkeypatch, clean_nfo_filenames=True)

        # every sibling carries the cleaned name, including .batch.log
        assert sorted(os.listdir(source)) == [
            "Film.batch.log", "Film.log", "Film.nfo", "Film.txt",
        ]
        # the cleaned name is adopted only after the whole set was renamed
        assert seen == [str(source / "Film.nfo")]
        assert "RENAMED FILE:" in text

    def test_conflicting_target_aborts_the_whole_set(self, tmp_path, monkeypatch):
        source = tmp_path / "films"
        source.mkdir()
        for name in ("- Film -.nfo", "- Film -.txt", "- Film -.log"):
            (source / name).write_text("x", encoding="utf-8")
        (source / "Film.txt").write_text("existing", encoding="utf-8")

        text, seen = _run(source, tmp_path, monkeypatch, clean_nfo_filenames=True)

        # nothing renamed: the set keeps its original names
        assert sorted(os.listdir(source)) == [
            "- Film -.log", "- Film -.nfo", "- Film -.txt", "Film.txt",
        ]
        assert (source / "Film.txt").read_text(encoding="utf-8") == "existing"
        # the OLD name is processed — the cleaned .nfo never existed
        assert seen == [str(source / "- Film -.nfo")]
        assert "SKIP RENAME FILE: target already exists" in text
        assert "RENAME SET ABORTED" in text

    def test_rename_failure_rolls_back_the_already_renamed_files(
            self, tmp_path, monkeypatch):
        source = tmp_path / "films"
        source.mkdir()
        for name in ("- Film -.nfo", "- Film -.txt", "- Film -.log"):
            (source / name).write_text("x", encoding="utf-8")

        real_rename = os.rename

        def fail_on_log_rename(src, dst):
            if os.path.basename(dst) == "Film.log":
                raise OSError("simulated rename failure")
            return real_rename(src, dst)

        monkeypatch.setattr(scanner_module.os, "rename", fail_on_log_rename)

        text, seen = _run(source, tmp_path, monkeypatch, clean_nfo_filenames=True)

        # the set is fully rolled back: no half-renamed leftovers
        assert sorted(os.listdir(source)) == [
            "- Film -.log", "- Film -.nfo", "- Film -.txt",
        ]
        assert seen == [str(source / "- Film -.nfo")]
        assert "ERROR renaming file" in text
        assert "RENAME SET ABORTED" in text
        assert "rollback" in text


class TestRemoveOrphanMd:
    @pytest.mark.parametrize("fail", [True, False])
    def test_incomplete_listing(self, tmp_path, monkeypatch, fail):
        source = tmp_path / "source"
        source.mkdir()
        paths = [source / ("Movie." + ext) for ext in ("nfo", "txt", "log", "mkv")]
        for path in paths:
            path.write_bytes(b"original")
        listing = os.listdir
        seen = False

        def limited(directory):
            nonlocal seen
            if str(directory) == str(source):
                if seen:
                    if fail:
                        raise PermissionError("denied")
                    return [path.name for path in paths[:-1]]
                seen = True
            return listing(directory)

        monkeypatch.setattr(os, "listdir", limited)
        monkeypatch.setattr(scanner_module, "addrating2xmlfile", lambda *args: None)
        cfg = RunConfig()
        cfg.remove_orphan_md = True
        cfg.recursive = False
        out = tmp_path / "out"
        result = search_path(str(source), str(out), cfg, str(tmp_path / "log"))
        assert paths[-1].read_bytes() == b"original"
        if fail:
            assert all(p.read_bytes() == b"original" for p in paths)
            assert "Cannot verify video siblings" in out.read_text()
            assert "REMOVED ORPHAN MD" not in out.read_text()
        assert result is not fail

    def test_never_deletes_the_current_nfo(self, tmp_path, monkeypatch):
        source = tmp_path / "films"
        source.mkdir()
        (source / "Movie.nfo").write_text("<movie/>", encoding="utf-8")

        text, seen = _run(source, tmp_path, monkeypatch, remove_orphan_md=True)

        # no video exists, but the .nfo being processed must survive
        assert os.path.isfile(source / "Movie.nfo")
        assert seen == [str(source / "Movie.nfo")]

    def test_removes_genuine_orphans_but_keeps_the_nfo(
            self, tmp_path, monkeypatch):
        source = tmp_path / "films"
        source.mkdir()
        (source / "Movie.nfo").write_text("<movie/>", encoding="utf-8")
        (source / "Movie.txt").write_text("Title=Movie\n", encoding="utf-8")
        (source / "Movie.log").write_text("log\n", encoding="utf-8")

        text, seen = _run(source, tmp_path, monkeypatch, remove_orphan_md=True)

        assert sorted(os.listdir(source)) == ["Movie.nfo"]
        assert "REMOVED ORPHAN MD" in text
        assert seen == [str(source / "Movie.nfo")]

    def test_video_probe_is_case_insensitive(self, tmp_path, monkeypatch):
        # the video's stem casing differs from the .nfo stem: a case-sensitive
        # probe would delete the live .txt/.log next to an existing video
        source = tmp_path / "films"
        source.mkdir()
        (source / "movie.nfo").write_text("<movie/>", encoding="utf-8")
        (source / "movie.txt").write_text("Title=Movie\n", encoding="utf-8")
        (source / "Movie.MKV").write_bytes(b"video")

        text, seen = _run(source, tmp_path, monkeypatch, remove_orphan_md=True)

        assert os.path.isfile(source / "movie.txt")
        assert "REMOVED ORPHAN MD" not in text

    def test_audio_mp2_is_not_a_recording(self, tmp_path, monkeypatch):
        # .mp2 is audio (like .ac3), not a video container: without a video
        # file its metadata is orphaned; the unrelated audio file stays
        source = tmp_path / "films"
        source.mkdir()
        (source / "Movie.nfo").write_text("<movie/>", encoding="utf-8")
        (source / "Movie.txt").write_text("Title=Movie\n", encoding="utf-8")
        (source / "Movie.mp2").write_bytes(b"stream")

        text, seen = _run(source, tmp_path, monkeypatch, remove_orphan_md=True)

        assert sorted(os.listdir(source)) == ["Movie.mp2", "Movie.nfo"]
        assert "REMOVED ORPHAN MD" in text
        assert seen == [str(source / "Movie.nfo")]

    def test_external_mp4_counts_as_recording_and_keeps_sidecars(
            self, tmp_path, monkeypatch):
        # external .mp4 files are valid media-library videos too
        source = tmp_path / "films"
        source.mkdir()
        (source / "Movie.nfo").write_text("<movie/>", encoding="utf-8")
        (source / "Movie.txt").write_text("Title=Movie\n", encoding="utf-8")
        (source / "Movie.mp4").write_bytes(b"video")

        text, seen = _run(source, tmp_path, monkeypatch, remove_orphan_md=True)

        assert os.path.isfile(source / "Movie.txt")
        assert os.path.isfile(source / "Movie.mp4")
        assert "REMOVED ORPHAN MD" not in text
        assert seen == [str(source / "Movie.nfo")]
