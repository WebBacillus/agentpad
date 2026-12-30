import {afterEach, test} from 'node:test'
import assert from 'node:assert/strict'
import {registerHooks} from 'node:module'
const hooks = registerHooks({resolve(spec,context,next) {
  if (spec === '@hermes/plugin-sdk') return {shortCircuit:true,url:'data:text/javascript,export const host=globalThis.sdkHost;export const PALETTE_AREA="palette"'}
  return next(spec,context)
}})
const {createAdapter,default:plugin} = await import('../plugin.js')
hooks.deregister()

const live = []
afterEach(() => { for (const adapter of live.splice(0)) adapter.dispose() })

// Limits and gaps measured on a live Hermes, 2026-12-30: more than 200 rows is
// refused, only the stored scope lists saved chats, and `local-` chats are absent.
function listStored(stored, {scope,limit,query}) {
  if (limit > 200) throw new Error('JsonRpcGatewayError: invalid_params')
  if (scope !== 'stored') return {sessions:[]}
  return {sessions:stored.filter(id => !id.startsWith('local-') && id.includes(query ?? '')).slice(0,limit).map(id => ({id,title:'private'}))}
}

function fixture() {
  const values = { focusedSessionId:'r', focusedStoredSessionId:'a', focusedSessionProfile:'default',
    profile:'default', busyBySession:{}, focusedUsage:null, gateway:'open' }
  const listeners = new Map(), events = [], opened = []
  const state = Object.fromEntries(Object.keys(values).map(k => [k, {
    get: () => values[k], listen: fn => { listeners.set(k, fn); return () => listeners.delete(k) }
  }]))
  const requests = []
  const host = {state, pending:[], request: async (method,params) => {requests.push([method,params]); return method === 'session.list' ? listStored(host.stored,params) : {approvals:host.pending}}, stored:[],
    listPersistedSessions: async (route,{profile,limit}) => ({sessions:host.stored.filter(id => profile === 'default').slice(0,Math.min(500,limit)).map(id => ({id,title:'private'}))}),
    openSession: async id => {opened.push(id)},
    onEvent: (key, fn) => {listeners.set(key,fn); return () => listeners.delete(key)}}
  const doc = Object.assign(new EventTarget(), {visibilityState:'hidden',hasFocus:()=>false})
  const adapter = createAdapter(host, e => events.push(e), doc)
  live.push(adapter)
  return {adapter, events, opened, listeners, doc, values, host, requests,
    async set(k,v){values[k]=v; listeners.get(k)?.(v); await Promise.resolve()}}
}

test('reassigned runtime id cannot open its old stored chat', async () => {
  const {set,adapter,opened} = fixture()
  await set('focusedStoredSessionId','b')
  await adapter.open('a')
  assert.equal(opened.length,0)
  await adapter.open('b')
  assert.deepEqual(opened,['b'])
})

test('acknowledgment requires a visible, focused window and matching chat', async () => {
  const {adapter,doc} = fixture()
  assert.equal(await adapter.open('a'), false)
  doc.visibilityState = 'visible'
  assert.equal(await adapter.open('a'), false)
  doc.hasFocus = () => true
  assert.equal(await adapter.open('a'), true)
})

test('background activity stays with the mapped chat and excludes sensitive fields', async () => {
  const {set,listeners,events,adapter} = fixture()
  await set('focusedSessionId',null)
  await set('focusedStoredSessionId','b')
  await set('focusedSessionId','s')
  await set('busyBySession',{r:true})
  const payload = {tool_id:'call',name:'terminal',args:{command:'private'}}
  listeners.get('*')?.({type:'tool.start',session_id:'r',payload})
  assert.ok(events.some(e => e.storedId==='a' && e.type==='working' && e.busy))
  assert.deepEqual(events.at(-1),{type:'tool.start',profile:'default',storedId:'a',toolId:'call',name:'terminal'})
  adapter.dispose()
  assert.equal(listeners.size,0)
})

