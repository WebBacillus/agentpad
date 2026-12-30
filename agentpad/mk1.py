"""Novation Launchpad Mini MK1 over the Linux raw MIDI device.

Button numbers, colors and flashing were confirmed on the physical device.
"""
import errno
import os
from dataclasses import dataclass
from pathlib import Path

from .views import Frame, Light

USB_ID = '1235:0036'
NOTE, CONTROL = 0x90, 0xB0
RESET = bytes((CONTROL, 0, 0))
AUTO_FLASH = bytes((CONTROL, 0, 0x28))
STEADY = 0x0C  # write both LED buffers; without the copy bit the device flashes
DARK = STEADY
COLORS = {  # green level * 16 + red level
    ('green', True): 0x30, ('green', False): 0x10, ('yellow', True): 0x31,
    ('amber', True): 0x33, ('red', True): 0x03,
}


@dataclass(frozen=True, slots=True)
class PadEvent:
    kind: str  # 'top' or 'side'
    index: int
    pressed: bool


def decode_pad(message: bytes) -> PadEvent | None:
    """One MIDI message; None for grid pads, which are only indicators."""
    if len(message) != 3:
        return None
    status, number, value = message
    if status == CONTROL and 104 <= number < 112:
        return PadEvent('top', number - 104, value > 0)
    if status == NOTE and number < 128 and number % 16 == 8:
        return PadEvent('side', number // 16, value > 0)
    return None


def _value(light: Light) -> int:
    if light.color is None:
        return DARK
    return COLORS[light.color, light.bright] | (0x08 if light.flash else STEADY)


def _messages(frame: Frame) -> dict[tuple[int, int], int]:
    lights = {(NOTE, 16 * r + c): _value(light) for r, row in enumerate(frame.grid) for c, light in enumerate(row)}
    lights |= {(NOTE, 16 * r + 8): _value(light) for r, light in enumerate(frame.side)}
    return lights | {(CONTROL, 104 + c): _value(light) for c, light in enumerate(frame.top)}


def find_device(root: Path = Path('/proc/asound')) -> str | None:
    for path in sorted(root.glob('card[0-9]*/usbid')):
        try:
            if path.read_text().strip() == USB_ID:
                return f'/dev/snd/midiC{path.parent.name.removeprefix("card")}D0'
        except OSError:
            pass  # unplugged while looking
    return None


class Launchpad:
    """Owns an open, non-blocking descriptor. Any OSError means the device is gone."""

    def __init__(self, descriptor: int):
        self.descriptor = descriptor
        self._pending = b''
        self._shown: dict[tuple[int, int], int] = {}
        try:
            self._write(RESET + AUTO_FLASH)
        except OSError:
            os.close(descriptor)
            raise

    def paint(self, frame: Frame) -> None:
        wanted = _messages(frame)
        changes = {at: value for at, value in wanted.items() if self._shown.get(at, DARK) != value}
        if changes:
            self._write(b''.join(bytes((*at, value)) for at, value in changes.items()))
            self._shown = wanted

    def read(self) -> list[PadEvent]:
        try:
            data = os.read(self.descriptor, 1024)
        except BlockingIOError:
            return []
        if not data:
            raise OSError(errno.ENODEV, 'Launchpad disconnected')
        self._pending += data
        events = []
        while len(self._pending) >= 3:
            if self._pending[0] < 0x80:  # joined mid-message
                self._pending = self._pending[1:]
                continue
            if event := decode_pad(self._pending[:3]):
                events.append(event)
            self._pending = self._pending[3:]
        return events

    def close(self) -> None:
        try:
            self._write(RESET)
        except OSError:
            pass
        os.close(self.descriptor)

    def _write(self, data: bytes) -> None:
        # A full repaint is 240 bytes and the kernel buffers 4096, so a short
        # write means the device stopped taking data. Reopening starts clean.
        if os.write(self.descriptor, data) != len(data):
            raise OSError(errno.EIO, 'Launchpad stopped accepting data')
