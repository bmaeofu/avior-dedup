"""Read-only TMDb lookups for the recovery stages."""

from typing import Any

import requests
from movie_metadata.config import TMDB_API_KEY


def tmdb_get(path: str, **params: object) -> dict[str, Any]:
    if not TMDB_API_KEY:
        raise RuntimeError('TMDb API key missing')
    try:
        response = requests.get(
            f'https://api.themoviedb.org/3/{path}',
            params={'api_key': TMDB_API_KEY, 'language': 'de-DE', **params},
            timeout=10, allow_redirects=False,
        )
        if response.status_code == 404 and path.startswith('tv/') and '/season/' in path:
            return {}
        if response.status_code != 200:
            raise RuntimeError(f'TMDb HTTP {response.status_code}')
        data = response.json()
    except (requests.RequestException, ValueError):
        raise RuntimeError('TMDb request failed') from None
    if not isinstance(data, dict) or data.get('success') is False:
        raise RuntimeError('Invalid TMDb response')
    return data
