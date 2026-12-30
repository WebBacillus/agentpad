import asyncio
import json
import logging
import stat
from contextlib import asynccontextmanager

import pytest
import websockets

from agentpad.bridge import serve
from agentpad.protocol import ProtocolError, decode
from agentpad.tasks import Summary

ORIGIN = 'file://'
A = ('hermes', 'default', 'a')
B = ('hermes', 'default', 'b')
TOKEN = 'c958d577-4aee-4a62-b572-02b6a975865b'


def session(stored_id, **changes):
    return {'storedId': stored_id, 'busy': False, 'waiting': False, 'used': None, 'max': None, **changes}


def message(kind, seq=1, epoch='e', stored_id='a', **fields):
    if stored_id is not None:
        fields['storedId'] = stored_id
    return {'v': 1, 'epoch': epoch, 'seq': seq, 'adapter': 'hermes', 'profile': 'default', 'type': kind, **fields}


def snapshot(epoch, *ids, focused=None):
    return message('snapshot', 1, epoch, None, sessions=[session(i) for i in ids], focused=focused, visible=False)


# --- decode ---------------------------------------------------------------

def test_decode_returns_typed_event():
    event = decode(json.dumps(message('tool.complete', 4, toolId='t', outcome='failure')))
    assert (event.type, event.seq, event.epoch, event.key) == ('tool.complete', 4, 'e', A)
    assert event.data == {'toolId': 't', 'outcome': 'failure'}


@pytest.mark.parametrize('bad', [
    'not json', '[]', '{}',
    json.dumps({**message('message.start'), 'text': 'private transcript'}),
    json.dumps({**message('message.start'), 'v': 2}),
    json.dumps({**message('message.start'), 'v': True}),
    json.dumps(message('message.start', seq=True)),
    json.dumps(message('message.start', seq=0)),
    json.dumps(message('message.start', stored_id='')),
    json.dumps(message('message.start', stored_id='x' * 300)),
    json.dumps(message('message.start', stored_id=None)),
    json.dumps(message('unknown.kind')),
    json.dumps(message('tool.complete', toolId='t', outcome='maybe')),
    json.dumps(message('tool.start', toolId='t', name='terminal', args={'command': 'private'})),
    json.dumps(message('usage', used=1, max=None)),
    json.dumps(message('usage', used=-1, max=10)),
    json.dumps(message('usage', used=float('nan'), max=10)),
    json.dumps(message('message.start'))[:-1] + ', "v": 1}',
    json.dumps(message('snapshot', stored_id=None, sessions=[session('a', title='private')],
                       focused=None, visible=False)),
    json.dumps(message('snapshot', stored_id=None, sessions=[session('a'), session('a')],
                       focused=None, visible=False)),
    json.dumps(message('snapshot', stored_id=None, sessions=[], focused='a', visible=False)),
    json.dumps(message('foreground', stored_id=None, token='not-a-uuid')),
    json.dumps(message('tasks.shown', stored_id=None, id='1')),
    json.dumps(message('tasks.shown', stored_id=None, id=1, title='private')),
])
def test_decode_rejects_anything_outside_the_allowlist(bad):
    with pytest.raises(ProtocolError) as caught:
        decode(bad)
    assert 'private' not in str(caught.value)


# --- real loopback transport ----------------------------------------------

class Core:
    def __init__(self, path):
        self.path, self.events, self.opens, self.tokens = path, [], asyncio.Queue(), []
        self.shown = []

    @property
    def pairing(self):
        return json.loads(self.path.read_text())

    @property
    def accepted_sequences(self):
        return [e.seq for e in self.events if e.type != 'disconnect']

    def foreground(self, token):
        self.tokens.append(token)
        return True

    async def until(self, check):
        async with asyncio.timeout(2):
            while not check():
                await asyncio.sleep(0.005)


@asynccontextmanager
async def running(tmp_path, listed=lambda key: False):
    core = Core(tmp_path / 'data' / 'pairing.json')
    task = asyncio.create_task(serve(core.events.append, core.opens, pairing_path=core.path,
                                     foreground=core.foreground, listed=listed, on_shown=core.shown.append, auth_timeout=0.2))
    try:
        await core.until(lambda: core.path.exists() or task.done())
        yield core
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    assert not core.path.exists(), 'pairing secret must not outlive the core'


