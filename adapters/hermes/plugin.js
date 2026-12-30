import {host} from '@hermes/plugin-sdk'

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

const TURN_OUTCOMES = {complete:'success', error:'failure', interrupted:'cancelled'}

export function createAdapter(host, emit, doc = document) {
  const {state} = host
  const profile = state.profile.get()
  const ids = new Map()
  const cleanup = []
  let disposed = false
  let watched = null // chat last reported as selected
  function connected() {
    return !disposed && state.gateway.get() === 'open'
  }
  // The chat on screen may belong to another profile while ours keep working.
  function current() {
    return connected() && state.focusedSessionProfile.get() === profile
  }
  function visible() {
    return doc.visibilityState === 'visible' && doc.hasFocus()
  }
  function sync() {
    if (!connected()) return
    const runtime = current() && state.focusedSessionId.get()
    const stored = current() ? state.focusedStoredSessionId.get() : null
    if (!runtime || !stored) {
      // New Chat, a chat still loading or another profile: the previous one is off screen.
      if (watched && stored !== watched) send('focus', watched, {visible:false})
      if (stored !== watched) watched = null
      return
    }
    watched = stored
    for (const [key, value] of ids) {
      if (value === stored) ids.delete(key)
    }
    ids.set(runtime, stored) // most recently focused last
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
  const usages = new Map()
  const prompts = new Map() // stored id -> ids of prompts the user has not answered
  const tools = new Map() // stored id -> ids of running tool calls
  function setPrompt(stored, id, open) {
    const pending = prompts.get(stored) ?? new Set()
    const before = pending.size > 0
    if (open) pending.add(id)
    else pending.delete(id)
    prompts.set(stored, pending)
    if (pending.size > 0 !== before) send('waiting', stored, {waiting:pending.size > 0})
  }
  function endTurn(stored) {
    tools.delete(stored)
    for (const id of [...prompts.get(stored) ?? []]) setPrompt(stored, id, false)
  }
  // A local gateway delivers approvals as requests plugins cannot hear. This
  // read is what Desktop itself uses to restore them. Only the count is kept.
  async function pollApprovals() {
    if (!connected()) return
    for (const [runtime, stored] of ids) {
      if (!tools.get(stored)?.size) continue
      try {
        const {approvals} = await host.request('approval.pending', {session_id:runtime})
        if (!disposed && ids.get(runtime) === stored && tools.get(stored)?.size) {
          setPrompt(stored, 'approval', approvals.length > 0)
        }
      } catch { /* unknown stays as it was; the end of the turn clears it */ }
    }
  }
  const poll = setInterval(pollApprovals, 2000)
  cleanup.push(() => clearInterval(poll))
  let tracked = false
  function forget(gone) {
    for (const [runtime, stored] of ids) {
      if (!gone(runtime)) continue
      ids.delete(runtime)
      for (const known of [busy, usages, prompts, tools]) known.delete(stored)
    }
  }
  function updateBusy() {
    const statuses = state.busyBySession.get()
    // Hermes wipes its sessions when it switches backends, and the next one may
    // reuse runtime ids.
    const count = Object.keys(statuses).length
    if (tracked && !count) forget(() => true)
    tracked = count > 0
    if (!connected()) return
    for (const [runtime, stored] of ids) {
      const value = statuses[runtime] === true
      if (busy.get(stored) !== value) {
        if (busy.get(stored)) endTurn(stored)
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
      usages.set(stored, {used, max})
    } else usages.set(stored, {used:null, max:null})
    send('usage', stored, usages.get(stored))
  }
  for (const [target, type] of [[doc,'visibilitychange'], [doc.defaultView,'focus'], [doc.defaultView,'blur']]) {
    if (!target) continue
    target.addEventListener(type, sync)
    cleanup.push(() => target.removeEventListener(type, sync))
  }
  cleanup.push(state.focusedUsage.listen(usage))
  cleanup.push(state.busyBySession.listen(updateBusy))
  cleanup.push(state.gateway.listen(() => {
    watched = null
    if (!connected()) return
    // After a drop Hermes keeps the sessions it can still follow.
    const statuses = state.busyBySession.get()
    forget(runtime => !Object.hasOwn(statuses, runtime))
    sync()
    updateBusy()
  }))
  cleanup.push(host.onEvent('*', event => {
    const stored = ids.get(event.session_id)
    if (!stored || !connected() || event.replayed) return
    if (event.profile && event.profile !== profile) return
    const p = event.payload ?? {}
    const promptId = 'prompt:' + (p.prompt_id ?? p.request_id ?? '')
    switch (event.type) {
      case 'approval.request':
      case 'clarify.request':
        setPrompt(stored, promptId, true)
        break
      case 'approval.settled':
      case 'clarify.settled':
        setPrompt(stored, promptId, false)
        break
      case 'message.start':
        endTurn(stored)
        send(event.type, stored)
        break
      case 'message.complete':
        endTurn(stored)
        send(event.type, stored, {outcome:TURN_OUTCOMES[p.status] ?? 'unknown'})
        break
      case 'tool.start':
        if (!p.tool_id || !p.name) break
        tools.set(stored, (tools.get(stored) ?? new Set()).add(p.tool_id))
        send(event.type, stored, {toolId:p.tool_id, name:p.name})
        if (p.name === 'clarify') setPrompt(stored, 'tool:' + p.tool_id, true)
        break
      case 'tool.complete':
        if (!p.tool_id) break
        tools.get(stored)?.delete(p.tool_id)
        setPrompt(stored, 'tool:' + p.tool_id, false)
        if (!tools.get(stored)?.size) setPrompt(stored, 'approval', false)
        send(event.type, stored, {toolId:p.tool_id, outcome:outcome(p.result)})
    }
  }))
  // openSession routes to any id it is given, so ask Hermes about a chat this
  // window has not visited. Deleted, archived or unverifiable means no.
  async function exists(storedId) {
    // Neither read is complete: one stops at the newest 500 chats, the other
    // leaves out `local-` chats. Either one listing it is proof enough.
    const found = async read => {
      const {sessions} = await read
      if (!sessions.some(session => session.id === storedId)) throw new Error('not listed')
    }
    try {
      await Promise.any([
        found(host.listPersistedSessions(null, {profile, limit:500})),
        found(host.request('session.list', {profile, scope:'stored', query:storedId, limit:20}))
      ])
      return connected()
    } catch { return false }
  }
  let title // the real one, while a marker may be showing
  // Resolves to whether the wanted page is in front of the user.
  async function raise(foreground, selected) {
    // A process and class can own multiple windows. Mark this one only.
    if (!doc.title.startsWith('AgentPad:')) title = doc.title
    const token = crypto.randomUUID()
    const marker = 'AgentPad:' + token
    doc.title = marker
    let timer
    try {
      const expired = new Promise(resolve => { timer = setTimeout(() => resolve(false), 2000) })
      if (!await Promise.race([foreground(token), expired])) return selected() && visible()
      for (let i = 0; i < 20 && selected() && !visible(); i++) {
        await new Promise(resolve => setTimeout(resolve, 20))
      }
      return selected() && visible()
    } finally {
      clearTimeout(timer)
      if (doc.title === marker) doc.title = title
    }
  }
  sync()
  usage()
  return {
    snapshot() {
      sync()
      const sessions = [...connected() ? ids.values() : []].slice(-256).map(storedId => ({
        storedId, busy:busy.get(storedId) ?? false, waiting:(prompts.get(storedId)?.size ?? 0) > 0,
        ...usages.get(storedId) ?? {used:null, max:null}
      }))
      const focused = current() ? state.focusedStoredSessionId.get() : null
      return {sessions, focused:sessions.some(s => s.storedId === focused) ? focused : null, visible:visible()}
    },
    async open(storedId, foreground, unvisited = false) {
      sync()
      if (!connected()) return false
      if (![...ids.values()].includes(storedId) && !(unvisited && await exists(storedId))) return false
      await host.openSession(storedId, {profile})
      const selected = () => current() && state.focusedStoredSessionId.get() === storedId
      for (let i = 0; i < 50 && !selected(); i++) await new Promise(resolve => setTimeout(resolve, 20))
      if (!selected()) return false
      if (!foreground) return visible()
      return raise(foreground, selected)
    },
    async showTasks({total, tasks}, foreground) {
      if (!connected()) return false
      host.navigate('/kanban')
      const [newest, ...others] = tasks.map(({board, title}) => board + ': ' + title)
      if (total > tasks.length) others.push(`and ${total - tasks.length} more`)
      if (total) host.notify({
        id:'agentpad-tasks', kind:'warning', durationMs:12000, message:newest,
        title:total === 1 ? '1 task needs you' : `${total} tasks need you`,
        ...others.length && {detail:others.join('\n'), detailOpen:true}
      })
      return raise(foreground, () => true)
    },
    dispose() {
      disposed = true
      for (const off of cleanup) off()
      ids.clear()
    }
  }
}

// Client half of agentpad/bridge.py. Nothing is sent until the core proves it
// wrote the pairing file, and every update is numbered so a loss is noticed.
export function createBridge({profile, readPairing, snapshot, open, showTasks, Socket = WebSocket, retry = 3000}) {
  const waiting = new Map() // window token -> resolve
  let ws, timer, epoch = null, seq = 0, disposed = false

  function post(type, fields) {
    if (!epoch) return false
    ws.send(JSON.stringify({v:1, epoch, seq:++seq, adapter:'hermes', profile, type, ...fields}))
    return true
  }
  function begin(next) {
    epoch = null // updates raised while collecting are already in the snapshot
    const state = snapshot()
    epoch = next
    seq = 0
    post('snapshot', state)
  }
  function lost() {
    epoch = null
    for (const resolve of waiting.values()) resolve(false)
    waiting.clear()
    if (!disposed) timer = setTimeout(connect, retry)
  }
  async function connect() {
    let pairing
    try { pairing = await readPairing() } catch { pairing = null }
    if (disposed) return
    if (!Number.isInteger(pairing?.port) || !pairing.token || !pairing.proof) return lost()
    const socket = ws = new Socket('ws://127.0.0.1:' + pairing.port)
    let trusted = false
    socket.onopen = () => socket.send(JSON.stringify({v:1, type:'auth', token:pairing.token}))
    socket.onclose = lost
    socket.onmessage = ({data}) => {
      if (disposed) return
      let message
      try { message = JSON.parse(data) } catch { return socket.close() }
      if (!trusted) {
        if (message?.type !== 'welcome' || message.proof !== pairing.proof) return socket.close()
        trusted = true
        begin(message.epoch)
      } else if (message.type === 'resync') begin(message.epoch)
      else if (message.type === 'open' && message.epoch === epoch) open(message.storedId, message.unvisited === true)
      else if (message.type === 'tasks' && message.epoch === epoch) {
        const {id, total, tasks} = message
        showTasks({total, tasks}).then(shown => { if (shown) post('tasks.shown', {id}) })
      } else if (message.type === 'foreground.result') {
        waiting.get(message.token)?.(message.ok === true)
        waiting.delete(message.token)
      }
    }
  }
  connect()
  return {
    send({type, profile:_, ...fields}) { post(type, fields) },
    foreground(token) {
      return new Promise(resolve => {
        if (post('foreground', {token})) waiting.set(token, resolve)
        else resolve(false)
      })
    },
    restart() { ws?.close() },
    dispose() {
      disposed = true
      clearTimeout(timer)
      ws?.close()
    }
  }
}

export default {
  id:'agentpad', name:'AgentPad',
  register(ctx) {
    let bridge
    const adapter = createAdapter(host, event => bridge?.send(event))
    bridge = createBridge({
      profile:host.state.profile.get(),
      snapshot:adapter.snapshot,
      async readPairing() {
        const file = await ctx.files.readText('data', 'pairing.json')
        return file.ok ? JSON.parse(file.text) : null
      },
      async open(storedId, unvisited) {
        try { await adapter.open(storedId, bridge.foreground, unvisited) }
        catch { console.debug('AgentPad could not open the chat') }
      },
      async showTasks(list) {
        try { return await adapter.showTasks(list, bridge.foreground) }
        catch { console.debug('AgentPad could not show the tasks') }
      }
    })
    // Updates are missed while the gateway is away, so start a new epoch.
    const unsubscribe = host.state.gateway.listen(() => bridge.restart())
    ctx.onDispose(() => {unsubscribe(); bridge.dispose(); adapter.dispose()})
  }
}
