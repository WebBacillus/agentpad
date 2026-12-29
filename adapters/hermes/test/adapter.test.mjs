import {test} from 'node:test'
import assert from 'node:assert/strict'
import {registerHooks} from 'node:module'
const hooks = registerHooks({resolve(spec,context,next) {
  if (spec === '@hermes/plugin-sdk') return {shortCircuit:true,url:'data:text/javascript,export const host=globalThis.sdkHost;export const PALETTE_AREA="palette"'}
  return next(spec,context)
}})
const {createAdapter,default:plugin} = await import('../plugin.js')
hooks.deregister()

function fixture() {
  const values = { focusedSessionId:'r', focusedStoredSessionId:'a', focusedSessionProfile:'default',
    profile:'default', busyBySession:{}, focusedUsage:null, gateway:'open' }
  const listeners = new Map(), events = [], opened = []
  const state = Object.fromEntries(Object.keys(values).map(k => [k, {
    get: () => values[k], listen: fn => { listeners.set(k, fn); return () => listeners.delete(k) }
  }]))
  const host = {state, openSession: async id => {opened.push(id)},
    onEvent: (key, fn) => {listeners.set(key,fn); return () => listeners.delete(key)}}
  const doc = Object.assign(new EventTarget(), {visibilityState:'hidden',hasFocus:()=>false})
  const adapter = createAdapter(host, e => events.push(e), doc)
  return {adapter, events, opened, listeners, doc, values,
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
  assert.equal(await adapter.open('a'),false)
})

test('focus, measured usage and pending prompts carry metadata only', async () => {
  const {set,events,listeners} = fixture()
  await set('focusedUsage',{context_used:400,context_max:800,total:999})
  assert.deepEqual(events.at(-1),{profile:'default',storedId:'a',type:'usage',used:400,max:800})
  listeners.get('*')({type:'approval.request',session_id:'r',payload:{command:'private'}})
  assert.equal(events.at(-1).type,'approval.request')
  assert.equal(events.find(e=>e.type==='focus').visible,false)
  assert.ok(!JSON.stringify(events).includes('private'))
})

test('Desktop exposes a disposable diagnostic plugin', () => {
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
