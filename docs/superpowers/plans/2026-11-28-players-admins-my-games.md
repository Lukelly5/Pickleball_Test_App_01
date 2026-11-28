# Slice 7: Players, Admins, My Games and the published setup lock — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build P9 Players, P10 Admins and the full P11 My Games, and lock a published league's setup down to renames and player swaps (completed leagues fully read-only).

**Architecture:** The setup lock grows from one switch ("scores entered") to a mode (`open` / `published` / `completed`) checked inside the existing `editing()` row lock, with each write naming its kind of change. People logic (badge status, invites, admin add/remove) lives in a new `accounts/people.py` that both P7 and P9 import; P9 and P10 are server-rendered Django + HTMX views in `accounts/`. My Games gets a small page builder in `league/my_games.py` that reuses `league/standings.py` for records.

**Tech Stack:** Django 6.1, HTMX, Tailwind v4 + Basecoat (via `django-tailwind-cli`), pytest + pytest-django. Run everything through the project venv: `.venv/Scripts/python -m pytest`.

**Spec:** `docs/superpowers/specs/2026-11-28-players-admins-my-games-design.md`

## Global Constraints

- Tests: `.venv/Scripts/python -m pytest -q`; the suite is green at 1114 tests before Task 1 and must be green after every task. When a change in behavior breaks an older test, update that test to the new rule in the same task, never delete coverage.
- Every setup write goes through `league.setup.editing()` (the Event row lock). Every admin-removal decision locks the org's admin `User` rows with `select_for_update()` inside `transaction.atomic()`. (On SQLite these locks are no-ops; that is accepted, as for A13.)
- Catch `RestrictedError`, not `ProtectedError` (Match team FKs and `TeamMember.player` are `RESTRICT`).
- Every new view is `@admin_required` (from `accounts.permissions`) except `/me/`, which is `@login_required`. Objects are fetched scoped to `request.user.organization`; a wrong-org id is a 404.
- Link-returning and state-changing actions are POST with CSRF.
- Invites go out **only** when Send invite is pressed. Publishing creates no invites.
- `INVITE_TTL` stays 7 days (`league/models.py`).
- Exact copy (use verbatim):
  - Published lock: `This league is published, so its setup is locked. You can still rename the event and teams, change who is on a team, and choose who enters scores.`
  - Completed lock: `This league is completed, so its setup is read-only.`
  - Withdraw hint: `To drop a team, use Withdraw on the Teams tab.` (link to `event_teams`)
  - Invite email subject: `You're invited to <organization name> on Stryde`
  - Send flash: `Invite sent to <email>.`
  - No-email hint: `Add an email first`
  - Active email hint: `This is their login email.`
  - Duplicate email: `<Name> already uses that email.`
  - Other org: `That email belongs to an account in another organization.`
  - Players empty: `No players yet. Players are added when you create teams, or here.`
  - Admin promoted: `<email> is now an admin.` · already: `<email> is already an admin.`
  - Remove confirm: `Remove <name> as an admin? They keep their account.`
  - Last admin (tooltip and error): `You can't remove the last admin.`
  - Self-removal flash: `You're no longer an admin.`
  - My Games: `No games scheduled.` · empty `You're not on any teams yet.` · `Tonight` · date format `D j M` (e.g. `Wed 3 Dec`)
- Badge labels: `active` → `Active`, `invited` → `Invited`, `not_invited` → `Not invited` (existing `components/status_badge.html` already colors these values).
- The preview page's own Regenerate (`event_preview_regenerate`) is **not** changed in this slice; only setup's Generate is locked.

## Review Focus

