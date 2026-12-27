# Dedup Keep Resolution and Audio Variants Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add an opt-in dedup option that keeps one representative for every `(resolution, audio format)` bucket in a duplicate group while applying the configured selection priorities, preserving all selected siblings, and leaving the current single-KEEP behavior unchanged by default.

**Architecture:** Extend dedup metadata with an exact `audio_format` read from the recording `.log` (for example `5.0`, `5.1`, `7.1`, `2.0`), with `ffprobe` only as a fallback when the log is missing or does not provide a clear value. Add bucket and representative-selection helpers beside `select_best_film()` in `dedup/planner.py`. `select_variant_representatives()` groups `FileRecord` values by exact resolution and audio-format label, then calls the existing `select_best_film()` for every bucket so the complete ordered `selection_priorities` list, duration thresholds, and `max_errors_when_mc` are reused unchanged. `build_move_plan()` switches to the list of representatives only when the new option is enabled, and keeps every sibling whose `(directory, stem)` matches any representative.

**Tech Stack:** Python 3.12, pytest, Pydantic/FastAPI, argparse, ffprobe, Vue 3 + TypeScript/Vuetify.

## Global Constraints

- Work only in `C:/repos/avior-dedup`; do not modify `C:/repos/movie_nfo_lib`.
- The new option is off by default and must preserve the existing one-KEEP-per-group behavior when false.
- `.log` values are authoritative for resolution and audio format. Only if resolution or audio format is missing/ambiguous in the log, use `ffprobe` for the missing value; never overwrite a clear log value with ffprobe.
- Audio buckets use the exact normalized log label, not a boolean:
  - `5.0`, `5.1`, `7.1`, etc. stay distinct (`5.0` and `5.1` are different buckets).
  - `Stereo` / `2/0` -> `2.0`.
  - Known channel pairs: `3/2 -> 5.1`, `3/1 -> 4.1`, `2/1 -> 3.1`, `3/0 -> 3.0`.
  - MP2/MP3/MPEG without a layout -> `2.0` per the existing shared parser.
  - Unclear or no recognizable audio line -> `unknown` until ffprobe succeeds.
- Keep `FileRecord.multichannel` as the surround/stereo classification used by the existing `MULTICHANNEL` priority; set it consistently from the resolved audio format when available.
- Every bucket must use the exact configured `selection_priorities` order, including all eight priorities: `multichannel`, `resolution`, `fewer_errors`, `log_include`, `year_match`, `series_marker_completeness`, `closest_duration`, `recording_date`. Do not hard-code a subset.
- Preserve `max_errors_when_mc` and both duration thresholds for every bucket by passing them to `select_best_film()`.
- A kept representative keeps all sibling files in the same `(directory, stem)` set. Other files in the group continue through the existing DUPLICATE/error/no-video logic.
- Every commit message and code comment is in English.

---

### Task 1: Read exact resolution and audio format from the log with ffprobe fallback

**Files:**
- Modify: `src/avior_dedup/dedup/models.py:41-55`
- Modify: `src/avior_dedup/dedup/scanner.py:1-130`, `src/avior_dedup/dedup/scanner.py:510-600`
- Test: `tests/test_scanner_audio_format.py` (create)

**Interfaces:**
- Produces:
  - `FileRecord.audio_format: Optional[str] = None`
  - `get_audio_format_from_log(lines: list[str], max_seconds: int = 25) -> Optional[str]`
  - `get_media_stream_metadata_ffprobe(path: str, timeout: int = 10) -> tuple[Optional[int], Optional[str]]`
- Consumes: existing `ac3_audio_state_from_line`, `get_recording_resolution_from_log`, `get_media_duration_ffprobe`, `FileRecord`.

- [ ] **Step 1: Write the failing metadata tests**

Create `tests/test_scanner_audio_format.py`:

```python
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
```

- [ ] **Step 2: Run the tests and verify they fail**

Run:

```bash
cd C:/repos/avior-dedup
PYTHONPATH="C:/repos/movie_nfo_lib;$PYTHONPATH" .venv/Scripts/python.exe -m pytest tests/test_scanner_audio_format.py -q
```

