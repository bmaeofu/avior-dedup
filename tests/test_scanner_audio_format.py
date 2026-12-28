from __future__ import annotations

import json
import subprocess
from unittest.mock import Mock

import pytest

from avior_dedup.dedup import scanner


@pytest.fixture(autouse=True)
def offline_metadata(monkeypatch):
    monkeypatch.setattr(scanner.config, "log_include_terms", lambda: [])


@pytest.mark.parametrize("duration", ["N/A", "NaN", "inf", "0", "-1", None])
def test_bad_duration_preserves_first_usable_streams(monkeypatch, duration):
    payload = {
        "format": {"duration": duration},
        "streams": [
            {"codec_type": "video", "height": "invalid"},
            {"codec_type": "audio"},
            {"codec_type": "video", "height": 1088},
            {"codec_type": "audio", "channel_layout": "5.1(side)"},
            {"codec_type": "video", "height": 720},
            {"codec_type": "audio", "channels": 2},
        ],
    }
    run = Mock(return_value=subprocess.CompletedProcess([], 0, json.dumps(payload)))
    monkeypatch.setattr(scanner.subprocess, "run", run)
    assert scanner._probe_media("Film.mkv") == (None, 1080, "5.1")


def test_invalid_height_preserves_duration_and_channel_count(monkeypatch):
    payload = {
        "format": {"duration": "90.25"},
        "streams": [
            {"codec_type": "video", "height": None},
            {"codec_type": "audio", "channels": 5},
        ],
    }
    run = Mock(return_value=subprocess.CompletedProcess([], 0, json.dumps(payload)))
    monkeypatch.setattr(scanner.subprocess, "run", run)
    assert scanner._probe_media("Film.mkv") == (90.25, None, "5.0")


@pytest.mark.parametrize("failure", [
    subprocess.CompletedProcess([], 0, "{invalid"),
    subprocess.CompletedProcess([], 1, '{"format":{"duration":"120"}}'),
    PermissionError("cannot execute ffprobe"),
    subprocess.TimeoutExpired("ffprobe", 10),
])
def test_failed_probe_cached_only_until_next_job(monkeypatch, tmp_path, failure):
    video = tmp_path / "Film.MkV"
    video.touch()
    run = Mock(side_effect=[
        failure,
        subprocess.CompletedProcess([], 0, '{"format":{"duration":"99.5"}}'),
    ])
    monkeypatch.setattr(scanner.subprocess, "run", run)
    probe = scanner.make_media_probe()
    assert probe(str(video)) == (None, None, None)
    assert probe(str(video)) == (None, None, None)
    assert run.call_count == 1
    assert scanner.make_media_probe()(str(video)) == (99.5, None, None)
    assert run.call_count == 2


def test_get_video_md_refreshes_replaced_video_between_jobs(tmp_path, monkeypatch):
    video = tmp_path / "Film.MkV"
    video.touch()
    run = Mock(side_effect=[
        subprocess.CompletedProcess([], 0, json.dumps({
            "format": {"duration": duration},
            "streams": [{"codec_type": "video", "height": height}],
        }))
        for duration, height in [("100", 720), ("200", 1080)]
    ])
    monkeypatch.setattr(scanner.subprocess, "run", run)
    first, = scanner.get_video_md([str(video)])
    second, = scanner.get_video_md([str(video)])
    assert (first.video_duration, first.resolution) == (100, 720)
    assert (second.video_duration, second.resolution) == (200, 1080)
    assert [call.args[0][-1] for call in run.call_args_list] == [str(video)] * 2


def test_audio_format_reads_5_0_and_5_1_labels():
    lines_50 = [
        "22:14:23 / 00:00:00 (~ 0,00 MB) Start",
        "22:14:24 / 00:00:00 (~ 1,21 MB) PID 6122: AC3 Audio 5.0, 48 khz, 448 kbps",
    ]
    lines_51 = [
        "15:00:02 Start",
        "15:00:04 Audio: AC3 Audio 5.1 / 448 kbps / 48 khz @1,2 MB",
    ]

    assert scanner.get_audio_format_from_log(lines_50) == "5.0"
    assert scanner.get_audio_format_from_log(lines_51) == "5.1"


