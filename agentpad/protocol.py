"""Version 1 adapter messages. Anything outside the allowlist is an error.

Metadata only, coming in: there is deliberately no field that could carry a prompt,
command, argument or tool output. Errors never quote the offending input.
"""
import json
import re
from dataclasses import dataclass, field

VERSION = 1

type SessionKey = tuple[str, str, str]  # adapter, profile, stored id


class ProtocolError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class Event:
    type: str
    adapter: str = ''
    profile: str = ''
    stored_id: str | None = None
    data: dict = field(default_factory=dict)
    epoch: str = ''
    seq: int = 0
    connection: int = 0  # assigned by the bridge, never by the client

    @property
    def key(self) -> SessionKey | None:
        return self.key_for(self.stored_id) if self.stored_id is not None else None

    def key_for(self, stored_id: str) -> SessionKey:
        return self.adapter, self.profile, stored_id


def _text(value):
    return isinstance(value, str) and 0 < len(value) <= 200


def _flag(value):
    return isinstance(value, bool)


def _count(value):
    return type(value) is int and 0 <= value < 2**53


def _optional(check):
    return lambda value: value is None or check(value)


def _one_of(*choices):
    return lambda value: isinstance(value, str) and value in choices


def is_token(value):
    """A random UUID, the only form accepted as a window marker."""
    return isinstance(value, str) and bool(re.fullmatch(
        r'[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}', value))


def _usage(value):
    used, limit = value['used'], value['max']
    return (used is None and limit is None) or (used is not None and limit is not None and limit > 0)


_USAGE = {'used': _optional(_count), 'max': _optional(_count)}
_SESSION = {'storedId': _text, 'busy': _flag, 'waiting': _flag, **_USAGE}
_ENVELOPE = {'v': lambda v: type(v) is int and v == VERSION, 'type': _text, 'epoch': _text,
             'seq': lambda v: _count(v) and v > 0, 'adapter': _text, 'profile': _text}


def _fields(value, schema):
    if not isinstance(value, dict) or value.keys() != schema.keys():
        raise ProtocolError('unexpected or missing fields')
    if not all(check(value[name]) for name, check in schema.items()):
        raise ProtocolError('invalid field value')


def _sessions(value):
    if not isinstance(value, list) or len(value) > 256:
        return False
    for row in value:
        _fields(row, _SESSION)
        if not _usage(row):
            return False
    return len({row['storedId'] for row in value}) == len(value)


SESSION_EVENTS = {
    'focus': {'visible': _flag},
    'working': {'busy': _flag},
    'usage': _USAGE,
    'message.start': {},
    'message.complete': {'outcome': _one_of('success', 'failure', 'cancelled', 'unknown')},
    'tool.start': {'toolId': _text, 'name': _text},
    'tool.complete': {'toolId': _text, 'outcome': _one_of('success', 'failure', 'cancelled', 'unknown')},
    'waiting': {'waiting': _flag},
}
CONNECTION_EVENTS = {
    'snapshot': {'sessions': _sessions, 'focused': _optional(_text), 'visible': _flag},
    'foreground': {'token': is_token},
    'tasks.shown': {'id': _count},
}


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ProtocolError('duplicate field')
    return result


def _no_constant(_):
    raise ProtocolError('invalid number')


def parse(raw) -> dict:
    """Strict JSON object: no binary frames, duplicate names or NaN."""
    if not isinstance(raw, str):
        raise ProtocolError('text required')
    try:
        value = json.loads(raw, object_pairs_hook=_unique, parse_constant=_no_constant)
    except ProtocolError:
        raise
    except (ValueError, RecursionError):
        raise ProtocolError('invalid JSON') from None
    if not isinstance(value, dict):
        raise ProtocolError('object required')
    return value


def decode(raw: str) -> Event:
    value = parse(raw)
    kind = value.get('type')
    if not isinstance(kind, str):
        raise ProtocolError('unknown type')
    if kind in SESSION_EVENTS:
        payload, stored = SESSION_EVENTS[kind], {'storedId': _text}
    elif kind in CONNECTION_EVENTS:
        payload, stored = CONNECTION_EVENTS[kind], {}
    else:
        raise ProtocolError('unknown type')
    _fields(value, {**_ENVELOPE, **stored, **payload})
    if kind == 'usage' and not _usage(value):
        raise ProtocolError('invalid usage')
    if kind == 'snapshot' and value['focused'] is not None \
            and value['focused'] not in {row['storedId'] for row in value['sessions']}:
        raise ProtocolError('focused session is not listed')
    return Event(kind, value['adapter'], value['profile'], value.get('storedId'),
                 {name: value[name] for name in payload}, value['epoch'], value['seq'])