1. **A published-league team save that creates instead of edits** (a POST with no `team` id or a `team` id from another flight) must be refused as a structure change, not create a team — Task 2 test `test_published_new_team_refused`.
2. **Unlinked Player whose email matches a login with different letter case** (`Dana@X.com` vs `dana@x.com`) must show Active and get linked, not offer a dead invite — Task 3 test `test_status_active_by_email_any_case`.
3. **Two admins removing each other** — the second removal must be refused because the count is taken under the lock, not from a stale page — Task 6 test `test_remove_counts_under_lock` (sequential: remove A, then a POST to remove B from a page rendered before is refused).
4. **Next up across several teams and events**, including a match today that is already final and a cancelled week, must pick the earliest still-playable game — Task 7 test `test_next_up_skips_played_and_cancelled`.
5. **Editing a pending player's email to one another player already uses** must show the duplicate error and leave both players and the open invite untouched — Task 4 test `test_edit_duplicate_email_changes_nothing`.

---

### Task 1: Setup mode and change-kind lock

**Files:**
- Modify: `league/setup.py` (`SetupLocked`, `editing`, new `setup_mode`, message constants)
- Test: `tests/test_setup_lock.py` (new)

**Interfaces:**
- Produces:
  - `SetupMode = Literal["open", "published", "completed"]`
  - `setup_mode(event: Event) -> SetupMode` — `"completed"` if `status == COMPLETED`; `"published"` if `event.is_visible` or `event.has_scores()`; else `"open"`.
  - `PUBLISHED_LOCKED: str`, `COMPLETED_LOCKED: str`, `WITHDRAW_HINT: str` (exact copy from Global Constraints).
  - `editing(event: Event, change: Literal["structure", "team", "details"] = "structure")` — context manager as today; under the row lock it computes `setup_mode` on the re-read row and raises `SetupLocked(COMPLETED_LOCKED)` for any change on a completed event, `SetupLocked(PUBLISHED_LOCKED)` for `"structure"` on a published one. `"team"` = rename or roster edit of an existing team; `"details"` = event name and `player_score_entry`.
  - `SetupLocked()` default message becomes `PUBLISHED_LOCKED`.

- [ ] **Step 1: Write the failing tests** in `tests/test_setup_lock.py` (build events with `tests.factories.make_event`):
  - `test_mode_open_for_draft_without_scores` → `setup_mode(event) == "open"`.
  - `test_mode_published_when_visible` (status PUBLISHED, no scores) → `"published"`.
  - `test_mode_published_when_scored_draft` (draft with a `score()` on a match) → `"published"`.
  - `test_mode_completed` → `"completed"`.
  - `test_editing_matrix`: parametrize `(status, change, refused_with)` over draft/published/completed × structure/team/details; draft allows all; published refuses only `structure` with `PUBLISHED_LOCKED`; completed refuses all with `COMPLETED_LOCKED`. Assert with `pytest.raises(SetupLocked, match=re.escape(msg))`.

- [ ] **Step 2: Run** `.venv/Scripts/python -m pytest tests/test_setup_lock.py -q` — expect ImportError/FAIL.

- [ ] **Step 3: Implement** the interfaces above in `league/setup.py`. All existing `editing(event)` callers keep the default `"structure"`.

- [ ] **Step 4: Run** the new file, then the full suite. Expect existing failures only where a test relied on published-but-unscored setup writes succeeding (`tests/test_setup_published.py` and possibly others); leave those for Task 2 but list them in the commit message body. If anything else fails, fix it here.

  *Note:* if the full suite cannot be green at the end of this task because the views still call `editing()` with the default kind, fold Task 2 Step 3's view changes for `_persist_locked` and the existing-team save into this task so the suite is green before committing.

- [ ] **Step 5: Commit** `feat(league): setup mode with published and completed locks`.

---

### Task 2: Wizard views and templates follow the mode

**Files:**
- Modify: `league/setup_views.py`, `templates/league/setup/_frame.html`, `templates/league/setup/_team_list.html`, `templates/league/setup/flights.html` (published-removal copy), any setup template that reads `published`
- Rewrite: `tests/test_setup_published.py` (old "published mode" behavior is replaced)
- Test: `tests/test_setup_published.py`

**Interfaces:**
- Consumes: Task 1 (`setup_mode`, `editing(change=...)`, message constants).
- Produces: `frame_context(...)` passes `mode: SetupMode` and `locked: bool` (`mode != "open"`); templates show one banner chosen by `mode`.

