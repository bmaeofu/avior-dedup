"""Write and recover a confirmed identity without an automatic title search."""

from io import BytesIO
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


class NfoPreserveError(SelectionError):
    """An existing NFO cannot be extended without losing its content."""


def _identity_from(choice: dict, detail: dict) -> dict:
    identity = {key: choice.get(key) for key in _IDENTITY}
    _validate(identity)
    if any(detail.get(key) != value for key, value in identity.items()):
        raise SelectionError('Die abgerufenen Anbieterdaten passen nicht zur Auswahl.')
    return identity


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
    """Write a manually confirmed NFO; mark it as manual and checked."""
    _write_new_nfo(staged, choice, detail, rating_cfg, manual=True)


def write_episode_prefill_nfo(staged: Path, choice: dict, detail: dict, rating_cfg: RunConfig) -> None:
    """Write an automatically matched episode NFO without manual markers."""
    _write_new_nfo(staged, choice, detail, rating_cfg, manual=False)


def _write_new_nfo(staged: Path, choice: dict, detail: dict, rating_cfg: RunConfig, *, manual: bool) -> None:
    """Write the staged NFO only; automatic rating/rescrape flags do not apply."""
    identity = _identity_from(choice, detail)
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
    if manual:
        set_tag_text(root, 'avior_manual_match', 'true')
        set_tag_text(root, 'nfostatus', 'nfo file ok')
    else:
        marker = root.find('avior_manual_match')
        if marker is not None:
            root.remove(marker)
        set_tag_text(root, 'nfostatus', 'created')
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
            or (saved.findtext('avior_manual_match') != 'true' if manual
                else saved.find('avior_manual_match') is not None
                or saved.findtext('nfostatus') != 'created')
            or len(saved.findall('uniqueid[@default="true"]')) != 1):
        raise SelectionError('Die geschriebene NFO passt nicht zur Auswahl.')


def _parse_preserving_original(original: bytes) -> ET.Element:
    parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True, insert_pis=True))
    return ET.fromstring(original, parser=parser)


def _original_prolog(original: bytes) -> list[bytes]:
    text = original.decode('utf-8-sig')
    tokens: list[str] = []
    index = 0
    while index < len(text):
        while index < len(text) and text[index].isspace():
            index += 1
        if text.startswith('<?xml', index):
            end = text.find('?>', index) + 2
            if end < 2:
                break
            index = end
        elif text.startswith('<!--', index):
            end = text.find('-->', index) + 3
            if end < 3:
                break
            tokens.append(text[index:end])
            index = end
        elif text.startswith('<?', index):
            end = text.find('?>', index) + 2
            if end < 2:
                break
            tokens.append(text[index:end])
            index = end
        elif text.startswith('<!DOCTYPE', index):
            end = text.find('>', index) + 1
            if end < 1:
                break
            tokens.append(text[index:end])
            index = end
        else:
            break
    return [token.encode('utf-8') for token in tokens]


def _write_preserving_prolog(staged: Path, root: ET.Element, prolog: list[bytes]) -> None:
    ET.indent(root)
    buffer = BytesIO()
    ET.ElementTree(root).write(buffer, encoding='utf-8', xml_declaration=True)
    data = buffer.getvalue()
    if prolog:
        split = data.find(b'\n') + 1 if data.startswith(b'<?xml') else 0
        data = data[:split] + b'\n'.join(prolog) + b'\n' + data[split:]
    staged.write_bytes(data)


def _preserve_canonical(element: ET.Element, *, skip_tags: set[str], drop_rating_names: set[str],
                        root: bool = False):
    tag = 'root' if root else element.tag
    if not isinstance(tag, str):
        return (tag, (element.text or '').strip())
    attrs = tuple(sorted(element.attrib.items()))
    text = (element.text or '').strip()
    children = []
    for child in element:
        if child.tag in skip_tags:
            continue
        if (element.tag == 'ratings' and child.tag == 'rating'
                and (child.get('name') or '').strip().casefold() in drop_rating_names):
            continue
        children.append(_preserve_canonical(child, skip_tags=skip_tags,
                                            drop_rating_names=drop_rating_names))
    return (tag, attrs, text, tuple(children))


def _add_missing_rating(ratings: ET.Element, name: str, value, votes) -> None:
    if any((node.get('name') or '').strip().casefold() == name.casefold()
           for node in ratings.findall('rating')):
        return
    rating = ET.SubElement(ratings, 'rating', {'name': name, 'max': '10'})
    ET.SubElement(rating, 'value').text = f'{float(value):.6f}'
    if votes is not None:
        ET.SubElement(rating, 'votes').text = str(int(votes))


