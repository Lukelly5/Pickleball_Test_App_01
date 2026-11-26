# Slice 6: Standings (P6) and Teams with withdraw (P7) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the "Coming soon" Standings and Teams tabs with real pages (logged-in and share link), let an admin withdraw a team, and give players a Standings nav tab.

**Architecture:**
- **Rules** (`league/standings.py`, new): it reads final matches and game scores and returns frozen dataclasses (tables, rows, per-team results). Nothing is stored.
- **Withdraw write** (`league/team_edits.py`, new): it runs behind the Event row lock, like `league/score_edits.py`.
- **Teams data** (`league/teams_page.py`, new): team cards with players, account status, record and results.
- **Views** (`league/standings_views.py`, new): the Standings and Teams tabs (event and share), withdraw, and `my_standings`. These views move out of `league/event_views.py`, which keeps Schedule, Settings and Tonight.

**Tech Stack:** Python 3.13, Django 6.1, HTMX 2.0.11 (vendored), Basecoat 1.1.0 + Tailwind via django-tailwind-cli 4.8.3, pytest 9 + pytest-django 4.14.

**Spec:** `docs/superpowers/specs/2026-11-25-standings-teams-design.md`. Also PRD §3 Flow F and §5 P6/P7, and the front-end spec `docs/superpowers/specs/2026-11-19-front-end-design-system-design.md` §6.5.

## Global Constraints

**Running and testing**
- Run Python through the venv: `.venv/Scripts/python`. Tests: `.venv/Scripts/python -m pytest` from the repo root.
- The whole suite must pass after every task.
- After template changes, run `.venv/Scripts/python manage.py tailwind build`.

**Template rules (slice 1)**
- No raw hex colors in templates.
- Tailwind classes go only in templates or `frontend/stryde.css`.
- Coral and Teal fills carry `text-ink`.
- `<title>` is `<page> · Stryde`.
- Components are `{% include "components/x.html" with … only %}`.
- Toasts go through `django.contrib.messages`.

**Locking (carry-forward memory, A13):** `withdraw_team` runs in `transaction.atomic()` and starts with `Event.objects.select_for_update().get(pk=…)`. Then it re-reads the team and re-checks everything under that lock.

**Model errors:** Match team FKs and `TeamMember.player` use `on_delete=RESTRICT`. Catch `RestrictedError`, not `ProtectedError`, if a delete is ever involved. (None is planned.)

**Today:** only views call `timezone.localdate()` / `timezone.now()`. `standings.py`, `teams_page.py` and `team_edits.py` take `today: date` / `now: datetime`.

**Access:** the same rules as Schedule:
- Logged-in routes use `member_event` (404 for another org) and `draft_guard` (a draft redirects an admin to the preview and gives a player 404).
- Share routes use `shared_event` and `_noindex`.
- Withdraw is `@admin_required` + `@require_POST`. A team that isn't in this event gives 404.

**HTMX:**
- Return a partial only when `HX-Request` is set and `HX-History-Restore-Request` is not. Reuse `event_views._render`, which also adds `Vary`.
- Filter changes swap `#event-body`.
- Do **not** set `swap_body` in the Standings and Teams contexts. The header's Tonight button must stay a plain link there, because the schedule partial must never land in a Standings body.

**Confirms:** use the inline amber `role="alert"` box from `templates/league/event/settings.html`. A POST without `confirm=1` re-renders the page with the box. Never use `confirm()`.

**Counting rules (spec §4)**
- **Which matches count:** a match counts when `status == final` and `week.status != cancelled`.
- **Withdrawal forfeits:** a match whose `forfeited_by` team has `withdrawn_at` set counts only when `week.date is None or week.date <= today`.
- **Points:** PF and PA come only from matches with `forfeited_by` null.

**Copy, verbatim**
- Headings and states:
  - Table heading: "{flight name} — after Week {n}". With no counted match: "{flight name}" plus a muted "No scores yet".
  - Event-level empty: "Standings appear after the first score is entered."
