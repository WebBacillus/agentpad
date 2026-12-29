import {host, PALETTE_AREA} from '@hermes/plugin-sdk'

function outcome(result) {
  if (typeof result === 'string') {
    try { result = JSON.parse(result) } catch { return 'unknown' }
  }
  if (result?.cancelled === true) return 'cancelled'
  if (result?.error || result?.success === false || result?.ok === false) return 'failure'
  if (Number.isInteger(result?.exit_code)) return result.exit_code === 0 ? 'success' : 'failure'
  if (result?.success === true || result?.ok === true) return 'success'
  return 'unknown'
}

export function createAdapter(host, emit, doc = document) {
  const {state} = host
  const profile = state.profile.get()
  const ids = new Map()
  const cleanup = []
  let disposed = false
  function current() {
    return !disposed && state.gateway.get() === 'open' && state.focusedSessionProfile.get() === profile
  }
  function visible() {
    return doc.visibilityState === 'visible' && doc.hasFocus()
  }
  function sync() {
    if (!current()) return
    const runtime = state.focusedSessionId.get()
    const stored = state.focusedStoredSessionId.get()
    if (!runtime || !stored) return
    for (const [key, value] of ids) {
      if (value === stored && key !== runtime) ids.delete(key)
    }
    ids.set(runtime, stored)
    send('focus', stored, {visible:visible()})
    updateBusy()
  }
  for (const key of ['focusedSessionId','focusedStoredSessionId','focusedSessionProfile']) {
    cleanup.push(state[key].listen(() => queueMicrotask(sync)))
  }
  function send(type, storedId, fields = {}) {
    emit({type, profile, storedId, ...fields})
  }
  const busy = new Map()
  function updateBusy() {
    if (!current()) return
    const statuses = state.busyBySession.get()
    for (const [runtime, stored] of ids) {
      const value = statuses[runtime] === true
      if (busy.get(stored) !== value) {
        busy.set(stored, value)
        send('working', stored, {busy:value})
      }
    }
  }
  function usage() {
    const stored = state.focusedStoredSessionId.get()
    if (!current() || !stored || ids.get(state.focusedSessionId.get()) !== stored) return
    const sample = state.focusedUsage.get()
    const used = sample?.context_used, max = sample?.context_max
    if (!sample?.context_estimated && Number.isFinite(used) && used >= 0 && Number.isFinite(max) && max > 0) {
      send('usage', stored, {used, max})
    } else send('usage', stored, {used:null, max:null})
  }
  for (const [target, type] of [[doc,'visibilitychange'], [doc.defaultView,'focus'], [doc.defaultView,'blur']]) {
    if (!target) continue
    target.addEventListener(type, sync)
    cleanup.push(() => target.removeEventListener(type, sync))
  }
  cleanup.push(state.focusedUsage.listen(usage))
  cleanup.push(state.busyBySession.listen(updateBusy))
  cleanup.push(state.gateway.listen(() => {
    ids.clear()
    busy.clear()
    sync()
  }))
  cleanup.push(host.onEvent('*', event => {
    const stored = ids.get(event.session_id)
    if (!stored || !current() || event.replayed) return
    if (event.profile && event.profile !== profile) return
    if (['approval.request','approval.settled','clarify.request','clarify.settled','message.start','message.complete'].includes(event.type)) {
      send(event.type, stored)
    }
    const p = event.payload ?? {}
    if (event.type === 'tool.complete') send(event.type, stored, {toolId:p.tool_id, outcome:outcome(p.result)})
    if (event.type === 'tool.start') send(event.type, stored, {toolId:p.tool_id, name:p.name})
  }))
  sync()
  usage()
  return {
    async open(storedId, foreground) {
      sync()
      if (!current() || ![...ids.values()].includes(storedId)) return false
      await host.openSession(storedId, {profile})
      const selected = () => current() && state.focusedStoredSessionId.get() === storedId
      if (!selected()) return false
      if (!foreground || visible()) return visible()
      // A process and class can own multiple windows. Mark this one only.
      const title = doc.title
      const token = crypto.randomUUID()
      const marker = 'AgentPad:' + token
      doc.title = marker
      let timer
      try {
        const expired = new Promise(resolve => { timer = setTimeout(() => resolve(false), 2000) })
        if (!await Promise.race([foreground(token), expired])) return false
        for (let i = 0; i < 20 && selected() && !visible(); i++) {
          await new Promise(resolve => setTimeout(resolve, 20))
        }
        return selected() && visible()
      } finally {
        clearTimeout(timer)
        if (doc.title === marker) doc.title = title
      }
    },
    dispose() {
      disposed = true
      for (const off of cleanup) off()
      ids.clear()
    }
  }
}

// Local capability probe. Only a deliberate palette command initiates navigation.
export default {
  id:'agentpad', name:'AgentPad diagnostic',
  register(ctx) {
    const labels = new Map()
    let previous, selected, timer
    const adapter = createAdapter(host, event => {
      const {storedId, profile, toolId, name, ...metadata} = event
      if (!labels.has(storedId)) labels.set(storedId, labels.size + 1)
      if (event.type === 'focus' && selected !== storedId) {
        previous = selected
        selected = storedId
      }
      console.debug('AgentPad', labels.get(storedId), metadata)
    })
    ctx.register({id:'probe',area:PALETTE_AREA,data:{
      id:'agentpad.probe', label:'AgentPad: open previous chat in 5 seconds',
      run() {
        clearTimeout(timer)
        const target = previous
        if (!target) return host.notify({kind:'info',message:'Visit two saved chats first.'})
        timer = setTimeout(async () => {
          try { console.debug('AgentPad focus confirmed:', await adapter.open(target)) }
          catch { console.debug('AgentPad navigation failed') }
        }, 5000)
      }
    }})
    ctx.onDispose(() => {clearTimeout(timer); adapter.dispose()})
  }
}
