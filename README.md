# Pickleball League Manager

## Setup

```powershell
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements.txt "pytest-django>=4.14"
```

## Common commands

```powershell
.venv/Scripts/python manage.py migrate            # create the database
.venv/Scripts/python manage.py createsuperuser    # log in with an email address
.venv/Scripts/python manage.py seed_demo          # demo data (see below)
.venv/Scripts/python manage.py tailwind runserver # Django + the CSS watcher, http://127.0.0.1:8000/
.venv/Scripts/python manage.py tailwind build     # build the production CSS once
.venv/Scripts/python -m pytest                    # run the tests
.venv/Scripts/python -m scheduler --help          # the scheduling engine CLI
```

## Create a league

Admins create a league at `/events/new/` (the "Create" button on My Events). It is a five-step wizard: Basics, Scoring, Flights, Teams, Games plan.

- Each step saves a draft as you go, so you can leave and resume from `/events/<id>/setup/`, which opens the first unfinished step.
- Generate (on the last step) saves a draft schedule and opens the Schedule Preview.
- Setup locks once any score is entered: weeks, courts, scoring, flights, teams and the games plan can no longer change. Only the name and player score entry stay editable.

### After publishing

- A published league keeps its games. You can still rename the event, rename teams and swap a team's players; the schedule is not regenerated.
- Flights, the games plan, weeks, courts and adding or deleting teams are read-only. To drop a team, use Withdraw on the Teams tab.
- A completed league is fully read-only.

## Review and publish a schedule

After Generate, the schedule opens at `/events/<id>/preview/` (My Events links to it too). Use the week tabs and the Division and Flight filters to look through it.

- Swap two games, swap two teams, or move a game into an open court: click one tile, then click another. A clash (a team on two courts in the same round, a move to another week, a scored or withdrawn game) is refused with a message and nothing changes.
- The fairness panel under the grid shows games per team, season totals, repeat pairings and the longest sit for the week.
- Regenerate replaces every game, including your swaps and moves. It asks first and is refused once a score has been entered.
- Publish asks first and is blocked while the setup inputs have changed since the schedule was made ("Regenerate first").
- After publishing, setup allows only renames and player swaps (see "After publishing" above).

## Tournaments

My Events has Create league and Create tournament. A tournament uses the same five steps, with these differences:

- Basics asks for a date, a time window and a game length (default 15 minutes) instead of weeks. It also picks the **format**: "Pool play, then bracket" (default) or "Straight bracket", and an optional third-place match.
- Teams can be put in seed order. For pool play, each flight has a number of pools (default 1); teams are spread across them in snake order by seed, and you can move a team to another pool.
- Games plan has one "games per team" number per flight (within its pool), starting at a full round robin, plus "teams advancing per pool" (default 4).
- A fit check above the flights covers the whole day, pool games and bracket, and updates as you type. For example: "31 games need 9 rounds on 4 courts (~2h 15m). Your 60-minute window fits 4 rounds. Add courts, extend the window, or lower games per team to 2." It only warns. Generate still works, and a warning toast repeats the message.
- Generate places pool play and the whole single-elimination bracket up front, every game with a round and court. Undecided bracket sides show where their team comes from ("Pool A #1", "Winner SF1", "Seed 3").
- The semifinals (or first bracket round) fill when the flight's last pool game ends; winners then advance as scores go in. Pool scores can be corrected until the first bracket game is played; a bracket result can't change once the next round has been played. A withdrawn team forfeits its next bracket game. Admins can **Start bracket now** on the Bracket tab, which cancels unplayed pool games and seeds from the current standings.
- The **Bracket** tab (also on the share link) shows one column per round with connectors, the third-place match and the champion. Standings show one table per pool and count pool games only.
- Admins see a warning on Schedule, Bracket and preview when a player on two flights is (or could be) in two games in one round.
- Schedule, preview, standings and score pages drop the "Week 1" labels.

## Event page and share link

Publishing opens the event page at `/events/<id>/schedule/`, with Schedule, Standings, Teams and Settings tabs.

- Schedule shows one week at a time as game cards, with week pills and Division and Flight filters. A card marks your own team with "You" and lists who is sitting out.
- Tonight (`/tonight/`, or the Tonight button) shows tonight's games for every flight in a phone-first layout. When there are none, it names the next game night.
- Settings has the share link. Anyone with it can see the schedule, standings and teams at `/s/<token>/` with no login. Copy it, or Reset it to retire the old link. Share pages have no app navigation and are marked noindex.
- My Games (`/me/`) shows a player's next game and each of their teams with its W–L record, linked to the flight's schedule and standings.

## Players and admins

- Players (`/players/`) lists everyone in the organization with an Active, Invited or Not invited badge. Search by name or email, add players, and edit them.
- Send invite emails the player a link. In development the email prints to the console. Copy invite link and Copy reset link need no email at all: copy the link and send it yourself.
- Invites go out only when you press Send invite; publishing never sends mail.
- Admins (`/admins/`) adds an admin by email (an existing login is promoted, otherwise an invite is made) and removes admins. The last admin cannot be removed.
- Set `EMAIL_BACKEND` and `DEFAULT_FROM_EMAIL` to send real mail (see Environment variables).
- Anyone can sign up at `/signup/` (linked from the login page). "I run a league" starts a new club, with the signer as its admin and its own copy of the demo league and tournament. "I'm a player" joins the shared demo club.
- Each club has a join link (`/join/<code>/`), shown with a Copy button at the top of Players. Players who sign up through it join that club; if the club already has a player with their email, the new login is linked to that player.
- Sign-up never grants access to Django's `/admin/` site.