- [ ] **Step 1: Rewrite `tests/test_setup_published.py`** keeping its `setup` fixture and `publish()`/`save_team()` helpers; add `complete(event)`. Tests (replace the old ones whose behavior changes; keep `test_draft_team_delete_is_one_click`, `test_junk_delete_param_is_ignored`):
  - `test_published_banner_on_every_step` — for each of `basics, scoring, flights, teams, games`: draft page lacks `PUBLISHED_LOCKED`; published page contains it; completed page contains `COMPLETED_LOCKED` and not `PUBLISHED_LOCKED`.
  - `test_published_rename_keeps_games` — snapshot `list(Match.objects.values_list("pk","team_a","team_b","week","round_no","court_no"))`; rename team A → 302, name saved, snapshot equal, `schedule_stale` False.
  - `test_published_swap_keeps_games_and_not_stale` — swap player2 to a new player → 302, membership changed, snapshot equal, `schedule_stale` False.
  - `test_published_swap_keeps_roster_rule` — submit only player1 → no change, error shown (team must have two players or none).
  - `test_published_new_team_refused` — POST `save_team` with no `team` id → no new Team, response contains `PUBLISHED_LOCKED`.
  - `test_published_delete_refused` — POST to `event_team_delete` (with and without `confirm=1`) → team still exists, Matches unchanged, flash contains `PUBLISHED_LOCKED`.
  - `test_published_teams_page_has_no_add_or_delete` — teams step HTML has no `+ Add team` and no `event_team_delete` URL; has an Edit link per active team; contains `WITHDRAW_HINT` and the `event_teams` URL.
  - `test_published_withdrawn_team_not_editable` — withdraw team A via `league.team_edits.withdraw_team`; teams step shows A without an Edit link; a `save_team` POST for A changes nothing.
  - `test_published_basics_only_name` — POST basics with a new name and new courts → name saved, courts unchanged.
  - `test_published_scoring_only_score_entry` — POST scoring flipping `player_score_entry` and changing `points_to_win` → only the toggle changes.
  - `test_published_flights_and_games_refused` — flights POST changing cells and `event_generate` POST change nothing (flight set and Match snapshot equal).
  - `test_completed_refuses_everything` — on a completed event, basics name change, scoring toggle, team rename and swap all leave the DB unchanged and show `COMPLETED_LOCKED`.
  - `test_navigation_never_blocked` — on published and completed events, POST `nav=next` from each step redirects (302) to the next step.
  - `test_draft_unchanged` — on a draft: rename, new team, delete all still work, and a player swap still marks stale (current behavior).

- [ ] **Step 2: Run** `.venv/Scripts/python -m pytest tests/test_setup_published.py -q` — expect FAIL.

- [ ] **Step 3: Implement** in `league/setup_views.py`:
  - Every `locked = event.has_scores()` / `bool(event and event.has_scores())` becomes `setup_mode(event) != "open"` (draft/new event → open).
  - `_persist_locked` takes the lock via `editing(event, change="details")` instead of its own `select_for_update`, and catches/propagates `SetupLocked` so completed events show the message.
  - `teams_step`: saving an **existing** active team of this flight uses `editing(event, change="team")`; when the mode isn't `open`, skip `mark_stale` and `refresh_grids` (team counts don't change). A save without a valid existing team id uses the default kind. A team with `withdrawn_at` set is treated as not editable when locked (refuse with `PUBLISHED_LOCKED`/`COMPLETED_LOCKED` as fits the mode).
  - `event_team_delete`: drop the `published`/`confirm` branch; `editing(event)` refuses on published/completed. Remove `deleting_team` from the teams context and template.
  - `flights_step`: remove the "Its games will also disappear from the published schedule." copy (locked form now).
  - `frame_context`: replace the `published` flag with `mode`.
  - Templates: `_frame.html` shows exactly one lock banner (`PUBLISHED_LOCKED` or `COMPLETED_LOCKED`, passed in context rather than duplicated text) and drops the old "Scores have been entered…" and old published banners. `_team_list.html`: `+ Add team` and Delete only when `mode == "open"`; Edit when `mode != "completed"` and the team isn't withdrawn; withdrawn teams rendered muted; when `mode != "open"`, a line with `WITHDRAW_HINT` linking to `{% url 'event_teams' event.pk %}`.

