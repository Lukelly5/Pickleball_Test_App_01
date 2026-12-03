# Deployment (Render) and self sign-up — design

Date: 2026-12-02. Status: approved by the owner in conversation; written up for planning.

## Intent

Put the app on the internet for the class demo (the class's "phase 2"; not the PRD's Phase 2 of Scramble). Graders should be able to open a URL, sign up as an admin or a player, and click around without breaking each other's data. It is still a demo, not a live season for the Director.

## Goals

- The app runs on Render's free tier from the GitHub repo, deploying on push.
- Anyone can sign up as an **admin** (starts their own club, pre-loaded with a demo league and tournament) or as a **player** (joins a club).
- The shared demo logins (`admin@example.com` / `player@example.com`, password `pickleball`) work after every deploy.
- Production-safe settings: no insecure secret key, DEBUG off, HTTPS cookies.

## Non-goals

- Persistent data. Render's free disk resets on every deploy and restart, and the owner accepted this: sign-ups last until the next restart.
- Postgres, backups, real email (SMTP), custom domain.
- Email verification, captcha or rate limiting on sign-up.
- The PRD's Phase 2 (Scramble, etc.).

## Anti-goals

- One grader's actions changing what another grader sees in their own club.
- A sign-up giving access to Django's `/admin/` site (sign-up never sets `is_staff` or `is_superuser`).
- Breaking the existing invite, login and password-reset flows or the test suite.

## Constraints

- Django 6.1, SQLite, Python 3.13 (`pyproject.toml`). Data lives in `db.sqlite3` on Render's ephemeral disk.
- Free Render web services sleep after ~15 minutes idle; first request after takes ~30s. Accepted.
- Tailwind CSS is built by `django-tailwind-cli` (`manage.py tailwind build`) and is gitignored; the Render build must build it.
- `seed_demo` refuses to run with DEBUG off unless `--force` is given.
- `Organization.name` is unique. `Player` email is unique per organization.
- Match/TeamMember FKs use `on_delete=RESTRICT` (catch `RestrictedError`, not `ProtectedError`).
- On SQLite `select_for_update()` is a no-op, so the A13 setup/score lock doesn't truly hold. Accepted for the demo.

## Approaches considered

**Which club a sign-up lands in.**
1. Admins start their own empty club; players join through the club's link.
2. Everyone joins the one shared demo club. Simplest, but any grader could edit or delete the shared data.
3. Like 1, but each new admin club gets its own copy of the demo league and tournament. **Picked by the owner**: safe for graders, and nobody starts on an empty screen.

**Hosting.**
1. PythonAnywhere free: persistent disk, but manual deploys.
2. Render free: auto-deploy from GitHub, but the disk resets and the app sleeps. **Picked by the owner.**
3. Fly.io / Railway: no longer really free (card plus trial credit).

## Design

### Sign-up page `/signup/`

```
 Create your account
 ( ) I run a league  ( ) I'm a player
 Club name   [__________]  ← admin only
 Your name   [__________]  ← player only
 Email       [__________]
 Password    [__________]
 [ Sign up ]   Have an account? Log in
```

