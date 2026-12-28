from __future__ import annotations

import json
import math
import os
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor, as_completed
import functools
import unicodedata
import datetime
import time
import logging
from typing import Callable, Optional, Tuple

from avior_dedup import config
from avior_dedup.dedup.io_utils import read_text
from avior_dedup.dedup.models import FileRecord, GroupKeys
from avior_dedup.dedup.normalize import _TRAILING_YEAR_RE, normalize_film_name
from movie_metadata.recording_log import (
    ac3_audio_state_from_line as _ac3_audio_state_from_line,
    count_errors,
    is_multichannel_from_log,
)
from movie_metadata.suffixes import ALL_SUFFIXES, VIDEO_SUFFIXES, match_suffix

_Recording = tuple[str, str]
_RECORDER_LOG_SUFFIXES = (".log", *(ext + ".log" for ext in VIDEO_SUFFIXES))


def recording_key(path: str) -> tuple[str, str]:
    """Return the identity of one recording: (directory, exact stem).

    The stem is the exact-spelling base name produced by ``match_suffix``;
    two files belong to the same recording only when they share both the
    directory and that stem.
    """
    return os.path.dirname(path), match_suffix(os.path.basename(path))[0]


def _recording_seed(paths: list[str]) -> str:
    """Return the representative path of a recording.

    Preference order: plain ``<stem>.log``, then any other log variant, then
    the video, then any remaining file; lexically first within each tier.
    """
    def _rank(path: str) -> tuple[int, str]:
        suffix = (match_suffix(os.path.basename(path))[1] or "").lower()
        if suffix == ".log":
            tier = 0
        elif suffix.endswith(".log"):
            tier = 1
        elif suffix in VIDEO_SUFFIXES:
            tier = 2
        else:
            tier = 3
        return tier, os.path.basename(path)

    return min(paths, key=_rank)


def _canonical_case_key(name: str) -> str:
    """Return a Unicode-normalized key for case-insensitive filename grouping."""
    return unicodedata.normalize("NFKC", name).casefold()

def _hms_to_seconds(hms: str) -> int:
    h, m, s = map(int, hms.split(":"))
    return h * 3600 + m * 60 + s


def _hm_to_seconds(hm: str) -> int:
    h, m = map(int, hm.split(":"))
    return h * 3600 + m * 60


def _format_seconds_hhmmss(seconds: float) -> str:
    total = int(round(seconds))
    hours = total // 3600
    minutes = (total % 3600) // 60
    secs = total % 60
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"





def _recording_lines(lines: list[str]) -> list[str]:
    """Return all lines from the first recording Start until the corresponding Stop.

    This extracts the full recording block (used for video resolution detection),
    not just the initial start window.
    """
    plain_time_re = re.compile(r"^\s*(\d+):(\d+):(\d+)\b")
    recording_started = False
    block_lines: list[str] = []

    for line in lines:
        if not recording_started:
            if line.strip().endswith("Start") or "Start Recording" in line:
                recording_started = True
                block_lines.append(line)
            continue

        block_lines.append(line)
        if line.strip().endswith("Stop") or re.search(r"\bStop\b", line):
            break

    return block_lines




def _video_resolution_from_line(line: str) -> Optional[int]:
    """Extract normalized vertical resolution from a video line (e.g. 1080, 720)."""
    if "video" not in line.lower():
        return None
    m = re.search(r"\b(\d{3,5})x(\d{3,5})\b", line)
    if not m:
        return None
    height = int(m.group(2))
    if height == 1088:
        return 1080
    return height


def get_recording_resolution_from_log(lines: list[str], max_seconds: int = 15) -> Optional[int]:
    """Return the last detected video resolution from the full recording block.

    Video resolution detection uses the entire recording block (from Start to
    Stop) rather than the short start window. The start window remains the
    authoritative source for audio/multichannel detection.
    """
    recording_block = _recording_lines(lines)
    last_resolution: Optional[int] = None
    for line in recording_block:
        res = _video_resolution_from_line(line)
        if res is not None:
            last_resolution = res
    return last_resolution


_AUDIO_LAYOUT_RE = re.compile(r"\b([1-9]\.[01])\b")
_AUDIO_STEREO_RE = re.compile(r"\bstereo\b", re.IGNORECASE)
_AUDIO_STREAM_LINE_RE = re.compile(
    r"(?:\bPID\s+\d+:[^\r\n]*\bAudio\b|\bAudio\s*:)",
    re.IGNORECASE,
)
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
    if _AUDIO_STREAM_LINE_RE.search(line) is None:
        return None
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
            # The slash time already is elapsed recording time, not wall clock.
            h, m, s = (int(part) for part in match.groups())
            elapsed = h * 3600 + m * 60 + s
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
    """Return the last readable audio layout from the recording start window."""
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