- [ ] **Step 4: Run** the full suite. Fix older tests that asserted the old banners, the old published delete-confirm, or "published generate" copy (`grep -rn "Scores have been entered\|Players have already seen\|published schedule" tests/`) so they assert the new rule. The preview page's own regenerate copy stays.

- [ ] **Step 5: Commit** `feat(league): published leagues allow only renames and swaps; completed is read-only`.

---

### Task 3: People module — badge status, invites and email

**Files:**
- Create: `accounts/people.py`, `templates/registration/invite_email.txt`
- Modify: `accounts/invites.py` (add issuing/sending), `league/teams_page.py` (use shared status), `config/settings.py` (email), `templates/league/event/settings.html` + new `templates/components/copy_field.html` (extract the copy button)
- Test: `tests/test_people.py` (new); update `tests/test_teams_page.py` if it imports `account_status`

**Interfaces:**
- Produces, in `accounts/invites.py`:
  - `open_invite(org_id: int, email: str, role: str | None = None) -> Invite | None` — newest unaccepted, unexpired invite for the org and email (`iexact`); `role=None` means either role.
  - `issue_invite(org, email: str, role: str, *, player: Player | None = None, by: User | None = None) -> Invite` — in one transaction sets `expires_at=now` on every open invite for that org+email (both roles), then creates a fresh one.
  - `invite_url(request, invite: Invite) -> str` — `request.build_absolute_uri(reverse("invite_accept", args=[invite.token]))`.
  - `send_invite(request, invite: Invite) -> None` — `send_mail` with subject from Global Constraints, body rendered from `registration/invite_email.txt` (who invited them — `invite.created_by` email or the org name — the link, and "This link expires in 7 days."), `from_email=None` (uses `DEFAULT_FROM_EMAIL`).
  - `reset_url(request, user: User) -> str` — absolute `password_reset_confirm` URL from `urlsafe_base64_encode(force_bytes(user.pk))` and `default_token_generator.make_token(user)`.
- Produces, in `accounts/people.py`:
  - `AccountStatus = Literal["active", "invited", "not_invited"]`; `STATUS_LABELS: dict[AccountStatus, str]`.
  - `account_statuses(players: Iterable[Player], now: datetime) -> dict[int, AccountStatus]` — Active if `player.user_id` or a `User` in the player's org has the player's email (`iexact`, non-blank); else Invited if `open_invite` exists for the org+email (either role) **or** an open invite is tied to the Player record; else Not invited. Bulk: at most a fixed number of queries regardless of player count.
  - `link_matching_users(players: Iterable[Player]) -> None` — for each unlinked player with an email, link the same-org `User` with that email (`iexact`) if that user has no Player linked yet.
  - `email_in_other_org(org, email: str) -> bool` — a `User` with that email (`iexact`) whose `organization_id` differs (including `None`).
  - `invite_player(request, player: Player, by: User, *, send: bool) -> Invite` — requires `player.email`. If `send`: re-issue the open **admin** invite for that email if one exists (role admin, `player=player`), else `issue_invite(... role=PLAYER, player=player)`; then `send_invite`. If not `send` (copy): return `open_invite(org, email)` of either role if one exists, else `issue_invite(... PLAYER ...)` without email.
- Settings: `EMAIL_BACKEND = os.environ.get("EMAIL_BACKEND", "django.core.mail.backends.console.EmailBackend")`, `DEFAULT_FROM_EMAIL = os.environ.get("DEFAULT_FROM_EMAIL", "Stryde <no-reply@stryde.local>")`. Document both in README's "Environment variables" section.
- `templates/components/copy_field.html` params: `id`, `value`, `label`; it's the read-only input + Copy button now inline in `league/event/settings.html` (keep its clipboard fallback). Settings uses the component.

