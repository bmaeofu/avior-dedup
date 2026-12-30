"""Conservative TV identification after an unsuccessful movie search."""

import re
from collections.abc import Iterator

from .catalog import tmdb_get


_SPLIT = re.compile(r'[:?]|\s+[-–—]\s+|(?=\s+und\s+ihr(?:e|en|em|er|es)?\s+)', re.I)


def _display(text: str) -> str:
    return ' '.join(''.join(c if c.isprintable() else ' ' for c in text).split())


def _key(text: str) -> str:
    return ' '.join(re.findall(r'[^\W_]+', text.casefold()))


def _year(value: object) -> int | None:
    digits = str(value)[:4]
    return int(digits) if re.fullmatch(r'[12]\d{3}', digits) else None


def _queries(titles: list[str], hints: list[str]) -> Iterator[tuple[str, str]]:
    for title in titles:
        title = _display(title)
        parts = _SPLIT.split(title, maxsplit=1)
        if len(parts) == 2 and _key(parts[0]) and _key(parts[1]):
            yield parts[0].strip(), _key(parts[1])
        elif match := re.fullmatch(r'(.+)\s+([12])', title):
            yield match[1], match[2]
        elif re.search(r'\bVideo[- ]?Tagebuch$', title, re.I):
            yield re.sub(r'^(?:Der|Die|Das) ', '', title, flags=re.I), ''
        else:
            # A hint may locate a boundary lost in a filename, never add evidence.
            key = _key(title)
            for hint in hints:
                prefix = _key(hint)
                if prefix and key.startswith(prefix + ' '):
                    words = re.findall(r'[^\W_]+', title)
                    yield ' '.join(words[:len(prefix.split())]), key[len(prefix) + 1:]


def _seasons(show_id: int, year: int | None) -> Iterator[int]:
    yield 1
    yield 2
    if year:
        # Only fetch the season active at broadcast time and its predecessor.
        seasons = tmdb_get(f'tv/{show_id}').get('seasons') or []
        eligible = [(aired, n) for season in seasons
                    if (aired := _year(season.get('air_date'))) and aired <= year
                    and isinstance(n := season.get('season_number'), int) and n > 2]
        for _, number in sorted(eligible, reverse=True)[:2]:
            yield number


def _match(show: dict, suffix: str, year: int | None) -> str | None:
    name = _display(show['name'])
    start = _year(show.get('first_air_date'))
    if not suffix and (not year or not start or abs(start - year) > 1):
        return None
    if suffix and year and start and year < start:
        return None

    for season in _seasons(show['id'], year):
        data = tmdb_get(f"tv/{show['id']}/season/{season}")
        rows = data.get('episodes') or []
        if not rows:
            break
        if not suffix:
            # A complete video diary can be broadcast as a single recording.
            return name if len(rows) > 1 else None
        last_year = start
        for row in rows:
            aired = _year(row.get('air_date'))
            if aired and (not last_year or aired > last_year):
                last_year = aired
            number = row.get('episode_number')
            if not isinstance(number, int) or number < 1:
                continue
            episode = _display(row.get('name') or '')
            key = _key(episode)
            if suffix in ('1', '2'):
                # A movie sequel and an arbitrary second episode are not equivalent.
                if len(rows) != 2 or str(number) != suffix or key not in (
                    f'folge {number}', f'teil {number}', f'episode {number}', f'part {number}',
                ):
                    continue
            elif key not in (suffix, f'{_key(name)} {suffix}'):
                continue
            if year and year != aired:
                continue
            return f'{name} S{season:02}E{number:02} – {episode}'
        if suffix in ('1', '2') or not year or not last_year or year <= last_year:
            break
    return None


def find_episode(titles: list[str], meta: dict, series_hints: list[str]) -> str | None:
    """Return a log label for a confirmed series, propagating safe catalog errors."""
    year = _year(meta.get('year'))
    seen = set()
    for query, suffix in _queries(titles, series_hints):
        key = _key(query)
        if not key or (key, suffix) in seen:
            continue
        seen.add((key, suffix))
        results = tmdb_get('search/tv', query=query).get('results') or []
        show = next((s for s in results if _key(s.get('name') or '') == key), None)
        if show and (label := _match(show, suffix, year)):
            return label
        if len(seen) == 3:
            break
    return None