- Labels:
  - Pct: `.750`, `1.000`, `.000`. GP = 0 gives "—".
  - Diff: "+11", "0", "-19".
  - Record: "3–1" (en dash).
  - "You" marks the viewer's team (logged-in only). "Withdrawn" is a grey badge.
- Teams tab:
  - Results summary: "Results". Empty: "No results yet."
  - A forfeit shows "F" in place of scores.
  - A results line reads "Wk{n} W 11–7, 11–9 vs {opponent}".
  - A team with no players: "No players named".
- Account badges (admin only): "Active", "Invited", "Not invited".
- Buttons: "Edit", "Withdraw", "Withdraw team", "Cancel".
- Confirm:
  - "Mark {team} withdrawn? Their {n} remaining games become forfeit wins for their opponents. Games already played stay as they are."
  - With n = 1, use "game". With n = 0, the middle sentence is "They have no games left to play."
- Toasts:
  - "{team} withdrawn · {n} games forfeited" ("1 game forfeited"). With n = 0, just "{team} withdrawn".
- Refusals:
  - "This league isn't published."
  - "{team} is already withdrawn."
- My Standings empty: "You're not on any teams yet."

## Review Focus

1. **A team with no players.** Players are optional, so a team can have none. The Teams tab should show "No players named" with no badges and no crash. Pinned in Task 4 (`test_team_without_players`).
2. **Withdraw with a cancelled week.** A scheduled match in a cancelled week must stay `scheduled`. It is not forfeited and not counted. Pinned in Task 2 (`test_cancelled_week_untouched`).
3. **A tampered withdraw URL.** A team id from another event, or another org, should give 404 and change nothing. Pinned in Task 4 (`test_withdraw_other_event_404`).
4. **A double-submitted confirm.** Pressing "Withdraw team" twice should give the "already withdrawn" error toast on the second POST. There should be no new forfeits and no 500. Pinned in Task 4 (`test_withdraw_twice`).
5. **Junk filters.** `?flight=abc` or `?division=nope` on Standings or Teams should fall back to all flights with a 200 (`read_filters` already does this). Pinned in Task 3 (`test_junk_filters`).

---

### Task 1: Standings rules

**Files:**
- Create: `league/standings.py`
- Test: `tests/test_standings.py` (new)

**Interfaces:**
- Produces, in `league/standings.py`:

```python
@dataclass(frozen=True)
class Row:
    rank: int; team_id: int; name: str
    gp: int; w: int; l: int; pf: int; pa: int; diff: int
    withdrawn: bool; mine: bool
    @property
    def pct_label(self) -> str    # "—" when gp == 0, else ".750" / "1.000" / ".000"
    @property
    def diff_label(self) -> str   # "+11", "0", "-19"

@dataclass(frozen=True)
class Result:
    week_no: int; opponent: str; won: bool; forfeit: bool
    games: tuple[tuple[int, int], ...]   # (for, against) from this team's side; () for a forfeit

@dataclass(frozen=True)
class Table:
    flight_id: int; flight_name: str; level: str   # level = Division.level
    after_week: int | None
    rows: tuple[Row, ...]

def has_scores(event, today: date) -> bool
def standings(event, division: str, flight: int | None, my_team_ids: frozenset[int], today: date) -> list[Table]
def team_results(event, team_ids: Iterable[int], today: date) -> dict[int, list[Result]]
```

- `standings` covers flights in the filter: all of them, a division's, or one. It uses the same order as `league.filters.filter_options` (`division__pk`, `pk`). Every team in each flight gets a row, withdrawn ones included.
- `team_results` gives every requested team id a key, with an empty list when the team has no counted matches. Lists are in `week__number`, `round_no` order.
- Use one private `_counted(event, today, flight_ids=None)` query for both: `select_related("week", "team_a", "team_b", "forfeited_by")`, `prefetch_related("games")`. Never one query per team.

**Ordering algorithm** (spec §4). The tests don't fully pin it, so here it is:

```python
active, withdrawn = split rows on team.withdrawn_at
for group in (active, withdrawn):
    key = (gp == 0, -Fraction(w, gp) if gp else 0, -diff)   # exact, no float ties
    sort by key; then for each run of equal keys with len > 1:
        h2h = counted matches where both teams are in the run
        if every team in the run appears in at least one h2h match:
            order the run by (-Fraction(h2h_w, h2h_gp), name)
        else:
            order the run by name
ranks = 1..n over active + withdrawn
```

