"""Write and recover a confirmed identity without an automatic title search."""

from pathlib import Path
import re
import xml.etree.ElementTree as ET

from movie_metadata.config import RunConfig
from movie_metadata.nfo_xml import (
    load_and_populate_nfo_from_template,
    set_default_to_highest_votes,
    set_tag_text,
    update_nfo_updated_date,
    upsert_rating,
    write_xml_tree,
)

from ..selection_files import SelectionError

_IDENTITY = ('kind', 'tmdb_id', 'imdb_id', 'tmdb_series_id', 'imdb_series_id', 'season', 'episode')
_EPISODE_FIELDS = ('tmdb_series_id', 'imdb_series_id', 'season', 'episode')


def _validate(identity: dict) -> None:
    error = SelectionError('Unvollständige oder widersprüchliche Zuordnung in der NFO.')
    tmdb, imdb = identity['tmdb_id'], identity['imdb_id']
    if not (tmdb or imdb):
        raise error
    for number in (tmdb, identity['tmdb_series_id']):
        if number is not None and (type(number) is not int or number <= 0):
            raise error
    for value in (imdb, identity['imdb_series_id']):
        if value is not None and (not isinstance(value, str) or not re.fullmatch(r'tt[0-9]+', value)):
            raise error
    if identity['kind'] == 'movie':
        if any(identity[k] is not None for k in _EPISODE_FIELDS):
            raise error
    elif identity['kind'] == 'episode':
        season, episode = identity['season'], identity['episode']
        if type(season) is not int or season < 0 or type(episode) is not int or episode < 1:
            raise error
        if imdb and imdb == identity['imdb_series_id']:
            raise error
        if tmdb and not identity['tmdb_series_id']:
            raise error
        if not tmdb and not identity['imdb_series_id']:
            raise error
    else:
        raise error


def manual_identity(root: ET.Element) -> dict:
    """Decode only explicit provider IDs. Ambiguous NFOs must never trigger a search."""
    if root.tag not in ('movie', 'episodedetails'):
        raise SelectionError('Ungültiger Medientyp in der NFO.')
    episode = root.tag == 'episodedetails'
    tmdb_type = 'tmdb_episode' if episode else 'tmdb'
    ids = {}
    for node in root.findall('uniqueid'):
        provider = node.get('type')
        if provider not in (tmdb_type, 'imdb') or provider in ids or not node.text:
            raise SelectionError('Ungültige Anbieter-ID in der NFO.')
        ids[provider] = node.text
    identity = {'kind': 'episode' if episode else root.tag,
                'tmdb_id': ids.get(tmdb_type), 'imdb_id': ids.get('imdb')}
    for key in _EPISODE_FIELDS:
        if len(root.findall(key)) > 1:
            raise SelectionError('Mehrdeutige Folgenangaben in der NFO.')
        identity[key] = root.findtext(key)
    for key in ('tmdb_id', 'tmdb_series_id', 'season', 'episode'):
        if identity[key] is not None:
            try:
                identity[key] = int(identity[key])
            except ValueError as exc:
                raise SelectionError('Ungültige Nummer in der NFO.') from exc
    _validate(identity)
    return identity


def _title(value: str | None) -> str:
    text = (value or '').strip()
    if not text or text.casefold() == 'n/a':
        raise SelectionError('Der Anbieter liefert keinen gültigen Titel.')
    return text


def apply_manual_ratings(ratings: ET.Element, *, tmdb_rating, tmdb_votes, imdb_rating, imdb_votes) -> None:
    """Missing ratings leave the previous provider value alone; zero is a value."""
    for name, value, votes in (
        ('themoviedb', tmdb_rating, tmdb_votes),
        ('imdb', imdb_rating, imdb_votes),
    ):
        if value is not None:
            rating, _, _ = upsert_rating(ratings, name=name, max_value=10, value=value, votes=votes)
            if votes is None:  # The shared helper otherwise turns unknown counts into zero.
                rating.remove(rating.find('votes'))


def write_manual_nfo(staged: Path, choice: dict, detail: dict, rating_cfg: RunConfig) -> None:
    """Write the staged NFO only; automatic rating/rescrape flags do not apply."""
    identity = {key: choice.get(key) for key in _IDENTITY}
    _validate(identity)
    if any(detail.get(key) != value for key, value in identity.items()):
        raise SelectionError('Die abgerufenen Anbieterdaten passen nicht zur Auswahl.')
    episode = identity['kind'] == 'episode'
    title = _title(detail.get('title'))
    show = _title(detail.get('series_title')) if episode else None
    # The shared template checks artwork URLs when present. No artwork requests here.
    fields = {k: detail.get(k) for k in ('original_title', 'release_date', 'runtime', 'overview',
                                         'genres', 'production_countries', 'credits')}
    fields['title'] = title
    root = load_and_populate_nfo_from_template(fields)
    if root is None:
        raise SelectionError('NFO-Vorlage konnte nicht geladen werden.')
    for tag in ('id', 'uniqueid'):
        for node in root.findall(tag):
            root.remove(node)
    tmdb, imdb = identity['tmdb_id'], identity['imdb_id']
    if episode:
        root.tag = 'episodedetails'
        set_tag_text(root, 'showtitle', show)
        set_tag_text(root, 'aired', detail.get('release_date') or '')
        for key in _EPISODE_FIELDS:
            if identity[key] is not None:
                set_tag_text(root, key, str(identity[key]))
    else:
        set_tag_text(root, 'id', imdb or str(tmdb))
    for provider, value in (('imdb', imdb), ('tmdb_episode' if episode else 'tmdb', tmdb)):
        if value is not None:
            node = ET.SubElement(root, 'uniqueid', type=provider)
            node.text = str(value)
            if provider == 'imdb' or not imdb:
                node.set('default', 'true')

    ratings = root.find('ratings')
    if ratings is None:
        ratings = ET.SubElement(root, 'ratings')
    else:
        ratings.clear()
    apply_manual_ratings(
        ratings, tmdb_rating=detail.get('vote_average') if tmdb else None, tmdb_votes=detail.get('vote_count'),
        imdb_rating=detail.get('imdb_rating') if imdb else None, imdb_votes=detail.get('imdb_votes'),
    )
    set_default_to_highest_votes(ratings)
    set_tag_text(root, 'avior_manual_match', 'true')
    set_tag_text(root, 'nfostatus', 'nfo file ok')
    if choice.get('score') is not None:
        set_tag_text(root, 'nfo_score', str(choice['score']))
    update_nfo_updated_date(root)
    try:
        write_xml_tree(ET.ElementTree(root), str(staged))
        saved = ET.parse(staged).getroot()
    except (OSError, ET.ParseError) as exc:
        raise SelectionError('Die neue NFO konnte nicht geschrieben oder gelesen werden.') from exc
    if (manual_identity(saved) != identity or saved.findtext('title') != title
            or saved.findtext('showtitle') != show or saved.findtext('id') != root.findtext('id')
            or saved.findtext('avior_manual_match') != 'true'
            or len(saved.findall('uniqueid[@default="true"]')) != 1):
        raise SelectionError('Die geschriebene NFO passt nicht zur Auswahl.')