- [ ] **Step 1: Write the failing tests** in `tests/test_people.py`:
  - `test_issue_expires_previous_both_roles` — open admin and player invites for an email → `issue_invite` leaves exactly one open (the new one).
  - `test_issue_is_case_insensitive` — open invite for `Sam@x.com`; issuing for `sam@x.com` expires it.
  - `test_send_invite_one_mail_with_link` — `mail.outbox` has 1 message, subject `You're invited to Waco Regional on Stryde`, body contains `invite_url(...)` and `7 days`.
  - `test_status_active_linked`, `test_status_active_by_email_any_case` (User `dana@x.com`, Player `Dana@X.com` unlinked → `active`), `test_status_invited_by_admin_invite_email`, `test_status_not_invited`, `test_status_ignores_expired_and_accepted`, `test_status_other_org_user_not_active`.
  - `test_link_matching_users_links_once` — links the matching user; a second player with the same user's email in another org is not linked; a user already linked isn't relinked.
  - `test_invite_player_send_reuses_admin_invite` — open admin invite for the player's email → `invite_player(send=True)` returns role `admin`, previous token expired, one mail.
  - `test_invite_player_copy_reuses_open` and `test_invite_player_copy_creates_without_mail` (`mail.outbox` empty).
  - `test_reset_url_sets_password` — GET the reset URL (follow the redirect Django does to the `set-password` URL), POST new passwords, then `client.login` works.
  - `test_email_in_other_org`.
  - `test_teams_tab_and_status_agree` — a P7 page render for an email-matched unlinked player shows the Active badge.
  Use `request = RequestFactory().get("/")` where a request is needed.

- [ ] **Step 2: Run** `.venv/Scripts/python -m pytest tests/test_people.py -q` — expect FAIL.

- [ ] **Step 3: Implement** the interfaces; switch `league/teams_page.py` to `account_statuses` and delete its private `account_status`; extract `copy_field.html`.

- [ ] **Step 4: Run** the full suite — PASS.

- [ ] **Step 5: Commit** `feat(accounts): shared account status, invite issuing and console email`.

---

### Task 4: P9 Players — list, search, add and edit

**Files:**
- Create: `accounts/players_views.py`, `accounts/people_forms.py`, `templates/accounts/players/list.html`, `templates/accounts/players/_rows.html`, `templates/accounts/players/_form.html`
- Modify: `accounts/urls.py`
- Test: `tests/test_players_page.py` (new); update nav tests that expect `Players` hidden

**Interfaces:**
- Consumes: Task 3 (`account_statuses`, `STATUS_LABELS`, `link_matching_users`, `email_in_other_org`, `open_invite`).
- Produces: URL names `player_list` (`players/`), `player_create` (`players/new/`), `player_edit` (`players/<int:pk>/edit/`). `PlayerForm(data=None, *, org, instance=None)` with fields `name` (required, max 120) and `email` (optional); email disabled when `instance.user_id` is set.

- [ ] **Step 1: Write the failing tests** in `tests/test_players_page.py`:
  - `test_admin_only` — player user → 403; anonymous → login redirect.
  - `test_lists_org_players_sorted` — names in case-insensitive order; another org's player absent.
  - `test_search_name_or_email` — `?q=ann` matches name `Joanne` and email `ann@…`, not others; `HX-Request` returns only the rows fragment (no `<html`).
  - `test_teams_column` — "Team · Event", newest event first; withdrawn team and completed-event team carry a muted marker (e.g. `data-muted`).
  - `test_badges` — Active / Invited / Not invited labels per Task 3 rules; viewing the list links an email-matched unlinked player (`player.refresh_from_db().user_id` set).
  - `test_empty_state` — copy from Global Constraints and an Add player button.
  - `test_add_player` — POST name+email → created in admin's org; duplicate email → `<Name> already uses that email.` and no new row; email of another org's user → other-org error; blank email allowed.
  - `test_edit_player_name` and `test_edit_active_email_locked` — posting a new email for a linked player leaves email unchanged; page shows `This is their login email.`
  - `test_edit_pending_email_expires_invite` — open player invite for old email → after edit, `open_invite(org, old)` is `None`.
  - `test_edit_duplicate_email_changes_nothing` (Review Focus 5).
  - `test_edit_matching_same_org_user_links` — editing email to a same-org login's email links the player.
  - `test_wrong_org_edit_404`.
  - Nav: as admin, the top bar now shows `Players` linking to `/players/` (update any existing nav test that asserted it hidden).