- [ ] **Step 1: Write the failing tests** in `tests/test_standings.py`.
  - **Fixture:** an event with `make_event(status=PUBLISHED)`, one flight, and teams Dinkers, Smashers, Lobsters, Kings. Matches are made directly with `Match.objects.create(...)` on `event.weeks` (dates `2027-03-02 + 7*(n-1)`).
  - **Helpers:**
    - `final(m, *games)` creates `GameScore`s and sets `winner`/`status=final`.
    - `forfeit(m, team)` sets `forfeited_by`/`winner`/`status`.
  - `TODAY = date(2027, 3, 9)` (Week 2).

```python
def test_totals_and_labels():  # Dinkers beat Smashers 11-7, 11-9 → Dinkers gp1 w1 pf22 pa16 diff+6 ".000"/"1.000"
    row = by_name(standings(...))["Dinkers"]; assert (row.gp, row.w, row.l, row.pf, row.pa, row.diff) == (1, 1, 0, 22, 16, 6)
    assert row.pct_label == "1.000" and row.diff_label == "+6"; assert by_name(...)["Smashers"].pct_label == ".000" and ...diff_label == "-6"
def test_forfeit_counts_win_not_points():  # forfeit → W=1, PF=PA=0
def test_ignored_statuses():  # scheduled, cancelled, void matches and a final match in a cancelled week add nothing
def test_gp_zero_last_and_dash(): row.pct_label == "—" and it ranks after every team with games
def test_order_pct_then_diff():  # 2-1 team above 1-1 team even with lower diff; equal pct → higher diff first
def test_head_to_head_breaks_tie():  # A and B equal pct and diff, B beat A → B above A
def test_head_to_head_skipped_when_a_team_never_met():  # A beat B; C tied, met neither → order A, B, C by name only
def test_name_last_tiebreak():
def test_withdrawn_last():  # withdrawn team with the best record still ranks last, withdrawn=True
def test_withdrawal_forfeit_waits_for_its_week():
    # Kings withdrawn; forfeits in Week 2 (date 2027-03-09) and Week 3 (2027-03-16)
    # today = 2027-03-09 → Week 2 forfeit counts, Week 3 doesn't; after_week == 2
def test_withdrawal_forfeit_undated_week_counts():  # Week.date=None → counts at once
def test_hand_forfeit_future_week_counts():  # forfeiting team NOT withdrawn → counts even in a future week
def test_after_week_and_none():  # no counted match → after_week is None
def test_mine_flag():  # my_team_ids={dinkers.pk} → only Dinkers row has mine=True
def test_filters():  # division and flight narrow the tables; two flights → two tables in filter_options order
def test_has_scores():  # False on a fresh league; True after one final match; False if the only final is a future withdrawal forfeit
def test_team_results():
    res = team_results(event, [dinkers.pk, smashers.pk, lobsters.pk], TODAY)
    assert res[dinkers.pk] == [Result(1, "Smashers", True, False, ((11, 7), (11, 9)))]
    assert res[smashers.pk][0].games == ((7, 11), (9, 11)) and res[lobsters.pk] == []
    # a forfeit result has forfeit=True and games == ()
def test_query_count(django_assert_max_num_queries):  # 4 flights × 4 teams, standings() in ≤ 6 queries
```

- [ ] **Step 2: Run them and check they fail.** Run `.venv/Scripts/python -m pytest tests/test_standings.py`. Expected: ImportError.
- [ ] **Step 3: Implement** `league/standings.py` with the interfaces and algorithm above.
- [ ] **Step 4: Run the full suite.** Expected: all PASS.
- [ ] **Step 5: Commit** `feat(league): standings rules with head-to-head and withdrawal forfeits`

---

### Task 2: Withdraw a team (write)

**Files:**
- Create: `league/team_edits.py`
- Test: `tests/test_team_edits.py` (new)