Expected: failures because `get_audio_format_from_log`, `get_media_stream_metadata_ffprobe`, and `FileRecord.audio_format` do not exist yet.

- [ ] **Step 3: Add `audio_format` and the scanner helpers**

In `src/avior_dedup/dedup/models.py`, add to `FileRecord` after `multichannel`:

```python
    audio_format: Optional[str] = None
```

At the top of `src/avior_dedup/dedup/scanner.py`, import `json` and add the helpers after `get_recording_resolution_from_log()`:

```python
_AUDIO_LAYOUT_RE = re.compile(r"\b([1-9]\.[01])\b")
_AUDIO_STEREO_RE = re.compile(r"\bstereo\b", re.IGNORECASE)
_AUDIO_PAIR_RE = re.compile(r"\b([1-9])\s*/\s*([0-9])\b")
_AUDIO_PAIR_FORMATS = {
    (2, 0): "2.0",
    (2, 1): "3.1",
    (3, 0): "3.0",
    (3, 1): "4.1",
    (3, 2): "5.1",
}
_SLASH_TIME_RE = re.compile(r"/\s*(\d+):(\d+):(\d+)")
_PLAIN_TIME_RE = re.compile(r"^\s*(\d+):(\d+):(\d+)\b")


def _audio_format_from_line(line: str) -> Optional[str]:
    """Return the exact audio layout label from one recorder log line."""
    if _ac3_audio_state_from_line(line) is None:
        return None
    layout = _AUDIO_LAYOUT_RE.search(line)
    if layout is not None:
        return layout.group(1)
    if _AUDIO_STEREO_RE.search(line) is not None:
        return "2.0"
    pair = _AUDIO_PAIR_RE.search(line)
    if pair is not None:
        key = (int(pair.group(1)), int(pair.group(2)))
        return _AUDIO_PAIR_FORMATS.get(key, f"{key[0]}/{key[1]}")
    # MP2/MP3/MPEG are treated as stereo by ac3_audio_state_from_line().
    return "2.0"


def _audio_start_window_lines(lines: list[str], max_seconds: int = 25) -> list[str]:
    """Return lines in the first max_seconds after the recording Start marker."""
    recording_started = False
    plain_start_seconds: Optional[int] = None
    window: list[str] = []
    for line in lines:
        if not recording_started:
            if line.strip().endswith("Start") or "Start Recording" in line:
                recording_started = True
                match = _PLAIN_TIME_RE.search(line)
                if match is not None:
                    h, m, s = (int(part) for part in match.groups())
                    plain_start_seconds = h * 3600 + m * 60 + s
            continue

        match = _SLASH_TIME_RE.search(line)
        if match is not None:
            h, m, s = (int(part) for part in match.groups())
            elapsed = h * 3600 + m * 60 + s
            if plain_start_seconds is not None:
                elapsed -= plain_start_seconds
                if elapsed < 0:
                    elapsed += 86400
        else:
            match = _PLAIN_TIME_RE.search(line)
            if match is None:
                continue
            h, m, s = (int(part) for part in match.groups())
            current = h * 3600 + m * 60 + s
            if plain_start_seconds is None:
                elapsed = current
            else:
                elapsed = current - plain_start_seconds
                if elapsed < 0:
                    elapsed += 86400

        if elapsed > max_seconds:
            break
        window.append(line)
    return window


def get_audio_format_from_log(lines: list[str], max_seconds: int = 25) -> Optional[str]:
    """Return the last readable audio layout from the start window."""
    last_format: Optional[str] = None
    for line in _audio_start_window_lines(lines, max_seconds):
        audio_format = _audio_format_from_line(line)
        if audio_format is not None:
            last_format = audio_format
    if last_format is None:
        for line in lines:
            audio_format = _audio_format_from_line(line)
            if audio_format is not None:
                last_format = audio_format
    return last_format


@functools.lru_cache(maxsize=8192)
def get_media_stream_metadata_ffprobe(
    path: str, timeout: int = 10
) -> tuple[Optional[int], Optional[str]]:
    """Return (height, audio layout) from ffprobe for fallback metadata only."""
    try:
        result = subprocess.run(
            [
                "ffprobe", "-v", "error",
                "-show_entries", "stream=codec_type,width,height,channels,channel_layout",
                "-of", "json", path,
            ],
            capture_output=True, text=True, timeout=timeout,
        )
        data = json.loads(result.stdout or "{}")
    except Exception:
        return None, None

    height: Optional[int] = None
    audio_format: Optional[str] = None
    for stream in data.get("streams", []):
        if stream.get("codec_type") == "video" and height is None:
            raw_height = stream.get("height")
            if isinstance(raw_height, int):
                height = 1080 if raw_height == 1088 else raw_height
        elif stream.get("codec_type") == "audio" and audio_format is None:
            layout = str(stream.get("channel_layout") or "")
            match = _AUDIO_LAYOUT_RE.search(layout)
            if match is not None:
                audio_format = match.group(1)
            elif isinstance(stream.get("channels"), int):
                audio_format = {
                    1: "1.0",
                    2: "2.0",
                    5: "5.0",
                    6: "5.1",
                    8: "7.1",
                }.get(stream["channels"])
    return height, audio_format
```