test('only explicit tool results determine outcomes; reconnect forgets mappings', async () => {
  const {listeners,events,set,adapter} = fixture()
  for (const result of [{success:true},{error:'private'},'ambiguous']) {
    listeners.get('*')({type:'tool.complete',session_id:'r',payload:{tool_id:'t',result}})
  }
  assert.deepEqual(events.filter(e=>e.type==='tool.complete').map(e=>e.outcome), ['success','failure','unknown'])
  assert.ok(!JSON.stringify(events).includes('private'))
  await set('gateway','connecting')
  await set('focusedSessionId',null)
  await set('gateway','open')
  assert.deepEqual(adapter.snapshot().sessions,[])
})

test('focus, measured usage and pending prompts carry metadata only', async () => {
  const {set,events,listeners} = fixture()
  await set('focusedUsage',{context_used:400,context_max:800,total:999})
  assert.deepEqual(events.at(-1),{profile:'default',storedId:'a',type:'usage',used:400,max:800})
  listeners.get('*')({type:'approval.request',session_id:'r',payload:{command:'private'}})
  assert.deepEqual(events.at(-1),{type:'waiting',profile:'default',storedId:'a',waiting:true})
  assert.equal(events.find(e=>e.type==='focus').visible,false)
  assert.ok(!JSON.stringify(events).includes('private'))
})

test('Desktop exposes a disposable plugin', () => {
  assert.equal(plugin?.id,'agentpad')
  assert.equal(typeof plugin.register,'function')
})

test('packaged Desktop JSON strings preserve exit codes without exposing output', () => {
  const {listeners,events} = fixture()
  for (const [i,result] of ['{"exit_code":0}', '{"output":"private","exit_code":7}', 'not JSON'].entries()) {
    listeners.get('*')({type:'tool.complete',session_id:'r',payload:{tool_id:String(i),name:'terminal',result}})
  }
  assert.deepEqual(events.slice(-3).map(e=>e.outcome), ['success','failure','unknown'])
  assert.ok(!JSON.stringify(events).includes('private'))
})

test('optional foreground request marks only the selected document and restores its title', async () => {
  const {adapter,doc} = fixture()
  doc.title = 'Original'
  const requests = []
  const ok = await adapter.open('a', async token => {
    requests.push(token)
    assert.equal(doc.title, 'AgentPad:' + token)
    doc.visibilityState = 'visible'
    doc.hasFocus = () => true
    return true
  })
  assert.equal(requests.length,1)
  assert.equal(ok,true)
  assert.equal(doc.title,'Original')
})

test('failed focus cannot overwrite a new title or acknowledge the chat', async () => {
  const {adapter,doc} = fixture()
  doc.title = 'Original'
  assert.equal(await adapter.open('a', async () => {doc.title='New'; return false}),false)
  assert.equal(doc.title,'New')
})

const fire = (f, type, payload = {}) => f.listeners.get('*')({type, session_id:'r', payload})
const waits = f => f.events.filter(e => e.type === 'waiting').map(e => e.waiting)
const settle = () => new Promise(resolve => setImmediate(resolve))

test('a running clarify tool waits for the user until it completes', () => {
  const f = fixture()
  fire(f,'tool.start',{tool_id:'q',name:'clarify'})
  fire(f,'tool.start',{tool_id:'t',name:'terminal'})
  fire(f,'tool.complete',{tool_id:'t',result:{exit_code:0}})
  assert.deepEqual(waits(f),[true])
  fire(f,'tool.complete',{tool_id:'q',result:{}})
  assert.deepEqual(waits(f),[true,false])
  f.adapter.dispose()
})