class Client:
    def __init__(self, ws):
        self.ws = ws

    async def send(self, value):
        await self.ws.send(json.dumps(value))

    async def recv(self):
        return json.loads(await asyncio.wait_for(self.ws.recv(), 1))

    async def silent(self):
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(self.ws.recv(), 0.1)


def dial(core, origin=ORIGIN):
    return websockets.connect(f'ws://127.0.0.1:{core.pairing["port"]}', origin=origin)


@asynccontextmanager
async def paired(core, *ids, focused=None):
    async with dial(core) as ws:
        client = Client(ws)
        await client.send({'v': 1, 'type': 'auth', 'token': core.pairing['token']})
        welcome = await client.recv()
        assert welcome['type'] == 'welcome' and welcome['proof'] == core.pairing['proof']
        client.epoch = welcome['epoch']
        await client.send(snapshot(client.epoch, *ids, focused=focused))
        yield client


def run(tmp_path, body, **options):
    async def main():
        async with running(tmp_path, **options) as core:
            await body(core)
    asyncio.run(main())


def test_pairing_file_is_private(tmp_path):
    async def body(core):
        assert stat.S_IMODE(core.path.stat().st_mode) == 0o600
        assert stat.S_IMODE(core.path.parent.stat().st_mode) == 0o700
        assert len(core.pairing['token']) >= 43
        assert core.pairing['token'] != core.pairing['proof']
    run(tmp_path, body)


def test_wrong_origin_is_refused_before_authentication(tmp_path):
    async def body(core):
        for origin in ('https://evil.example', None):
            with pytest.raises(websockets.InvalidStatus) as caught:
                async with dial(core, origin):
                    pass
            assert caught.value.response.status_code == 403
    run(tmp_path, body)


def test_bad_or_missing_authentication_never_reveals_proof(tmp_path):
    async def body(core):
        for first in ({'v': 1, 'type': 'auth', 'token': 'wrong'}, {'v': 1, 'type': 'auth', 'token': 'é'},
                      snapshot('e', 'a'), None):
            async with dial(core) as ws:
                if first:
                    await ws.send(json.dumps(first))
                with pytest.raises(websockets.ConnectionClosed) as caught:
                    await asyncio.wait_for(ws.recv(), 1)
                assert caught.value.rcvd.code == 4401
        assert core.events == []
    run(tmp_path, body)


def test_duplicates_and_stale_updates_are_ignored(tmp_path):
    async def body(core):
        async with paired(core, 'a') as client:
            start = message('message.start', 2, client.epoch)
            await client.send(start)
            await client.send(start)
            await client.send(snapshot(client.epoch, 'a'))
            await client.send(message('message.start', 2, 'old-epoch'))
            await client.silent()
            assert core.accepted_sequences == [1, 2]
    run(tmp_path, body)


def test_gap_suspends_opens_until_fresh_snapshot(tmp_path):
    async def body(core):
        async with paired(core, 'a') as client:
            await client.send(message('message.start', 3, client.epoch))
            resync = await client.recv()
            assert resync['type'] == 'resync' and resync['epoch'] != client.epoch
            core.opens.put_nowait(A)
            await client.silent()
            await client.send(message('message.start', 4, client.epoch))
            await client.send(snapshot(resync['epoch'], 'a'))
            await core.until(lambda: len(core.events) == 2)
            await client.silent()
            core.opens.put_nowait(A)
            assert (await client.recv())['storedId'] == 'a'
            assert core.accepted_sequences == [1, 1]
    run(tmp_path, body)


def test_unknown_ids_are_neither_reported_nor_opened(tmp_path):
    async def body(core):
        async with paired(core, 'a') as client:
            await client.send(message('message.start', 2, client.epoch, 'ghost'))
            core.opens.put_nowait(('hermes', 'default', 'ghost'))
            core.opens.put_nowait(('hermes', 'other', 'a'))
            await client.silent()
            assert core.accepted_sequences == [1]
            await client.send(message('focus', 3, client.epoch, 'b', visible=True))
            await core.until(lambda: len(core.events) == 2)
            core.opens.put_nowait(B)
            assert (await client.recv())['storedId'] == 'b'
    run(tmp_path, body)


def test_malformed_message_closes_the_connection(tmp_path):
    async def body(core):
        async with paired(core, 'a') as client:
            await client.send({**message('message.start', 2, client.epoch), 'text': 'private'})
            with pytest.raises(websockets.ConnectionClosed) as caught:
                await client.recv()
            assert caught.value.rcvd.code == 4400
    run(tmp_path, body)


