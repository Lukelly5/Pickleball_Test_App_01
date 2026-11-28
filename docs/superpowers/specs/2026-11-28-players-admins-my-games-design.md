# Slice 7: Players (P9), Admins (P10), My Games (P11) and the published setup lock design

**Status:** draft · 2026-11-28
**Builds on:** these sources:
- PRD §2 roles, §3 Flow D (player claims an account) and Flow E (manage admins), §5 P9, P10 and P11, and the data rules on Player and User.
- Front-end spec §5.2 (nav per role), §6.5 components (data table, status badge, match card, facts strip), §7 (P11 on a phone).
- Slice 1 auth (`accounts/invites.py`, `accounts/roles.py`, `accounts/permissions.py`), slice 2 wizard (`league/setup.py`, `league/setup_views.py`), slice 6 Teams tab (`league/teams_page.py` `account_status`) and standings (`league/standings.py`).
- Carry-forward memory: every setup write takes the Event row lock (`editing()`); catch `RestrictedError`, not `ProtectedError`; the "should setup refuse non-draft events?" question, which this slice answers.

## 1. Intent

The director needs one place to manage the people in her league, and players need a home page that tells them where to be next.

- **Players (P9)** is the directory of everyone in the organization. From it she adds people, fixes names and emails, and gets each player a way in: an invite link, or a password-reset link if they're locked out. There's no real email yet, so every link can be copied and texted.
- **Admins (P10)** lets her share the work. She adds an admin by email and removes one, but can never remove the last.
- **My Games (P11)** is the player's home. It shows the next game (when, which court, against whom) and each team's record.

This slice also closes a hole found in slice 2's review. Today a typed URL can open setup on a published league and restructure it, and deleting a team wipes that flight's published games. The owner chose **limited edits**: once a league is published, setup still allows renames and player swaps, but nothing that changes the schedule's shape.

Success means these walk-throughs work on a fresh `seed_demo --tonight`:
- The admin opens Players, searches for a player, presses Send invite, and copies the link. The console shows the email. The player's badge reads "Invited". Opening the link in a private window, setting a password and landing on My Games turns the badge "Active".
- The admin adds `player@example.com` as an admin. That person becomes an admin at once, with no invite, and sees both My Events and My Games. Removing them makes them a plain player again. The last admin's Remove is disabled.
- Logged in as a player, My Games shows "Next up" with event, week, date, round, court and opponent, and below it each team with its W–L.
- On the published demo league, the admin opens Edit setup. She can rename the event, rename a team and swap a player, and the published games stay as they were. The flights, weeks and games steps are read-only, and there is no Add or Delete team. A hand-typed POST to delete a team is refused.

## 2. Goals, non-goals, anti-goals

**Goals**
- P9 at `/players/` (URL name `player_list`) and P10 at `/admins/` (`admin_list`). Both names are already reserved, so the nav picks them up automatically.
- P11 at `/me/` (`my_games`), replacing the first version.
- Send invite and Resend, which email through Django's mail system (the console backend for now), and Copy invite link, which never needs email.
- Copy password-reset link for active players.
- One setup lock for published leagues, replacing the "scores entered" lock.
- PRD checklist: tick P9, P10 and P11.

**Non-goals (later, or never)**
- Invites going out automatically on publish. The owner decided invites go out **only** when Send invite is pressed. PRD Flow D step 1 and §4 step 8 are superseded on this point.
- Real SMTP configuration. That belongs to deployment.
- Deleting or merging players. Bulk invite. Players editing their own name or email.
- Unpublishing a league.
- Tournaments. Nothing here should break them, but nothing is built or tested for them.
- Splitting `league/setup_views.py`. That's still a parked follow-up, though the builder may do it if the lock work makes it natural.

**Anti-goals**
- An edit to a published league that silently deletes, reshuffles or marks stale its published games.
- An organization left with zero admins, even with two admins removing each other at the same moment.
- Anything that shows or changes another organization's players, admins or invites.
- An invite or reset link that lets someone into an account other than the one it was made for.

## 3. Approaches