def merge_manual_nfo(staged: Path, original: bytes, choice: dict, detail: dict,
                     rating_cfg: RunConfig) -> None:
    """Extend an existing NFO without replacing its existing content.

    Only the root tag, explicit episode identity and missing provider ratings
    may change.  Any ambiguity or loss of existing XML raises
    :class:`NfoPreserveError` and leaves no output behind.
    """
    identity = _identity_from(choice, detail)
    if identity['kind'] != 'episode':
        raise NfoPreserveError('Nur Episoden können automatisch ergänzt werden.')
    try:
        root = _parse_preserving_original(original)
    except (ET.ParseError, ValueError) as exc:
        raise NfoPreserveError('Bestehende NFO ist nicht lesbar oder nicht parsbar.') from exc
    if root.tag not in ('movie', 'episodedetails'):
        raise NfoPreserveError('Unerwartetes Wurzelelement in der NFO.')
    ratings_before = root.find('ratings')
    existing_rating_names = {
        (node.get('name') or '').strip().casefold()
        for node in (ratings_before.findall('rating') if ratings_before is not None else ())
    }
    created_ratings = ratings_before is None

    uniqueids = root.findall('uniqueid')
    seen_types: set[str] = set()
    for node in uniqueids:
        provider = (node.get('type') or '').strip()
        if provider not in ('tmdb_episode', 'imdb'):
            raise NfoPreserveError('Unerwartete Identität in der bestehenden NFO.')
        if provider in seen_types:
            raise NfoPreserveError('Doppelte Identität in der bestehenden NFO.')
        seen_types.add(provider)
        expected = identity['tmdb_id'] if provider == 'tmdb_episode' else identity['imdb_id']
        if expected is None or (node.text or '').strip() != str(expected):
            raise NfoPreserveError('Bestehende Identität passt nicht zur Zuordnung.')
    for provider, expected in (('imdb', identity['imdb_id']), ('tmdb_episode', identity['tmdb_id'])):
        if expected is None or provider in seen_types:
            continue
        node = ET.SubElement(root, 'uniqueid', {'type': provider})
        node.text = str(expected)
        if not any(n.get('default') == 'true' for n in root.findall('uniqueid')):
            if provider == 'imdb' or identity['imdb_id'] is None:
                node.set('default', 'true')

    for key in _EPISODE_FIELDS:
        nodes = root.findall(key)
        if len(nodes) > 1:
            raise NfoPreserveError('Mehrdeutige Folgenangaben in der bestehenden NFO.')
        expected = identity[key]
        if nodes:
            if expected is None or (nodes[0].text or '').strip() != str(expected):
                raise NfoPreserveError('Bestehende Folgenangabe passt nicht zur Zuordnung.')
        elif expected is not None:
            ET.SubElement(root, key).text = str(expected)

    if root.tag == 'movie':
        root.tag = 'episodedetails'

    ratings = ratings_before
    if ratings is None:
        ratings = ET.SubElement(root, 'ratings')
    added_rating_names: set[str] = set()
    for name, value, votes in (
        ('themoviedb', detail.get('vote_average') if identity['tmdb_id'] else None,
         detail.get('vote_count') if identity['tmdb_id'] else None),
        ('imdb', detail.get('imdb_rating') if identity['imdb_id'] else None,
         detail.get('imdb_votes') if identity['imdb_id'] else None),
    ):
        if value is not None and name not in existing_rating_names:
            _add_missing_rating(ratings, name, value, votes)
            added_rating_names.add(name)
    try:
        prolog = _original_prolog(original)
        _write_preserving_prolog(staged, root, prolog)
        saved = ET.parse(staged).getroot()
        saved_bytes = staged.read_bytes()
        if any(token not in saved_bytes for token in prolog):
            raise NfoPreserveError('Kommentare oder Verarbeitungsanweisungen gingen verloren.')
    except (OSError, ET.ParseError, UnicodeError) as exc:
        raise NfoPreserveError('Die ergänzte NFO konnte nicht geschrieben oder gelesen werden.') from exc
    try:
        saved_identity = manual_identity(saved)
    except SelectionError as exc:
        raise NfoPreserveError('Die ergänzte NFO hat keine gültige Identität.') from exc
    if saved_identity != identity:
        raise NfoPreserveError('Die ergänzte NFO passt nicht zur Auswahl.')
    skip_tags = {'uniqueid', *_EPISODE_FIELDS}
    before = _preserve_canonical(
        _parse_preserving_original(original), skip_tags=skip_tags,
        drop_rating_names=added_rating_names, root=True,
    )
    after = _preserve_canonical(saved, skip_tags=skip_tags, drop_rating_names=added_rating_names, root=True)
    if created_ratings:
        def drop_empty_ratings(canonical):
            tag, attrs, text, children = canonical
            if not isinstance(tag, str):
                return canonical
            return (tag, attrs, text, tuple(child for child in children
                                            if not (isinstance(child[0], str) and child[0] == 'ratings'
                                                    and not child[3])))
        before = drop_empty_ratings(before)
        after = drop_empty_ratings(after)
    if before != after:
        raise NfoPreserveError('Bestehende NFO-Inhalte konnten nicht erhalten werden.')