test('pending approvals are polled only while a tool runs and never leak the command', async t => {
  t.mock.timers.enable({apis:['setInterval']})
  const f = fixture()
  f.host.pending = [{command:'private'}]
  t.mock.timers.tick(5000)
  assert.equal(f.requests.length,0)
  fire(f,'tool.start',{tool_id:'t',name:'terminal'})
  t.mock.timers.tick(2000)
  await settle()
  assert.deepEqual(f.requests,[['approval.pending',{session_id:'r'}]])
  assert.deepEqual(waits(f),[true])
  f.host.pending = []
  t.mock.timers.tick(2000)
  await settle()
  assert.deepEqual(waits(f),[true,false])
  assert.ok(!JSON.stringify(f.events).includes('private'))
  f.adapter.dispose()
  t.mock.timers.tick(5000)
  assert.equal(f.requests.length,2)
})

test('an approval answer that arrives after the turn ended cannot relight the row', async t => {
  t.mock.timers.enable({apis:['setInterval']})
  const f = fixture()
  f.host.pending = [{}]
  fire(f,'tool.start',{tool_id:'t',name:'terminal'})
  t.mock.timers.tick(2000)
  fire(f,'message.complete',{status:'interrupted'})
  await settle()
  assert.deepEqual(waits(f),[])
  f.adapter.dispose()
})

test('turn end reports its real status and clears a forgotten prompt', () => {
  const f = fixture()
  for (const status of ['complete','error','interrupted',undefined]) {
    fire(f,'approval.request',{prompt_id:'p'})
    fire(f,'message.complete',{status,text:'private'})
  }
  assert.deepEqual(f.events.filter(e=>e.type==='message.complete').map(e=>e.outcome),['success','failure','cancelled','unknown'])
  assert.equal(waits(f).at(-1),false)
  assert.ok(!JSON.stringify(f.events).includes('private'))
  f.adapter.dispose()
})

test('one settled prompt does not hide another', () => {
  const f = fixture()
  fire(f,'approval.request',{prompt_id:'1'})
  fire(f,'clarify.request',{prompt_id:'2'})
  fire(f,'approval.settled',{prompt_id:'1'})
  assert.deepEqual(waits(f),[true])
  fire(f,'clarify.settled',{prompt_id:'2'})
  assert.deepEqual(waits(f),[true,false])
  f.adapter.dispose()
})

test('snapshot describes every mapped chat with its own state', async () => {
  const f = fixture()
  await f.set('focusedUsage',{context_used:400,context_max:800})
  await f.set('busyBySession',{r:true})
  fire(f,'approval.request',{prompt_id:'1'})
  await f.set('focusedSessionId',null)
  await f.set('focusedStoredSessionId','b')
  await f.set('focusedSessionId','s')
  assert.deepEqual(f.adapter.snapshot(),{focused:'b',visible:false,sessions:[
    {storedId:'a',busy:true,waiting:true,used:400,max:800},
    {storedId:'b',busy:false,waiting:false,used:null,max:null}]})
  f.adapter.dispose()
})

test('leaving a chat for an empty screen says it is no longer being watched', async () => {
  const f = fixture()
  const focus = () => f.events.filter(e => e.type === 'focus')
  f.doc.visibilityState = 'visible'
  f.doc.hasFocus = () => true
  f.doc.dispatchEvent(new Event('visibilitychange'))
  assert.equal(focus().at(-1).visible,true)
  await f.set('focusedStoredSessionId',null)
  await f.set('focusedSessionId',null)
  assert.deepEqual(focus().at(-1),{type:'focus',profile:'default',storedId:'a',visible:false})
  const count = focus().length
  await f.set('focusedSessionId',null)
  assert.equal(focus().length,count)
})

test('an unvisited chat opens only when Hermes still lists it', async () => {
  const f = fixture()
  f.doc.visibilityState = 'visible'
  f.doc.hasFocus = () => true
  f.host.stored = ['a','pin']
  f.host.openSession = async id => { f.opened.push(id); setTimeout(() => { f.values.focusedStoredSessionId = id },30) }
  assert.equal(await f.adapter.open('pin'),false)
  assert.deepEqual(f.opened,[])
  assert.equal(await f.adapter.open('deleted',undefined,true),false)
  assert.deepEqual(f.opened,[])
  assert.equal(await f.adapter.open('pin',undefined,true),true)
  assert.deepEqual(f.opened,['pin'])
  assert.ok(!JSON.stringify(f.events).includes('private'))
})

