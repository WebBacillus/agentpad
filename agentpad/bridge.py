"""Authenticated loopback WebSocket between local agent adapters and the core.

Pairing: each start writes a fresh token and proof to a file only this user can
read, inside the plugin's own Hermes data folder. The client proves it read the
file by sending the token first; the core answers with the proof, so a client
never streams activity to some other process that took over the port.

Ordering: the core issues an epoch. A snapshot with sequence 1 starts it and
updates count up from there. Any gap abandons the epoch and asks for another
snapshot; opens are refused until it arrives.
"""
import asyncio
import hmac
import json
import logging
import os
import secrets
from collections.abc import Callable
from dataclasses import replace
from itertools import count
from pathlib import Path

from websockets.asyncio.server import serve as listen
from websockets.exceptions import ConnectionClosed

from .protocol import VERSION, Event, ProtocolError, SessionKey, decode, parse
from .tasks import Summary

ORIGIN = 'file://'  # packaged Hermes Desktop; a filter, not authentication
PAIRING = Path(os.environ.get('XDG_CONFIG_HOME') or Path.home() / '.config') \
    / 'Hermes/plugin-files/data/agentpad/pairing.json'

log = logging.getLogger('agentpad.bridge')
# websockets logs whole frames at DEBUG, which would include the pairing token.
_wire_log = logging.getLogger('agentpad.bridge.wire')
_wire_log.setLevel(logging.WARNING)


class _Connection:
    def __init__(self, ws, number):
        self.ws, self.number = ws, number
        self.tasks = set()
        self.owner = None  # adapter and profile, from the snapshot
        self.renew()

    def renew(self):
        self.epoch, self.seq, self.known = secrets.token_hex(16), 0, set()
        self.summaries = {}  # id -> task list sent but not confirmed as shown

    async def send(self, kind, **fields):
        try:
            await self.ws.send(json.dumps({'v': VERSION, 'type': kind, **fields}))
        except ConnectionClosed:
            pass  # the reader reports the loss


def _write_pairing(path: Path, port: int) -> dict:
    pairing = {'v': VERSION, 'port': port, 'token': secrets.token_urlsafe(32), 'proof': secrets.token_urlsafe(32)}
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temporary = path.with_name(f'.{path.name}.{secrets.token_hex(8)}')
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(descriptor, 'w') as file:
            json.dump(pairing, file)
        os.replace(temporary, path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
    return pairing


def _remove_pairing(path: Path, pairing: dict):
    try:
        if json.loads(path.read_text()) == pairing:  # a newer core may own it
            path.unlink()
    except (OSError, ValueError):
        pass


async def serve(on_event: Callable[[Event], None], send_open_queue: 'asyncio.Queue[SessionKey | Summary]', *,
                pairing_path: Path = PAIRING, foreground: Callable[[str], bool] | None = None,
                listed: Callable[[SessionKey], bool] = lambda key: False,
                on_shown: Callable[[Summary], None] = lambda summary: None, auth_timeout: float = 2) -> None:
    """Run until cancelled. `foreground` is blocking and runs in a thread.

    Only chats a window reported can be opened, plus those `listed` accepts. `on_shown` hears when the user has a task
    list in front of them.
    """
    pairing: dict = {}
    shown: dict[SessionKey, list[_Connection]] = {}  # most recently shown last
    ready: list[_Connection] = []  # synchronized windows, most recently used last
    numbers, requests = count(1), count(1)

    def learn(connection, key, focused):
        connection.known.add(key)
        order = shown.setdefault(key, [])
        if focused and connection in order:
            order.remove(connection)
        if connection not in order:
            order.insert(len(order) if focused else 0, connection)

    def rank(connection, focused):
        if connection in ready:
            if not focused:
                return
            ready.remove(connection)
        ready.insert(len(ready) if focused else 0, connection)

    def forget(connection):
        if connection in ready:
            ready.remove(connection)
        for key in connection.known:
            shown[key].remove(connection)
            if not shown[key]:
                del shown[key]

    async def authenticate(ws):
        try:
            async with asyncio.timeout(auth_timeout):
                first = parse(await ws.recv())
        except (TimeoutError, ProtocolError):
            return False
        token = first.get('token')
        return (first.keys() == {'v', 'type', 'token'} and first['v'] == VERSION and first['type'] == 'auth'
                and isinstance(token, str)
                and hmac.compare_digest(token.encode('utf-8', 'surrogatepass'), pairing['token'].encode()))

    async def raise_window(connection, token):
        ok = foreground is not None and await asyncio.to_thread(foreground, token)
        await connection.send('foreground.result', token=token, ok=ok)

    async def accept(connection, event):
        if event.epoch != connection.epoch or event.seq <= connection.seq:
            return
        if event.seq != connection.seq + 1 or (event.type == 'snapshot') != (event.seq == 1):
            log.warning('Adapter %d lost an update; requesting a snapshot', connection.number)
            forget(connection)
            connection.renew()
            await connection.send('resync', epoch=connection.epoch)
            return
        connection.seq = event.seq
        if event.type == 'foreground':
            task = asyncio.create_task(raise_window(connection, event.data['token']))
            connection.tasks.add(task)
            task.add_done_callback(connection.tasks.discard)
            return
        if event.type == 'tasks.shown':
            if summary := connection.summaries.pop(event.data['id'], None):
                on_shown(summary)
            return
        if event.type == 'snapshot':
            connection.owner = event.adapter, event.profile
            rank(connection, event.data['visible'])
            for row in event.data['sessions']:
                learn(connection, event.key_for(row['storedId']), row['storedId'] == event.data['focused'])
        elif event.type == 'focus':
            learn(connection, event.key, True)
            rank(connection, True)
        elif event.key not in connection.known:
            return
        on_event(replace(event, connection=connection.number))

    async def handle(ws):
        try:
            if not await authenticate(ws):
                await ws.close(4401, 'authentication failed')
                return
        except ConnectionClosed:
            return
        connection = _Connection(ws, next(numbers))
        log.info('Adapter %d connected', connection.number)
        try:
            await connection.send('welcome', proof=pairing['proof'], epoch=connection.epoch)
            async for raw in ws:
                await accept(connection, decode(raw))
        except ProtocolError as error:
            log.warning('Adapter %d sent an invalid message: %s', connection.number, error)
            await ws.close(4400, 'invalid message')
        except ConnectionClosed:
            pass
        finally:
            forget(connection)
            for task in connection.tasks:
                task.cancel()
            log.info('Adapter %d disconnected', connection.number)
            on_event(Event('disconnect', connection=connection.number))

    async def forward_opens():
        while True:
            key = await send_open_queue.get()
            # Never held for later: a tap must not act after the user moved on.
            if isinstance(key, Summary):
                if ready:
                    target, request = ready[-1], next(requests)
                    target.summaries[request] = key
                    await target.send('tasks', epoch=target.epoch, id=request, total=key.total, tasks=key.rows)
                continue
            visited = key in shown
            if visited:
                windows = shown[key]
            else:
                windows = [c for c in ready if c.owner == key[:2]] if listed(key) else []
            if windows:
                target = windows[-1]
                await target.send('open', epoch=target.epoch, storedId=key[2], unvisited=not visited)

    async with listen(handle, '127.0.0.1', 0, origins=[ORIGIN], max_size=2**17, compression=None,
                      logger=_wire_log) as server:
        pairing.update(_write_pairing(pairing_path, server.sockets[0].getsockname()[1]))
        try:
            await forward_opens()
        finally:
            _remove_pairing(pairing_path, pairing)
