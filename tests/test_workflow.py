"""Buttons to chats: the controller alone, then the whole core on real sockets."""
import asyncio
import json
import logging
import os
import signal
import socket
import subprocess
import sys
import time
from contextlib import asynccontextmanager

import pytest
from test_bridge import Core, message, paired
from test_tasks import board, put

from agentpad.__main__ import AlreadyRunning, run, single_instance
from agentpad.controller import Controller
from agentpad.mk1 import PadEvent
from agentpad.pins import PinStore
from agentpad.protocol import Event
from agentpad.views import GREEN, View


def key(name):
    return 'hermes', 'default', name


class Desk:
    def __init__(self, pins=None):
        self.opens = []
        self.controller = Controller(self.opens.append, pins)

    def start(self, *names):
        for name in names:
            self.controller.apply(Event('message.start', 'hermes', 'default', name, connection=1))

    def press(self, kind, index):
        self.controller.press(PadEvent(kind, index, True))

    def release(self, kind, index):
        self.controller.press(PadEvent(kind, index, False))

    def tap(self, kind, index):
        self.press(kind, index)
        self.release(kind, index)


@pytest.fixture
def desk():
    return Desk()


def test_side_tap_opens_its_chat_once_on_press(desk):
    desk.start('a', 'b')
    desk.press('side', 1)
    assert desk.opens == [key('b')]
    desk.press('side', 1)  # no release seen in between
    desk.release('side', 1)
    assert desk.opens == [key('b')]
    desk.tap('side', 1)
    assert desk.opens == [key('b')] * 2


def test_empty_rows_and_reserved_buttons_do_nothing(desk):
    before = desk.controller.frame()
    for index in range(8):
        desk.tap('side', index)
    desk.tap('top', 6)
    assert desk.opens == []
    assert desk.controller.frame() == before


def test_view_buttons_start_at_home(desk):
    assert desk.controller.view is View.HOME
    for index, view in enumerate(View):
        desk.tap('top', index)
        assert desk.controller.view is view
        assert desk.controller.frame().top[index] == GREEN


def test_paging_stops_at_both_ends_and_side_buttons_follow(desk):
    desk.start(*'abcdefghi')
    desk.tap('top', 3)
    assert desk.controller.page == 0
    desk.tap('top', 4)
    desk.tap('top', 4)
    assert desk.controller.page == 1
    desk.tap('side', 0)
    assert desk.opens == [key('i')]


def test_page_falls_back_when_the_last_one_disappears(desk):
    desk.start(*'abcdefghi')
    desk.tap('top', 4)
    desk.press('top', 5)
    desk.tap('side', 0)
    desk.controller.apply(Event('disconnect', connection=1))
    desk.tap('side', 0)  # unpinning an unreachable chat clears its row
    assert desk.controller.frame().top[3:5] == desk.controller.frame().top[4:5] * 2
    assert desk.controller.page == 0


def test_pin_chord_pins_without_opening(desk):
    desk.start('a')
    desk.press('top', 5)
    desk.tap('side', 0)
    assert desk.controller.roster.row(0, 0).pinned
    desk.release('top', 5)
    assert desk.opens == []
    desk.tap('side', 0)
    assert desk.opens == [key('a')]


def test_unplugging_releases_held_buttons(desk):
    desk.start('a')
    desk.press('top', 5)
    desk.press('side', 0)
    desk.controller.released()
    assert not desk.controller.pin_held
    desk.press('side', 0)
    assert desk.opens == [key('a')]


def test_failed_pin_save_is_reported_and_harmless(tmp_path, caplog):
    desk = Desk(PinStore(tmp_path / 'file/pins.json'))
    desk.start('a')
    (tmp_path / 'file').write_text('')
    desk.press('top', 5)
    desk.tap('side', 0)
    assert not desk.controller.roster.row(0, 0).pinned
    assert 'pin' in caplog.text.lower()


# --- the whole core ---------------------------------------------------------

class Device:
    """The far end of a fake MIDI port, keeping the lights it was sent."""

    def __init__(self):
        self.ends, self.lights = [], {}
        self.plugged = True

    def open(self):
        if not self.plugged:
            return None
        ours, theirs = socket.socketpair()
        ours.setblocking(False)
        theirs.setblocking(False)
        self.ends.append(theirs)
        return ours.detach()

    def unplug(self):
        self.plugged = False
        self.ends[-1].close()

    def press(self, raw):
        self.ends[-1].send(bytes.fromhex(raw))

    def light(self, control):
        try:
            data = self.ends[-1].recv(65536)
        except (BlockingIOError, OSError):
            data = b''
        for i in range(0, len(data), 3):
            if data[i:i + 3] == b'\xb0\0\0':
                self.lights.clear()
            self.lights[data[i:i + 2].hex()] = data[i + 2]
        return self.lights.get(control, 0x0C)


async def no_limits(provider):
    raise OSError('tests never ask for real accounts')