def test_audio_format_last_start_window_value_wins():
    lines = [
        "20:16:02 / 00:00:00 (~ 0,00 MB) Start Recording",
        "20:16:04 / 00:00:02 (~ 1,69 MB) PID 5106: AC3 Audio Stereo, 48 khz, 448 kbps",
        "20:16:10 / 00:00:08 (~ 8,95 MB) PID 5106: AC3 Audio 5.0, 48 khz, 448 kbps",
        "20:16:20 / 00:00:18 (~ 15,00 MB) PID 5106: AC3 Audio 5.1, 48 khz, 448 kbps",
    ]

    assert scanner.get_audio_format_from_log(lines) == "5.1"


def test_audio_format_uses_elapsed_time_and_ignores_late_change():
    lines = [
        "10:59:51 / 00:00:00 (~ 0,00 MB) Start Recording",
        "10:59:52 / 00:00:00 (~ 0,66 MB) PID 5106: AC3 Audio 5.1, 48 khz, 448 kbps",
        "11:59:04 / 00:59:13 (~ 5058,04 MB) PID 5106: AC3 Audio Stereo, 48 khz, 448 kbps",
    ]

    assert scanner.get_audio_format_from_log(lines) == "5.1"


def test_audio_format_ignores_encoder_parameters_line():
    lines = [
        "10:59:51 / 00:00:00 (~ 0,00 MB) Start Recording",
        "10:59:52 / 00:00:00 (~ 0,66 MB) PID 5106: AC3 Audio 5.1, 48 khz, 448 kbps",
        "Parameters: -n -i /recording/Aschenputtel (AC3,deu).ts "
        "-map 0 -c:v av1_qsv -af pan=7.1|FL=c0|FR=c1 -c:a libopus",
    ]

    assert scanner.get_audio_format_from_log(lines) == "5.1"


def test_audio_format_maps_stereo_and_pair_notation():
    assert scanner.get_audio_format_from_log([
        "15:00:02 Start",
        "15:00:04 Audio: AC3 Audio Stereo / 448 kbps / 48 khz",
    ]) == "2.0"
    assert scanner.get_audio_format_from_log([
        "15:00:02 Start",
        "15:00:04 Audio: AC3 3/2 / 448 kbps / 48 khz",
    ]) == "5.1"
    assert scanner.get_audio_format_from_log([
        "15:00:02 Start",
        "15:00:04 Audio: AC3 2/0 / 448 kbps / 48 khz",
    ]) == "2.0"


def test_audio_format_unknown_without_audio_layout():
    lines = [
        "15:00:02 Start",
        "15:00:04 Audio: AAC Audio, 48 khz, 256 kbps",
    ]
    assert scanner.get_audio_format_from_log(lines) is None


def test_get_video_md_uses_ffprobe_only_for_missing_log_values(tmp_path):
    video = tmp_path / "Film.MkV"
    video.write_bytes(b"video")
    log = tmp_path / "Film.log"
    log.write_text(
        "15:00:02 Start\n"
        "15:00:04 Audio: AAC Audio, 48 khz, 256 kbps\n",
        encoding="utf-8",
    )

    probe = Mock(return_value=(100.0, 720, "5.0"))
    records = scanner.get_video_md([str(log)], probe=probe)

    probe.assert_called_once_with(str(video))
    assert records[0].video_duration == 100.0
    assert records[0].resolution == 720
    assert records[0].audio_format == "5.0"
    assert records[0].multichannel is True


def test_get_video_md_does_not_replace_clear_log_values(tmp_path):
    video = tmp_path / "Film.mkv"
    video.write_bytes(b"video")
    log = tmp_path / "Film.log"
    log.write_text(
        "15:00:02 Start\n"
        "15:00:04 Audio: AC3 Audio 5.1 / 448 kbps / 48 khz\n"
        "15:00:04 Video: 16:9 / 1280x720 @1,2 MB\n",
        encoding="utf-8",
    )

    (tmp_path / "Film.txt").write_text("Duration=00:01:40\n", encoding="utf-8")
    probe = Mock(return_value=(101.5, 1080, "2.0"))
    records = scanner.get_video_md([str(video)], probe=probe)

    probe.assert_called_once_with(str(video))
    assert records[0].video_duration == 101.5
    assert records[0].rec_duration == 100

    assert records[0].resolution == 720
    assert records[0].audio_format == "5.1"
    assert records[0].multichannel is True


def test_log_only_recording_uses_real_duration_without_probe(tmp_path):
    log = tmp_path / "Film.log"
    log.write_text("15:00..16:00\n15:00:02 Start\n15:02:02 Stop\n", encoding="utf-8")
    probe = Mock(side_effect=AssertionError("no video to probe"))
    record, = scanner.get_video_md([str(log)], probe=probe)
    assert record.video_exists is False
    assert record.video_duration is None
    assert record.rec_duration == 120
    probe.assert_not_called()