**Interfaces:**
- Consumes: `league.schedule_edits.GONE` (message for a team that vanished under the lock).
- Produces, in `league/team_edits.py`:

```python
class TeamEditRefused(Exception): ...   # str(exc) is the user-facing message

def remaining_games(team) -> int
    # the team's matches with status scheduled in a week that isn't cancelled

def withdraw_team(event, team_id: int, user, now: datetime) -> int
    # returns the number of forfeits created
```

`withdraw_team` follows spec §6, steps 1–6:
1. Lock the event and re-read the team with `Team.objects.filter(pk=team_id, flight__division__event=locked).first()`. If it's missing, raise `TeamEditRefused(GONE)`.
2. Raise `PermissionDenied` unless `user.is_admin and user.organization_id == event.organization_id`.
3. Refuse with "This league isn't published." unless the status is `published`, and with "{team} is already withdrawn." if `withdrawn_at` is set.
4. Set `withdrawn_at = now`.
5. For each remaining match, delete its games and set `forfeited_by=team`, `winner=opponent`, `status=final` and `last_edited_by=user`.

- [ ] **Step 1: Write the failing tests** in `tests/test_team_edits.py`. Use the `league` fixture style from `tests/test_score_edits.py`: `generate_event` on a published best-of-3 event with 4 teams, `TODAY = date(2027, 3, 9)` and `NOW = timezone.make_aware(datetime(2027, 3, 9, 20))`.

```python
def test_withdraw_forfeits_remaining():
    n_remaining = remaining_games(kings); n = withdraw_team(event, kings.pk, admin, NOW)
    assert n == n_remaining > 0; kings.refresh_from_db(); assert kings.withdrawn_at == NOW
    for m in kings' matches: assert m.status == "final" and m.forfeited_by_id == kings.pk and m.winner_id == opponent and m.last_edited_by == admin and not m.games.exists()
def test_played_results_stand():  # a final match Kings won 11-5 before withdrawal keeps winner, games, last_edited_by
def test_cancelled_week_untouched():  # Review Focus 2: Week 4 cancelled → its Kings match stays scheduled
def test_cancelled_and_void_matches_untouched():
def test_refused_for_player(): pytest.raises(PermissionDenied)
def test_refused_other_org_admin(): pytest.raises(PermissionDenied)
def test_refused_draft(): TeamEditRefused, str == "This league isn't published."
def test_refused_completed(): same message
def test_refused_twice(): second call → TeamEditRefused("Kings is already withdrawn."); forfeits unchanged
def test_team_gone(): team id from another event → TeamEditRefused(GONE)
def test_player_cannot_score_after():  # score_edits.can_score(player_user, forfeited_match, TODAY) is False
def test_takes_event_lock(monkeypatch):  # same approach as the lock test in tests/test_score_edits.py
```

- [ ] **Step 2: Run them and check they fail** (ImportError).
- [ ] **Step 3: Implement** `league/team_edits.py`.
- [ ] **Step 4: Run the full suite.** Expected: all PASS.
- [ ] **Step 5: Commit** `feat(league): withdraw a team behind the event lock`

---

### Task 3: Standings tab (event and share link)

**Files:**
- Create:
  - `league/standings_views.py`
  - `templates/league/event/standings.html`
  - `templates/league/event/_standings_body.html`
  - `templates/league/event/_filters.html`
- Modify:
  - `league/event_views.py`: remove `event_standings`, `event_teams`, `share_standings` and `share_teams`, which move to `standings_views`. Keep the helpers.
  - `league/urls.py`: point the four routes at `standings_views`.
  - `templates/league/event/_schedule_body.html`: use `_filters.html`.
- Test: `tests/test_standings_page.py` (new). Update `tests/test_event_schedule.py::test_stub_tabs` and `tests/test_share_pages.py::test_share_stubs` so that, for now, only Teams is "Coming soon". Task 4 removes them.