@asynccontextmanager
async def desk_running(tmp_path, read_limits=no_limits):
    core, device = Core(tmp_path / 'data/pairing.json'), Device()
    task = asyncio.create_task(run(open_device=device.open, pins=PinStore(tmp_path / 'pins.json'),
                                   pairing_path=core.path, foreground=core.foreground, retry=0.02, read_limits=read_limits,
                                   kanban=tmp_path / 'hermes', seen=tmp_path / 'tasks.json', task_interval=0.02))
    try:
        await core.until(lambda: (core.path.exists() and device.ends) or task.done())
        yield core, device
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    assert not core.path.exists()


def test_from_hermes_event_to_light_to_opened_chat(tmp_path):
    async def main():
        async with desk_running(tmp_path) as (core, device):
            async with paired(core, 'a', focused='a') as client:
                await client.send(message('message.start', 2, client.epoch))
                await core.until(lambda: device.light('9008') == 0x38)
                await client.send(message('message.complete', 3, client.epoch, outcome='success'))
                await core.until(lambda: device.light('9008') == 0x3D)
                device.press('90087f900800')
                assert (await client.recv())['storedId'] == 'a'
                await client.send(message('focus', 4, client.epoch, visible=True))
                await core.until(lambda: device.light('9008') == 0x1C)
            await core.until(lambda: device.light('9008') == 0x0C)
    asyncio.run(main())


def test_replugging_repaints_everything(tmp_path):
    async def main():
        async with desk_running(tmp_path) as (core, device):
            async with paired(core, 'a', focused='a') as client:
                await core.until(lambda: device.light('9008') == 0x1C)
                device.press('b06d7f')  # Pin held while the cable comes out
                await core.until(lambda: device.light('b06d') == 0x3F)
                device.unplug()
                await client.send(message('message.start', 2, client.epoch))
                await asyncio.sleep(0.1)
                device.lights.clear()
                device.plugged = True
                await core.until(lambda: len(device.ends) == 2)
                await core.until(lambda: device.light('9008') == 0x38)
                assert device.light('b068') == 0x3C
                assert device.light('b06d') == 0x0C
                device.press('90087f')
                assert (await client.recv())['type'] == 'open'
    asyncio.run(main())


def test_no_button_sends_anything_but_open(tmp_path):
    async def main():
        async with desk_running(tmp_path) as (core, device):
            async with paired(core, 'a', focused='a') as client:
                await core.until(lambda: device.light('9008') == 0x1C)
                for number in range(128):
                    if number != 8:
                        device.press(f'90{number:02x}7f90{number:02x}00')
                for number in (*range(104, 109), 110):
                    device.press(f'b0{number:02x}7fb0{number:02x}00')
                await client.silent()
    asyncio.run(main())


def test_second_copy_is_refused(tmp_path):
    lock = tmp_path / 'agentpad.lock'
    with single_instance(lock):
        with pytest.raises(AlreadyRunning), single_instance(lock):
            pass
    with single_instance(lock):
        pass


@pytest.mark.parametrize('stop', [signal.SIGTERM, signal.SIGINT, signal.SIGHUP])
def test_stopping_the_program_cleans_up(tmp_path, stop):
    env = {**os.environ, 'XDG_CONFIG_HOME': str(tmp_path / 'c'), 'XDG_STATE_HOME': str(tmp_path / 's'),
           'XDG_RUNTIME_DIR': str(tmp_path), 'HOME': str(tmp_path), 'PATH': '/usr/bin:/bin'}  # no real Hermes
    pairing = tmp_path / 'c/Hermes/plugin-files/data/agentpad/pairing.json'
    program = 'import agentpad.__main__ as m; m.find_device = lambda: None; m.main()'  # leave real hardware alone
    command = [sys.executable, '-c', program]
    first = subprocess.Popen(command, env=env, stderr=subprocess.PIPE, text=True)
    try:
        for _ in range(200):
            if pairing.exists():
                break
            assert first.poll() is None
            subprocess.run(['sleep', '0.02'])
        second = subprocess.run(command, env=env, capture_output=True, text=True, timeout=5)
        assert second.returncode == 1 and 'already running' in second.stderr
        assert pairing.exists()
        first.send_signal(stop)
        _, errors = first.communicate(timeout=5)
    finally:
        first.kill()
    assert first.returncode == 0 and 'Traceback' not in errors
    assert not pairing.exists()


def test_restored_pin_opens_before_hermes_mentions_it(tmp_path):
    PinStore(tmp_path / 'pins.json').save({2: key('pinned')})

    async def main():
        async with desk_running(tmp_path) as (core, device):
            async with paired(core, 'a', focused='a') as client:
                await core.until(lambda: device.light('9008') == 0x1C)
                device.press('90287f902800')
                request = await client.recv()
                assert (request['storedId'], request['unvisited']) == ('pinned', True)
    asyncio.run(main())