# -----------------------------
# ffprobe
# -----------------------------

MediaProbe = Callable[[str], tuple[float | None, int | None, str | None]]


def make_media_probe() -> MediaProbe:
    """Share results, including failed probes, only within the current job."""
    return functools.lru_cache(maxsize=None)(_probe_media)


def _probe_media(path: str, timeout: int = 10) -> tuple[float | None, int | None, str | None]:
    """Read duration, video height and audio layout in one ffprobe invocation."""
    try:
        result = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration:stream=codec_type,height,channels,channel_layout",
                "-of",
                "json",
                path,
            ],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        if result.returncode:
            return None, None, None
        data = json.loads(result.stdout)
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return None, None, None
    if not isinstance(data, dict):
        return None, None, None

    duration = None
    media_format = data.get("format")
    if isinstance(media_format, dict):
        raw_duration = media_format.get("duration")
        if isinstance(raw_duration, (str, int, float)) and not isinstance(raw_duration, bool):
            try:
                seconds = float(raw_duration)
            except (ValueError, OverflowError):
                pass
            else:
                if math.isfinite(seconds) and seconds > 0:
                    duration = seconds

    height: Optional[int] = None
    audio_format: Optional[str] = None
    streams = data.get("streams")
    if not isinstance(streams, list):
        return duration, None, None
    for stream in streams:
        if not isinstance(stream, dict):
            continue
        if stream.get("codec_type") == "video" and height is None:
            raw_height = stream.get("height")
            if type(raw_height) is int and raw_height > 0:
                height = 1080 if raw_height == 1088 else raw_height
        elif stream.get("codec_type") == "audio" and audio_format is None:
            layout = stream.get("channel_layout")
            match = _AUDIO_LAYOUT_RE.search(layout) if isinstance(layout, str) else None
            if match is not None:
                audio_format = match.group(1)
            elif type(stream.get("channels")) is int:
                audio_format = {
                    1: "1.0",
                    2: "2.0",
                    5: "5.0",
                    6: "5.1",
                    8: "7.1",
                }.get(stream["channels"])
        if height is not None and audio_format is not None:
            break
    return duration, height, audio_format

# -----------------------------
# Log Parsing
# -----------------------------
def log_matches_include_terms(content: str, terms: list[str] | None = None) -> bool:
    """Return True when the log text contains a configured log_include term.

    Terms come from avior-go's MongoDB collection ``Avior.log_include``. A match
    means avior-go marks this recording as the replaceable one.
    """
    if terms is None:
        terms = config.log_include_terms()
    if not terms:
        return False
    lowered = content.lower()
    return any(term.lower() in lowered for term in terms if term)


def _truncate_log(content: str) -> str:
    """Entfernt den Statistik-/Nachlaufteil, inkl. avior-go Zusatzdaten."""
    cut_markers = ("Removed Filler Data", "Total Size", "avior-go info", "avior-go")
    cut_idx = len(content)
    found = False
    for marker in cut_markers:
        idx = content.find(marker)
        if idx != -1 and idx < cut_idx:
            cut_idx = idx
            found = True
    if found:
        return content[:cut_idx]
    return content


def get_real_rec_time_from_log(content: str) -> Optional[int]:
    
    # 1. Format 2 Stop-Zeile  z. B. "23:34:11 / 01:33:27 (~ ...) Stop"
    #    Zweite Gruppe ist die laufende Aufnahmedauer → direkt verwenden
    stop_match = re.findall(
        r'\d{1,2}:\d{2}:\d{2}\s*/\s*(\d{1,2}:\d{2}:\d{2})\s*\(~[^)]*\)\s*Stop',
        content,
        re.IGNORECASE
    )
    if stop_match:
        return _hms_to_seconds(stop_match[-1])

    # 2. Format 1 Start/Stop-Zeilen  z. B. "01:30:02 Start" / "03:29:59 Stop"
    start = re.search(r'^(\d{1,2}:\d{2}:\d{2})\s+Start\s*$', content, re.MULTILINE)
    stops = re.findall(r'^(\d{1,2}:\d{2}:\d{2})\s+Stop\s*$', content, re.MULTILINE)

    if start and stops:
        start_s = _hms_to_seconds(start.group(1))
        stop_s = _hms_to_seconds(stops[-1])
        if stop_s < start_s:
            stop_s += 86400
        return stop_s - start_s

    return None

