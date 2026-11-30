# Slice 9 — Tournament pools and single-elimination bracket (design)

**Status:** approved by owner · 2026-11-28
**Builds on:** PRD §2 phase 2 ("playoff brackets … a match can point to the next match"), §6 scheduling spec; slice 8 tournament wizard spec (`2026-11-28-tournament-wizard-design.md`); `scheduler/` (pairings, placement, fit).

## 1. Intent

Today a tournament is a one-day round robin and the winner is whoever tops the standings. That is not how the director's tournaments are played. They play **pool play for seeding, then a single-elimination bracket**, or sometimes **straight into a bracket** with no pools. Players should see the result as a bracket, not a table.

The director also wants **every match's court and round known in the morning**, including the final ("Round 12 · Court 1 · TBD vs TBD"), so players know when and where each possible match will be.

Success (see §8 walk-throughs): the director creates a tournament with an 8-team flight in 2 pools, top 2 per pool advancing. She generates the day, sees every pool game and every bracket match on the schedule with a court and round, publishes it, enters scores courtside, and the bracket fills itself in round by round until it shows a champion.

## 2. Goals, non-goals, anti-goals

**Goals**
- Per tournament, choose **Pool play → bracket** or **Straight bracket**.
- Pool play: a flight has 1 or more pools (default 1). With 2+, the app splits teams evenly; the director can move teams between pools before generating.
- Top N per pool advance (default 4, set per flight).
- Seeding from pool standings (same ranking as today: win %, point diff, head-to-head, name). Straight bracket: seeds come from the team order the director sets.
- Byes for top seeds when the bracket size isn't a power of two.
- Optional third-place match (off by default).
- The **whole day is generated up front**: pool games and every bracket match have a schedule round and court. Bracket matches start with no teams.
- Teams fill in automatically: first-round slots when the flight's pool play is complete, later slots as winners are saved.
- A **Bracket** tab for tournaments (and on the share link), one bracket per flight, phone-friendly.
- The fit check covers the whole day: pool rounds plus bracket rounds.

**Non-goals**
- Double elimination, consolation brackets, re-seeding between rounds.
- Different scoring rules for bracket rounds (e.g. best-of-3 final). Bracket matches use the event's scoring.
- Flights playing each other. Every flight keeps its own pools, bracket and champion.
- Brackets for leagues.
- Clock start times (still PRD A1: rounds and courts only).
- React or any JS framework. The pasted `KnockoutBracket` component is a visual reference only.

**Anti-goals**
- A bracket match that silently shows the wrong team after a score is corrected.
- A schedule where a bracket match is placed in a round before (or the same round as) a match that feeds it.
- League behaviour changing in any way.

## 3. Approaches

| Approach | Trade-off | Verdict |
| --- | --- | --- |
| 1. Create each bracket match only once both its teams are known | Smallest change (a match always has two teams), but later matches have no court/round until their teams are decided | Rejected: **owner wants courts and rounds known up front** |
| **2. Create the whole bracket at generate time with empty team slots** | Full day visible in the morning. Every screen that shows a match must handle a missing team | **Picked by owner** |
| 3. A separate bracket-match model | Leaves existing code alone, but duplicates score entry, Tonight and My Games | Rejected |

## 4. Design

### 4.1 Settings (wizard)

- **Basics (tournament):** new radio **Format**: "Pool play, then bracket" (default) / "Straight bracket". Fixed for the whole event. *My call: per event, not per flight.* New checkbox **Third-place match** (off).
- **Teams step (tournament):**
  - Teams can be put in order (up/down controls; drag is a nice-to-have). The order is the **seed** order. Default: order added. Used for straight brackets and to spread strong teams across pools.
  - Pool play only: **Pools** number per flight (1–8, default 1, must leave at least 2 teams per pool). With 2+ pools the app assigns teams **snake order by seed** (A, B, C, C, B, A, …). Each team row shows its pool with a select to move it. Changing pool count reassigns everyone (with a note that manual moves are reset).