def test_unpinned_row_reopens_after_hermes_restarts(tmp_path):
    async def main():
        async with desk_running(tmp_path) as (core, device):
            async with paired(core, 'a', focused='a') as client:
                await client.send(message('message.start', 2, client.epoch))
                await core.until(lambda: device.light('9008') == 0x38)
            await core.until(lambda: device.light('9008') == 0x0C)
            async with paired(core, 'b', focused='b') as client:
                await core.until(lambda: device.light('9018') == 0x1C)
                device.press('90087f900800')
                request = await client.recv()
                assert (request['storedId'], request['unvisited']) == ('a', True)
                device.press('90287f902800')  # an empty row still does nothing
                await client.silent()
    asyncio.run(main())


def test_remove_chord_clears_the_row_without_opening(desk):
    desk.start('a', 'b')
    desk.controller.apply(Event('message.complete', 'hermes', 'default', 'a', {'outcome': 'success'}, connection=1))
    desk.press('top', 6)
    desk.tap('side', 0)
    desk.tap('side', 1)  # still working
    desk.tap('side', 5)  # empty
    desk.release('top', 6)
    assert desk.controller.roster.row(0, 0) is None
    assert desk.controller.roster.row(0, 1).key == key('b')
    desk.tap('side', 0)
    assert desk.opens == []
    desk.tap('side', 1)
    assert desk.opens == [key('b')]


def test_pin_wins_when_both_are_held(desk):
    desk.start('a')
    desk.controller.apply(Event('message.complete', 'hermes', 'default', 'a', {'outcome': 'success'}, connection=1))
    desk.press('top', 6)
    desk.press('top', 5)
    desk.tap('side', 0)
    assert desk.controller.roster.row(0, 0).pinned


def test_unplugging_releases_remove(desk):
    desk.start('a')
    desk.press('top', 6)
    desk.controller.released()
    desk.tap('side', 0)
    assert desk.opens == [key('a')]


def test_failed_save_keeps_a_removed_pin(tmp_path, caplog):
    desk = Desk(PinStore(tmp_path / 'file/pins.json'))
    desk.start('a')
    desk.controller.apply(Event('message.complete', 'hermes', 'default', 'a', {'outcome': 'success'}, connection=1))
    desk.controller.roster.toggle_pin(0, 0)
    (tmp_path / 'file/pins.json').unlink()
    (tmp_path / 'file').rmdir()
    (tmp_path / 'file').write_text('')
    desk.press('top', 6)
    desk.tap('side', 0)
    assert desk.controller.roster.row(0, 0).pinned
    assert 'remove' in caplog.text.lower()


def test_limits_reach_the_lights(tmp_path):
    async def read(provider):
        label = {'anthropic': 'Current session', 'openai-codex': 'Session'}[provider]
        return json.dumps({'windows': [{'label': label, 'used_percent': 90, 'resets_at': None}]})

    async def main():
        async with desk_running(tmp_path, read) as (core, device):
            device.press('b06a7fb06a00')
            await core.until(lambda: device.light('9000') == device.light('9040') == 0x0F)
            assert device.light('9001') == device.light('9010') == 0x0C
    asyncio.run(main())


def test_blocked_task_flashes_until_hermes_shows_it(tmp_path):
    db = board(tmp_path / 'hermes', 'work')

    async def main():
        async with desk_running(tmp_path) as (core, device):
            await core.until(lambda: device.light('b068') == 0x3C)
            assert device.light('b06f') == 0x0C
            put(db, 'a', 'blocked', 'blocked', at=int(time.time()))
            await core.until(lambda: device.light('b06f') == 0x3B)
            device.press('b06f7fb06f00')  # Hermes is closed
            await asyncio.sleep(0.1)
            assert device.light('b06f') == 0x3B
            async with paired(core, 'a', focused='a') as client:
                await core.until(lambda: device.light('9008') == 0x1C)
                await client.silent()  # the earlier press is not held for later
                device.press('b06f7fb06f00')
                request = await client.recv()
                assert request == {'v': 1, 'type': 'tasks', 'epoch': client.epoch, 'id': request['id'], 'total': 1,
                                   'tasks': [{'board': 'work', 'title': 'Task a'}]}
                await asyncio.sleep(0.1)
                assert device.light('b06f') == 0x3B  # not confirmed yet
                await client.send(message('tasks.shown', 2, client.epoch, None, id=request['id']))
                await core.until(lambda: device.light('b06f') == 0x3F)
                put(db, 'a', 'ready', 'unblocked')
                await core.until(lambda: device.light('b06f') == 0x0C)
    asyncio.run(main())


def test_tasks_button_opens_kanban_when_nothing_is_blocked(tmp_path):
    async def main():
        async with desk_running(tmp_path) as (core, device):
            async with paired(core, 'a', focused='a') as client:
                await core.until(lambda: device.light('9008') == 0x1C)
                device.press('b06f7fb06f00')
                request = await client.recv()
                assert (request['type'], request['total'], request['tasks']) == ('tasks', 0, [])
                await client.send(message('tasks.shown', 2, client.epoch, None, id=request['id']))
                await client.silent()
                assert device.light('b06f') == 0x0C
    asyncio.run(main())
