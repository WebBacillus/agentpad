"""What the buttons do. They can only look, page, pin, open a chat or the kanban page, or clear a row."""
import logging
from collections.abc import Callable
from datetime import UTC, datetime

from .activity import Activity
from .limits import Limits
from .mk1 import PadEvent
from .pins import PinStore
from .protocol import Event, SessionKey
from .roster import Roster
from .tasks import Summary, Tasks
from .views import AMBER, OFF, Frame, View, flashing, render

PREVIOUS, NEXT, PIN, REMOVE, TASKS = 3, 4, 5, 6, 7

log = logging.getLogger('agentpad')


class Controller:
    def __init__(self, show: Callable[[SessionKey | Summary], None], pins: PinStore | None = None,
                 tasks: Tasks | None = None):
        self.roster, self.activity, self.limits = Roster(pins), Activity(), Limits()
        self.tasks = tasks or Tasks()
        self.view, self.page = View.LIVE, 0
        self.pin_held = self.remove_held = False
        self._show = show
        self._down: set[tuple[str, int]] = set()

    def apply(self, event: Event) -> None:
        self.roster.apply(event)
        self.activity.apply(event)

    def frame(self) -> Frame:
        self.page = min(self.page, self.roster.pages - 1)
        light = flashing(AMBER) if self.tasks.unseen else AMBER if self.tasks.waiting else OFF
        return render(self.roster, self.activity, self.page, self.view, self.pin_held, self.remove_held,
                      self.limits.current(datetime.now(UTC)), light)

    def released(self) -> None:
        """The device is gone, so nothing can still be held down."""
        self._down.clear()
        self.pin_held = self.remove_held = False

    def press(self, event: PadEvent) -> None:
        button = event.kind, event.index
        if not event.pressed:
            self._down.discard(button)
            if button == ('top', PIN):
                self.pin_held = False
            elif button == ('top', REMOVE):
                self.remove_held = False
            return
        if button in self._down:
            return
        self._down.add(button)
        if event.kind == 'side':
            self._side(event.index)
        elif event.index < len(View):
            self.view = View(event.index)
        elif event.index == PREVIOUS:
            self.page = max(0, self.page - 1)
        elif event.index == NEXT:
            self.page = min(self.page + 1, self.roster.pages - 1)
        elif event.index == PIN:
            self.pin_held = True
        elif event.index == REMOVE:
            self.remove_held = True
        elif event.index == TASKS and (summary := self.tasks.summary()):
            self._show(summary)

    def _side(self, row: int):
        if self.pin_held:
            try:
                self.roster.toggle_pin(self.page, row)
            except OSError as error:
                log.error('Could not save the pin: %s', error)
        elif self.remove_held:
            try:
                self.roster.remove(self.page, row)
            except OSError as error:
                log.error('Could not remove the pinned row: %s', error)
        elif target := self.roster.target(self.page, row):
            self._show(target)