test('an unvisited chat that cannot be checked is not opened', async () => {
  const f = fixture()
  f.host.request = async () => { throw new Error('offline') }
  f.host.listPersistedSessions = f.host.request
  assert.equal(await f.adapter.open('pin',undefined,true),false)
  f.host.request = async () => { f.values.gateway = 'closed'; return {sessions:[{id:'pin'}]} }
  assert.equal(await f.adapter.open('pin',undefined,true),false)
  assert.deepEqual(f.opened,[])
})

test('unvisited pins are found among new local chats and old ones alike', async () => {
  for (const id of ['local-new','old']) {
    const f = fixture()
    f.host.stored = id === 'old' ? [...Array.from({length:600},(_,i) => 'chat' + i),'old'] : ['local-new']
    await f.adapter.open(id,undefined,true)
    assert.deepEqual(f.opened,[id])
  }
})

test('one unavailable list does not hide a chat the other one has', async () => {
  const f = fixture()
  f.host.stored = ['local-new']
  f.host.request = async () => { throw new Error('offline') }
  await f.adapter.open('local-new',undefined,true)
  assert.deepEqual(f.opened,['local-new'])
})

function watching(busy = true) {
  const f = fixture()
  f.doc.visibilityState = 'visible'
  f.doc.hasFocus = () => true
  f.doc.dispatchEvent(new Event('visibilitychange'))
  f.values.busyBySession = {r:busy}
  f.listeners.get('busyBySession')()
  return f
}

test('a chat of another profile on screen neither freezes nor acknowledges ours', async () => {
  const f = watching()
  Object.assign(f.values,{focusedStoredSessionId:'x',focusedSessionId:'rx',profile:'finance',focusedUsage:{context_used:1,context_max:2}})
  await f.set('focusedSessionProfile','finance')
  f.listeners.get('focusedUsage')()
  assert.deepEqual(f.events.at(-1),{type:'focus',profile:'default',storedId:'a',visible:false})
  assert.deepEqual(f.adapter.snapshot(),{focused:null,visible:true,sessions:[{storedId:'a',busy:true,waiting:false,used:null,max:null}]})
  fire(f,'message.complete',{status:'error'})
  assert.equal(f.events.at(-1).outcome,'failure')
  await f.set('busyBySession',{r:false})
  assert.deepEqual(f.events.at(-1),{type:'working',profile:'default',storedId:'a',busy:false})
  assert.ok(!f.events.some(e => e.storedId === 'x'))
  f.host.openSession = async id => { f.opened.push(id); Object.assign(f.values,{focusedStoredSessionId:'a',focusedSessionId:'r',focusedSessionProfile:'default'}) }
  assert.equal(await f.adapter.open('a'),true)
  assert.deepEqual(f.opened,['a'])
})

test('the same chat id in another profile is a different chat', async () => {
  const f = watching()
  f.values.focusedSessionId = 'rx'
  await f.set('focusedSessionProfile','finance')
  assert.deepEqual(f.events.at(-1),{type:'focus',profile:'default',storedId:'a',visible:false})
})

test('a turn that ended during a drop is not reported as running', async () => {
  const f = watching()
  await f.set('focusedSessionId',null)
  await f.set('focusedStoredSessionId',null)
  await f.set('gateway','closed')
  await f.set('busyBySession',{r:false})
  await f.set('gateway','open')
  assert.deepEqual(f.adapter.snapshot().sessions.map(s => [s.storedId,s.busy]),[['a',false]])
})