In `_analyze()` in `scanner.py`, initialize `audio_format = None`, then after the existing log parsing set:

```python
                audio_format = get_audio_format_from_log(lines)
```

After the log block and before constructing `FileRecord`, add the fallback for missing or unclear values:

```python
        if video_filepath and (resolution is None or audio_format is None):
            probed_resolution, probed_audio = get_media_stream_metadata_ffprobe(video_filepath)
            if resolution is None:
                resolution = probed_resolution
            if audio_format is None and probed_audio is not None:
                audio_format = probed_audio
                multichannel = probed_audio not in {"1.0", "2.0"}
```

Pass `audio_format=audio_format` when constructing `FileRecord`. Keep the existing `multichannel` parsing for logs; when the log has a clear audio format (`5.0`, `5.1`, etc.), do not replace it from ffprobe.

- [ ] **Step 4: Run the metadata tests and verify they pass**

Run:

```bash
cd C:/repos/avior-dedup
PYTHONPATH="C:/repos/movie_nfo_lib;$PYTHONPATH" .venv/Scripts/python.exe -m pytest tests/test_scanner_audio_format.py tests/test_scanner_multichannel.py -q
```

Expected: all tests pass.

- [ ] **Step 5: Commit**

```bash
git add src/avior_dedup/dedup/models.py src/avior_dedup/dedup/scanner.py tests/test_scanner_audio_format.py
git commit -m "feat(dedup): extract exact audio format from logs with ffprobe fallback"
```

---

### Task 2: Add resolution/audio bucket representatives

**Files:**
- Modify: `src/avior_dedup/dedup/planner.py:131-170`
- Modify: `tests/test_dedup_variants.py` (create)

**Interfaces:**
- Produces:
  - `variant_bucket(record: FileRecord) -> tuple[int | None, str]`
  - `select_variant_representatives(valid_records: list[FileRecord], max_duration_diff_longer: int = 600, max_duration_diff_shorter: int = 240, selection_priorities: list[SelectionPriority] | None = None, max_errors_when_mc: int | None = None) -> list[FileRecord]`
- Consumes: `FileRecord`, `SelectionPriority`, existing `select_best_film()`.

- [ ] **Step 1: Write the failing helpers/tests**

Create `tests/test_dedup_variants.py`:

```python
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
```

- [ ] **Step 2: Run the tests and verify they fail**

Run:

```bash
cd C:/repos/avior-dedup
PYTHONPATH="C:/repos/movie_nfo_lib;$PYTHONPATH" .venv/Scripts/python.exe -m pytest tests/test_dedup_variants.py -q
```

Expected: collection fails with `ImportError` because `select_variant_representatives` and `variant_bucket` do not exist yet.

- [ ] **Step 3: Implement the helpers in `planner.py`**

Insert after `select_best_film()` in `src/avior_dedup/dedup/planner.py`:

