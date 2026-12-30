# Limits view

**Why:** see at a glance how much of the Claude and Codex accounts is left and when each limit resets, for example "Codex is low, but resets in 3 hours".

**Decided by the user (2026-12-30):** layout A below, replacing the Context view on top button 3.

```text
              1 2 3 4 5 6 7 8
Claude 5h     G G G G G G G .    86% left
  resets in   Y Y Y Y Y . . .    4h 15m
Claude week   G G G G G G G G    94% left
  resets in   Y Y . . . . . .    1 day 5h
Codex 5h      A A A . . . . .    28% left
  resets in   Y Y Y . . . . .    2h 57m
Codex week    G G G G G G . .    73% left
  resets in   Y Y Y Y Y Y Y .    6 days 17h
```

- **Left:** one square per eighth, rounded up. Green above 50%, amber from 20% to 50%, red below 20%.
- **Resets in:** yellow, one square per hour for the 5 hour limits and per day for the weekly ones. A started hour or day counts.
- **Side buttons** keep showing and opening chats, so a waiting chat is still noticed. They do not relate to the limit beside them.
- **Goal:** current numbers, refreshed every 5 minutes. **Anti-goal:** an old number that looks current.
- **Non-goals:** exact percentages, limits for one model only, alerts in other views.

## Approaches

- **A, chosen:** two bars per limit. Everything at once, but rough.
- **B:** large digits, one limit at a time. Exact, but eight numbers to step through.
- **C:** one row per limit, half for each value. Compact, but 28% and 50% look the same.

## Builder's calls

- Read through `hermes usage --provider <name> --json`. Hermes owns the logins; AgentPad never sees them.
- A number expires after 11 minutes, so one missed refresh does not blank the row, and as soon as its reset time passes.
- A used up limit is one flashing red square, because dark means unknown.
- The Hermes plugin still reports context usage; AgentPad ignores it, so the plugin did not need to change.