def get_epg_duration(path: str, content: str) -> Optional[int]:
    base = os.path.splitext(path)[0]

    txt_file = base + ".txt"
    if os.path.exists(txt_file):
        txt = read_text(txt_file)
        if txt:
            m = re.search(r'Duration\s*=\s*(\d{1,2}:\d{2}:\d{2})', txt)
            if m:
                return _hms_to_seconds(m.group(1))

    r"""
    Beispiel Format 1:
    Das Erste HD (AC3,deu) 04.01.2019
    I:\Recording\Afrika ruft nach dir_2019-01-04-03-38-00-Das Erste HD (AC3,deu).ts
    Device: Digital Devices DVB-S/S2 Tuner 2 (2)
    EventID: 45364, PDC: 0x208E8
    Timer Name: Afrika ruft nach Dir - Spielfilm Deutschland/Österreich 2012
    Timer Start: 04.01.2019 03:38:00
    Timer Duration: 01:35:00 (95 min. incl. 2 min. lead time, 0 min. follow-up time)
    Timer Options: Teletext=0, DVB Subtitles=0, All Audio Tracks=0, Adjust PAT/PMT=1, EIT EPG Data=0, Transponder Dump=0
    Timer Source: Webinterface
    Monitoring Mode: Start/stop by running status

    Falls das Wort "Timer Duration: am Anfang der Zeile steht, kann die Dauer direkt aus der Klammer extrahiert werden. Ansonsten muss die EPG-Sendezeit (Format 1 oder 2) geparst werden.
    lead und follow up time mussen abgezogen werden Siehe (95 min. incl. 2 min. lead time, 0 min. follow-up time)
    """
    # 1. EPG-Sendezeit  aus  "Timer Duration: 01:35:00 (95 min. incl. 2 min. lead time, 0 min. follow-up time)"
    m = re.search(r'^\s*Timer Duration:\s*\d{1,2}:\d{2}:\d{2}\s*\((\d+)\s*min\.\s*incl\.\s*(\d+)\s*min\.\s*lead time,\s*(\d+)\s*min\.\s*follow-up time\)', content, re.MULTILINE)
    if m:   
        total_min = int(m.group(1))
        lead_min = int(m.group(2))
        follow_up_min = int(m.group(3))
        return (total_min - lead_min - follow_up_min) * 60  

    r"""
    Beispiel Format 2:
    arte HD 01.08.2011

    Autopiloten
    01:35..03:20

    Spielfilm Deutschland 2007

    Auf den Schnellstraßen des Ruhrgebiets kreuzen sich die Wege von vier Menschen, die versuchen, ihrem längst verlorenen Wunschbild zu entsprechen.

    01:30:02 Start
    01:30:04 Video: 16:9 / 1280x720 @0,7 MB
    01:30:04 Audio: AC3 2/0 / 256 kbps / 48 khz @0,7 MB
    03:29:59 Stop

    Total Size 10642,0 MB (11158992148 Bytes)

    In diesem Fall muss die Dauer aus der Zeile :"01:35..03:20" berechnet werden
    """

    # 1. EPG-Sendezeit  z. B. "01:35..03:20"
    m = re.search(r'^\s*(\d{1,2}:\d{2})\s*\.\.\s*(\d{1,2}:\d{2})\s*$', content, re.MULTILINE)
    if m:
        start_s = _hm_to_seconds(m.group(1))
        stop_s = _hm_to_seconds(m.group(2))
        if stop_s < start_s:
            stop_s += 86400
        total_s = stop_s - start_s
        return total_s


    return None


