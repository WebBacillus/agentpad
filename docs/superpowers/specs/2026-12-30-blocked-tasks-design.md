# Blocked tasks light

**Why:** notice that a kanban task needs a decision without watching Hermes.

**Decided by the user (2026-12-30):** one light on top button 8, visible in every view. Flashing amber for a new block, steady amber once seen, dark when nothing is blocked. Pressing it opens the Kanban page with a message that names the tasks; when nothing is blocked it opens the page without a message. Reviews do not light it.

- **Goal:** a new block is noticed from any view. **Anti-goal:** a light that says "seen" when nothing was shown.
- **Non-goals:** changing a task, showing how many or which on the grid, opening a chosen board or task. The plugin SDK can only open the page.

## Approaches

- **A, chosen:** one light. Always visible, no detail.
- **B:** a Tasks view with a row per task. Shows how many, but is only noticed while in that view.
- **C:** flash the whole grid. Hard to miss, but interrupts, and blocks are frequent.

## Builder's calls

- Read the board databases directly, read only, every 10 seconds. The Hermes inbox holds only scheduled jobs, the bell holds app news, and plugins cannot hear the kanban pop-ups. Reading works with Hermes closed, but depends on the `tasks` and `task_events` tables.
- Seen is one event number per board, so the same task flashes again when it blocks again. It moves only after the window confirms it is in front.
- Triage counts only when its last change was `block_loop_detected`, because new ideas also sit there.
- A board that cannot be read keeps its last state and is logged once.
- Task titles are the first content AgentPad sends to Hermes. They stay on this computer, and are neither logged nor saved.
