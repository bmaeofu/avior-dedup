from argparse import Namespace
from collections import Counter

import pytest

from avior_dedup.dedup.reporting import sort_and_finalize_log


@pytest.mark.parametrize('use_maps', [False, True])
def test_video_reports_preserve_variants_and_count_each_attribute_once(tmp_path, use_maps):
    log = tmp_path / 'dedup.log'
    log.write_text(
        '[KEEP_MC]\tB\tFilm.MKV\tbest\t576\t5.0\tok\t0\n'
        '[DUPLICATE]\tC\tCopy.mkv\tdest\t2160\t5.1\tok\t0\n'
        '[CHECK_RESOLVE]\tA\tDebug.mkv\tcheck\t480\t1.0\tok\t0\n'
        '[KEEP_MC]\tB\tFilm.log\tbest\t576\t5.0\tok\t0\n'
        '[SKIP_EXISTS]\tD\tSkipped.mp4\tdest\t720\t2.0\tok\t0\n'
        '[ERROR_MOVE]\tE\tFailed.mkv\tdest: denied\tunknown\tunknown\tshorter\t2\n'
        '[KEEP]\tA\tIncomplete.mkv\tmissing columns\n',
        encoding='utf-8',
    )
    args = Namespace(
        mode='m', source='src', target='dest', error_target=None, novideo_target=None,
        duptype='semantic', max_errors_when_mc=0, max_duration_diff_longer=0,
        max_duration_diff_shorter=0, selection_priorities=[], semantic_prefixes=[],
        remove_episode_nos=False,
    )
    counts = Counter(KEEP_MC=2, DUPLICATE=1, SKIP_EXISTS=1, ERROR_MOVE=1)
    sizes = Counter(KEEP_MC=105, DUPLICATE=200, SKIP_EXISTS=300, ERROR_MOVE=400)
    heights = {'KEEP_MC': 576, 'DUPLICATE': 2160, 'SKIP_EXISTS': 720, 'ERROR_MOVE': 0}
    resolution_counts = {action: Counter({height: 1}) for action, height in heights.items()}
    resolution_sizes = {
        action: Counter({height: size})
        for (action, height), size in zip(heights.items(), (100, 200, 300, 400))
    }
    sort_and_finalize_log(
        str(log), counts, args, sizes,
        resolution_counts if use_maps else None, resolution_sizes if use_maps else None,
    )

    report = log.read_text(encoding='utf-8')
    assert '5 files [ 1005 B]' in ' '.join(report.split())
    resolutions = report.split('RESOLUTION BY ACTION (video files only):\n')[1].split('\n\n')[0]
    for action, height in heights.items():
        label = f'{height}p' if height else 'unknown'
        row = resolutions.split(f'  {action}:\n')[1].splitlines()[0]
        expected = f'{label} 1 files (100.0%)'
        if use_maps:
            expected += f' [ {resolution_sizes[action][height]} B]'
        assert ' '.join(row.split()) == expected

    table = report.split('ATTRIBUTE MATRIX (video files only):\n')[1].split('\n\n')[0]
    header, *rows = [line.split() for line in table.splitlines()]
    matrix = {key: dict(zip(header, map(int, values))) for key, *values in rows}
    assert matrix['OK']['OK'] == 3
    assert matrix['unknown']['unknown'] == 1
    assert matrix['5.0']['576'] == matrix['5.1']['2160'] == 1
    assert matrix['720']['SKIP_EXISTS'] == 1
    assert matrix['720']['DUPLICATE'] == 0
    assert '480' not in header
    assert "('576', '5.0', 'ok', '0'): total=1  KEEP=1  DUPLICATE=0" in report
    assert "('2160', '5.1', 'ok', '0'): total=1  KEEP=0  DUPLICATE=1" in report
    assert "('720', '2.0', 'ok', '0'): total=1  KEEP=0  DUPLICATE=0" in report
    assert "('unknown', 'unknown', 'shorter', '>0'): total=1" in report
    assert "('480'," not in report
    keep = (tmp_path / 'keep_dedup.txt').read_text(encoding='utf-8').splitlines()
    assert keep[2:] == ['3\tFilm.MKV\tbest\t576\t5.0\tok\t0']