def get_video_length(
    path: Optional[str], content: str | None, use_epg: bool, *, video_duration: float | None
) -> Tuple[bool, str, Optional[float], Optional[int]]:
    """Get video duration and recording duration from ffprobe and log files.

    Prefer parsing the provided `content` (already truncated) once and reuse
    that for both EPG and real-time parsing to avoid multiple file reads.
    If `content` is None, attempt to read candidate log files before parsing.
    """
    # Continue even if ffprobe fails (or path was None): attempt to extract
    # recording duration from logs or EPG data. Returning a None
    # `video_duration` is acceptable so callers can still obtain `rec_duration`.
    rec_duration = None

    # Ensure we have truncated content to parse; try to read log files if not provided
    cont = None
    if not content and path:
        base = os.path.splitext(path)[0]
        candidates = [base + ".log", base + ".mkv.log"]
        for c in candidates:
            txt = read_text(c)
            if txt:
                cont = _truncate_log(txt)
                break
    else:
        cont = content

    if cont is not None:
        if path is None:
            # No video file available — prefer real-time parsing, then EPG.
            rec_duration = get_real_rec_time_from_log(cont) or get_epg_duration(path or "", cont)
        else:
            # Video file present (or path given): respect use_epg ordering
            if use_epg:
                rec_duration = get_epg_duration(path, cont) or get_real_rec_time_from_log(cont)
            else:
                rec_duration = get_real_rec_time_from_log(cont) or get_epg_duration(path, cont)

    if rec_duration is None:
        return False, "no reference duration", video_duration, None

    return True, "valid results", video_duration, rec_duration

def _year_from_nfo(nfo_path: str) -> Optional[int]:
    """Return the ``<year>`` value from an NFO file, or None."""
    import xml.etree.ElementTree as ET
    try:
        root = ET.parse(nfo_path).getroot()
        txt = (root.findtext(".//year") or "").strip()
        return int(txt) if txt.isdigit() else None
    except (OSError, ET.ParseError, ValueError):
        return None


def _year_from_txt(base: str) -> Optional[int]:
    """Return the release year extracted from the EPG .txt metadata (library).

    ``base`` is the stem path without extension; ``movie_metadata`` locates
    the sibling ``.txt`` (falling back to ``.log``) and extracts the year.
    """
    try:
        from movie_metadata.metadata import extract_txt_metadata
        md = extract_txt_metadata(base)
        if md and md.get("year"):
            return int(md["year"])
    except Exception:
        pass
    return None


_EP_SXXEYY_RE = re.compile(r"\(\s*S(\d{1,3})\s*[/_\-]\s*E(\d{1,4})\s*\)", re.IGNORECASE)
_EP_STAFFEL_FOLGE_RE = re.compile(r"Staffel\s*(\d{1,3})\s*,?\s*Folge\s*(\d{1,4})", re.IGNORECASE)
_EP_PART_RE = re.compile(r"\(\s*(\d{1,3})\s*/\s*(\d{1,4})\s*\)")
_EP_PLAIN_RE = re.compile(r"\(\s*(\d{1,3})\s*\)")


def _episode_id_from_txt(txt_path: str) -> tuple[int | None, int] | None:
    """Return ``(season, episode)`` parsed from a recorder .txt, or None.

    The EPG ``Title=`` line reliably carries the episode identifier in one of
    the observed schemes ``(S01/E03)``, ``(8/71)`` or ``(18)``. The
    ``(Staffel 2, Folge 18)`` form may appear in ``Title=`` or ``Info=``.
    A DVBViewer ``.txt`` has no episode field of its own.
    """
    try:
        content = read_text(txt_path)
    except Exception:
        return None
    if not content:
        return None

    title = ""
    info = ""
    for line in content.splitlines():
        if line.startswith("Title="):
            title = line[6:].strip()
        elif line.startswith("Info="):
            info = line[5:].strip()

    m = _EP_SXXEYY_RE.search(title)
    if m:
        return int(m.group(1)), int(m.group(2))

    m = _EP_STAFFEL_FOLGE_RE.search(f"{title} {info}")
    if m:
        return int(m.group(1)), int(m.group(2))

    for text in (title, info):
        m = _EP_PART_RE.search(text)
        if m:
            return None, int(m.group(1))

    m = _EP_PLAIN_RE.search(title)
    if m:
        return None, int(m.group(1))

    return None


def _episode_ids_consistent(ids: list[tuple[int | None, int] | None]) -> bool:
    """Return True when the known episode ids may denote the same episode.

    Fewer than two known ids counts as "unknown" (consistent) so that missing
    metadata never discards a group. Compare the sets of all known episode
    numbers and of all known seasons: any conflict in either set is ambiguous,
    regardless of order; an unknown season next to a known one is not.
    """
    known = [i for i in ids if i is not None]
    if len(known) < 2:
        return True
    episodes = {episode for _, episode in known}
    if len(episodes) > 1:
        return False
    seasons = {season for season, _ in known if season is not None}
    return len(seasons) <= 1



def _video_duration_for(dir_path: str, stem: str, *, probe: MediaProbe) -> float | None:
    """Ask the scanner's recording lookup for the duration of this stem."""
    return probe(os.path.join(dir_path, stem))[0]


