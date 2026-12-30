# Hermes Desktop capability probe

Status: partial live verification, 2026-12-29. Hyprland foreground confirmed for the current chat. User confirmed switching to the previous conversation via the palette probe. The probe deliberately waits 5000 ms before calling the adapter. Direct navigation latency is not measured.

## Optional Hyprland foreground provider

On Hyprland 0.57.2 with Lua dispatch, `adapter.open(storedId, foreground)` can temporarily mark the selected window with a random UUID. The callback should send that token through an authenticated bridge to `agentpad.hyprland.focus_window` off the event loop. The token is a window selector, not authentication. The provider requires one mapped Hermes match, dispatches by validated address and verifies the active client. The plugin separately checks document focus, visibility and selected chat and restores the previous title unless replaced by the app. Without the callback it only checks SDK navigation.

Live probes verified both same-process windows separately and restored the initial foreground window. A temporary current-chat probe also confirmed renderer focus after dispatch. The probes were removed. The palette command alone does not run Python; permanent transport is Task 2. Minimized windows, combined foreground and cross-chat navigation and other compositors remain unverified.

Two packaged Desktop windows independently connected to a temporary loopback WebSocket with origin `file://`. Both reported stored and runtime identities and measured usage. The working window emitted tool start and complete events while Brave was foreground. Tool results arrived as JSON strings; after adding decoding, controlled terminal exits 7 and 0 produced failure and success respectively. Only numeric flags and counters were transmitted. The diagnostic listener was stopped and the repository plugin restored.

Calling openSession for the current stored chat while unfocused resolved, but Hermes was still unfocused after 1.2 seconds. Foreground and cross-chat switching have been tested separately. Distinguish the two windows; never focus an arbitrary match by class. Origin alone is not authentication.

The local Hermes checkout defines focus, profile, busy and usage atoms and openSession in `apps/desktop/src/sdk/index.ts`. `apps/shared/src/gateway-contract.generated.ts` declares `tool.complete.result` as unknown, not a universal success flag. Only explicit structured outcomes are classified. No transcript parsing. Canonical approval and clarification events are defined in `apps/shared/src/gateway-events.ts`; actual delivery requires testing.

With approval, temporarily load `adapters/hermes/plugin.js` as `agentpad/plugin.js` in the active Desktop plugin directory. Observe only AgentPad debug entries; they use temporary numeric labels. Visit two saved chats in one local profile, leave one working and confirm labels stay distinct. Check measured usage, a successful tool, a failed tool and prompt events. Select the AgentPad palette action, then minimize Hermes within five seconds. Confirm which chat opens, whether the window rises and whether focus is acknowledged. Test loopback availability separately before adopting a transport. Remove the temporary copy after testing.

Not yet established: visibility of never-focused chats, behavior during runtime remapping, background usage coverage, delayed hydration, raising minimized windows, nonterminal tool coverage, prompts, authenticated transport or MK1 support. No IPC or automatic controls in this probe.
