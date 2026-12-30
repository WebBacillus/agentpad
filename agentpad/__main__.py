"""Run the desk: python -m agentpad"""
import asyncio
import errno
import fcntl
import logging
import os
import signal
import sys
import tempfile
from collections.abc import Awaitable, Callable
from contextlib import contextmanager
from pathlib import Path

from . import limits, tasks
from .bridge import PAIRING, serve
from .controller import Controller
from .hyprland import focus_window
from .mk1 import Launchpad, find_device
from .pins import PinStore

SETTLE = 0.03  # gathers a burst of events into one repaint

log = logging.getLogger('agentpad')


class AlreadyRunning(Exception):
    pass


@contextmanager
def single_instance(path: Path):
    """Hermes windows stay with the first core, so a second one would see nothing."""
    with open(path, 'a') as file:
        try:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise AlreadyRunning from None
        yield


def open_launchpad() -> int | None:
    path = find_device()
    return os.open(path, os.O_RDWR | os.O_NONBLOCK | os.O_CLOEXEC) if path else None


async def _drive(controller: Controller, changed: asyncio.Event, open_device: Callable[[], int | None], retry: float):
    """Keep one Launchpad painted and listened to, through unplugging."""
    loop = asyncio.get_running_loop()
    reported = None

    def report(state, message, *details):
        nonlocal reported
        if state != reported:
            reported = state
            log.info(message, *details)

    while True:
        pad = None
        try:
            descriptor = open_device()
            if descriptor is None:
                report('absent', 'Waiting for a Launchpad Mini')
            else:
                pad = Launchpad(descriptor)
                report('ready', 'Launchpad ready')
                await _use(pad, controller, changed, loop)
        except OSError as error:
            if pad is None and error.errno in (errno.EBUSY, errno.EAGAIN):
                report('busy', 'Another program is using the Launchpad')
            elif pad is None:
                report(error.errno, 'Cannot open the Launchpad: %s', error)
            else:
                report('lost', 'Launchpad disconnected')
        finally:
            controller.released()
            if pad:
                pad.close()
        await asyncio.sleep(retry)


async def _use(pad: Launchpad, controller: Controller, changed: asyncio.Event, loop):
    lost = None

    def readable():
        nonlocal lost
        try:
            for event in pad.read():
                controller.press(event)
        except OSError as error:
            lost = error
            loop.remove_reader(pad.descriptor)
        changed.set()

    loop.add_reader(pad.descriptor, readable)
    try:
        while not lost:
            changed.clear()
            pad.paint(controller.frame())
            await changed.wait()
            await asyncio.sleep(SETTLE)
        raise lost
    finally:
        loop.remove_reader(pad.descriptor)


async def run(*, open_device: Callable[[], int | None] = open_launchpad, pins: PinStore | None = None,
              pairing_path: Path = PAIRING, foreground: Callable[[str], bool] = focus_window,
              retry: float = 1, read_limits: Callable[[str], Awaitable[str]] = limits.fetch,
              kanban: Path = tasks.KANBAN, seen: Path = tasks.SEEN, task_interval: float = 10) -> None:
    """Run until cancelled."""
    opens: asyncio.Queue = asyncio.Queue()
    changed = asyncio.Event()
    controller = Controller(opens.put_nowait, pins or PinStore(), tasks.Tasks(seen))

    def on_event(event):
        controller.apply(event)
        changed.set()

    def on_shown(summary):
        controller.tasks.shown(summary)
        changed.set()

    async with asyncio.TaskGroup() as group:
        group.create_task(serve(on_event, opens, pairing_path=pairing_path, foreground=foreground,
                                listed=controller.roster.has, on_shown=on_shown))
        group.create_task(limits.watch(controller.limits, changed.set, read_limits))
        group.create_task(tasks.watch(controller.tasks, changed.set, kanban, interval=task_interval))
        group.create_task(_drive(controller, changed, open_device, retry))


async def _until_stopped():
    task = asyncio.current_task()
    for stop in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        asyncio.get_running_loop().add_signal_handler(stop, task.cancel)
    try:
        await run()
    except asyncio.CancelledError:
        log.info('Stopped')


def main() -> None:
    logging.basicConfig(level=logging.INFO, format='%(message)s')
    lock = Path(os.environ.get('XDG_RUNTIME_DIR') or tempfile.gettempdir()) / 'agentpad.lock'
    try:
        with single_instance(lock):
            asyncio.run(_until_stopped())
    except AlreadyRunning:
        sys.exit('AgentPad is already running.')


if __name__ == '__main__':
    main()
