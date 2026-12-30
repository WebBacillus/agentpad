# AgentPad

Turns a Novation Launchpad Mini MK1 into a desk display for AI agent chats. Each row is one chat: the lights show what it is doing, and the round button beside it opens it.

It works with Hermes Desktop on Linux with Hyprland. Buttons can only look, page, pin, open a chat or the Kanban page, and clear a row from the display. They never approve, send, run, cancel or delete anything.

## Run

Needs Python 3.12 or newer, [uv](https://docs.astral.sh/uv/), Hermes Desktop and Hyprland.

```bash
uv sync
install -D -m 600 adapters/hermes/plugin.js ~/.hermes/desktop-plugins/agentpad/plugin.js
.venv/bin/agentpad
```

To start it at every login instead, adjust the path in `systemd/agentpad.service` if needed, then:

```bash
install -D -m 644 systemd/agentpad.service ~/.config/systemd/user/agentpad.service
systemctl --user daemon-reload
systemctl --user enable --now agentpad
```

`systemctl --user stop agentpad` stops it until the next login, `restart` applies an update, `disable --now` turns autostart off, and `journalctl --user -u agentpad` shows its messages.

Hermes windows connect by themselves within a few seconds. Stop with Ctrl+C or by closing the terminal, which also clears the lights. If AgentPad is killed or crashes, replug the Launchpad or start AgentPad again to clear them. Only one copy can run at a time.

## Buttons

| Button | Action |
|---|---|
| Top 1, 2, 3 | Live, History, Limits |
| Top 4, 5 | Previous and next page; flashes when a chat there needs you |
| Top 6 (Pin) | Hold to see pinned rows; hold and press a side button to pin or unpin |
| Top 7 (Remove) | Hold to see removable rows in red; hold and press a side button to clear that row |
| Top 8 (Tasks) | Open the Kanban page; flashes amber when a task gets blocked |
| Side | Open that row's chat; other windows dim for about a second so you can see where you landed |

The square pads do nothing when pressed.

A pinned chat keeps its row, even after a restart. Other rows can be reused once their chat is finished and seen. Remove also unpins, but ignores chats that are working or waiting for you. It never touches the chat in Hermes, and the row returns when the chat is shown again or starts a new reply.

## Lights

| Side button | Meaning |
|---|---|
| Flashing green | Working |
| Flashing amber | Waiting for your answer or approval |
| Yellow | Finished, not seen yet |
| Red | Failed |
| Steady amber | Ended while disconnected, result unknown |
| Green | Idle and seen |
| Dark | Empty or disconnected |

- **Live**, left to right: generating, reading, writing, terminal, web, subagents, needs attention, error.
- **History**: the last eight tool calls, newest on the right. Green worked, red failed, amber was cancelled, yellow finished without saying which.
- **Limits**: how much of your Claude and Codex accounts is left. The rows are limits here, not chats; the side buttons still show and open chats.

| Rows | Limit | One yellow square |
|---|---|---|
| 1, 2 | Claude, 5 hours | 1 hour |
| 3, 4 | Claude, week | 1 day |
| 5, 6 | Codex, 5 hours | 1 hour |
| 7, 8 | Codex, week | 1 day |

The first row of each pair is how much is left, in eighths: green above 50%, amber from 20% to 50%, red below 20%, one flashing red square when used up. The second, in yellow, is the time until it resets. Both rows are dark when there is no current number.

## Blocked tasks

Top 8 watches every Hermes kanban board, from any view:

| Top 8 | Meaning |
|---|---|
| Flashing amber | A task got blocked since you last pressed it |
| Steady amber | You have seen it, but something is still blocked |
| Dark | Nothing is blocked |

Pressing it brings Hermes forward on the Kanban page. If anything is blocked, a message names the five newest tasks and their boards. Hermes opens the board you used last, so switch if the message names another. The light keeps flashing if Hermes is closed. Tasks in triage count only when Hermes moved them there for blocking repeatedly; tasks waiting for review do not count.

The boards are checked every 10 seconds and only read. Task titles go to Hermes for the message and are not saved. When a board is first seen, tasks blocked for over a day start steady.

## Limits

- The Limits view needs the `hermes` command, signed in to both accounts. It refreshes every 5 minutes.
- An approval request can take about two seconds to show.
- A chat appears once you have selected it in a Hermes window since that window loaded. Pinned chats are the exception.
- Each Hermes window reports chats from one profile: the one in use when the plugin loaded there.
- History starts empty when AgentPad starts, and again when Hermes reconnects.
- After Hermes restarts, rows stay dark until you open their chats. Their side buttons still work while AgentPad keeps running, as long as Hermes still lists the chat. Remove clears a dark row.
- Not verified: restoring a minimized window, a live approval alert, and paging on the physical device. Automated tests cover the last two.

## Remove

Run `systemctl --user disable --now agentpad` if you enabled autostart, or stop AgentPad. Then delete `~/.config/systemd/user/agentpad.service`, `~/.hermes/desktop-plugins/agentpad`, `~/.config/Hermes/plugin-files/data/agentpad` and `~/.local/state/agentpad`.

## Test

```bash
.venv/bin/python -m pytest -q
node --test 'adapters/hermes/test/*.test.mjs'
```

Design and findings: [design](docs/superpowers/specs/2026-12-29-agentpad-design.md), [Hermes and device capabilities](docs/hermes-capabilities.md).
