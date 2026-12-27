from __future__ import annotations

from pathlib import Path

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

    def fake_get_video_md(files, progress_cb=None, log_fn=None):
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
