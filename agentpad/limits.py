"""How much of the Claude and Codex accounts is left, as Hermes reports it."""
import asyncio
import json
import logging
import math
import shutil
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

HOUR, DAY = timedelta(hours=1), timedelta(days=1)
# Hermes's name for each limit, and what one square of its reset bar means.
WINDOWS = {
    'anthropic': (('Current session', HOUR), ('Current week', DAY)),
    'openai-codex': (('Session', HOUR), ('Weekly', DAY)),
}
REFRESH = timedelta(minutes=5)
EXPIRES = timedelta(minutes=11)  # outlives one missed refresh
TICK = 60  # seconds between repaints, so the reset bars count down

log = logging.getLogger('agentpad')


@dataclass(frozen=True, slots=True)
class Window:
    left: float  # percent
    resets_at: datetime | None


@dataclass(frozen=True, slots=True)
class Reading:
    left: float  # percent
    units: float | None  # hours or days until the reset

    @property
    def squares(self) -> int:
        """Reset bar length; a started hour or day counts."""
        return min(8, math.ceil(self.units)) if self.units else 0


def _window(row) -> Window | None:
    used, resets = row['used_percent'], row['resets_at']
    if used is None:
        return None
    if type(used) not in (int, float) or not math.isfinite(used):
        raise ValueError('invalid percentage')
    resets = None if resets is None else datetime.fromisoformat(resets)
    if resets and resets.tzinfo is None:
        raise ValueError('reset time has no timezone')
    return Window(min(100, max(0, 100 - used)), resets)


def parse(provider: str, text: str) -> tuple[Window | None, ...]:
    """The account's windows in display order. Raises ValueError."""
    try:
        rows = {row['label']: row for row in json.loads(text)['windows']}
        return tuple(_window(rows[label]) if label in rows else None for label, _ in WINDOWS[provider])
    except (KeyError, TypeError) as error:
        raise ValueError('unexpected usage report') from error


class Limits:
    def __init__(self):
        self._seen: dict[str, tuple[datetime, tuple[Window | None, ...]]] = {}

    def update(self, provider: str, windows: tuple[Window | None, ...], now: datetime) -> None:
        self._seen[provider] = now, windows

    def current(self, now: datetime) -> tuple[Reading | None, ...]:
        """Session and week for each account; None when there is no current number."""
        readings = []
        for provider, shown in WINDOWS.items():
            at, windows = self._seen.get(provider, (now, (None,) * len(shown)))
            for window, (_, unit) in zip(windows, shown, strict=True):
                if not window or now - at > EXPIRES or (window.resets_at and window.resets_at <= now):
                    readings.append(None)
                else:
                    readings.append(Reading(window.left, window.resets_at and (window.resets_at - now) / unit))
        return tuple(readings)


async def fetch(provider: str, timeout: float = 60) -> str:
    """Ask Hermes, which already holds the logins. Raises OSError."""
    program = shutil.which('hermes') or Path.home() / '.local/bin/hermes'
    process = await asyncio.create_subprocess_exec(
        program, 'usage', '--provider', provider, '--json', stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    try:
        output, _ = await asyncio.wait_for(process.communicate(), timeout)
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
    if process.returncode:
        raise OSError('Hermes could not read them')
    return output.decode(errors='replace')


async def watch(limits: Limits, changed: Callable[[], None], read: Callable[[str], Awaitable[str]] = fetch, *,
                now: Callable[[], datetime] = lambda: datetime.now(UTC), sleep=asyncio.sleep) -> None:
    """Refresh both accounts for as long as the program runs."""
    failing = set()

    async def refresh(provider):
        try:
            limits.update(provider, parse(provider, await read(provider)), now())
            failing.discard(provider)
        except (OSError, ValueError) as error:  # OSError includes timeouts
            if provider not in failing:
                failing.add(provider)
                log.warning('No current limits for %s: %s', provider, str(error) or 'timed out')
        changed()

    asked = None
    while True:
        # Wall clock, so waking from suspend refreshes within a tick.
        if asked is None or now() - asked >= REFRESH:
            asked = now()
            await asyncio.gather(*(refresh(provider) for provider in WINDOWS))
        await sleep(TICK)
        changed()