**Published setup lock.** The owner picked option A of three. The other two were refusing setup entirely for published leagues (B) and blocking only team delete (C).
- **A1, picked: extend the existing lock.** `editing()` already refuses every setup write once scores exist. It gains a notion of *what kind of change* each write is, and a published league refuses only structure changes. Templates reuse the locked look they already have. The rule lives in one place and builds on tested code.
- A2, rejected: a separate published-only Teams editor, with the other steps redirecting away. It's simpler to read, but it creates a second team-edit path that could drift from the first.

**Send invite.**
- **B1, picked: real email plus copy link.** Send invite creates the invite and emails it with Django's `send_mail`. The console backend prints it for now. Copy link always works too. When real email is configured, invites start going out with no code change.
- B2, rejected: copy link only. That would have to be revisited before the director's first season.

**Pages:** server-rendered Django + HTMX, the same as slices 1–6. No alternative was considered.

## 4. Published setup lock (`league/setup.py`, `league/setup_views.py`)

### Rule

A league's setup is **open** while it is a draft with no scores. It is **published-locked** once `event.is_visible` (published or completed) **or** `event.has_scores()`. Today only the second condition locks it.

When published-locked:

| Step | Allowed | Locked |
|---|---|---|
| Basics | Event name | Everything else (start date, courts, weeks, …) |
| Scoring | "Players enter their own scores" | Match format, points, win by two |
| Flights | — | All of it (read-only) |
| Teams | Rename a team; change who is on it | Add team, delete team |
| Games | — | All of it (read-only), including Generate |

The existing locked paths already allow the event name (basics) and score-entry toggle (scoring), so those two keep their current behavior under the wider rule.

**Completed leagues are fully read-only** (owner decision, 2026-11-28). Once `event.status == completed`, every setup write is refused, including the event name, the score-entry toggle, team renames and player swaps. The season stays as it was played. The banner reads: "This league is completed, so its setup is read-only." The Teams tab's Edit link and the Settings tab's Edit setup button still open the wizard so the director can look, and every step renders read-only.

### Mechanism

- `editing(event, change=...)`. `change` is one of `"structure"` (the default) or `"team"` (rename or roster). Under the row lock it re-reads the event. If the event is completed, it raises `SetupLocked` for every change kind. If the event is published-locked and `change == "structure"`, it raises `SetupLocked`. Otherwise a `"team"` change goes through.
- Every existing caller keeps the default, so it is refused on a published league. The teams-step save of an *existing* team passes `change="team"`. A save that would *create* a team stays `"structure"`.
- The basics and scoring "locked" saves (`_persist_locked`) already write only their allowed fields. They must take the lock in a way that isn't refused, either `change="team"`-like or a third kind such as `"details"`. That's the builder's call, but name the kinds so a reader sees what each permits.
- `SetupLocked`'s message becomes: "This league is published, so its setup is locked. You can still rename the event and teams, change who is on a team, and choose who enters scores." The frame banner shows the same text. Wherever a team Delete button used to be, add a line: "To drop a team, use Withdraw on the Teams tab," linking to `event_teams`.
- `event_team_delete` on a published-locked event refuses with that message and changes nothing. The current "published → confirm first" path goes away.
- **Swaps on a published league don't mark the schedule stale.** The games belong to the team, not the players, so swapping a player changes no game. The roster rule still applies: a team has two players or none. `refresh_grids` isn't needed for a rename or swap, since team counts don't change. The builder confirms this by reading `refresh_grids`.
- Withdrawn teams appear greyed in the published Teams step and can't be edited. *(My call: a withdrawn team's games are already settled, so there's nothing to fix.)*
- **Navigation is never blocked**, the same as today. Next and Back still move between read-only steps.
- A draft with no scores behaves exactly as it does today.

## 5. Invites (`accounts/invites.py`)

New functions next to the existing `check_invite` / `accept_invite`:

