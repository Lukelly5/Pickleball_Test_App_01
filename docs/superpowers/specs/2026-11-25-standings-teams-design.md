# Slice 6: Standings (P6) and Teams with withdraw (P7) design

**Status:** draft · 2026-11-25
**Builds on:** these sources:
- PRD §3 Flow F (a team drops out), §4 permissions table, §5 P6 and P7, §7 data rule 5, and assumptions A4, A5, A6 and A13.
- Front-end spec §5.2 (the player's Standings tab), §6.5 (data table, status badge, underline tabs).
- Slice 4 event page (`league/event_views.py`, `league/schedule_page.py`, `league/filters.py`) and slice 5 score entry (`league/score_edits.py`).
- Carry-forward memory: every write takes the Event row lock; catch `RestrictedError`, not `ProtectedError`.

## 1. Intent

Once scores are in, everyone wants to know who's winning. The Standings tab answers that for each flight, and anyone can see it: admins, players and spectators with the share link. The Teams tab lists each flight's teams with their players and record. It also gives the director the one action she needs mid-season when a team drops out: **Withdraw team**.

Standings are calculated from the scores every time the page loads and never stored (PRD §7), so they can't drift.

Success means these walk-throughs work:
- On a fresh `seed_demo --tonight`, the admin scores two Week 2 matches. Standings shows each flight's table, ranked with W, L, PF, PA and Diff.
- The admin withdraws a team from the Teams tab. The confirm says how many games become forfeits. Afterwards the team is greyed and marked "Withdrawn" on Teams and Standings, its unplayed games show as forfeit wins on the schedule, and its opponents' W goes up without their points changing.
- Logged in as `player@example.com`, the Standings tab in the bottom nav opens a list of their events (or the one event straight away). The share link's Standings and Teams pages work with no login.

## 2. Goals, non-goals, anti-goals

**Goals**
- P6 Standings at `/events/<id>/standings/` and `/s/<token>/standings/`: one table per flight with Division and Flight filters.
- P7 Teams at `/events/<id>/teams/` and `/s/<token>/teams/`: teams per flight with players, record and a results list.
- Admin-only on Teams: account badges (Not invited / Invited / Active), an Edit link and Withdraw team.
- Withdraw following A6 option A, which the owner picked: games already played stand, and each unplayed game becomes a forfeit win for the opponent.
- The player's Standings nav tab (`my_standings`).
- PRD checklist: tick P6 and P7.

**Non-goals (later slices)**
- Void-all withdrawal (A6 option B). `Match.status = void` stays in the model for it, but nothing sets it.
- Undoing a withdrawal. See §6.
- A separate team editor. Edit links to the setup wizard's Teams step, which already edits teams.
- P9 Players, P10 Admins, P11 My Games changes (slice 7), including showing records on My Games.
- Tournaments. They share tables and nothing should break, but nothing is built or tested for them.
- Playoffs, individual (Scramble) standings, CSV export.

**Anti-goals**
- Standings that disagree with the scores on the cards, for example because of a stored total or a cached value.
- A withdraw that silently changes a result already played.
- A standings table that scrolls sideways on a phone.

## 3. Approaches

1. **Calculate in Python on each page load (picked).** A new `league/standings.py` reads a flight's final matches and their game scores in a couple of queries, adds up each team's totals, and sorts. It follows how `schedule_page.py` and `preview.py` build simple records for the templates. A flight has at most about 100 matches, so speed is not a concern.
2. **Database aggregation** (`annotate` with `Sum`/`Count`). Rejected: head-to-head compares only the tied teams, which doesn't fit a single query, so half the logic would end up in Python anyway. Leaving forfeits out of the points also makes the queries awkward.
3. **A stored standings table updated on each save.** Rejected: the PRD forbids it, and every save, clear, forfeit and withdraw would have to keep it in step.

Withdraw follows the slice 5 pattern: a new `league/team_edits.py` takes the Event row lock and makes all its changes in one transaction.

## 4. Standings rules (`league/standings.py`)

**Which matches count:** a match counts when `status = final`, its week is not cancelled, and it belongs to the flight. `scheduled`, `cancelled` and `void` matches are ignored (PRD §7 rule 5).

**Withdrawal forfeits wait for their night (owner's choice, option B).** A forfeit whose forfeiting team is withdrawn counts only once its week has arrived: `week.date` is today or earlier, or the week has no date. Until then it shows on the schedule as a forfeit but adds nothing to GP, W, L or `after_week`. By season's end the result is the same as counting them all at once, but mid-season the table doesn't reward teams for games not yet reached. Forfeits an admin enters by hand on the score sheet count immediately, as today. "Today" is `timezone.localdate()`, passed in as `today` like `score_edits`. The same rule applies to the Teams tab's results list and record.

**Per team:**
- **GP** = counted matches. **W** = matches where `winner` is the team. **L** = GP − W.
- **PF / PA** = the sum of game points for and against, over counted matches that are **not** forfeits (`forfeited_by` is null). A forfeit adds to W or L only (A5).
- **Diff** = PF − PA.
- **Pct** = W ÷ GP, shown as `.750`. A team with GP = 0 shows `—`.

A match saved by an admin with "Save anyway" still has a winner (the leader), so it counts like any other.

**Order** (A4):
1. Teams with GP > 0 come before teams with GP = 0.
2. Pct, highest first.
3. Diff, highest first.
4. Head-to-head: among the teams still tied on Pct and Diff, Pct in the counted matches between those teams only. It is applied once to the whole tied group, not repeated on what's left. It is used only when **every** team in the group has played at least one of the others; otherwise the step is skipped for the whole group and name decides. *My call: giving an unmet team a made-up .500, or sending it to the bottom, would rank it on games it never played.*
5. Team name, A to Z.
6. **Withdrawn teams always go last** (in the order above among themselves), shown greyed with a "Withdrawn" badge. Their played games still count for their opponents. *My call: a withdrawn team at the top of a table would confuse people, and A keeps it in the table anyway.*

Rank numbers are 1..n with no shared ranks, since the name step breaks every tie.

**Output** (frozen dataclasses, like `schedule_page.py`):
- `Row(rank, team_id, name, gp, w, l, pf, pa, diff, pct_label, withdrawn, mine)`
- `Table(flight_id, flight_name, level, after_week: int | None, rows)`. `after_week` is the highest week number with a counted match, shown as "after Week 2". It is None when the flight has none.
- `standings(event, division, flight, my_team_ids, today) -> list[Table]`. One table per flight in the filter, in the same flight order as `filter_options`.
- `team_results(event, team_ids, today) -> dict[team_id, list[Result]]` for the Teams tab: `Result(week_no, opponent, won, forfeit, games: tuple[(for, against), ...])`, counted matches only, in week and round order.

All of this is a few queries per page: matches with `select_related` plus prefetched `games`, never one query per team.

## 5. Pages

### P6 Standings

The page uses the event header and tabs and the same Division and Flight dropdowns as Schedule (`league/filters.py`), with no week pills. The default is every flight. Each flight gets a card:

```
Intermediate Men's — after Week 2
#  Team            GP  W  L  Pct   PF  PA  Diff
1  Dinkers   You    4  3  1  .750  41  30  +11
2  Smashers         4  2  2  .500  38  37   +1
3  Lobsters         4  0  4  .000  20  39  -19
4  Kitchen Kings  Withdrawn  2  0  2  .000  9  22  -13   (greyed)
```

- **Phone (below `md`):** the table keeps `# Team GP W L Diff`. Pct, PF and PA are hidden, so nothing scrolls sideways. *My call; the data table component's stacked-card mode is meant for wide directory tables, and a standings table reads better as a narrow table.*
- **"You":** the player's own team is marked "You", the same as on schedule cards. Never on the share page.
- **Empty:** when the event has no counted match at all, one empty state reads "Standings appear after the first score is entered." Once any flight has a score, every flight's table shows, and a flight with no scores lists its teams with zeros and "No scores yet" in place of "after Week N".
- **Partial swaps:** filter changes swap the body over HTMX, the same way as Schedule (`_render` with a partial).

### P7 Teams

Same header, tabs and filters. One card per flight with a row per team (stacked on a phone):

```
Intermediate Men's
Dinkers                         3–1      [Edit] [Withdraw]   (admin only)
  Sam Ortiz   Active   ·   Lee Park   Invited                (badges admin only)
  ▸ Results
      Wk1  W  11–7, 11–9   vs Smashers
      Wk2  W  F            vs Kitchen Kings
Kitchen Kings   Withdrawn        0–2                         (greyed, no actions)
```

- **Record** = W–L from the same standings calculation.
- **Players:** both names, or "No players named" when the team has none (players are optional).
- **Account badge (admin only)**, worked out per player: **Active** when `player.user` is set. **Invited** when an Invite for that player has `accepted_at` null and hasn't expired. Otherwise **Not invited**. Badge colors follow front-end spec §6.5.
- **Results** is a `<details>` element listing the team's counted matches. A forfeit shows "F" in place of the scores (PRD P6 note), with W or L as usual. When there are none it reads "No results yet."
- **Edit (admin):** links to the setup wizard's Teams step (`event_setup_step` with `teams`). The wizard already handles published leagues, with its own warnings and score lock.
- **Withdraw (admin):** shown on active teams of a published event. See §6.
- **Share page:** the same lists with no badges, no actions, no "You".

### Player Standings tab (`/me/standings/`, name `my_standings`)

Registering the URL makes the existing nav entry appear (`ui/nav.py`). It looks at the player's teams in published or completed events:
- **One event:** redirect to that event's standings. When the player has exactly one team in it, add `?flight=<id>`.
- **Several events:** a short list (event name, the player's flights), each linking to that event's standings.
- **None:** the empty state "You're not on any teams yet." The same text as My Games.
- An admin who isn't a player gets the empty state. The admin nav doesn't show this tab anyway.

## 6. Withdraw team (`league/team_edits.py`)

**Flow (follows the share-link Reset pattern in `settings.html`):**
1. The admin clicks **Withdraw** on a team. This POSTs to `/events/<id>/teams/<team_id>/withdraw/` without `confirm`.
2. The Teams page re-renders with a warning panel above the team: "Mark Dinkers withdrawn? Their 6 remaining games become forfeit wins for their opponents. Games already played stay as they are." The buttons are **Withdraw team** (POSTs `confirm=1`) and **Cancel** (a link back). With 0 remaining games, the second sentence reads "They have no games left to play."
3. On confirm: redirect to the Teams tab, keeping the Division and Flight filters, with the toast "Dinkers withdrawn · 6 games forfeited".

**`withdraw_team(event, team_id, user, now) -> int`**, in one transaction:
1. Lock the Event row (`select_for_update`), then re-read the team within this event.
2. Refuse when the user isn't an admin of the event's organization (PermissionDenied), when the event isn't `published`, or when the team is already withdrawn. The last two raise a `TeamEditRefused` with "This league isn't published." or "Dinkers is already withdrawn."
3. Set `team.withdrawn_at = now`.
4. For every match of that team with `status = scheduled` in a week that isn't cancelled: delete any game scores, then set `forfeited_by = team`, `winner = opponent`, `status = final`, `last_edited_by = user`. This makes it admin-locked for players (A9).
5. Leave `final`, `cancelled` and `void` matches and cancelled weeks alone. Matches in a cancelled week stay `scheduled` and keep being ignored.
6. Return the number of forfeits.

**What other code already does with a withdrawn team (no change needed, but tests should cover it):**
- `score_edits._playable` refuses scoring, forfeiting and clearing on its matches.
- `schedule_edits` refuses swaps and moves.
- Schedule cards and preview tiles show "Withdrawn".
- Scheduling inputs leave it out.
- The setup lock applies, because forfeits count as scored matches.

**No undo in v1.** *My call:* the confirm step is the safeguard, and an undo would have to tell withdrawal forfeits apart from forfeits the admin entered by hand. A mistaken withdrawal can be fixed in the Django admin (clear `withdrawn_at`, then clear the forfeits from the score sheet). The README says so.

## 7. Permissions and routes

| Route | Who |
|---|---|
| `GET /events/<id>/standings/`, `/teams/` | Logged in, same org. Drafts redirect admins to the preview and 404 for players (`draft_guard`), the same as Schedule. |
| `GET /s/<token>/standings/`, `/teams/` | Anyone. Published or completed only, `noindex` (existing `shared_event`). |
| `POST /events/<id>/teams/<team_id>/withdraw/` | `@admin_required`, same org, `require_POST`. A team in another event returns 404. |
| `GET /me/standings/` | `@login_required`. |

`render_coming_soon` and `coming_soon.html` are deleted once nothing uses them.

## 8. Testing

Use pytest, following the existing test layout. Cover:
- **Standings rules:** forfeits count in W but not points; withdrawal forfeits in future-dated weeks don't count until their date (and undated weeks count at once); cancelled-week and `scheduled`/`void`/`cancelled` matches are ignored; ties broken by Diff, then head-to-head (including a three-way tie where only some teams have met), then name; GP = 0 teams last; withdrawn teams last; `after_week`.
- **Withdraw:** forfeits created only for scheduled matches in live weeks; played results untouched; the count returned; refused for players, other orgs, drafts and already-withdrawn teams; takes the Event lock; players can't then score those matches.
- **Views:** both tabs for admin, player and share link (badges and actions only for admins); the confirm step; filters; the empty state; `my_standings` with none, one and several events; no sideways scroll checked by the walk-through at 390 px.
- **Walk-through:** an end-to-end test in the style of slice 5's, covering score → standings → withdraw → standings.

## 9. Docs

- README: replace "Standings and Teams are 'Coming soon'" with a Standings and Teams section (rules, withdraw, no undo, the fix through the Django admin).
- PRD checklist: tick P6 and P7.

## 10. Left to the builder

- Template and partial file names, and how the Standings and Teams bodies share the filter bar with Schedule.
- The exact Tailwind classes, within the front-end spec's components.
- How `team_results` and `standings` share the match query.
