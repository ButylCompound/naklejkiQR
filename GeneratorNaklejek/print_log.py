"""Printed-label log sent to the warehouse server for auditing.

Each printed label is first saved as its own file in a local queue folder, so a PC without a connection
loses nothing and several generator programs sharing one folder do not overwrite each other's entries.
Queued entries are uploaded one by one under their own UUIDs; the server ignores repeated uploads.
"""

import hashlib
import json
import os
import socket
import threading
import urllib.error
import urllib.request
import uuid
from datetime import datetime
from pathlib import Path

from label_generator import LABEL_SIZES
from name_lists import SETTINGS_FILE, server_roots

QUEUE_DIR = 'wydruki_do_wyslania'
RETRY_INTERVAL_MS = 5 * 60 * 1000
VARIANTS = {'production': 'produkcja', 'office': 'biuro', 'packs': 'paczki', 'cli': 'cli'}
_sending = threading.Lock()


class Rejected(Exception):
    """The server refused the entry itself; sending it again cannot succeed."""


def record(variant, printer, name, quantity, unit, label_date, operator, label_id, lot, copies, label_size, directory=QUEUE_DIR):
    """Queue one printed label (all its copies) for upload."""
    entry = {
        'printedAt': datetime.now().astimezone().isoformat(timespec='seconds'),
        'variant': VARIANTS[variant],
        'computer': socket.gethostname()[:128],
        'printer': str(printer)[:256],
        'name': name,
        'quantity': str(quantity),
        'unit': unit,
        'labelDate': label_date,
        'operator': operator,
        'labelId': label_id,
        'lot': lot,
        'copies': copies,
        'labelSize': '100x150' if label_size == LABEL_SIZES[1] else '100x60',
    }
    folder = Path(directory)
    folder.mkdir(exist_ok=True)
    entry_id = str(uuid.uuid4())
    temporary = folder / f'.{entry_id}.tmp'
    temporary.write_text(json.dumps(entry, ensure_ascii=False), encoding='utf-8')
    os.replace(temporary, folder / f'{entry_id}.json')


def pending(directory=QUEUE_DIR):
    folder = Path(directory)
    return sorted(folder.glob('*.json'), key=lambda path: path.stat().st_mtime) if folder.is_dir() else []


def _upload(roots, entry_id, body, timeout):
    error = None
    for root in roots:
        request = urllib.request.Request(
            f'{root}/materials/label-prints/{entry_id}', data=body, method='PUT',
            headers={'Content-Type': 'application/json', 'X-Content-SHA256': hashlib.sha256(body).hexdigest()},
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout):
                return
        except urllib.error.HTTPError as caught:
            if caught.code in (400, 409, 413, 422):
                raise Rejected(f'HTTP {caught.code}') from caught
            error = caught
        except OSError as caught:
            error = caught
    raise ConnectionError(f'Nie można wysłać rejestru wydruków ({error}).')


def send_pending(settings_file=SETTINGS_FILE, directory=QUEUE_DIR, timeout=10):
    """Upload queued entries, oldest first, and return how many are still waiting.

    Stops at the first connection failure so an offline PC does not retry every entry;
    entries the server refuses are kept as ``.rejected`` files instead of blocking the queue.
    """
    with _sending:
        files = pending(directory)
        if not files:
            return 0
        roots = server_roots(settings_file)
        for path in files:
            try:
                body = path.read_bytes()
                _upload(roots, path.stem, body, timeout)
            except FileNotFoundError:
                continue
            except Rejected:
                path.replace(path.with_suffix('.rejected'))
                continue
            except ConnectionError:
                break
            path.unlink(missing_ok=True)
        return len(pending(directory))