```python
def variant_bucket(record: FileRecord) -> tuple[int | None, str]:
    """Return the (resolution, exact audio format) bucket for a record."""
    if record.audio_format:
        audio = record.audio_format
    elif record.multichannel is True:
        audio = "5.1"
    elif record.multichannel is False:
        audio = "2.0"
    else:
        audio = "unknown"
    return record.resolution, audio


def select_variant_representatives(
    valid_records: list[FileRecord],
    max_duration_diff_longer: int = 600,
    max_duration_diff_shorter: int = 240,
    selection_priorities: list[SelectionPriority] | None = None,
    max_errors_when_mc: int | None = None,
) -> list[FileRecord]:
    """Select the best copy for each exact resolution/audio bucket.

    The configured priority list is applied unchanged inside every bucket.
    """
    buckets: dict[tuple[int | None, str], list[FileRecord]] = {}
    for record in valid_records:
        buckets.setdefault(variant_bucket(record), []).append(record)

    return [
        select_best_film(
            bucket,
            max_duration_diff_longer=max_duration_diff_longer,
            max_duration_diff_shorter=max_duration_diff_shorter,
            selection_priorities=selection_priorities,
            max_errors_when_mc=max_errors_when_mc,
        )
        for bucket in buckets.values()
    ]
```

- [ ] **Step 4: Run the helper tests and verify they pass**

Run the same command from Step 2. Expected: all tests in `tests/test_dedup_variants.py` pass.

- [ ] **Step 5: Commit**

```bash
git add src/avior_dedup/dedup/planner.py tests/test_dedup_variants.py
git commit -m "feat(dedup): select representatives per resolution and exact audio bucket"
```

---

### Task 3: Apply the option in `build_move_plan` with sibling preservation

**Files:**
- Modify: `src/avior_dedup/dedup/planner.py:274-640`
- Test: `tests/test_dedup_variants.py`

**Interfaces:**
- Produces: `build_move_plan(..., keep_resolution_audio_variants: bool = False)`
- Consumes: `variant_bucket`, `select_variant_representatives`, existing `select_best_film`, `determine_keep_reason`.

- [ ] **Step 1: Add failing plan integration tests**

Append to `tests/test_dedup_variants.py`:

```python
from pathlib import Path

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
```

- [ ] **Step 2: Run the tests and verify they fail**

Run:

```bash
cd C:/repos/avior-dedup
PYTHONPATH="C:/repos/movie_nfo_lib;$PYTHONPATH" .venv/Scripts/python.exe -m pytest tests/test_dedup_variants.py -q
```

Expected: failures with `TypeError: build_move_plan() got an unexpected keyword argument 'keep_resolution_audio_variants'`.

- [ ] **Step 3: Add the parameter and representative map to `build_move_plan`**

Add `keep_resolution_audio_variants: bool = False` as the last parameter of `build_move_plan()`.

Replace the single selection at `src/avior_dedup/dedup/planner.py:505-527` with:

```python
        if keep_resolution_audio_variants:
            representatives = select_variant_representatives(
                valid_records,
                max_duration_diff_longer=max_duration_diff_longer,
                max_duration_diff_shorter=max_duration_diff_shorter,
                selection_priorities=selection_priorities,
                max_errors_when_mc=max_errors_when_mc,
            )
        else:
            representatives = [
                select_best_film(
                    valid_records,
                    max_duration_diff_longer=max_duration_diff_longer,
                    max_duration_diff_shorter=max_duration_diff_shorter,
                    selection_priorities=selection_priorities,
                    max_errors_when_mc=max_errors_when_mc,
                )
            ]

        kept_by_key: dict[tuple[str, str], FileRecord] = {}
        for representative in representatives:
            representative_stem = stem_map.get(
                representative.file,
                match_suffix(os.path.basename(representative.file))[0],
            )
            representative_dir = os.path.dirname(representative.file)
            kept_by_key.setdefault((representative_dir, representative_stem), representative)
```

Replace the KEEP lookup in the `for r in records:` loop with:

```python
            src = r.file
            group_name = get_group_name(src, duptype, file_to_groupkey)
            src_stem = stem_map.get(src, match_suffix(os.path.basename(src))[0])
            src_dir = dir_map.get(src, os.path.dirname(src))
            rep = kept_by_key.get((src_dir, src_stem))

            if rep is not None:
```

Compute the keep reason against the same bucket when the option is enabled:

