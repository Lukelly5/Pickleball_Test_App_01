# Schedule tab: "Next up" card for players — design

**Status:** approved · 2026-12-01
**Builds on:** Slice 4 (event Schedule tab), P11 My Games (`league/my_games.py: _next_up`).

## Intent

A player opening their league's Schedule tab has to scan every round and court to find their own game. Put a card at the very top showing their next game, so they see it at a glance.

## Goals / non-goals / anti-goals

- **Goal:** one "Next up" card above the week pills and filters, on both the normal Schedule view and Tonight.
- **Non-goal:** listing all of the player's games in the viewed week (owner picked "just my next game").
- **Anti-goal:** showing the card on share-link pages, or a card that differs from My Games' "Next up" logic.

## Approaches

| Option | Trade-off | Verdict |
| --- | --- | --- |
| **A. Reuse `_next_up`, scoped to one event, with a shared card template** | One set of rules for "what's next"; both cards look identical. | **Picked** |
| B. New logic in `schedule_page.py` | Two copies of the rules that can drift. | Rejected |

Also considered: all of the player's games in the viewed week (follows the week pills). Owner chose a single next game that stays the same across weeks.

## Design

- `_next_up(teams, today)` is renamed to the public `next_up_for(teams, today)`, unchanged otherwise. The Schedule tab passes only the player's teams in this event, which scopes it to the event without a new parameter (*builder's call, replaces the `event=` argument*). Same rules as today: earliest scheduled, not-forfeited match in a scheduled week dated today or later, in a published event, for the player's non-withdrawn teams; ordered by date, round, court. An undecided bracket opponent shows "TBD (Pool A #1)".
- Card markup moves to a shared partial (e.g. `templates/league/_next_up_card.html`) used by My Games and the Schedule tab. The button reads "View schedule" on My Games and "Go to week" on the Schedule tab; both link to `?week=N&flight=F`.
- Schedule tab shows it at the top of the schedule body (so it re-renders with HTMX swaps, unchanged across weeks).
- **Hidden when:** viewer has no team in this event, no remaining games, or is on a share link.

## Tests

Shown for a player with an upcoming game (Schedule and Tonight); hidden on share links, for non-players (e.g. an admin with no team), and when no games remain; scoped to this event when the player is in two leagues; My Games card unchanged.

## Left to the builder

Exact partial name and where the button-label switch lives.