def test_open_goes_to_the_window_that_showed_the_chat_last(tmp_path):
    async def body(core):
        async with paired(core, 'a', focused='a') as first, paired(core, 'a') as second:
            await core.until(lambda: len(core.events) == 2)
            core.opens.put_nowait(A)
            assert (await first.recv())['type'] == 'open'
            await second.send(message('focus', 2, second.epoch, 'a', visible=True))
            await core.until(lambda: len(core.events) == 3)
            core.opens.put_nowait(A)
            assert (await second.recv())['type'] == 'open'
            await first.silent()
    run(tmp_path, body)


def test_loss_reports_disconnect_and_drops_opens(tmp_path):
    async def body(core):
        async with paired(core, 'a'):
            await core.until(lambda: len(core.events) == 1)
        await core.until(lambda: core.events[-1].type == 'disconnect')
        assert core.events[-1].connection == core.events[0].connection
        core.opens.put_nowait(A)
        await core.until(core.opens.empty)
        async with paired(core, 'a') as client:
            await client.silent()
            assert core.events[-1].connection != core.events[0].connection
    run(tmp_path, body)


def test_foreground_request_round_trip(tmp_path):
    async def body(core):
        async with paired(core, 'a') as client:
            await client.send(message('foreground', 2, client.epoch, None, token=TOKEN))
            assert await client.recv() == {'v': 1, 'type': 'foreground.result', 'token': TOKEN, 'ok': True}
            assert core.tokens == [TOKEN]
            assert core.accepted_sequences == [1]
    run(tmp_path, body)


def test_secrets_never_reach_server_logs(tmp_path, caplog):
    secrets = []

    async def body(core):
        secrets.extend((core.pairing['token'], core.pairing['proof']))
        async with paired(core, 'a'):
            pass
    # The test's own client would log its frames; only the server is under test.
    logging.getLogger('websockets.client').setLevel(logging.WARNING)
    with caplog.at_level(logging.DEBUG):
        run(tmp_path, body)
    # Long frames are logged shortened, so look for the start of each secret.
    assert len(secrets) == 2 and not any(s[:8] in caplog.text for s in secrets)


LISTED = {'listed': lambda key: key == B}


def test_unvisited_row_opens_in_the_window_used_last(tmp_path):
    async def body(core):
        async with paired(core, 'a') as first, paired(core, 'c') as second:
            await second.send(message('focus', 2, second.epoch, 'c', visible=True))
            await core.until(lambda: len(core.events) == 3)
            core.opens.put_nowait(B)
            assert await second.recv() == {'v': 1, 'type': 'open', 'epoch': second.epoch, 'storedId': 'b', 'unvisited': True}
            core.opens.put_nowait(('hermes', 'default', 'ghost'))
            await first.silent()
            core.opens.put_nowait(A)
            assert (await first.recv())['unvisited'] is False
    run(tmp_path, body, **LISTED)


def test_unvisited_row_waits_for_a_matching_synchronized_window(tmp_path):
    async def body(core):
        async with paired(core, 'a') as client:
            await client.send(message('message.start', 9, client.epoch))
            assert (await client.recv())['type'] == 'resync'
            core.opens.put_nowait(B)
            await client.silent()
    run(tmp_path, body, **LISTED)

    async def other_profile(core):
        async with paired(core, 'a') as client:
            await core.until(lambda: core.events)
            core.opens.put_nowait(('hermes', 'work', 'b'))
            await client.silent()
    run(tmp_path, other_profile, listed=lambda key: True)


def test_tasks_go_to_the_window_used_last_and_are_confirmed_once(tmp_path):
    summary = Summary(1, ({'board': 'work', 'title': 'T'},), {'work': 3})

    async def body(core):
        async with paired(core, 'a') as first, paired(core, 'b') as second:
            await second.send(message('focus', 2, second.epoch, 'b', visible=True))
            await core.until(lambda: len(core.events) == 3)
            core.opens.put_nowait(summary)
            request = await second.recv()
            await first.silent()
            await first.send(message('tasks.shown', 2, first.epoch, None, id=request['id']))
            await second.send(message('tasks.shown', 3, second.epoch, None, id=999))
            for seq in (4, 5):
                await second.send(message('tasks.shown', seq, second.epoch, None, id=request['id']))
            await second.send(message('foreground', 6, second.epoch, None, token=TOKEN))
            assert (await second.recv())['ok']
            assert core.shown == [summary]
            assert len(core.events) == 3
    run(tmp_path, body)