**Interfaces:**
- Consumes: `standings`, `has_scores` (Task 1). From `league.event_views`: `member_event`, `draft_guard`, `shared_event`, `_noindex`, `_render`, `_frame`, `_my_team_ids`, `render_coming_soon`. From `league.filters`: `read_filters`, `filter_options`.
- Produces:
  - `standings_views.render_standings(request, event, *, token=None)`
  - Views `event_standings(request, pk)` and `share_standings(request, token)`, with the URL names unchanged.
  - `_filters.html` takes `url`, `divisions`, `flights`, `division`, `flight` and an optional `week`. It renders the Division/Flight form currently in `_schedule_body.html`, with `hx-get="{{ url }}" hx-target="#event-body"`.

**Context** for `standings.html` (extends `base_template`, `#event-body` wraps `_standings_body.html`):
- `**_frame(request, event, "standings", token)`
- `tables`, `empty` (`not has_scores(...)`), `divisions`, `flights`, `division`, `flight`
- `url`: `event_standings` or `share_standings`

**Layout:**
- One `card` per table. The heading copy is in Global Constraints.
- Columns: `# Team GP W L Pct PF PA Diff`. Pct, PF and PA are `hidden md:table-cell`.
- The "You" pill sits next to the name. Withdrawn rows get `text-muted-foreground` and the Withdrawn badge.

- [ ] **Step 1: Write the failing tests** in `tests/test_standings_page.py`. The fixture is a published league with two flights and one scored match in Week 1.

```python
def test_admin_sees_tables(client): 200, both flight names, "after Week 1", 'aria-current="page"' on the Standings tab link
def test_player_sees_you(client): player on Dinkers → "You" in Dinkers' row
def test_share_page(client): /s/<token>/standings/ → 200, noindex, no "You", base_public (no app nav)
def test_empty_state(client): no scores → "Standings appear after the first score is entered."
def test_flight_without_scores_shows_zeros(): second flight → its teams listed and "No scores yet"
def test_filter_flight(client): ?flight=<id> → only that flight's heading
def test_junk_filters(client): ?flight=abc and ?division=nope → 200, both flights  # Review Focus 5
def test_htmx_partial(client): HX-Request → no "<html", Vary has HX-Request; history restore → full page
def test_draft_guard(client): draft → admin 302 to preview, player 404
def test_other_org_404(client):
def test_tonight_button_plain(client): the Tonight link on the standings page has no hx-target
def test_phone_columns_hidden(client): the Pct/PF/PA <th> carry "hidden md:table-cell"
```

- [ ] **Step 2: Run them and check they fail.**
- [ ] **Step 3: Implement** the views, templates, URL changes and the `_filters.html` extraction. The Schedule tab tests must keep passing unchanged.
- [ ] **Step 4: Run the full suite, then `tailwind build`.** Expected: all PASS.
- [ ] **Step 5: Commit** `feat(league): Standings tab for the event page and share link`

---

### Task 4: Teams tab and withdraw view

**Files:**
- Create:
  - `league/teams_page.py`
  - `templates/league/event/teams.html`
  - `templates/league/event/_teams_body.html`
- Modify:
  - `league/standings_views.py`: add `render_teams`, `event_teams`, `share_teams` and `team_withdraw`.
  - `league/urls.py`: add `path("events/<int:pk>/teams/<int:team_pk>/withdraw/", standings_views.team_withdraw, name="team_withdraw")`.
  - `templates/components/status_badge.html`: `invited` gets the amber style, like `draft`; `active` gets the teal style, like `published`. Anything else stays grey.
  - Delete `render_coming_soon` and `templates/league/event/coming_soon.html` once unused. Remove the "Coming soon" tests updated in Task 3.
- Test: `tests/test_teams_page.py` (new)

**Interfaces:**
- Consumes: `standings`, `team_results`, `Result` (Task 1); `withdraw_team`, `remaining_games`, `TeamEditRefused` (Task 2); `_filters.html` (Task 3).
- Produces, in `league/teams_page.py`:

```python
@dataclass(frozen=True)
class PlayerLine: name: str; account: str          # "active" | "invited" | "not_invited"

@dataclass(frozen=True)
class TeamCard:
    team_id: int; name: str; withdrawn: bool; record: str   # "3–1"
    players: tuple[PlayerLine, ...]; results: tuple[Result, ...]

@dataclass(frozen=True)
class FlightTeams: flight_id: int; flight_name: str; level: str; teams: tuple[TeamCard, ...]

def account_status(player, open_invite: bool) -> str
def teams_page(event, division: str, flight: int | None, today: date, now: datetime) -> list[FlightTeams]
```