- `open_invite(org, email, role)`: the newest invite for that organization, email (case-insensitive) and role that isn't accepted and hasn't expired, or `None`.
- `issue_invite(org, email, role, player=None, by=None) -> Invite`: expires any open invite for that organization and email, of either role (sets `expires_at = now`; see "Admin and player invites" below), then creates a fresh one with a full 7-day `INVITE_TTL`. Every link handed out is therefore the only live one, and a resend restarts the clock.
- `send_invite(request, invite)`: emails the absolute `invite_accept` URL with `send_mail`. The subject is "You're invited to <organization> on Stryde". The body says who invited them, gives the link, and says it expires in 7 days. It uses plain text, like the password-reset email templates.
- `invite_url(request, invite)`: the absolute link, for Copy.

**Player actions** (all POST, admin only, scoped to the admin's organization):
- **Send invite / Resend:** `issue_invite` then `send_invite`. The flash message reads "Invite sent to <email>." The response also shows the copyable link, so the admin can text it as well.
- **Copy invite link:** reuses the `open_invite` if there is one. Otherwise it calls `issue_invite` **without sending email**. Either way it returns the link in a field with a Copy button, using the same component as the share link on the Settings tab. *(My call: copying a link counts as inviting, so the badge turns "Invited". That matches what the director did.)*
- Players with no email can't be invited. Their menu shows the invite items disabled with "Add an email first".
- Players who are already Active don't get invite items. They get **Copy reset link** instead. It is built with Django's `default_token_generator` and `urlsafe_base64_encode(user.pk)` as an absolute `password_reset_confirm` URL, and is valid for Django's `PASSWORD_RESET_TIMEOUT`.

**Email settings:** `config/settings.py` sets `EMAIL_BACKEND` to the console backend unless an environment variable names another one, and sets a `DEFAULT_FROM_EMAIL`. Without this, Django's default SMTP backend errors on a machine with no mail server, and the existing password-reset page has the same problem today.

**Status badge:** one shared helper that both P7 and P9 import, so the two pages can't disagree. *(My call, from the builder check.)* It widens today's `teams_page.account_status` rule like this:
- **Active:** the Player has a linked user, **or** a User in the same organization has the Player's email. That matches `roles.player_for`, which already treats that person as this player. When P9 finds such an unlinked match, it links the Player (`player.user = that user`) so the two stay in step.
- **Invited:** there's an open invite for the Player's email in the organization, of **either** role. Today only invites tied to the Player record count.
- **Not invited:** anything else.

**Emails that already have a login** *(my call)*:
- Add player and Edit refuse an email that belongs to a User in **another** organization, with the message "That email belongs to an account in another organization." Emails are unique across all organizations, so any invite to it would be dead.
- An email that matches a User in the **same** organization is accepted, and the player is linked at once and shows as Active.

**Admin and player invites to the same email** *(my call)*: only one invite per email may be open at a time.
- `issue_invite` expires open invites for that organization and email of **both** roles.
- If an admin invite is open, Send invite and Copy invite link on P9 re-issue or reuse that **admin** invite rather than creating a player one. Accepting it still links the Player by email, and the person is never quietly downgraded.
- Add admin attaches the matching Player to the invite when one exists.

## 6. Pages

### P9 Players (`/players/`, `player_list`)

```
Players                                         [+ Add player]
[ Search name or email…              ]
Name          Email          Teams                     Account
Dana Ruiz     dana@…         Dinkers · Wed League      ● Active        [⋯]
Sam Ho        sam@…          Lobsters · Wed League     ○ Invited       [⋯]
Kim Park      —              Lobsters · Wed League     ○ Not invited   [⋯]
```

- Shows every Player in the admin's organization, sorted by name, case-insensitive.
- **Search:** one box that filters by name or email, case-insensitive substring. It's a GET `?q=`, so the URL is shareable, and it filters live via HTMX swapping the table body.
- **Teams column:** each team as "Team · Event", newest event first. Withdrawn teams are muted, and so are teams in completed events. *(My call: show every team, not just current ones, so the director can find a player from last season.)*
- **Account column:** the shared status badge.
- **Row menu (⋯):** Send invite or Resend, Copy invite link, Copy reset link (Active only), Edit. Per §5, the invite items are disabled without an email and hidden for Active players.
- **Add player:** a dialog with name (required, 120 characters max) and email (optional). The email is unique within the organization, using the existing constraint. The error reads "<Name> already uses that email."
- **Edit:** the same dialog, pre-filled.
  - Name is always editable, and the change shows everywhere because it's the same row.
  - Email is read-only for Active players because it's their login, with the hint "This is their login email."
  - Changing a not-yet-active player's email expires their open player invites, since those were made for the old address.
- No delete. *(Non-goal.)*
- **Empty state:** "No players yet. Players are added when you create teams, or here." It includes the Add player button.
- Below `md` the table becomes stacked cards, per the data-table component.

### P10 Admins (`/admins/`, `admin_list`)

```
Admins                                          [+ Add admin]
Name / email                         Status
Jo Director   jo@club.com            ● Active                [Remove]
pat@club.com                          ○ Invited  [Copy link]  [Remove]
```

- **Active rows** list every User in the organization with `is_admin`. The name comes from their Player if they have one; otherwise only the email shows.
- **Invited rows** list each open admin invite.
- **Add admin** (dialog, email):
  1. A User with that email in this organization becomes an admin right away (`is_admin = True`). The message reads "<email> is now an admin." This is the "existing player becomes an admin" case.
  2. If a User with that email belongs to **another** organization, the error reads "That email belongs to an account in another organization." Nothing changes.
  3. If they're already an admin, the message reads "<email> is already an admin."
  4. Otherwise an admin invite is issued and sent (§5), and the row shows Invited with Copy link.
- **Remove (Active):** a confirm dialog reading "Remove <name> as an admin? They keep their account." It sets `is_admin = False`. The account stays, and they're a plain player if they're on a team. It doesn't touch `is_staff` or `is_superuser`.
  - **Last admin:** Remove is disabled, with the tooltip "You can't remove the last admin."
  - The server enforces this too. Under a transaction, it locks the organization's admin rows (`select_for_update`) and counts them before removing, so two admins removing each other can't both succeed. The losing request shows "You can't remove the last admin." (On SQLite the lock is a no-op, the same caveat as A13.)
  - Removing **yourself** is allowed if you aren't the last admin. You're then sent to your home page with "You're no longer an admin."
- **Remove (Invited):** expires the invite. No confirm is needed because nothing is lost.

### P11 My Games (`/me/`, `my_games`)

```
NEXT UP
┌──────────────────────────────────────────┐
│ Wed League · Week 3 · Tonight             │
│ Round 2  │  Court 4  │  Mixed A           │   (facts strip)
│ vs Lobsters                               │
│ [View schedule]                           │
└──────────────────────────────────────────┘
MY TEAMS
┌──────────────────────┐ ┌──────────────────────┐
│ Dinkers        4–1   │ │ Net Gains      0–0   │
│ Wed League · Mixed A │ │ Fall Ladder · Men's  │
│ Schedule · Standings │ │ Schedule · Standings │
└──────────────────────┘ └──────────────────────┘
```

- **Teams shown:** the player's teams (via `player_for`, as today) in published or completed events of their organization. Drafts stay hidden, as today.
- **Next up:** the earliest match for any of those teams that is still scheduled, isn't withdrawn, is in a scheduled week dated today or later, and is in a published (not completed) event. Ties are broken by round, then court.
  - The meta line reads "Tonight" when the date is today, otherwise the date (for example "Wed 3 Dec").
  - The facts strip shows Round, Court and Flight. The line below names the opponent.
  - The button links to the event schedule filtered to that week and flight.
  - With no upcoming match, the card reads "No games scheduled." Without any teams, the card is omitted.
- **My teams:** one card per team, with the name in `font-display` and the record "W–L" on the right.
  - The record is taken from `league/standings.py` rows, one standings call per event, so it matches the Standings tab exactly.
  - A withdrawn team shows the "Withdrawn" badge.
  - Links: Schedule (filtered to the flight) and Standings (`event_standings?flight=`).
  - Order: current events first, then completed; newest first within each.
- **Empty state:** unchanged, "You're not on any teams yet."
- It's phone-first: cards stack, and the bottom tab bar stays as it is.

## 7. Permissions and routes

| URL | Name | Who |
|---|---|---|
| `/players/` | `player_list` | Admin |
| `/players/new/` (POST) | `player_create` | Admin |
| `/players/<id>/edit/` | `player_edit` | Admin, own org |
| `/players/<id>/invite/` (POST: send) | `player_invite` | Admin, own org |
| `/players/<id>/invite-link/` (POST) | `player_invite_link` | Admin, own org |
| `/players/<id>/reset-link/` (POST) | `player_reset_link` | Admin, own org, Active players only |
| `/admins/` | `admin_list` | Admin |
| `/admins/add/` (POST) | `admin_add` | Admin |
| `/admins/<user id>/remove/` (POST) | `admin_remove` | Admin, own org |
| `/admins/invites/<id>/cancel/` (POST) | `admin_invite_cancel` | Admin, own org |
| `/me/` | `my_games` | Any logged-in user |

The names are suggestions; the builder may rename them except for `player_list`, `admin_list` and `my_games`.

- Wrong-organization ids return 404. Non-admins get 403 via `admin_required`, as today.
- Link-returning actions are POST because they create or expire invites, and they carry CSRF protection like every other form.

The new views probably belong in a new `accounts/people_views.py` (or two files), since they're about accounts more than leagues. That's the builder's call.

## 8. Testing

pytest, in the style of slices 5–6:
- **Lock rule:** each step under draft, published-no-scores, published-with-scores and completed. Rename and swap succeed on a published league and leave every Match row unchanged (ids, teams, rounds, courts) with `schedule_stale` still False. Add team, delete team, flights, games and generate are refused. A typed POST to `event_team_delete` on a published league changes nothing. On a completed league, every write (event name, score-entry toggle, rename, swap) is refused and changes nothing.
- **Badge and invites (builder-check calls):** an unlinked Player whose email matches a same-organization User shows Active and gets linked. Another organization's email is refused in Add and Edit. An open admin invite is reused by Send invite on P9. Issuing an invite expires open invites of both roles for that email.
- **Invites:**
  - Issuing expires the previous open one.
  - Send puts exactly one message in `mail.outbox` with the accept URL.
  - Copy link reuses an open invite and creates one (without email) when none exists.
  - There are no invite actions for a player with no email or an Active player.
  - A reset link works end to end and sets a password.
  - Editing a pending player's email expires their open invite.
- **Admins:**
  - An existing player User is promoted with no invite. Another organization's email is refused.
  - Removing the last admin is refused, both by the disabled button and by a direct POST.
  - Removing yourself redirects home. Cancelling an invite expires it.
  - Every action is org-scoped (another organization's ids return 404).
- **My Games:**
  - Next up picks the earliest upcoming scheduled match and skips cancelled weeks, final or forfeited matches, withdrawn teams, drafts and completed events.
  - "Tonight" shows for today.
  - Records equal the standings rows.
  - Admin-players see the page too.
- **Badge:** P7 and P9 agree for the same player.

## 9. Docs

- **README:** a "Players and admins" section (inviting without email, copy links, the console email) and an updated My Games line.
- **Published setup:** add a note to the "Create a league" section on what stays editable after publishing.
- **PRD:** tick the P9, P10 and P11 checklist items. Add a one-line note under Flow D that invites go out only on Send invite (owner decision, 2026-11-28).
- **Walk-through:** add the §1 scenarios to the walk-through doc, the same as earlier slices.
- **Carry-forward memory:** mark the "setup refuses non-draft events" question resolved.

## 10. Left to the builder

- Names of the `editing()` change kinds and whether basics/scoring detail saves need a third kind (§4).
- Exact module and template layout for P9/P10 and the shared badge helper.
- Whether search filters live or on submit (live is preferred), and the debounce.
- Dialog markup, using the Basecoat dialog pattern already in the project. The copy-link fragment reuses the Settings share-link component.
- Whether `refresh_grids` can be skipped for team-only edits. Read it and decide; it must not change any Match.
- `seed_demo`: make sure at least one player is Not invited, one Invited and one Active, and that there's a second admin or the demo instructions explain how to add one.
