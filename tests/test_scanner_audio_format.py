from __future__ import annotations

from pathlib import Path

from avior_dedup.dedup import scanner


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


def test_get_video_md_uses_ffprobe_only_for_missing_log_values(tmp_path, monkeypatch):
    video = tmp_path / "Film.mkv"
    video.write_bytes(b"video")
    log = tmp_path / "Film.log"
    log.write_text(
        "15:00:02 Start\n"
        "15:00:04 Audio: AAC Audio, 48 khz, 256 kbps\n",
        encoding="utf-8",
    )

    calls: list[str] = []

    def fake_probe(path: str):
        calls.append(path)
        return 720, "5.0"

    monkeypatch.setattr(scanner, "get_media_stream_metadata_ffprobe", fake_probe)
    records = scanner.get_video_md([str(video)])

    assert calls == [str(video)]
    assert records[0].resolution == 720
    assert records[0].audio_format == "5.0"
    assert records[0].multichannel is True


def test_get_video_md_does_not_replace_clear_log_values(tmp_path, monkeypatch):
    video = tmp_path / "Film.mkv"
    video.write_bytes(b"video")
    log = tmp_path / "Film.log"
    log.write_text(
        "15:00:02 Start\n"
        "15:00:04 Audio: AC3 Audio 5.1 / 448 kbps / 48 khz\n"
        "15:00:04 Video: 16:9 / 1280x720 @1,2 MB\n",
        encoding="utf-8",
    )

    def fake_probe(path: str):
        raise AssertionError("ffprobe must not be called for clear log values")

    monkeypatch.setattr(scanner, "get_media_stream_metadata_ffprobe", fake_probe)
    records = scanner.get_video_md([str(video)])

    assert records[0].resolution == 720
    assert records[0].audio_format == "5.1"
    assert records[0].multichannel is True