```python
                    if keep_resolution_audio_variants:
                        competitors = [
                            candidate
                            for candidate in valid_records
                            if candidate.file != rep.file
                            and variant_bucket(candidate) == variant_bucket(rep)
                        ]
                    else:
                        competitors = [
                            candidate for candidate in valid_records if candidate.file != rep.file
                        ]

                    reason = determine_keep_reason(
                        rep,
                        competitors,
                        selection_priorities or DEFAULT_SELECTION_PRIORITIES,
                        max_errors_when_mc,
                        max_duration_diff_longer,
                        max_duration_diff_shorter,
                    )
```

Keep the existing action/label calculation and duplicate branch unchanged. The `rep` variable now comes from `kept_by_key` and supplies the representative's resolution, audio, duration, and error fields for KEEP logging.

- [ ] **Step 4: Run the plan tests and verify they pass**

Run:

```bash
cd C:/repos/avior-dedup
PYTHONPATH="C:/repos/movie_nfo_lib;$PYTHONPATH" .venv/Scripts/python.exe -m pytest tests/test_dedup_variants.py tests/test_select_best_film.py tests/test_dedup_move_plan.py tests/test_scanner_strict_options.py -q
```

Expected: all selected tests pass, including both new variant plan tests and existing default single-KEEP tests.

- [ ] **Step 5: Commit**

```bash
git add src/avior_dedup/dedup/planner.py tests/test_dedup_variants.py
git commit -m "feat(dedup): keep one copy per resolution and audio variant"
```

---

### Task 4: Wire the option through CLI, API, server, reporting, and UI

**Files:**
- Modify: `src/avior_dedup/cli.py:42-80`, `src/avior_dedup/cli.py:155-240`
- Modify: `src/avior_dedup/server/schemas.py:8-39`
- Modify: `src/avior_dedup/server/server.py:192-205`, `src/avior_dedup/server/server.py:260-280`
- Modify: `src/avior_dedup/dedup/reporting.py:40-65`
- Modify: `frontend/src/types.ts`
- Modify: `frontend/src/components/JobForm.vue:46-88`, template near `Selection priorities`
- Modify: `docs/selection-priorities.md`
- Test: `tests/test_dedup_variants.py`

**Interfaces:**
- Produces:
  - CLI flag `--keep-resolution-audio-variants`
  - `JobRequest.keep_resolution_audio_variants: bool = False`
  - server passes `req.keep_resolution_audio_variants` to `build_move_plan()`
  - form field `keep_resolution_audio_variants`

- [ ] **Step 1: Add schema and default-value tests**

Append to `tests/test_dedup_variants.py`:

```python
from avior_dedup.server.schemas import JobRequest


def test_job_request_variant_option_defaults_off_and_is_accepted():
    default = JobRequest(mode="f", source="/src", target="/dst")
    enabled = JobRequest(
        mode="f",
        source="/src",
        target="/dst",
        keep_resolution_audio_variants=True,
    )

    assert default.keep_resolution_audio_variants is False
    assert enabled.keep_resolution_audio_variants is True
```

- [ ] **Step 2: Run the schema test and verify it fails**

Run:

```bash
cd C:/repos/avior-dedup
PYTHONPATH="C:/repos/movie_nfo_lib;$PYTHONPATH" .venv/Scripts/python.exe -m pytest tests/test_dedup_variants.py::test_job_request_variant_option_defaults_off_and_is_accepted -q
```

Expected: fails because `JobRequest` has no `keep_resolution_audio_variants` field.

- [ ] **Step 3: Update backend and CLI plumbing**

In `src/avior_dedup/server/schemas.py`, add to `JobRequest` after `selection_priorities`:

```python
    keep_resolution_audio_variants: bool = False
```

In `src/avior_dedup/cli.py`, add after `--selection-priorities`:

```python
    parser.add_argument(
        "--keep-resolution-audio-variants",
        action="store_true",
        help="Keep one copy per resolution and audio format (for example 2.0, 5.0, 5.1) inside a duplicate group",
    )
```

Add the parameter print in the `PARAMETERS` block:

```python
    print(f"  Keep res/audio variants: {'yes' if args.keep_resolution_audio_variants else 'no'}")
```