def _cluster_by_duration(
    items: list[tuple[str, Optional[float]]],
    tolerance: float = 0.05,
) -> list[list[str]]:
    """Cluster ``(path, duration)`` pairs so members stay within *tolerance*
    (relative to the cluster's shortest duration).

    Items without a duration are dropped (cannot be verified). Returns
    clusters of file paths.
    """
    valid: list[tuple[str, float]] = []
    for fp, dur in items:
        try:
            value = float(dur) if dur is not None else 0.0
        except (TypeError, ValueError):
            value = 0.0
        if value > 0:
            valid.append((fp, value))
    valid.sort(key=lambda x: x[1])

    clusters: list[list[tuple[str, float]]] = []
    for fp, dur in valid:
        for cluster in clusters:
            reference = cluster[0][1]
            if abs(dur - reference) / reference <= tolerance:
                cluster.append((fp, dur))
                break
        else:
            clusters.append([(fp, dur)])
    return [[fp for fp, _ in cluster] for cluster in clusters]


def get_video_md(
    file_list: list[str],
    progress_cb: Callable[[str, int], None] | None = None,
    log_fn: Callable[[str], None] | None = None,
    *,
    probe: MediaProbe | None = None,
) -> list[FileRecord]:
    """Analyze a list of file paths and return FileRecord for each, including error counts from logs.

    The expensive per-file work (log parsing, .nfo/.txt year extraction and the
    ffprobe duration probe) dominates the runtime and is I/O- and
    subprocess-bound, so it runs in a bounded thread pool. The worker count can
    be overridden via ``AVIOR_DEDUP_PROBE_WORKERS`` (default 8).
    """
    # Resolve the log_include terms once: the collector may query MongoDB and
    # must not be hit once per file.
    if probe is None:
        probe = make_media_probe()
    log_include_terms = config.log_include_terms()
    # Index actual spellings once, not once per recording in a directory.
    directories: dict[str, dict[str, dict[str, str]]] = {}
    prepared: list[tuple] = []
    for file_path in file_list:
        film_dir, film_base = recording_key(file_path)
        if film_dir not in directories:
            index: dict[str, dict[str, str]] = {}
            for entry in os.listdir(film_dir or "."):
                stem, suffix = match_suffix(entry)
                if suffix not in ALL_SUFFIXES:
                    continue
                files = index.setdefault(stem, {})
                if suffix not in files or entry < files[suffix]:
                    files[suffix] = entry
            directories[film_dir] = index
        siblings = directories[film_dir].get(film_base, {})
        prepared.append((file_path, film_dir, film_base, siblings))

    def _analyze(item: tuple) -> FileRecord:
        file_path, film_dir, film_base, siblings = item

        def sibling(suffixes: tuple[str, ...]) -> str | None:
            for suffix in suffixes:
                if suffix in siblings:
                    return os.path.join(film_dir, siblings[suffix])
            return None

        video_filepath = sibling(VIDEO_SUFFIXES)
        main_log = sibling(_RECORDER_LOG_SUFFIXES)
        t_start = time.perf_counter()
        if video_filepath is not None:
            video_duration, probed_resolution, probed_audio = probe(video_filepath)
        else:
            video_duration = probed_resolution = probed_audio = None
        rec_duration = None
        error_count = None
        mod_date = None
        multichannel = None
        audio_format = None
        resolution = None
        rec_date = None
        nfo_year = None
        txt_year = None
        log_include_match = None

        # Extract release year from sibling metadata: <year> from the .nfo and
        # the year parsed from the EPG .txt (via the shared movie_metadata lib).
        if ".nfo" in siblings:
            nfo_year = _year_from_nfo(os.path.join(film_dir, siblings[".nfo"]))
        if ".txt" in siblings:
            txt_year = _year_from_txt(os.path.join(film_dir, film_base))

        if main_log and os.path.exists(main_log):
            try:
                mod_date = os.path.getmtime(main_log)
                content = read_text(main_log)
                if content is not None:
                    content = _truncate_log(content)
                lines = content.splitlines() if content is not None else []
                if not lines:
                    raise ValueError("log file could not be read")

                # Parse recording date from first line (formats: dd.mm.yyyy or dd/mm/yyyy)
                first_line = lines[0]
                m = re.search(r"(\b\d{1,2}[./]\d{1,2}[./]\d{4}\b)", first_line)
                if m:
                    date_str = m.group(1)
                    sep = '.' if '.' in date_str else '/'
                    d, mo, y = date_str.split(sep)
                    try:
                        dt = datetime.date(int(y), int(mo), int(d))
                        rec_date = dt.isoformat()
                    except ValueError:
                        rec_date = None

                log_include_match = log_matches_include_terms(content or "", log_include_terms)
                error_count = count_errors(lines)
                multichannel = is_multichannel_from_log(lines)
                audio_format = get_audio_format_from_log(lines)
                resolution = get_recording_resolution_from_log(lines)

                _, _, _, rec_duration = get_video_length(
                    video_filepath, content=content, use_epg=True, video_duration=video_duration
                )

            except (OSError, UnicodeDecodeError, ValueError):
                error_count = None
                mod_date = None
                multichannel = None
                audio_format = None
                resolution = None
                rec_date = None
                log_include_match = None

        if resolution is None:
            resolution = probed_resolution
        if audio_format is None and probed_audio is not None:
            audio_format = probed_audio
            multichannel = probed_audio not in {"1.0", "2.0"}

        rec = FileRecord(
            file=file_path,
            video_exists=video_filepath is not None,
            error_count=error_count,
            mod_date=mod_date,
            multichannel=multichannel,
            audio_format=audio_format,
            resolution=resolution,
            video_duration=video_duration,
            rec_duration=rec_duration,
            rec_date=rec_date,
            nfo_year=nfo_year,
            txt_year=txt_year,
            log_include_match=log_include_match,
        )
        t_end = time.perf_counter()
        if log_fn is not None:
            try:
                log_fn(f"TIMING get_video_md {file_path} {t_end - t_start:.3f}s")
            except Exception:
                pass
        return rec

    total = len(prepared)
    if not total:
        return []

    try:
        workers = int(os.getenv("AVIOR_DEDUP_PROBE_WORKERS", "8") or "8")
    except (TypeError, ValueError):
        workers = 8

    results: list[FileRecord | None] = [None] * total
    if workers <= 1:
        for idx, item in enumerate(prepared):
            results[idx] = _analyze(item)
            if progress_cb is not None:
                progress_cb(item[0], idx + 1)
    else:
        done = 0
        with ThreadPoolExecutor(max_workers=min(workers, total)) as pool:
            futures = {pool.submit(_analyze, item): idx for idx, item in enumerate(prepared)}
            for fut in as_completed(futures):
                idx = futures[fut]
                item = prepared[idx]
                results[idx] = fut.result()
                done += 1
                if progress_cb is not None:
                    progress_cb(item[0], done)

    return [r for r in results if r is not None]


