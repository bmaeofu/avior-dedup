from __future__ import annotations

from pathlib import Path
import sys
import json
import subprocess

import pytest

from avior_dedup import cli
from avior_dedup.dedup import scanner

from avior_dedup.dedup.models import FileRecord, SelectionPriority
from avior_dedup.dedup.planner import select_variant_representatives, variant_bucket


def _rec(
    name: str,
    *,
    resolution: int | None = 1080,
    audio_format: str | None = "5.1",
    multichannel: bool | None = True,
    error_count: int = 0,
    log_include_match: bool | None = False,
    video_duration: float = 3600,
    rec_duration: int = 3600,
) -> FileRecord:
    return FileRecord(
        file=name,
        video_exists=True,
        resolution=resolution,
        audio_format=audio_format,
        multichannel=multichannel,
        error_count=error_count,
        log_include_match=log_include_match,
        video_duration=video_duration,
        rec_duration=rec_duration,
    )


def test_variant_bucket_uses_exact_audio_format():
    assert variant_bucket(_rec("hd50.mkv", resolution=1080, audio_format="5.0")) == (1080, "5.0")
    assert variant_bucket(_rec("hd51.mkv", resolution=1080, audio_format="5.1")) == (1080, "5.1")
    assert variant_bucket(_rec("hd20.mkv", resolution=1080, audio_format="2.0")) == (1080, "2.0")
    assert variant_bucket(_rec("unknown.mkv", resolution=None, audio_format=None, multichannel=None)) == (None, "unknown")


@pytest.mark.parametrize("mc", [False, True])
def test_boolean_cannot_identify_audio_layout(mc):
    unknown = _rec("unknown.mkv", audio_format=None, multichannel=mc)
    known = _rec("known.mkv", audio_format="5.1" if mc else "2.0", multichannel=mc)
    assert variant_bucket(unknown) == (1080, "unknown")
    assert len(select_variant_representatives([unknown, known])) == 2

def test_keeps_one_representative_per_resolution_and_audio_bucket():
    records = [
        _rec("hd51_good.mkv", error_count=0),
        _rec("hd51_bad.mkv", error_count=3),
        _rec("hd50.mkv", audio_format="5.0"),
        _rec("hd20.mkv", audio_format="2.0", multichannel=False),
        _rec("sd51.mkv", resolution=720),
    ]

    reps = select_variant_representatives(
        records,
        selection_priorities=[
            SelectionPriority.MULTICHANNEL,
            SelectionPriority.RESOLUTION,
            SelectionPriority.FEWER_ERRORS,
        ],
    )

    assert [r.file for r in reps] == [
        "hd51_good.mkv",
        "hd50.mkv",
        "hd20.mkv",
        "sd51.mkv",
    ]


def test_variant_selection_uses_configured_priority_order():
    a = _rec("a.mkv", error_count=0, log_include_match=True)
    b = _rec("b.mkv", error_count=2, log_include_match=False)

    fewer_first = select_variant_representatives(
        [a, b],
        selection_priorities=[SelectionPriority.FEWER_ERRORS, SelectionPriority.LOG_INCLUDE],
    )
    log_first = select_variant_representatives(
        [a, b],
        selection_priorities=[SelectionPriority.LOG_INCLUDE, SelectionPriority.FEWER_ERRORS],
    )

    assert fewer_first[0].file == "a.mkv"
    assert log_first[0].file == "b.mkv"


def test_unknown_variants_are_separate_buckets():
    records = [
        _rec("unknown.mkv", resolution=None, audio_format=None, multichannel=None),
        _rec("stereo.mkv", audio_format="2.0", multichannel=False),
        _rec("surround.mkv", audio_format="5.0"),
    ]

    assert len(select_variant_representatives(records)) == 3


from avior_dedup.dedup import planner


def test_cli_reuses_probe_for_one_job_only(tmp_path, monkeypatch):
    monkeypatch.setattr(scanner.config, "log_include_terms", lambda: [])
    source = tmp_path / "source"
    videos = []
    for folder in "AB":
        root = source / folder
        root.mkdir(parents=True)
        video = root / "Film.MKV"
        video.write_bytes(b"video")
        videos.append(str(video))
        for suffix in ("log", "txt", "nfo", "plot.txt"):
            (root / f"Film.{suffix}").write_text("no audio")

    starts = []

    def ffprobe(command, **kwargs):
        starts.append(command[-1])
        if height is None:
            raise subprocess.TimeoutExpired(command, 10)
        data = {"format": {"duration": "100"}, "streams": [
            {"codec_type": "video", "height": height}, {"codec_type": "audio", "channels": 6},
        ]}
        return subprocess.CompletedProcess(command, 0, json.dumps(data))

    monkeypatch.setattr(scanner.subprocess, "run", ffprobe)
    for height in (None, 576, 2160):
        starts.clear()
        target = tmp_path / str(height)
        target.mkdir()
        monkeypatch.setattr(sys, "argv", ["avior-dedup", "f", str(source), str(target),
                            "probe.txt", "--duptype", "exact", "--require-videoduration-match"])
        cli.main()
        assert sorted(starts) == videos
        rows = (target / "probe.txt").read_text(encoding="utf-8").splitlines()
        metadata = [line.split("\t")[4:6] for line in rows if "Film.MKV\t" in line and len(line.split("\t")) == 8]
        assert metadata == ([] if height is None else [[str(height), "5.1"]] * 2)