Pass the option to `build_move_plan()`:

```python
        keep_resolution_audio_variants=args.keep_resolution_audio_variants,
```

In `src/avior_dedup/server/server.py`, pass the request field to `build_move_plan()`:

```python
            keep_resolution_audio_variants=req.keep_resolution_audio_variants,
```

Add it to the `_Args` class used by reporting:

```python
            keep_resolution_audio_variants = req.keep_resolution_audio_variants
```

In `src/avior_dedup/dedup/reporting.py`, add to the `summary_lines` parameter block:

```python
        f"  Keep res/audio variants: {'yes' if getattr(args, 'keep_resolution_audio_variants', False) else 'no'}",
```

- [ ] **Step 4: Update frontend form and types**

In `frontend/src/types.ts`, add to `JobRequest`:

```ts
  keep_resolution_audio_variants: boolean
```

In `frontend/src/components/JobForm.vue`, add to the reactive initial form:

```ts
  keep_resolution_audio_variants: false,
```

Insert this checkbox before the `<!-- Selection priorities -->` divider:

```vue
      <v-row dense class="mt-1">
        <v-col cols="12" md="6">
          <v-checkbox
            v-model="form.keep_resolution_audio_variants"
            label="Keep one copy per resolution and audio format"
            density="compact"
            hide-details
          />
        </v-col>
      </v-row>
```

In `docs/selection-priorities.md`, replace the opening sentence with:

```markdown
Without `--keep-resolution-audio-variants`, every duplicate group is reduced to
exactly **one kept copy**; everything else is moved out. With the option, the
group keeps one representative per `(resolution, audio format)` bucket. Each
bucket still uses the complete priority list below, `max_errors_when_mc`, and
the duration window.
```

- [ ] **Step 5: Run tests and verify the CLI surface**

Run:

```bash
cd C:/repos/avior-dedup
PYTHONPATH="C:/repos/movie_nfo_lib;$PYTHONPATH" .venv/Scripts/python.exe -m pytest tests/test_dedup_variants.py tests/test_select_best_film.py tests/test_dedup_move_plan.py -q
PYTHONPATH="C:/repos/movie_nfo_lib;$PYTHONPATH" .venv/Scripts/python.exe -m avior_dedup --help | grep -- "--keep-resolution-audio-variants"
```

Expected: tests pass, and the help output contains `--keep-resolution-audio-variants`.

- [ ] **Step 6: Commit**

```bash
git add src/avior_dedup/cli.py src/avior_dedup/server/schemas.py src/avior_dedup/server/server.py src/avior_dedup/dedup/reporting.py frontend/src/types.ts frontend/src/components/JobForm.vue docs/selection-priorities.md tests/test_dedup_variants.py
git commit -m "feat(dedup): expose resolution and audio variant option"
```

---

### Task 5: Final regression verification

**Files:**
- Verify: `src/avior_dedup/dedup/scanner.py`, `src/avior_dedup/dedup/planner.py`, tests, frontend.

- [ ] **Step 1: Run focused dedup suites**

Run:

```bash
cd C:/repos/avior-dedup
PYTHONPATH="C:/repos/movie_nfo_lib;$PYTHONPATH" .venv/Scripts/python.exe -m pytest \
  tests/test_scanner_audio_format.py \
  tests/test_scanner_multichannel.py \
  tests/test_dedup_variants.py \
  tests/test_select_best_film.py \
  tests/test_dedup_move_plan.py \
  tests/test_dedup_year_match.py \
  tests/test_dedup_log_include.py \
  tests/test_scanner_strict_options.py \
  tests/test_scanner_duplicates.py \
  tests/test_scanner_nfo_year.py -q
```

Expected: all tests pass.

- [ ] **Step 2: Verify TypeScript build**

Run:

```bash
cd C:/repos/avior-dedup/frontend
npm run build
```

Expected: `vue-tsc` and Vite complete with exit code 0.

- [ ] **Step 3: Check working tree and report**

Run:

```bash
cd C:/repos/avior-dedup
git status --short
```

Expected: only intended files are tracked/changed; no temporary scripts or cache files remain.
