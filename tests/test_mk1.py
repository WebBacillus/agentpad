import os
import socket

import pytest

from agentpad.mk1 import Launchpad, PadEvent, decode_pad, find_device
from agentpad.views import AMBER, DIM_GREEN, GREEN, OFF, RED, YELLOW, Frame, flashing

# Recorded from the physical Launchpad Mini MK1 (USB 1235:0036), 2026-12-30.
RECORDED = {
    'b0687f': ('top', 0), 'b0697f': ('top', 1), 'b06a7f': ('top', 2), 'b06b7f': ('top', 3),
    'b06c7f': ('top', 4), 'b06d7f': ('top', 5), 'b06e7f': ('top', 6), 'b06f7f': ('top', 7),
    '90087f': ('side', 0), '90187f': ('side', 1), '90287f': ('side', 2), '90387f': ('side', 3),
    '90487f': ('side', 4), '90587f': ('side', 5), '90687f': ('side', 6), '90787f': ('side', 7),
}


@pytest.mark.parametrize('raw, control', RECORDED.items())
def test_recorded_buttons(raw, control):
    message = bytes.fromhex(raw)
    assert decode_pad(message) == PadEvent(*control, True)
    assert decode_pad(message[:2] + b'\0') == PadEvent(*control, False)


@pytest.mark.parametrize('raw', ['90007f', '90077f', '90707f', '90777f', '90247f', '90097f', 'b0677f', 'b0707f', '80087f', 'f8', ''])
def test_everything_else_is_ignored(raw):
    assert decode_pad(bytes.fromhex(raw)) is None


def frame(**lights):
    grid = [[OFF] * 8 for _ in range(8)]
    side, top = [OFF] * 8, [OFF] * 8
    for name, light in lights.items():
        kind, *at = name.split('_')
        if kind == 'grid':
            grid[int(at[0])][int(at[1])] = light
        else:
            (side if kind == 'side' else top)[int(at[0])] = light
    return Frame(tuple(map(tuple, grid)), tuple(side), tuple(top))


@pytest.fixture
def pair():
    ours, device = socket.socketpair()
    ours.setblocking(False)
    device.setblocking(False)
    yield Launchpad(ours.detach()), device
    device.close()


def sent(device):
    try:
        data = device.recv(4096)
    except BlockingIOError:
        return []
    return [data[i:i + 3].hex() for i in range(0, len(data), 3)]


def test_opening_resets_and_enables_flashing(pair):
    assert sent(pair[1]) == ['b00000', 'b00028']


# Values confirmed by eye on the device.
@pytest.mark.parametrize('light, value', [
    (GREEN, '3c'), (DIM_GREEN, '1c'), (YELLOW, '3d'), (AMBER, '3f'), (RED, '0f'),
    (flashing(GREEN), '38'), (flashing(AMBER), '3b'), (flashing(RED), '0b')])
def test_colors(pair, light, value):
    pad, device = pair
    sent(device)
    pad.paint(frame(grid_7_7=light, side_1=light, top_5=light))
    assert sorted(sent(device)) == sorted(['9077' + value, '9018' + value, 'b06d' + value])


def test_only_changes_are_sent(pair):
    pad, device = pair
    pad.paint(frame(side_0=GREEN, top_0=GREEN))
    sent(device)
    pad.paint(frame(side_0=GREEN, top_0=GREEN))
    assert sent(device) == []
    pad.paint(frame(side_0=RED))
    assert sorted(sent(device)) == ['90080f', 'b0680c']


def test_split_and_joined_reads(pair):
    pad, device = pair
    device.send(bytes.fromhex('90087f9008'))
    assert pad.read() == [PadEvent('side', 0, True)]
    device.send(bytes.fromhex('00b0687f90007f'))
    assert pad.read() == [PadEvent('side', 0, False), PadEvent('top', 0, True)]
    assert pad.read() == []


def test_loss_is_an_error_and_close_clears_the_lights(pair):
    pad, device = pair
    sent(device)
    pad.close()
    assert sent(device) == ['b00000']
    ours, other = socket.socketpair()
    lost = Launchpad(ours.detach())
    other.close()
    with pytest.raises(OSError):
        lost.read()
    lost.close()


def test_device_that_vanishes_while_opening_is_released():
    ours, device = socket.socketpair()
    device.close()
    descriptor = ours.detach()
    with pytest.raises(OSError):
        Launchpad(descriptor)
    with pytest.raises(OSError):
        os.fstat(descriptor)


def test_device_is_found_by_usb_id(tmp_path):
    for card, usb in (('card0', None), ('card1', '1235:0113'), ('card2', '1235:0036')):
        (tmp_path / card).mkdir()
        if usb:
            (tmp_path / card / 'usbid').write_text(usb + '\n')
    assert find_device(tmp_path) == '/dev/snd/midiC2D0'
    (tmp_path / 'card2/usbid').unlink()
    assert find_device(tmp_path) is None
