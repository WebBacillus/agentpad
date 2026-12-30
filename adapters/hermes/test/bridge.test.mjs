import {test} from 'node:test'
import assert from 'node:assert/strict'
import {spawn} from 'node:child_process'
import {once} from 'node:events'
import {mkdtemp, readFile, rm} from 'node:fs/promises'
import {registerHooks} from 'node:module'
import {tmpdir} from 'node:os'
import {join} from 'node:path'
import {fileURLToPath} from 'node:url'

const hooks = registerHooks({resolve(spec,context,next) {
  if (spec === '@hermes/plugin-sdk') return {shortCircuit:true,url:'data:text/javascript,export const host=globalThis.sdkHost'}
  return next(spec,context)
}})
const {createBridge} = await import('../plugin.js')
hooks.deregister()

const PAIRING = {v:1, port:4242, token:'secret-token', proof:'secret-proof'}
const SNAPSHOT = {sessions:[{storedId:'a',busy:false,waiting:false,used:null,max:null}],focused:'a',visible:false}
const tick = () => new Promise(resolve => setImmediate(resolve))

function harness(pairing = PAIRING) {
  const sockets = [], opens = [], lists = []
  class Socket {
    constructor(url) { this.url = url; this.sent = []; sockets.push(this) }
    send(raw) { this.sent.push(JSON.parse(raw)) }
    close() { if (!this.closed) { this.closed = true; this.onclose?.() } }
    receive(value) { this.onmessage({data:JSON.stringify(value)}) }
  }
  const state = {pairing}
  const bridge = createBridge({profile:'default', Socket, retry:1000,
    readPairing: async () => state.pairing, snapshot: () => SNAPSHOT, showTasks: async list => { lists.push(list); return state.shows }, open: (id,unvisited) => opens.push(unvisited ? [id,'unvisited'] : id)})
  return {bridge, sockets, opens, lists, state}
}

async function connected() {
  const h = harness()
  await tick()
  const [socket] = h.sockets
  socket.onopen()
  socket.receive({v:1,type:'welcome',proof:'secret-proof',epoch:'e1'})
  return {...h, socket}
}

const focus = {type:'focus',profile:'default',storedId:'a',visible:true}

test('authenticates first, keeps the secret out of the URL, then sends a snapshot', async () => {
  const {bridge,socket} = await connected()
  assert.equal(socket.url,'ws://127.0.0.1:4242')
  bridge.send(focus)
  assert.deepEqual(socket.sent,[
    {v:1,type:'auth',token:'secret-token'},
    {v:1,epoch:'e1',seq:1,adapter:'hermes',profile:'default',type:'snapshot',...SNAPSHOT},
    {v:1,epoch:'e1',seq:2,adapter:'hermes',profile:'default',type:'focus',storedId:'a',visible:true}])
  bridge.dispose()
})

test('an impostor on the port gets no activity', async () => {
  for (const claim of [{type:'welcome',proof:'guess',epoch:'e1'}, {type:'open',epoch:null,storedId:'a'}]) {
    const {bridge,sockets,opens} = harness()
    await tick()
    const [socket] = sockets
    socket.onopen()
    bridge.send(focus)
    socket.receive({v:1,...claim})
    assert.equal(socket.closed,true)
    assert.deepEqual(socket.sent.map(m => m.type),['auth'])
    assert.deepEqual(opens,[])
    bridge.dispose()
  }
})

test('resync starts a new epoch and opens from the old one are ignored', async () => {
  const {bridge,socket,opens} = await connected()
  bridge.send(focus)
  socket.receive({v:1,type:'resync',epoch:'e2'})
  assert.deepEqual([socket.sent.at(-1).type,socket.sent.at(-1).epoch,socket.sent.at(-1).seq],['snapshot','e2',1])
  socket.receive({v:1,type:'open',epoch:'e1',storedId:'a'})
  socket.receive({v:1,type:'open',epoch:'e2',storedId:'a'})
  socket.receive({v:1,type:'open',epoch:'e2',storedId:'p',unvisited:true})
  assert.deepEqual(opens,['a',['p','unvisited']])
  bridge.dispose()
})

