# AgentPad | MVP design

Approved design · 2026-12-29 · Not implemented

## Everyday use

Work in another app while several Hermes Desktop conversations run in one local profile. Glance at the Launchpad Mini MK1 to see which conversation needs attention. Tap its round side button to open that conversation for review. Keep important conversations in predictable positions without manually assigning every new chat.

## Decisions and scope

Selected: standalone core with adapters, Hermes Desktop first, one conversation per row, eight rows per page, three views and hybrid pinning. The following defaults apply to the MVP. No approvals, sending messages, command execution, cancellation or deletion from the device. No other agent integrations, remote gateways, or full simulator in the MVP.

## Approaches

A standalone daemon observing Hermes externally would simplify installation but make live state and navigation harder to verify. A Hermes only plugin would integrate directly but couple the device to one app. **C, selected:** a separate local core handles the device and layout; an adapter handles Hermes. This requires two components to connect and recover, but future agents can reuse the same controls.

## Controls

```text
Top:   Live   History   Context   Prev   Next   Pin   Remove   —
Rows:  [ eight view indicators per conversation ]  (status / open)
```

Top buttons numbered from left. Live is the default. Keep the page and row stable across views. Light the selected view and available page directions. Blink a direction when a conversation on that side needs input or has failed. Never switch pages automatically. Holding Pin shows pinned rows on the grid; tap a side button while holding it to toggle the pin without opening. Holding Remove shows removable rows in red; tap a side button while holding it to clear that row, pinned or not. It ignores connected chats that are working or waiting, never changes the chat itself, and the chat returns when shown or on its next turn. Pin wins if both are held (user decision, 2026-12-30). Empty rows do nothing. Grid pads are indicators only for this release.

Side LEDs, highest priority first: disconnected or unknown = dark, explicit failure = red, input or approval requested = flashing amber, working = flashing green, finished awaiting acknowledgment = yellow, acknowledged idle = dim green (user decision on the real device, 2026-12-30: its two greens look the same). Clear all stale activity on disconnect. Never infer a conversation failure from an individual failed tool call.

- **Live:** columns show generation, read, write, terminal, web, subagents, attention, and error. Only light observed activity. Use active call IDs for concurrent tools. Clear transient lights when the turn ends. Unknown tools still count in history.
- **History:** most recent eight completed tool calls, newest on right, confirmed success bright green, failure red, explicitly cancelled amber. A call that finished without reporting an outcome is yellow: finished, no error reported (user decision, 2026-12-30; first dim green, changed because the device's two greens look the same). History is for this connection only, not reconstructed from transcripts.
- **Context:** show the fraction of the current context window in use, not cumulative billed tokens. Fill one cell per eighth, rounding positive partial cells up and capping at eight. First four green, next two amber, last two red. Leave unavailable values dark. Never copy focused usage to another row.

## Assignment and acknowledgment

On initial connection restore pins, discover active conversations where supported and include the focused stored chat. Do not import the entire archive. Thereafter admit a conversation on its first observed turn or explicit focus. Use adapter, profile and durable session ID for identity. Buffer activity until runtime IDs can be mapped reliably. Child activity stays on the parent row.

Assign the first free slot in page order, then the least recently used acknowledged idle unpinned slot, otherwise append a page. Never compact or move existing rows. Preserve running, waiting, failed or unseen results until resolved or reviewed. A confirmed focus after completion acknowledges the result; completion while visibly focused counts as seen. Opening a waiting session does not resolve its request. A reviewed terminal failure becomes idle. Starting another turn supersedes the previous result. Persist only pin identities and positions across core restarts. Keep disconnected pins reserved and allow manual unpinning.

## Component boundaries

- **Hermes adapter:** JavaScript Desktop plugin. Translate session events into a snapshot and ordered updates. Resolve the durable target on open and confirm actual focus. An unavailable target must not open another chat or acknowledge a result.
- **Core:** local Python process. Own assignments, acknowledgment, history, page, view and LED frames. Accept versioned capability reports and events scoped to connection and conversation. Ignore duplicates and stale updates. On reconnect request a fresh snapshot before enabling controls. Preserve existing positions through a temporary loss; mark uncertain state unavailable. Repaint on MIDI reconnect.
- **Transport:** propose authenticated loopback WebSocket, subject to Desktop sandbox checks. Restrict clients, validate origin and message schema, and permit only known session IDs for navigation: chats a window reported, plus chats that still have a row, pinned or not, which the adapter must first find in Hermes (user decisions, 2026-12-30). Exchange only IDs, state, activity types, outcomes and usage figures, never prompts, command arguments or transcripts. If direct local IPC is unavailable, assess the supported Hermes plugin backend bridge before changing scope.
- **MK1 driver:** translate logical pad presses and LED frames to MIDI. Verify physical mapping, brightness and blinking on the original Mini, not an MK3. Exact libraries, timing, internal structures and test doubles are builder choices.

## Evidence and validation gates

[Hermes Desktop SDK](https://hermes-agent.nousresearch.com/docs/developer-guide/desktop-plugin-sdk) documents `busyBySession`, `focusedStoredSessionId`, `focusedUsage`, `host.onEvent` and `host.openSession`. This is not proof that every background event carries a stable identity, that usage is available for every session, or that opening a chat raises a minimized window.

Before building out all views, test two real chats in the installed Desktop version. Correlate runtime and stored IDs, observe tool events and outcomes, test input and approval signals, verify the context denominator and background coverage, and open the right chat while another app is focused. If only focused usage is available, show only that row. Report unavailable capabilities explicitly; if reliable routing or background activity is missing, revisit the design rather than silently substituting guesses.

## Review decisions

- A side press should bring Hermes to the foreground, even when minimized, and select the intended chat. If the SDK cannot do this, report the gap before adding any desktop specific integration. Only acknowledge when the chat is selected in a visible, focused Hermes window. Unknown visibility is not acknowledgment.
- After a temporary disconnect, if a formerly busy chat is now idle but its outcome is unknown, keep it protected with steady amber until visibly reviewed. This is not an approval request. If the target no longer exists, allow explicit removal of its local assignment, never deletion of the conversation. Unpinning an unavailable row (Pin plus its side button) clears it, so no settings page is needed.
- Release gates: reliable session identity, foreground navigation, background work status, real tool outcomes for History, and at least focused context usage. Missing any gate requires a scope decision. Missing explicit approval or terminal failure signals may disable those specific alerts with a visible capability warning in Hermes. Do not call an unknown outcome a success. A steady green result means only that the turn ended and requires review.

## Acceptance checks

1. Two concurrent chats keep distinct activity and side buttons open the intended stored chats. A failed navigation leaves the result unseen.
2. The ninth protected conversation goes to another page. Acknowledged idle rows are reusable; pinned rows survive restart. Offscreen requests signal the correct direction.
3. Switch all three views without moving sessions. Verify overlapping calls, history rollover, unknown usage and a failed call followed by recovery.
4. Disconnect and reconnect each component. Stale events cannot light the wrong row. Verify all controls and LED states on physical MK1 hardware before claiming hardware support.
5. No hardware interaction sends a message or approves an operation. Reject unauthorized IPC requests.