def _films(tmp_path, monkeypatch, split_audio=False):
    monkeypatch.setattr(scanner.config, "log_include_terms", lambda: [])
    monkeypatch.setattr(scanner, "_probe_media", lambda path: (100.0, None, None))
    source = tmp_path / "source"
    for folder, year in zip("ABCD", (1990, 1990, 2020, 2020)):
        directory = source / folder
        directory.mkdir(parents=True)
        layout = "5.0" if split_audio and folder in "AC" else "5.1"
        (directory / "Film.log").write_text(
            f"15:00:02 Start\n15:00:04 Audio: AC3 Audio {layout} / 448 kbps / 48 khz\n"
            "15:00:04 Video: 16:9 / 1280x720 @1,2 MB\n", encoding="utf-8"
        )
        (directory / "Film.mkv").write_bytes(b"video")
        (directory / "Film.txt").write_text(f"Info=Spielfilm Deutschland {year}\n")
        (directory / "Film.nfo").write_text(f"<movie><year>{year}</year></movie>")
    return source


@pytest.mark.parametrize("split,variants,expected", [(False, True, 2), (True, True, 4), (True, False, 2)])
def test_cli_year_variants(tmp_path, monkeypatch, split, variants, expected):
    source = _films(tmp_path, monkeypatch, split)
    target = tmp_path / "reports"
    target.mkdir()
    before = {p: p.read_bytes() for p in source.glob("*/*")}
    argv = ["avior-dedup", "f", str(source), str(target), "dedup_log.txt",
            "--duptype", "semantic", "--require-identical-nfo-year"]
    if variants:
        argv.append("--keep-resolution-audio-variants")
    monkeypatch.setattr(sys, "argv", argv)
    cli.main()
    keep = (target / "keep_dedup_log.txt").read_text(encoding="utf-8")
    main = (target / "dedup_log.txt").read_text(encoding="utf-8")
    losers = [line for line in main.splitlines() if "[DUPLICATE" in line and "Film.mkv" in line]
    assert len(losers) == 4 - expected
    assert keep.count("Film.mkv") == expected
    assert "DIAGNOSTIC: mismatch" not in main
    assert not list(target.glob("*.diag.txt"))
    assert "('720', '5.1'," in main
    if split:
        assert "('720', '5.0'," in main
    matrix = main.split("ATTRIBUTE MATRIX (video files only):", 1)[1].strip().splitlines()
    columns = matrix[0].split()
    ok_row = next(row.split() for row in matrix if row.split()[:1] == ["OK"])
    assert int(ok_row[1 + columns.index("OK")]) == 4
    for pair in ("AB", "CD"):
        assert sum(str(source / d / "Film.mkv") in keep for d in pair) == expected // 2
    assert before == {p: p.read_bytes() for p in source.glob("*/*")}


@pytest.mark.parametrize("mode", ["exact", "case", "both", "semantic", "all"])
@pytest.mark.parametrize("strict", ["nfo", "txt", "combined", "off"])
def test_scanner_plan_boundaries(tmp_path, monkeypatch, mode, strict):
    source = _films(tmp_path, monkeypatch)
    groups, keys = scanner.find_duplicates(
        str(source), duptype=mode, remove_episode_nos=False, semantic_prefixes=[],
        require_identical_nfo_year=strict in ("nfo", "combined"),
        require_identical_txt_year=strict in ("txt", "combined"),
        require_videoduration_match=strict == "combined",
    )
    assert len(groups) == (1 if strict == "off" else 2)
    moves, *_ = planner.build_move_plan(
        groups, str(tmp_path / "out"), str(tmp_path / "errors"), str(tmp_path / "missing"),
        max_errors_when_mc=0, duptype=mode, file_to_groupkey=keys,
        log_fn=lambda line: None, selection_priorities=[SelectionPriority.RESOLUTION],
    )
    losing = {Path(p).parent.name for p in moves}
    assert len(losing) == (3 if strict == "off" else 2)
    if strict != "off":
        assert len(losing & set("AB")) == len(losing & set("CD")) == 1
    assert set(moves) == {str(p) for d in losing for p in (source / d).iterdir()}


def test_directory_local_recorder_log(tmp_path, monkeypatch):
    source = _films(tmp_path, monkeypatch, True)
    for folder in ("B", "D"):
        root = source / folder
        (root / "Film.log").rename(root / "Film.mkv.log")
        (root / "Film.mkv.INFO.log").write_text("Audio: AC3 Audio 5.0\n")
    groups, keys = scanner.find_duplicates(
        str(source), "exact", False, [], require_identical_nfo_year=True,
    )
    assert len(groups) == 2
    moves, counts, *_ = planner.build_move_plan(
        groups, str(tmp_path / "out"), str(tmp_path / "errors"), str(tmp_path / "missing"),
        max_errors_when_mc=0, duptype="exact", file_to_groupkey=keys,
        log_fn=lambda line: None, selection_priorities=[SelectionPriority.RESOLUTION],
        keep_resolution_audio_variants=True,
    )
    assert not moves
    assert sum(counts.values()) == 18
    for folder in ("B", "D"):
        video = str(source / folder / "Film.mkv")
        record, = scanner.get_video_md([video])
        assert record.audio_format == "5.1"
        assert record.resolution == 720