test('reconnects with freshly read pairing and settles waiting foreground requests', async t => {
  t.mock.timers.enable({apis:['setTimeout']})
  const {bridge,socket,sockets,state} = await connected()
  const raised = bridge.foreground('token')
  assert.equal(socket.sent.at(-1).type,'foreground')
  state.pairing = {...PAIRING,port:4343,token:'next'}
  socket.close()
  assert.equal(await raised,false)
  assert.equal(await bridge.foreground('token'),false)
  t.mock.timers.tick(1000)
  await tick()
  assert.equal(sockets[1].url,'ws://127.0.0.1:4343')
  bridge.dispose()
  t.mock.timers.tick(5000)
  await tick()
  assert.equal(sockets.length,2)
})

test('waits quietly while the core is not running', async t => {
  t.mock.timers.enable({apis:['setTimeout']})
  const h = harness(null)
  await tick()
  assert.equal(h.sockets.length,0)
  h.state.pairing = PAIRING
  t.mock.timers.tick(1000)
  await tick()
  assert.equal(h.sockets.length,1)
  h.bridge.dispose()
})

// The other half of the contract: the real Python core on a real socket.
const CORE = `
import asyncio, sys, json
from pathlib import Path
from agentpad.bridge import serve
async def main():
    opens = asyncio.Queue()
    def seen(event):
        print(json.dumps([event.type, event.stored_id, event.data]), flush=True)
        if event.type == 'focus':
            opens.put_nowait(event.key)
    def raised(token):
        print(json.dumps(['raise', token, {}]), flush=True)
        return True
    await serve(seen, opens, pairing_path=Path(sys.argv[1]), foreground=raised)
try:
    asyncio.run(main())
except KeyboardInterrupt:
    pass
`

test('round trip with the real core over loopback', async () => {
  const root = fileURLToPath(new URL('../../..', import.meta.url))
  const dir = await mkdtemp(join(tmpdir(),'agentpad-'))
  const file = join(dir,'pairing.json')
  const core = spawn(join(root,'.venv/bin/python'),['-c',CORE,file],{cwd:root,stdio:['ignore','pipe','inherit']})
  const lines = []
  core.stdout.on('data', chunk => lines.push(...chunk.toString().trim().split('\n').map(l => JSON.parse(l))))
  let bridge
  try {
    class Socket extends WebSocket { constructor(url) { super(url,{headers:{origin:'file://'}}) } }
    const opened = new Promise((resolve,reject) => {
      const limit = setTimeout(() => reject(new Error('no open request; core saw ' + JSON.stringify(lines))),8000)
      bridge = createBridge({profile:'default',Socket,retry:50,snapshot:() => SNAPSHOT,
        readPairing: async () => { try { return JSON.parse(await readFile(file,'utf8')) } catch { return null } },
        open: async id => { clearTimeout(limit); resolve([id, await bridge.foreground('c958d577-4aee-4a62-b572-02b6a975865b')]) }})
    })
    const wait = setInterval(() => {
      if (!lines.some(l => l[0] === 'snapshot')) return
      clearInterval(wait)
      for (const event of [
        {type:'waiting',waiting:true}, {type:'working',busy:true}, {type:'usage',used:400,max:800},
        {type:'message.start'}, {type:'message.complete',outcome:'failure'},
        {type:'tool.start',toolId:'t',name:'terminal'}, {type:'tool.complete',toolId:'t',outcome:'success'},
        {type:'focus',visible:true}]) bridge.send({profile:'default',storedId:'a',...event})
    },20)
    assert.deepEqual(await opened,['a',true])
    assert.deepEqual(lines.map(l => l[0]),['snapshot','waiting','working','usage','message.start','message.complete',
      'tool.start','tool.complete','focus','raise'])
  } finally {
    bridge?.dispose()
    core.kill('SIGINT')
    await once(core,'exit')
    await rm(dir,{recursive:true,force:true})
  }
})

test('tasks are confirmed only when shown, and ignored from an old epoch', async () => {
  const {bridge,socket,lists,state} = await connected()
  const request = {v:1,type:'tasks',epoch:'e1',id:7,total:1,tasks:[{board:'work',title:'T'}]}
  socket.receive({...request,epoch:'e0'})
  state.shows = false
  socket.receive(request)
  await tick()
  assert.deepEqual(lists,[{total:1,tasks:request.tasks}])
  assert.equal(socket.sent.at(-1).type,'snapshot')
  state.shows = true
  socket.receive(request)
  await tick()
  assert.deepEqual(socket.sent.at(-1),{v:1,epoch:'e1',seq:2,adapter:'hermes',profile:'default',type:'tasks.shown',id:7})
  bridge.dispose()
})
