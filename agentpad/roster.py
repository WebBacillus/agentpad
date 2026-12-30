"""Which chat owns which row, and what still needs the user's attention.

Rows never move. A row is given to another chat only when its own chat is
idle, seen, unpinned and not on screen.
"""
from dataclasses import dataclass, field
from enum import Enum
from itertools import count

from .pins import PinStore
from .protocol import Event, SessionKey

ROWS = 8


class Status(Enum):
    OFFLINE = 'offline'  # no window can reach this chat
    FAILED = 'failed'
    WAITING = 'waiting'
    WORKING = 'working'
    UNKNOWN = 'unknown'  # the turn ended, nobody saw how
    DONE = 'done'  # ended, not reviewed yet
    IDLE = 'idle'


@dataclass(frozen=True, slots=True)
class Row:
    key: SessionKey
    status: Status
    pinned: bool
    removable: bool


@dataclass(slots=True)
class _Session:
    key: SessionKey
    pinned: bool = False
    active: bool = False  # a turn started and its end was not observed
    result: str | None = None  # outcome the user has not seen
    used: int = 0
    # Connections (Hermes windows) that know this chat, and what each reports.
    links: set[int] = field(default_factory=set)
    busy: set[int] = field(default_factory=set)
    waiting: set[int] = field(default_factory=set)

    @property
    def status(self) -> Status:
        if not self.links:
            return Status.OFFLINE
        if self.result == 'failure':
            return Status.FAILED
        if self.waiting:
            return Status.WAITING
        if self.active:
            return Status.WORKING
        if self.result == 'unknown':
            return Status.UNKNOWN
        return Status.DONE if self.result else Status.IDLE

    @property
    def removable(self) -> bool:
        """Not while it is working or waiting, unless no window can reach it."""
        return not (self.links and (self.active or self.waiting))


def _mark(members: set[int], connection: int, present: bool):
    (members.add if present else members.discard)(connection)