def test_get_video_md_reads_recorder_compound_log(tmp_path):
    video = tmp_path / "Film.mkv"
    video.write_bytes(b"video")
    (tmp_path / "Film.mkv.log").write_text(
        "15:00:02 Start\n"
        "15:00:04 Audio: AC3 Audio 5.1 / 448 kbps / 48 khz\n"
        "15:00:04 Video: 16:9 / 1280x720 @1,2 MB\n",
        encoding="utf-8",
    )

    probe = Mock(return_value=(100.0, 1080, "2.0"))
    records = scanner.get_video_md([str(video)], probe=probe)
    probe.assert_called_once_with(str(video))

    assert records[0].audio_format == "5.1"
    assert records[0].resolution == 720
    assert records[0].multichannel is True


def test_get_video_md_prefers_plain_log_over_compound_log(tmp_path):
    video = tmp_path / "Film.mkv"
    video.write_bytes(b"video")
    (tmp_path / "Film.mkv.log").write_text(
        "15:00:02 Start\n"
        "15:00:04 Audio: AC3 Audio 5.1 / 448 kbps\n",
        encoding="utf-8",
    )
    (tmp_path / "Film.log").write_text(
        "15:00:02 Start\n"
        "15:00:04 Audio: AC3 Audio 2.0 / 448 kbps\n",
        encoding="utf-8",
    )

    records = scanner.get_video_md([str(video)], probe=lambda path: (100.0, 720, "5.1"))
    assert records[0].resolution == 720
    assert records[0].audio_format == "2.0"
    assert records[0].multichannel is False


def test_get_video_md_ignores_typo_log_and_non_recorder_logs(tmp_path):
    video = tmp_path / "Film.mkv"
    video.write_bytes(b"video")
    # "Filmmkv.log" is the old concatenated-typo candidate; it must never be
    # used as the recording log.
    (tmp_path / "Filmmkv.log").write_text(
        "15:00:02 Start\n15:00:04 Audio: AC3 Audio 2.0\n", encoding="utf-8"
    )
    (tmp_path / "Film.batch.log").write_text(
        "15:00:02 Start\n15:00:04 Audio: AC3 Audio 2.0\n", encoding="utf-8"
    )
    (tmp_path / "Film.mkv.INFO.log").write_text(
        "15:00:02 Start\n15:00:04 Audio: AC3 Audio 2.0\n", encoding="utf-8"
    )
    (tmp_path / "Film.mkv.log").write_text(
        "15:00:02 Start\n15:00:04 Audio: AC3 Audio 5.1\n", encoding="utf-8"
    )

    records = scanner.get_video_md([str(video)], probe=lambda path: (100.0, None, None))
    assert records[0].audio_format == "5.1"


def test_get_video_md_without_recorder_log_has_no_log_metadata(tmp_path):
    video = tmp_path / "Film.mkv"
    video.write_bytes(b"video")
    (tmp_path / "Film.batch.log").write_text(
        "15:00:02 Start\n15:00:04 Audio: AC3 Audio 2.0\n", encoding="utf-8"
    )
    (tmp_path / "Film.mkv.INFO.log").write_text(
        "15:00:02 Start\n15:00:04 Audio: AC3 Audio 2.0\n", encoding="utf-8"
    )

    records = scanner.get_video_md([str(video)], probe=lambda path: (100.0, None, None))
    assert records[0].audio_format is None
    assert records[0].resolution is None
    assert records[0].error_count is None


def test_get_video_md_propagates_unreadable_directory(tmp_path, monkeypatch):
    video = tmp_path / "Film.mkv"
    video.write_bytes(b"video")

    def failing_listdir(path):
        raise OSError("permission denied")

    monkeypatch.setattr("os.listdir", failing_listdir)
    with pytest.raises(OSError, match="permission denied"):
        scanner.get_video_md([str(video)])


@pytest.mark.parametrize("workers", ["1", "4"])
def test_worker_failure_is_not_reported_as_valid_metadata(tmp_path, monkeypatch, workers):
    monkeypatch.setenv("AVIOR_DEDUP_PROBE_WORKERS", workers)
    video = tmp_path / "Film.mkv"
    video.touch()

    def fail(path):
        raise RuntimeError("probe failed")

    with pytest.raises(RuntimeError, match="probe failed"):
        scanner.get_video_md([str(video)], probe=fail)