- The login page gets a "Sign up" link. `/signup/` redirects a logged-in user home, as login does.
- Password runs through `AUTH_PASSWORD_VALIDATORS`. One password field is enough (builder's call to add a confirm field).
- If a `User` already exists with that email (case-insensitive), show: "You already have an account. Log in." with a link. Nothing is created.
- After sign-up the user is logged in and redirected to `home`, which already routes admins to My Events and players to My Games.

### Admin sign-up

- Creates an `Organization` with the given club name. If the name is taken (case-insensitive), show a form error.
- Creates the `User` with `organization=club` and `is_admin=True` (not staff or superuser).
- Loads that club's own copy of the demo data (see "Per-club demo data") in the same transaction as the club and user.
- The admin's name: the `User` model has `first_name`/`last_name` from `AbstractUser`; collecting a name for admins is the builder's call.

### Player sign-up

- **With a join link** `/join/<code>/`: the same sign-up form, locked to "player", with the club name shown ("Join *Club name*"). An invalid code returns 404.
- **Without a link** (player chosen on `/signup/`): joins the shared demo club (`seed_demo.ORG_NAME`, "Waco Regional (Demo)"). If that club doesn't exist, the player option shows an error asking for a join link.
- Creates the `User` with `organization=club`, `is_admin=False`.
- Linking to a `Player`: if the club has a `Player` with that email (case-insensitive) and no `user`, link it (set `user`). Otherwise create a new `Player(organization=club, name=<your name>, email=<email>, user=<new user>)`. If a matching Player is already linked to another user, it can't happen, because that user has the same email and was caught by the "already have an account" check.
- If the club has an open `Invite` for that email, leave it alone; it simply stops mattering (builder may mark it accepted).

### Club join code

- New field `Organization.join_code`: unique, random, URL-safe (reuse `league.models.new_token` style), generated by default; needs a migration that fills existing rows.
- The admin's Players page (`templates/accounts/players/list.html`) shows the join link with a Copy button, matching the existing "Copy invite link" pattern.
- No regenerate or disable for the demo.

### Per-club demo data

- Refactor `seed_demo` so the data-building part is a reusable function, e.g. `seed_club(org)`: builds the league (3 divisions × 2 flights, 4 weeks, published, share token) and the tournament (pools, draft), then re-dates the league so Week 2 is today (the existing `--tonight` logic).
- The management command keeps its current behaviour, flags and output: the shared demo club, the `admin@example.com` (staff and superuser) and `player@example.com` logins, and the people demo (one invited player, one not invited).
- Per-club copies **skip** the people demo and the demo player login: no `Invite` rows and no extra `User`s. Seeded players have no emails in the copy, so the admin's own Players page starts clean of logins.
- Seeding one club generates schedules for two events, which takes about a second on SQLite. That's fine inline in the sign-up request.

### Deployment

- **Settings** (`config/settings.py`), all from environment variables:
  - `DJANGO_SECRET_KEY` is required when DEBUG is off (fail loudly at startup without it). The dev fallback stays for DEBUG on.
  - `DJANGO_DEBUG` keeps defaulting to on locally; Render sets it to `0`.
  - `ALLOWED_HOSTS` also includes Render's `RENDER_EXTERNAL_HOSTNAME` when set. `CSRF_TRUSTED_ORIGINS` gets `https://<that host>`.
  - When DEBUG is off: `SECURE_PROXY_SSL_HEADER`, `SESSION_COOKIE_SECURE`, `CSRF_COOKIE_SECURE` and `SECURE_SSL_REDIRECT` are on. HSTS is the builder's call; keep it short or off for a throwaway subdomain.
  - `STATIC_ROOT = BASE_DIR / "staticfiles"` and WhiteNoise middleware with compressed manifest storage (`STORAGES["staticfiles"]`). Add `staticfiles/` to `.gitignore`.
  - Basic console `LOGGING` so errors show in Render's logs.
- **Dependencies:** add `gunicorn` and `whitenoise` to `pyproject.toml`, and add a `requirements.txt` that Render installs (runtime deps only).
- **`render.yaml`** (Blueprint): one free Python web service; env vars `DJANGO_DEBUG=0`, `DJANGO_SECRET_KEY` (generated), `PYTHON_VERSION` 3.13.x. Start command `gunicorn config.wsgi`.
- **`build.sh`**: `pip install -r requirements.txt`, `manage.py tailwind build`, `collectstatic --noinput`, `migrate`, `seed_demo --force --tonight`. Because the database is created at build time on an ephemeral disk, every deploy or restart starts from this freshly seeded state.
- **Email** stays on the console backend. Password-reset emails land in Render logs. Admins already have "Copy reset link" on the Players page.
- **README:** a "Deploy to Render" section (connect repo, apply Blueprint, the reset behaviour, the demo logins).

## Left to the builder

- Exact form layout and styling (follow the existing Stryde templates and `registration/login.html`).
- Whether admin sign-up asks for a name, and a password-confirm field.
- HSTS settings, gunicorn worker count, log format.
- Test layout. Expected coverage: both sign-up paths, the join link, linking to an existing Player, duplicate email, duplicate club name, isolation (a new club sees only its own events), the production settings check, and `seed_demo` still passing its existing tests.