**Rules for `teams_page`:**
- **Order:** active teams A–Z, then withdrawn teams A–Z.
- **Record:** W–L from the matching `standings` row.
- **Account status:** "active" when `player.user_id`, "invited" when `open_invite` is true, otherwise "not_invited". An open invite is an `Invite` with `player=player`, `accepted_at=None` and `expires_at > now`. Load all invites in one query.

**`team_withdraw` view:**
1. Load the event with `member_event` and pass it through `draft_guard`. Then `get_object_or_404(Team, pk=team_pk, flight__division__event=event)`.
2. **Without `confirm=1`:** re-render the Teams page with `confirm_team=team` and `confirm_remaining=remaining_games(team)`. The alert box appears above that team's card, and its form keeps the `division`/`flight` hidden fields.
3. **With `confirm=1`:** call `withdraw_team(event, team.pk, request.user, timezone.now())`, add the success toast, and redirect to `event_teams` with the `division`/`flight` query from POST.
4. **On `TeamEditRefused`:** `messages.error(str(exc))` and the same redirect.

**Showing the buttons:**
- Edit links to `{% url 'event_setup_step' event.pk 'teams' %}`.
- Withdraw is a POST form.
- Both show only when `is_admin` and the team is active. Withdraw also needs `event.status == "published"`.
- On the share page there are no buttons and no badges.

- [ ] **Step 1: Write the failing tests** in `tests/test_teams_page.py`.

```python
def test_account_status(): user set → "active"; open invite → "invited"; expired or accepted invite → "not_invited"
def test_admin_sees_badges_and_actions(client): "Active"/"Invited"/"Not invited", "Edit" href to setup teams step, Withdraw form action /teams/<id>/withdraw/
def test_player_sees_no_badges_or_actions(client):
def test_share_page_plain(client): 200, noindex, no badges, no forms
def test_record_and_results(client): "1–0", "Wk1", "11–7, 11–9", "vs Smashers"; a forfeit result shows "F"; team with none → "No results yet."
def test_team_without_players(client): "No players named"  # Review Focus 1
def test_withdraw_confirm_box(client): POST without confirm → 200, role="alert", exact confirm text with the remaining count; nothing changed
def test_withdraw_confirm_copy_zero_and_one(): 0 → "They have no games left to play."; 1 → "1 remaining game becomes a forfeit win for their opponents."
def test_withdraw_confirmed(client): POST confirm=1 → 302 to /teams/ with filters kept; toast "Kings withdrawn · N games forfeited"; Kings greyed with "Withdrawn" and no actions
def test_withdraw_twice(client): second POST → toast "Kings is already withdrawn."; forfeit count unchanged  # Review Focus 4
def test_withdraw_player_403(client):
def test_withdraw_other_event_404(client): team from another event (and another org) → 404, nothing changed  # Review Focus 3
def test_withdraw_get_405(client):
def test_withdrawn_shows_on_standings_and_schedule(client): after withdraw, Standings row has "Withdrawn" and is last; schedule card shows "Withdrawn"
```

**Copy for one game:** "Their 1 remaining game becomes a forfeit win for their opponents." This is the singular form of the Global Constraints copy, and the test pins it.

- [ ] **Step 2: Run them and check they fail.**
- [ ] **Step 3: Implement** the Interfaces and rules above.
- [ ] **Step 4: Run the full suite, then `tailwind build`.** Expected: all PASS.
- [ ] **Step 5: Commit** `feat(league): Teams tab with account badges, results and withdraw`

---

### Task 5: The player's Standings tab

**Files:**
- Create: `templates/league/my_standings.html`
- Modify:
  - `league/standings_views.py`: add `my_standings`.
  - `league/urls.py`: add `path("me/standings/", standings_views.my_standings, name="my_standings")`.
- Test: `tests/test_my_standings.py` (new)

**Interfaces:**
- Consumes: `accounts.roles.player_for`.
- Produces: `my_standings(request)` (`@login_required`).

