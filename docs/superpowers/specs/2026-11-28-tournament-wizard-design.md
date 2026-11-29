# Slice 8 — Tournament wizard with fit check (design)

**Status:** approved by owner · 2026-11-28 ("warn only, go with your picks")
**Builds on:** PRD §4 Flow C, §5 P3, §6 Pass 2 step 6 and test T3; slice 2 wizard spec; `scheduler/fit.py`.

## 1. Intent

The director can create a one-day tournament with the same five-step wizard she uses for leagues. Instead of weeks she enters a date, a time window and a game length. On the Games plan step she sees, live, whether the day fits her window. When it doesn't, the app tells her the largest games-per-team number that would.

Success: from My Events she creates the PRD's T3 tournament (8 teams, 4 courts, 15-minute games, 60-minute window). Step 5 says it doesn't fit and suggests 4 games per team. She can still generate it (warn only), and the draft opens in the preview.

## 2. Goals, non-goals, anti-goals

**Goals**
- Tournaments can be created and edited in `/events/new/` and `/events/<id>/setup/<step>/`. Tournaments no longer get a 404.
- Basics for a tournament: name, date, courts, time window (minutes), game length (minutes, default 15).
- Games plan for a tournament: one "games per team" number per flight, defaulting to a full round robin.
- An event-wide fit check on step 5 that updates live, using `scheduler.check_fit` and `fit_message`.
- Pages after setup stop talking about "Week 1" for a tournament.

**Non-goals**
- Brackets, playoffs and start times (PRD phase 2 / A1).
- Changing an event's type after it is created.
- Showing the fit check on the preview page after swaps.

**Anti-goals**
- Blocking Generate because the day runs long. **Owner decision: warn only.**
- A second wizard that drifts from the league one. Same views, same frame, with the differences gated on `event.type`.

## 3. Approaches

| Approach | Trade-off | Verdict |
| --- | --- | --- |
| **Same wizard, branch on `event.type`** inside the existing step views and forms | Reuses the locks, stepper, teams and flights steps unchanged. The Basics and Games steps grow a branch each. | **Picked** |
| A separate tournament wizard (own URLs and views) | Cleaner per-file, but duplicates the lock and save logic that slice 7 just hardened. | Rejected |
| A Type radio on Basics, with fields shown or hidden by JS | One button on My Events, but the form needs JS or a reload to swap fields, and the wizard must work without JS. | Rejected |

## 4. Design

### 4.1 Entry
- My Events shows **Create league** and **Create tournament** buttons. The empty state keeps its single Create (league) action, with a "Or create a tournament" link under it. *My call.*
- `/events/new/?type=tournament` opens Basics for a tournament. The type rides along as a hidden field on the POST. It is fixed once the event exists.
- A draft tournament on My Events links to setup (or to the preview once it has matches), the same as a league.

### 4.2 Basics (tournament)
- Fields: Name, Date (`start_date`), Courts (1–20), Time window in minutes (15–720, default 120), Game length in minutes (5–60, default 15). *My calls on the ranges and defaults.*
- The event always has exactly one week, dated on the tournament date. Changing the date re-dates it.
- Changing the date or courts marks a drafted schedule stale. Window and game length don't change the games, so they don't mark it stale.
- Once published, only the name is editable, as for leagues.

### 4.3 Games plan (tournament)
- One card per flight with a single number input, "Games per team", and the hint "Full round robin: N". The value is stored as the flight's one-entry `games_per_team_by_week`.
- A value equal to the full round robin is stored as plan `once`, so adding or removing a team keeps it at a full round robin. Any other value is stored as `custom`. *My call.*
- Range 1–20.
- Odd team counts behave as in leagues: the number counts rotations, so each team plays that number or one fewer, and the existing odd-team note explains this.
- Per-flight summary line as for leagues. The "Week N: … takes N rounds" long-night note is left out for tournaments, because the fit check covers it.
- **Fit check panel** above the cards: `fit_message(check_fit(...))` over every ready flight, with `game_minutes or 15` (carry-forward). If it fits, the panel is neutral. If not, it's amber. It never blocks.
  - While any flight is blocked (too few teams, a missing player), the panel instead says "The fit check runs once every flight is ready."

### 4.4 Generate (tournament)
- Same view and checks. The success toast reads "Schedule drafted · 28 games · 7 rounds (about 1h 45m)". If the day doesn't fit, a second, warning toast repeats the fit message.

### 4.5 Wording after setup (tournament only)
- Preview and Schedule: no week tabs or pills. The fairness heading is "Fairness". The Tonight heading reads "Today · all flights", and the next-night link reads "Tournament day: <date>".
- Standings heading: the flight name, without "after Week 1".
- Teams results: "W"/"L" without "Wk1".
- Score sheet and forfeit: "R2 · Court 1" without "Wk 1".
- Tonight list and My Games: no "· Week 1".
- Settings card: "Edit tournament". Wizard title: "Create tournament" / "Edit tournament · <name>". Lock banners say "tournament".
- `Event.is_tournament` property for templates.

## 5. Constraints (carried forward)
- `Event.game_minutes = None` is treated as 15 (only `Event.clean()` sets the default).
- Match team FKs are RESTRICT, so catch `RestrictedError`.
- All saves go through `setup.editing()` (row lock, A13 guard).

## 6. Testing
- Create a tournament: one week on the date, window and game length saved, type fixed.
- Basics validation (window out of range). Changing the date re-dates the week.
- Games step: the default is a full round robin, a custom value is stored as `custom`, and adding a team keeps a `once` plan at a full round robin.
- Fit panel: T3 numbers show the doesn't-fit message with "lower games per team to 4". The fitting case shows "Fits your …". A blocked flight shows the waiting text.
- Generate when it doesn't fit still succeeds, with a warning toast.
- Wording: the tournament schedule, preview, standings and score pages have no "Week 1" / "Wk 1".
- The existing league tests still pass unchanged.

## 7. Left to the builder
- Template layout of the fit panel, and the exact helper names.