- [ ] **Step 2: Run** — expect FAIL.

- [ ] **Step 3: Implement.** List: `Player.objects.filter(organization=…)`, search `Q(name__icontains=q) | Q(email__icontains=q)`, order `Lower("name")`, prefetch teams with flight/division/event. Live search: input with `hx-get` to `player_list`, `hx-trigger="input changed delay:250ms"`, `hx-target` the tbody, `hx-push-url="true"`. Add/Edit: on `HX-Request` render `_form.html` into a `<dialog>` (pattern of `templates/league/event/page.html`'s `#score-sheet`); without it render a full page with the same form. On success redirect to `player_list` (HTMX: `HX-Redirect`). Table → stacked cards below `md`, per the existing data-table pattern in `templates/league/event/_teams_body.html`/standings.

- [ ] **Step 4: Run** the full suite — PASS.

- [ ] **Step 5: Commit** `feat(accounts): Players directory with search, add and edit`.

---

### Task 5: P9 row actions — send invite, copy invite link, copy reset link

**Files:**
- Modify: `accounts/players_views.py`, `accounts/urls.py`, `templates/accounts/players/_rows.html`, `templates/accounts/players/list.html`
- Create: `templates/accounts/players/_link.html`
- Test: `tests/test_players_actions.py` (new)

**Interfaces:**
- Consumes: Task 3 (`invite_player`, `invite_url`, `reset_url`, `account_statuses`), Task 4 views.
- Produces: URL names `player_invite` (`players/<int:pk>/invite/`, POST), `player_invite_link` (`players/<int:pk>/invite-link/`, POST), `player_reset_link` (`players/<int:pk>/reset-link/`, POST). Each returns `_link.html` (the `copy_field` component with the URL) on `HX-Request`; otherwise renders the list page with that link panel above the table.

- [ ] **Step 1: Write the failing tests:**
  - `test_send_invite` — POST → one mail, flash `Invite sent to <email>.`, response contains the accept URL, badge now `Invited`.
  - `test_resend_replaces_link` — second send → first token expired, new token in response.
  - `test_copy_link_no_mail` — `mail.outbox` empty, response contains the URL, badge `Invited`; a second copy returns the same URL.
  - `test_no_email_player_refused` — row shows invite items disabled with `Add an email first`; POSTs to invite and invite-link → 400 (or redirect with error) and no Invite created.
  - `test_active_player_gets_reset_not_invite` — row has Copy reset link and no Send invite; POST invite → no Invite created; POST reset-link → response contains a `/reset/` URL; reset-link for a not-active player → no URL (refused).
  - `test_actions_require_post_and_org` — GET → 405; another org's player → 404; player user → 403.

- [ ] **Step 2: Run** — expect FAIL.

- [ ] **Step 3: Implement** the three views and the row menu (⋯) per spec §6: Send invite (label `Resend` when status is `invited`), Copy invite link, Copy reset link (Active only), Edit.

- [ ] **Step 4: Run** the full suite — PASS.

- [ ] **Step 5: Commit** `feat(accounts): invite, copy-link and reset-link actions on Players`.

---

### Task 6: P10 Admins

**Files:**
- Create: `accounts/admins_views.py`, `templates/accounts/admins/list.html`
- Modify: `accounts/people.py` (admin operations), `accounts/urls.py`
- Test: `tests/test_admins_page.py` (new)

**Interfaces:**
- Consumes: Task 3 (`issue_invite`, `send_invite`, `invite_url`, `email_in_other_org`, `open_invite`).
- Produces, in `accounts/people.py`:
  - `class PeopleError(Exception)` — message shown to the admin.
  - `add_admin(request, org, email: str, by: User) -> tuple[Literal["promoted", "already", "invited"], Invite | None]` — same-org `User` (iexact): already admin → `"already"`; else set `is_admin=True` → `"promoted"`. Other-org user → `PeopleError(other-org copy)`. Else `issue_invite(org, email, ADMIN, player=<same-org Player with that email or None>, by=by)` + `send_invite` → `"invited"`.
  - `remove_admin(org, user_id: int) -> User` — in `transaction.atomic()`, `select_for_update()` on the org's `is_admin=True` users; target not among them → 404 at the view; if they're the only one → `PeopleError("You can't remove the last admin.")`; else `is_admin=False` (leave `is_staff`/`is_superuser`).
  - `cancel_admin_invite(org, invite_id: int) -> None` — sets `expires_at=now` on an open admin invite of the org.
- URL names: `admin_list` (`admins/`), `admin_add` (`admins/add/`, POST), `admin_remove` (`admins/<int:user_pk>/remove/`, POST), `admin_invite_cancel` (`admins/invites/<int:pk>/cancel/`, POST).

- [ ] **Step 1: Write the failing tests:**
  - `test_lists_admins_and_open_admin_invites` — Active rows (name from Player when present, else email) and Invited rows with a copy field; another org's admins absent; expired/accepted invites absent.
  - `test_add_promotes_existing_player_user` — no Invite created, `is_admin` True, flash `<email> is now an admin.`; then that user sees both `My Events` and `My Games` in the nav.
  - `test_add_already_admin`, `test_add_other_org_refused` (nothing changes), `test_add_new_email_invites` (one mail, Invited row, invite has `player` set when a same-org Player has the email).
  - `test_remove_admin_keeps_account` — `is_admin` False, user still exists, `is_staff` unchanged.
  - `test_last_admin_disabled_and_refused` — button `disabled` with the tooltip copy; direct POST → flash `You can't remove the last admin.`, still admin.
  - `test_remove_counts_under_lock` (Review Focus 3) — two admins A and B; remove A as B; then POST remove B → refused.
  - `test_remove_self_redirects_home` — three admins; remove self → redirect to `home`, flash `You're no longer an admin.`
  - `test_cancel_invite` — invite no longer open; no confirm step.
  - `test_permissions_and_org` — 403 for players, 404 for other-org ids, 405 for GET on POST routes.

- [ ] **Step 2: Run** — expect FAIL.

- [ ] **Step 3: Implement.** Remove uses a confirm `<dialog>` with the copy from Global Constraints; the form posts to `admin_remove`.

- [ ] **Step 4: Run** the full suite — PASS.

- [ ] **Step 5: Commit** `feat(accounts): Admins page with add, remove and last-admin guard`.

---

### Task 7: P11 My Games

**Files:**
- Create: `league/my_games.py`
- Modify: `league/views.py` (`my_games`), `templates/league/my_games.html`
- Test: `tests/test_my_games.py` (new); move/adjust the three My Games tests in `tests/test_my_events.py` as needed

**Interfaces:**
- Consumes: `accounts.roles.player_for`, `league.standings.standings(event, "", None, frozenset(), today) -> list[Table]` (`Table.rows: tuple[Row]`, `Row.team_id/w/l`).
- Produces:
  - `@dataclass(frozen=True) class NextUp: event_name: str; week_no: int; day: date; tonight: bool; round_no: int; court_no: int; flight_name: str; opponent: str; url: str` (`url` = `event_schedule` + `?week=<n>&flight=<pk>`).
  - `@dataclass(frozen=True) class MyTeam: name: str; event_name: str; flight_name: str; record: str  # "W–L", en dash; withdrawn: bool; completed: bool; schedule_url: str; standings_url: str` (`?flight=<pk>` on both).
  - `my_games_page(player: Player | None, org_id: int | None, today: date) -> tuple[NextUp | None, list[MyTeam]]`.

- [ ] **Step 1: Write the failing tests** in `tests/test_my_games.py` (use `make_event`, `add_flight`, `add_team`, `generate_event`, publish via `Event.objects.filter(...).update(status=...)`, set `Week.date`s relative to a fixed `today`):
  - `test_next_up_earliest_upcoming` — two teams in two events; picks the earliest by (date, round, court); fields match.
  - `test_next_up_tonight` — a match dated today → `tonight` True, page shows `Tonight`; another date shows `D j M` text.
  - `test_next_up_skips_played_and_cancelled` (Review Focus 4) — today's earliest match final and a cancelled week earlier → picks the next playable one.
  - `test_next_up_skips_withdrawn_draft_completed` — matches of a withdrawn team, a draft event and a completed event are never chosen; none left → page shows `No games scheduled.`
  - `test_records_match_standings` — score a few matches; each `MyTeam.record` equals the standings row's `f"{w}–{l}"`.
  - `test_team_order_and_flags` — current events before completed, newest `start_date` first; withdrawn team has the Withdrawn badge; links carry `?flight=`.
  - `test_drafts_hidden_and_other_org_hidden`.
  - `test_empty_state` — no teams → `You're not on any teams yet.` and no Next up card.
  - `test_admin_player_sees_page` — admin whose email matches a Player gets 200 with their teams.

- [ ] **Step 2: Run** — expect FAIL.

- [ ] **Step 3: Implement** `my_games_page` (one `standings()` call per event; the next-up query filters `status=SCHEDULED`, `forfeited_by=None`, `week__status=SCHEDULED`, `week__date__gte=today`, event `PUBLISHED`, team not withdrawn, ordered by `week__date, round_no, court_no`). The view passes `timezone.localdate()`. Template: Next up card with the facts strip (Round / Court / Flight) and `vs <opponent>`, then team cards (name in `font-display`, record right-aligned, Schedule · Standings links), phone-first stacking.

- [ ] **Step 4: Run** the full suite — PASS.

- [ ] **Step 5: Commit** `feat(league): My Games with next game and team records`.

---

### Task 8: Demo data, walk-through and docs

**Files:**
- Modify: `league/management/commands/seed_demo.py`, `README.md`, `Pickleball League Manager — PRD, ERD & Scheduling Spec.md`, memory file `C:\Users\lukel\.claude\projects\C--Users-lukel-Downloads-AI-Class-Pickleball-Test-App-01\memory\django-foundation-carry-forward.md`
- Test: `tests/test_seed.py`, `tests/test_people_flow.py` (new walk-through)

- [ ] **Step 1: Write the failing tests:**
  - `tests/test_seed.py::test_seed_has_each_account_status` — after `seed_demo`, `account_statuses` over org players includes at least one each of `active`, `invited`, `not_invited`, where the not-invited one has an email (so Send invite is enabled).
  - `tests/test_people_flow.py` — the four spec §1 walk-throughs end to end through the test client on `seed_demo --tonight`: (1) search, send, accept in a fresh client, land on My Games, badge Active; (2) add `player@example.com` as admin, nav shows My Events and My Games, remove → plain player; last admin Remove disabled; (3) player's My Games shows Next up and W–L; (4) published league setup: rename event, rename team, swap player keep the Match snapshot; flights/games read-only; typed delete refused.

- [ ] **Step 2: Run** — expect FAIL.

- [ ] **Step 3: Implement** the seed change: give two more demo players emails; issue one an open player invite (`issue_invite`, no mail). Print nothing new beyond one line naming the invited player's email. Docs: README "Players and admins" section (Send invite prints to the console; Copy invite link and Copy reset link work with no email; `EMAIL_BACKEND`/`DEFAULT_FROM_EMAIL`), a "After publishing" note under "Create a league" (what stays editable; completed is read-only), My Games line updated. PRD: tick the P9/P10/P11 checklist line; add under Flow D: `Invites go out only when the admin presses Send invite (owner decision, 2026-11-28).` Memory: mark the setup question resolved (published → renames/swaps only; completed read-only).

- [ ] **Step 4: Run** the full suite — PASS. Then start the dev server (`.venv/Scripts/python manage.py runserver`) after `seed_demo --tonight` and click through the four walk-throughs once in a browser on desktop and a phone-width window.

- [ ] **Step 5: Commit** `feat: Slice 7 walk-through, demo data and docs`.
