"""Turns state into one complete frame of lights. No MIDI and no timing here."""
from dataclasses import dataclass, replace
from enum import Enum

from .activity import Activity, kind_of
from .roster import ROWS, Roster, Row, Status

COLUMNS = 8


class View(Enum):
    LIVE = 0
    HISTORY = 1
    CONTEXT = 2


@dataclass(frozen=True, slots=True)
class Light:
    color: str | None = None
    bright: bool = True
    flash: bool = False


OFF = Light()
GREEN, YELLOW, AMBER, RED = Light('green'), Light('yellow'), Light('amber'), Light('red')
# Too close to GREEN on the real device to carry meaning by itself.
DIM_GREEN = Light('green', bright=False)


def flashing(light: Light) -> Light:
    return replace(light, flash=True)


@dataclass(frozen=True, slots=True)
class Frame:
    grid: tuple[tuple[Light, ...], ...]
    side: tuple[Light, ...]
    top: tuple[Light, ...]  # Live, History, Context, Prev, Next, Pin, Remove, unused


SIDE = {
    Status.OFFLINE: OFF,
    Status.FAILED: RED,
    Status.WAITING: flashing(AMBER),
    Status.WORKING: flashing(GREEN),
    Status.UNKNOWN: AMBER,
    Status.DONE: YELLOW,
    Status.IDLE: DIM_GREEN,
}
OUTCOME = {'success': GREEN, 'failure': RED, 'cancelled': AMBER, 'unknown': YELLOW}
METER = (GREEN,) * 4 + (AMBER,) * 2 + (RED,) * 2
DARK_ROW = (OFF,) * COLUMNS


def _live(row: Row, activity: Activity):
    running = activity.running(row.key)
    kinds = {kind_of(name) for name in running}
    return (
        GREEN if row.status is Status.WORKING and not running else OFF,
        *(GREEN if kind in kinds else OFF for kind in ('read', 'write', 'terminal', 'web', 'subagents')),
        flashing(AMBER) if row.status is Status.WAITING else OFF,
        RED if row.status is Status.FAILED else OFF,
    )


def _history(row: Row, activity: Activity):
    lights = tuple(OUTCOME[outcome] for outcome in activity.history(row.key))
    return DARK_ROW[len(lights):] + lights


def _context(row: Row, activity: Activity):
    used, limit = activity.usage(row.key) or (0, 1)
    lit = min(COLUMNS, -(-used * COLUMNS // limit))  # rounded up
    return METER[:lit] + DARK_ROW[lit:]


_DRAW = {View.LIVE: _live, View.HISTORY: _history, View.CONTEXT: _context}


def _direction(roster: Roster, pages: range) -> Light:
    if not pages:
        return OFF
    found = {row.status for page in pages for i in range(ROWS) if (row := roster.row(page, i))}
    if Status.FAILED in found:
        return flashing(RED)
    return flashing(AMBER) if Status.WAITING in found else DIM_GREEN


def render(roster: Roster, activity: Activity, page: int, view: View, pin_held: bool,
           remove_held: bool = False) -> Frame:
    rows = [roster.row(page, i) for i in range(ROWS)]
    if pin_held:
        grid = tuple((AMBER,) * COLUMNS if row and row.pinned else DARK_ROW for row in rows)
    elif remove_held:
        grid = tuple((RED,) * COLUMNS if row and row.removable else DARK_ROW for row in rows)
    else:
        grid = tuple(_DRAW[view](row, activity) if row else DARK_ROW for row in rows)
    top = (
        *(GREEN if view is choice else OFF for choice in View),
        _direction(roster, range(page)),
        _direction(roster, range(page + 1, roster.pages)),
        AMBER if pin_held else OFF,
        RED if remove_held else OFF,
        OFF,
    )
    return Frame(grid, tuple(SIDE[row.status] if row else OFF for row in rows), top)