## Enter scores

Each card on the Schedule and Tonight views has an "Enter score" button (or "Edit score" once scored). It opens a score sheet that fills the screen on a phone. Games are validated against the league's format (best of 1, 3 or 5, points to win, win by 2), and the sheet shows the result live; later games (Game 3, or Games 4-5 in best of 5) appear only when needed.

- Who can score: an admin can score any match. A player can score a match only when the event is published, player score entry is on in the league setup, they are on one of the two teams, and the game night is today or earlier (or the week has no date). A player's score that breaks the format is blocked; an admin sees a warning and can "Save anyway".
- Once an admin has scored or edited a match, a player's later save is refused with "An admin has already scored this match."
- Forfeit: an admin picks the team that forfeited, and the other team wins. Players cannot forfeit.
- Clear: an admin can clear a score or forfeit after confirming, which returns the match to unscored. A cleared match stays locked to players; only an admin can enter it again.
- Cards show the game chips and "Last edited by" the last person to change the score.
- Locking: once any match has a score or forfeit, the league's setup is locked and Regenerate on the Preview is refused, so scores are never orphaned.
- Without JavaScript the same pages work as plain forms and redirect back to the schedule week.

## Standings and teams

Standings (`/events/<id>/standings/`) shows one table per flight, computed from the scores, with Division and Flight filters. A flight's heading reads "after Week n" for the latest week with a counted game.

- Order: teams with a game played come first, then win percentage, then point differential, then head-to-head among the teams still tied, then team name. Withdrawn teams are listed last with a "Withdrawn" badge.
- Forfeits count as a win for the other team and a loss for the forfeiting team, but add no points: points for and against come only from played games.
- Withdrawal forfeits count when their night arrives: a withdrawn team's later games stay out of the table until the game night is today or past.
- Teams (`/events/<id>/teams/`) lists each team with its players, record and an expandable Results list ("F" marks a forfeit). Admins also see account badges (Active, Invited, Not invited), Edit and Withdraw.
- Withdraw: on a published league an admin clicks Withdraw and confirms in the box that appears, which says how many remaining games become forfeit wins. Games already played stay as they are.
- No undo: to fix a mistake, open the team in the Django admin and clear `withdrawn_at`, then clear the forfeits on the score sheet (Clear on each match).
- Players: the My Standings tab (`/me/standings/`) takes a player straight to their league's standings, with "You" marking their team. Share links show the same tables without badges or "You".

## Demo data

`seed_demo` creates the organization "Waco Regional (Demo)" with a 6-flight league and an 8-team tournament (two pools of 4, top 2 advance to semifinals, with a third-place match), and two logins at `/login/`, both with the password `pickleball`:

- `admin@example.com` - the organization admin.
- `player@example.com` - a player on two flights (Men's and Mixed) of the league.

Two more players have emails: `alex.adams@example.com` holds an open invite (Invited) and `blake.adams@example.com` has none yet (Not invited, ready for Send invite), so every badge shows on Players.

The league is published, with a share link on its Settings tab, and the tournament is a draft.

- `seed_demo --tonight` re-dates the league so Week 2 is today (Week 1 a week earlier, Weeks 3 and 4 a week and two weeks later), which makes the Tonight view show games. It works on a fresh seed, with `--reset`, or on an existing demo, and leaves the tournament alone.
- `seed_demo --reset` deletes the demo organization and both logins, then rebuilds them. Other organizations are never touched.
- `seed_demo` refuses to run when DEBUG is off; add `--force` to run it anyway.

## Styles

The front end uses Tailwind (through `django-tailwind-cli`) with the Stryde theme in `frontend/stryde.css`. The compiled file, `static/css/stryde.css`, is built, not committed: run `tailwind runserver` or `tailwind build` after a fresh checkout.

## Environment variables

- `DJANGO_SECRET_KEY` - the secret key. Required when DEBUG is off: the app refuses to start without it.
- `DJANGO_DEBUG` - `1` (the default) turns DEBUG on; anything else turns it off.
- `DJANGO_ALLOWED_HOSTS` - comma-separated allowed hosts (default `localhost,127.0.0.1`).
- `RENDER_EXTERNAL_HOSTNAME` - set by Render; added to the allowed hosts and trusted CSRF origins.
- `EMAIL_BACKEND` - Django email backend (default prints emails to the console).
- `DEFAULT_FROM_EMAIL` - the From address on invite emails (default `Stryde <no-reply@stryde.local>`).

With DEBUG off, the app also turns on HTTPS-only cookies and the HTTPS redirect, and serves the collected static files through WhiteNoise.

## Deploy to Render

The repo is ready for Render's free tier (`render.yaml`, `build.sh`).

1. Push the repo to GitHub.
2. In Render, choose New > Blueprint and pick the repo. Render reads `render.yaml`: one free Python web service, `DJANGO_DEBUG=0` and a generated `DJANGO_SECRET_KEY`.
3. Every push redeploys. `build.sh` installs the requirements, builds the CSS, collects static files, migrates and runs `seed_demo --force --tonight`.

What to expect:

- **Data resets.** The SQLite database lives on Render's ephemeral disk, so every deploy and restart returns to the freshly seeded demo. Sign-ups last until then.
- **The demo logins always work:** `admin@example.com` and `player@example.com`, password `pickleball`.
- **No Django admin site.** `/admin/` is only mounted when DEBUG is on, because the demo admin login (a superuser) is public.
- **The app sleeps** after about 15 minutes idle; the first visit after that takes about 30 seconds.
- **No real email.** Password-reset and invite emails print to the Render logs. Admins can use Copy reset link and Copy invite link on Players instead.
