"""Product and material name lists maintained on the warehouse server."""

import configparser
import json
import os
import urllib.request
from urllib.parse import urlsplit
from datetime import datetime
from pathlib import Path

SETTINGS_FILE = 'settings.ini'
CACHE_FILE = 'name_lists.json'
REFRESH_INTERVAL_MS = 60 * 60 * 1000
DEFAULT_SETTINGS = """\
# Adresy serwera magazynowego, np. http://192.168.10.20:3000
# Adres zapasowy (np. Tailscale) jest uzywany, gdy glowny nie odpowiada.
[serwer]
adres =
adres_zapasowy =
"""


def server_root(value, path):
    """Return ``scheme://host[:port]`` for an address written like the Android app accepts it."""
    url = urlsplit(value)
    if (url.scheme not in ('http', 'https') or not url.hostname or url.username or url.query or url.fragment
            or url.path.rstrip('/') not in ('', '/materials', '/materials/catalogue')):
        raise ValueError(f'Nieprawidłowy adres serwera „{value}” w pliku {path}. Wpisz go np. jako http://192.168.10.20:3000')
    return f'{url.scheme}://{url.netloc}'


def server_roots(path=SETTINGS_FILE):
    """Read the server addresses, creating the settings file on first start."""
    path = Path(path).resolve()
    if not path.exists():
        path.write_text(DEFAULT_SETTINGS, encoding='utf-8')
    parser = configparser.ConfigParser()
    try:
        parser.read_string(path.read_text(encoding='utf-8-sig'))
    except (configparser.Error, UnicodeDecodeError) as error:
        raise ValueError(f'Nie można odczytać pliku {path}: {error}') from error
    roots = []
    for key in ('adres', 'adres_zapasowy'):
        value = parser.get('serwer', key, fallback='').strip()
        root = value and server_root(value, path)
        if root and root not in roots:
            roots.append(root)
    if not roots:
        raise ValueError(f'Brak adresu serwera w pliku {path}.')
    return roots


def fetch_lists(roots, timeout=10):
    """Download the lists from the first address that answers."""
    error = None
    for root in roots:
        try:
            with urllib.request.urlopen(f'{root}/materials/catalogue', timeout=timeout) as response:
                data = json.load(response)
            return {
                'updatedAt': datetime.now().strftime('%Y-%m-%d %H:%M'),
                'products': [str(name) for name in data['products']],
                'materials': [str(item['name']) for item in data['materials']],
            }
        except Exception as caught:
            error = caught
    raise ConnectionError(f'Nie można pobrać list nazw z serwera ({error}).')


def name_key(name):
    return ' '.join(str(name).split()).casefold()


class NameLists:
    def __init__(self, settings_file=SETTINGS_FILE, cache_file=CACHE_FILE):
        self.settings_file = settings_file
        self.cache_file = Path(cache_file)
        self.products, self.materials, self.updated_at = [], [], None
        try:
            cached = json.loads(self.cache_file.read_text(encoding='utf-8'))
            self.products, self.materials, self.updated_at = cached['products'], cached['materials'], cached['updatedAt']
        except (OSError, ValueError, KeyError, TypeError):
            pass

    def refresh(self):
        """Fetch fresh lists and cache them; on failure the cached lists stay in use."""
        lists = fetch_lists(server_roots(self.settings_file))
        temporary = self.cache_file.with_name(self.cache_file.name + '.tmp')
        temporary.write_text(json.dumps(lists, ensure_ascii=False), encoding='utf-8')
        os.replace(temporary, self.cache_file)
        self.products, self.materials, self.updated_at = lists['products'], lists['materials'], lists['updatedAt']

    def status(self, error=None):
        if self.updated_at is None:
            return f'Listy nazw niedostępne: {error}' if error else 'Listy nazw niedostępne.'
        prefix = 'Brak połączenia z serwerem, listy nazw' if error else 'Listy nazw'
        return f'{prefix} z {self.updated_at}.'

    @staticmethod
    def find(name, names):
        """Return the list spelling of ``name``, ignoring case and extra spaces."""
        key = name_key(name)
        return next((candidate for candidate in names if name_key(candidate) == key), None)