def _make_group_fixture(tmp_path: Path, monkeypatch):
    variants = {
        "hd51_good": dict(resolution=1080, audio_format="5.1", multichannel=True, error_count=0),
        "hd51_bad": dict(resolution=1080, audio_format="5.1", multichannel=True, error_count=3),
        "hd50": dict(resolution=1080, audio_format="5.0", multichannel=True, error_count=0),
        "hd20": dict(resolution=1080, audio_format="2.0", multichannel=False, error_count=0),
        "sd51": dict(resolution=720, audio_format="5.1", multichannel=True, error_count=0),
    }
    logs: list[str] = []
    for name, metadata in variants.items():
        directory = tmp_path / name
        directory.mkdir()
        (directory / "Film.log").write_text("x", encoding="utf-8")
        (directory / "Film.mkv").write_bytes(b"video")
        (directory / "Film.txt").write_text("Info=Test", encoding="utf-8")
        logs.append(str(directory / "Film.log"))

    def fake_get_video_md(files, progress_cb=None, log_fn=None, *, probe):
        for file_path in files:
            name = Path(file_path).parent.name
            metadata = variants[name]
            yield FileRecord(
                file=file_path,
                video_exists=True,
                resolution=metadata["resolution"],
                audio_format=metadata["audio_format"],
                multichannel=metadata["multichannel"],
                error_count=metadata["error_count"],
                video_duration=3600.0,
                rec_duration=3600,
            )

    monkeypatch.setattr(planner, "get_video_md", fake_get_video_md)
    return logs, variants


def _run_variant_plan(tmp_path, monkeypatch, enabled: bool):
    logs, variants = _make_group_fixture(tmp_path, monkeypatch)
    files_to_move, action_counter, *_ = planner.build_move_plan(
        groups=[logs],
        target_root=str(tmp_path / "target"),
        error_target=str(tmp_path / "errors"),
        novideo_target=str(tmp_path / "novideo"),
        max_errors_when_mc=0,
        duptype="exact",
        file_to_groupkey={},
        log_fn=lambda _msg: None,
        selection_priorities=[
            SelectionPriority.MULTICHANNEL,
            SelectionPriority.RESOLUTION,
            SelectionPriority.FEWER_ERRORS,
        ],
        keep_resolution_audio_variants=enabled,
    )
    return files_to_move, action_counter, variants


def test_build_move_plan_variant_option_keeps_each_bucket_and_siblings(tmp_path, monkeypatch):
    files_to_move, _action_counter, _variants = _run_variant_plan(tmp_path, monkeypatch, enabled=True)

    for kept in ("hd51_good", "hd50", "hd20", "sd51"):
        assert not any(str(tmp_path / kept) in path for path in files_to_move)
    assert any(str(tmp_path / "hd51_bad" / "Film.mkv") in path for path in files_to_move)
    assert any(str(tmp_path / "hd51_bad" / "Film.txt") in path for path in files_to_move)


def test_build_move_plan_variant_option_defaults_to_single_keep(tmp_path, monkeypatch):
    files_to_move, _action_counter, variants = _run_variant_plan(tmp_path, monkeypatch, enabled=False)
    kept_dirs = [
        name for name in variants
        if not any(str(tmp_path / name) in path for path in files_to_move)
    ]

    assert len(kept_dirs) == 1


def test_execute_move_plan_logs_exact_audio_format(tmp_path):
    from collections import Counter

    from avior_dedup.dedup.models import MoveAction

    source = tmp_path / "src" / "Film.mkv"
    source.parent.mkdir()
    source.write_bytes(b"video")
    lines: list[str] = []
    planner.execute_move_plan(
        {
            str(source): MoveAction(
                dst_root=str(tmp_path / "dst"),
                action="DUPLICATE",
                group_name="Film",
                resolution=1080,
            )
        },
        source_root=str(tmp_path / "src"),
        mode="m",
        action_counter=Counter(),
        log_fn=lines.append,
        attrs_by_file={str(source): ["5.0", "MC", "DUPLICATE"]},
    )

    assert any("\t5.0\t" in line for line in lines)


def test_job_request_variant_option_defaults_off_and_is_accepted():
    from avior_dedup.server.schemas import JobRequest

    default = JobRequest(mode="f", source="/src", target="/dst")
    enabled = JobRequest(
        mode="f",
        source="/src",
        target="/dst",
        keep_resolution_audio_variants=True,
    )

    assert default.keep_resolution_audio_variants is False
    assert enabled.keep_resolution_audio_variants is True
