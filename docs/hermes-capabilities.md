# Hermes Desktop capability probe

Status: partial live verification, 2026-12-29. Hyprland foreground confirmed for the current chat. User confirmed switching to the previous conversation via the palette probe. The probe deliberately waits 5000 ms before calling the adapter. Direct navigation latency is not measured.

## Optional Hyprland foreground provider

On Hyprland 0.57.2 with Lua dispatch, `adapter.open(storedId, foreground)` can temporarily mark the selected window with a random UUID. The callback should send that token through an authenticated bridge to `agentpad.hyprland.focus_window` off the event loop. The token is a window selector, not authentication. The provider requires one mapped Hermes match, dispatches by validated address and verifies the active client. The plugin separately checks document focus, visibility and selected chat and restores the previous title unless replaced by the app. Without the callback it only checks SDK navigation.

Live probes verified both same-process windows separately and restored the initial foreground window. A temporary current-chat probe also confirmed renderer focus after dispatch. The probes were removed. the bridge below provides the transport. Minimized windows, combined foreground and cross-chat navigation and other compositors remain unverified.

Two packaged Desktop windows independently connected to a temporary loopback WebSocket with origin `file://`. Both reported stored and runtime identities and measured usage. The working window emitted tool start and complete events while Brave was foreground. Tool results arrived as JSON strings; after adding decoding, controlled terminal exits 7 and 0 produced failure and success respectively. Only numeric flags and counters were transmitted. The diagnostic listener was stopped and the repository plugin restored.

Calling openSession for the current stored chat while unfocused resolved, but Hermes was still unfocused after 1.2 seconds. Foreground and cross-chat switching have been tested separately. Distinguish the two windows; never focus an arbitrary match by class. Origin alone is not authentication.

The local Hermes checkout defines focus, profile, busy and usage atoms and openSession in `apps/desktop/src/sdk/index.ts`. `apps/shared/src/gateway-contract.generated.ts` declares `tool.complete.result` as unknown, not a universal success flag. Only explicit structured outcomes are classified. No transcript parsing. Canonical approval and clarification events are defined in `apps/shared/src/gateway-events.ts`; actual delivery requires testing.

## Bridge

Live check, 2026-12-30: three Hermes windows read the pairing file through `ctx.files`, authenticated and sent snapshots without any setup. A deliberate terminal exit 7 arrived as a failure for the right chat. After the core stopped, the pairing file was gone; after it restarted, all three windows reconnected in about two seconds.

- The core writes `~/.config/Hermes/plugin-files/data/agentpad/pairing.json` (mode 600) with a new token and proof on every start and removes it on a clean stop. SIGTERM handling belongs to the Task 5 entry point; a leftover file only holds expired secrets.
- Each window is its own connection. If two windows know a chat, an open goes to the one that showed it last.
- `message.complete.status` gives a true turn outcome: complete, error or interrupted.
- On a local gateway, approvals reach Desktop as server requests that plugins cannot hear. The adapter therefore polls the read only `approval.pending` RPC every two seconds while a tool is running and keeps only the count. A running `clarify` tool also counts as waiting. Both paths are covered by tests but not yet seen live.
- Many tools report no explicit success flag. A successful `read_file` arrived as `unknown`, so History shows it as yellow: finished, no error reported.

User check, 2026-12-30: opening a chat through the bridge from a terminal worked. The measured time was not recorded.

## Roster

Live check, 2026-12-30, with a temporary pin file: a working and an idle chat took rows 1 and 2. After the core restarted, the pinned chat was restored to row 1 as offline and returned to working when Hermes reconnected.

- A Hermes window only knows chats selected in it since it loaded. For a chat with a row that no window has visited since, the core sends the open to the window used last (any connected window if none has been used since the core started), and the plugin opens it only if Hermes still lists it.
- Neither list is complete, so the plugin accepts either one. `listPersistedSessions` stops at the newest 500 chats. The `session.list` RPC refuses a limit above 200, lists saved chats only with `scope: 'stored'`, and leaves out `local-` chats, which current Desktop creates.
- Live check, 2026-12-30, with the final open replaced by a recorder: all 197 saved top level chats were found; an archived chat and two made up ids were refused. The first version asked `session.list` for 1000 rows, was refused, and so never opened any unvisited pin. The user then confirmed that an unvisited pinned chat opens in front.
- When no chat is selected (New Chat), the adapter reports the previous one as no longer watched, so its result is not marked as seen.

## Views

Live check, 2026-12-30, full core rendered as text: a terminal call lit the terminal column and its exit 7 became red in History; a file read lit the read column and became dim green (now yellow); context showed the focused chat's measured share. Closing the bridge left every light dark.

- Context is measured only while a chat is selected. A chat working in the background keeps its last measured value until it is selected again.
- Tool columns use Hermes tool names. A tool without a category lights no column and still counts in History.

## Reconnects and other profiles

From the Hermes source: after a gateway drop, Desktop keeps its sessions but marks them not busy until their next event. Switching backends wipes them, and runtime ids may then be reused. The plugin therefore keeps only chats Desktop still tracks and forgets all of them on a wipe. A chat that was working through a drop shows steady amber until its next event. Selecting a chat of another profile counts as leaving the previous one. Covered by tests, not reproduced live.

## Showing where you landed

Hyprland 0.57.2, 2026-12-30. After focusing a window, AgentPad turns on `decoration.dim_inactive` for 1.2 seconds through `hyprctl eval`; a Hyprland timer restores the previous values. Measured: other windows at half brightness, no size changes, settings restored, repeats extend it. The user confirmed it is easy to spot. A window already in front is pointed out too.

Tried and dropped: a thick colored border resizes the window. Border colors set with `set_prop` cannot be unset in this version; they stay until the window closes.

## Launchpad Mini MK1

Physical device, USB `1235:0036`, 2026-12-30. Top buttons send control changes 104 to 111. Side buttons send notes 8, 24 up to 120. Grid notes are `16 * row + column` (corners and one middle pad pressed). Releases have velocity 0. Colors and the built in flashing were confirmed by eye. Bright and dim green look the same.

Confirmed by the user on the running desk: a clarify question flashed amber, a failed command showed red in History, Context filled from the left, a side button brought the right chat forward from another app, a pin chord opened nothing, lights returned after replugging, and stopping cleared them.

Not yet established: minimized windows, a live approval alert, a second page on the device and delayed hydration.
