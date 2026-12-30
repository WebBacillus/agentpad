"""Pinned positions, the only session data kept across restarts."""
import json
import logging
import os
import secrets
from pathlib import Path

from .protocol import SessionKey

PINS = Path(os.environ.get('XDG_STATE_HOME') or Path.home() / '.local/state') / 'agentpad/pins.json'
MAX_SLOTS = 1024  # keeps a damaged file from allocating endless pages

log = logging.getLogger('agentpad.pins')


def _parse(text: str) -> dict[int, SessionKey]:
    value = json.loads(text)
    if value['v'] != 1:
        raise ValueError('unsupported version')
    pins = {}
    for row in value['pins']:
        slot, key = row['slot'], (row['adapter'], row['profile'], row['storedId'])
        if type(slot) is not int or not 0 <= slot < MAX_SLOTS or not all(isinstance(p, str) and p for p in key):
            raise ValueError('invalid pin')
        if slot in pins or key in pins.values():
            raise ValueError('duplicate pin')
        pins[slot] = key
    return pins


class PinStore:
    def __init__(self, path: Path = PINS):
        self.path = path

    def load(self) -> dict[int, SessionKey]:
        try:
            return _parse(self.path.read_text())
        except FileNotFoundError:
            return {}
        except (ValueError, KeyError, TypeError):
            aside = self.path.with_suffix('.invalid')
            os.replace(self.path, aside)
            log.warning('Could not read the saved pins; moved them to %s', aside)
            return {}

    def save(self, pins: dict[int, SessionKey]) -> None:
        """Replace the file atomically, or raise OSError and leave it as it was."""
        rows = [{'slot': slot, 'adapter': key[0], 'profile': key[1], 'storedId': key[2]}
                for slot, key in sorted(pins.items())]
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        temporary = self.path.with_name(f'.{self.path.name}.{secrets.token_hex(8)}')
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(descriptor, 'w') as file:
                json.dump({'v': 1, 'pins': rows}, file)
                file.flush()
                os.fsync(file.fileno())
            os.replace(temporary, self.path)
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