- **Games plan step (tournament):**
  - Pool play: existing **Games per team** number (now means games per team *within its pool*; default full round robin of the largest pool) plus **Teams advancing per pool** (default 4, capped at the smallest pool's size).
  - Straight bracket: no games-per-team input. The card shows the bracket size and number of rounds.
  - Bracket size per flight = pools × advancing (pool play) or team count (straight). Must be ≥ 2.
- Any of these settings mark a drafted schedule stale, as today.

### 4.2 Data model

New and changed fields (names are suggestions; the builder may rename):

- `Event.tournament_format`: `"pools"` / `"bracket"`; blank for leagues.
- `Event.third_place`: bool.
- `Flight.advance_per_pool`: small int, default 4.
- `Pool`: `flight` FK, `name` ("A", "B", …), `order`. A pool-play flight always has ≥ 1 pool.
- `Team.pool`: nullable FK to Pool. `Team.seed`: small int (order within the flight).
- `Match.stage`: `"pool"` / `"bracket"`; default `"pool"` so existing league rows need no data migration beyond the default.
- `Match.team_a` / `team_b`: become **nullable** (still `RESTRICT`). A check constraint keeps them required for pool-stage matches.
- Bracket structure on `Match` (bracket stage only):
  - `bracket_round` (1 = first round, counting from the widest), `bracket_slot` (0-based, top to bottom).
  - `next_match` (nullable self-FK) + `next_side` (`a`/`b`): where the winner goes.
  - `loser_next_match` + `loser_next_side`: only the two semifinals, when there is a third-place match.
  - `source_a` / `source_b`: what fills an empty side, for labels and seeding. Values like `seed:3`, `pool:A:2`, `winner:<match id>`, `loser:<match id>`. *Builder may store this structurally instead of as text.*
- Existing constraint `match_distinct_teams` still holds (NULLs pass a CHECK). `one_match_per_court_per_round` still holds: every bracket match has a round and court.

### 4.3 Generating the day

`generate_event` for a tournament, inside the existing Event lock:

1. **Pools.** Each pool is passed to `scheduler.generate` as its own `scheduler.Flight` (id like `"<flight pk>:<pool>"`), using the flight's games per team. Straight bracket: skip. The scheduler stays pure Python and is unaware of Django.
2. **Bracket shape** (new pure function in `scheduler/`, e.g. `scheduler/bracket.py`): given bracket size, seeding sources and third-place flag, return the rounds. Standard seed positions (1v8, 4v5, 2v7, 3v6 for 8; generalise for 16, 32). Top seeds get byes when size isn't a power of two. **Byes are not matches**: the seed's source sits directly in the round-2 slot.
3. **Seeding sources** for pool play: seeds 1..P are the pool winners, P+1..2P the second-place teams, and so on. Within one finishing place, order by win %, then point diff (cross-pool tiebreak; head-to-head doesn't apply). Then swap first-round opponents so two teams from the same pool don't meet in round 1 **where possible**. At generate time this is expressed as `pool:A:1` etc., because results don't exist yet. The *position* of `pool:A:1` vs `pool:B:4` is fixed now.
   - Because cross-pool order (which pool winner is seed 1 vs 2) is only known after pool play, the shape is fixed at generate time but which pool winner lands in which top-half slot is decided at fill time (§4.4). *Builder: pick a fixed layout (e.g. A1 top, B1 bottom) if this makes fill-time too complex; flag it if so.*
4. **Placement.** Bracket matches go after the flight's last pool round. Rule: a bracket match's `round_no` is greater than the `round_no` of every match that feeds it (for round 1 of a pool-play bracket, every pool match in the flight). Use the earliest round with a free court. Flights share courts, so one flight's bracket can run while another flight is still in pool play. Third-place match goes in the same round as the final if a court is free, else the round before or after (builder's call).
   - **Players in two flights (owner decision: allow and warn).** A player may be on teams in more than one flight. Pool games keep today's rule: no player in two games in one round. Bracket matches with empty sides have no known players, so placement does **not** reserve rounds for players who *might* reach them. Instead:
     - At generate time, the preview lists **possible clashes**: a bracket match in one flight shares a round with a match in another flight, and a player is on teams in both flights. The message names the player and both matches. It warns and never blocks, like the fit check.
     - When a fill or advance puts a team into a bracket match and one of its players is already in another match that round, the admin sees a warning on the Schedule and Bracket tabs ("Pat Lee is in two games in Round 10. Move one."). The existing preview move action can fix it, and must allow moving a bracket match within the feeder rule.
5. **Fit check** (`scheduler.check_fit`) runs on the full placed day: total rounds × game minutes vs window. The existing message and warn-only behaviour stay. The "lower games per team to N" suggestion only applies to pool games. Bracket rounds can't be shortened, so if the bracket alone doesn't fit, the advice is "add courts or extend the window".

### 4.4 Filling the bracket

All fills run inside the score transaction that triggered them (existing Event-row lock in `score_edits.py`).

- **Straight bracket:** round-1 teams (and bye advances) are filled at generate time from seeds.
- **Pool play:** when the **last pool match of a flight** becomes final (score, forfeit or withdrawal), compute pool standings, resolve seeds (§4.3), and fill round-1 slots and bye slots in round 2.
- **Advance:** when a bracket match becomes final, put the winner into `next_match`'s side (and the loser into `loser_next_match` for semifinals with a third-place match).
- **When pool play counts as complete:** every pool match in the flight is final. Matches with status cancelled or void don't count. *My call.*
- **Start bracket now (admin):** the Bracket tab has an admin-only **Start bracket now** action for a flight whose pool play isn't complete, e.g. the day is running late. It confirms first, then cancels the flight's unplayed pool games and seeds from the current standings. It locks the Event row like a score save. *My call.*
- **Withdrawn teams:** a team withdrawn during pool play is skipped when seeding; the next-ranked team in its pool advances. A team withdrawn during the bracket forfeits its next filled match (existing withdraw logic). A team that hasn't been placed yet is placed and immediately forfeited. `withdraw_team` (`league/team_edits.py`) must trigger fill and advance too, since it doesn't go through `score_edits.py`.
- **Pool short of advancing teams** (withdrawals leave fewer eligible teams than advance): the empty slot's opponent wins by walkover, recorded as a forfeit win, and advances as normal. The bracket shape never changes after generate, and no side stays empty for good. *My call.*

### 4.5 Corrections

- **Pool score edited/cleared** after round 1 was filled: if no bracket match in the flight has a score yet, re-run the fill (teams may change). If any bracket match in that flight is scored, refuse: "The bracket has started, so pool scores are locked."
- **Bracket score edited** so the winner changes: if the next match has no score, swap the team there. If it has a score, refuse: "<Team> has already played the next round. Clear that score first."
- **Bracket score cleared:** empty the advanced team's slot in the next match, under the same rule.
- **Admin overrides before the bracket starts:** the existing preview "swap teams" can swap two teams between round-1 slots of the same flight, once filled and before any bracket score. *My call.*

### 4.6 Screens that show a match

Every one must handle an empty side. An empty side shows its source label in muted text: **"Pool A #1"**, **"Seed 3"**, **"Winner QF2"**, **"Loser SF1"**.

- Schedule tab / Tonight / preview cards (`schedule_page.card_for`, `preview.py`): TBD sides with the label. Round names on bracket cards ("Quarterfinal", "Semifinal", "Final", "Third place").
- Score entry: a match with an empty side can't be scored; the score button doesn't show and the URL refuses ("This match's teams aren't decided yet.").
- My Games: a player's "next up" only lists matches their team is in. *My call: no "you'll play here if you win" hints in this slice.*
- Standings: **pool stage only**, one table per pool (heading "Pool A"). Straight-bracket flights show no standings table, just a link to the bracket.
- Preview edits (`schedule_edits.py`, `scheduler/swap.py`): moving or swapping a game must keep the feeder rule (§4.3 step 4) and refuse otherwise. Swapping teams is allowed only between round-1 slots (or pool games) as today.
- Admin: list display tolerates empty teams.

### 4.7 Bracket tab

- URL: `/events/<id>/bracket/` and `/s/<token>/bracket/`. Tab order for tournaments: Schedule | Bracket | Standings | Teams | Settings. Leagues have no Bracket tab.
- Existing Division and Flight dropdowns pick the flight. One bracket per flight.
- Server-rendered Django template + Tailwind; no new JS. Layout from the reference component:
  - One column per bracket round, header with the round name.
  - Each match card centred between its two feeders, with `]`-style CSS border connectors.
  - Card rows: seed number, team name (or muted source label), game scores (`11-7 · 9-11 · 11-5`), winner marker; loser row dimmed. Card header: "Round 9 · Court 2" and a status chip (Final / Forfeit / Walkover / Up next).
  - Byes: the bye seed appears directly in round 2; no empty bye card. *My call.*
  - Third-place card sits under the bracket, separated by a rule.
  - When the final is done: a champion line above the bracket ("Champion: Dinkers").
  - The viewer's own teams are highlighted, as on the schedule.
- Phone: the bracket scrolls sideways with scroll-snap per column; no animated paging.
- Before generate: "The bracket appears once the schedule is generated." Pool play not finished: bracket shows all source labels.

### 4.8 What stays the same

Leagues, the scheduler's round-robin pairings and placement, scoring rules, publish, share links, the Event-row lock, warn-only fit check.

## 5. Constraints

- Django templates + Tailwind + Basecoat + htmx only; no React, no new build step.
- Every score-path change keeps locking the Event row first (A13). On SQLite `select_for_update()` is a no-op; tests can't prove the lock.
- Match team FKs are `RESTRICT`: catch `RestrictedError`.
- Generation stays blocked once any score exists (existing rule).
- `scheduler/` stays free of Django imports.
- League rows and behaviour unchanged; migrations default new fields for existing data.

## 6. Decisions made in conversation (owner)

- Bracket is how tournaments are played and how players should see results.
- Pool play then single elimination, or straight bracket: director's choice.
- Flights never play each other.
- Pools: number per flight, default 1; app splits evenly, director can move teams.
- Top 4 per pool by default, adjustable per flight.
- Seeding, byes, third place off by default, same scoring for bracket: as proposed, approved.
- Whole day scheduled up front with courts and rounds (approach 2).
- The pasted bracket UI is the look to follow, adapted for pickleball and no React.
- Players in two flights: allowed. Possible bracket clashes are warned about, not prevented.

## 7. Left to the builder

- Field and module names; whether `source_*` is text or structured.
- Seed-position algorithm for sizes other than 4/8/16 (standard bracket order) and the same-pool avoidance swap.
- Exact placement of the third-place match.
- Splitting `setup_views.py` (already ~660 lines) if the new Games/Teams branches make it worse.
- Seed-ordering control on the Teams step (buttons vs drag).

## 8. Walk-through (acceptance)

**W1 — Pool play.** Tournament, 4 courts, 15-min games, 3-hour window. One flight, 8 teams, 2 pools of 4, top 2 advance (bracket of 4), third place on. Generate: 12 pool games (6 per pool), then 2 semifinals, a final and a third-place match, all with rounds and courts; semis are after every pool round; final and third-place after both semis. Fit check passes. Publish. Enter all pool scores: semis fill as A1 v B2 and B1 v A2. Enter semis: final and third-place fill. Enter final: Bracket tab shows the champion.

**W2 — Straight bracket with byes.** 6 teams, seeded 1–6. Generate: round 1 has 2 matches (3v6, 4v5); seeds 1 and 2 sit in the semifinals already; final is TBD with a round and court. Score both round-1 matches; semis fill.

**W3 — Corrections.** After W1's semis fill, edit a pool score so the pool order changes: semis re-fill. Score a semifinal, then try to edit a pool score: refused. Clear the semifinal score: the final's slot empties.

**W4 — Leagues untouched.** The existing league test suite passes unchanged.