**`my_standings` behavior:**
- **Which events:** the player's teams in events of `request.user.organization` with status `published` or `completed`, grouped by event (ordered by event name).
- **One event:** redirect to `event_standings`. Add `?flight=<id>` when the player has exactly one team in it.
- **Several events:** render a list. Each item shows the event name and the player's flight names (", "-joined) and links to that event's standings.
- **None, or `player_for` returns None:** `components/empty_state.html` with icon `chart-column` and "You're not on any teams yet."

- [ ] **Step 1: Write the failing tests.**

```python
def test_none(client): player with no teams → 200, "You're not on any teams yet."
def test_admin_without_player(client): → empty state
def test_one_event_one_team(client): 302 to /events/<id>/standings/?flight=<fid>
def test_one_event_two_teams(client): 302 to /events/<id>/standings/ (no flight)
def test_several_events_list(client): 200, both event names, links to each standings page
def test_draft_events_excluded(client): team only in a draft event → empty state
def test_nav_shows_standings_tab(client): a player's page now has a link to /me/standings/ in the bottom tabs
def test_login_required(client): anonymous → redirect to /login/
```

- [ ] **Step 2: Run them and check they fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the full suite.** Expected: all PASS. Check `tests/test_nav.py` and `tests/test_layouts.py` still pass. They use `tests.future_urls`, which already stands in `my_standings`.
- [ ] **Step 5: Commit** `feat(league): player Standings tab`

---

### Task 6: Walk-through, docs, and the phone check

**Files:**
- Test: `tests/test_standings_flow.py` (new)
- Modify:
  - `README.md`: in "Event page and share link", drop "(Standings and Teams are "Coming soon" for now)". After "Enter scores", add a "Standings and teams" section covering:
    - the order rules;
    - forfeits count as wins without points;
    - withdrawal forfeits count when their night arrives;
    - withdraw and its confirm;
    - no undo: fix a mistake in the Django admin by clearing `withdrawn_at`, then clearing those forfeits on the score sheet;
    - the player Standings tab.
  - `Pickleball League Manager — PRD, ERD & Scheduling Spec.md` §9: tick P6 and P7.

- [ ] **Step 1: Write the walk-through** `test_standings_walkthrough`. Use the `debug_on` fixture from `tests/test_score_flow.py`.
  - Run `call_command("seed_demo", "--tonight")`.
  - **Admin:**
    - Before any score, Standings shows "Standings appear after the first score is entered."
    - Save two Week 2 scores through the score URLs, the same way as `test_score_flow`.
    - Standings now shows "after Week 2", with the winners ranked first in their flights.
  - **Withdraw:**
    - On the Teams tab, withdraw a team in a flight with a Week 3 match. The confirm text has the right count, then confirm.
    - The toast appears.
    - On Standings the team is last with "Withdrawn". Its Week 2 forfeit opponent has W+1 and unchanged PF. Its Week 3 opponent's GP is unchanged.
    - The Week 3 schedule card shows the forfeit.
  - **Player:** log in as `player@example.com`. `/me/standings/` gives a 200 list (the demo player is in one event, two flights), or a redirect. Assert whichever the seed produces, then follow it: the page shows "You".
  - **Share:** `/s/<token>/standings/` and `/teams/` give 200 with no badges.
- [ ] **Step 2: Run it.** Expected: PASS. Fix anything it exposes in the owning code.
- [ ] **Step 3: Update** the README and the PRD ticks.
- [ ] **Step 4: Run the full suite.** Expected: all PASS.
- [ ] **Step 5: Browser check at 390×844.**
  - Run `seed_demo --reset --tonight` and score a few Week 2 matches as the admin, then `tailwind runserver`.
  - With the Playwright tools, open Standings, Teams (expand a Results list) and the player's `/me/standings/`.
  - On each page, check `document.documentElement.scrollWidth <= window.innerWidth`.
  - Run the withdraw confirm on a phone.
  - Take screenshots and look at them. Record the results in the task report.
- [ ] **Step 6: Commit** `feat(league): standings and teams walk-through and docs`