test('a brief gateway drop keeps the background chats Hermes still tracks', async () => {
  const f = watching()
  await f.set('focusedSessionId',null)
  await f.set('focusedStoredSessionId','b')
  await f.set('focusedSessionId','s')
  await f.set('gateway','closed')
  assert.deepEqual(f.adapter.snapshot().sessions,[])
  assert.equal(await f.adapter.open('a'),false)
  await f.set('busyBySession',{r:false,s:false}) // Hermes assumes idle until the next event
  await f.set('gateway','open')
  assert.deepEqual(f.adapter.snapshot().sessions.map(s => [s.storedId,s.busy]),[['a',false],['b',false]])
  await f.set('busyBySession',{r:true,s:false})
  fire(f,'message.complete',{status:'error'})
  assert.deepEqual(f.events.at(-1),{type:'message.complete',profile:'default',storedId:'a',outcome:'failure'})
  await f.adapter.open('a')
  assert.deepEqual(f.opened,['a'])
})

test('a backend switch forgets chats even when it reuses a runtime id', async () => {
  const f = watching()
  await f.set('focusedSessionId',null)
  await f.set('focusedStoredSessionId',null)
  await f.set('busyBySession',{})
  await f.set('busyBySession',{r:true})
  await f.set('gateway','closed')
  await f.set('gateway','open')
  const count = f.events.length
  fire(f,'message.complete',{status:'error'})
  assert.equal(f.events.length,count)
  assert.deepEqual(f.adapter.snapshot().sessions,[])
})

test('a window already in front is still pointed out, and stays opened if that fails', async () => {
  const f = watching(false)
  f.doc.title = 'Original'
  let asked = 0
  assert.equal(await f.adapter.open('a', async () => { asked++; return true }),true)
  assert.equal(await f.adapter.open('a', async () => { asked++; return false }),true)
  assert.equal(asked,2)
  assert.equal(f.doc.title,'Original')
})

test('overlapping opens still restore the original title', async () => {
  const f = watching(false)
  f.doc.title = 'Original'
  const slow = () => new Promise(resolve => setTimeout(() => resolve(true),30))
  const first = f.adapter.open('a',slow)
  await new Promise(resolve => setTimeout(resolve,10))
  await Promise.all([first,f.adapter.open('a',slow)])
  assert.equal(f.doc.title,'Original')
})

test('showing tasks opens the kanban page, lists them and needs the window in front', async () => {
  const f = watching(false), went = [], notes = []
  f.host.navigate = path => went.push(path)
  f.host.notify = note => notes.push(note)
  f.doc.title = 'Original'
  const tasks = [{board:'work',title:'New'},{board:'home',title:'Old'}]
  assert.equal(await f.adapter.showTasks({total:3,tasks}, async () => true),true)
  assert.deepEqual(went,['/kanban'])
  assert.equal(f.doc.title,'Original')
  assert.deepEqual([notes[0].title,notes[0].message,notes[0].detail],['3 tasks need you','work: New','home: Old\nand 1 more'])
  await f.adapter.showTasks({total:1,tasks:tasks.slice(0,1)}, async () => true)
  assert.deepEqual([notes[1].title,notes[1].detail,notes[1].id === notes[0].id],['1 task needs you',undefined,true])
  f.doc.hasFocus = () => false
  assert.equal(await f.adapter.showTasks({total:1,tasks}, async () => false),false)
  await f.set('gateway','closed')
  assert.equal(await f.adapter.showTasks({total:1,tasks}, async () => true),false)
  assert.equal(went.length,3)
})

test('with nothing blocked the kanban page opens without a message', async () => {
  const f = watching(false), went = [], notes = []
  f.host.navigate = path => went.push(path)
  f.host.notify = note => notes.push(note)
  f.doc.title = 'Original'
  assert.equal(await f.adapter.showTasks({total:0,tasks:[]}, async () => true),true)
  assert.deepEqual([went,notes],[['/kanban'],[]])
})
