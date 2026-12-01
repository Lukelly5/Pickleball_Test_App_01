# Schedule "Next up" Card Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Show a logged-in player's next game in this league as a card at the top of the event Schedule tab.

**Architecture:** Reuse My Games' "next up" query (renamed `next_up_for`) by passing it only the player's teams in this event. Move the card markup into a shared partial used by My Games and the schedule body. The card renders inside `_schedule_body.html`, so HTMX week/filter swaps re-render it (same content every week).

**Tech Stack:** Django templates, HTMX, Tailwind, pytest-django.

**Spec:** `docs/superpowers/specs/2026-12-01-schedule-next-up-card-design.md`

## Global Constraints

- Run Python/pytest through the project `.venv` (`.venv/Scripts/python -m pytest`).
- Never shown on share-link pages (`token is not None`).
- Button copy: "View schedule" on My Games (unchanged), "Go to week" on the Schedule tab.
- Selection rules for the next game are exactly today's `_next_up` rules; do not change them.

## Review Focus

- Player on teams in two leagues: the Schedule tab card must show this league's game, not an earlier one in the other league. (Task 2 test.)
- Admin with no team viewing the schedule: no card, no error. (Task 2 test.)
- Season finished / all games played: no card and no empty-state box on the Schedule tab (My Games keeps its "No games scheduled." empty state). (Task 2 test.)
- HTMX partial swap (week pill click with `HX-Request`): card still present in the partial. (Task 2 test.)
- Player whose only team in the event is withdrawn: no card. Covered by `next_up_for` ignoring withdrawn teams; no new test.

---

### Task 1: Public `next_up_for` and shared card partial

**Files:**
- Modify: `league/my_games.py` (rename `_next_up` → `next_up_for`, update caller at line ~118)
- Modify: `tests/test_bracket_labels.py` (import and call at ~line 10, ~87)
- Create: `templates/league/_next_up_card.html`
- Modify: `templates/league/my_games.html` (replace the `<section class="card mb-6 …">…</section>` block with the include)

**Interfaces:**
- Produces: `next_up_for(teams: list[Team], today: date) -> NextUp | None` in `league/my_games.py`.
- Produces: partial `league/_next_up_card.html`, context `next_up` (a `NextUp`) and `button_label` (str). Markup is the existing My Games `<section>` with `data-next-up` added to the `<section>` and the button text replaced by `{{ button_label }}`.

- [ ] **Step 1:** Rename the function and update both call sites; create the partial; in `my_games.html` replace the section with `{% include "league/_next_up_card.html" with next_up=next_up button_label="View schedule" only %}`.
- [ ] **Step 2:** Run `.venv/Scripts/python -m pytest tests/test_my_games.py tests/test_bracket_labels.py -q`. Expected: all pass (pure refactor; existing tests pin the My Games card).
- [ ] **Step 3:** Commit: `refactor(my-games): public next_up_for and shared next-up card partial`.

### Task 2: Next-up card on the Schedule tab

**Files:**
- Modify: `league/event_views.py` (`render_schedule`)
- Modify: `templates/league/event/_schedule_body.html` (top of file)
- Test: `tests/test_event_schedule.py`

**Interfaces:**
- Consumes: `next_up_for`, `league/_next_up_card.html` from Task 1; existing `_my_team_ids(request, event, token)`.
- Produces: context key `next_up` (`NextUp | None`) on the schedule page and partial.

- [ ] **Step 1: Write the failing tests** in `tests/test_event_schedule.py`, using the existing `league` fixture (week 2 dated today) and `player_user`:

```python
def _next_up_html(html):
    return html.split("data-next-up", 1)[1].split("</section>", 1)[0] if "data-next-up" in html else ""

def test_player_sees_next_up_card(client, league):
    client.force_login(player_user(league))
    html = client.get(url(league)).content.decode()
    card = _next_up_html(html)
    m = Match.objects.filter(week__event=league, week__number=2).filter(
        Q(team_a__name="Dinkers") | Q(team_b__name="Dinkers")).order_by("round_no", "court_no").first()
    opp = m.team_b if m.team_a.name == "Dinkers" else m.team_a
    assert f"vs {opp.name}" in card and "Tonight" in card
    assert f"Round {m.round_no} · Court {m.court_no}" in card
    assert "Go to week" in card
    assert html.index("data-next-up") < html.index('aria-label="Weeks"')

def test_next_up_on_other_weeks_and_htmx(client, league):
    client.force_login(player_user(league))
    html = client.get(url(league, query="?week=4"), HTTP_HX_REQUEST="true").content.decode()
    assert "Week 2" in _next_up_html(html)

def test_no_next_up_for_admin_without_team(client, league):
    assert "data-next-up" not in client.get(url(league)).content.decode()

def test_no_next_up_on_share_link(client, league):
    league.ensure_share_token()
    client.logout()
    assert "data-next-up" not in client.get(f"/s/{league.share_token}/schedule/").content.decode()

def test_no_next_up_when_season_done(client, league):
    Week.objects.filter(event=league).update(date=timezone.localdate() - timedelta(days=30))
    client.force_login(player_user(league))
    assert "data-next-up" not in client.get(url(league)).content.decode()

def test_next_up_scoped_to_this_league(client, league):
    # Same player is also on a team in a second league whose game is earlier (today, round 1).
    # Card on league's page must show league's game, not the other league's.
    ...  # build `other` with make_event/add_flight/add_team in league.organization, add the
         # Dinkers player via TeamMember, generate_event, publish, date its week 1 yesterday+1 = today;
         # assert the card's text contains league.flight name and not the other flight's name.
```

Adjust the Week/Match lookups to the model's actual field names (`Week.event` / `week__event`) if they differ. Add imports (`Q`) as needed. If the spec's `ensure_share_token` name differs, use the one in `league/models.py`.

- [ ] **Step 2:** Run `.venv/Scripts/python -m pytest tests/test_event_schedule.py -q -k next_up`. Expected: FAIL (no `data-next-up`).
- [ ] **Step 3: Implement.** In `render_schedule`: when `token is None`, `next_up = next_up_for(list(Team.objects.filter(pk__in=my_team_ids)), today)` (compute `my_team_ids` once and reuse it for `build_page`); else `None`. Add `"next_up": next_up` to context. At the top of `_schedule_body.html`: `{% if next_up %}{% include "league/_next_up_card.html" with next_up=next_up button_label="Go to week" only %}{% endif %}`.
- [ ] **Step 4:** Run `.venv/Scripts/python -m pytest -q`. Expected: full suite passes.
- [ ] **Step 5:** Commit: `feat(schedule): next-up card for players at top of Schedule tab`.