class Roster:
    def __init__(self, pins: PinStore | None = None):
        self._pins = pins
        self._sessions: dict[SessionKey, _Session] = {}
        self._slots: list[SessionKey | None] = [None] * ROWS
        self._watching: dict[int, SessionKey] = {}  # connection -> chat on screen
        self._clock = count(1)
        for slot, key in (pins.load() if pins else {}).items():
            while slot >= len(self._slots):
                self._slots += [None] * ROWS
            self._slots[slot] = key
            self._sessions[key] = _Session(key, pinned=True)

    # --- what the views and buttons read ---

    @property
    def pages(self) -> int:
        last = max((i for i, key in enumerate(self._slots) if key), default=0)
        return last // ROWS + 1

    def row(self, page: int, row: int) -> Row | None:
        session = self._at(page, row)
        return Row(session.key, session.status, session.pinned, session.removable) if session else None

    def target(self, page: int, row: int) -> SessionKey | None:
        """The chat a side button may open. The adapter re-checks unvisited ones."""
        session = self._at(page, row)
        return session.key if session else None

    def has(self, key: SessionKey) -> bool:
        """Whether the chat has a row."""
        return key in self._sessions

    def toggle_pin(self, page: int, row: int) -> None:
        """Raises OSError, changing nothing, when the pin cannot be saved.

        Unpinning an unavailable chat also clears its row. That is the way to
        remove a chat that no longer exists.
        """
        session = self._at(page, row)
        if not session:
            return
        self._set_pinned(session, not session.pinned)
        if not session.pinned and not session.links:
            self._clear(session)

    def remove(self, page: int, row: int) -> None:
        """Clear a row, pinned or not. The chat itself is untouched and gets a
        row again when it is shown or starts a turn.

        Raises OSError, changing nothing, when a pin cannot be saved.
        """
        session = self._at(page, row)
        if not session or not session.removable:
            return
        if session.pinned:
            self._set_pinned(session, False)
        self._clear(session)

    # --- events ---

    def apply(self, event: Event) -> None:
        connection, key, data = event.connection, event.key, event.data
        if event.type == 'disconnect':
            self._watching.pop(connection, None)
            for session in self._sessions.values():
                self._unlink(session, connection)
            return
        if event.type == 'snapshot':
            self._snapshot(event)
            return
        if key is None:
            return
        session = self._sessions.get(key)
        if session is None:
            if not (event.type == 'message.start' or data.get('busy') or data.get('waiting') or data.get('visible')):
                return
            session = self._admit(key)
        session.links.add(connection)
        match event.type:
            case 'focus':
                self._watch(connection, session if data['visible'] else None)
            case 'message.start':
                self._begin(session)
            case 'message.complete':
                if session.active:
                    self._end(session, data['outcome'])
                elif session.result == 'unknown':  # "not busy" arrived first
                    session.result = data['outcome']
            case 'working':
                self._report_busy(session, connection, data['busy'])
            case 'waiting':
                _mark(session.waiting, connection, data['waiting'])

    def _snapshot(self, event: Event):
        connection, focused = event.connection, event.data['focused']
        rows = {event.key_for(row['storedId']): row for row in event.data['sessions']}
        self._watching.pop(connection, None)
        for session in self._sessions.values():
            if session.key not in rows:
                self._unlink(session, connection)
        # Known chats first, so a new one cannot take a row that is in use again.
        for key, row in sorted(rows.items(), key=lambda item: item[0] not in self._sessions):
            session = self._sessions.get(key)
            if session is None:
                if not (row['busy'] or row['waiting'] or row['storedId'] == focused):
                    continue
                session = self._admit(key)
            session.links.add(connection)
            _mark(session.waiting, connection, row['waiting'])
            self._report_busy(session, connection, row['busy'])
            if row['storedId'] == focused and event.data['visible']:
                self._watch(connection, session)

    # --- state changes ---

    def _at(self, page, row) -> _Session | None:
        slot = page * ROWS + row
        if page < 0 or not 0 <= row < ROWS or slot >= len(self._slots):
            return None
        return self._sessions.get(self._slots[slot])

    def _set_pinned(self, session, pinned):
        pins = {i: key for i, key in enumerate(self._slots)
                if key and (pinned if key == session.key else self._sessions[key].pinned)}
        if self._pins:
            self._pins.save(pins)
        session.pinned = pinned

    def _clear(self, session):
        self._slots[self._slots.index(session.key)] = None
        del self._sessions[session.key]

    def _touch(self, session):
        session.used = next(self._clock)

    def _admit(self, key) -> _Session:
        if None in self._slots:
            slot = self._slots.index(None)
        else:
            reusable = [s for s in self._sessions.values() if not self._protected(s)]
            if reusable:
                oldest = min(reusable, key=lambda s: s.used)
                slot = self._slots.index(oldest.key)
                del self._sessions[oldest.key]
            else:
                slot = len(self._slots)
                self._slots += [None] * ROWS
        self._slots[slot] = key
        session = self._sessions[key] = _Session(key)
        self._touch(session)
        return session

    def _protected(self, session):
        return session.pinned or session.active or session.waiting or session.result \
            or session.key in self._watching.values()

    def _watch(self, connection, session):
        if session is None:
            self._watching.pop(connection, None)
            return
        self._watching[connection] = session.key
        self._touch(session)
        session.result = None

    def _begin(self, session):
        session.active, session.result = True, None
        self._touch(session)

    def _end(self, session, outcome):
        session.active = False
        session.result = None if session.key in self._watching.values() else outcome
        self._touch(session)

    def _report_busy(self, session, connection, busy):
        _mark(session.busy, connection, busy)
        if busy and not session.active:
            self._begin(session)
        elif session.active and not session.busy:
            self._end(session, 'unknown')  # message.complete may still correct this

    def _unlink(self, session, connection):
        if connection not in session.links:
            return
        for members in (session.links, session.busy, session.waiting):
            members.discard(connection)
        if session.links and session.active and not session.busy:
            self._end(session, 'unknown')