def find_duplicates(
    source_root: str,
    duptype: str,
    remove_episode_nos: bool,
    semantic_prefixes: list[str],
    remove_spaces: bool = False,
    remove_non_episode_parens: bool = False,
    replace_underscores: bool = False,
    require_identical_nfo_year: bool = False,
    require_identical_txt_year: bool = False,
    require_videoduration_match: bool = False,
    discard_groups_with_distinct_episodes: bool = False,
    ignored_directories: list[str] | None = None,
    progress_cb: Callable[..., None] | None = None,
    *,
    probe: MediaProbe | None = None,
) -> tuple[list[list[str]], dict[str, GroupKeys]]:
    """Walk source_root and group recordings into duplicate sets based on duptype.

    A recording is identified by ``(directory, exact stem)`` (see
    ``recording_key``). Each returned group holds exactly one seed path per
    duplicate recording — plain log first, then another log variant, then the
    video, then any remaining file — for the planner to expand. Strict
    options (NFO/TXT year, duration) constrain eligibility in every mode.
    Every scanned path is mapped in ``file_to_groupkey``.

    progress_cb signature: (current_dir, dirs_completed, dirs_total, files_scanned)
    """
    if probe is None:
        probe = make_media_probe()
    ignored_dirs_lower = {_canonical_case_key(x) for x in config.ignored_dirs()}
    ignored_dir_paths_lower: set[str] = set()
    for raw in ignored_directories or []:
        val = (raw or "").strip()
        if not val:
            continue
        ignored_dirs_lower.add(_canonical_case_key(os.path.basename(val)))
        ignored_dir_paths_lower.add(_canonical_case_key(os.path.abspath(val)))

    ignored_files_lower = {_canonical_case_key(x) for x in config.ignored_files()}

    # Lazily resolved .txt context for the trailing-year rule. Only stems whose
    # name ends in a 4-digit number need the metadata read.
    _txt_ctx_cache: dict[str, tuple[bool, int | None, int | None]] = {}

    def _txt_ctx(stem: str, dir_path: str) -> tuple[bool, int | None, int | None]:
        """Return (txt_available, episode, year) for a stem, cached."""
        if not _TRAILING_YEAR_RE.search(stem):
            return False, None, None
        base = os.path.join(dir_path, stem)
        cached = _txt_ctx_cache.get(base)
        if cached is not None:
            return cached
        txt_path = base + ".txt"
        available = os.path.exists(txt_path)
        episode = None
        year = None
        if available:
            ep_id = _episode_id_from_txt(txt_path)
            episode = ep_id[1] if ep_id else None
            year = _year_from_txt(base)
        result = (available, episode, year)
        _txt_ctx_cache[base] = result
        return result

    recordings: dict[_Recording, list[str]] = {}
    identity_keys: dict[_Recording, GroupKeys] = {}
    file_to_groupkey: dict[str, GroupKeys] = {}
    files_scanned = 0
    strict = require_identical_nfo_year or require_identical_txt_year or require_videoduration_match
    exact = duptype in ("exact", "both", "semantic", "all")
    case = duptype in ("case", "both", "all")
    semantic = duptype in ("semantic", "all")

    # Each candidate key needs only its first recording. Union on subsequent
    # matches, even if a different sibling already connected two components.
    first: dict[tuple[str, str], _Recording] = {}
    parent: dict[_Recording, _Recording] = {}

    def _find(node: _Recording) -> _Recording:
        while parent[node] != node:
            parent[node] = parent[parent[node]]
            node = parent[node]
        return node

    def _candidate(kind: str, name: str, identity: _Recording) -> None:
        anchor = first.setdefault((kind, name), identity)
        if anchor == identity:
            return
        parent.setdefault(anchor, anchor)
        parent.setdefault(identity, identity)
        parent[_find(identity)] = _find(anchor)

    def _is_ignored_dir(name: str, full_path: str) -> bool:
        return (
            _canonical_case_key(name) in ignored_dirs_lower
            or _canonical_case_key(os.path.abspath(full_path)) in ignored_dir_paths_lower
        )

    # Enumerate top-level entries to provide directory-level progress
    try:
        top_entries = sorted(os.listdir(source_root))
    except OSError as e:
        print(f"[avior-dedup] Cannot list source directory: {e}")
        top_entries = []

    # Separate into: subdirectories to walk + files in the root itself
    top_dirs = []
    root_files = []
    for entry in top_entries:
        full = os.path.join(source_root, entry)
        if os.path.isdir(full):
            if not _is_ignored_dir(entry, full):
                top_dirs.append(entry)
        else:
            root_files.append(entry)

    # We treat root files + each top-level subdir as a "unit" of work
    total_units = len(top_dirs) + (1 if root_files else 0)
    units_done = 0

    def _process_file(name: str, dir_path: str) -> None:
        nonlocal files_scanned
        if _canonical_case_key(name) in ignored_files_lower:
            return
        full_path = os.path.join(dir_path, name)
        files_scanned += 1

        # Determine canonical stem and matched suffix using the suffix matcher
        stem, suf = match_suffix(name)
        identity = (os.path.dirname(full_path), stem)
        # Build the group keys once per recording identity, using this
        # directory's .txt context, and reuse them for all of its files.
        keys = identity_keys.get(identity)
        if keys is None:
            lower_name = _canonical_case_key(stem)
            _txt_available, _txt_ep, _txt_yr = _txt_ctx(stem, dir_path)
            semantic_name = normalize_film_name(
                stem,
                semantic_prefixes,
                remove_episode_nos,
                remove_spaces,
                remove_non_episode_parens,
                replace_underscores,
                # The YAML episode-keyword safeguards remain active even when the
                # distinct-episode filter is enabled.
                ignore_keep_keywords=False,
                txt_available=_txt_available,
                txt_episode=_txt_ep,
                txt_year=_txt_yr,
            )
            keys = GroupKeys(
                exact=stem,
                lower=lower_name,
                semantic=semantic_name,
            )
            identity_keys[identity] = keys
        file_to_groupkey[full_path] = keys
        if suf in ALL_SUFFIXES:
            recordings.setdefault(identity, []).append(full_path)
            if exact:
                _candidate("exact", name, identity)
            if case:
                _candidate("case", _canonical_case_key(name), identity)
            if semantic and (not strict or suf in _RECORDER_LOG_SUFFIXES):
                _candidate("semantic", keys.semantic, identity)
        # Report periodically so large directories do not look frozen.
        if progress_cb is not None and files_scanned % 250 == 0:
            progress_cb(dir_path, units_done, total_units, files_scanned)

    def _scan_dir(dir_path: str) -> None:
        """Recursively scan a directory using scandir, reporting after each subdir."""
        nonlocal files_scanned
        try:
            entries = list(os.scandir(dir_path))
        except OSError as e:
            print(f"[avior-dedup] Cannot read directory: {e}")
            return

        # Process files in this directory
        for entry in entries:
            if entry.is_file(follow_symlinks=False):
                _process_file(entry.name, dir_path)

        # Report progress once per directory
        if progress_cb is not None:
            progress_cb(dir_path, units_done, total_units, files_scanned)

        # Then recurse into subdirectories
        for entry in entries:
            if entry.is_dir(follow_symlinks=False):
                if not _is_ignored_dir(entry.name, entry.path):
                    _scan_dir(entry.path)

    # Process files in the source root itself
    if root_files:
        print(f"[avior-dedup] Scanning: {source_root} ({len(root_files)} root files)")
        if progress_cb is not None:
            progress_cb(source_root, units_done, total_units, files_scanned)
        for name in root_files:
            _process_file(name, source_root)
        units_done += 1

    # Scan each top-level subdirectory
    for top_dir_name in top_dirs:
        top_dir_path = os.path.join(source_root, top_dir_name)
        print(f"[avior-dedup] Scanning: {top_dir_path}")
        if progress_cb is not None:
            progress_cb(top_dir_path, units_done, total_units, files_scanned)

        _scan_dir(top_dir_path)

        units_done += 1
        if progress_cb is not None:
            progress_cb(top_dir_path, units_done, total_units, files_scanned)
        print(f"[avior-dedup] Completed: {top_dir_path} ({files_scanned} files total so far)")

    components: dict[_Recording, list[_Recording]] = {}
    for identity in parent:
        components.setdefault(_find(identity), []).append(identity)

    def _probe_recording(base: str) -> tuple[float | None, int | None, str | None]:
        # Match planning's suffix priority and lexical tie break while keeping
        # the actual on-disk spelling as the shared probe cache key.
        best = None
        for path in recordings[os.path.split(base)]:
            suffix = match_suffix(os.path.basename(path))[1]
            if suffix in VIDEO_SUFFIXES:
                candidate = (VIDEO_SUFFIXES.index(suffix), path)
                if best is None or candidate < best:
                    best = candidate
        return probe(best[1]) if best is not None else (None, None, None)

    check_episodes = semantic and remove_episode_nos and discard_groups_with_distinct_episodes
    groups: list[list[str]] = []
    for component in components.values():
        # Each recording belongs to just one component. Partition by enabled
        # years before spending a duration probe on any remaining competitors.
        by_year: dict[tuple[int | None, int | None], list[_Recording]] = {}
        for identity in component:
            directory, stem = identity
            nfo_year = txt_year = None
            if require_identical_nfo_year:
                nfo = next(
                    (p for p in recordings[identity] if p.lower().endswith(".nfo")),
                    os.path.join(directory, stem + ".nfo"),
                )
                nfo_year = _year_from_nfo(nfo)
            if require_identical_txt_year:
                base = os.path.join(directory, stem)
                ctx = _txt_ctx_cache.get(base)
                txt_year = ctx[2] if ctx and ctx[0] else _year_from_txt(base)
            by_year.setdefault((nfo_year, txt_year), []).append(identity)

        for partition in by_year.values():
            if len(partition) < 2:
                continue
            seeds = [_recording_seed(recordings[key]) for key in partition]
            if require_videoduration_match:
                clusters = _cluster_by_duration(
                    [
                        (seed, _video_duration_for(*key, probe=_probe_recording))
                        for seed, key in zip(seeds, partition)
                    ],
                    0.05,
                )
            else:
                clusters = [seeds]
            for cluster in clusters:
                if len(cluster) < 2:
                    continue
                if check_episodes:
                    ids = [
                        _episode_id_from_txt(os.path.join(*recording_key(seed)) + ".txt")
                        for seed in cluster
                    ]
                    if not _episode_ids_consistent(ids):
                        continue
                groups.append(sorted(cluster))

    groups.sort()
    return groups, file_to_groupkey
