"""Blocked kanban tasks. The boards are only ever read, never changed."""
import asyncio
import json
import logging
import os
import sqlite3
import time
from collections.abc import Callable, Iterable
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from .pins import write_private

KANBAN = Path(os.environ.get('HERMES_KANBAN_HOME') or Path.home() / '.hermes').expanduser()
SEEN = Path(os.environ.get('XDG_STATE_HOME') or Path.home() / '.local/state') / 'agentpad/tasks.json'
OLD = 86400  # seconds; older blocks do not flash when a board is first read
LISTED, TITLE = 5, 200  # most tasks named in one message, and characters of each title

# A new idea also sits in triage; only repeated blocking puts one there with this
# event last. A dependency wait is not listed, because Hermes resumes it by itself.
_QUERY = """
SELECT t.title, t.status, e.id, e.kind, e.created_at FROM tasks t JOIN task_events e ON e.id = (
    SELECT max(id) FROM task_events WHERE task_id = t.id AND kind IN (
        'created', 'blocked', 'block_loop_detected', 'gave_up', 'unblocked', 'promoted', 'specified', 'status'))
WHERE t.status = 'blocked' OR (t.status = 'triage' AND e.kind = 'block_loop_detected')
"""

log = logging.getLogger('agentpad')


@dataclass(frozen=True, slots=True)
class Task:
    board: str
    title: str
    event: int  # its block's position in the board's history
    at: int


@dataclass(frozen=True, slots=True)
class Summary:
    """What one press shows, and what it marks as seen once shown."""
    total: int
    rows: tuple[dict[str, str], ...]
    marks: dict[str, int]


def find_boards(home: Path) -> dict[str, Path]:
    boards = {'default': home / 'kanban.db'}
    boards |= {path.parent.name: path for path in sorted(home.glob('kanban/boards/*/kanban.db'))}
    return {name: path for name, path in boards.items() if path.exists()}


def read_board(name: str, path: Path) -> tuple[int, tuple[Task, ...]]:
    """The newest event and the blocked tasks. Raises sqlite3.Error."""
    with closing(sqlite3.connect(f'{path.absolute().as_uri()}?mode=ro', uri=True, timeout=1)) as db:
        db.execute('BEGIN')  # both reads see the same moment
        latest = db.execute('SELECT coalesce(max(id), 0) FROM task_events').fetchone()[0]
        return latest, tuple(Task(name, title, event, at) for title, _, event, _, at in db.execute(_QUERY))


def _parse(text: str) -> dict[str, int]:
    value = json.loads(text)
    if value['v'] != 1 or not all(type(event) is int for event in value['seen'].values()):
        raise ValueError('invalid state')
    return value['seen']


class Tasks:
    """Per board, every block up to one event has been seen."""

    def __init__(self, path: Path | None = None):
        self._path = path
        self._boards: dict[str, tuple[Task, ...]] = {}
        self._seen: dict[str, int] = {}
        try:
            self._seen = _parse(path.read_text()) if path else {}
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            log.warning('Could not read which tasks were seen; starting over')

    @property
    def waiting(self) -> list[Task]:
        """Newest first."""
        return sorted((task for tasks in self._boards.values() for task in tasks), key=lambda t: t.at, reverse=True)

    @property
    def unseen(self) -> bool:
        return any(task.event > self._seen[task.board] for task in self.waiting)

    def update(self, board: str, latest: int, tasks: Iterable[Task], now: float) -> None:
        self._boards[board] = tasks = tuple(tasks)
        if self._seen.get(board, latest + 1) > latest:  # a new board, or one made again under the same name
            self._mark({board: max((task.event for task in tasks if now - task.at > OLD), default=0)})

    def keep(self, boards: Iterable[str]) -> None:
        """Forget the tasks of boards that no longer exist."""
        self._boards = {name: tasks for name, tasks in self._boards.items() if name in boards}

    def summary(self) -> Summary | None:
        waiting = self.waiting
        if not waiting:
            return None
        marks: dict[str, int] = {}
        for task in waiting:
            marks[task.board] = max(task.event, marks.get(task.board, 0))
        rows = tuple({'board': task.board, 'title': task.title[:TITLE]} for task in waiting[:LISTED])
        return Summary(len(waiting), rows, marks)

    def shown(self, summary: Summary) -> None:
        self._mark({board: max(event, self._seen.get(board, 0)) for board, event in summary.marks.items()})

    def _mark(self, marks):
        self._seen |= marks
        if self._path:
            try:
                write_private(self._path, {'v': 1, 'seen': self._seen})
            except OSError as error:
                log.error('Could not save which tasks were seen: %s', error)


async def watch(tasks: Tasks, changed: Callable[[], None], home: Path = KANBAN, *, interval: float = 10,
                now: Callable[[], float] = time.time, sleep=asyncio.sleep) -> None:
    """Read every board for as long as the program runs."""
    failing = set()
    while True:
        boards = find_boards(home)
        for name, path in boards.items():
            try:
                latest, found = await asyncio.to_thread(read_board, name, path)
            except sqlite3.Error as error:
                if name not in failing:
                    failing.add(name)
                    log.warning('Cannot read the kanban board %s: %s', name, error)
                continue
            failing.discard(name)
            tasks.update(name, latest, found, now())
        tasks.keep(boards)
        changed()
        await sleep(interval)
